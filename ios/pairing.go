package main

import (
	"context"
	"errors"
	"fmt"
	"time"

	wa "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/proto/waCompanionReg"
	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/types/events"
	"google.golang.org/protobuf/proto"
)

func init() {
	// Match the client profile used for code registration with the initial handshake.
	// These fields are process-wide settings in the pinned WhatsApp client library.
	store.DeviceProps.PlatformType = waCompanionReg.DeviceProps_CHROME.Enum()
	store.DeviceProps.Os = proto.String("Mac OS")
}

func requestPhoneLink(ctx context.Context, client *wa.Client, phone string, notify func(string, string)) error {
	updates := make(chan any, 8)
	watch, stop := context.WithCancel(ctx)
	handler := client.AddEventHandler(func(event any) {
		switch event.(type) {
		case *events.QR, *events.PairSuccess, *events.PairError, *events.ClientOutdated,
			*events.Disconnected, *events.ConnectFailure, *events.TemporaryBan, *events.LoggedOut,
			*events.PairPasskeyRequest, *events.PairPasskeyError, *events.PairPasskeyConfirmation:
			select {
			case updates <- event:
			case <-watch.Done():
			}
		}
	})
	defer func() {
		stop()
		client.RemoveEventHandler(handler)
	}()

	// Connect's socket outlives the pairing UI. Do not bind its lifetime to ctx.
	if err := client.Connect(); err != nil {
		return pairingError("连接 WhatsApp", err)
	}
	issued := false
	for {
		select {
		case <-ctx.Done():
			return pairingError("等待关联确认", ctx.Err())
		case update := <-updates:
			switch event := update.(type) {
			case *events.QR:
				if issued {
					continue
				}
				// The first QR event signals that the server is ready for phone pairing.
				deadline, cancel := context.WithTimeout(ctx, 20*time.Second)
				code, err := client.PairPhone(deadline, phone, true, wa.PairClientChrome, "Chrome (Mac OS)")
				cancel()
				if err != nil {
					return pairingError("申请关联码", err)
				}
				issued = true
				notify("code", code)
			case *events.PairSuccess:
				return nil
			case *events.PairError:
				return pairingError("确认关联", event.Error)
			case *events.ClientOutdated:
				return errors.New("WhatsApp 要求更新关联客户端，请更新声桥后重试")
			case *events.ConnectFailure:
				return fmt.Errorf("WhatsApp 拒绝连接（%d），请检查官方 WhatsApp 的账号状态", int(event.Reason))
			case *events.Disconnected:
				return errors.New("与 WhatsApp 的连接已断开，请确认本机可以连接 WhatsApp 后重试")
			case *events.TemporaryBan, *events.LoggedOut:
				return errors.New("WhatsApp 已限制或结束本次会话，请在官方 App 查看账号状态")
			case *events.PairPasskeyError:
				return pairingError("确认设备验证", event.Error)
			case *events.PairPasskeyConfirmation:
				if !event.SkipHandoffUX {
					return errors.New("WhatsApp 要求核对通行密钥，此测试版暂不支持这项验证")
				}
				if err := client.SendPasskeyConfirmation(ctx); err != nil {
					return pairingError("确认设备验证", err)
				}
			case *events.PairPasskeyRequest:
				return errors.New("WhatsApp 要求使用通行密钥关联，此测试版暂不支持这项验证")
			}
		}
	}
}

// Upstream errors can contain a raw protocol message or a phone JID. Only pass
// the request stage and the numeric server status to the UI.
func pairingError(stage string, cause error) error {
	var iq *wa.IQError
	switch {
	case errors.As(cause, &iq) && iq.Code > 0:
		advice := "请在官方 WhatsApp 查看账号状态后重试"
		switch iq.Code {
		case 400, 404:
			advice = "请核对国家区号和官方 WhatsApp 注册号码"
		case 419:
			advice = "请检查 WhatsApp 的已关联设备数量"
		case 429:
			advice = "请求过于频繁，请稍后再试"
		case 500, 503:
			advice = "WhatsApp 服务暂时无法处理，请稍后再试"
		}
		return fmt.Errorf("%s失败（WhatsApp %d）。%s", stage, iq.Code, advice)
	case errors.Is(cause, context.Canceled):
		return fmt.Errorf("%s已取消", stage)
	case errors.Is(cause, context.DeadlineExceeded), errors.Is(cause, wa.ErrIQTimedOut):
		return fmt.Errorf("%s超时，请检查网络后重新关联", stage)
	default:
		return fmt.Errorf("%s失败，请确认官方 WhatsApp 可联网后重试", stage)
	}
}
