package main

import (
	"context"
	"database/sql"
	"regexp"
	"sort"
	"strings"
	"time"

	wa "github.com/polymorfa/hypermeow"
	"github.com/polymorfa/hypermeow/store"
	"github.com/polymorfa/hypermeow/types"
	"github.com/polymorfa/hypermeow/types/events"
)

type contact struct {
	ID         string `json:"id"`
	Name       string `json:"name"`
	Number     string `json:"number"`
	LastActive int64  `json:"lastActive"`
}

type chatRow struct {
	jid  types.JID
	name string
	last int64
}

// The device store already persists address-book names. Retain only the
// identity, display name and time of a direct chat, never its message bodies.
type directory struct {
	db      *sql.DB
	client  *wa.Client
	changed chan struct{}
}

func newDirectory(db *sql.DB, client *wa.Client) (*directory, error) {
	_, err := db.Exec(`CREATE TABLE IF NOT EXISTS shengqiao_direct_chat (
		owner TEXT NOT NULL REFERENCES whatsmeow_device(jid) ON DELETE CASCADE,
		peer TEXT NOT NULL, name TEXT NOT NULL, last_active INTEGER NOT NULL,
		PRIMARY KEY(owner, peer))`)
	if err != nil {
		return nil, err
	}
	d := &directory{db: db, client: client, changed: make(chan struct{}, 1)}
	client.AddEventHandler(d.onEvent)
	return d, nil
}

var lidUser = regexp.MustCompile(`^[1-9][0-9]{0,19}$`)

func directJID(jid types.JID) types.JID {
	jid = jid.ToNonAD()
	switch jid.Server {
	case types.LegacyUserServer, types.DefaultUserServer:
		if number.MatchString(jid.User) {
			return types.NewJID(jid.User, types.DefaultUserServer)
		}
	case types.HiddenUserServer:
		if lidUser.MatchString(jid.User) {
			return jid
		}
	}
	return types.EmptyJID
}

func parseDirectJID(raw string) types.JID {
	if strings.Count(raw, "@") != 1 {
		return types.EmptyJID
	}
	jid, err := types.ParseJID(raw)
	if err != nil {
		return types.EmptyJID
	}
	return directJID(jid)
}

func dialTarget(target, phone string) types.JID {
	if target != "" {
		return parseDirectJID(target)
	}
	if number.MatchString(phone) {
		return types.NewJID(phone, types.DefaultUserServer)
	}
	return types.EmptyJID
}

func (d *directory) signal() {
	select {
	case d.changed <- struct{}{}:
	default:
	}
}

func firstName(names ...string) string {
	for _, raw := range names {
		if s := strings.TrimSpace(raw); s != "" {
			return s
		}
	}
	return ""
}

func (d *directory) onEvent(raw any) {
	switch e := raw.(type) {
	case *events.HistorySync:
		var rows []chatRow
		for _, c := range e.Data.GetConversations() {
			jid := parseDirectJID(c.GetID())
			if jid.IsEmpty() {
				continue
			}
			// A history record may supply both addresses before the LID cache is populated.
			if pn := parseDirectJID(c.GetPnJID()); jid.Server == types.HiddenUserServer && pn.Server == types.DefaultUserServer {
				jid = pn
			}
			rows = append(rows, chatRow{jid, firstName(c.GetDisplayName(), c.GetName(), c.GetUsername()), int64(max(c.GetConversationTimestamp(), c.GetLastMsgTimestamp()))})
		}
		d.remember(d.client.Store.GetJID(), rows)
		d.signal()
	case *events.Message:
		jid := directJID(e.Info.Chat)
		if jid.IsEmpty() || e.Info.IsGroup {
			return
		}
		name := ""
		if !e.Info.IsFromMe {
			name = e.Info.PushName
		}
		d.remember(d.client.Store.GetJID(), []chatRow{{jid, name, e.Info.Timestamp.Unix()}})
	case *events.DeleteChat:
		if peer := directJID(e.JID); !peer.IsEmpty() {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			defer cancel()
			var alt types.JID
			if peer.Server == types.HiddenUserServer {
				alt, _ = d.client.Store.LIDs.GetPNForLID(ctx, peer)
			} else {
				alt, _ = d.client.Store.LIDs.GetLIDForPN(ctx, peer)
			}
			_, _ = d.db.ExecContext(ctx, `DELETE FROM shengqiao_direct_chat WHERE owner=? AND peer IN (?,?)`, d.client.Store.GetJID().String(), peer.String(), alt.String())
			d.signal()
		}
	case *events.Contact, *events.LIDContact, *events.PushName, *events.BusinessName, *events.AppStateSyncComplete:
		d.signal()
	}
}

