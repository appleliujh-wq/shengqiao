//go:build cgo

package main

import (
	"context"
	"github.com/coder/websocket"
	"net/http"
	"net/url"
	"testing"
	"time"
)

func TestPhoneStartupAndLocalAccess(t *testing.T) {
	address, err := serve(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	u, _ := url.Parse(address)
	origin := "http://" + u.Host
	res, err := http.Get(origin + "/")
	if err != nil {
		t.Fatal(err)
	}
	res.Body.Close()
	if res.StatusCode != 200 {
		t.Fatal(res.Status)
	}
	opts := &websocket.DialOptions{HTTPHeader: http.Header{"Origin": {origin}}}
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	endpoint := "ws://" + u.Host + "/bridge?ticket="
	if c, _, e := websocket.Dial(ctx, endpoint+"wrong", opts); e == nil {
		c.CloseNow()
		t.Fatal("local bridge accepted invalid ticket")
	}
	sock, _, e := websocket.Dial(ctx, endpoint+u.Fragment, opts)
	if e != nil {
		t.Fatal(e)
	}
	defer sock.CloseNow()
	_, _, e = sock.Read(ctx)
	if e != nil {
		t.Fatal(e)
	}
}
