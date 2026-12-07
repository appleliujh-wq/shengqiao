package main

import (
	"context"
	"encoding/binary"
	"regexp"
	"strings"
	"time"

	"github.com/coder/websocket"
	mc "github.com/purpshell/meowcaller"
)

const (
	inviteWait = 60 * time.Second
	mediaWait  = 45 * time.Second
)

// No relay/server event on its own proves that a recipient received an invitation.
type outboundProgress struct {
	deviceReplied    bool
	accepted         bool
	mediaReady       bool
	translationReady bool
	live             bool
}

func (p *outboundProgress) deviceReceipt(notify func(string, string)) {
	if !p.deviceReplied && !p.accepted {
		notify("ringing", "已收到对方 WhatsApp 设备回执，等待接听")
	}
	p.deviceReplied = true
}

func (p *outboundProgress) accept(media bool, notify func(string, string)) (first bool) {
	p.mediaReady = p.mediaReady || media
	if p.accepted {
		return false
	}
	p.accepted = true
	if media {
		notify("accepted", "已收到对方媒体，正在连接双向翻译")
	} else {
		notify("accepted", "对方已接听，正在连接双向翻译")
	}
	return true
}

func (p *outboundProgress) canSend() bool { return p.accepted && p.translationReady }

func (p *outboundProgress) markLive(notify func(string, string)) bool {
	if p.live || !p.mediaReady || !p.canSend() {
		return false
	}
	p.live = true
	notify("live", "通话已接通，双向翻译已就绪")
	return true
}

func (p *outboundProgress) timeoutText() string {
	switch {
	case p.accepted && !p.mediaReady:
		return "对方已接听，但 WhatsApp 语音线路未确认连通，等待超时。"
	case p.accepted:
		return "对方已接听且已收到语音，但双向翻译未能及时就绪，通话已结束。"
	case p.deviceReplied:
		return "已收到对方设备回执，等待接听超时，通话已结束。"
	default:
		return "等待超时，未收到对方 WhatsApp 设备的接收回执。请核对双方账号，并用官方 WhatsApp 测试。"
	}
}

var serverCallCode = regexp.MustCompile(`^server:([0-9]{1,8})$`)

func (p *outboundProgress) endText(reason string) string {
	if code := serverCallCode.FindStringSubmatch(reason); code != nil {
		return "WhatsApp 服务器拒绝了呼叫（代码 " + code[1] + "）。"
	}
	switch strings.ToLower(reason) {
	case "rejected", "reject", "declined":
		return "对方拒绝了通话。"
	case "busy":
		return "对方正忙，通话已结束。"
	case "timeout", "timed_out":
		return p.timeoutText()
	}
	switch {
	case p.accepted && !p.mediaReady:
		return "对方已接听，通话在收到第一段 WhatsApp 语音前结束。"
	case p.accepted:
		return "通话已结束。"
	case p.deviceReplied:
		return "对方设备已回应，通话在接听前结束。"
	default:
		return "呼叫已结束，尚未收到对方设备的接收回执。"
	}
}

type callSpeechDirection struct {
	outgoing bool
	session  *speech
	err      error
}

// Each direction can begin its paced upload as soon as the provider admits
// it, even if the other direction is still negotiating. The receiver owns
// delivered sockets; cancellation closes any socket it never received.
func connectCallSpeech(ctx context.Context, endpoint, key string, language callLanguage) <-chan callSpeechDirection {
	result := make(chan callSpeechDirection)
	open := func(from, to string) {
		s, err := openSpeech(ctx, endpoint, key, from, to)
		select {
		case result <- callSpeechDirection{from == "zh", s, err}:
		case <-ctx.Done():
			if s != nil {
				s.conn.CloseNow()
			}
		}
	}
	go open("zh", language.Code)
	go open(language.Code, "zh")
	return result
}

// Buffer the first words after pickup while the short-lived provider sessions open.
func attachCallMedia(c *mc.Call, video bool, incoming chan []byte, fail func(), notify func(string, string), send func(websocket.MessageType, []byte)) *frameSource {
	src := &frameSource{}
	c.Play(src)
	c.Receive(mc.SinkFunc(func(a []float32) {
		pcm := make([]byte, len(a)*2)
		for i, v := range a {
			binary.LittleEndian.PutUint16(pcm[i*2:], uint16(int16(max(float32(-1), min(float32(.999969), v))*32768)))
		}
		select {
		case incoming <- pcm:
		default:
			fail()
		}
	}))
	if video {
		c.ReceiveVideo(mc.VideoSinkFunc(func(b []byte) { send(websocket.MessageBinary, append([]byte{2}, b...)) }))
		c.OnVideoKeyframeRequest(func() { notify("keyframe", "") })
	}
	return src
}
