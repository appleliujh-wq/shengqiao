package main

import (
	"bytes"
	"context"
	"errors"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"
)

func TestDirectCallAdvancesOnlyOnPeerEvidence(t *testing.T) {
	for _, mediaFirst := range []bool{false, true} {
		var p outboundProgress
		var phases []string
		notify := func(kind, _ string) { phases = append(phases, kind) }
		if p.canSend() || !strings.Contains(p.timeoutText(), "未收到") {
			t.Fatal("outgoing invite treated as delivered")
		}
		p.deviceReceipt(notify)
		p.deviceReceipt(notify)
		if p.canSend() || !strings.Contains(p.timeoutText(), "等待接听超时") {
			t.Fatal("device response treated as accepted")
		}
		if !p.accept(mediaFirst, notify) || p.canSend() || p.markLive(notify) {
			t.Fatal("incorrect transition before translation readiness")
		}
		if !strings.Contains(p.timeoutText(), "已接听") {
			t.Fatal("did not retain evidence of remote pickup")
		}
		p.translationReady = true
		if !p.canSend() {
			t.Fatal("accepted calls should allow the caller to speak first")
		}
		if p.markLive(notify) != mediaFirst {
			t.Fatal("delivery mistaken for actual inbound media")
		}
		p.deviceReceipt(notify)
		if p.accept(true, notify) || p.markLive(notify) == mediaFirst {
			t.Fatal("late or duplicate events regressed the call")
		}
		if !slices.Equal(phases, []string{"ringing", "accepted", "live"}) {
			t.Fatalf("unexpected phases %v", phases)
		}
	}
}

func TestVideoStartsAfterPickupIndependentlyOfTranslation(t *testing.T) {
	var p outboundProgress
	var phases []string
	notify := func(kind, _ string) { phases = append(phases, kind) }
	start := []byte{0, 0, 0, 1, 0x67, 1, 0, 0, 1, 0x68, 2, 0, 0, 1, 0x65, 3}
	delta := []byte{0, 0, 1, 0x41, 3}
	packets := 0
	ready := false
	submit := func(_ []byte, duration time.Duration) error {
		if duration != time.Second/15 {
			t.Fatal("incorrect video clock")
		}
		packets++
		if !ready {
			return errors.New("sender not ready")
		}
		return nil
	}
	p.accepted = true
	p.sendVideo(start, submit, notify) // audio-only calls never send camera data
	p.accepted, p.videoCall = false, true
	p.deviceReceipt(notify)
	p.sendVideo(start, submit, notify)
	if packets != 0 {
		t.Fatal("camera frame leaked before pickup or during audio-only call")
	}
	p.accept(false, notify)
	p.sendVideo(start, submit, notify) // first keyframe lost during relay startup
	if p.canSend() || p.videoSubmitted || !p.videoWaiting {
		t.Fatal("camera readiness conflated with translator or actual reception")
	}
	ready = true
	p.sendVideo(delta, submit, notify)
	p.sendVideo(delta, submit, notify)
	p.sendVideo(start, submit, notify)
	p.sendVideo(start, submit, notify)
	if packets != 5 || p.videoReceived || !slices.Equal(phases, []string{"ringing", "accepted", "keyframe", "videoSent"}) {
		t.Fatalf("unexpected video sequence %v / %d", phases, packets)
	}
	p.translationReady = true
	if p.markLive(notify) || !strings.Contains(p.timeoutText(), "未收到对方") {
		t.Fatal("local video submission falsely confirmed the peer's media")
	}
	p.videoReceived = true
	if !p.markLive(notify) || p.audioReceived || p.markLive(notify) {
		t.Fatal("remote video alone is sufficient to confirm reception once translation is ready")
	}
}

func TestReceivedVideoWaitsForPickupAndKeepsLatestDecodableSequence(t *testing.T) {
	key := []byte{0, 0, 1, 0x67, 1, 0, 0, 1, 0x68, 2, 0, 0, 1, 0x65, 4}
	delta := []byte{0, 0, 1, 0x41, 2}
	var lastBytes []byte
	sink := &pickupVideo{forward: func(f []byte) { lastBytes = append(lastBytes, f[len(f)-1]) }}
	sink.receive(delta)
	sink.receive(key)
	sink.receive(delta)
	key[len(key)-1]++
	sink.receive(key) // new GOP supersedes the stale keyframe
	sink.receive(delta)
	key[len(key)-1]++ // SDK may reuse its frame after returning
	if len(lastBytes) != 0 {
		t.Fatal("received frame was displayed before pickup")
	}
	sink.release()
	sink.release()
	sink.receive(key)
	if !bytes.Equal(lastBytes, []byte{5, 2, 6}) || len(sink.pending) != 0 {
		t.Fatal("first displayable frame was lost, mutated, reordered, or replayed")
	}
	deferSink := &pickupVideo{forward: sink.forward}
	deferSink.receive(key)
	for range 40 {
		deferSink.receive(delta)
	}
	if len(deferSink.pending) != 0 || deferSink.size != 0 {
		t.Fatal("unanswered calls retained excessive video")
	}
}