func (d *directory) remember(owner types.JID, rows []chatRow) {
	if len(rows) == 0 || owner.IsEmpty() {
		return
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	tx, err := d.db.BeginTx(ctx, nil)
	if err != nil {
		return
	}
	defer tx.Rollback()
	stmt, err := tx.PrepareContext(ctx, `INSERT INTO shengqiao_direct_chat(owner,peer,name,last_active) VALUES (?,?,?,?)
	ON CONFLICT(owner,peer) DO UPDATE SET
	name=CASE WHEN excluded.name<>'' AND (name='' OR excluded.last_active>=last_active) THEN excluded.name ELSE name END,
	last_active=MAX(last_active,excluded.last_active)`)
	if err != nil {
		return
	}
	defer stmt.Close()
	for _, row := range rows {
		if _, err = stmt.ExecContext(ctx, owner.String(), row.jid.String(), row.name, row.last); err != nil {
			return
		}
	}
	if tx.Commit() == nil {
		d.signal()
	}
}

func (d *directory) list(ctx context.Context) ([]contact, error) {
	device := d.client.Store
	book, err := device.Contacts.GetAllContacts(ctx)
	if err != nil {
		return nil, err
	}
	rows, err := d.db.QueryContext(ctx, `SELECT peer,name,last_active FROM shengqiao_direct_chat WHERE owner=?`, device.GetJID().String())
	if err != nil {
		return nil, err
	}
	defer rows.Close()
	var chats []chatRow
	var lids []types.JID
	for rows.Next() {
		var raw string
		var chat chatRow
		if err := rows.Scan(&raw, &chat.name, &chat.last); err != nil {
			return nil, err
		}
		chat.jid = parseDirectJID(raw)
		if chat.jid.IsEmpty() {
			continue
		}
		chats = append(chats, chat)
		if chat.jid.Server == types.HiddenUserServer {
			lids = append(lids, chat.jid)
		}
	}
	if err := rows.Err(); err != nil {
		return nil, err
	}
	for jid := range book {
		if jid.Server == types.HiddenUserServer {
			lids = append(lids, jid.ToNonAD())
		}
	}
	var aliases map[types.JID]types.JID
	if reverse, ok := device.LIDs.(store.LIDBatchReverseStore); ok && len(lids) > 0 {
		aliases, err = reverse.GetManyPNsForLIDs(ctx, lids)
		if err != nil {
			return nil, err
		}
	}
	return mergeContacts(book, chats, aliases, device.GetJID(), device.GetLID()), nil
}

func mergeContacts(book map[types.JID]types.ContactInfo, chats []chatRow, aliases map[types.JID]types.JID, self, selfLID types.JID) []contact {
	type entry struct {
		contact
		priority int
		nameTime int64
	}
	byJID := make(map[types.JID]entry)
	merge := func(jid types.JID, name string, priority int, last int64, onlyIfPresent bool) {
		jid = directJID(jid)
		if jid.IsEmpty() || jid == selfLID.ToNonAD() {
			return
		}
		if pn, ok := aliases[jid]; ok && directJID(pn).Server == types.DefaultUserServer {
			jid = directJID(pn)
		}
		if jid == self.ToNonAD() {
			return
		}
		item, exists := byJID[jid]
		if onlyIfPresent && !exists {
			return
		}
		item.ID = jid.String()
		if jid.Server == types.DefaultUserServer {
			item.Number = jid.User
		}
		prefer := priority > item.priority
		if priority == item.priority {
			prefer = last > item.nameTime || (last == item.nameTime && name < item.Name)
		}
		if name != "" && prefer {
			item.Name = name
			item.priority = priority
			item.nameTime = last
		}
		item.LastActive = max(item.LastActive, last)
		byJID[jid] = item
	}
	for _, chat := range chats {
		merge(chat.jid, chat.name, 1, chat.last, false)
	}
	for jid, info := range book {
		saved := firstName(info.FullName, info.FirstName)
		if saved != "" {
			merge(jid, saved, 3, 0, false)
		} else {
			// Push names can also belong to strangers seen in a group. Use these
			// only for people already present in a direct conversation.
			merge(jid, firstName(info.BusinessName, info.PushName, info.Username), 2, 0, true)
		}
	}
	result := make([]contact, 0, len(byJID))
	for _, item := range byJID {
		if item.Name == "" {
			if item.Number != "" {
				item.Name = "+" + item.Number
			} else {
				item.Name = "WhatsApp 联系人"
			}
		}
		result = append(result, item.contact)
	}
	sort.Slice(result, func(i, j int) bool {
		a, b := result[i], result[j]
		if a.LastActive != b.LastActive {
			return a.LastActive > b.LastActive
		}
		if a.Name != b.Name {
			return a.Name < b.Name
		}
		return a.ID < b.ID
	})
	return result
}
