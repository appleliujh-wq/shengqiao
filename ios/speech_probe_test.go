package main

import (
	"bytes"
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"
)

func probeRecorder(t *testing.T) (chan speechTestResult, func(websocket.MessageType, []byte)) {
	t.Helper()
	results := make(chan speechTestResult, 8)
	send := func(typ websocket.MessageType, data []byte) {
		if typ != websocket.MessageText || bytes.Contains(data, []byte("synthetic-secret")) {
			t.Error("invalid or sensitive test result")
		}
		var r speechTestResult
		if err := json.Unmarshal(data, &r); err != nil {
			t.Error(err)
		}
		results <- r
	}
	return results, send
}

func nextProbeResult(t *testing.T, ctx context.Context, results <-chan speechTestResult) speechTestResult {
	t.Helper()
	select {
	case result := <-results:
		return result
	case <-ctx.Done():
		t.Fatal("probe failed to report its result")
		return speechTestResult{}
	}
}

func TestSpeechProbeExercisesBothSessionsWithoutAudio(t *testing.T) {
	for _, mode := range []string{"both-accepted", "incoming-denied"} {
		t.Run(mode, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			incomingReady := make(chan struct{})
			var finishCount atomic.Int32
			var active atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Header.Get("X-Api-Key") != "synthetic-secret" || r.Header.Get("X-Api-Resource-Id") != "volc.service_type.10053" {
					t.Error("missing service authentication")
				}
				c, err := websocket.Accept(w, r, nil)
				if err != nil {
					t.Error(err)
					return
				}
				defer c.CloseNow()
				active.Add(1)
				defer active.Add(-1)
				_, start, err := c.Read(ctx)
				if err != nil {
					t.Error(err)
					return
				}
				switch {
				case bytes.Contains(start, field(6, join(str(1, "s2s"), str(2, "zh"), str(3, "ar")))):
				case bytes.Contains(start, join(str(2, "ar"), str(3, "zh"))):
					select {
					case <-incomingReady:
					case <-ctx.Done():
						return
					}
					if active.Load() != 2 {
						t.Error("outgoing session closed before incoming admission")
					}
					if mode == "incoming-denied" {
						// Provider text can echo private values. Only send its numeric code to the UI.
						c.Write(ctx, websocket.MessageBinary, join(integer(2, 153), field(1, join(integer(3, 55000031), str(4, "synthetic-secret")))))
						return
					}
				default:
					t.Error("probe used wrong translation settings")
					return
				}
				if err := c.Write(ctx, websocket.MessageBinary, integer(2, 150)); err != nil {
					t.Error(err)
					return
				}
				_, finish, err := c.Read(ctx)
				ev, _, _, parseErr := response(finish)
				if err != nil || parseErr != nil || ev != 102 {
					t.Error("probe must finish without sending audio")
					return
				}
				finishCount.Add(1)
				c.Write(ctx, websocket.MessageBinary, integer(2, 152))
			}))
			defer server.Close()
			results, send := probeRecorder(t)
			var probe pendingSpeechTest
			defer probe.stop()
			probe.start(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), "id1", "synthetic-secret", "ar", false, send)
			partial := nextProbeResult(t, ctx, results)
			close(incomingReady)
			if partial.Done || partial.Out.State != "ok" || partial.In.State != "testing" {
				t.Fatal("incorrect partial result", partial)
			}
			final := nextProbeResult(t, ctx, results)
			if !final.Done || final.ID != "id1" || final.Language != "ar" || final.Out.State != "ok" {
				t.Fatal("incorrect final result", final)
			}
			if mode == "incoming-denied" {
				if final.In.State != "error" || !strings.Contains(final.In.Message, "55000031") || finishCount.Load() != 1 {
					t.Fatal("missing partial failure or outgoing cleanup", final)
				}
			} else if final.In.State != "ok" || finishCount.Load() != 2 {
				t.Fatal("did not confirm and finish both sessions")
			}
		})
	}
}

func TestSpeechProbeCancelRetryAndErrors(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	entered := make(chan struct{}, 2)
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("X-Api-Key") == "synthetic-secret-retry" {
			http.Error(w, "synthetic-secret", http.StatusUnauthorized)
			return
		}
		c, err := websocket.Accept(w, r, nil)
		if err != nil {
			t.Error(err)
			return
		}
		defer c.CloseNow()
		if _, _, err = c.Read(ctx); err != nil {
			t.Error(err)
			return
		}
		entered <- struct{}{}
		c.Read(ctx) // No acknowledgement; cancelled when the user retries.
	}))
	defer server.Close()
	results, send := probeRecorder(t)
	var probe pendingSpeechTest
	defer probe.stop()
	endpoint := "ws" + strings.TrimPrefix(server.URL, "http")
	probe.start(ctx, endpoint, "cancelled", "synthetic-secret", "ar", false, send)
	for i := 0; i < 2; i++ {
		select {
		case <-entered:
		case <-ctx.Done():
			t.Fatal("sessions not opened")
		}
	}
	probe.start(ctx, endpoint, "retry", "synthetic-secret-retry", "ar", false, send)
	for {
		r := nextProbeResult(t, ctx, results)
		if r.ID != "retry" {
			t.Fatal("reported a cancelled result")
		}
		if !r.Done {
			continue
		}
		for _, status := range []directionResult{r.Out, r.In} {
			if status.State != "error" || !strings.Contains(status.Message, "401") {
				t.Fatal("missing provider denial")
			}
		}
		break
	}
	probe.start(ctx, endpoint, "busy", "synthetic-secret", "ar", true, send)
	r := nextProbeResult(t, ctx, results)
	if !r.Done || r.Out.State != "error" || r.In.State != "error" {
		t.Fatal("probe admitted during a call")
	}
}

func TestStartConfirmationMatchesSession(t *testing.T) {
	if err := checkSpeechStart(join(integer(2, 150), field(1, str(1, "other"))), "ours"); err == nil {
		t.Fatal("accepted another session's acknowledgement")
	}
	if err := checkSpeechStart(join(integer(2, 150), field(1, []byte{0x80})), "ours"); err == nil {
		t.Fatal("accepted malformed response metadata")
	}
}

func TestSpeechProbeDetectsFirstDirectionLostBeforeSecondIsReady(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	firstClosed := make(chan struct{})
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
		if bytes.Contains(start, join(str(2, "zh"), str(3, "en"))) {
			c.Write(ctx, websocket.MessageBinary, integer(2, 150))
			c.Write(ctx, websocket.MessageBinary, integer(2, 153))
			c.CloseNow()
			close(firstClosed)
			return
		}
		select {
		case <-firstClosed:
		case <-ctx.Done():
			return
		}
		c.Write(ctx, websocket.MessageBinary, integer(2, 150))
		if _, _, err := c.Read(ctx); err == nil {
			c.Write(ctx, websocket.MessageBinary, integer(2, 152))
		}
	}))
	defer server.Close()
	results, send := probeRecorder(t)
	var probe pendingSpeechTest
	defer probe.stop()
	probe.start(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), "lost", "synthetic-secret", "en", false, send)
	for {
		result := nextProbeResult(t, ctx, results)
		if result.Done {
			if result.Out.State != "error" || result.In.State != "ok" {
				t.Fatal("claimed a dead outgoing session was ready", result)
			}
			break
		}
	}
}
