package main

import (
	"context"
	"errors"
	"strings"

	wa "github.com/polymorfa/hypermeow"
)

// meowcaller exposes the failed step in its error text. Return only a known
// description: the original message can contain phone numbers and device IDs.
func callDialError(err error) string {
	if errors.Is(err, wa.ErrNotConnected) {
		return "WhatsApp 连接已断开，请重新连接后再拨。"
	}
	if errors.Is(err, context.Canceled) {
		return "已取消 WhatsApp 拨号。"
	}
	var stage string
	if err != nil {
		stage = err.Error()
	}
	switch {
	case strings.HasPrefix(stage, "meowcaller: no own LID"):
		return "本机的 WhatsApp 账号信息尚未就绪，请稍后重新连接。"
	case strings.HasPrefix(stage, "usync returned no LID"):
		return "WhatsApp 没有返回对方的账号信息，请核对对方注册 WhatsApp 的号码和国家区号。"
	case strings.HasPrefix(stage, "usync "):
		return "查询对方的 WhatsApp 账号失败，请检查网络后再拨。"
	case strings.HasPrefix(stage, "peer ") && strings.Contains(stage, " has no devices "):
		return "WhatsApp 没有返回对方的接听设备，请先核对通话对象。"
	case strings.HasPrefix(stage, "device discovery:"):
		return "查询对方的 WhatsApp 接听设备失败，请检查网络后再拨。"
	case strings.HasPrefix(stage, "encrypt callKey for "), strings.HasPrefix(stage, "marshal device identity:"):
		return "为本次 WhatsApp 通话建立加密连接失败，请在连接设置中查看账号状态后再试。"
	case strings.HasPrefix(stage, "send offer:"):
		return "发送 WhatsApp 通话邀请失败，请检查网络和账号连接后再拨。"
	case errors.Is(err, context.DeadlineExceeded):
		return "WhatsApp 拨号超时，请确认账号已连接后再拨。"
	default:
		return "发起 WhatsApp 通话失败，请检查账号连接和通话对象。"
	}
}
