package main

import (
	"bytes"
	"encoding/json"
	"slices"
	"strings"
	"sync"

	mc "github.com/purpshell/meowcaller"
	"github.com/rs/zerolog"
)

// In the pinned SDK a failed media worker emits a warning without ending the
// signaling call. Intermediate packet observations must never terminate it.
type transportFailure struct {
	callID string
	reason string
}

type transportMonitor struct {
	mu       sync.Mutex
	listener chan transportFailure
	callID   string
	calls    map[string]relayObservation
}

const (
	mediaStarting   = "starting media"
	allocationWrite = "relay allocation request written"
	firstControl    = "first relay control packet received"
	firstAudioWrite = "first RTP sent to relay, outbound media flowing"
	firstVideoWrite = "first video RTP sent to relay, outbound video flowing"
	firstRelayMedia = "first RTP-classified packet from relay, relay is bridging the peer's media"
	selectedCodec   = "selected audio codec from voip_settings"
)

type relayObservation struct {
	mediaStarted      bool
	allocationWritten bool
	controlReceived   bool
	relayNotice       callerNotice
	transportNotice   callerNotice
	audioWritten      bool
	videoWritten      bool
	rtpReceived       bool
	opusSelected      bool
	failure           string
}

// Sequence numbers are local to this call. A delayed reply for the previous
// relay must not update the currently selected route.
type callerNotice struct {
	sequence uint64
	state    string
}

func (n *callerNotice) record(sequence uint64, state string) {
	if sequence == 0 || sequence < n.sequence {
		return
	}
	if sequence == n.sequence && (state == "pending" || n.state == "ack" || n.state == "reject") {
		return
	}
	n.sequence, n.state = sequence, state
}

func (n callerNotice) summary() string {
	switch n.state {
	case "ack":
		return "已收到确认回执"
	case "reject":
		return "已收到拒绝回执"
	case "send-error":
		return "发送失败"
	default:
		return "尚无回执"
	}
}

func (m *transportMonitor) option() mc.Option {
	return mc.WithLogger(zerolog.New(m).Level(zerolog.InfoLevel))
}

func (m *transportMonitor) listen() (<-chan transportFailure, func()) {
	m.mu.Lock()
	defer m.mu.Unlock()
	ch := make(chan transportFailure, 8)
	m.listener = ch
	return ch, func() {
		m.mu.Lock()
		defer m.mu.Unlock()
		if m.listener == ch {
			m.listener = nil
			m.calls = nil
			m.callID = ""
		}
	}
}

// The SDK can emit media events before returning the outgoing call ID.
// Keep a small provisional set during dial, then retain only the matching call.
func (m *transportMonitor) beginDial() {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.callID = ""
	m.calls = make(map[string]relayObservation)
}

func (m *transportMonitor) bindCall(id string) {
	m.mu.Lock()
	defer m.mu.Unlock()
	m.callID = id
	m.calls = map[string]relayObservation{id: m.calls[id]}
}

