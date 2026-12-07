package main

import (
	"errors"
	"strings"
	"testing"

	"github.com/rs/zerolog"
)

func TestMediaWorkerFailureIsScopedAndRedacted(t *testing.T) {
	var monitor transportMonitor
	log := zerolog.New(&monitor).Level(zerolog.WarnLevel)
	old, detachOld := monitor.listen()
	current, detachCurrent := monitor.listen()
	defer detachCurrent()
	detachOld()
	warn := func(id, reason, message string) {
		log.Warn().Str("call_id", id).Err(errors.New(reason)).Msg(message)
	}
	warn("test-call", "sensitive", "relay recv failed")
	warn("test-call", "context canceled", "media ended")
	warn("", "sensitive", "media ended")
	warn("test-call", "relay connect: sensitive", "media ended")
	select {
	case f := <-current:
		if f.callID != "test-call" || strings.Contains(f.reason, "sensitive") || !strings.Contains(f.reason, "中继失败") {
			t.Fatal("wrong call or unredacted relay failure")
		}
	default:
		t.Fatal("missing media worker failure")
	}
	select {
	case <-old:
		t.Fatal("detached listener received a failure")
	case <-current:
		t.Fatal("ordinary teardown reported as a failure")
	default:
	}
}
