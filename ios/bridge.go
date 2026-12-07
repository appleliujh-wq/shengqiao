package main

import (
	"bytes"
	"context"
	"database/sql"
	"embed"
	"encoding/binary"
	"encoding/json"
	"errors"
	"html/template"
	"io"
	"net"
	"net/http"
	"net/url"
	"path/filepath"
	"regexp"
	"sync"
	"sync/atomic"
	"time"

	"github.com/coder/websocket"
	_ "github.com/mattn/go-sqlite3"
	wa "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/store/sqlstore"
	"github.com/polymorfa/hypermeow/types"
	"github.com/polymorfa/hypermeow/types/events"
	mc "github.com/purpshell/meowcaller"
)

//go:embed ui/*
var assets embed.FS
var number = regexp.MustCompile(`^[1-9][0-9]{6,14}$`)

type hub struct {
	sessionMu     sync.Mutex
	mu            sync.Mutex
	sessionDone   <-chan struct{}
	cancelSession context.CancelFunc
	pairMu        sync.Mutex
	wa            *wa.Client
	phone         *mc.Client
	transport     transportMonitor
	directory     *directory
}
type event struct {
	Kind string `json:"kind"`
	Text string `json:"text"`
}

func serve(dir string) (string, error) {
	tmpl, e := template.ParseFS(assets, "ui/index.html")
	if e != nil {
		return "", e
	}
	var page bytes.Buffer
	if e = tmpl.Execute(&page, customerLanguages); e != nil {
		return "", e
	}
	dbURL := url.URL{Scheme: "file", Path: filepath.Join(dir, "linked-device.sqlite"), RawQuery: "_foreign_keys=on&_busy_timeout=5000"}
	conn, e := sql.Open("sqlite3", dbURL.String())
	if e != nil {
		return "", e
	}
	db := sqlstore.NewWithDB(conn, "sqlite3", nil)
	if e = db.Upgrade(context.Background()); e != nil {
		conn.Close()
		return "", e
	}
	dev, e := db.GetFirstDevice(context.Background())
	if e != nil {
		conn.Close()
		return "", e
	}
	w := wa.NewClient(dev, nil)
	book, e := newDirectory(conn, w)
	if e != nil {
		conn.Close()
		return "", e
	}
	h := &hub{wa: w, directory: book}
	h.phone = mc.NewClient(w, h.transport.option())
	l, e := net.Listen("tcp4", "127.0.0.1:0")
	if e != nil {
		conn.Close()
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
		content := page.Bytes()
		switch r.URL.Path {
		case "/":
			rw.Header().Set("Content-Type", "text/html; charset=utf-8")
		case "/app.js":
			content, _ = assets.ReadFile("ui/app.js")
			rw.Header().Set("Content-Type", "text/javascript")
		default:
			http.NotFound(rw, r)
			return
		}
		rw.Header().Set("Cache-Control", "no-store")
		rw.Header().Set("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'unsafe-inline'; connect-src ws://"+l.Addr().String()+"; media-src blob: 'self'; frame-ancestors 'none'")
		rw.Write(content)
	})
	mux.HandleFunc("/bridge", func(rw http.ResponseWriter, r *http.Request) {
		if r.Host != l.Addr().String() || r.Header.Get("Origin") != origin || r.URL.Query().Get("ticket") != secret {
			http.Error(rw, "Forbidden", 403)
			return
		}
		sock, e := websocket.Accept(rw, r, nil)
		if e != nil {
			return
		}
		defer sock.CloseNow()
		sock.SetReadLimit(2 << 20)
		// A restored WebView may have lost its old socket before the server
		// notices. Retire that session and its media before taking new calls.
		ctx, cancel := context.WithCancel(r.Context())
		h.mu.Lock()
		if h.cancelSession != nil {
			h.cancelSession()
		}
		h.cancelSession, h.sessionDone = cancel, ctx.Done()
		h.mu.Unlock()
		defer func() {
			cancel()
			h.mu.Lock()
			if h.sessionDone == ctx.Done() {
				h.cancelSession, h.sessionDone = nil, nil
			}
			h.mu.Unlock()
		}()
		h.sessionMu.Lock()
		defer h.sessionMu.Unlock()
		if ctx.Err() == nil {
			h.session(ctx, sock)
		}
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
		if err := requestPhoneLink(ctx, h.wa, num, notify); err != nil {
			h.wa.Disconnect()
			return err
		}
	} else if e := h.wa.Connect(); e != nil {
		return pairingError("重新连接", e)
	}
	tick := time.NewTicker(200 * time.Millisecond)
	defer tick.Stop()
	for !h.wa.IsLoggedIn() {
		select {
		case <-ctx.Done():
			return pairingError("等待关联设备上线", ctx.Err())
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
	languages, _ := json.Marshal(struct {
		Kind      string         `json:"kind"`
		Languages []callLanguage `json:"languages"`
	}{"languages", customerLanguages})
	send(websocket.MessageText, languages)
	var call *mc.Call
	var out, in *speech
	var probe pendingSpeechTest
	var progress outboundProgress
	var deadline <-chan time.Time
	var mediaUpdate <-chan time.Time
	var lastMediaEvidence string
	var reconnectDeadline <-chan time.Time
	var pendingTranslation <-chan callSpeechDirection
	var speechKey string
	var callLanguageSetting callLanguage
	var incomingPCM chan []byte
	var translated *frameSource
	var peerVideo *pickupVideo
	callEvents := make(chan event, 8)
	transportFailures, stopTransport := h.transport.listen()
	defer stopTransport()
	signal := func(kind, reason string) {
		select {
		case callEvents <- event{kind, reason}:
		case <-ctx.Done():
		}
	}
	var failOnce sync.Once
	failTranslation := func(detail string) {
		failOnce.Do(func() { signal("translationFailed", detail) })
	}
	defer func() {
		cancel()
		probe.stop()
		if call != nil && call.State() != mc.CallPhaseEnded {
			call.Hangup()
		}
		if translated != nil {
			translated.Close()
		}
		if out != nil {
			out.conn.CloseNow()
		}
		if in != nil {
			in.conn.CloseNow()
		}
	}()
	account := func() string { return h.wa.Store.GetJID().ToNonAD().String() }
	var pairing atomic.Bool
	startPairing := func(num string) {
		if !pairing.CompareAndSwap(false, true) {
			return
		}
		go func() {
			defer pairing.Store(false)
			// A previous WebView can still be releasing its pairing operation.
			h.pairMu.Lock()
			defer h.pairMu.Unlock()
			if ctx.Err() != nil {
				return
			}
			p, stop := context.WithTimeout(ctx, 2*time.Minute)
			defer stop()
			if err := h.pair(p, num, notify); err != nil {
				notify("error", err.Error())
			} else {
				notify("account", account())
				notify("linked", "WhatsApp 已连接")
			}
		}()
	}
	linkEvents := make(chan any, 8)
	handler := h.wa.AddEventHandler(func(e any) {
		switch e.(type) {
		case *events.Connected, *events.Disconnected, *events.StreamReplaced, *events.LoggedOut, *events.CallPreAccept:
			select {
			case linkEvents <- e:
			case <-ctx.Done():
			}
		}
	})
	defer func() {
		cancel()
		h.wa.RemoveEventHandler(handler)
	}()
	notify("account", account())
	if h.wa.IsLoggedIn() {
		notify("linked", "测试号已连接")
	} else if !h.wa.Store.GetJID().IsEmpty() {
		notify("offline", "正在重新连接已关联的 WhatsApp 账号")
		startPairing("")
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
				if json.Unmarshal(b, &control) == nil {
					switch control.Cmd {
					case "end":
						notify("ended", "已挂断")
						return
					case "ping":
						notify("pong", "")
						continue
					}
				}
			}
			select {
			case incoming <- message{typ, b}:
			case <-ctx.Done():
				return
			}
		}
	}()
	revoked := false
	for {
		var msg message
		select {
		case msg = <-incoming:
		case <-mediaUpdate:
			mediaUpdate = nil
			if call != nil && progress.canSend() && !progress.live {
				evidence := h.transport.waitingEvidence(call.ID(), progress.videoCall)
				if reconnectDeadline == nil && evidence != "" && evidence != lastMediaEvidence {
					notify("status", "对方已接听，双向翻译已就绪。"+evidence)
					lastMediaEvidence = evidence
				}
				mediaUpdate = time.After(4 * time.Second)
			}
			continue
		case failure := <-transportFailures:
			if call != nil && failure.callID == call.ID() && call.State() != mc.CallPhaseEnded {
				notify("ended", failure.reason)
				return
			}
			continue
		case <-reconnectDeadline:
			reconnectDeadline = nil
			if !h.wa.IsConnected() || !h.wa.IsLoggedIn() {
				notify("ended", "WhatsApp 信令连接中断后未能恢复，通话已结束。")
				return
			}
			continue
		case <-deadline:
			notify("ended", h.transport.endText(call.ID(), progress, "timeout"))
			return
		case result := <-pendingTranslation:
			label := callLanguageSetting.Name + " → 普通话"
			if result.outgoing {
				label = "普通话 → " + callLanguageSetting.Name
			}
			if result.err != nil {
				notify("error", "对方已接听，但 "+label+" 翻译未能启动。"+result.err.Error())
				return
			}
			failed := func(detail string) { failTranslation(label + "：" + detail) }
			if result.outgoing {
				out = result.session
				out.run(ctx, translated.push, func(s string) { notify("out", s) }, failed)
			} else {
				in = result.session
				in.input = incomingPCM
				in.run(ctx, func(b []byte) { send(websocket.MessageBinary, append([]byte{1}, b...)) }, func(s string) { notify("in", s) }, failed)
			}
			if out == nil || in == nil {
				continue
			}
			pendingTranslation = nil
			progress.translationReady = true
			if !progress.audioReceived && !progress.videoReceived {
				mediaUpdate = time.After(4 * time.Second)
			}
			if progress.markLive(notify) {
				deadline = nil
			} else if progress.videoCall {
				notify("sendReady", "对方已接听，翻译已就绪，正在等待对方的语音或视频。")
			} else {
				notify("sendReady", "对方已接听，翻译已就绪。你可以先说话，正在等待对方语音。")
			}
			continue
		case ev := <-callEvents:
			switch ev.Kind {
			case "ended":
				notify("ended", h.transport.endText(call.ID(), progress, ev.Text))
				return
			case "translationFailed":
				notify("error", ev.Text+"，本次通话已结束。")
				return
			case "peerVideo":
				// Authenticated, reassembled remote video is an inbound media
				// signal even if the other phone keeps its microphone muted.
				progress.videoReceived = true
				if progress.markLive(notify) {
					deadline = nil
				}
			case "accepted", "media":
				if progress.accept(ev.Kind == "media", notify) {
					deadline = time.After(mediaWait)
					pendingTranslation = connectCallSpeech(ctx, astEndpoint, speechKey, callLanguageSetting)
					speechKey = ""
					if peerVideo != nil {
						peerVideo.release()
					}
				}
				if progress.markLive(notify) {
					deadline = nil
				}
			}
			continue
		case e := <-linkEvents:
			switch ev := e.(type) {
			case *events.CallPreAccept:
				if call != nil && ev.CallID == call.ID() {
					progress.deviceReceipt(notify)
				}
				continue
			case *events.Connected:
				reconnectDeadline = nil
				revoked = false
				notify("account", account())
				notify("linked", "WhatsApp 已连接")
			case *events.LoggedOut:
				revoked = true
				notify("account", "")
				notify("offline", "WhatsApp 已解除本机的设备关联")
			default:
				if account() != "" && !revoked {
					notify("offline", "WhatsApp 连接中断，可查看已同步的联系人")
				}
				if _, transient := e.(*events.Disconnected); transient && call != nil {
					// The media relay has its own connection. Give the WhatsApp
					// client time to reconnect its signaling WebSocket.
					if reconnectDeadline == nil {
						reconnectDeadline = time.After(30 * time.Second)
						notify("status", "WhatsApp 信令连接暂时中断，正在等待恢复。")
					}
					continue
				}
			}
			if _, online := e.(*events.Connected); !online && call != nil {
				notify("ended", "WhatsApp 连接已断开，通话已结束")
				return
			}
			continue
		case <-h.directory.changed:
			if h.wa.IsLoggedIn() {
				notify("contactsChanged", "")
			}
			continue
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
				if !progress.canSend() {
					continue
				}
				select {
				case out.input <- b[1:]:
				default:
					notify("error", "上行音频积压，请重拨")
					return
				}
			case 2:
				progress.sendVideo(b[1:], call.SendVideoWithDuration, notify)
			}
			continue
		}
		var q struct{ Cmd, ID, Number, Target, Key, Mode, Language string }
		if json.Unmarshal(b, &q) != nil {
			continue
		}
		switch q.Cmd {
		case "testSpeech":
			probe.start(ctx, astEndpoint, q.ID, q.Key, q.Language, call != nil, send)
		case "cancelSpeechTest":
			if q.ID == probe.id {
				probe.stop()
			}
		case "contacts":
			owner := account()
			if owner == "" || revoked || h.wa.Store.Contacts == nil {
				notify("contactsError", "请先关联 WhatsApp 测试号")
				continue
			}
			readCtx, stop := context.WithTimeout(ctx, 10*time.Second)
			contacts, err := h.directory.list(readCtx)
			stop()
			if err != nil {
				notify("contactsError", "读取本机已同步的联系人失败，请稍后刷新")
				continue
			}
			payload, err := json.Marshal(struct {
				Kind     string    `json:"kind"`
				Account  string    `json:"account"`
				Contacts []contact `json:"contacts"`
			}{"contacts", owner, contacts})
			if err == nil {
				send(websocket.MessageText, payload)
			}
		case "pair":
			if call == nil {
				startPairing(q.Number)
			}
		case "dial":
			owner := h.wa.Store.GetJID()
			target := dialTarget(q.Target, q.Number)
			if call != nil || revoked || target.IsEmpty() || q.Key == "" || !h.wa.IsLoggedIn() || !h.wa.IsConnected() {
				notify("error", "检查测试号、对方号码及火山 Key")
				continue
			}
			if q.Mode != "" && q.Mode != "video" && q.Mode != "audio" {
				notify("error", "请选择语音或视频通话")
				continue
			}
			video := q.Mode != "audio"
			language, ok := customerLanguage(q.Language)
			if !ok {
				notify("error", "请选择列表中的客户语言后重拨")
				continue
			}
			notify("status", "正在确认双向翻译服务")
			if err := probe.verifyForDial(ctx, astEndpoint, q.Key, language); err != nil {
				notify("error", "翻译服务未就绪，尚未向对方发出邀请。"+err.Error())
				continue
			}
			notify("status", "正在向 WhatsApp 申请呼叫并发送邀请")
			dialCtx, end := context.WithTimeout(ctx, 25*time.Second)
			h.transport.beginDial()
			call, e = h.phone.CallWithOptions(dialCtx, target.String(), mc.CallOptions{Video: video})
			end()
			if e != nil {
				notify("error", callDialError(e))
				continue
			}
			c := call
			h.transport.bindCall(c.ID())
			progress.videoCall = video
			deadline = time.After(inviteWait)
			speechKey, callLanguageSetting = q.Key, language
			c.OnEnd(func(reason string) { signal("ended", reason) })
			c.OnPeerAccept(func() { signal("accepted", "") })
			c.OnReady(func() { signal("media", "") })
			// Only OnPeerAccept replays transitions that preceded registration.
			switch c.State() {
			case mc.CallPhaseEnded:
				// Reconcile a termination that predated listener registration.
				// Prefer a specific reason already queued by OnEnd.
				signal("ended", "")
				continue
			case mc.CallPhaseActive:
				signal("media", "")
			}
			incomingPCM = make(chan []byte, int(mediaWait/time.Millisecond)*mc.SampleRate/(1000*mc.FrameSamples))
			translated = attachCallAudio(c, incomingPCM, func() { failTranslation("接收对方语音的缓冲区已满") })
			if video {
				peerVideo = &pickupVideo{forward: func(b []byte) { send(websocket.MessageBinary, append([]byte{2}, b...)) }}
				var first sync.Once
				c.ReceiveVideo(mc.VideoSinkFunc(func(b []byte) {
					if len(b) > 0 {
						first.Do(func() { signal("peerVideo", "") })
						peerVideo.receive(b)
					}
				}))
				c.OnVideoKeyframeRequest(func() { notify("keyframe", "") })
			}
			notify("dialing", "呼叫邀请已发出，等待对方设备回执")
			go h.directory.remember(owner, []chatRow{{jid: target, last: time.Now().Unix()}})
		default:
			notify("error", "不支持的操作")
		}
	}
}
