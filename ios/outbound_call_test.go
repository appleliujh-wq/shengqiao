package main

import (
	"context"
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
