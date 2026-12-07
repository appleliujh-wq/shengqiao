package main

import (
	"encoding/json"
	"strings"
	"sync"

	mc "github.com/purpshell/meowcaller"
	"github.com/rs/zerolog"
)

// In the pinned SDK a failed media worker emits a warning without ending the
// signaling call. Keep only its call ID and a fixed, user-facing reason in memory.
type transportFailure struct {
	callID string
	reason string
}

type transportMonitor struct {
	mu       sync.Mutex
	listener chan transportFailure
}

func (m *transportMonitor) option() mc.Option {
	return mc.WithLogger(zerolog.New(m).Level(zerolog.WarnLevel))
}

func (m *transportMonitor) listen() (<-chan transportFailure, func()) {
	m.mu.Lock()
	defer m.mu.Unlock()
	ch := make(chan transportFailure, 8)
	m.listener = ch
	return ch, func() {
		m.mu.Lock()
		defer m.mu.Unlock()
		if m.listener == ch {
			m.listener = nil
		}
	}
}

func (m *transportMonitor) Write(p []byte) (int, error) {
	var entry struct {
		CallID  string `json:"call_id"`
		Message string `json:"message"`
		Error   string `json:"error"`
	}
	if json.Unmarshal(p, &entry) != nil || entry.Message != "media ended" || entry.CallID == "" {
		return len(p), nil
	}
	reason := transportFailureText(entry.Error)
	if reason != "" {
		m.mu.Lock()
		select {
		case m.listener <- transportFailure{entry.CallID, reason}:
		default:
		}
		m.mu.Unlock()
	}
	return len(p), nil
}

func transportFailureText(detail string) string {
	switch {
	case detail == "", strings.Contains(detail, "context canceled"), strings.Contains(detail, "call ended during media startup"):
		return ""
	case strings.HasPrefix(detail, "relay connect timed out"), strings.HasPrefix(detail, "relay connect:"):
		return "连接 WhatsApp 语音中继失败。可以把声桥这台手机从 Wi-Fi 切到蜂窝网络，或从蜂窝网络切到 Wi-Fi，再试一次。"
	case strings.HasPrefix(detail, "relay has no "), strings.HasPrefix(detail, "no relay token"), detail == "bad endpoint XOR":
		return "WhatsApp 提供的语音线路信息不完整，无法建立通话。"
	case strings.HasPrefix(detail, "relay recv:"), strings.HasPrefix(detail, "relay send "), strings.HasPrefix(detail, "allocate send:"):
		return "与 WhatsApp 语音中继的收发中断，通话已结束。"
	default:
		return "WhatsApp 语音传输已停止，通话已结束。"
	}
}
