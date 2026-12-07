package main

import (
	"context"
	"errors"
	"strings"
	"testing"

	wa "github.com/polymorfa/hypermeow"
)

func TestPairingErrorShowsStageAndSafeReason(t *testing.T) {
	const privateDetails = "private-pairing-details"
	for _, tc := range []struct {
		err  error
		hint string
	}{
		{&wa.IQError{Code: 429, Text: privateDetails}, "WhatsApp 429"},
		{&wa.IQError{Code: 404, Text: privateDetails}, "注册号码"},
		{context.DeadlineExceeded, "超时"},
		{errors.New(privateDetails), "联网"},
	} {
		got := pairingError("申请关联码", tc.err).Error()
		if !strings.Contains(got, tc.hint) || !strings.Contains(got, "申请关联码") || strings.Contains(got, privateDetails) {
			t.Fatalf("unexpected user-facing pairing diagnostic: %s", got)
		}
	}
}
