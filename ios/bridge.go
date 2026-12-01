package main

import (
	"context"
	"embed"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"path/filepath"
	"regexp"
	"sync"
	"time"

	"github.com/coder/websocket"
	_ "github.com/mattn/go-sqlite3"
	wa "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/store/sqlstore"
	"github.com/polymorfa/hypermeow/types"
	mc "github.com/purpshell/meowcaller"
)

//go:embed ui/*
var assets embed.FS
var number = regexp.MustCompile(`^[1-9][0-9]{6,14}$`)

type hub struct {
	mu     sync.Mutex
	wa     *wa.Client
	phone  *mc.Client
	active bool
}
type event struct {
	Kind string `json:"kind"`
	Text string `json:"text"`
}

func serve(dir string) (string, error) {
	dbURL := url.URL{Scheme: "file", Path: filepath.Join(dir, "linked-device.sqlite"), RawQuery: "_foreign_keys=on&_busy_timeout=5000"}
	db, e := sqlstore.New(context.Background(), "sqlite3", dbURL.String(), nil)
	if e != nil {
		return "", e
	}
	dev, e := db.GetFirstDevice(context.Background())
	if e != nil {
		return "", e
	}
	w := wa.NewClient(dev, nil)
	h := &hub{wa: w, phone: mc.NewClient(w)}
	l, e := net.Listen("tcp4", "127.0.0.1:0")
	if e != nil {
		return "", e
	}
	origin := "http://" + l.Addr().String()
	secret := nonce() + nonce()
	mux := http.NewServeMux()
	mux.HandleFunc("/", func(rw http.ResponseWriter, r *http.Request) {
		if r.Host != l.Addr().String() {
			http.Error(rw, "Forbidden", 403)
			return
		}
		name := "ui/index.html"
		if r.URL.Path == "/app.js" {
			name = "ui/app.js"
		} else if r.URL.Path != "/" {
			http.NotFound(rw, r)
			return
		}
		b, _ := assets.ReadFile(name)
		rw.Header().Set("Cache-Control", "no-store")
		rw.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src ws://"+l.Addr().String()+"; media-src blob: 'self'; frame-ancestors 'none'")
		if name == "ui/app.js" {
			rw.Header().Set("Content-Type", "text/javascript")
		} else {
			rw.Header().Set("Content-Type", "text/html; charset=utf-8")
		}
		rw.Write(b)
	})
	mux.HandleFunc("/bridge", func(rw http.ResponseWriter, r *http.Request) {
		if r.Host != l.Addr().String() || r.Header.Get("Origin") != origin || r.URL.Query().Get("ticket") != secret {
			http.Error(rw, "Forbidden", 403)
			return
		}
		h.mu.Lock()
		if h.active {
			h.mu.Unlock()
			http.Error(rw, "busy", 409)
			return
		}
		h.active = true
		h.mu.Unlock()
		defer func() { h.mu.Lock(); h.active = false; h.mu.Unlock() }()
		sock, e := websocket.Accept(rw, r, nil)
		if e != nil {
			return
		}
		defer sock.CloseNow()
		sock.SetReadLimit(2 << 20)
		h.session(r.Context(), sock)
	})
	go http.Serve(l, mux)
	return origin + "/#" + secret, nil
}
func (h *hub) pair(ctx context.Context, num string, notify func(string, string)) error {
	if h.wa.IsConnected() && h.wa.IsLoggedIn() {
		return nil
	}
	h.wa.Disconnect()
	if h.wa.Store.ID == nil {
		if !number.MatchString(num) {
			return errors.New("输入带国家区号的测试号，只填数字")
		}
		qr, e := h.wa.GetQRChannel(ctx)
		if e != nil {
			return e
		}
		if e = h.wa.Connect(); e != nil {
			return errors.New("无法连接 WhatsApp")
		}
		issued := false
		for ev := range qr {
			if ev.Event == "code" && !issued {
				code, e := h.wa.PairPhone(ctx, num, true, wa.PairClientChrome, "Chrome (Mac OS)")
				if e != nil {
					return errors.New("无法生成关联码")
				}
				notify("code", code)
				issued = true
			}
			if ev.Event == "success" {
				break
			}
			if ev.Event == "timeout" || ev.Event == "error" {
				return errors.New("关联超时或失败，请重试")
			}
		}
	} else if e := h.wa.Connect(); e != nil {
		return errors.New("无法连接已关联设备")
	}
	tick := time.NewTicker(200 * time.Millisecond)
	defer tick.Stop()
	for !h.wa.IsLoggedIn() {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-tick.C:
		}
	}
	if h.wa.Store.PushName == "" {
		h.wa.Store.PushName = "Shengqiao"
	}
	h.wa.SendPresence(ctx, types.PresenceAvailable)
	return nil
}

type frameSource struct {
	mu     sync.Mutex
	buf    []byte
	closed bool
}

