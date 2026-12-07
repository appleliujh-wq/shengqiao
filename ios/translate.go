package main

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"time"

	"github.com/coder/websocket"
	"google.golang.org/protobuf/encoding/protowire"
)

func nonce() string {
	var b [16]byte
	if _, e := rand.Read(b[:]); e != nil {
		panic(e)
	}
	return hex.EncodeToString(b[:])
}
func integer(n protowire.Number, v uint64) []byte {
	return protowire.AppendVarint(protowire.AppendTag(nil, n, protowire.VarintType), v)
}
func field(n protowire.Number, b []byte) []byte {
	return protowire.AppendBytes(protowire.AppendTag(nil, n, protowire.BytesType), b)
}
func str(n protowire.Number, s string) []byte { return field(n, []byte(s)) }
func join(parts ...[]byte) []byte {
	var b []byte
	for _, p := range parts {
		b = append(b, p...)
	}
	return b
}
func request(id string, event uint64) []byte { return join(field(1, str(6, id)), integer(2, event)) }
func response(b []byte) (event uint64, data []byte, subtitle string, err error) {
	for len(b) > 0 {
		n, t, k := protowire.ConsumeTag(b)
		if k < 0 {
			return 0, nil, "", protowire.ParseError(k)
		}
		b = b[k:]
		size := protowire.ConsumeFieldValue(n, t, b)
		if size < 0 {
			return 0, nil, "", protowire.ParseError(size)
		}
		if n == 2 && t == protowire.VarintType {
			event, _ = protowire.ConsumeVarint(b)
		}
		if t == protowire.BytesType {
			v, _ := protowire.ConsumeBytes(b)
			if n == 3 {
				data = v
			}
			if n == 4 {
				subtitle = string(v)
			}
		}
		b = b[size:]
	}
	return
}

type speech struct {
	conn  *websocket.Conn
	id    string
	input chan []byte
}

type callLanguage struct {
	Code string `json:"code"`
	Name string `json:"name"`
}

var customerLanguages = []callLanguage{
	{"es", "西班牙语"}, {"en", "英语"}, {"ar", "阿拉伯语"}, {"ru", "俄语"},
	{"fr", "法语"}, {"pt", "葡萄牙语（巴西）"}, {"de", "德语"}, {"vi", "越南语"},
}

func customerLanguage(code string) (callLanguage, bool) {
	if code == "" {
		code = "es"
	} // Earlier clients only offered Spanish.
	for _, language := range customerLanguages {
		if language.Code == code {
			return language, true
		}
	}
	return callLanguage{}, false
}

const astEndpoint = "wss://openspeech.bytedance.com/api/v4/ast/v2/translate"

func speechHTTPFailure(status int) error {
	hint := "请稍后重试。"
	switch status {
	case http.StatusUnauthorized:
		hint = "请检查豆包语音 API Key 是否正确、有效。"
	case http.StatusForbidden, http.StatusPaymentRequired:
		hint = "请确认该 Key 有同声传译 2.0 权限，并检查账户可用额度。"
	case http.StatusTooManyRequests:
		hint = "请检查同传并发额度，结束其他会话后重试。"
	case http.StatusBadRequest:
		hint = "请检查所选语言及同传服务配置。"
	}
	return fmt.Errorf("火山引擎返回 HTTP %d。%s", status, hint)
}

// The provider's optional text may contain private request data. Only read
// the structured session ID and numeric status when reporting failures.
func speechStatus(frame []byte, sessionID string) (uint64, error) {
	var status uint64
	for len(frame) > 0 {
		n, typ, k := protowire.ConsumeTag(frame)
		if k < 0 {
			return 0, protowire.ParseError(k)
		}
		frame = frame[k:]
		size := protowire.ConsumeFieldValue(n, typ, frame)
		if size < 0 {
			return 0, protowire.ParseError(size)
		}
		if n == 1 && typ == protowire.BytesType {
			meta, _ := protowire.ConsumeBytes(frame)
			for len(meta) > 0 {
				field, tagType, head := protowire.ConsumeTag(meta)
				if head < 0 {
					return 0, protowire.ParseError(head)
				}
				meta = meta[head:]
				length := protowire.ConsumeFieldValue(field, tagType, meta)
				if length < 0 {
					return 0, protowire.ParseError(length)
				}
				switch {
				case field == 1 && tagType == protowire.BytesType:
					id, _ := protowire.ConsumeString(meta)
					if id != "" && id != sessionID {
						return 0, errors.New("火山引擎返回了其他会话的响应，请重试。")
					}
				case field == 3 && tagType == protowire.VarintType:
					status, _ = protowire.ConsumeVarint(meta)
				}
				meta = meta[length:]
			}
		}
		frame = frame[size:]
	}
	return status, nil
}

