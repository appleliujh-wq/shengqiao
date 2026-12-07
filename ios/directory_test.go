package main

import (
	"testing"

	"github.com/polymorfa/hypermeow/types"
)

func TestDirectoryMergesSyncedNamesAndRecents(t *testing.T) {
	alice := types.NewJID("12025550101", types.DefaultUserServer)
	aliceLID := types.NewJID("101010101010101010", types.HiddenUserServer)
	bobLID := types.NewJID("202020202020202020", types.HiddenUserServer)
	saved := types.NewJID("12025550102", types.DefaultUserServer)
	self := types.NewJID("12025550103", types.DefaultUserServer)
	group := types.NewJID("111222", types.GroupServer)
	unknown := types.NewJID("12025550104", types.DefaultUserServer)
	book := map[types.JID]types.ContactInfo{
		alice: {FullName: "Alice Example"}, saved: {FirstName: "Charlie Example"}, self: {FullName: "Self"},
		unknown: {PushName: "Someone in a group"}, group: {FullName: "Group"},
	}
	rows := []chatRow{{aliceLID, "Older push name", 100}, {alice, "", 150}, {bobLID, "Bob Example", 200}}
	r := mergeContacts(book, rows, map[types.JID]types.JID{aliceLID: alice}, self, types.EmptyJID)
	if len(r) != 3 {
		t.Fatalf("unexpected direct contacts: %d", len(r))
	}
	if r[0].Name != "Bob Example" || r[0].Number != "" || r[0].ID != bobLID.String() {
		t.Fatal("private ID was treated as a phone number")
	}
	if r[1].Name != "Alice Example" || r[1].LastActive != 150 || r[1].Number != alice.User {
		t.Fatal("wrong name, number or activity when merging aliases")
	}
	if r[2].Name != "Charlie Example" || r[2].LastActive != 0 {
		t.Fatal("saved contact without chat should be listed after recents")
	}
}

func TestDialTargetSupportsPrivateContactsWithoutGuessingNumbers(t *testing.T) {
	lid := "101010101010101010@lid"
	if dialTarget(lid, "").String() != lid {
		t.Fatal("lost LID namespace")
	}
	if dialTarget("", "12025550101").String() != "12025550101@s.whatsapp.net" {
		t.Fatal("manual number is not a phone JID")
	}
	for _, id := range []string{"123456789@g.us", "news@newsletter", "123456789@s.whatsapp.net@lid", "not-a-number@lid"} {
		if !dialTarget(id, "12025550101").IsEmpty() {
			t.Fatal("incorrectly dialled an invalid contact")
		}
	}
}