func (s *frameSource) push(b []byte) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if !s.closed && len(s.buf)+len(b) < 16000*2*30 {
		s.buf = append(s.buf, b...)
	}
}
func (s *frameSource) ReadFrame() ([]float32, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return nil, io.EOF
	}
	a := make([]float32, mc.FrameSamples)
	n := min(len(a), len(s.buf)/2)
	for i := 0; i < n; i++ {
		a[i] = float32(int16(binary.LittleEndian.Uint16(s.buf[2*i:]))) / 32768
	}
	s.buf = s.buf[n*2:]
	return a, nil
}
func (s *frameSource) Close() error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.closed = true
	s.buf = nil
	return nil
}
func (h *hub) session(parent context.Context, ws *websocket.Conn) {
	ctx, cancel := context.WithCancel(parent)
	defer cancel()
	var writes sync.Mutex
	send := func(typ websocket.MessageType, b []byte) {
		writes.Lock()
		defer writes.Unlock()
		t, stop := context.WithTimeout(ctx, 3*time.Second)
		defer stop()
		if ws.Write(t, typ, b) != nil {
			cancel()
		}
	}
	notify := func(kind, msg string) { b, _ := json.Marshal(event{kind, msg}); send(websocket.MessageText, b) }
	var call *mc.Call
	var out, in *speech
	defer func() {
		cancel()
		if call != nil {
			call.Hangup()
		}
		if out != nil {
			out.conn.CloseNow()
		}
		if in != nil {
			in.conn.CloseNow()
		}
	}()
	var pairing bool
	var pairMu sync.Mutex
	if h.wa.IsConnected() && h.wa.IsLoggedIn() {
		notify("linked", "测试号已连接")
	} else {
		notify("status", "请连接 WhatsApp 测试号")
	}
	type message struct {
		typ  websocket.MessageType
		body []byte
	}
	incoming := make(chan message, 8)
	go func() {
		defer cancel()
		for {
			typ, b, err := ws.Read(ctx)
			if err != nil {
				return
			}
			if typ == websocket.MessageText {
				var control struct{ Cmd string }
				if json.Unmarshal(b, &control) == nil && control.Cmd == "end" {
					notify("ended", "已挂断")
					return
				}
			}
			select {
			case incoming <- message{typ, b}:
			case <-ctx.Done():
				return
			}
		}
	}()
	for {
		var msg message
		select {
		case msg = <-incoming:
		case <-ctx.Done():
			return
		}
		typ, b := msg.typ, msg.body
		var e error
		if typ == websocket.MessageBinary {
			if len(b) < 2 || call == nil {
				continue
			}
			switch b[0] {
			case 1:
				select {
				case out.input <- b[1:]:
				default:
					notify("error", "上行音频积压，请重拨")
					return
				}
			case 2:
				if call.SendVideoWithDuration(b[1:], time.Second/15) != nil && ctx.Err() != nil {
					return
				}
			}
			continue
		}
		var q struct{ Cmd, Number, Key string }
		if json.Unmarshal(b, &q) != nil {
			continue
		}
		switch q.Cmd {
		case "pair":
			pairMu.Lock()
			if pairing || call != nil {
				pairMu.Unlock()
				continue
			}
			pairing = true
			pairMu.Unlock()
			go func(num string) {
				p, stop := context.WithTimeout(ctx, 2*time.Minute)
				defer stop()
				e := h.pair(p, num, notify)
				pairMu.Lock()
				pairing = false
				pairMu.Unlock()
				if e != nil {
					notify("error", e.Error())
				} else {
					notify("linked", "测试号已关联")
				}
			}(q.Number)
		case "dial":
			if call != nil || !number.MatchString(q.Number) || q.Key == "" || !h.wa.IsLoggedIn() {
				notify("error", "检查测试号、对方号码及火山 Key")
				continue
			}
			notify("status", "正在建立中西双向翻译")
			out, e = openSpeech(ctx, q.Key, "zh", "es")
			if e != nil {
				notify("error", e.Error())
				return
			}
			in, e = openSpeech(ctx, q.Key, "es", "zh")
			if e != nil {
				notify("error", e.Error())
				return
			}
			target := q.Number
			dialCtx, end := context.WithTimeout(ctx, 25*time.Second)
			call, e = h.phone.CallWithOptions(dialCtx, target, mc.CallOptions{Video: true})
			end()
			if e != nil {
				notify("error", "WhatsApp 视频拨号失败")
				return
			}
			c := call
			src := &frameSource{}
			c.Play(src)
			fail := func() {
				if ctx.Err() == nil {
					notify("error", "翻译连接中断，本次通话已结束")
					cancel()
				}
			}
			out.run(ctx, src.push, func(s string) { notify("out", s) }, fail)
			in.run(ctx, func(b []byte) { send(websocket.MessageBinary, append([]byte{1}, b...)) }, func(s string) { notify("in", s) }, fail)
			c.Receive(mc.SinkFunc(func(a []float32) {
				pcm := make([]byte, len(a)*2)
				for i, v := range a {
					binary.LittleEndian.PutUint16(pcm[i*2:], uint16(int16(max(float32(-1), min(float32(.999969), v))*32768)))
				}
				select {
				case in.input <- pcm:
				default:
					fail()
				}
			}))
			c.ReceiveVideo(mc.VideoSinkFunc(func(b []byte) { send(websocket.MessageBinary, append([]byte{2}, b...)) }))
			c.OnVideoKeyframeRequest(func() { notify("keyframe", "") })
			c.OnReady(func() { notify("live", "WhatsApp 媒体已接通") })
			c.OnEnd(func(string) { notify("ended", "通话已结束"); cancel() })
			notify("dialing", "已发起 WhatsApp 视频呼叫，等待对方接听")
		default:
			notify("error", "不支持的操作")
		}
	}
}