func checkSpeechStart(frame []byte, sessionID string) error {
	event, _, _, err := response(frame)
	status, metaErr := speechStatus(frame, sessionID)
	if err != nil || metaErr != nil {
		return errors.New("无法识别火山引擎的会话响应，请重试。")
	}
	if status != 0 && status != 20000000 {
		return fmt.Errorf("火山引擎拒绝启动同传（服务码 %d），请检查服务配置或稍后重试。", status)
	}
	if event != 150 {
		return fmt.Errorf("火山引擎未确认同传会话（事件 %d），请稍后重试。", event)
	}
	return nil
}

func speechNetworkFailure(ctx context.Context) error {
	switch ctx.Err() {
	case context.DeadlineExceeded:
		return errors.New("连接火山引擎超时，请检查网络后重试。")
	case context.Canceled:
		return errors.New("连接测试已取消。")
	}
	return errors.New("与火山引擎的连接失败，请检查网络后重试。")
}

func openSpeech(ctx context.Context, endpoint, key, from, to string) (*speech, error) {
	timeout, cancel := context.WithTimeout(ctx, 15*time.Second)
	defer cancel()
	h := http.Header{}
	h.Set("X-Api-Key", key)
	h.Set("X-Api-Resource-Id", "volc.service_type.10053")
	c, r, e := websocket.Dial(timeout, endpoint, &websocket.DialOptions{HTTPHeader: h})
	if e != nil {
		if r != nil {
			return nil, speechHTTPFailure(r.StatusCode)
		}
		return nil, speechNetworkFailure(timeout)
	}
	s := &speech{c, nonce(), make(chan []byte, 48)}
	opts := join(str(1, "s2s"), str(2, from), str(3, to))
	if to == "zh" {
		opts = join(opts, str(4, "zh_female_vv_uranus_bigtts"), str(8, "seed-tts-2.0"))
	}
	init := join(request(s.id, 100), field(4, join(str(4, "wav"), str(5, "raw"), integer(7, 16000), integer(8, 16), integer(9, 1))), field(5, join(str(4, "pcm"), integer(7, 16000))), field(6, opts))
	if e = c.Write(timeout, websocket.MessageBinary, init); e != nil {
		c.CloseNow()
		return nil, speechNetworkFailure(timeout)
	}
	typ, frame, e := c.Read(timeout)
	if e != nil {
		c.CloseNow()
		return nil, speechNetworkFailure(timeout)
	}
	if typ != websocket.MessageBinary {
		e = errors.New("火山引擎返回了无效的同传协议，请重试。")
	} else {
		e = checkSpeechStart(frame, s.id)
	}
	if e != nil {
		c.CloseNow()
		return nil, e
	}
	c.SetReadLimit(8 << 20)
	return s, nil
}

// AST expects an 80 ms PCM16 packet every 80 ms. WhatsApp delivers 60 ms
// frames, and a muted or still-connecting peer may deliver no frames.
const (
	speechPeriod = 80 * time.Millisecond
	speechBytes  = 16000 * 2 * 80 / 1000
)

func speechPacket(input <-chan []byte, remaining *[]byte) []byte {
	packet := make([]byte, speechBytes)
	for n := 0; n < len(packet); {
		if len(*remaining) == 0 {
			select {
			case b, ok := <-input:
				if !ok {
					return packet
				}
				*remaining = b
			default:
				return packet
			}
		}
		used := copy(packet[n:], *remaining)
		n += used
		*remaining = (*remaining)[used:]
	}
	return packet
}

func (s *speech) run(ctx context.Context, audio func([]byte), caption func(string), fail func(string)) {
	go func() {
		tick := time.NewTicker(speechPeriod)
		defer tick.Stop()
		var remaining []byte
		for {
			select {
			case <-ctx.Done():
				return
			case <-tick.C:
				b := speechPacket(s.input, &remaining)
				writeCtx, cancel := context.WithTimeout(ctx, 4*time.Second)
				err := s.conn.Write(writeCtx, websocket.MessageBinary, join(request(s.id, 200), field(4, field(14, b))))
				cancel()
				if err != nil {
					fail("向火山引擎发送音频失败")
					return
				}
			}
		}
	}()
	go func() {
		for {
			typ, b, e := s.conn.Read(ctx)
			if e != nil {
				fail("火山引擎连接中断")
				return
			}
			ev, d, t, e := response(b)
			if e != nil || typ != websocket.MessageBinary {
				fail("火山引擎返回了无效的响应")
				return
			}
			switch ev {
			case 352:
				if len(d)%2 == 0 {
					audio(d)
				}
			case 655:
				caption(t)
			case 51, 151, 152, 153:
				status, err := speechStatus(b, s.id)
				if err == nil && status != 0 && status != 20000000 {
					fail(fmt.Sprintf("火山引擎结束会话（服务码 %d）", status))
				} else {
					fail(fmt.Sprintf("火山引擎结束会话（事件 %d）", ev))
				}
				return
			}
		}
	}()
}
