package main

import (
	"errors"
	"strings"
	"testing"

	"github.com/rs/zerolog"
)

func TestRelayRouteStatusShowsOnlyAttemptedPathsAndTheirOwnOutcomes(t *testing.T) {
	format := func(record string) string {
		return transportFailureText("relay connect: routes=[" + record + "]: private-address-and-token")
	}
	all := format("A-offer:no-reply,A-web:no-reply,B-offer:no-reply,B-web:no-reply")
	for _, want := range []string{"首选中继的分配端口", "首选中继的 3480 端口", "备用中继的分配端口", "备用中继的 3480 端口", "未收到回应"} {
		if !strings.Contains(all, want) {
			t.Fatalf("missing %s in %s", want, all)
		}
	}
	mixed := format("A-offer:no-reply,A-web:replied")
	if !strings.Contains(mixed, "首选中继的 3480 端口已收到回应") || strings.Contains(mixed, "备用中继") {
		t.Fatal(mixed)
	}
	if strings.Count(format("A-web:no-reply,A-web:no-reply"), "3480") != 1 {
		t.Fatal("listed the same port twice for an identical result")
	}
	later := format("A-offer:no-reply,A-web:sctp,B-web:data-channel")
	if !strings.Contains(later, "首选中继的 3480 端口已完成加密握手，建立通话连接时失败（SCTP）") ||
		!strings.Contains(later, "备用中继的 3480 端口已完成加密握手，打开媒体通道时失败") {
		t.Fatal(later)
	}
	for _, record := range []string{"A-web:private-code", "private-address:no-reply", ""} {
		if got := format(record); got != "WhatsApp 媒体中继连接失败。" {
			t.Fatalf("exposed unrecognized route record: %s", got)
		}
	}
	if strings.Contains(all, "private") || strings.Contains(mixed, "private") {
		t.Fatal("unredacted relay detail")
	}
}

func TestRelayHandshakeErrorKeepsStageAndOmitsAddress(t *testing.T) {
	for _, tc := range []struct{ stage, description string }{
		{"bind udp", "网络端口"}, {"dtls handshake", "DTLS"},
		{"sctp client", "SCTP"}, {"datachannel dial", "数据通道"},
	} {
		detail := "relay connect: after 2 attempts: call transport connect: " + tc.stage + ": timeout on private-address"
		got := transportFailureText(detail)
		if !strings.Contains(got, tc.description) || !strings.Contains(got, "两次") || strings.Contains(got, "private") {
			t.Errorf("%s: %q", tc.stage, got)
		}
	}
}

func TestRelayHandshakeObservationShowsOnlyTheReportedResult(t *testing.T) {
	for _, tc := range []struct{ marker, want string }{
		{"dtls-no-write", "未确认发出请求"}, {"dtls-write-error", "发送握手请求时遇到网络错误"},
		{"dtls-no-reply", "未收到所选中继的回应"}, {"dtls-peer-replied", "收到了所选中继的数据"},
	} {
		msg := transportFailureText("relay connect: after 2 attempts: relay connect: dtls handshake: " + tc.marker + ": private-error")
		if !strings.Contains(msg, tc.want) || !strings.Contains(msg, "两次") ||
			strings.Contains(msg, tc.marker) || strings.Contains(msg, "private") {
			t.Errorf("%s: %q", tc.marker, msg)
		}
	}
	for marker, want := range map[string]string{"true": "第二次已改用备用地址", "false": "同一地址尝试两次"} {
		got := transportFailureText("relay connect: after 2 attempts: alternate=" + marker + ": dtls handshake: dtls-no-reply")
		if !strings.Contains(got, want) || !strings.Contains(got, "未收到所选中继的回应") {
			t.Errorf("retry status %s: %q", marker, got)
		}
	}
	for marker, want := range map[string]string{
		"alternate=true: web-port-fallback": "第二次已改用同一中继的通话端口（UDP 3480）",
		"alternate=false: already-web-port": "两次均使用同一中继的通话端口（UDP 3480）",
	} {
		got := transportFailureText("relay connect: after 2 attempts: " + marker + ": dtls handshake: dtls-no-reply: private-host")
		if !strings.Contains(got, want) || !strings.Contains(got, "未收到所选中继的回应") || strings.Contains(got, "private") {
			t.Errorf("incorrect port retry result: %s", got)
		}
	}
}

func TestMediaWorkerFailureIsScopedAndRedacted(t *testing.T) {
	var monitor transportMonitor
	log := zerolog.New(&monitor).Level(zerolog.WarnLevel)
	old, detachOld := monitor.listen()
	current, detachCurrent := monitor.listen()
	defer detachCurrent()
	detachOld()
	warn := func(id, reason, message string) {
		log.Warn().Str("call_id", id).Err(errors.New(reason)).Msg(message)
	}
	warn("test-call", "sensitive", "relay recv failed")
	warn("test-call", "context canceled", "media ended")
	warn("", "sensitive", "media ended")
	warn("test-call", "relay connect: sensitive", "media ended")
	select {
	case f := <-current:
		if f.callID != "test-call" || strings.Contains(f.reason, "sensitive") || !strings.Contains(f.reason, "中继失败") {
			t.Fatal("wrong call or unredacted relay failure")
		}
	default:
		t.Fatal("missing media worker failure")
	}
	select {
	case <-old:
		t.Fatal("detached listener received a failure")
	case <-current:
		t.Fatal("ordinary teardown reported as a failure")
	default:
	}
}