func (m *transportMonitor) Write(p []byte) (int, error) {
	// Ignore other informational logging without parsing identifiers, addresses
	// or payload fields. This sink never forwards or persists the input.
	if !bytes.Contains(p, []byte(`"call_id"`)) {
		return len(p), nil
	}
	var entry struct {
		CallID         string `json:"call_id"`
		Message        string `json:"message"`
		Error          string `json:"error"`
		Codec          string `json:"codec"`
		NoticeSequence uint64 `json:"notice_seq"`
	}
	if json.Unmarshal(p, &entry) != nil || entry.CallID == "" {
		return len(p), nil
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.callID != "" && m.callID != entry.CallID {
		return len(p), nil
	}
	stats, known := m.calls[entry.CallID]
	switch entry.Message {
	case mediaStarting:
		stats.mediaStarted = true
	case allocationWrite:
		stats.allocationWritten = true
	case firstControl:
		stats.controlReceived = true
	case "caller relaylatency pending":
		stats.relayNotice.record(entry.NoticeSequence, "pending")
	case "caller relaylatency acknowledged":
		stats.relayNotice.record(entry.NoticeSequence, "ack")
	case "caller relaylatency rejected":
		stats.relayNotice.record(entry.NoticeSequence, "reject")
	case "caller relay notice send failed":
		stats.relayNotice.record(entry.NoticeSequence, "send-error")
	case "caller transport pending":
		stats.transportNotice.record(entry.NoticeSequence, "pending")
	case "caller transport acknowledged":
		stats.transportNotice.record(entry.NoticeSequence, "ack")
	case "caller transport rejected":
		stats.transportNotice.record(entry.NoticeSequence, "reject")
	case "caller transport notice send failed":
		stats.transportNotice.record(entry.NoticeSequence, "send-error")
	case firstAudioWrite:
		stats.audioWritten = true
	case firstVideoWrite:
		stats.videoWritten = true
	case firstRelayMedia:
		stats.rtpReceived = true
	case selectedCodec:
		// The pinned SDK returns "opus" or "mlow". Unknown or absent values
		// clear any earlier observation; no arbitrary codec text is retained.
		stats.opusSelected = entry.Codec == "opus"
	case "media ended":
		reason := transportFailureText(entry.Error)
		if reason == "" {
			return len(p), nil
		}
		stats.failure = reason
		select {
		case m.listener <- transportFailure{entry.CallID, reason}:
		default:
		}
	default:
		return len(p), nil
	}
	if m.calls != nil && (known || (m.callID == "" && len(m.calls) < 8)) {
		m.calls[entry.CallID] = stats
	}
	return len(p), nil
}

// Add packet evidence only when the peer accepted but no playable media
// arrived. Specific peer/server end reasons keep their own wording.
func (m *transportMonitor) endText(id string, p outboundProgress, reason string) string {
	base := p.endText(reason)
	if !p.accepted || !p.translationReady || p.audioReceived || p.videoReceived {
		return base
	}
	switch strings.ToLower(reason) {
	case "", "timeout", "timed_out":
	default:
		return base
	}
	stats, ok := m.snapshot(id)
	if !ok {
		return base
	}
	if stats.failure != "" {
		return stats.failure
	}
	prefix := "对方已接听，通话结束。"
	if reason != "" {
		prefix = "对方已接听，等待对方语音超时。"
		if p.videoCall {
			prefix = "对方已接听，等待对方音视频超时。"
		}
	}
	return prefix + stats.describe(p.videoCall)
}

func (m *transportMonitor) snapshot(id string) (relayObservation, bool) {
	m.mu.Lock()
	defer m.mu.Unlock()
	stats, ok := m.calls[id]
	return stats, ok && id != "" && m.callID == id
}

func (m *transportMonitor) waitingEvidence(id string, video bool) string {
	stats, ok := m.snapshot(id)
	if !ok || stats.failure != "" {
		return ""
	}
	return stats.describe(video)
}

func (stats relayObservation) describe(video bool) string {
	var out string
	switch {
	case stats.audioWritten && stats.videoWritten:
		out = "本机已向 WhatsApp 中继写入语音和视频包。"
	case stats.audioWritten:
		out = "本机已向 WhatsApp 中继写入语音包。"
	case stats.videoWritten:
		out = "本机已向 WhatsApp 中继写入视频包。"
	}
	media := "语音"
	if video {
		media = "音视频"
	}
	var in string
	switch {
	case stats.rtpReceived:
		in = "中继已返回 RTP 数据，声桥尚未得到可播放的对方" + media + "。"
	case stats.controlReceived:
		in = "中继已返回通话控制包，声桥尚未收到对方的" + media + "包。"
	case out != "":
		in = "尚未观察到中继返回的通话控制包或对方的" + media + "包。"
	case stats.allocationWritten:
		in = "媒体通道已打开。声桥已向中继发送线路申请，尚未观察到返回的通话控制包。"
	case stats.mediaStarted:
		in = "声桥已开始连接 WhatsApp 媒体中继，尚未确认通道已打开。"
	default:
		in = "声桥尚未确认 WhatsApp 媒体连接已启动。"
	}
	if out != "" && !stats.rtpReceived {
		relay, transport := stats.relayNotice.summary(), stats.transportNotice.summary()
		if relay == transport {
			in += "线路通知和传输通知均" + relay + "。"
		} else {
			in += "线路通知" + relay + "，传输通知" + transport + "。"
		}
	}
	if stats.opusSelected {
		in += "本次选择了 Opus，当前通话库尚未完整支持该语音格式。"
	}
	return out + in
}

// Only render the fixed path labels and outcomes produced by the relay dialer.
// The original error after the bracket can contain private connection details.
func relayRouteFailureText(detail string) string {
	const fallback = "WhatsApp 媒体中继连接失败。"
	record, _, ok := strings.Cut(detail, "]:")
	if !ok || len(record) > 160 {
		return fallback
	}
	paths := map[string]string{
		"A-offer": "首选中继的分配端口", "A-web": "首选中继的 3480 端口",
		"B-offer": "备用中继的分配端口", "B-web": "备用中继的 3480 端口",
	}
	outcomes := map[string]string{
		"no-reply": "已发出握手请求，未收到回应", "replied": "已收到回应，握手未完成",
		"sctp": "已完成加密握手，建立通话连接时失败（SCTP）", "data-channel": "已完成加密握手，打开媒体通道时失败",
		"no-write": "未确认发出请求", "write-error": "发送出错", "failed": "连接失败",
	}
	var labels, messages []string
	allSilent := true
	for _, entry := range strings.Split(record, ",") {
		path, result, _ := strings.Cut(entry, ":")
		label, description := paths[path], outcomes[result]
		if label == "" || description == "" {
			return fallback
		}
		if !slices.Contains(labels, label) {
			labels = append(labels, label)
		}
		allSilent = allSilent && result == "no-reply"
		line := label + description + "。"
		if !slices.Contains(messages, line) {
			messages = append(messages, line)
		}
	}
	if allSilent {
		return "WhatsApp 通话未接通。声桥向" + strings.Join(labels, "、") + "发出了握手请求，均未收到回应。"
	}
	return "WhatsApp 通话未接通。" + strings.Join(messages, "")
}

func transportFailureText(detail string) string {
	if routes, ok := strings.CutPrefix(detail, "relay connect: routes=["); ok {
		return relayRouteFailureText(routes)
	}
	switch {
	case detail == "", strings.Contains(detail, "context canceled"), strings.Contains(detail, "call ended during media startup"):
		return ""
	case strings.HasPrefix(detail, "relay connect timed out"), strings.HasPrefix(detail, "relay connect:"):
		message := "连接 WhatsApp 媒体中继失败。"
		switch {
		case strings.Contains(detail, "bind udp:"):
			message += "本机未能打开用于通话的网络端口。"
		case strings.Contains(detail, "dtls handshake:"):
			message += "与中继的加密握手未完成（DTLS）。"
			switch {
			case strings.Contains(detail, "dtls-no-write"):
				message += "本次握手未确认发出请求。"
			case strings.Contains(detail, "dtls-write-error"):
				message += "本机发送握手请求时遇到网络错误。"
			case strings.Contains(detail, "dtls-no-reply"):
				message += "本机已发出握手请求，未收到所选中继的回应。"
			case strings.Contains(detail, "dtls-peer-replied"):
				message += "本机收到了所选中继的数据，但握手未完成。"
			}
		case strings.Contains(detail, "sctp client:"):
			message += "与中继的媒体传输通道未能建立（SCTP）。"
		case strings.Contains(detail, "datachannel dial:"):
			message += "中继上的音视频数据通道未能打开。"
		}
		if strings.HasPrefix(detail, "relay connect: after 2 attempts:") {
			if strings.HasPrefix(detail, "relay connect: after 2 attempts: alternate=true: web-port-fallback:") {
				return message + "第二次已改用同一中继的通话端口（UDP 3480）。"
			}
			if strings.HasPrefix(detail, "relay connect: after 2 attempts: alternate=false: already-web-port:") {
				return message + "两次均使用同一中继的通话端口（UDP 3480）。"
			}
			if strings.HasPrefix(detail, "relay connect: after 2 attempts: alternate=true:") {
				return message + "第二次已改用备用地址。"
			}
			if strings.HasPrefix(detail, "relay connect: after 2 attempts: alternate=false:") {
				return message + "已在同一地址尝试两次。"
			}
			return message + "已自动尝试两次。"
		}
		return message
	case strings.HasPrefix(detail, "relay has no "), strings.HasPrefix(detail, "no relay token"), detail == "bad endpoint XOR":
		return "WhatsApp 提供的语音线路信息不完整，无法建立通话。"
	case strings.HasPrefix(detail, "relay send audio:"):
		return "声桥向 WhatsApp 中继发送语音包失败，通话已结束。"
	case strings.HasPrefix(detail, "relay send consent:"):
		return "声桥向 WhatsApp 中继发送通话控制包失败，通话已结束。"
	case strings.HasPrefix(detail, "relay send allocation:"), strings.HasPrefix(detail, "allocate send:"):
		return "声桥向 WhatsApp 中继发送线路申请失败，通话已结束。"
	case strings.HasPrefix(detail, "relay recv:"), strings.HasPrefix(detail, "relay send "):
		return "与 WhatsApp 语音中继的收发中断，通话已结束。"
	default:
		return "WhatsApp 语音传输已停止，通话已结束。"
	}
}
