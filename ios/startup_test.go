//go:build cgo

package main

import (
	"context"
	"database/sql"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"

	"github.com/coder/websocket"
	wa "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/proto/waAdv"
	"github.com/polymorfa/hypermeow/store/sqlstore"
	"github.com/polymorfa/hypermeow/types"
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
	body, err := io.ReadAll(res.Body)
	res.Body.Close()
	if err != nil {
		t.Fatal(err)
	}
	if res.StatusCode != 200 {
		t.Fatal(res.Status)
	}
	for _, lang := range customerLanguages {
		option := `<option value="` + lang.Code + `">` + lang.Name + "</option>"
		if strings.Count(string(body), option) != 3 {
			t.Fatalf("language %s missing before socket opens", lang.Code)
		}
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
	// A restored WebView can connect before iOS has closed the old one.
	restored, _, e := websocket.Dial(ctx, endpoint+u.Fragment, opts)
	if e != nil {
		t.Fatal(e)
	}
	defer restored.CloseNow()
	if e = restored.Write(ctx, websocket.MessageText, []byte(`{"cmd":"ping"}`)); e != nil {
		t.Fatal(e)
	}
	seen := map[string]bool{}
	for !seen["pong"] {
		_, payload, err := restored.Read(ctx)
		if err != nil {
			t.Fatal(err)
		}
		var msg event
		if err = json.Unmarshal(payload, &msg); err != nil {
			t.Fatal(err)
		}
		seen[msg.Kind] = true
	}
	if !seen["languages"] || !seen["account"] {
		t.Fatal("restored view missing initial state")
	}
	// No WhatsApp account and no provider credentials: the test control is
	// available, reports a configuration error and never calls either service.
	if err := restored.Write(ctx, websocket.MessageText, []byte(`{"cmd":"testSpeech","id":"unlinked","language":"en","key":""}`)); err != nil {
		t.Fatal(err)
	}
	for {
		_, payload, err := restored.Read(ctx)
		if err != nil {
			t.Fatal(err)
		}
		var result speechTestResult
		if err := json.Unmarshal(payload, &result); err != nil {
			t.Fatal(err)
		}
		if result.Kind == "speechTest" {
			if !result.Done || result.ID != "unlinked" || result.Out.State != "error" || result.In.State != "error" {
				t.Fatal("unlinked device did not receive a configuration error")
			}
			break
		}
	}
}

func TestOfflineLinkedDeviceCanReadSavedContacts(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	conn, err := sql.Open("sqlite3", "file::memory:?_foreign_keys=on")
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	conn.SetMaxOpenConns(1)
	store := sqlstore.NewWithDB(conn, "sqlite3", nil)
	if err := store.Upgrade(ctx); err != nil {
		t.Fatal(err)
	}
	device := store.NewDevice()
	owner := types.NewJID("12025550100", types.DefaultUserServer)
	owner.Device = 2
	device.ID = &owner
	device.Account = &waAdv.ADVSignedDeviceIdentity{Details: []byte{1}, AccountSignature: make([]byte, 64), AccountSignatureKey: make([]byte, 32), DeviceSignature: make([]byte, 64)}
	if err = device.Save(ctx); err != nil {
		t.Fatal(err)
	}
	peer := types.NewJID("12025550101", types.DefaultUserServer)
	if err = device.Contacts.PutContactName(ctx, peer, "Test", "Test Contact"); err != nil {
		t.Fatal(err)
	}
	h := &hub{wa: wa.NewClient(device, nil)}
	if h.directory, err = newDirectory(conn, h.wa); err != nil {
		t.Fatal(err)
	}
	// Keep reconnection pending throughout the test without dialing WhatsApp.
	h.pairMu.Lock()
	defer h.pairMu.Unlock()
	done := make(chan struct{})
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		defer close(done)
		ws, err := websocket.Accept(w, r, nil)
		if err != nil {
			return
		}
		defer ws.CloseNow()
		h.session(r.Context(), ws)
	}))
	defer server.Close()
	ws, _, err := websocket.Dial(ctx, "ws"+strings.TrimPrefix(server.URL, "http"), nil)
	if err != nil {
		t.Fatal(err)
	}
	defer func() {
		ws.CloseNow()
		<-done
	}()
	if err := ws.Write(ctx, websocket.MessageText, []byte(`{"cmd":"contacts"}`)); err != nil {
		t.Fatal(err)
	}
	var receivedAccount string
	for {
		_, data, err := ws.Read(ctx)
		if err != nil {
			t.Fatal(err)
		}
		var msg struct {
			event
			Account  string
			Contacts []contact
		}
		if err = json.Unmarshal(data, &msg); err != nil {
			t.Fatal(err)
		}
		switch msg.Kind {
		case "account":
			receivedAccount = msg.Text
		case "contactsError":
			t.Fatal("cached directory was rejected while offline")
		case "contacts":
			if receivedAccount != owner.ToNonAD().String() || msg.Account != receivedAccount || len(msg.Contacts) != 1 || msg.Contacts[0].Name != "Test Contact" {
				t.Fatal("offline contact list did not match the linked account")
			}
			return
		}
	}
}
