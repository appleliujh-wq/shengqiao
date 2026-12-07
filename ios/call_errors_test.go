package main

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"

	wa "github.com/polymorfa/hypermeow"
)

func TestCallDialErrorReportsStageWithoutPeerIdentifiers(t *testing.T) {
	const peer = "12025550123"
	for _, tc := range []struct {
		err  error
		want string
	}{
		{fmt.Errorf("send offer: %w", wa.ErrNotConnected), "连接已断开"},
		{context.DeadlineExceeded, "拨号超时"},
		{errors.New("meowcaller: no own LID on this session"), "本机"},
		{errors.New("usync returned no LID for " + peer + " (peer unreachable or not on WhatsApp)"), "注册 WhatsApp 的号码"},
		{errors.New("usync " + peer + ": error"), "查询对方的 WhatsApp 账号失败"},
		{errors.New("peer " + peer + "@lid has no devices (unreachable / not on WhatsApp)"), "接听设备"},
		{errors.New("device discovery: unknown " + peer), "查询对方的 WhatsApp 接听设备失败"},
		{errors.New("encrypt callKey for " + peer + "@lid: unavailable"), "加密连接失败"},
		{errors.New("send offer: unavailable " + peer), "发送 WhatsApp 通话邀请失败"},
		{errors.New("unexpected details " + peer), "发起 WhatsApp 通话失败"},
	} {
		got := callDialError(tc.err)
		if !strings.Contains(got, tc.want) || strings.Contains(got, peer) {
			t.Errorf("unexpected user-facing result: %q", got)
		}
	}
}
