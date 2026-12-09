"""Persistent player-transfer audit on the active database dialect.

Runs on SQLite in the ordinary shards and on Postgres through pg_suites.sh.
Covers exact item/money snapshots, rollback, deletion-independent history,
ordinary mob-loot exclusion and the RMT report's grouping rules.
"""
import json
import os
import sys
import tempfile
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "tools"))

import accounts  # noqa: E402
import auction  # noqa: E402
import inventory  # noqa: E402
import items  # noqa: E402
import mail  # noqa: E402
import storage  # noqa: E402
import transfer_report  # noqa: E402
import testkit  # noqa: E402
from testkit import check, fails  # noqa: E402

if not storage.using_postgres():
    accounts.DB_PATH = os.path.join(tempfile.mkdtemp(), "transfer-log.db")
st = accounts.Store()
now = 1_800_000_000


def character(login, nick):
    account, _ = st.register(login, "secret")
    char, _ = st.create_character(account, nick, 0, "1")
    return account, char


def thing(owner, type_id=7620, count=1, brk=0):
    fields = inventory.new_fields(type_id, count)
    root = fields.pop("root")
    fields["brk"] = brk
    return st.create_item(owner, type_id, root, **fields)


def events(channel=None):
    sql = "SELECT * FROM transfer_log"
    args = ()
    if channel:
        sql += " WHERE channel = ?"
        args = (channel,)
    return [dict(r) for r in st.db.execute(sql + " ORDER BY id", args)]


aa, a = character("audit_alice", "AuditAlice")
ba, b = character("audit_bob", "AuditBob")
ca, c = character("audit_carol", "AuditCarol")

if storage.using_postgres():
    audit_index = st.db.execute(
        "SELECT indexname FROM pg_indexes WHERE tablename = 'transfer_log'"
        " AND indexname = 'transfer_log_by_channel_ref'").fetchone()
else:
    audit_index = st.db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'index'"
        " AND name = 'transfer_log_by_channel_ref'").fetchone()
check("mail audit metadata lookup has its composite index", audit_index is not None, True)

# Barter: a gold ingot with no money still leaves an exact directional row.
ingot = thing(a, brk=7)
check("item-only barter is audited with both account ids and item fields",
      st.barter_swap([(ingot, b)], [(a, 0, 0), (b, 0, 0)],
                     transfers=[(a, b, 0, 0), (b, a, 0, 0)]), None)
row = events("barter")[-1]
check("barter audit payload",
      (row["from_char"], row["to_char"], row["from_account"], row["to_account"],
       row["afro"], row["gold"], json.loads(row["items_json"])),
      (a, b, aa, ba, 0, 0,
       [{"uniq": ingot["uniq"], "type_id": 7620, "count": 1, "dur": 7}]))

first, second = thing(a), thing(a)
st.update_item(second["uniq"], count=2)
offered_second = dict(st.item(second["uniq"]), count=1)
before = len(events("barter"))
stale = st.barter_swap([(first, b), (offered_second, b)],
                       [(a, 0, 0), (b, 0, 0)],
                       transfers=[(a, b, 0, 0)])
check("stale barter rolls its audit back with earlier item moves",
      (stale, st.item(first["uniq"])["char_id"], len(events("barter"))),
      (second["uniq"], a, before))

ungrossed = thing(a)
st.set_money(a, 100, 0)
c_money = st.money(c)
try:
    st.barter_swap([(ungrossed, c)], [(a, 90, 0), (c, 10, 0)])
except ValueError:
    pass
else:
    fails.append("money barter without gross transfers unexpectedly succeeded")
check("money barter without gross transfers rolls back instead of logging net",
      (st.item(ungrossed["uniq"])["char_id"], st.money(a), st.money(c),
       len(events("barter"))), (a, (100, 0), c_money, before))

# Mail send and actual unpack survive clearing and deleting the letter.
parcel = thing(a, 4796)
snap = mail.snapshot(parcel)
st.delete_item(parcel["uniq"])
letter = st.mail_send(b, a, mail.LETTER, "audit", "audit", 25, 0,
                      json.dumps([snap]))
check("mail send records parcel and money",
      [(r["from_char"], r["to_char"], r["afro"], json.loads(r["items_json"]))
       for r in events("mail_send")],
      [(a, b, 25, [{"uniq": parcel["uniq"], "type_id": 4796, "count": 1, "dur": 0}])])


class Session:
    def __init__(self, char_id=b, nick="AuditBob", afro=0, gold=0):
        self.char_id = char_id
        self.nick = nick
        self.ch = SimpleNamespace(afro=afro, gold=gold)
        self.inv = SimpleNamespace()
        self.sent = []

    def character(self):
        return self.ch

    def send(self, cmd, **params):
        self.sent.append((cmd, params))

    def answer(self, text):
        pass

    def say(self, text):
        pass

    def push_money(self):
        pass


