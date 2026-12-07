package main

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"
)

func TestCustomerLanguageSessions(t *testing.T) {
	for _, code := range []string{"es", "en", "ar", "ru", "fr", "pt", "de", "vi"} {
		t.Run(code, func(t *testing.T) {
			language, ok := customerLanguage(code)
			if !ok {
				t.Fatal("language missing from picker")
			}
			starts := make(chan []byte, 2)
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				conn, err := websocket.Accept(w, r, nil)
				if err != nil {
					t.Error(err)
					return
				}
				defer conn.CloseNow()
				_, start, err := conn.Read(r.Context())
				if err != nil {
					t.Error(err)
					return
				}
				starts <- start
				if err = conn.Write(r.Context(), websocket.MessageBinary, integer(2, 150)); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			directions := connectCallSpeech(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), "test", language)
			for i := 0; i < 2; i++ {
				select {
				case result := <-directions:
					if result.err != nil {
						t.Fatal(result.err)
					}
					defer result.session.conn.CloseNow()
				case <-ctx.Done():
					t.Fatal("translation startup did not complete")
				}
			}
			outOpts := field(6, join(str(1, "s2s"), str(2, "zh"), str(3, code)))
			inOpts := field(6, join(str(1, "s2s"), str(2, code), str(3, "zh"), str(4, "zh_female_vv_uranus_bigtts"), str(8, "seed-tts-2.0")))
			first, second := <-starts, <-starts
			if !(bytes.Contains(first, outOpts) && bytes.Contains(second, inOpts)) &&
				!(bytes.Contains(first, inOpts) && bytes.Contains(second, outOpts)) {
				t.Fatal("incorrect speech session directions")
			}
		})
	}
	if l, ok := customerLanguage(""); !ok || l.Code != "es" {
		t.Fatal("legacy callers should default to Spanish")
	}
	if _, ok := customerLanguage("unknown"); ok {
		t.Fatal("accepted unsupported language")
	}
}