func TestRelayProgressWaitsForPlaybackAndIsScopedToDial(t *testing.T) {
	var m transportMonitor
	failures, stop := m.listen()
	defer stop()
	m.beginDial()
	log := zerolog.New(&m)
	note := func(id, msg string) {
		log.Info().Str("call_id", id).Str("irrelevant", "sensitive-private-fixture").Msg(msg)
	}
	p := outboundProgress{accepted: true, translationReady: true, videoCall: true}
	note("target", firstAudioWrite) // Can precede the return from CallWithOptions.
	note("other", firstRelayMedia)
	if m.waitingEvidence("target", true) != "" {
		t.Fatal("provisional dial evidence became visible before binding")
	}
	m.bindCall("target")
	note("other", firstVideoWrite)
	log.Warn().Str("call_id", "other").Err(errors.New("relay recv: other-call")).Msg("media ended")
	note("target", "first authenticated peer SRTCP received")
	text := m.endText("target", p, "timeout")
	if live := m.waitingEvidence("target", true); live == "" || !strings.HasSuffix(text, live) ||
		m.waitingEvidence("other", true) != "" {
		t.Fatal("live evidence mismatched the bound call or differed from timeout evidence")
	}
	if !strings.Contains(text, "已向 WhatsApp 中继写入语音包") || !strings.Contains(text, "尚未观察到") ||
		strings.Contains(text, "sensitive") || strings.Contains(text, "target") {
		t.Fatalf("early/wrong-call evidence or identifier leak: %q", text)
	}
	note("target", firstVideoWrite)
	note("target", firstRelayMedia)
	text = m.endText("target", p, "")
	if !strings.Contains(text, "语音和视频包") || !strings.Contains(text, "已返回 RTP") ||
		!strings.Contains(text, "尚未得到可播放") {
		t.Fatalf("misreported wire and playback progress: %q", text)
	}
	select {
	case <-failures:
		t.Fatal("intermediate packet evidence ended the call")
	default:
	}
	for _, end := range []string{"busy", "reject", "server:403", "hangup"} {
		if got := m.endText("target", p, end); got != p.endText(end) {
			t.Fatalf("overrode a specific end reason: %q", got)
		}
	}
	p.videoReceived = true
	if got := m.endText("target", p, ""); got != p.endText("") {
		t.Fatalf("already-received media was treated as still connecting: %q", got)
	}
	p.videoReceived = false
	log.Warn().Str("call_id", "target").Err(errors.New("relay recv: sensitive")).Msg("media ended")
	if m.waitingEvidence("target", true) != "" {
		t.Fatal("live progress text could replace a pending terminal failure")
	}
	if got := m.endText("target", p, "timeout"); got != transportFailureText("relay recv: sensitive") {
		t.Fatal("terminal worker failure lost to a simultaneous deadline")
	}
	m.beginDial()
	m.bindCall("fresh")
	if strings.Contains(m.endText("fresh", p, "timeout"), "已返回 RTP") {
		t.Fatal("previous call leaked into next call")
	}
	p.videoCall = false
	note("fresh", firstAudioWrite)
	note("fresh", firstRelayMedia)
	if got := m.endText("fresh", p, "timeout"); !strings.Contains(got, "等待对方语音超时") ||
		!strings.Contains(got, "已返回 RTP") || strings.Contains(got, "视频") {
		t.Fatalf("voice-only call diagnostics: %q", got)
	}
}