sess = Session()
mailbox = mail.Mail(sess, st, SimpleNamespace(by_pid=lambda _pid: None))
mailbox.uldml({"id": str(letter["id"])})
takes = events("mail_take")
take_snap = json.loads(takes[-1]["items_json"])[0]
check("mail take records original snapshot after mail was zeroed",
      (len(takes), takes[-1]["from_char"], takes[-1]["to_char"], takes[-1]["afro"],
       take_snap["uniq"], take_snap["type_id"], st.mail_letter(letter["id"])["items_json"]),
      (1, a, b, 25, parcel["uniq"], 4796, "[]"))
check("mail take links the old serial to the new owned item",
      (take_snap["new_uniq"] != parcel["uniq"], st.item(take_snap["new_uniq"])["char_id"]),
      (True, b))
st.mail_delete(letter["id"])
check("deleting mail does not erase transfer history", len(events("mail_take")), 1)

cod_item = thing(a)
cod_letter = st.mail_send(b, a, mail.TRADE, "cod", "cod", 50, 0,
                          json.dumps([mail.snapshot(cod_item)]))
st.delete_item(cod_item["uniq"])
check("COD asking price is not recorded as money sent",
      (events("mail_send")[-1]["afro"],
       json.loads(events("mail_send")[-1]["meta_json"])["cod"]), (0, True))
before = len(events("mail_take"))
mailbox.uldml({"id": str(cod_letter["id"])})
check("insufficient COD funds leave no take event or cleared parcel",
      (len(events("mail_take")), st.mail_letter(cod_letter["id"])["afro"],
       st.mail_letter(cod_letter["id"])["items_json"] != "[]"), (before, 50, True))

# Successful COD records the goods once and the payment only through its letter.
st.set_money(b, 100, 0)
sess.ch.afro = 100
mailbox.uldml({"id": str(cod_letter["id"])})
check("COD unpack records goods without a manual reverse payment",
      [(r["from_char"], r["to_char"]) for r in events("mail_take")[before:]],
      [(a, b)])
payment = next(r for r in st.mail_inbox(a) if r["subject"].startswith("Оплата:"))
payment_send_meta = json.loads(events("mail_send")[-1]["meta_json"])
check("COD payment letter carries its audit link",
      (payment["from_char"], payment["to_char"], payment["afro"],
       payment_send_meta["cod_payment"], payment_send_meta["orig_mail"]),
      (b, a, 50, True, cod_letter["id"]))
seller_session = Session(a, "AuditAlice")
seller_box = mail.Mail(seller_session, st, SimpleNamespace(by_pid=lambda _pid: None))
seller_box.uldml({"id": str(payment["id"])})
payment_takes = [r for r in events("mail_take")
                 if json.loads(r["meta_json"]).get("cod_payment")]
check("COD payment is recorded once when the seller takes it",
      [(r["from_char"], r["to_char"], r["afro"], json.loads(r["meta_json"])["orig_mail"])
       for r in payment_takes], [(b, a, 50, cod_letter["id"])])

# A returned parcel has one return event and no second event when unpacked.
return_item = thing(a, 4796)
return_letter = st.mail_send(b, a, mail.LETTER, "return", "return", 0, 0,
                             json.dumps([mail.snapshot(return_item)]))
st.delete_item(return_item["uniq"])
mailbox.rmvml({"id": str(return_letter["id"])})
returned = events("mail_send")[-1]
check("returning mail records the reverse custody direction once",
      (returned["from_char"], returned["to_char"],
       json.loads(returned["meta_json"])["returned"]), (b, a, True))
before = len(events("mail_take"))
seller_box.uldml({"id": str(return_letter["id"])})
check("unpacking a returned parcel does not duplicate its audit", len(events("mail_take")), before)

# Auction close stores seller, buyer, gross final price and the sold item.
sale_item = thing(a, 25586)
sale_snap = mail.snapshot(sale_item)
lot = st.auction_list(sale_item["uniq"], a, dict(
    type_id=25586, root=sale_snap["root"], item_json=json.dumps(sale_snap),
    seller=a, seller_name="AuditAlice", currency=auction.AFRO,
    start_bid=100, buyout=500, fee=0, hours=24, created_at=now, ends_at=now + 60))
before_system_mail = len(events("mail_send"))
sent = st.auction_close(lot["id"], auction.settle(lot, b, 500, "AuditBob"),
                        sale=(b, 500))
sales = events("auction_sale")
check("auction system letters do not inflate the player transfer log",
      len(events("mail_send")), before_system_mail)
check("completed auction survives lot deletion",
      (sent is not None, st.auction_lot(lot["id"]), len(sales),
       sales[-1]["from_char"], sales[-1]["to_char"], sales[-1]["afro"],
       sales[-1]["ref"], json.loads(sales[-1]["items_json"])),
      (True, None, 1, a, b, 500, lot["id"],
       [{"uniq": sale_item["uniq"], "type_id": 25586, "count": 1, "dur": 0}]))
