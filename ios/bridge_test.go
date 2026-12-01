package main

import (
	"bytes"
	"io"
	"testing"
)

func TestTranslatedPCMFrames(t *testing.T) {
	src := &frameSource{}
	src.push([]byte{0, 64, 0, 192})
	frame, e := src.ReadFrame()
	if e != nil || len(frame) != 960 || frame[0] != 0.5 || frame[1] != -0.5 || frame[2] != 0 {
		t.Fatal("incorrect 16 kHz PCM frame")
	}
	frame, _ = src.ReadFrame()
	if frame[0] != 0 {
		t.Fatal("previous speech repeated")
	}
	src.Close()
	if _, e := src.ReadFrame(); e != io.EOF {
		t.Fatal("source still open")
	}
}
func TestTranslationWire(t *testing.T) {
	// Reference bytes for {event:352, data: 00 40} from the AST v2 schema.
	event, a, _, e := response([]byte{16, 224, 2, 26, 2, 0, 64})
	if e != nil || event != 352 || !bytes.Equal(a, []byte{0, 64}) {
		t.Fatal("lost translated audio")
	}
	if !bytes.Equal(request("X", 200), []byte{10, 3, 50, 1, 88, 16, 200, 1}) {
		t.Fatal("request framing differs")
	}
	if _, _, _, e := response([]byte{26, 9, 1}); e == nil {
		t.Fatal("accepted truncated payload")
	}
}