func TestRelayProgressWaitsForAnObservedMediaConnection(t *testing.T) {
	var m transportMonitor
	m.beginDial()
	m.bindCall("active")
	log := zerolog.New(&m)
	log.Info().Str("call_id", "previous").Msg(mediaStarting)
	log.Info().Msg(mediaStarting)
	if got := m.waitingEvidence("active", false); got != "声桥尚未确认 WhatsApp 媒体连接已启动。" {
		t.Fatalf("no scoped media startup: %q", got)
	}
	log.Info().Str("call_id", "active").Msg(mediaStarting)
	if got := m.waitingEvidence("active", false); got != "声桥已开始连接 WhatsApp 媒体中继，尚未确认通道已打开。" {
		t.Fatalf("connecting to relay: %q", got)
	}
	log.Info().Str("call_id", "active").Msg(allocationWrite)
	log.Info().Msg(firstControl)
	log.Info().Str("call_id", "previous").Msg(firstControl)
	if got := m.waitingEvidence("active", false); got != "媒体通道已打开。声桥已向中继发送线路申请，尚未观察到返回的通话控制包。" {
		t.Fatalf("local allocation write is not a reply: %q", got)
	}
	log.Info().Str("call_id", "active").Msg(firstAudioWrite)
	if got := m.waitingEvidence("active", false); got != "本机已向 WhatsApp 中继写入语音包。尚未观察到中继返回的通话控制包或对方的语音包。线路通知和传输通知均尚无回执。" {
		t.Fatalf("audio written without observed control or incoming media: %q", got)
	}
	log.Info().Str("call_id", "active").Msg(firstControl)
	if got := m.waitingEvidence("active", false); got != "本机已向 WhatsApp 中继写入语音包。中继已返回通话控制包，声桥尚未收到对方的语音包。线路通知和传输通知均尚无回执。" {
		t.Fatalf("control receipt is not audio receipt: %q", got)
	}
	log.Info().Str("call_id", "active").Msg(firstRelayMedia)
	if got := m.waitingEvidence("active", false); !strings.Contains(got, "中继已返回 RTP 数据") || strings.Contains(got, "尚未收到") {
		t.Fatalf("incoming classified media must supersede earlier waiting messages: %q", got)
	}
}

func TestCallerNoticeEvidenceUsesOnlyLatestAttemptOfEachKind(t *testing.T) {
	var m transportMonitor
	m.beginDial()
	log := zerolog.New(&m)
	note := func(call, message string, seq uint64) {
		log.Info().Str("call_id", call).Uint64("notice_seq", seq).Str("error", "private").Msg(message)
	}
	note("active", "caller relaylatency acknowledged", 1)
	m.bindCall("active")
	note("active", firstAudioWrite, 0)
	check := func(want string) {
		t.Helper()
		got := m.waitingEvidence("active", false)
		if !strings.Contains(got, want) || strings.Contains(got, "private") {
			t.Fatalf("got %q, missing %q or unexpected data", got, want)
		}
	}
	check("线路通知已收到确认回执，传输通知尚无回执")
	note("active", "caller relaylatency pending", 2)
	note("active", "caller relaylatency rejected", 1) // Late answer for primary after fallback.
	note("active", "caller transport notice send failed", 1)
	note("other", "caller transport acknowledged", 2)
	check("线路通知尚无回执，传输通知发送失败")
	note("active", "caller relay notice send failed", 2)
	note("active", "caller transport pending", 2)
	note("active", "caller transport rejected", 0)
	check("线路通知发送失败，传输通知尚无回执")
	note("active", "caller relaylatency rejected", 2)
	note("active", "caller relaylatency pending", 2) // Same attempt cannot revert to pending.
	note("active", "caller transport rejected", 2)
	check("线路通知和传输通知均已收到拒绝回执")
	note("active", "caller transport pending", 3)
	note("active", "caller transport acknowledged", 3)
	note("active", "caller transport notice send failed", 3)
	check("线路通知已收到拒绝回执，传输通知已收到确认回执")
	note("active", firstRelayMedia, 0)
	if got := m.waitingEvidence("active", false); strings.Contains(got, "线路通知") {
		t.Fatalf("old signaling status obscured newly received media: %q", got)
	}
}

func TestRelayWriteFailuresNameOnlyTheLocalSendStage(t *testing.T) {
	for prefix, stage := range map[string]string{
		"relay send audio:": "语音包", "relay send consent:": "通话控制包",
		"relay send allocation:": "线路申请", "allocate send:": "线路申请",
	} {
		got := transportFailureText(prefix + " private-details")
		if !strings.Contains(got, "发送"+stage+"失败") || strings.Contains(got, "private") {
			t.Errorf("wrong or unsafe send stage: %q", got)
		}
	}
}

func TestOpusHintOnlyForExplicitCurrentCallSelectionWithoutPlayableMedia(t *testing.T) {
	var m transportMonitor
	_, stop := m.listen()
	defer stop()
	m.beginDial()
	log := zerolog.New(&m)
	report := func(id, name string) {
		log.Info().Str("call_id", id).Str("codec", name).Msg(selectedCodec)
	}
	call := outboundProgress{accepted: true, translationReady: true}
	check := func(p outboundProgress, reason string, wantOpus bool) {
		t.Helper()
		got := m.endText("test", p, reason)
		if strings.Contains(got, "Opus") != wantOpus || strings.Contains(got, "private-fixture") {
			t.Fatalf("wrong codec hint or unfiltered provider data: %q", got)
		}
	}
	report("other", "opus")
	m.bindCall("test")
	check(call, "timeout", false)
	report("test", "opus")
	check(call, "", true)
	check(call, "timeout", true)
	check(call, "busy", false)
	check(outboundProgress{accepted: true}, "timeout", false)
	check(outboundProgress{translationReady: true}, "timeout", false)
	check(outboundProgress{accepted: true, translationReady: true, audioReceived: true}, "timeout", false)
	report("test", "mlow")
	check(call, "timeout", false)
	report("test", "opus")
	report("test", "unknown-private-fixture")
	check(call, "timeout", false)
}