check("a lost auction close race writes no duplicate audit",
      (st.auction_close(lot["id"], sale=(b, 500)), len(events("auction_sale"))),
      (None, 1))

# Ordinary PvE loot is silent; manual and PvP player transfers are not.
mob = thing(0)
st.lay_down({mob["uniq"]: now + 100}, (100, None, None), 10)
st.pick_up([mob["uniq"]], b, inventory.BAG)
check("ordinary mob loot writes no transfer", events("ground_pickup"), [])

manual = thing(a)
st.update_item(manual["uniq"], char_id=0, slot=inventory.BAG)
st.lay_down({manual["uniq"]: now + 100}, (100, None, None), 11,
            drop_owner=a, drop_reason="manual")
st.pick_up([manual["uniq"]], b, inventory.BAG)
check("another character picking up a manual drop is audited",
      [(r["from_char"], r["to_char"], r["ref"], json.loads(r["items_json"]))
       for r in events("ground_pickup")],
      [(a, b, 100, [{"uniq": manual["uniq"], "type_id": 7620, "count": 1, "dur": 0}])])

pvp = thing(a)
st.update_item(pvp["uniq"], char_id=0, slot=inventory.BAG)
st.lay_down({pvp["uniq"]: now + 100}, (100, None, None), 12,
            drop_owner=a, drop_reason="pvp_death")
st.pick_up([pvp["uniq"]], b, inventory.BAG)
check("PvP death loot has its own channel",
      [(r["from_char"], r["to_char"], json.loads(r["meta_json"])["reason"])
       for r in events("pvp_loot")], [(a, b, "pvp_death")])

rollback = thing(a)
st.update_item(rollback["uniq"], char_id=0, slot=inventory.BAG)
st.lay_down({rollback["uniq"]: now + 100}, (100, None, None), 13,
            drop_owner=a, drop_reason="manual")
before = len(events())
try:
    st.pick_up([rollback["uniq"], rollback["uniq"] + 9999], b, inventory.BAG)
except ValueError:
    pass
else:
    fails.append("invalid second ground item unexpectedly succeeded")
check("ground failure rolls back the first item and its audit",
      (st.item(rollback["uniq"])["char_id"], len(events()),
       len(st.on_ground(0))), (0, before, 1))

# Report: one-way valuables, price anomalies and 3+ non-clan fan-out.
def event(event_id, source, target, channel="mail_take", afro=0, gold=0,
          type_id=7620, count=1, meta=None):
    return {"id": event_id, "at": now, "channel": channel,
            "from_char": source, "to_char": target,
            "from_account": source, "to_account": target,
            "afro": afro, "gold": gold, "ref": 0,
            "items": ([] if type_id is None else
                      [{"uniq": event_id, "type_id": type_id, "count": count, "dur": 0}]),
            "meta": meta or {}}


report_rows = [event(1, 1, 2), event(2, 1, 3), event(3, 1, 4),
               event(4, 2, 1), event(5, 5, 6, "auction_sale", afro=1),
               event(6, 7, 8, "auction_sale", afro=10**9, type_id=25586),
               event(7, 1, 5), event(8, 10, 11, gold=500),
               event(9, 11, 10, afro=1, type_id=None),
               event(10, 20, 21, "mail_send", gold=500),
               event(11, 3, 1, "mail_send", meta={"returned": True}),
               event(12, 1, 3, "mail_send")]
report = transfer_report.analyse(report_rows)
check("report uses completed, valuable directions without auction false positives",
      [(r["from_account"], r["to_account"]) for r in report["one_way_valuable_transfers"]],
      [(1, 3), (1, 4), (1, 5), (10, 11)])
check("report flags underpriced valuables and overpriced cheap items",
      [r["reason"] for r in report["auction_anomalies"]],
      ["valuable_underpriced", "cheap_item_overpriced"])
check("report groups one-way fan-out",
      [(r["from_account"], len(r["recipients"])) for r in report["one_way_fanout"]],
      [(1, 3)])
check("mail send and return rows do not duplicate or cancel completed mail",
      [r["id"] for pair in report["one_way_valuable_transfers"]
       if pair["from_account"] == 1 and pair["to_account"] == 3
       for r in pair["events"]], [2])
auction_rows = [event(20 + i, 30, 31 + i, "auction_sale", gold=500)
                for i in range(3)]
auction_report = transfer_report.analyse(auction_rows)
check("ordinary gold auction sellers never enter the one-way graph or fan-out",
      (auction_report["one_way_valuable_transfers"], auction_report["one_way_fanout"]),
      ([], []))

st.close()
print()
if fails:
    print("FAILED %d:" % len(fails))
    for failure in fails:
        print(" -", failure)
    sys.exit(1)
print("transfer log OK (%s)" % ("Postgres" if storage.using_postgres() else "SQLite"))