func TestDirectCallEndOnlyDisplaysSafeReasons(t *testing.T) {
	var p outboundProgress
	for _, tc := range []struct{ reason, fragment string }{
		{"server:403", "代码 403"},
		{"reject", "拒绝"},
		{"busy", "正忙"},
		{"timeout", "未收到"},
		{"server:private-id", "尚未收到"},
		{"unrecognized-private-id", "尚未收到"},
	} {
		got := p.endText(tc.reason)
		if !strings.Contains(got, tc.fragment) || strings.Contains(got, "private-id") {
			t.Fatalf("unexpected indication %q", got)
		}
	}
	p.accepted, p.translationReady = true, true
	if !strings.Contains(p.endText("timeout"), "语音线路未确认") || !strings.Contains(p.endText("unknown"), "第一段") {
		t.Fatal("missing media was reported as a completed conversation")
	}
}

func TestSpeechPacketsPreserveVariableFrameBoundaries(t *testing.T) {
	input := make(chan []byte, 3)
	first := bytes.Repeat([]byte{1, 2}, 960)
	second := bytes.Repeat([]byte{3, 4}, 960)
	input <- first
	input <- second
	var remaining []byte
	p1 := speechPacket(input, &remaining)
	p2 := speechPacket(input, &remaining)
	if len(p1) != speechBytes || len(p2) != speechBytes || len(remaining) != 0 {
		t.Fatal("wrong packet lengths")
	}
	want := append(append(first, second...), make([]byte, 2*speechBytes-len(first)-len(second))...)
	if !bytes.Equal(append(p1, p2...), want) {
		t.Fatal("real samples were reordered, lost, or padded before the end")
	}
	if !bytes.Equal(speechPacket(input, &remaining), make([]byte, speechBytes)) {
		t.Fatal("expected digital silence while the peer is still connecting")
	}
}

func TestAcceptedTranslationUploadsWhileOtherDirectionConnects(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	// Neither side can complete this exchange if admission is sequential.
	inboundOpening := make(chan struct{})
	firstUpload := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		c, err := websocket.Accept(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer c.CloseNow()
		_, start, err := c.Read(ctx)
		if err != nil {
			t.Error(err)
			return
		}
		outgoing := bytes.Contains(start, join(str(2, "zh"), str(3, "en")))
		if outgoing {
			select {
			case <-inboundOpening:
			case <-ctx.Done():
				return
			}
		} else {
			close(inboundOpening)
			select {
			case <-firstUpload:
			case <-ctx.Done():
				return
			}
		}
		if err := c.Write(ctx, websocket.MessageBinary, integer(2, 150)); err != nil {
			t.Error(err)
			return
		}
		_, body, err := c.Read(ctx)
		if err != nil || !bytes.Contains(body, field(4, field(14, make([]byte, speechBytes)))) {
			t.Error("missing 80 ms silent packet")
			return
		}
		if outgoing {
			close(firstUpload)
		}
		// A service can include private text. Only its numeric code may reach UI.
		c.Write(ctx, websocket.MessageBinary, join(integer(2, 153), field(1, join(integer(3, 45000081), str(4, "synthetic-private")))))
	}))
	defer server.Close()
	lang, _ := customerLanguage("en")
	directions := connectCallSpeech(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), "synthetic-key", lang)
	// Buffered in case both the writer and reader fail between cleanup steps.
	failed := make(chan string, 4)
	for i := 0; i < 2; i++ {
		select {
		case result := <-directions:
			if result.err != nil {
				t.Fatal(result.err)
			}
			defer result.session.conn.CloseNow()
			result.session.run(ctx, func([]byte) {}, func(string) {}, func(detail string) {
				select {
				case failed <- detail:
				case <-ctx.Done():
				}
			})
		case <-ctx.Done():
			t.Fatal("delayed direction blocked the other stream")
		}
	}
	for received := 0; received < 2; {
		select {
		case detail := <-failed:
			if strings.Contains(detail, "synthetic-private") {
				t.Fatal("leaked provider text")
			}
			if strings.Contains(detail, "45000081") {
				received++
			}
		case <-ctx.Done():
			t.Fatal("expected numeric termination detail")
		}
	}
}

func TestDialChecksAndReleasesTranslationBeforeInviting(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	var finishes, rejected atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Api-Key") != "synthetic-valid" {
			rejected.Add(1)
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		c, err := websocket.Accept(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer c.CloseNow()
		if _, _, err := c.Read(ctx); err != nil {
			t.Error(err)
			return
		}
		if err := c.Write(ctx, websocket.MessageBinary, integer(2, 150)); err != nil {
			t.Error(err)
			return
		}
		_, finish, err := c.Read(ctx)
		ev, _, _, parseErr := response(finish)
		if err != nil || parseErr != nil || ev != 102 {
			t.Error("expected to finish without sending audio")
			return
		}
		finishes.Add(1)
		c.Write(ctx, websocket.MessageBinary, integer(2, 152))
	}))
	defer server.Close()
	var p pendingSpeechTest
	defer p.stop()
	check := func(key, code string) error {
		language, _ := customerLanguage(code)
		return p.verifyForDial(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), key, language)
	}
	if err := check("synthetic-valid", "ar"); err != nil || finishes.Load() != 2 {
		t.Fatalf("preflight failed to release both provider sessions: %v", err)
	}
	if err := check("synthetic-valid", "ar"); err != nil || finishes.Load() != 2 {
		t.Fatalf("a recently verified configuration opened duplicate sessions: %v", err)
	}
	if err := check("synthetic-valid", "en"); err != nil || finishes.Load() != 4 {
		t.Fatalf("a different language must be independently verified: %v", err)
	}
	if err := check("synthetic-bad", "en"); err == nil || !strings.Contains(err.Error(), "401") || rejected.Load() != 2 {
		t.Fatal("a changed, unauthorized key was accepted")
	}
}
