#!/usr/bin/env python3
"""Report suspicious player-to-player transfers from transfer_log.

Examples:
    python3 tools/transfer_report.py --days 7
    python3 tools/transfer_report.py --days 30 --char 42 --limit 200
    python3 tools/transfer_report.py --db data/lava.db --undercut 0.2 --overprice 20

LAVA_DB_URL selects Postgres, as for the game server. Output is JSON so an
admin can save it, filter it with jq, or feed it into another investigation.
Prices are compared with the auction's current nominal afro valuation; an
anomaly is a lead for review, not proof of RMT.
"""
import argparse
import collections
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "server"))

import accounts  # noqa: E402
import gold_trade  # noqa: E402
import items  # noqa: E402
import mail  # noqa: E402
import progression  # noqa: E402

DAY = 86400


def valuable(row):
    type_id = int(row["type_id"])
    return type_id in mail.GOLD_LOOT_NOT_POSTABLE or gold_trade.gold_priced(
        type_id, items.params_of(type_id) or {})


def decoded(row):
    out = dict(row)
    out["items"] = json.loads(out.pop("items_json") or "[]")
    out["meta"] = json.loads(out.pop("meta_json") or "{}")
    return out


def is_valuable_transfer(row):
    return bool(row["gold"] or any(valuable(item) for item in row["items"]))


def afro_price(row):
    return int(row["afro"]) + int(row["gold"]) * progression.GOLD_TO_AFRO_RATE / 100.0


def nominal_afro(row):
    return sum(float(gold_trade.auction_base(item["type_id"]) or 0) * int(item["count"])
               for item in row["items"])


def clan_accounts(db):
    """Current account pairs sharing at least one clan."""
    pairs = set()
    rows = db.execute(
        "SELECT c.account_id AS from_account, d.account_id AS to_account"
        " FROM clan_members a"
        " JOIN clan_members b ON b.clan_id = a.clan_id AND b.char_id <> a.char_id"
        " JOIN characters c ON c.id = a.char_id"
        " JOIN characters d ON d.id = b.char_id").fetchall()
    for row in rows:
        if row["from_account"] != row["to_account"]:
            pairs.add((int(row["from_account"]), int(row["to_account"])))
    return pairs


def analyse(rows, *, undercut=0.2, overprice=20.0, min_fanout=3, same_clan=()):
    pairs = collections.defaultdict(list)
    for row in rows:
        if row["from_account"] and row["to_account"] \
                and row["from_account"] != row["to_account"]:
            pairs[(row["from_account"], row["to_account"])].append(row)

    one_way = []
    for (source, target), events in sorted(pairs.items()):
        valuable_events = [r for r in events if is_valuable_transfer(r)]
        if valuable_events and not pairs.get((target, source)):
            one_way.append({"from_account": source, "to_account": target,
                            "events": valuable_events})

    anomalies = []
    for row in rows:
        if row["channel"] != "auction_sale" or not row["items"]:
            continue
        nominal = nominal_afro(row)
        if nominal <= 0:
            continue
        price = afro_price(row)
        valuable_items = any(valuable(item) for item in row["items"])
        reason = None
        if valuable_items and price < nominal * undercut:
            reason = "valuable_underpriced"
        elif price > nominal * overprice:
            reason = "cheap_item_overpriced"
        if reason:
            anomalies.append({"reason": reason, "nominal_afro": round(nominal, 2),
                              "price_afro": round(price, 2), "event": row})

    shared = set(same_clan)
    fanout = []
    for source in sorted({source for source, _target in pairs}):
        recipients = {target: events for (a, target), events in pairs.items()
                      if a == source and not pairs.get((target, a))
                      and (a, target) not in shared}
        if len(recipients) >= min_fanout:
            fanout.append({"from_account": source,
                           "recipients": [{"to_account": target, "events": target_events}
                                          for target, target_events in sorted(recipients.items())]})
    return {"one_way_valuable_transfers": one_way,
            "auction_anomalies": anomalies,
            "one_way_fanout": fanout}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=float, default=7.0,
                        help="window in days; 0 means all history (default: 7)")
    parser.add_argument("--db", help="SQLite path; ignored when LAVA_DB_URL is set")
    parser.add_argument("--char", type=int, help="only events involving this character")
    parser.add_argument("--limit", type=int, default=100, help="maximum rows per report section")
    parser.add_argument("--undercut", type=float, default=0.2,
                        help="valuable sale below this fraction of nominal price")
    parser.add_argument("--overprice", type=float, default=20.0,
                        help="sale above this nominal-price multiple")
    parser.add_argument("--min-fanout", type=int, default=3,
                        help="minimum non-reciprocal, non-clan recipients")
    args = parser.parse_args(argv)
    since = 0 if args.days <= 0 else int(time.time() - args.days * DAY)
    store = accounts.Store(args.db) if args.db else accounts.Store()
    try:
        where, params = "at >= ?", [since]
        if args.char is not None:
            where += " AND (from_char = ? OR to_char = ?)"
            params.extend([args.char, args.char])
        rows = [decoded(r) for r in store.db.execute(
            "SELECT * FROM transfer_log WHERE " + where + " ORDER BY at, id", params)]
        report = analyse(rows, undercut=args.undercut, overprice=args.overprice,
                         min_fanout=args.min_fanout,
                         same_clan=clan_accounts(store.db))
    finally:
        store.close()
    report = {key: value[:max(0, args.limit)] for key, value in report.items()}
    report.update({"since": since, "days": args.days, "events": len(rows)})
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
