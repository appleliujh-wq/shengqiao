package main

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"regexp"
	"strings"
	"time"

	"github.com/coder/websocket"
)

type directionResult struct {
	State   string `json:"state"`
	Message string `json:"message,omitempty"`
}

type speechTestResult struct {
	Kind     string          `json:"kind"`
	ID       string          `json:"id"`
	Language string          `json:"language"`
	Out      directionResult `json:"out"`
	In       directionResult `json:"in"`
	Done     bool            `json:"done"`
}

var speechTestID = regexp.MustCompile(`^[a-zA-Z0-9_-]{1,80}$`)

// Acknowledgements may arrive several seconds apart. Ping after both opens
// have returned so that an early SessionStarted followed by disconnection
// cannot qualify a dead channel. Reading also drives WebSocket control frames.
func (s *speech) confirmAndFinish(ctx context.Context) directionResult {
	readCtx, stopRead := context.WithCancel(ctx)
	readerDone := make(chan struct{})
	go func() {
		defer close(readerDone)
		defer stopRead()
		for {
			typ, frame, err := s.conn.Read(readCtx)
			if err != nil || typ != websocket.MessageBinary {
				return
			}
			ev, _, _, err := response(frame)
			if err != nil || ev == 51 || ev == 151 || ev == 152 || ev == 153 {
				return
			}
		}
	}()
	defer func() {
		stopRead()
		s.conn.CloseNow()
		<-readerDone
	}()
	pingCtx, stopPing := context.WithTimeout(readCtx, 2*time.Second)
	err := s.conn.Ping(pingCtx)
	stopPing()
	status := directionResult{State: "ok"}
	if err != nil || readCtx.Err() != nil {
		status = directionResult{State: "error", Message: "火山引擎已接受会话，但双向检查时该连接已中断或未响应，请重试。"}
	}
	finishCtx, stopFinish := context.WithTimeout(ctx, time.Second)
	defer stopFinish()
	if s.conn.Write(finishCtx, websocket.MessageBinary, request(s.id, 102)) == nil {
		// A service may reject the empty stream on FinishSession. The check
		// already completed before any audio was requested.
		select {
		case <-readerDone:
		case <-finishCtx.Done():
		}
	}
	return status
}

// Only the bridge's command loop modifies the pending test. Finishing or
// cancelling a test releases both provider sessions before the next dial.
type pendingSpeechTest struct {
	id      string
	cancel  context.CancelFunc
	done    chan struct{}
	keyHash [sha256.Size]byte
	started time.Time
	result  *speechTestResult // read by the command loop only after done closes
}

func (p *pendingSpeechTest) stop() {
	if p.cancel != nil {
		p.cancel()
		<-p.done
		*p = pendingSpeechTest{}
	}
}

func (p *pendingSpeechTest) start(ctx context.Context, endpoint, id, key, code string, inCall bool, send func(websocket.MessageType, []byte)) {
	if !speechTestID.MatchString(id) {
		return
	}
	p.stop()
	state := directionResult{State: "testing"}
	result := speechTestResult{Kind: "speechTest", ID: id, Language: code, Out: state, In: state}
	publish := func() {
		b, _ := json.Marshal(result)
		send(websocket.MessageText, b)
	}
	key = strings.TrimSpace(key)
	p.keyHash, p.started, p.result = sha256.Sum256([]byte(key)), time.Now(), &result
	language, ok := customerLanguage(code)
	var problem string
	switch {
	case inCall:
		problem = "请结束本次通话，再测试连接。"
	case !ok || code == "":
		problem = "请先选择客户语言。"
	case key == "" || len(key) > 4096 || strings.ContainsAny(key, "\r\n"):
		problem = "请填写有效的豆包语音 API Key。"
	}
	if problem != "" {
		result.Out = directionResult{State: "error", Message: problem}
		result.In, result.Done = result.Out, true
		publish()
		return
	}
	testCtx, cancel := context.WithCancel(ctx)
	done := make(chan struct{})
	p.id, p.cancel, p.done = id, cancel, done
	go func() {
		defer close(done)
		defer cancel()
		type opened struct {
			out     bool
			session *speech
			err     error
		}
		sessions := make(chan opened, 2)
		open := func(from, to string) {
			s, err := openSpeech(testCtx, endpoint, key, from, to)
			sessions <- opened{from == "zh", s, err}
		}
		go open("zh", language.Code)
		go open(language.Code, "zh")
		var active []opened
		for i := 0; i < 2; i++ {
			next := <-sessions
			status := directionResult{State: "ok"}
			if next.err != nil {
				status = directionResult{State: "error", Message: next.err.Error()}
			} else {
				active = append(active, next)
			}
			if next.out {
				result.Out = status
			} else {
				result.In = status
			}
			if i == 0 && testCtx.Err() == nil {
				publish()
			}
		}
		// Keep both sessions open through the second acknowledgement, as a real
		// call needs both concurrently. A probe never sends a TaskRequest.
		type checked struct {
			out    bool
			status directionResult
		}
		finished := make(chan checked, len(active))
		for _, direction := range active {
			go func() { finished <- checked{direction.out, direction.session.confirmAndFinish(testCtx)} }()
		}
		for range active {
			direction := <-finished
			if direction.out {
				result.Out = direction.status
			} else {
				result.In = direction.status
			}
		}
		if testCtx.Err() == nil {
			result.Done = true
			publish()
		}
	}()
}

// Check credentials before contacting the recipient. Release the probe sockets
// before the invitation so an idle translation stream cannot interrupt ringing.
func (p *pendingSpeechTest) verifyForDial(ctx context.Context, endpoint, key string, language callLanguage) error {
	if p.done != nil {
		select {
		case <-p.done:
			if p.result.Language == language.Code && p.keyHash == sha256.Sum256([]byte(strings.TrimSpace(key))) &&
				time.Since(p.started) < 2*time.Minute && p.result.Done && p.result.Out.State == "ok" && p.result.In.State == "ok" {
				return nil
			}
		default:
		}
	}
	p.start(ctx, endpoint, "dial_check", key, language.Code, false, func(websocket.MessageType, []byte) {})
	if p.done != nil {
		select {
		case <-p.done:
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	if p.result.Out.State != "ok" {
		return fmt.Errorf("普通话 → %s：%s", language.Name, p.result.Out.Message)
	}
	if p.result.In.State != "ok" {
		return fmt.Errorf("%s → 普通话：%s", language.Name, p.result.In.Message)
	}
	return nil
}
