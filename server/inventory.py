"""Item instances: the bag, the eight slots, a stall, and loading a gun.

Everything the client does with an item goes through an instance id on the
wire, and the client takes the item's class and type out of that id rather
than out of any frame name, so the id layout is the contract this module is
built around.

The oid, as the client reads it
-------------------------------

    <uniq hex><type_id: exactly 4 hex><root: exactly 2 hex>

ItemFactory.create hands the string to MDString.parseBigUINT(oid, 4, 2), which
slices from the END: the last 2 characters become the root class, the 4 before
them the type id, and whatever is left in front, `buint.slice(0, length-6)`,
is the serial, read as Number("0x" + rest). Three things follow:

  * The serial has no fixed width. One hex digit is the minimum, because
    Number("0x") is NaN, and StuffManager.createItem drops any id shorter
    than two characters or equal to "0" anyway. There is no maximum short of
    the double the client parses into, exact to 2^53; the rowid used here
    stays many orders below that.
  * Item.set id also computes uID = Number(oid.substr(0, length-6)) -- a
    DECIMAL parse of the same hex serial, NaN whenever a letter appears.
    uID is written there and read nowhere (grepped across all 395 classes),
    so it costs nothing, but it is why the layout is hex-with-fixed-tail and
    not something friendlier.
  * The client never rebuilds the id: BigUINT.toString prefixes "x" and
    concatenates the clusters, and BigUINTCluster(oid) with no size calls
    toString(16) on a String, which returns it unchanged. What is sent back
    in ss_get_di/ss_move/ss_use is byte for byte what ss_ack carried. The
    parser strips the "x" (SCDataParser.getBigUINTData) and keys
    ItemFactory.itemStore on the rest, so every ss_di_*/ss_obj_status frame
    must spell the id exactly as the list did: lowercase, no padding of the
    serial, type and root zero-padded to 4 and 2.

An empty slot is the element "0" (sent as x0): createItem skips it, and the
bank and loot windows treat the first "0" after the bag as the divider
between the bag and the session's own contents.

Containers, in the order ss_ack must list them (PersEquip.ss_ack)
--------------------------------------------------------------

The client reads the ss_ack list against the mask it sent in ss_get -- not
against anything in the frame -- and slices in a fixed order:

    bit 1   splice(0, 6)   head, camouflage, armor, belt, legs, boots
    bit 2   splice(0, 2)   primary, secondary
    bit 8   the rest       bag
    bit 16  Bank/Loot: everything after the first "0" is the session

A slot code in ss_move/ss_obj_move is maskIndex << 8 | index, which gives the
numbers below (PersEquip constructor).

The bank (Хранилище)
--------------------

One storage per character, shared by every city bank: its rows are ordinary
items rows with slot BANK (16 << 8, the session bit), so nothing new is
needed to keep them, and a stored thing keeps its oid -- the client takes an
item back out under the very id it put it in with. The code never reaches
the wire: the bank window addresses a stored thing by its oid alone and
never sends ss_move, and find() does not see these rows at all, so selling,
posting, using, splitting or moving one is refused as "not found" by the
same check that refuses somebody else's item. They are not carried weight
and are not in the backpack the corpse drops from.
"""
import asyncio
import contextlib
import json
import logging
import math
import os
import random
import secrets
import time
from functools import lru_cache

import bank_storage
import craft
import gold_trade
import holdings
import mortimer
import items
import new_year
import prison_armbands
import item_templates
import pace
import progression
import restore_policy
import repair_policy
import quests
import sets
import setcraft
import storage
import trophies
import world
from protocol import BigUInt, Str

log = logging.getLogger("lava")

@lru_cache(maxsize=4096)
def _bank_quest_type(type_id):
    """Cache only the static filter flag, never ownership or transfer eligibility."""
    return type_id not in new_year.BANK_STACKABLE and bool((items.params_of(type_id) or {}).get('quest'))


# --- the oid ----------------------------------------------------------------

def oid(uniq, type_id, root):
    return "%x%04x%02x" % (uniq, type_id, root)


def oid_of(row):
    return oid(row["uniq"], row["type_id"], row["root"])


def parse_oid(text):
    """(uniq, type_id, root) from a wire id without its "x", or None."""
    text = str(text or "").strip().lower()
    if len(text) < 7:
        return None
    try:
        return int(text[:-6], 16), int(text[-6:-2], 16), int(text[-2:], 16)
    except ValueError:
        return None


EMPTY = BigUInt("0")

# --- containers -------------------------------------------------------------

HEAD, CAMO, ARMOR, BELT, LEGS, BOOTS = 256, 257, 258, 259, 260, 261
PRIMARY, SECONDARY = 512, 513
BAG = 2048

WEAR_SLOTS = (HEAD, CAMO, ARMOR, BELT, LEGS, BOOTS)
HAND_SLOTS = (PRIMARY, SECONDARY)
# On the character rather than in the bag: what the level rule guards.
BODY_SLOTS = WEAR_SLOTS + HAND_SLOTS
# The five a clothing set is counted over (PersEquip.getNumOfSetItem): the
# belt is never one of them.
SET_SLOTS = (HEAD, CAMO, ARMOR, LEGS, BOOTS)

# ss_get masks (Bag/Slot.maskIndex in the PersEquip constructor)
MASK_WEAR, MASK_HANDS, MASK_BAG, MASK_SESSION = 1, 2, 8, 16

# Historical reference used by older fixtures; runtime checks use
# Inventory.carry_limit(), the same character-derived grams as rp_info.
MAX_WEIGHT = 50000

# Trader multipliers, as sent in userInfo_Trader (server.send_npc_info). The
# client multiplies prices by them before it shows them, so a change on one
# side without the other shows one price and charges another.
# Which piece of clothing a blow lands on. Seeded from the environment like
# combat's own, so a test that fixes LAVA_SEED gets the same wear twice.
RNG = (random.Random(int(os.environ["LAVA_SEED"])) if os.environ.get("LAVA_SEED")
       else random.Random())

PMOD = 1
BASE_PURCHASE = dict(pmod=0.9)
# What the trader pays back. The owner's rule: a thing loses three tenths of
# its worth the moment it is bought, and after that it is worth whatever is
# left of it -- the quality factor in sell() carries the rest.
#
# It has to be a number the CLIENT is told rather than a discount applied
# behind its back: ItemContainer.showCost multiplies by smod itself before it
# draws the price, so a server that sent one number and charged another would
# be showing the player a lie.
SMOD = float(gold_trade.NPC_SALE_SHARE)
GOLD_SALE_QUOTE_SECONDS = 60
# Whether a stall buys a thing priced in gold alone (cost 0, g_cost > 0) for
# afro: its gold price at the one rate (progression.GOLD_TO_AFRO_RATE), then
# SMOD and the quality as any sale. Off (2026-09-28, with the rate at
# 50 000): the shipped client never offers such a sale -- TradeInterface.
# checkSellItem answers cost 0 with «Вы не можете продать некоторые
# предметы» before anything is sent -- and the wiki marks 426 of 437 G
# columns «Допустимость продажи/обмена: Нет». At the rate a G thing got
# for nothing (a quest's reward, a drop) would sell for ten to twelve times
# its afro twin, a tap of afro only a patched client reaches. True turns
# the sale back on.
# Retained only for the legacy unconfirmed path. G commerce uses
# gold_trade.sale_unit and a server-bound confirmation instead.
SELL_GOLD_ONLY = False
# The repair multiplier, likewise sent and likewise obeyed:
# RepairInterface.repairCostCount draws floor(rmod * (1-q) * cost * repair_mod).
# At 1 a thing worn to nothing cost its whole price to mend, a Walther P99
# 2800 afro, and came back with nine tenths of its ceiling (REPAIR_KEEPS):
# never cheaper than a new one, so nobody had a reason to mend anything.
# Neither rmod nor any type's repair_mod survives from the original; this
# one figure, sent with every trader, sets the price for every thing:
# three tenths of the price for a gun mended from broken, 840 afro for the
# P99. LAVA_REPAIR_MOD moves it.
RMOD = float(os.environ.get("LAVA_REPAIR_MOD", "0.3"))
# What a repair leaves of the ceiling (max_break_cur), whichever currency
# pays for it. The original says so in its own words, the hint of «Мертвые
# беззащитны» (texts.xml 59813; quest 23 here, Ибрахим's in the valley,
# whose start the player reads): «При ремонте экипировка чинится на 90%
# от своего предыдущего максимума. Как следствие, чем чаще вы
# ремонтируете снаряжение, тем быстрее оно станет не ремонтопригодным.»
# So a repair brings the thing up to nine tenths of the ceiling it had,
# rounded down, and that is its ceiling from then on; the wiki's «Ремонт»
# adds that once it is worn to nothing and «ремонт не возможен, то предмет
# можно восстановить только за Голд» (UPD_RESTORE). It used to be two per
# cent of the factory ceiling per afro repair and nothing at all for a gold
# one: neither is the original's, and the game's own hint told the player
# the rule it did not keep.
#
# A thing worn by less than a tenth is made whole where it stands: its
# ceiling comes down to its durability, which is less than the tenth, and
# the durability stays. The hint read to the letter would bring it DOWN to
# nine tenths, a repair that takes durability away; refusing it instead is
# worse on the client: the window lists such a thing, prices it and
# enables both buttons, a refusal is a press that does nothing, and in
# «Отремонтировать все» any answer but 0 puts up «Некоторые предметы не
# удалось отремонтировать» and leaves the rest of the list standing though
# mended (RepairInterface.repAllAck). DESIGNED (2026-09-29); the literal
# reading is Inventory.repair without the max() that keeps the durability.
REPAIR_KEEPS = 0.9
# What the client divides an afro repair by to price it in gold, sent in the
# constants frame (server.py, gold_repair_mod; GConstatns falls back to
# 10000 when it is missing): the patched button asks round(afro / this * 100)
# hundredths of an ounce. The intent is par -- the same repair paid in the
# other currency, at the game's one rate (progression.GOLD_TO_AFRO_RATE):
#
#   * the original offers the two as one service, «Ремонт можно произвести
#     как и за Афро так и за Голд» (the wiki's «Ремонт»), and its hint gives
#     every repair the same ceiling rule (REPAIR_KEEPS), whatever it is
#     paid with -- there is no repair that spares the ceiling to charge a
#     premium for;
#   * the one figure the original gives for gold against afro is its rate,
#     «по официальному курсу 1 голд – 40000 афро» (the wiki's «Покупка
#     голд»), and a divisor equal to the rate is exactly par;
#   * «Обмен золота на афро» (c_ga) changes gold at the rate anywhere, so a
#     divisor under it only makes the gold button a worse way to pay the
#     same afro: 40 000 against the rate of 50 000 (the figure set when the
#     rate moved, 2026-09-28) asked a quarter more than changing the gold
#     and pressing the afro button, 10 000 (GConstatns' own default) five
#     times as much.
#
# Round to the nearest hundredth, positive halves up, with a 0.01 minimum.
# The original floor nearly halved some prices: 975 afro is 0.0195 G,
# formerly displayed and charged as 0.01 G. The owner's rule (2026-10-05)
# makes it 0.02 G in both the slot and repair-all, on client and server.
GOLD_REPAIR_MOD = progression.GOLD_TO_AFRO_RATE
# Sent to the repair window. G restoration pays this share of the item
# price times (factory ceiling - current ceiling) / factory ceiling.
# Current damage does not change that price; no lost ceiling means no restore.
GOLD_RESTORE_PRICE_MOD = 1

# cmdAck codes the client words (ErrorReport.as:58-81)
RES_OK = 0
RES_REFUSED = 3
RES_NO_AP = 11
RES_NOT_FOUND = 12
RES_NO_AMMO = 13
RES_WRONG_AMMO = 14
RES_LOADED = 15
RES_BROKEN = 16
RES_NOT_READY = 17
RES_NO_ITEM = 19
RES_NO_MONEY = 21
RES_OVERLOAD = 27
# "У вас не хватает навыков для использования этого предмета." -- the words
# the client has for a thing the character is not up to, and the refusal of
# the level rule (below); the chat names the two levels.
RES_LEVEL = progression.ERR_SKILL
# And one it does not word, so it puts nothing up: for a refusal the chat
# explains better than any of the texts above (barter.RES_CANT is the same).
RES_UNWORDED = 31

# ss_use bits (Item.set actions)
USE_DELETE, USE_LOAD, USE_IDLE, USE_TARGET = 0, 1, 2, 4
USE_ITEM, USE_FIRE, USE_UNLOAD, USE_MODE = 8, 16, 32, 64

# ss_upd codes inside a trade session (Trade.as:11-19)
UPD_CLOSE, UPD_BUY, UPD_SELL, UPD_REPAIR = 0, 1, 2, 3
UPD_BUY_GOLD, UPD_REPAIR_GOLD, UPD_REG_TROPHY, UPD_RESTORE = 4, 5, 6, 7
UPD_BGPOINTS_BUY = 8

SESSION_TRADE = 1

# --- the bank: ss_create s_type=3 --------------------------------------------
SESSION_BANK = 3                # StuffManager.SESSION_BANK
# ss_upd codes in a bank session (Bank.as:13-18). 3 and 4 only ever travel
# from the server: Bank.ss_upd reads them as the capacity and the load.
BANK_CLOSE, BANK_PUT, BANK_GET, BANK_MAX, BANK_CUR, BANK_INCREASE = 0, 1, 2, 3, 4, 6
# The slot code of a stored row: the session bit, the way BAG is the bag's.
BANK = MASK_SESSION << 8        # 4096
# Capacity in grams. The base is ours to choose -- neither the client, nor
# texts.xml, nor the wiki names one -- and the owner settled on 50 kg, the
# same figure a character carries. The step and its price are not: the bank
# window says in its own text (main.swf, sprite "bankInterface", DefineText
# 716) "Вы можете увеличить размер хранилища на 50 кг за 1 унцию", so every
# ounce paid buys exactly 50 kg, with no ceiling on how many are bought.
BANK_BASE = int(os.environ.get("LAVA_BANK_BASE", "50000"))
BANK_STEP = 50000
BANK_STEP_GOLD = 100            # one ounce: gold travels in hundredths
# A put that does not fit. ErrorReport has no text for 28, so the window
# shows nothing and the reason goes to chat: a worded code would name some
# other failure.
RES_BANK_FULL = 28
# Which inhabitants are banks. Kept here, not in data/npcs.json, because
# tools/npc_editor.py rewrites that file with only the keys it knows and
# would drop a new one. These are the four city banks the wiki describes as
# "Хранилище -- личный банк": the Nubian market's safe (5228), the black
# markets' and Maghreb's (2424), the banker 729 (the Wadi Halfa market, the
# Dongola and Abu Hamed stations, the township, the equipment exchange) and
# Abri's (1170). Clan banks, quest safes and the rest keep their other
# meanings. A type added here must be in names.ALL: its name travels as the
# type id.
BANK_TYPES = frozenset({5228, 2424, 729, 1170})


def is_bank(type_id):
    """Whether an inhabitant of this type opens the personal storage."""
    return type_id in BANK_TYPES


# Which ss_di_* frame describes an instance. ItemFactory registers all six
# and routes each to the same updateItemDI, so the name is documentation
# more than dispatch; the fields are what matters (items.md 1.2).
DI_COMMAND = {
    items.FIRE_ARM: "ss_di_firearm",
    items.WEAR: "ss_di_wear",
    items.HEAL: "ss_di_heal",
    items.AMMO: "ss_di_heap",
    items.TRASH: "ss_di_heap",
    items.COLD_ARM: "ss_di_coldarm",
    items.TROPHY: "ss_di_trophy",
}

# What a fresh character owns, and neither half of it is ours to pick.
#
# The wiki article on the Самострел says in as many words that it is the
# pistol handed out at the very start of the game, and the same article names
# its calibre as "9мм даренные". It used to be 4380 here -- a synthetic gun
# with no article, no name and no numbers of its own, which reached the player
# as the bare string "pistols_1" and a placeholder description.
#
# The pair is indivisible, and swapping one without the other breaks both:
# the Самострел's comp_array is the ten 9mmNato_* records ending in 6188 and
# holds no ordinary 9мм НАТО at all, so load() would answer RES_WRONG_AMMO
# either way round.
STARTER_PISTOL = 25562          # pistols_1_lvl_0, "Самострел", a clip of five
STARTER_AMMO = items.STARTER_ROUNDS             # "9мм даренные", sold twenty to the pack
STARTER_KIT = ((STARTER_PISTOL, 1), (STARTER_AMMO, items.AMMO_PACK))

# The gun goes into the hand, not the bag. Firing and striking both refuse
# anything whose slot is not PRIMARY, so a newborn whose pistol lies in the
# bag meets his first dog with his fists and no way of knowing why.
STARTER_SLOT = {STARTER_PISTOL: PRIMARY}


_UNSET = object()


def di_params(row, store=None, *, trophy=_UNSET):
    """The dynamic fields of one instance, keyed as the client reads them.

    updateProperties copies every key onto the object as is, except "break",
    which lands in __break. cur_mode is mandatory for a firearm: getAP reads
    fire_costs[cur_mode], and an undefined there makes canUse refuse every
    shot in a battle location. A trophy adds who killed whom and when, from
    the store (trophies.di_fields).
    """
    root = row["root"]
    p = {"obj": BigUInt(oid_of(row))}
    if root == items.HEAL:
        p["use_count"] = row["use_count"]
        p['size'] = row['count']
        # Native updateProperties uses Heapable's weight setter. Publish the
        # remaining unit weight once, rather than recalculate it on every UI read.
        p['weight'] = weight_of(dict(row, count=1))
    elif items.heapable(row["type_id"]):
        p["size"] = row["count"]
    elif root == items.TROPHY:
        p["count"] = row["count"]
        if trophy is not _UNSET:
            p.update(trophies.fields_of(trophy) if trophy is not None else dict(trophies.BLANK))
        elif store is not None:
            p.update(trophies.di_fields(store, row["uniq"]))
    else:
        p["break"] = row["brk"]
        p["max_break_cur"] = row["max_break_cur"]
        # Only the scarce source families publish a per-instance quote.
        # A private range template keeps its source's tariff; ordinary DI
        # updates must not rebuild the full static item card after each shot.
        if item_templates.source_type(row["type_id"]) in repair_policy.SCARCE_EQUIPMENT:
            si = items.params_of(row["type_id"]) or {}
            if si.get("repair_factory_scale"):
                # Native updateProperties retains per-instance repair_cost.
                p["repair_cost"] = repair_base_price(si, row["max_break_cur"])
        if root == items.FIRE_ARM:
            p["ammo_count"] = row["ammo_count"]
            p["ammo_type"] = row["ammo_type"]
            p["cur_mode"] = row["cur_mode"]
    return p


def new_fields(type_id, count=1):
    """Column values for a factory-fresh instance of a type."""
    root = items.root_of(type_id)
    si = items.params_of(type_id) or {}
    f = {"root": root, "slot": BAG, "count": 1}
    if items.heapable(type_id):
        f["count"] = max(1, min(int(count), si.get("max_count", 1)))
    if root == items.HEAL:
        f["use_count"] = si.get("use_count", 1)
    elif root in items.BREAKABLE_ROOTS:
        f["brk"] = f["max_break_cur"] = si.get("max_break_abs", 100)
        if root == items.FIRE_ARM:
            f["cur_mode"] = items.first_mode(si.get("fire_mods", [1]))
    return f


# The admin panel's «give item» to a character not in the game wrote a bare
# row until 2026-09-29 (server.apply_admin_action), every dynamic column at
# its default 0 where the one given to a player in the game had new_fields:
# a gun or a set piece at 0 of 0, which the client reads as NaN -- no repair
# window lists it (PersEquip.getBreakedItems), no stall buys it -- a firearm
# at a fire mode that may be off, a medicine with no uses. Filled once per
# database at the server's start (server.main, accounts.run_once), letters
# and lots included, as accounts.relink_heals does its types.
OFFLINE_GIFTS_FIX = "admin-offline-gifts-2026-09-29"
HAND_VALENTINE_SNAPSHOTS_FIX = "hand-valentine-snapshots-2026-11-26"
HAND_VALENTINES_FIX = "hand-valentines-all-storage-2026-11-26"


def repair_legacy_hand_valentines(db):
    """Upgrade every saved gift before accepting clients, including offline owners.

    The v2 marker is independent of the earlier parcel-only migration. All
    item classes, former clothing slots, snapshots and the marker commit
    together through accounts.run_once. Preserve identities and bank storage.
    """
    types = tuple(sorted(items.HAND_VALENTINES))
    slots = tuple(sorted(WEAR_SLOTS))
    type_marks = ','.join('?' for _ in types)
    slot_marks = ','.join('?' for _ in slots)
    db.execute('UPDATE items SET root=?,slot=CASE WHEN slot IN (' + slot_marks + ')'
               ' THEN ? ELSE slot END WHERE type_id IN (' + type_marks + ')'
               ' AND (root<>? OR slot IN (' + slot_marks + '))',
               (items.COLD_ARM, *slots, BAG, *types, items.COLD_ARM, *slots))
    repair_hand_valentine_snapshots(db)


def repair_hand_valentine_snapshots(db):
    """Repair old parcels/lots before any client receives their item IDs.

    Called through accounts.run_once: snapshots, auction root and the
    migration marker commit together. No owner, quantity or price changes.
    """
    for table, column in (("mail", "items_json"), ("auction_lots", "item_json")):
        if table == "auction_lots":
            types = tuple(sorted(items.HAND_VALENTINES))
            marks = ','.join('?' for _ in types)
            rows = db.execute('SELECT id,type_id,root,' + column + ' FROM auction_lots'
                              ' WHERE type_id IN (' + marks + ')', types).fetchall()
        else:
            rows = db.execute("SELECT id,items_json FROM mail WHERE items_json <> '[]'").fetchall()
        for row in rows:
            try:
                snapshots = json.loads(row[column] or "[]")
            except (TypeError, ValueError):
                continue
            if table == 'auction_lots' and (not isinstance(snapshots, dict)
                    or snapshots.get('type_id') != row['type_id']):
                continue
            records = [snapshots] if isinstance(snapshots, dict) else snapshots
            if not isinstance(records, list):
                continue
            changed = False
            for snapshot in records:
                if (isinstance(snapshot, dict) and isinstance(snapshot.get('type_id'), int)
                        and snapshot['type_id'] in items.HAND_VALENTINES
                        and snapshot.get('root') != items.COLD_ARM):
                    snapshot['root'] = items.COLD_ARM
                    changed = True
            if table == 'auction_lots':
                if changed or row['root'] != items.COLD_ARM:
                    db.execute('UPDATE auction_lots SET root=?,item_json=? WHERE id=?',
                               (items.COLD_ARM, json.dumps(snapshots), row['id']))
            elif changed:
                db.execute('UPDATE mail SET items_json=? WHERE id=?',
                           (json.dumps(snapshots), row['id']))


def unfilled(row):
    """{column: value} a bare row of the offline gift (OFFLINE_GIFTS_FIX)
    lacks against a factory-fresh one of its type, {} for any other row. A
    row or a letter's or a lot's snapshot of one (mail.snapshot).

    Nothing else leaves these shapes behind: wear stops at 0 and a repair
    at a ceiling of 1, so a breakable thing at a ceiling of 0 is one that
    never had one -- unless its type has none (max_break_abs 0, a thing
    that does not wear), which new_fields leaves at 0 too; and a medicine
    used up is deleted (combat.use_heal)."""
    si = items.params_of(row["type_id"])
    if si is None:
        return {}
    fresh = new_fields(row["type_id"])
    if fresh["root"] != row["root"]:
        return {}
    if row["root"] in items.BREAKABLE_ROOTS:
        if row["max_break_cur"] or not fresh["max_break_cur"]:
            return {}
        fix = dict(brk=fresh["brk"], max_break_cur=fresh["max_break_cur"])
        mods = si.get("fire_mods", [1])
        if row["root"] == items.FIRE_ARM \
                and not (0 <= row["cur_mode"] < len(mods) and mods[row["cur_mode"]]):
            fix["cur_mode"] = fresh["cur_mode"]
        return fix
    # No evidence that an exhausted classic emitter is an unfilled gift.
    if (row["root"] == items.HEAL and row["type_id"] != items.EMITTER_HEALER
            and row["use_count"] <= 0 < fresh["use_count"]):
        return dict(use_count=fresh["use_count"])
    return {}


def fill_offline_gifts(db):
    """OFFLINE_GIFTS_FIX on a database: every row unfilled() finds in items,
    and in the snapshots letters and lots carry, gets what it lacks. For
    accounts.run_once, which commits it with its record."""
    fields = ("type_id", "root", "brk", "max_break_cur", "cur_mode", "use_count")
    for row in db.execute(
            "SELECT uniq, %s FROM items WHERE (root IN (%s) AND max_break_cur = 0)"
            " OR (root = ? AND use_count <= 0)"
            % (", ".join(fields), ", ".join("?" * len(items.BREAKABLE_ROOTS))),
            tuple(items.BREAKABLE_ROOTS) + (items.HEAL,)).fetchall():
        fix = unfilled(row)
        if fix:
            db.execute("UPDATE items SET %s WHERE uniq = ?"
                       % ", ".join("%s = ?" % k for k in fix),
                       tuple(fix.values()) + (row["uniq"],))
    for table, column in (("mail", "items_json"), ("auction_lots", "item_json")):
        for row in db.execute("SELECT id, %s FROM %s" % (column, table)).fetchall():
            try:
                snaps = json.loads(row[column] or "[]")
            except ValueError:
                continue
            moved = False
            for snap in [snaps] if isinstance(snaps, dict) else snaps:
                if isinstance(snap, dict) and all(f in snap for f in fields):
                    fix = unfilled(snap)
                    snap.update(fix)
                    moved = moved or bool(fix)
            if moved:
                db.execute("UPDATE %s SET %s = ? WHERE id = ?" % (table, column),
                           (json.dumps(snaps), row["id"]))


def weight_of(row, *, unit_weights=None):
    """Grams per remaining dose, rounded up per kit, then per physical stack."""
    if unit_weights is not None:
        key = row['type_id'], row['root']
        if key not in unit_weights:
            si = items.params_of(row['type_id']) or {}
            unit_weights[key] = (si.get('weight', 0),
                row['root'] == items.HEAL or items.heapable(row['type_id']),
                max(1, si.get('use_count', 1)) if row['root'] == items.HEAL else 0)
        w, multiply, uses = unit_weights[key]
    else:
        si = items.params_of(row["type_id"]) or {}
        w = si.get("weight", 0)
        multiply = row['root'] == items.HEAL or items.heapable(row['type_id'])
        uses = max(1, si.get('use_count', 1)) if row['root'] == items.HEAL else 0
    if uses:
        remaining = max(0, min(uses, row.get('use_count', uses)))
        w = math.ceil(w * remaining / uses)
    return w * row['count'] if multiply else w


def fits(row, slot):
    """Whether an instance may occupy a container.

    The client's own drag-and-drop never offers a wrong target, so this is
    the check against a modified client rather than a message to a real one.
    """
    if slot == BAG:
        return True
    if row['type_id'] in new_year.BAG_USE_ITEMS:
        return False
    if row['type_id'] in items.HAND_VALENTINES:
        return slot in HAND_SLOTS and row['root'] == items.COLD_ARM
    root = row["root"]
    if slot in HAND_SLOTS:
        return root in items.HAND_ROOTS
    if slot in WEAR_SLOTS:
        if root != items.WEAR:
            return False
        si = items.params_of(row["type_id"]) or {}
        return si.get("slot_type") == slot - HEAD
    return False


# --- what the gear adds ------------------------------------------------------
#
# The card adds three of the gear's numbers by itself and nothing else: the
# bonus_od of the items in all eight slots and the od of the sets on top of
# ap_max (CharInterface.showOD), and bonus_cp/bonus_ce the same way on top of
# the crit it computes (showKrit). Health, stamina, attributes, skills and
# specialisations it adds nowhere, so they reach it inside rp_info's f_* and
# usrUp's maxima. The three it does add stay out of what is sent -- ap_max
# goes bare, crit is not sent at all -- and are used on this side exactly as
# the card counts them, so the number the player reads is the one rolled
# (the card's one slip, a set counted twice in the firearm's crit, included:
# card_repeat).

# What lends its bonus_* while it is on the body: clothing and weapons. A
# medicine carries the same keys, but for what it does once taken, for
# bonus_act_time (the Салюс and Анестетик lines, +35..+300 health); held in
# a hand it lends nothing. The card would still add a held medicine's
# bonus_cp -- two Альфа-реагент types have one -- and that is the one place
# it and the server part.
GEAR_ROOTS = (items.WEAR, items.FIRE_ARM, items.COLD_ARM)


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0


def unpacked(mask, dense, n):
    """A mask and its dense list as Item.parseNeedBonus reads them: bit i
    takes the next value of the list. A full list of n, zeros elsewhere."""
    out = [0] * n
    if not isinstance(mask, int) or not isinstance(dense, list):
        return out
    j = 0
    for i in range(n):
        if mask >> i & 1:
            if j < len(dense):
                out[i] = _num(dense[j])
            j += 1
    return out


def item_bonus(si):
    """One item's own bonus_* out of its static info, as sets.zero()."""
    b = sets.zero()
    for key in sets.SCALARS:
        b[key] = _num(si.get("bonus_" + key))
    for kind, titles in sets.LISTS:
        b[kind] = unpacked(si.get("bonus_%s_m" % kind), si.get("bonus_%s" % kind), len(titles))
    return b


def _add(total, b):
    for key in sets.SCALARS:
        total[key] += b[key]
    for kind, _titles in sets.LISTS:
        total[kind] = [x + y for x, y in zip(total[kind], b[kind])]


def _on_body(rows):
    return {r["slot"]: r for r in rows if r["slot"] in WEAR_SLOTS or r["slot"] in HAND_SLOTS}


def _counted(on):
    """The type ids that count towards their sets: in SET_SLOTS, unbroken --
    a reworked piece as its rung's (setcraft.base_of), whose set it is."""
    return [setcraft.base_of(r["type_id"]) for s, r in on.items()
            if s in SET_SLOTS and r["brk"] > 0]


def gear_bonus(rows, character=None):
    """Equipment stats and optional carry_grams: the character's
    bonus_* (Character.set_gear) for these item rows.

    An item's own bonus_* counts in any of the eight slots, whole or broken:
    showOD and showKrit read it off whatever is in a slot, as showArmorLevel
    reads armor_class, and Fighter.armor already counts a broken piece's
    armour the same way. A set counts only its pieces in SET_SLOTS that are
    not broken, which is what lights the tooltip's lines
    (PersEquip.getNumOfSetItem), and adds every K up to that count
    (sets.bonuses) once per set, however many slots it fills.

    Each set once, crit and anti-crit included: what the card's firearm
    line counts a second time is card_repeat's. With a character, a worn
    pouch's bonus to a learned specialisation also adds its linked attribute.
    This is temporary gear, never a change to saved base stats. Without a
    character, return declared item/set bonuses for catalogue calculations.
    """
    on = _on_body(rows)
    if character is not None:
        on = {slot: row for slot, row in on.items()
              if not items.residence_gear_use_error(row["type_id"], character)}
    total = sets.zero()
    for row in on.values():
        if row["root"] in GEAR_ROOTS:
            bonus = item_bonus(items.params_of(row["type_id"]) or {})
            if character is not None and row["slot"] == BELT and row["root"] == items.WEAR:
                for spec, value in enumerate(bonus["specs"]):
                    attr = progression.SPEC_ATTRIB[spec]
                    if value and attr is not None and character.spec[spec][0] >= 0:
                        bonus["attribs"][attr] += value
            _add(total, bonus)
    worn = _counted(on)
    _add(total, sets.bonuses(worn))
    capacity = sets.outfit_capacity(worn)
    if capacity:
        total["carry_grams"] = capacity
    return total


def card_repeat(rows, character=None):
    """(crit, anti-crit) the card counts a second time, for these rows.

    showKrit's belt step compares the belt's set with the head, shirt and
    armour and then adds the set of the LEGS, and the legs' own step adds it
    again. So whenever the belt's set is none of those three -- which is
    always once head, shirt and armour are on, the belt being in no set --
    the legs' set gives its cp and ce twice. The player reads that figure
    off the card for a firearm, so the firearm's roll takes it too
    (progression.crit_chance). Nothing else does: the card shows no melee
    crit, and none at all without a firearm in hand (CharInterface.as:383),
    so a blade and a bare-handed target get each set once, as it is.
    """
    on = _on_body(rows)
    if character is not None:
        on = {slot: row for slot, row in on.items()
              if not items.residence_gear_use_error(row["type_id"], character)}

    def set_in(slot):
        # None for an empty slot, as the card's undefined: two empty slots
        # are "the same set" to its != and an empty one differs from set 0.
        row = on.get(slot)
        return None if row is None else sets.set_of(setcraft.base_of(row["type_id"]))

    belt = set_in(BELT)
    legs = set_in(LEGS)
    if legs and belt != set_in(CAMO) and belt != set_in(ARMOR) and belt != set_in(HEAD):
        again = sets.bonuses([t for t in _counted(on) if sets.set_of(t) == legs])
        return again["cp"], again["ce"]
    return 0, 0


# --- the level: who may wear what --------------------------------------------
#
# Gear may be at most three levels above the character. Combat skill
# differences from the character's level scale wear; specialisation gates
# remain independent.
GEAR_LEVEL_ALLOWANCE = 3
_WEAPON_SKILL = {items.FIRE_ARM: progression.SHOOTING, items.COLD_ARM: progression.MELEE}


def gear_level_allowance(type_id):
    return items.equipment_level_allowance(type_id)


def item_level(type_id):
    """The displayed item tier, retained for wear, prices and release rules."""
    si = items.params_of(type_id) or {}
    return max(unpacked(si.get("need_skills_m"), si.get("need_skills"), progression.SKILLS))


def equipment_skill_level(row, character):
    """Temporary combat skills help weapons, never raise character/armour level."""
    skill = _WEAPON_SKILL.get(row['root'])
    return character.level if skill is None else max(character.level, character.skill_level(skill))


def weapon_requirement_error(row, character):
    """Gear requirements shared by equipping and attacking.

    Use effective skills, as on the character card; an unlearned spec is -1,
    so even a declared requirement of zero requires learning that spec.
    """
    if row["root"] not in GEAR_ROOTS:
        return None
    if (row["type_id"] in items.HEAD_SOUVENIRS
            and character.attr(progression.CONSTITUTION) < items.HAT_CONSTITUTION):
        return f'Для головного убора требуется телосложение {items.HAT_CONSTITUTION}.'
    residence_error = items.residence_gear_use_error(row["type_id"], character)
    if residence_error:
        return residence_error
    # Reuse this frame for the tier and masks; rebuilding it for item_level
    # on every shot repeats all catalogue/craft/set overlays.
    si = items.params_of(row["type_id"]) or {}
    required = max(unpacked(si.get("need_skills_m"), si.get("need_skills"), progression.SKILLS))
    allowance = gear_level_allowance(row['type_id'])
    level = equipment_skill_level(row, character)
    if not item_templates.contains(row['type_id']) and required > level + allowance:
        return '«%s»: нужен уровень персонажа %d, у вас %d' % (
            item_title(row["type_id"]), required - allowance, level)
    for field, size, value, titles in (
            ("skills", progression.SKILLS, character.skill_level, progression.SKILL_TITLES),
            ("specs", progression.SPECS, character.spec_level, progression.SPEC_TITLES)):
        mask = si.get("need_" + field + "_m", 0) or 0
        levels = unpacked(mask, si.get("need_" + field), size)
        for i, needed in enumerate(levels):
            if (field == "skills" and i in (progression.MELEE, progression.SHOOTING)
                    and row["type_id"] != items.PROTOTYPE):
                continue
            if not (mask >> i & 1):
                continue
            actual = value(i)
            if actual < needed:
                if field == "specs" and actual < 0:
                    return '«%s»: требуется «%s» %d, специализация не изучена' % (
                        item_title(row["type_id"]), titles[i], needed)
                return '«%s»: требуется «%s» %d, у вас %d' % (
                    item_title(row["type_id"]), titles[i], needed, actual)
    return None


def wearable(row, level, character=None):
    """The same level allowance with or without a loaded character card."""
    if character is not None:
        return weapon_requirement_error(row, character) is None
    if row["root"] in GEAR_ROOTS and items.residence_gear_use_error(row["type_id"], None):
        return False
    if (row["root"] in GEAR_ROOTS and not item_templates.contains(row['type_id'])
            and item_level(row["type_id"]) > level + gear_level_allowance(row['type_id'])):
        return False
    return True


def level_wear_penalty(difference):
    """One to three extra levels wear x1.5, x3 and x4.5; never above x4.5."""
    return min(4.5, 1.5 * difference) if difference > 0 else 1.0


def wear_multiplier(row, character):
    """Use the same effective weapon/base armour level as the equipment gate.

    Factory durability is retained: multiplying by a durability ratio here
    would exceed the agreed x4.5 ceiling and change the advertised steps.
    """
    if row["root"] not in GEAR_ROOTS:
        return 1.0
    return level_wear_penalty(item_level(row["type_id"]) - equipment_skill_level(row, character))


def item_title(type_id):
    """The name the player reads, for a line in chat."""
    import names            # late: names reads every table, inventory is imported by all
    return names.text(items.STRING_ID_OFFSET + type_id).partition("$")[0].strip()


def level_line(row, level):
    """Why a row may not go on, the thing's level against the character's:
    «Наган 1895»: взять в руки можно с 1-го уровня, у вас 0-й."""
    verb = "надеть" if row["root"] == items.WEAR else "взять в руки"
    return "«%s»: %s можно с %d-го уровня, у вас %d-й" % (
        item_title(row["type_id"]), verb,
        max(0, item_level(row["type_id"]) - gear_level_allowance(row['type_id'])), level)


# --- the figure: a full set's look -------------------------------------------
#
# All five counted pieces of one set draw the character as the set's res
# instead of its own body (sets.look). Every client works that out for
# itself about ITS OWN character, from the slots it holds and the res of
# ss_si_set (PersEquip.checkFullSet on every addItem/removeItem). About
# anybody else it cannot: a stranger's ss_ack only stores the wear list
# (PersEquip.ss_ack, `wear_arr = ...`), no slot is filled, and so the look
# has to be told. Two frames can do it, and each only half of it:
#
#   ss_ack;set_res=<res>  -- sets PersInfo.setResID, which PersInfo.persType
#       then prefers to the sex. But only when it is not 0 (`if(set_res)`),
#       so it can never take a set's figure away again; and an ss_ack is
#       only ever the answer to the client's own ss_get, since XMLCCallStack
#       hands every ss_ack to the oldest waiting handler, whoever's it is.
#       So it rides the ss_ack the client asks for when it places somebody
#       (lch;newUser;rtype=-1 -> Player/PlayerRegister.addPlayer ->
#       getStuff(3, id)) and nothing else, and the wearer's own ss_ack
#       carries it too, as the client's `isGamer` branch there expects.
#   ss_obj_move;id=<player>  -- the frame PlayerRegister routes to that
#       player's PersEquip, which empties the `from` slot and fills the
#       `to` slot (from>>8 == 1, to>>8 == 1) and runs checkFullSet after
#       each: setResID becomes null unless all five slots then hold one
#       set, and that set's res if they do. Unasked, and with no queue.
#
# So when a figure changes, everybody else in the room gets look_frames: one
# ss_obj_move per counted slot, head to boots, each naming the slot as both
# `from` and `to` and carrying what is in it now (x0 for nothing). Each
# frame empties its slot first, so setResID is null after the first one
# whatever the client held -- checkFullSet leaves it alone for a full set of
# res 0, and a stale figure would otherwise survive the sequence -- and the
# last one leaves the client's copy of those five slots exactly as they are
# on the server, so its own checkFullSet comes out as sets.look does. What
# it has to learn on the way (ss_si_wear for a type, ss_si_set for a set)
# it asks for itself, and those always come back.
#
# The belt is never sent: getFullSetID does not read it. Nor are the hands:
# a primary in `to` swaps the stranger's gun and plays the holster
# animation (Char.changeWeapon), which is not what happened.
#
# The client picks the new figure up at the next frame it draws of it -- a
# step, a shot, a hit (Char.persType is read per frame by playAnimation).
# Outside war locations a figure standing still has stopped drawing, the
# wearer's own included: a "stand" pass followed by another sets
# one_pass_left, and playAnimation stops after one more frame. In a war
# location it never stops -- extendedStand alternates stand_mili and stand,
# so no pass repeats the last -- and the new figure shows at once. Nothing
# in the protocol restarts a stopped one, and nothing here tries to.
#
# One place no frame reaches: the inspect window. InspectInterface.setPlayer
# calls parseWear with no list, which puts wear_arr -- the list the last
# ss_ack brought -- back on the slots (an empty entry leaves its slot as it
# was) and runs checkFullSet on the result; a player who changed since is
# shown in the old clothes and, until the next frames about them, the old
# figure. The client asks for no fresh list there, and an ss_ack cannot be
# pushed. What can be done is not to take the viewer's copy on trust later:
# ss_get remembers the figure of the wear list it last sent about each
# player, and an answer that is the body's own after one that made a figure
# is followed by look_frames, as after a figure that was shown.


def look_of(rows):
    """What these item rows make of the character's figure: the res of the
    full set on it (sets.look), or 0 for its own body."""
    on = _on_body(rows)
    return sets.look(setcraft.base_of(on[s]["type_id"]) if s in on else None
                     for s in SET_SLOTS)


def look_frames(pid, rows):
    """The five ss_obj_move that bring another client's copy of this
    player's counted slots in line with these rows (see above)."""
    on = _on_body(rows)
    return [("ss_obj_move", {"id": pid,
                             "obj": BigUInt(oid_of(on[s])) if s in on else EMPTY,
                             "to": s, "from": s})
            for s in SET_SLOTS]


# --- the price of a purchase --------------------------------------------------

def js_round(x):
    """AS2's Math.round: halves go up, towards +infinity."""
    return math.floor(x + 0.5)


def as_sent(v):
    """A number as the client parses it off the wire: protocol.encode writes
    a float with %g, six significant digits, and the client computes with
    what it read, not with what we meant."""
    return float("%g" % v) if isinstance(v, float) else v


def repair_gold(afro):
    """Patched RepairInterface price in hundredths of G, nearest hundredth.

    Math.round rounds positive halves up; Python round would use ties to
    even. Keep the client's minimum of 0.01 G.
    """
    return max(1, int(js_round(afro / float(GOLD_REPAIR_MOD) * 100)))


def repair_base_price(si, ceiling=None):
    """Afro valuation for repairs only; gold prices are hundredths of G.

    The client patch supplies this value from Item.getProp("cost") while
    the repair window is open. Trade prices and sale eligibility stay intact.
    """
    if si.get("repair_cost") is not None:
        cost = as_sent(si["repair_cost"])
        factory = si.get("max_break_abs", 0)
        if si.get("repair_factory_scale") and ceiling is not None and factory > 0:
            # Integer valuation is sent exactly (floats use six significant
            # digits). Round upward here, before the native price floor.
            cost = math.ceil(cost * max(0, min(ceiling, factory)) / factory)
        return cost
    cost = as_sent(si.get("cost", 0) or 0)
    if not cost:
        cost = (as_sent(si.get("g_cost", 0) or 0)
                * as_sent(GOLD_REPAIR_MOD) / 100)
    return cost


def repair_rmod(loc_id, trader_type):
    """One advertised/charged rate; warehouse flags only in their own site."""
    site = holdings.site_at(loc_id) if loc_id is not None else None
    return RMOD * 0.7 if (site is not None and site.kind == 'warehouse'
                         and trader_type == site.flag) else RMOD


def visible_stock(store, trader_type, loc_id, char_id):
    stock = items.stock_for(trader_type, loc_id)
    # The certificate is always last. Hiding it preserves all gift indices.
    if trader_type == new_year.TREE and stock and stock[-1] == new_year.CERTIFICATE:
        import ny27_certificate as cert
        import ny27_store as ledger
        aid = store.character(char_id)['account_id']
        if (ledger.claimed(store.db, aid, cert.KEY)
                or cert.capacity(progression.Character.load(store, char_id)) >= len(progression.LEARNABLE)):
            return stock[:-1]
    return stock


def trade_rates(store, loc_id, trader_type, char_id):
    """Local paid-base benefits replace, rather than stack with, other rates."""
    base = holdings.paid_base_for(store, loc_id, char_id)
    if base is not None and trader_type in base.traders:
        return dict(BASE_PURCHASE, smod=float(gold_trade.BASE_SALE_SHARE), rmod=RMOD * 0.5)
    return dict(pmod=PMOD, smod=SMOD, rmod=repair_rmod(loc_id, trader_type))


def purchase_pmod(type_id, rates):
    """The base discount is for ordinary consumables, never gear or valuables."""
    params = items.params_of(type_id) or {}
    if (items.root_of(type_id) in (items.AMMO, items.HEAL)
            and not gold_trade.protected(type_id, params)):
        return rates['pmod']
    return PMOD


def repair_window(si, brk, max_break_cur, rmod=RMOD):
    """Ordinary repair figures and the legacy G-only restore hint, in
    hundredths of an ounce for gold. A/G restore quotes and eligibility are
    supplied separately by restore_policy.quote and gold_trade.client_fields:
    ((afro, gold, restore) in its slot, (afro, gold)
    as its share of the two «Отремонтировать все» sums), restore None without
    a gold valuation. The same doubles in the client's order,
    so a floor lands where the client's lands.

    The slot, RepairInterface.repairCostCount:

      q       = break / max_break_cur                (Breakable.getCurQuality)
      afro    = floor((q ? rmod * (1 - q) : rmod) * cost * repair_mod),
                and 1 where that comes to 0
      gold    = repair_gold(afro) -- of the afro figure shown, its 1 included
      restore = round(g_cost * gold_repair_price_mod * lost_ceiling / factory),
                minimum one hundredth for a positive loss; only G items are eligible

    The two sums, countAllRepairAfroCost and countAllRepairGoldCost, go
    over the same broken things and add floor(cost * (rmod * repair_mod) *
    (1 - q)) and repair_gold of that: no 1 for a 0, and nothing at all for
    a thing with no valuation (their `if (cost)`). Gold-only things use
    their gold price converted at the repair rate, in the slot and sums.
    tools/widescreen.py supplies that valuation only in the repair UI.
    """
    cost = repair_base_price(si, max_break_cur)
    g_cost = as_sent(si.get("g_cost", 0) or 0)
    rmod = as_sent(rmod)
    repair_mod = as_sent(si.get("repair_mod", 1))
    q = brk / float(max_break_cur) if max_break_cur > 0 else float("nan")
    m = rmod if (not q or q != q) else rmod * (1 - q)
    afro = int(math.floor(m * float(cost) * repair_mod)) or 1
    restore = restore_policy.price(
        dict(si, g_cost=g_cost), max_break_cur, as_sent(GOLD_RESTORE_PRICE_MOD)) if g_cost else None
    share = (0, 0)
    if cost:
        # A ceiling of 0 makes q NaN, and the sum NaN with it; such a thing
        # is never listed (NaN < 1 is false, PersEquip.getBreakedItems), and
        # the slot's reading of it -- the whole price -- stands in here.
        each = int(math.floor(float(cost) * (rmod * repair_mod) * (1 - q if q == q else 1)))
        share = (each, repair_gold(each))
    return (afro, repair_gold(afro), restore), share


def repair_prices(si, brk, max_break_cur, rmod=RMOD):
    """(afro repair, gold repair, legacy G restore hint), gold in hundredths.
    Actual A/G restoration uses restore_policy.quote to choose its currency.
    Ordinary repair never charges more than the window showed.

    The window shows a repair's price twice, in the slot and as a share of
    «Отремонтировать все», and both send the same ss_upd for each thing
    (Trade.repairItem), so the server cannot tell which the player read.
    Where the two part, the lower is charged:

      * a thing with neither an afro nor a gold price is mended for nothing;
      * a repair that comes to under one afro costs no afro (the slot says
        1, the sum adds 0) and 0.01 G, which both print;
      * anywhere else they agree but for a double's last bit at a floor,
        where the lower is the one charged.

    A restore has one figure, the slot's.
    """
    (afro, gold, restore), (all_afro, all_gold) = repair_window(si, brk, max_break_cur, rmod)
    return min(afro, all_afro), min(gold, all_gold), restore


def buy_price(si, root, n, gold=False, pmod=PMOD):
    """What buying n of a type costs, to the unit as the stall window says.

    A round is priced by the "Сколько штук купить?" window
    (ExchangePan.countMoney): Math.ceil(cost_num * n * pmod), cost_num being
    the price of ONE round that Ammo.initialize has made of the pack's --
    Math.round(cost * 1000 / sell_num) / 1000 afro, or
    Math.round(g_cost / sell_num) hundredths of an ounce, a whole number, so
    a pack of 20 at 30 hundredths is 2 a round there and not 1.5. The same
    doubles in the same order here, so 5000 rounds cost what the window
    printed; cost * n / sell_num worked out in one go would part from it by
    the rounding of the unit and, over thousands, by a float's last bit.
    Paid-base consumables have a discounted whole-currency UNIT price;
    buying a stack or separate pieces costs the same. Other stalls retain
    their native pack/quantity rounding.
    """
    per = as_sent(si["g_cost"] if gold else si["cost"])
    if root == items.AMMO:
        sell = as_sent(si.get("sell_num", 1)) or 1
        unit = js_round(per / sell) if gold else js_round(per * 1000 / sell) / 1000
    else:
        unit = per / float(si.get("sell_num", 1) or 1)
    if root in (items.AMMO, items.HEAL) and 0 < as_sent(pmod) < 1:
        import shop_prices
        return shop_prices.discounted_unit(unit, as_sent(pmod)) * n
    return int(math.ceil(unit * n * as_sent(pmod)))


class TradeSession:
    """One open stall. The client keeps one Trade object per contact and
    builds a new one for the next, so a session is a single counterpart.

    loc_id is the place the trader stands in, which decides the stall of a
    weapon or set seller (items.stock_for, shop_bands.py): the purchase
    index has to point into the list the window was given there."""

    def __init__(self, npc_id, trader_type, loc_id=None):
        self.s_type = SESSION_TRADE
        self.npc_id = npc_id
        self.trader_type = trader_type
        self.loc_id = loc_id
        self.sale_quote = None
        self.season_quote = None
        self.season_stock = None
        self.rates = None

    def confirm_season_purchase(self, cid, tid, price):
        """Require a second deliberate click at this stall for the same item and price."""
        now = time.monotonic()
        terms = (cid, tid, price)
        if not self.season_quote or self.season_quote[0] != terms or now >= self.season_quote[1] + 60:
            self.season_quote = terms, now
            return False
        if now < self.season_quote[1] + 1:
            return False
        self.season_quote = None
        return True


def refuse_loot(fighter, reason):
    """Keep the one negative ACK that rolls back the native loot transfer."""
    fighter.sess.send("cmdAck", res=RES_REFUSED, loot_error=Str(reason))


def pickup_ack(fighter, rows, partial=False, confirmed=False, remaining=()):
    """Selective take-all must never make the client move a reserved trophy."""
    if partial or confirmed:
        extra = {}
        if confirmed and partial:
            # Only the reserved items visible to this player in session_items.
            extra['loot_remaining'] = [BigUInt(oid_of(row)) for row in remaining]
        if fighter.ran_out:
            extra['loot_removed'] = [BigUInt(oid_of(row)) for row in fighter.ran_out]
        fighter.sess.send('cmdAck', res=RES_OK, loot_partial=int(partial),
                          loot_taken=[BigUInt(oid_of(row)) for row in rows],
                          **extra)
    else:
        fighter.ack(RES_OK)


class _StaleSwap(Exception):
    """A competing write changed one side of an equipment swap."""


class Inventory:
    """Everything one connection does with items. Owned by server.Session.

    State lives in the database; this object holds only what a session
    needs between frames: the open stall or bank and the reload timers.
    """

    def __init__(self, sess, store):
        self.sess = sess
        self.store = store
        self.trade = None
        self.season_offers = {}
        # Entity id of the bank NPC whose window is open, or None.
        self.bank = None
        # Serials of things this character has on the table in a barter
        # (barter.py): find() does not see them until they come off it.
        self.locked = set()
        # How many cmdAcks this object has sent, so a bank operation that
        # fails half way can tell whether its one answer already went out.
        self.acks = 0
        # The figure (look_of): what this character is drawn as, as of the
        # last count, and -- this client being a viewer -- the res it was
        # last made to draw each other player as, by player id. The client
        # keeps a Player entity for the whole connection
        # (PlayerRegister.removePlayer spares Players), setResID with it,
        # so this lives exactly as long as the socket does.
        self.look = 0
        self.shown = {}
        # And, by player id, the figure of the wear list the last ss_ack
        # about that player carried: the client keeps that list (wear_arr)
        # and an inspect window puts it back on the slots (see the figure).
        self.acked = {}
        # Whether the quests that count the bag are already due to be told
        # of a change to it (bag_changed): once per command, however many
        # things it moved.
        self._count_due = False
        # Ephemeral read-only batch for one synchronous ss_get_di burst.
        self._di_batch = None
        # What the login took off for the level (over_level_to_bag), said in
        # chat once the character stands somewhere (taken_off_lines).
        self.level_notes = []

    # --- plumbing ----------------------------------------------------------
    @property
    def char_id(self):
        return self.sess.char_id

    def send(self, cmd, **params):
        self.sess.send(cmd, **params)

    def ack(self, res, *, ny_reason=None, chat=True):
        self.acks += 1
        gateway = getattr(self.sess, 'via_gateway', False)
        # Older web builds render 3 as a server outage. Never ACK an unpaid order as success.
        if gateway and ny_reason and res == RES_REFUSED:
            res = RES_NOT_READY
        detail = {"ny_reason": Str(ny_reason)} if ny_reason else {}
        if ny_reason and not gateway and not self.trade:
            # Earlier Flash builds read only loot_error outside the shop.
            detail["loot_error"] = Str(ny_reason)
        self.send("cmdAck", res=res, **detail)
        if ny_reason and gateway:
            # Older web builds only display the detail through the native notice.
            self.send("medicineNotice", message=ny_reason)
        elif ny_reason and chat and not getattr(self.sess, 'ny_trade_alerts', False):
            # Legacy Flash cannot display the certificate prompt in its trade window.
            self.sess.answer(ny_reason)

    def rows(self, char_id=None, *, slots=None, exclude_slot=None):
        """Fresh owned rows; hot equipment reads leave bag/bank rows in SQL."""
        char_id = self.char_id if char_id is None else char_id
        if not char_id:
            return []
        if exclude_slot is not None:
            return self.store.items_of(char_id, slots=slots, exclude_slot=exclude_slot)
        return self.store.items_of(char_id, slots=slots)

    def _own_row(self, text):
        """The row behind a wire id, if it exists and is this character's,
        wherever it lies -- on them or in the bank."""
        parsed = parse_oid(text)
        if not parsed or not self.char_id:
            return None
        row = self.store.item(parsed[0])
        if not row or row["char_id"] != self.char_id:
            return None
        # The type and root ride inside the id, so a forged id that names an
        # existing serial with another type is not the same item.
        if (row["type_id"], row["root"]) != parsed[1:]:
            return None
        if row['type_id'] == prison_armbands.TYPE and not prison_armbands.valid_owned(self.sess, row):
            return None
        return row

    def find(self, text):
        """The row behind a wire id, if it exists, is this character's and
        is on them -- worn, held or in the bag.

        A thing in the bank is left out on purpose. Every verb that acts on
        an item -- sell, post, use, throw away, split, move, drop into a loot
        bag, fire -- starts here, and none of them may reach into storage;
        the bank's own "take" asks find_banked instead. So is a thing on the
        table in a barter (locked): the other side is looking at it as it
        was offered, and a stack merged into or split off, a thing sold,
        posted or put away meanwhile would be traded as something else.
        """
        row = self._own_row(text)
        if row is None or row["slot"] == BANK or row["uniq"] in self.locked:
            return None
        return row

    def find_banked(self, text):
        """The same, for a row in this character's storage only."""
        row = self._own_row(text)
        if row is None or row["slot"] != BANK:
            return None
        return row

    def banked(self, type_id=None):
        return self.store.items_of(self.char_id, type_id=type_id, slots=(BANK,)) \
            if self.char_id else []

    def carried(self):
        return self.rows(exclude_slot=BANK)

    def in_slot(self, slot):
        return next(iter(self.rows(slots=(slot,))), None)

    def carry_limit(self):
        """The advertised maximum in grams, including worn strength/premium.

        Gear bonuses are refreshed by the session after each gear mutation;
        reading the character here needs no extra query or persisted cache.
        """
        return self.sess.character().max_weight()

    def total_weight(self):
        """What the character carries: worn, held and the bag -- not the
        bank, or a full storage would stop them buying a single round."""
        unit_weights = {}
        return sum(weight_of(r, unit_weights=unit_weights) for r in self.carried())

    def normalize_magazines(self, rows, notify=False):
        """Conserve claimed legacy overflow before describing owned inventory."""
        import magazine_migration
        try:
            changed, added = magazine_migration.normalize(self.store, self.char_id, rows, self.locked)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return False
        except Exception:
            log.exception("Legacy magazine normalization failed for %s", self.char_id)
            self.sess.close(force=True)
            return False
        if changed:
            self.clear_di_prefetch()
            rows[:] = [changed.get(row['uniq'], row) for row in rows] + added
            if notify:
                for row in added:
                    self.push_status(row, 1)
                    self.push_di(row)
        return True

    def validate_creation(self, type_id):
        """Private templates need an explicitly authorised inventory subclass."""
        if item_templates.contains(type_id):
            raise ValueError("Private equipment cannot enter an ordinary inventory")
        if items.weapon_use_error(type_id):
            raise ValueError(items.WEAPON_UNAVAILABLE)
        if items.ammunition_use_error(type_id):
            raise ValueError(items.AMMUNITION_UNAVAILABLE)
        if type_id != new_year.CERTIFICATE and type_id not in new_year.DOSES and items.acquisition_blocked(type_id):
            raise ValueError("Equipment above level %d is not released" % items.PLAYER_GEAR_MAX_LEVEL)

    def create(self, type_id, count=1, slot=BAG, char_id=None):
        if type_id == prison_armbands.TYPE:
            return prison_armbands.create(self, count, slot, char_id)
        self.validate_creation(type_id)
        f = new_fields(type_id, count)
        f["slot"] = slot
        root = f.pop("root")
        return self.store.create_item(char_id or self.char_id, type_id, root, **f)

    # --- what a quest counts -------------------------------------------------
    def bag_pieces(self, type_ids=None):
        """type id -> pieces in the bag: what a quest that asks for things
        counts (quests.Quest.bring_count) and a hand-in takes. The bag only
        -- not the hands, the body or the bank -- and not what lies on the
        table in a barter (locked). A stack counts its size."""
        out = {}
        if type_ids is None:
            rows = self.rows(slots=(BAG,))
        elif not type_ids or not self.char_id:
            return out
        elif len(type_ids) > 997:
            # Keep one snapshot even on SQLite builds limited to 999 parameters.
            rows = [r for r in self.rows(slots=(BAG,)) if r['type_id'] in type_ids]
        else:
            # Keep the identifiers for barter locks and prison bindings.
            marks = ','.join('?' for _ in type_ids)
            rows = self.store.db.execute(
                'SELECT uniq, slot, type_id, count FROM items '
                f'WHERE char_id=? AND slot=? AND type_id IN ({marks})',
                (self.char_id, BAG, *type_ids)).fetchall()
        valid_bands = prison_armbands.valid_ids(self.sess, rows)
        for r in rows:
            if r["slot"] == BAG and r["uniq"] not in self.locked:
                if r['type_id'] == prison_armbands.TYPE and r['uniq'] not in valid_bands:
                    continue
                n = r["count"] if items.heapable(r["type_id"]) else 1
                out[r["type_id"]] = out.get(r["type_id"], 0) + n
        return out

    def take_pieces(self, type_id, n, slots=(BAG,)):
        """Take n pieces of a type out of the bag, oldest first: a quest's
        hand-in. A stack that keeps some reports its new size (ss_di_heap),
        a thing or a stack used up leaves by ss_obj_status 0 -- the client
        takes nothing away by itself. The caller has counted (bag_pieces);
        returns how many were taken. slots widens it to the hands and the
        body (reclaim_pieces): ss_obj_status 0 takes an id away from
        wherever it is, and what that changes of the gear is the caller's
        to recount (server.GEAR_COMMANDS)."""
        if type_id == prison_armbands.TYPE:
            return prison_armbands.take_pieces(self, n, slots)
        taken = 0
        if n <= 0 or not self.char_id:
            return taken
        for row in self.store.items_of(self.char_id, type_id=type_id, slots=slots):
            if taken >= n:
                break
            if row["type_id"] != type_id or row["slot"] not in slots \
                    or row["uniq"] in self.locked:
                continue
            have = row["count"] if items.heapable(row["type_id"]) else 1
            use = min(have, n - taken)
            if use < have:
                row["count"] -= use
                self.store.update_item(row["uniq"], count=row["count"])
                self.push_di(row)
            else:
                self.forget_reload(row["uniq"])
                self.store.delete_item(row["uniq"])
                self.push_status(row, 0)
            taken += use
        return taken

    # --- what a quest hands over --------------------------------------------
    def give_pieces(self, type_id, n):
        """Put n pieces of a type into the bag and tell the client: what a
        quest hands over, at the take (start_obj) or as its reward. A thing
        that stacks comes as stacks of at most its max_count, anything else
        as n things -- each of them new, never merged into a stack the bag
        already holds, as a purchase is not (buy): ss_obj_status 1 is what
        makes the client build the thing and fire the addItem its quest
        window lists under «Вы получили» (QuestInspector.getRewardItem), and
        a stack that only grew would fire none. Then its dynamic info, as a
        purchase sends it. Plantation coupons alone merge and send a heap
        count update instead. Returns the rows."""
        if type_id in items.EDEN_TICKETS:
            return self.give_stacked(type_id, n)
        si = items.params_of(type_id) or {}
        per = max(1, si.get("max_count", 1)) \
            if items.heapable(type_id) else 1
        out, left = [], int(n)
        while left > 0:
            count = min(per, left)
            row = self.create(type_id, count)
            self.push_status(row, 1)
            self.push_di(row)
            out.append(row)
            left -= count
        return out

    def give_stacked(self, type_id, n):
        """Fill compatible bag stacks for grants without the quest reward popup."""
        root = items.root_of(type_id)
        limit = (items.params_of(type_id) or {}).get('max_count', 1)
        if root not in (items.AMMO, items.TRASH, items.HEAL) or limit <= 1 or not items.heapable(type_id):
            raise ValueError('Expected stackable supplies')
        fresh = new_fields(type_id)
        changes, left = [], int(n)
        if left <= 0:
            return []
        with storage.atomic(self.store.db):
            if not self.store.lock_quest_character(self.char_id):
                raise ValueError('Stack owner disappeared')
            for row in self.rows():
                if (row['type_id'] != type_id or row['root'] != root
                        or row['slot'] != BAG or row['uniq'] in self.locked
                        or any(row[field] != fresh.get(field, 0) for field in bank_storage.STATE)):
                    continue
                count = min(left, limit - row['count'])
                if count <= 0:
                    continue
                self.store.update_item(row['uniq'], count=row['count'] + count)
                changes.append((self.store.item(row['uniq']), False))
                left -= count
                if not left:
                    break
            while left:
                row = self.create(type_id, min(left, limit))
                changes.append((row, True))
                left -= row['count']
        for row, created in changes:
            if created:
                self.push_status(row, 1)
            self.push_di(row)
        return [row for row, _created in changes]

    @staticmethod
    def pieces_weight(type_id, n):
        """Grams of n pieces of a type, as weight_of counts a stack."""
        return (items.params_of(type_id) or {}).get("weight", 0) * int(n)

    def reclaim_pieces(self, type_id, n):
        """Take back up to n pieces of a type a quest handed over at the
        take (start_obj), the quest being dropped (Session.cmd_q_ca) or
        handed in (cmd_q_co, quests.Quest.returns), wherever the character
        still keeps it: out of the bag first, the way a hand-in takes
        (take_pieces), then out of the hands and off the body -- a thing
        handed over and then held or put on is still the thing handed over,
        and one left there would be one more at every take -- then out of
        the bank: a parcel put away is not a parcel kept. The hands and the
        body go by ss_obj_status 0 as the bag does, and the gear is
        recounted after the command (server.GEAR_COMMANDS). The bank's rows
        go without a frame: the client holds none of them outside the bank's
        own window, which asks for its list each time it opens (open_bank).
        A thing on the table in a barter (locked) is left where the other
        side sees it, and whatever left the character altogether (thrown
        away, posted, sold) is not looked for: what a quest may hand over
        is worth nothing away from it, and no barter takes it
        (quests.START_OBJ_WORTHLESS_ONLY). Returns how many were taken."""
        n = int(n)
        taken = self.take_pieces(type_id, n)
        taken += self.take_pieces(type_id, n - taken, slots=BODY_SLOTS)
        for row in self.banked(type_id):
            if taken >= n:
                break
            if row["type_id"] != type_id:
                continue
            have = row["count"] if items.heapable(row["type_id"]) else 1
            use = min(have, n - taken)
            if use < have:
                self.store.update_item(row["uniq"], count=have - use)
            else:
                self.store.delete_item(row["uniq"])
            taken += use
        return taken

    def bag_changed(self):
        """Something came into the bag or left it. The quests that count
        what it holds are recounted (server.Session.count_bag) once the
        command at hand is done, however many things it moved: call_soon
        runs after the handler, when its cmdAck and its own frames are out.

        Every change the client is told of by ss_obj_status or a stack's new
        size comes here (push_status, push_di) -- a barter settled from the
        other side, the thing a corpse drops, what an admin hands over --
        and Session.handle adds the commands that move a thing the client
        moves by itself (BAG_COMMANDS: a bag on the ground, a letter).
        """
        count = getattr(self.sess, "count_bag", None)
        if count is None or self._count_due:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return          # no loop: an in-process test driving this by hand
        self._count_due = True
        loop.call_soon(self._count_now)

    def _count_now(self):
        self._count_due = False
        try:
            self.sess.count_bag()
        except Exception:
            log.exception("  !!    counting the bag for the quests failed")

    # --- pushes ------------------------------------------------------------
    def push_status(self, row, status):
        """ss_obj_status: 1 puts a new item in the bag (the client builds it
        and asks for its DI itself), 0 removes an id from wherever it is."""
        self.send("ss_obj_status", obj=BigUInt(oid_of(row)), status=status)
        self.bag_changed()

    def push_di(self, row):
        """Unsolicited dynamic info. This is how a reload, a partial sale or
        a merged stack reaches the client: it changes no number by itself."""
        self.send(DI_COMMAND.get(row["root"], "ss_di_heap"), **di_params(row, self.store))
        if items.heapable(row["type_id"]):
            # A stack's new size: pieces came or went.
            self.bag_changed()

    # --- wear ---------------------------------------------------------------
    #
    # Until now brk was written once, when the item was made, and never again:
    # every gun in the game stayed as new as the day it appeared. That left
    # three things dead at once -- the durability bar the client draws
    # (ItemContainer.showBreak), the "item is broken" refusal the server
    # already knows how to send (combat.py, res=16), and the resale price,
    # which is multiplied by exactly this quality in sell() and so always came
    # back as the full price paid.
    #
    # Points are whole numbers on purpose: accounts.Store writes item fields
    # through int(), so half a point would round away to nothing and wear
    # would look as broken as it did before, in a way nobody could see.

    def wear(self, row, points=1):
        """Take points off an item durability and tell the client."""
        if row is None or points <= 0:
            return row
        if row["root"] not in items.BREAKABLE_ROOTS or row["brk"] <= 0:
            return row
        if quests.lent(row["type_id"]):
            # A quest's loan (the quarry pick, the Tir's guns) goes back as
            # it came: it does not wear (combat's per-round wear says why).
            return row
        points = int(points)
        if (row["root"] in GEAR_ROOTS
                and item_templates.source_type(row['type_id']) != items.POISON_SYRINGE):
            exact = points * wear_multiplier(row, self.sess.character())
            points = math.floor(exact)
            # Same expected wear as the fractional formula; item fields stay
            # integers. No remainder that a relog could erase or reset.
            fraction = exact - points
            if fraction > 0 and RNG.random() < fraction:
                points += 1
        self.store.update_item(row["uniq"], brk=max(0, row["brk"] - points))
        row = self.store.item(row["uniq"])
        if row is not None:
            if item_templates.source_type(row['type_id']) == items.POISON_SYRINGE and row['brk'] <= 0:
                self.store.delete_item(row['uniq'])
                self.push_status(row, 0)
                self.refresh_gear()
                return None
            self.push_di(row)
            # A piece of a set that has just broken no longer counts towards
            # it. The ss_di_wear above has told the client its break is 0,
            # so the card and the tooltip recount by themselves; what they
            # cannot recount is ours.
            if row["slot"] in SET_SLOTS and row["brk"] <= 0:
                self.refresh_gear()
        return row

    def wear_uniq(self, uniq, points=1):
        """The same, for a caller that holds only the id."""
        row = self.store.item(uniq)
        if row is None or row["char_id"] != self.sess.char_id:
            return None
        return self.wear(row, points)

    def wear_worn(self, points=1):
        """Wear one piece of what the player has on.

        One piece per blow rather than all six: a hit lands somewhere, and
        wearing the whole outfit on every hit would strip a player bare in an
        afternoon. Which piece takes it is the roll's business.
        """
        worn = [r for r in self.rows(slots=WEAR_SLOTS)
                if r["slot"] in WEAR_SLOTS and r["root"] in items.BREAKABLE_ROOTS
                and r["brk"] > 0]
        if not worn:
            return None
        return self.wear(RNG.choice(worn), points)

    def normalize_transmutation_figures(self):
        """Compact personal figures before the initial inventory is published."""
        limit = min(items.params_of(t)['max_count'] for t in items.TRANSMUTATION_FIGURES)
        bank_storage.consolidate(self.store, self.char_id, BAG,
                                 type_ids=items.TRANSMUTATION_FIGURES,
                                 limit=limit, locked=self.locked)

    def normalize_reward_stacks(self):
        """Pack compatible rewards before the client sees any inventory IDs."""
        from ny27_gift_budget import SUPPLY_STACKS
        types = items.EDEN_TICKETS | SUPPLY_STACKS

        def candidates():
            return [row for row in self.rows() if row['type_id'] in types
                    and row['slot'] == BAG and row['uniq'] not in self.locked
                    and row['root'] == items.root_of(row['type_id'])
                    and 0 < row['count'] < items.params_of(row['type_id'])['max_count']]
        rows = candidates()
        if len(rows) <= len({bank_storage.key(row) for row in rows}):
            return []
        changed, removed = [], []
        with storage.atomic(self.store.db):
            if not self.store.lock_quest_character(self.char_id):
                raise ValueError('Stack owner disappeared')
            groups = {}
            for row in candidates():
                groups.setdefault(bank_storage.key(row), []).append(row)
            for group in groups.values():
                if len(group) < 2:
                    continue
                limit = items.params_of(group[0]['type_id'])['max_count']
                total = sum(row['count'] for row in group)
                for row in group:
                    count = min(total, limit)
                    if not count:
                        removed.append(row['uniq'])
                    elif count != row['count']:
                        self.store.update_item(row['uniq'], count=count)
                    else:
                        total -= count
                        continue
                    changed.append(row['uniq'])
                    total -= count
            # Keep a large legacy inventory to a few indexed DELETE batches,
            # rather than one database round trip for every old stack.
            for start in range(0, len(removed), 200):
                batch = removed[start:start + 200]
                marks = ','.join('?' for _ in batch)
                self.store.db.execute('DELETE FROM items WHERE char_id=? AND uniq IN (' + marks + ')',
                                      (self.char_id, *batch))
        return changed

    def normalize_hand_valentines(self):
        """Repair legacy gift classes before any OIDs are sent on login.

        Preserve the serial, owner, count, durability and bank placement.
        A gift previously worn as clothing returns to the backpack.
        """
        candidates = [r for r in self.rows()
                      if r['type_id'] in items.HAND_VALENTINES
                      and (r['root'] != items.COLD_ARM or r['slot'] in WEAR_SLOTS)]
        if not candidates:
            return []
        changed = []
        with storage.atomic(self.store.db):
            if not self.store.lock_quest_character(self.char_id):
                raise ValueError('Gift owner disappeared')
            for candidate in candidates:
                row = self.store.item(candidate['uniq'])
                if not row or row['char_id'] != self.char_id or row['type_id'] not in items.HAND_VALENTINES:
                    continue
                slot = BAG if row['slot'] in WEAR_SLOTS else row['slot']
                self.store.db.execute(
                    'UPDATE items SET root=?,slot=? WHERE uniq=? AND char_id=?',
                    (items.COLD_ARM, slot, row['uniq'], self.char_id))
                changed.append(row['uniq'])
        return changed

    def unfit_to_bag(self):
        """Take off whatever sits in a slot it does not fit, into the bag.

        fits() is asked on every move, never of what is already on: until
        the slot_type of the LVL clothing was put right, a helmet could be
        worn as a shirt, and such a row stays where it was put -- two
        helmets would then count five pieces of a set with no shirt at all,
        and lend the bonuses of both. Called once per load, before the gear
        is counted and before the client has asked for a single slot, so
        it simply finds the thing in the bag. Returns the uniqs it moved.
        """
        moved = [r["uniq"] for r in self.rows()
                 if (r["slot"] in WEAR_SLOTS or r["slot"] in HAND_SLOTS)
                 and not fits(r, r["slot"])]
        for uniq in moved:
            self.store.update_item(uniq, slot=BAG)
        if moved:
            log.info("  ..    %d item(s) in a slot they do not fit put back in the bag: %s",
                     len(moved), moved)
        return moved

    def over_level_to_bag(self, notify=False):
        """Move ineligible gear to the bag on login or specialisation reset.

        notify=True also updates the live client. Items are preserved.
        """
        ch = self.sess.character()
        level = ch.level
        moved = [r for r in self.rows()
                 if r["slot"] in BODY_SLOTS and not wearable(r, level, ch)]
        for r in moved:
            self.store.update_item(r["uniq"], slot=BAG)
            if notify:
                # ss_obj_move only updates other players in the client.
                # Rebuild our own item from its now-current database slot.
                self.push_status(r, 0)
                self.push_status(r, 1)
        # Live reset: do not claim that the client has redrawn the transfer.
        # Login notes describe the inventory the client is about to load.
        if not notify:
            self.level_notes += ["Перенесено в рюкзак — %s" % (
                weapon_requirement_error(r, ch) or level_line(r, level)) for r in moved]
        if moved:
            log.info("  ..    %d item(s) failing requirements (character level %d) put back in the bag: %s",
                     len(moved), level, [r["uniq"] for r in moved])
        return [r["uniq"] for r in moved]

    def residence_to_bag(self, notify=True):
        """Preserve ineligible P gear on status expiry, changing its slot only.

        The character lock serializes item movement with other inventory writes.
        Notifications and action cancellation follow the confirmed commit.
        """
        ch = self.sess.character()
        if ch.premium_level():
            return []
        with storage.atomic(self.store.db):
            if not self.store.lock_quest_character(self.char_id):
                raise ValueError("Residence equipment owner disappeared")
            moved = [row for row in self.rows() if row["slot"] in BODY_SLOTS
                     and row["root"] in GEAR_ROOTS
                     and items.residence_gear_use_error(row["type_id"], ch)]
            for row in moved:
                self.store.update_item(row["uniq"], slot=BAG)
        for row in moved:
            self.forget_reload(row["uniq"])
            if notify:
                self.push_status(row, 0)
                self.push_status(row, 1)
        return [row["uniq"] for row in moved]

    def taken_off_lines(self):
        """The level_notes, once: what the caller is to say in chat."""
        out, self.level_notes = self.level_notes, []
        return out

    def refresh_gear(self, push=True):
        """Recount what the gear adds and tell the client what that moved.

        Called whenever what is on the body may have changed -- after every
        command that can move, delete, sell, mail or mend a thing
        (server.GEAR_COMMANDS), when a worn piece breaks, and once when the
        character is loaded, with push=False because the client asks for
        rp_info and the bars itself then.

        Only a change goes out. Attributes, skills and specialisations by a
        partial rp_info for the indexes that moved; the maxima by usrUp to
        the whole room, whose bars are drawn against them too.

        The saved health and stamina are left as they are when a maximum
        falls. Character.vitals holds them to the maximum on every read, and
        damage, healing and regeneration all write from that held value, so
        a figure above the maximum is never more health than the bar shows;
        cutting it down here instead lost the difference for good to anyone
        who took a piece off and put it back on (a full 198 became 151/198).

        A changed AP ceiling reaches the bar through c_ap;amax without
        refilling the current pool or resetting its regeneration interval.
        Loading with push=False leaves that update to lenter or the caller.

        The figure is counted here too (look_of), and a change of it goes
        to everybody else in the room (push_look); the wearer's own client
        redraws its own by itself. A piece breaking changes nothing there.
        """
        ch = self.sess.character()
        if ch.char_id is None or not self.char_id:
            return
        before = ch.vitals()
        rows = self.rows(slots=BODY_SLOTS)
        previous_capacity = ch.bonus_carry_grams
        changed = ch.set_gear(gear_bonus(rows, ch), card_repeat(rows, ch))
        fighter = self.sess.combat
        if push and getattr(fighter, 'amax_sent', None) is not None:
            fighter.sync_ap_ceiling()
        held = fighter.ap > fighter.ap_max
        if held:
            fighter.ap = fighter.ap_max
        look, was = self.effective_look(rows), self.look
        self.look = look
        if not push:
            return
        # A hat swap can leave the set appearance unchanged.
        if hasattr(self.sess, 'ny_icon'):
            head = _on_body(rows).get(HEAD)
            icon = ''
            if head and head['type_id'] in items.HEAD_SOUVENIRS:
                icon = items.catalogue()[head['type_id']][1]
            if icon != self.sess.ny_icon:
                import ny27_rewards
                if not head:
                    icon = ny27_rewards.style(self.store, self.char_id)
                if icon != self.sess.ny_icon:
                    self.sess.ny_icon = icon
                    ny27_rewards.publish_style(self.sess)
        if any(changed.values()) or ch.bonus_carry_grams != previous_capacity:
            self.sess.push_stats(**changed)
        after = ch.vitals()
        if after != before:
            room = self.sess.room
            if room is not None:
                room.broadcast(("usrUp", dict(id=self.sess.pid, **after)))
            else:
                self.sess.push_vitals()
        if held and self.sess.room is not None:
            fighter.c_ap()
        if look != was:
            self.push_look(rows)

    def effective_look(self, rows, char_id=None):
        """Character figure: active admin override if any, otherwise worn set look."""
        if char_id is None or char_id == self.char_id:
            getter = getattr(self.sess, "admin_look_now", None)
            override = getter() if callable(getter) else 0
        else:
            getter = getattr(self.sess, "admin_look_for", None)
            override = getter(char_id) if callable(getter) else 0
        return override or look_of(rows)

    def push_look(self, rows=None):
        """This character's figure changed: show it to the rest of the room.

        Only those standing in the same location are told, each with
        look_frames about this player, and each remembers what it was shown.
        Anybody else learns it when they next place this player -- on the
        map nobody is drawn in clothes, and whoever meets them later asks
        for their gear then (see ss_get).
        """
        room = self.sess.room
        if room is None:
            return
        rows = self.rows(slots=BODY_SLOTS) if rows is None else rows
        for viewer in list(getattr(room, "players", ())):
            inv = getattr(viewer, "inv", None)
            if viewer is not self.sess and inv is not None:
                inv.show_look(self.sess.pid, rows)

    def show_look(self, pid, rows):
        """Make this client draw player `pid`, whose item rows these are, as
        they stand now: look_frames, and a note of the figure it now has."""
        if getattr(self.sess, 'closed', False):
            return
        for cmd, params in look_frames(pid, rows):
            self.send(cmd, **params)
        self.shown[pid] = look_of(rows)

    def money(self):
        """(afro, gold) from the one place they live while the player is on.

        The Character object is what Character.save writes back on the way
        out, so a purse kept only in the database would be overwritten by
        the stale copy in memory the moment the player logged out.
        """
        ch = self.sess.character()
        if ch.char_id is not None:
            return ch.afro, ch.gold
        return self.store.money(self.char_id) if self.char_id else (0, 0)

    def set_money(self, afro, gold, source=None, ref=0):
        """The new purse, written at once; booked in the money ledger
        under source and ref (accounts.money_ledger: shop_buy, shop_sell,
        repair and the thing's type), or under the command's own."""
        ch = self.sess.character()
        with self.booked(source, ref):
            if ch.char_id is not None:
                ch.afro, ch.gold = int(afro), int(gold)
                ch.save(self.store)
            elif self.char_id:
                self.store.set_money(self.char_id, afro, gold)

    def booked(self, source, ref=0):
        """accounts.Store.booked_as, or nothing for no source (or a store
        that keeps no ledger)."""
        how = getattr(self.store, "booked_as", None)
        return how(source, ref) if how is not None and source else contextlib.nullcontext()

    def push_money(self):
        # The only frame that carries afro/gold is a full userInfo_Player
        # (Gamer.userInfo); there is no lighter update.
        self.sess.send_player_info()

    # --- character life ----------------------------------------------------
    def starter_kit(self, char_id):
        """Everything a new character wakes up with.

        The pistol goes into the hand and the rounds into the bag, unloaded:
        loading is a verb the game teaches, with a quest of its own, and a
        magazine filled here would refuse the very command the lesson asks
        for.
        """
        for type_id, count in STARTER_KIT:
            self.create(type_id, count, slot=STARTER_SLOT.get(type_id, BAG),
                        char_id=char_id)

    def close(self):
        """Connection gone: nothing to save (the database is current), but
        a reload still pending must not fire into a closed socket."""
        self.cancel_reloads()
        self.trade = None
        self.bank = None
        self.locked.clear()
        # A lingering body reuses this Inventory on reconnect, but a fresh
        # client starts its request counter at one. Tokens belong to the
        # departed connection, never to the character or bank window.
        self._bank_requests = {}
        self._bank_last_request = 0
        self.shown.clear()
        self.acked.clear()

    # --- ss_get / ss_ack ---------------------------------------------------
    def equipment_list(self, char_id, mask, rows=None):
        """The o_list for one character and one mask, in the client's order."""
        rows = self.rows(char_id) if rows is None else rows
        if mask & (MASK_WEAR | MASK_HANDS):
            by_slot = {r["slot"]: r for r in rows if r["slot"] not in (BAG, BANK)}
        out = []
        if mask & MASK_WEAR:
            out += [BigUInt(oid_of(by_slot[s])) if s in by_slot else EMPTY
                    for s in WEAR_SLOTS]
        if mask & MASK_HANDS:
            out += [BigUInt(oid_of(by_slot[s])) if s in by_slot else EMPTY
                    for s in HAND_SLOTS]
        if mask & MASK_BAG:
            out += [BigUInt(oid_of(r)) for r in rows if r["slot"] == BAG]
        if mask & MASK_SESSION:
            # The divider, then whatever the open session holds: this
            # character's storage while a bank window is open (Bank.ss_ack
            # puts everything after the first "0" into the banker's bag),
            # otherwise a loot bag on the ground (combat.py); with neither
            # open the tail stays empty. The trophy collection's list is
            # trophies.Collection.ss_get's, without the divider.
            out.append(EMPTY)
            if self.bank is not None and char_id == self.char_id:
                out += [BigUInt(oid_of(r)) for r in rows if r["slot"] == BANK]
            else:
                out += [BigUInt(oid_of(r)) for r in self.sess.combat.session_items()]
        return out

    def _own_equipment_rows(self, mask):
        if mask & MASK_SESSION or self.bank is not None:
            return self.rows(self.char_id)
        # Only the requested container belongs in the list. Include legacy
        # magazines everywhere, even in storage: normalize() re-reads each
        # candidate under lock before returning any excess ammunition.
        import magazine_migration
        excluded = (BANK,) if mask & MASK_BAG else (BANK, BAG)
        marks = ','.join('?' for _ in excluded)
        return [dict(row) for row in self.store.db.execute(
            "SELECT uniq, type_id, root, slot, ammo_count FROM items WHERE char_id=? AND "
            f"(slot NOT IN ({marks}) OR (type_id=? AND ammo_count>?)) ORDER BY uniq",
            (self.char_id, *excluded, magazine_migration.BIZON_DAMAGE_CLIP_A,
             magazine_migration.CAPACITY)).fetchall()]

    def ss_get(self, p):
        """ss_get;target=<id>;slot=<mask> -> ss_ack;o_list=|...|

        target 0 is the player (Gamer.ID). Any other id is something on the
        player's screen asking to be drawn: another player's clothes and
        hands, or a creature's. The list has to come back in either case,
        and with the right number of entries -- the ss_ack queue is FIFO and
        the client slices by the mask it remembers, not by what arrives.

        With the clothes goes the figure: set_res when the one asked about
        wears a full set with a look of its own, and no key otherwise, 0
        being what the client reads as "none" anyway. That is the whole of
        it when the answer is a set's figure. When it is the body's own and
        this client may still draw a set's figure for that player -- it was
        last shown one, or the last ss_ack about them carried a wear list
        that makes one, which an inspect window puts back on the slots --
        set_res cannot say so, the client ignoring a 0, and look_frames
        follow the answer to take it away (see the figure, above).
        """
        mask = int(p.get("slot", 0) or 0)
        target = int(p.get("target", 0) or 0)
        char_id = self.char_id if target == 0 else self.sess.char_for_entity(target)
        rows, look = None, 0
        if char_id:
            if char_id == self.char_id:
                rows = self._own_equipment_rows(mask)
                if not self.normalize_magazines(rows):
                    return
            else:
                # Another player's appearance needs only the requested slots,
                # never their bank. Keep the existing mask/response contract.
                slots = ((WEAR_SLOTS if mask & MASK_WEAR else ())
                         + (HAND_SLOTS if mask & MASK_HANDS else ())
                         + ((BAG,) if mask & MASK_BAG else ()))
                rows = self.rows(char_id, slots=slots)
            o_list = self.equipment_list(char_id, mask, rows)
            if mask & MASK_WEAR:
                look = self.effective_look(rows, char_id)
        else:
            # Nobody we know: bare hands and no clothes, one entry per slot.
            o_list = []
            if mask & MASK_WEAR:
                o_list += [EMPTY] * len(WEAR_SLOTS)
            if mask & MASK_HANDS:
                o_list += [EMPTY] * len(HAND_SLOTS)
            if mask & MASK_SESSION:
                o_list.append(EMPTY)
        extra = {}
        if look:
            extra['set_res'] = look
        if mask & MASK_SESSION and self.bank is not None and char_id == self.char_id:
            # The OID encodes the root, but quest items use a separate filter.
            # Send only type IDs, reusing this snapshot without another read.
            types = {r['type_id'] for r in rows if r['slot'] in (BANK, BAG)}
            quests = sorted(t for t in types if _bank_quest_type(t))
            if quests:
                extra['bank_quests'] = Str(','.join(map(str, quests)))
        self.send("ss_ack", o_list=o_list, **extra)
        if target and rows is not None and mask & MASK_WEAR:
            # A figure may linger from the frames last shown, or from the
            # wear list of the ss_ack before this one: an inspect window
            # since then put that list back on the slots and counted it.
            stale = self.shown.get(target) or self.acked.get(target)
            self.acked[target] = look
            if look:
                self.shown[target] = look
            elif stale:
                self.show_look(target, rows)

    # --- ss_get_di ---------------------------------------------------------
    def clear_di_prefetch(self):
        self._di_batch = None

    def prefetch_di(self, parsed_oids):
        """Prefetch DB rows for one synchronous read-only ss_get_di burst.

        Never retained past the burst: callers clear this before any await or
        mutating command, and normalize_magazines clears it on any DB write.
        """
        if not hasattr(self.store, "items_by_uniq"):
            return
        valid = [p for p in parsed_oids if 0 < p[0] < (1 << 63)]
        if len(valid) < 2:
            return
        uniqs = list(dict.fromkeys(u for u, _, _ in valid))
        items_map = self.store.items_by_uniq(uniqs)
        missing = []
        for uniq, type_id, root in valid:
            row = items_map.get(uniq)
            if not (row and (row["type_id"], row["root"]) == (type_id, root)):
                missing.append(uniq)
        lots_map = self.store.auction_lots_by_item(missing) if missing else {}
        trophy_uniqs = list(dict.fromkeys(
            u for u, _, root in valid if root == items.TROPHY))
        trophies_map = self.store.trophies_by_uniq(trophy_uniqs) if trophy_uniqs else {}
        self._di_batch = {
            "items": {u: items_map.get(u) for u in uniqs},
            "lots": {u: lots_map.get(u) for u in missing},
            "trophies": {u: trophies_map.get(u) for u in trophy_uniqs},
        }

    def _emit_di_row(self, row, batch):
        if row["root"] == items.TROPHY and row["uniq"] in batch["trophies"]:
            self.send(DI_COMMAND.get(row["root"], "ss_di_heap"),
                      **di_params(row, self.store, trophy=batch["trophies"][row["uniq"]]))
            if items.heapable(row["type_id"]):
                self.bag_changed()
            return
        self.push_di(row)

    def ss_get_di(self, p):
        """One instance's dynamic fields.

        Shares ItemFactory's window of five with ss_get_si, and the window
        only reopens when an ss_si_*/ss_di_* frame lands. So an id we do not
        know still gets an answer, shaped by the root the id itself names.
        """
        text = p.get("obj")
        parsed = parse_oid(text)
        if not parsed:
            log.warning("  ??    ss_get_di for unparsable id %r", text)
            self.send("ss_di_heap", obj=BigUInt(str(text or "0")), size=0)
            return
        uniq, type_id, root = parsed
        batch = getattr(self, "_di_batch", None)
        if batch is not None and uniq in batch["items"]:
            row = batch["items"][uniq]
            if row and (row["type_id"], row["root"]) == (type_id, root):
                if row['char_id'] == self.char_id and row['slot'] != BANK:
                    owned = [row]
                    if not self.normalize_magazines(owned, notify=True):
                        return
                    row = owned[0]
                self._emit_di_row(row, batch)
                return
            lot = batch["lots"].get(uniq)
            if lot and (lot["type_id"], lot["root"]) == (type_id, root):
                self._emit_di_row(json.loads(lot["item_json"]), batch)
                return
            if root == items.TROPHY:
                rec = batch["trophies"].get(uniq)
                if (rec is not None and rec["registered_at"] is not None
                        and rec["owner"] and rec["type_id"] == type_id):
                    kept = dict(uniq=uniq, type_id=type_id, root=root,
                                count=rec["kills"], slot=0)
                    self.send(DI_COMMAND.get(root, "ss_di_heap"),
                              **di_params(kept, self.store, trophy=rec))
                    return
            log.warning("  ??    ss_get_di for unknown item %s", text)
            ghost = dict(uniq=uniq, type_id=type_id, root=root, count=0, brk=0,
                         max_break_cur=0, ammo_count=0, ammo_type=0, cur_mode=0,
                         use_count=0)
            trophy = (batch["trophies"][uniq]
                      if root == items.TROPHY and uniq in batch["trophies"]
                      else _UNSET)
            self.send(DI_COMMAND.get(root, "ss_di_heap"),
                      **di_params(ghost, self.store, trophy=trophy))
            return
        kept_di = trophies.registered_di(self.store, uniq, type_id, root)
        if kept_di is not None:
            self.send(DI_COMMAND.get(root, "ss_di_heap"), **kept_di)
            return
        row = self.store.item(uniq)
        # Not "owned by me": a public trophy on another player is asked for
        # with target=<id>, and that is the one DI the client pulls for
        # somebody else's item. Anything that exists is described.
        if row and (row["type_id"], row["root"]) == (type_id, root):
            if row['char_id'] == self.char_id and row['slot'] != BANK:
                owned = [row]
                if not self.normalize_magazines(owned, notify=True):
                    return
                row = owned[0]
            self.push_di(row)
            return
        # An item on sale is no row in items: it lives in its lot, and is
        # described from the lot's snapshot rather than as a ghost.
        lot = self.store.auction_lot_by_item(uniq)
        if lot and (lot["type_id"], lot["root"]) == (type_id, root):
            self.push_di(json.loads(lot["item_json"]))
            return
        # Nor is a registered trophy: it lives in its owner's collection.
        kept = trophies.registered_row(self.store, uniq, type_id, root)
        if kept is not None:
            self.push_di(kept)
            return
        log.warning("  ??    ss_get_di for unknown item %s", text)
        ghost = dict(uniq=uniq, type_id=type_id, root=root, count=0, brk=0,
                     max_break_cur=0, ammo_count=0, ammo_type=0, cur_mode=0,
                     use_count=0)
        self.send(DI_COMMAND.get(root, "ss_di_heap"), **di_params(ghost, self.store))

    # --- ss_move -----------------------------------------------------------
    def ss_move(self, p):
        """ss_move;obj;from;to -> cmdAck, then ss_obj_move.

        On res=0 the client moves the item itself, and if the target slot
        was occupied it puts the displaced item back where the moved one
        came from (PersEquip.applyTransfer) -- so the swap here mirrors that
        exactly, or the two sides disagree on where things are.
        """
        import combat  # late: combat imports inventory
        if combat.Fighter.refuse_recovery(self.sess.combat):
            return
        row = self.find(p.get("obj"))
        if not row:
            self.ack(RES_NOT_FOUND)
            return
        try:
            src, dst = int(p.get("from")), int(p.get("to"))
        except (TypeError, ValueError):
            self.ack(RES_REFUSED)
            return
        if row["slot"] != src or src == dst:
            # The client's picture of where the item is does not match ours;
            # moving it anyway would leave a ghost in one of the two places.
            self.ack(RES_NOT_FOUND)
            return
        if not fits(row, dst):
            self.ack(RES_NO_ITEM)
            return
        displaced = self.in_slot(dst) if dst != BAG else None
        if displaced and not fits(displaced, src):
            self.ack(RES_NO_ITEM)
            return
        # Requirements apply to both halves of the move: the thing going on,
        # and whatever it pushes out, which lands where the first came from
        # -- a hand, when the two hands trade places. The client shows 45's
        # own words and puts the thing back; the chat names the unmet requirement.
        ch = self.sess.character()
        level = ch.level
        for thing, slot in ((row, dst), (displaced, src)):
            if thing and slot in BODY_SLOTS and items.weapon_use_error(thing['type_id']):
                self.ack(RES_REFUSED)
                self.sess.answer(items.WEAPON_UNAVAILABLE)
                return
            if thing and slot in BODY_SLOTS and not wearable(thing, level, ch):
                self.ack(RES_LEVEL)
                self.sess.answer(weapon_requirement_error(thing, ch) or level_line(thing, level))
                return
        remainder = None
        if row["root"] == items.HEAL and row["count"] > 1 and dst in HAND_SLOTS:
            if src != BAG or row["use_count"] != 1 or not items.heapable(row["type_id"]):
                self.ack(RES_REFUSED)
                return
            # The client moves the requested id on ACK. Keep that id on the
            # equipped piece and introduce the remainder as a new bag item.
            try:
                with storage.atomic(self.store.db):
                    if (not self.store.lock_quest_character(self.char_id)
                            or self.find(p["obj"]) != row or self.in_slot(dst) != displaced):
                        self.ack(RES_REFUSED)
                        return
                    if displaced:
                        self.store.update_item(displaced["uniq"], slot=BAG)
                    self.store.update_item(row["uniq"], slot=dst, count=1)
                    remainder = self.store.create_item(
                        self.char_id, row["type_id"], row["root"], slot=BAG,
                        count=row["count"] - 1,
                        **{key: row[key] for key in self.store.SPLIT_COPY})
            except storage.CommitError:
                self.close_after_uncertain_commit()
                return
            except Exception:
                log.exception("Medicine equip failed for character %s", self.char_id)
                self.ack(RES_REFUSED)
                return
            row = dict(row, slot=dst, count=1)
        elif displaced:
            # A swap is one operation. Verify both original owners and slots
            # in the write itself; a stale half must roll the whole swap back.
            try:
                with storage.atomic(self.store.db):
                    changed = self.store.db.execute(
                        "UPDATE items SET slot=CASE WHEN uniq=? THEN ? ELSE ? END "
                        "WHERE char_id=? AND ((uniq=? AND slot=? AND count=?) "
                        "OR (uniq=? AND slot=? AND count=?))",
                        (row["uniq"], dst, src, self.char_id,
                         row["uniq"], src, row["count"],
                         displaced["uniq"], dst, displaced["count"])).rowcount
                    if changed != 2:
                        raise _StaleSwap
            except _StaleSwap:
                self.ack(RES_REFUSED)
                return
            except storage.CommitError:
                self.close_after_uncertain_commit()
                return
            except Exception:
                log.exception("Equipment swap failed for character %s", self.char_id)
                self.ack(RES_REFUSED)
                return
        else:
            self.store.update_item(row["uniq"], slot=dst)
        self.ack(RES_OK)
        if PRIMARY in (src, dst):
            # Only an accepted move changes the active weapon. An unrelated
            # bag/secondary move or a refused switch must preserve the aim.
            self.sess.combat.primary_changed()
        self.send("ss_obj_move", id=0, obj=BigUInt(oid_of(row)), to=dst,
                  **{"from": src})
        if remainder is not None:
            self.push_di(row)
            self.push_status(remainder, 1)
            self.push_di(remainder)
        if PRIMARY in (src, dst) and self.sess.room is not None:
            # A remote PersEquip only replaces the active hand when `to`
            # names PRIMARY; replaying PRIMARY -> BAG would leave its old
            # firearm visible. Publish the resulting hand, including empty,
            # without another item query or an unsolicited ss_ack.
            active = row if dst == PRIMARY else displaced
            self.sess.room.broadcast(("ss_obj_move", dict(
                id=self.sess.pid, obj=BigUInt(oid_of(active)) if active else EMPTY,
                to=PRIMARY, **{"from": PRIMARY})), exclude=self.sess)

    # --- ss_use ------------------------------------------------------------
    def ss_use(self, p):
        """ss_use;type=<bit>;obj=x<oid>;[target=x..] -> cmdAck (+ pushes)."""
        try:
            kind = int(p.get("type", -1))
        except (TypeError, ValueError):
            kind = -1
        tid = (parse_oid(p.get('obj')) or (None, None))[1]
        if tid in new_year.BAG_USE_ITEMS and kind == USE_TARGET:
            self.ack(RES_REFUSED)
            return
        if kind == USE_IDLE:
            if tid == new_year.CERTIFICATE:
                return self.use_certificate(p)
            if tid == new_year.DAILY_GIFT:
                import ny27_gifts
                return self.sess.quest_write(lambda req: ny27_gifts.open_locked(self, req), p)
            if tid == new_year.FESTIVE_BUNDLE or tid in new_year.TREE_GIFTS:
                import ny27_gift_budget
                return self.sess.quest_write(lambda req: ny27_gift_budget.open_locked(self, req), p)
        if kind == USE_DELETE:
            self.use_delete(p)
        elif kind == USE_LOAD:
            self.use_load(p)
        elif kind == USE_UNLOAD:
            self.use_unload(p)
        elif kind == USE_MODE:
            self.use_mode(p)
        else:
            # Shooting, striking (16) and healing (2/4) are combat.py's; it
            # answers with exactly one cmdAck as well, unknown bits included.
            self.sess.combat.ss_use(kind, p)

    def use_certificate(self, p):
        import ny27_certificate
        s = self.sess
        row = self.find(p.get('obj'))
        if (not row or row['slot'] != BAG or row['type_id'] != new_year.CERTIFICATE
                or s.closed or s.combat.dead or s.on_map or not s.room or s.room.ws
                or self.trade or self.bank or s.combat.in_combat()
                or getattr(s, 'training_effects', None) is not None):
            s.__dict__.pop('ny_certificate_quote', None)
            self.ack(RES_REFUSED, ny_reason='Нужен личный сертификат в рюкзаке и мирная локация.')
            return
        before = self.acks
        message = ny27_certificate.use(s, [], serial=row['uniq'])
        if self.acks == before:
            self.ack(RES_REFUSED, ny_reason=message)
        else:
            s.answer(message)

    def use_delete(self, p):
        """type=0: throw the item away. The client removes nothing until
        ss_obj_status;status=0 arrives (ItemActivator.deleteAck)."""
        row = self.find(p.get("obj"))
        if not row:
            self.ack(RES_NOT_FOUND)
            return
        if row['type_id'] in new_year.NO_DISCARD or row['type_id'] == prison_armbands.TYPE:
            self.ack(RES_REFUSED)
            return
        import eden
        discard_banana = (row['type_id'] in eden.BANANAS and row['slot'] == BAG
                          and eden.inside(getattr(self.sess, 'loc', None))
                          and not getattr(self.sess, 'on_map', False))
        if eden.restricted_item(row["type_id"]) and not discard_banana:
            # Only unwanted bananas in the local backpack may be discarded.
            # Tools, tickets and local property outside Eden stay protected.
            self.ack(RES_UNWORDED)
            self.sess.answer("Предметы плантации Эдем нельзя удалить. Они изымаются при освобождении.")
            return
        self.forget_reload(row["uniq"])
        self.store.delete_item(row["uniq"])
        self.ack(RES_OK)
        self.push_status(row, 0)

    def use_load(self, p):
        """type=1: load obj (a firearm) from target (a stack of rounds).

        After res=0 the client shows a reload bar and waits for
        ss_di_firearm with the new ammo_count/ammo_type; the stack it loaded
        from is only ever changed by ss_di_heap or removed by ss_obj_status.
        Ammo and AP are charged only after reload_time. Accepted replacement
        actions cancel the pending operation without moving either resource.
        """
        import combat  # late: combat imports inventory
        if combat.Fighter.refuse_recovery(self.sess.combat):
            return
        gun = self.find(p.get("obj"))
        stack = self.find(p.get("target"))
        if not gun or gun["root"] != items.FIRE_ARM:
            self.ack(RES_NOT_FOUND)
            return
        if items.weapon_use_error(gun['type_id']):
            self.ack(RES_REFUSED)
            self.sess.answer(items.WEAPON_UNAVAILABLE)
            return
        residence_error = items.residence_gear_use_error(gun["type_id"], self.sess.character())
        if residence_error:
            self.ack(RES_REFUSED)
            self.sess.answer(residence_error)
            return
        if not stack or stack["root"] != items.AMMO:
            self.ack(RES_NO_AMMO)
            return
        if items.ammunition_use_error(stack['type_id']):
            self.ack(RES_REFUSED)
            self.sess.answer(items.AMMUNITION_UNAVAILABLE)
            return
        si = items.params_of(gun["type_id"]) or {}
        if stack["type_id"] not in si.get("comp_array", []):
            self.ack(RES_WRONG_AMMO)
            return
        if self.reloading(gun["uniq"]):
            self.ack(RES_NOT_READY)
            return
        clip = si.get("clip_size", 1)
        if gun["ammo_count"] >= clip and gun["ammo_type"] == stack["type_id"]:
            self.ack(RES_LOADED)
            return
        fighter = self.sess.combat
        combat.Fighter.settle_walk(fighter)
        cost = si.get("reload_cost", 0) if fighter.rc is not None and fighter.rc.room.ws else 0
        if fighter.dead or fighter.preparing():
            self.ack(RES_NOT_READY)
            return
        if fighter.ap < cost:
            fighter.refuse_no_ap()
            return
        revision = combat.Fighter.begin_action(fighter)
        self.ack(RES_OK)
        fighter.reload_plan = dict(
            uniq=gun["uniq"], type_id=gun["type_id"], slot=gun["slot"],
            ammo_count=gun["ammo_count"], ammo_type=gun["ammo_type"],
            stack=stack["uniq"], stack_type=stack["type_id"], stack_slot=stack["slot"], cost=cost)
        delay = pace.paced(si.get("reload_time", 0) / 1000.0)
        combat.Fighter.schedule_action(fighter, revision, "reloading", delay,
                                      self.reloaded, gun["uniq"])
        fighter.c_ap()  # Correct the client's AP prediction at the start ack.

    def finish_reload(self, plan):
        """Revalidate and move ammunition under the character transaction lock."""
        gun, stack = self.store.item(plan["uniq"]), self.store.item(plan["stack"])
        if gun is None:
            # A committed upgrade/deletion consumed this serial. Never clear
            # a newer client's bar on behalf of an item that no longer exists.
            return
        if items.weapon_use_error(gun['type_id']):
            self.sess.send('actionCancel', release=1)
            self.sess.answer(items.WEAPON_UNAVAILABLE)
            return
        residence_error = items.residence_gear_use_error(gun["type_id"], self.sess.character())
        if residence_error:
            self.sess.send("actionCancel", release=1)
            self.sess.answer(residence_error)
            return
        if stack is not None and items.ammunition_use_error(stack['type_id']):
            self.sess.send('actionCancel', release=1)
            self.sess.answer(items.AMMUNITION_UNAVAILABLE)
            return
        valid = (stack is not None
                 and gun["char_id"] == stack["char_id"] == self.char_id
                 and gun["type_id"] == plan["type_id"] and gun["slot"] == plan["slot"]
                 and gun["ammo_count"] == plan["ammo_count"] and gun["ammo_type"] == plan["ammo_type"]
                 and gun["uniq"] not in self.locked and stack["uniq"] not in self.locked
                 and stack["slot"] == plan["stack_slot"] and stack["type_id"] == plan["stack_type"]
                 and stack["count"] > 0 and self.sess.combat.ap >= plan["cost"])
        if not valid:
            self.sess.send("actionCancel", release=1)
            return
        si = items.params_of(gun["type_id"]) or {}
        if stack["type_id"] not in si.get("comp_array", []):
            self.sess.send("actionCancel", release=1)
            return
        clip = si.get("clip_size", 1)
        if gun["ammo_count"] and gun["ammo_type"] != stack["type_id"]:
            # Other rounds still in it: they come back as a stack of their
            # own before the new ones go in, the way unloading does.
            self.eject(gun)
        take = min(clip - gun["ammo_count"], stack["count"])
        if take >= stack["count"]:
            self.store.delete_item(stack["uniq"])
            self.push_status(stack, 0)
        else:
            stack["count"] -= take
            self.store.update_item(stack["uniq"], count=stack["count"])
            self.push_di(stack)
        self.store.update_item(gun["uniq"], ammo_count=gun["ammo_count"] + take,
                               ammo_type=stack["type_id"])
        self.push_di(self.store.item(gun["uniq"]))
        plan["loaded"] = True

    def reloaded(self, uniq):
        fighter = self.sess.combat
        plan = getattr(fighter, "reload_plan", None)
        if plan is None or plan["uniq"] != uniq:
            return
        fighter.reloading = None
        fighter.reload_plan = None
        # Only item rows change here: no character copy, quest lock or quest
        # history. Publish ammunition frames only after a confirmed commit.
        original_send = self.sess.send
        had_send = "send" in self.sess.__dict__
        frames = []
        self.sess.send = lambda command, **params: frames.append((command, params))
        failed = None
        try:
            with storage.atomic(self.store.db):
                self.finish_reload(plan)
        except Exception as exc:
            failed = exc
            log.exception("  !!    reload failed for character %s", self.char_id)
        finally:
            if had_send:
                self.sess.send = original_send
            else:
                del self.sess.send
        if isinstance(failed, storage.CommitError):
            # COMMIT may have succeeded. Continuing as though it rolled back
            # would leave the client's ammunition and AP untrustworthy.
            self.sess.close(force=True)
            return
        if failed is not None:
            self.sess.send("actionCancel", release=1)
            self.sess.answer("Перезарядка не выполнена. Патроны не израсходованы.")
            return
        if plan.get("loaded"):
            fighter.ap -= plan["cost"]
        for command, params in frames:
            original_send(command, **params)

    def reloading(self, uniq):
        plan = getattr(getattr(self.sess, "combat", None), "reload_plan", None)
        return plan is not None and plan["uniq"] == uniq

    def cancel_reloads(self):
        """Discard delayed plans; their inputs have not moved."""
        fighter = getattr(self.sess, "combat", None)
        if fighter is not None:
            handle = getattr(fighter, "reloading", None)
            if handle is not None:
                handle.cancel()
                fighter.reloading = None
            fighter.reload_plan = None

    def forget_reload(self, uniq):
        # A transactional deletion may roll back. Keep its timer until the
        # normal deadline: reloaded checks ownership/existence, so a committed
        # deletion is a no-op and a rollback still delivers completion. Item
        # serials are never reused (accounts.items AUTOINCREMENT).
        if getattr(getattr(self.store, "db", None), "_atomic_depth", 0):
            return
        fighter = getattr(self.sess, "combat", None)
        if self.reloading(uniq):
            import combat
            combat.Fighter.cancel_pending(fighter, notify=True)

    def eject(self, gun):
        """Rounds out of the gun into a fresh stack in the bag. Always a new
        stack: the client is told about it with ss_obj_status;status=1 and
        then asks for its size itself."""
        if not gun["ammo_count"]:
            return None
        if items.ammunition_use_error(gun['ammo_type']):
            # Conservation of an existing magazine, not new issuance. A fresh
            # locked row prevents stale/replayed ejection from minting rounds.
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    raise ValueError('Ammunition owner disappeared')
                current = self.store.item(gun['uniq'])
                if (current is None or current['char_id'] != self.char_id
                        or current['root'] != items.FIRE_ARM
                        or any(current[k] != gun[k] for k in ('type_id', 'ammo_type', 'ammo_count'))):
                    raise ValueError('Magazine changed before ejection')
                fields = new_fields(current['ammo_type'], current['ammo_count'])
                fields['slot'] = BAG
                root = fields.pop('root')
                stack = self.store.create_item(self.char_id, current['ammo_type'], root, **fields)
                self.store.update_item(gun['uniq'], ammo_count=0)
            gun['ammo_count'] = 0
        else:
            stack = self.create(gun["ammo_type"], gun["ammo_count"])
            gun["ammo_count"] = 0
            self.store.update_item(gun["uniq"], ammo_count=0)
        self.push_status(stack, 1)
        self.push_di(stack)
        return stack

    def use_unload(self, p):
        """type=32: empty the magazine into the bag, then report the gun."""
        gun = self.find(p.get("obj"))
        if not gun or gun["root"] != items.FIRE_ARM:
            self.ack(RES_NOT_FOUND)
            return
        if self.reloading(gun["uniq"]):
            self.ack(RES_NOT_READY)
            return
        if not gun["ammo_count"]:
            self.ack(RES_NO_AMMO)
            return
        self.ack(RES_OK)
        self.eject(gun)
        # An accepted unload of the active slot retires its outstanding
        # aim. Otherwise the saved callback plays a dry burst and bills AP.
        fighter = getattr(self.sess, "combat", None)
        if gun["slot"] == PRIMARY and getattr(fighter, "aim", None) is not None:
            import combat
            combat.Fighter.cancel_pending(fighter, notify=True)
        self.push_di(self.store.item(gun["uniq"]))

    def use_mode(self, p):
        """type=64: switch fire mode; target carries the mode number in hex.

        The client already checked fire_mods[mode] != 0 and applies the mode
        itself on res=0 (PersEquip.applyChangeFireMode); nothing to push.
        """
        gun = self.find(p.get("obj"))
        if not gun or gun["root"] != items.FIRE_ARM:
            self.ack(RES_NOT_FOUND)
            return
        try:
            mode = int(str(p.get("target", "")), 16)
        except ValueError:
            self.ack(RES_REFUSED)
            return
        modes = (items.params_of(gun["type_id"]) or {}).get("fire_mods", [])
        if not (0 <= mode < len(modes)) or not modes[mode]:
            self.ack(RES_REFUSED)
            return
        self.store.update_item(gun["uniq"], cur_mode=mode)
        self.ack(RES_OK)

    # --- ss_heap_c ---------------------------------------------------------
    def ss_heap_c(self, p):
        """Split or merge a stack (StuffManager.separateHeap / joinHeap).

        Without trg: take num pieces OUT of obj into a new stack. With trg:
        move num pieces from trg (the one being dragged) INTO obj (the one
        it was dropped on); the client computed num as what fits. Either
        way it changes no size itself: the old stack's size comes back in
        ss_di_heap, a new one arrives by ss_obj_status, an emptied one
        leaves by ss_obj_status;status=0 (items.md 2.2).
        """
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                result, changes = self._change_heap(p)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Stack transfer failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        # A client must not learn about a split/merge before both sides
        # commit. A failed second write rolls the first one back too.
        self.ack(result)
        for status, row in changes:
            if status is None:
                self.push_di(row)
            else:
                self.push_status(row, status)

    def _change_heap(self, p):
        """Validate and mutate one stack transfer under the owner's lock."""
        row = self.find(p.get("obj"))
        if not row or not items.heapable(row["type_id"]):
            return RES_NOT_FOUND, []
        if row["type_id"] == new_year.SNOWFLAKE:
            return RES_REFUSED, []
        if row['root'] == items.HEAL and (row['slot'] != BAG or row['use_count'] != 1):
            return RES_REFUSED, []
        try:
            num = int(str(p.get("num", 0)))
        except (TypeError, ValueError):
            return RES_REFUSED, []
        if "trg" not in p:
            if not (0 < num < row["count"]):
                return RES_REFUSED, []
            row["count"] -= num
            self.store.update_item(row["uniq"], count=row["count"])
            part = self.create(row["type_id"], num)
            return RES_OK, [(1, part), (None, part), (None, row)]
        donor = self.find(p.get("trg"))
        if not donor or donor["uniq"] == row["uniq"]:
            return RES_NOT_FOUND, []
        if donor["type_id"] != row["type_id"]:
            return RES_NO_ITEM, []
        if row['root'] == items.HEAL and (donor['slot'] != BAG or donor['use_count'] != 1):
            return RES_REFUSED, []
        limit = (items.params_of(row["type_id"]) or {}).get("max_count", 1)
        if num == 0:
            num = donor["count"]
        if num < 1 or num > donor["count"] or row["count"] + num > limit:
            return RES_REFUSED, []
        row["count"] += num
        donor["count"] -= num
        self.store.update_item(row["uniq"], count=row["count"])
        if donor["count"]:
            self.store.update_item(donor["uniq"], count=donor["count"])
        else:
            self.store.delete_item(donor["uniq"])
        return RES_OK, [(None, row), (None if donor['count'] else 0, donor)]

    # --- the stall: ss_create s_type=1, ss_upd ------------------------------
    def npc_reachable(self, npc_id):
        """Use the completed local step for every NPC inventory mutation."""
        room = self.sess.room
        entry = room.npc(npc_id) if room is not None else None
        loc = self.sess.loc
        return bool(entry and not self.sess.on_map and progression.within_reach(
            self.sess.live_cell(), entry[0], loc.width, loc.height))

    def open_trade(self, p):
        """ss_create;s_type=1;target=<npc> -> cmdAck.

        Gamer.proposeContact only sends this for an NPC whose userInfo said
        can_trade, so a refusal here means a forged frame or a stale id.
        """
        target = int(p.get("target", 0) or 0)
        entry = self.sess.room.npc(target) if self.sess.room is not None else None
        if not entry or entry[2] != world.TRADER or not self.char_id:
            self.ack(RES_REFUSED)
            return
        if not self.npc_reachable(target):
            self.ack(progression.ERR_TOO_FAR)
            return
        if not holdings.may_serve(self.store, self.sess.room.loc.id, entry[1], self.char_id):
            self.trade = None
            self.ack(RES_REFUSED)
            return
        loc = self.sess.room.loc.id
        stock = None
        if entry[1] in (new_year.TREE, new_year.SNOWMAN):
            stock = tuple(visible_stock(self.store, entry[1], loc, self.char_id))
            shown = self.season_offers.get((loc, entry[1]))
            if not stock or (shown and shown != stock):
                self.trade = None
                self.refresh_stall(target)
                return
        self.trade = TradeSession(target, entry[1], loc)
        self.trade.season_stock = stock
        self.trade.rates = trade_rates(self.store, self.trade.loc_id, entry[1], self.char_id)
        # Ownership or rent can change while the NPC's earlier info is cached.
        site = holdings.site_at(self.trade.loc_id)
        if site is not None and entry[1] in site.traders:
            self.sess.send_npc_info(target)
        self.ack(RES_OK)

    def refresh_stall(self, target):
        self.ack(RES_REFUSED, ny_reason='Ассортимент изменился. Откройте магазин заново.', chat=False)
        self.sess.send_npc_info(target)

    def current_trade_rates(self):
        """Re-read local rights; an old window must never charge a higher rate."""
        trade = self.trade
        room = getattr(self.sess, 'room', None)
        loc_id = room.loc.id if room is not None else None
        rates = trade_rates(self.store, loc_id, getattr(trade, 'trader_type', None), self.char_id)
        if holdings.base_for(loc_id) is not None:
            if (not self.trade_present(room)
                    or not holdings.may_serve(self.store, loc_id, trade.trader_type, self.char_id)):
                return None
        if trade is not None and trade.rates is not None and trade.rates != rates:
            return None
        return rates

    def trade_present(self, room):
        """The open counterpart still occupies this base's current room."""
        trade = self.trade
        entry = room.npc(trade.npc_id) if room is not None and trade else None
        return bool(entry and entry[1] == trade.trader_type and entry[2] == world.TRADER
                    and trade.loc_id == room.loc.id)

    def ss_upd(self, p):
        """An operation inside the open stall. Returns False when no stall
        is open, so the caller can fall back to whatever else ss_upd means.

        Closing (s_status=0) is answered with nothing at all: Trade.close
        sends it without registering a cmdAck handler, so an
        acknowledgement here would be consumed by the next command's.
        """
        if not self.trade:
            return False
        try:
            code = int(p.get("s_status", -1))
        except (TypeError, ValueError):
            code = -1
        if code != UPD_BUY_GOLD:
            self.trade.season_quote = None
        if code == UPD_CLOSE:
            self.trade = None
        elif not self.npc_reachable(self.trade.npc_id):
            self.trade.season_quote = None
            self.ack(progression.ERR_TOO_FAR)
        elif code in (UPD_BUY, UPD_BUY_GOLD, UPD_BGPOINTS_BUY):
            self.buy(p, code)
        elif code == UPD_SELL:
            if p.get("sale_stage") == "quote":
                self.quote_gold_sale(p)
            else:
                self.sell(p)
        elif self.trade.trader_type in (new_year.TREE, new_year.SNOWMAN):
            self.ack(RES_REFUSED)
        elif code in (UPD_REPAIR, UPD_REPAIR_GOLD, UPD_RESTORE):
            self.repair(p, code)
        elif code == UPD_REG_TROPHY and getattr(self.sess, "trophies", None):
            # At a trophy registrar (trophies.py); one cmdAck either way.
            self.sess.trophies.register(p)
        else:
            self.ack(RES_REFUSED)
        return True

    def repair(self, p, code):
        """ss_upd;s_status=3|5|7 -- mend a worn thing, or restore it.

        The price is not ours to choose: the window prints it before the
        button is pressed, from the frames it was sent, and the server
        charges no more than it printed (repair_prices).

        The bar fills to break/max_break_cur and its LENGTH is
        max_break_cur/max_break_abs (ItemContainer.showBreak), so the second
        number exists in order to fall, and the three buttons are the
        original's three ways with it:

          3, 5  a repair, for afro or for gold alike: the thing comes back
                to nine tenths of the ceiling it had, rounded down, which is
                its ceiling from then on (REPAIR_KEEPS); one worn less than
                that is made whole where it stands, its ceiling brought
                down to its durability. The ceiling never reaches 0 by a
                repair -- a thing at 0/0 reads NaN on the client and drops
                out of the window (PersEquip.getBreakedItems), restore and
                all -- so a thing at 0 of 1 is past mending,
                «не ремонтопригодный», and is refused with «Предмет
                сломан» (RES_BROKEN): the one refusal a listed thing gets
                from a purse that holds its price, and in «Отремонтировать
                все» the client's «Некоторые предметы не удалось
                отремонтировать» says the truth.
          7     A/G/P restoration: server-selected price times the lost factory share
                lost through repairs, rounded to the currency unit (minimum one
                for positive loss). Durability and ceiling both become factory
                fresh after ordinary repair. Only exhausted 0/1 bypasses that
                prerequisite. With no lost ceiling, ordinary damage is not restored.

        The window lists what is worn and held (getBreakedItems); a thing in
        the bag is mended by the same rule if a frame names it. Only a
        trader who mends opens the window (userInfo_Trader can_repair): a
        trophy registrar who keeps no stall is refused, as the client would
        refuse him, and so is a warehouse's flag in its room to anybody but
        the clan holding it (holdings.may_repair). A worn piece of a set
        mended from broken counts again at once: ss_upd is one of
        server.GEAR_COMMANDS.

        A press with nothing to do -- a repair of a whole thing, a restore
        of one as new -- is answered 0 and charged nothing. The window never
        lists a whole thing, except one «Отремонтировать все» mended after
        a refusal stopped it listening (repAllAck); a 0 takes that one out
        of the slot, where a 3 said «Сервер не отвечает».
        """
        if code == UPD_RESTORE:
            if self.repair_context(p) is not None:
                self.restore(p)
            return
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                row = self.repair_context(p)
                if row is None:
                    return
                si = items.params_of(row["type_id"]) or {}
                top = row["max_break_cur"] or si.get("max_break_abs", 0)
                if not top:
                    self.ack(RES_REFUSED)
                    return
                rates = self.current_trade_rates()
                if rates is None:
                    self.ack(RES_REFUSED)
                    return
                rate = rates['rmod']
                price_afro, price_gold, _restore_hint = repair_prices(
                    si, row["brk"], row["max_break_cur"], rate)
                new_top = max(int(math.floor(top * REPAIR_KEEPS)), min(row["brk"], top))
                if new_top < 1:
                    self.ack(RES_BROKEN)
                    restoration = restore_policy.quote(row["type_id"], si, top)
                    note = (". Вернуть её можно восстановлением за "
                            + ("золото" if restoration[0] == "gold" else "афро")) if restoration else ""
                    self.sess.say("Предмет больше не ремонтируется: максимальная"
                                  " прочность исчерпана" + note)
                    return
                idle = (new_top, new_top) == (row["brk"], row["max_break_cur"])
                paid = (0, 0) if idle else ((0, price_gold) if code == UPD_REPAIR_GOLD else (price_afro, 0))
                owner = self.store.character(self.char_id)
                afro, gold = owner["afro"], owner["gold"]
                if afro < paid[0] or gold < paid[1]:
                    ch = self.sess.character()
                    ch.afro, ch.gold = afro, gold
                    self.ack(RES_NO_MONEY)
                    return
                afro, gold = afro - paid[0], gold - paid[1]
                if not idle:
                    if any(paid):
                        with self.booked("repair", row["type_id"]):
                            self.store.set_money(self.char_id, afro, gold)
                    self.store.update_item(row["uniq"], brk=new_top, max_break_cur=new_top)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Repair failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        # Publish and update the live purse only after confirmed COMMIT.
        ch = self.sess.character()
        ch.afro, ch.gold = afro, gold
        self.ack(RES_OK)
        self.push_di(self.store.item(row["uniq"]))
        self.push_money()

    def repair_context(self, p):
        """Current item and rights, re-read inside a repair transaction."""
        row = self.find(p.get("obj"))
        if not row or row["root"] not in items.BREAKABLE_ROOTS:
            self.ack(RES_NOT_FOUND)
            return None
        if item_templates.source_type(row['type_id']) == items.POISON_SYRINGE:
            self.ack(RES_REFUSED)
            return None
        trader = getattr(self.trade, "trader_type", None)
        import eden
        import eden_shop
        buyer = eden_shop.is_buyer(trader)
        if eden.restricted_item(row['type_id']) and (
                not buyer or row['type_id'] not in eden_shop.REPAIRABLE_LOCAL
                or row['root'] != items.root_of(row['type_id'])):
            self.ack(RES_REFUSED)
            return None
        if buyer and not eden_shop.available(self):
            self.ack(RES_REFUSED)
            return None
        import ufo_quests
        if (trader == ufo_quests.MASTER
                or (trophies.is_registrar(trader) and not trophies.keeps_stall(trader))):
            self.ack(RES_REFUSED)
            return None
        room = getattr(self.sess, "room", None)
        if (room is not None and holdings.base_for(room.loc.id) is not None
                and not self.trade_present(room)):
            self.ack(RES_REFUSED)
            return None
        if not holdings.may_repair(self.store, room.loc.id if room is not None else None,
                                   trader, self.char_id):
            self.ack(RES_REFUSED)
            return None
        return row

    def restore(self, p):
        """Restore repaired equipment to factory condition without a cheap repair bypass."""
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                import eden_shop
                room = getattr(self.sess, 'room', None)
                base = holdings.base_for(room.loc.id) if room is not None else None
                if base is not None or eden_shop.is_buyer(getattr(self.trade, 'trader_type', None)):
                    row = self.repair_context(p)
                    if row is None:
                        return
                else:
                    row = self.find(p.get("obj"))
                if base is not None and self.current_trade_rates() is None:
                    self.ack(RES_REFUSED)
                    return
                if not row or row["root"] not in items.BREAKABLE_ROOTS:
                    self.ack(RES_NOT_FOUND)
                    return
                if item_templates.source_type(row['type_id']) == items.POISON_SYRINGE:
                    self.ack(RES_REFUSED)
                    return
                si = items.params_of(row["type_id"]) or {}
                quote = restore_policy.quote(row["type_id"], si, row["max_break_cur"],
                                             as_sent(GOLD_RESTORE_PRICE_MOD))
                if quote is None:
                    self.ack(RES_REFUSED)
                    return
                factory = si.get("max_break_abs", 0)
                currency, price = quote
                if (price is None or not 0 <= row["brk"] <= row["max_break_cur"]
                        or (not price and row["brk"] != factory)):
                    self.ack(RES_REFUSED)
                    return
                if not restore_policy.ready(row["brk"], row["max_break_cur"]):
                    self.ack(RES_REFUSED)
                    self.sess.say("Перед восстановлением сначала отремонтируйте предмет")
                    return
                owner = self.store.character(self.char_id)
                afro, gold = owner["afro"], owner["gold"]
                if (gold if currency == "gold" else afro) < price:
                    ch = self.sess.character()
                    ch.afro, ch.gold = afro, gold
                    self.ack(RES_NO_MONEY)
                    return
                if price:
                    if currency == "gold":
                        gold -= price
                    else:
                        afro -= price
                    with self.booked("repair", row["type_id"]):
                        self.store.set_money(self.char_id, afro, gold)
                    self.store.update_item(row["uniq"], brk=factory, max_break_cur=factory)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Restoration failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        ch = self.sess.character()
        ch.afro, ch.gold = afro, gold
        self.ack(RES_OK)
        self.push_di(self.store.item(row["uniq"]))
        self.push_money()

    def buy(self, p, code):
        """ss_upd;s_status=1|4;obj=x<index>;param=<n> -> cmdAck, then the
        item, then the money.

        obj is the INDEX into the trader's type_list, in hex, not a type id
        (Trade.buy: tradeID.toString(16)). param is the number of rounds for
        ammunition (up to 5000), medicine or tree gifts (up to 10), and 1
        otherwise. Stackable medicine arrives as one stack; buffs and
        charged packs arrive as separate instances, priced by buy_price. The client
        adds nothing on res=0: the new instance arrives by
        ss_obj_status;status=1 and the balance by a full userInfo_Player,
        payment and item creation committing together from the persisted purse.
        """
        import eden_shop
        if eden_shop.is_buyer(self.trade.trader_type):
            self.ack(RES_REFUSED)
            return
        # Never reinterpret a cached gift index as a certificate after the sale.
        stock = self.trade.season_stock
        if stock is None:
            stock = items.stock_for(self.trade.trader_type, self.trade.loc_id)
        try:
            index = int(str(p.get("obj", "")), 16)
            requested = p.get("param", 1)
            n = int(requested or 1)
        except (TypeError, ValueError, OverflowError):
            self.trade.season_quote = None
            self.ack(RES_REFUSED)
            return
        if not (0 <= index < len(stock)):
            self.trade.season_quote = None
            self.ack(RES_NOT_FOUND)
            return
        type_id = stock[index]
        # Only a consecutive plain single-item request can confirm a quote.
        explicit = any(k in p for k in ('confirmation', 'gift_type', 'gift_total'))
        quote = self.trade.season_quote
        if quote and (quote[0][1] != type_id or explicit or str(requested) != '1' or code != UPD_BUY_GOLD):
            self.trade.season_quote = None
        root = items.root_of(type_id)
        si = items.params_of(type_id)
        if si is None:
            self.ack(RES_NOT_FOUND)
            return
        # Use one quantity for the quote, payment and delivered pieces.
        # Buffs/charged packs stay individual items, never a truncated stack.
        gift = type_id in new_year.TREE_GIFTS
        # Native web sends just the stock index and quantity. A partial Flash
        # confirmation must never enter the two-click flow.
        repeat_buy = gift and not explicit
        if gift:
            if (self.trade.trader_type != new_year.TREE or code != UPD_BUY_GOLD
                    or not self.trade_present(self.sess.room)
                    or (repeat_buy and n != 1)
                    or (not repeat_buy and p.get('confirmation') != 'КУПИТЬ')):
                self.trade.season_quote = None
                self.ack(RES_REFUSED)
                return
        if gift or root == items.HEAL:
            try:
                valid = (not isinstance(requested, bool) and 1 <= n <= 10
                         and int(str(requested)) == n)
            except (TypeError, ValueError, OverflowError):
                valid = False
            if not valid:
                self.ack(RES_REFUSED)
                return
        if type_id == new_year.CERTIFICATE and self.trade.trader_type == new_year.TREE:
            if not self.trade_present(self.sess.room) or explicit:
                self.trade.season_quote = None
                self.ack(RES_REFUSED)
                return
        if type_id == new_year.CERTIFICATE and (str(requested) != '1' or code != UPD_BUY_GOLD):
            self.ack(RES_REFUSED)
            return
        if not gift and root not in (items.AMMO, items.HEAL):
            n = 1
        limit = 10 if gift else (items.MEDICINE_STACK if root == items.HEAL else si.get("max_count", 1))
        if not (1 <= n <= limit):
            self.ack(RES_REFUSED)
            return
        if code == UPD_BGPOINTS_BUY:
            self.ack(RES_REFUSED)           # no battleground points yet
            return
        # No price in the currency asked for is a refusal in either currency.
        # Only the gold one used to be checked, so an afro purchase (1) of a
        # gold-only item, whose cost is 0, came out at a price of 0: any gold
        # item free to whoever sent the other status code.
        if not (si["g_cost"] if code == UPD_BUY_GOLD else si["cost"]):
            self.ack(RES_REFUSED)
            return
        # A gold ingot is sold for gold alone, though it has an afro price
        # too, the one that keeps it loot (items.GOLD_INGOTS): bought for
        # afro at that price and cashed at Мортимер's, it would turn afro
        # into gold. The shipped client never asks this (Trade.buy sends the
        # gold code for anything with a g_cost); a patched one is refused.
        if code != UPD_BUY_GOLD and type_id in items.GOLD_INGOTS:
            self.ack(RES_REFUSED)
            return
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                rates = self.current_trade_rates()
                if rates is None:
                    self.ack(RES_REFUSED)
                    return
                price = buy_price(si, root, n, code == UPD_BUY_GOLD,
                                  purchase_pmod(type_id, rates))
                if self.trade.season_stock is not None:
                    current = visible_stock(self.store, self.trade.trader_type, self.trade.loc_id, self.char_id)
                    if index >= len(current) or current[index] != type_id:
                        self.trade.season_quote = None
                        self.refresh_stall(self.trade.npc_id)
                        return
                elif ((gift or type_id == new_year.CERTIFICATE or type_id in items.COSTUME_SLOTS) and
                      type_id not in items.stock_for(self.trade.trader_type, self.trade.loc_id)):
                    self.ack(RES_REFUSED)
                    return
                if gift and not repeat_buy and (str(p.get('gift_type')) != str(type_id)
                                                or str(p.get('gift_total')) != str(price)):
                    self.trade.season_quote = None
                    self.ack(RES_REFUSED)
                    return
                # Validate the current bag under the same lock as payment.
                if self.total_weight() + si.get("weight", 0) * n > self.carry_limit():
                    self.ack(RES_OVERLOAD)
                    return
                owner = self.store.character(self.char_id)
                afro, gold = owner["afro"], owner["gold"]
                if (gold if code == UPD_BUY_GOLD else afro) < price:
                    ch = self.sess.character()
                    ch.afro, ch.gold = afro, gold
                    self.ack(RES_NO_MONEY)
                    return
                if repeat_buy:
                    if not self.trade.confirm_season_purchase(self.char_id, type_id, (index, price)):
                        self.ack(RES_NOT_READY, ny_reason=(
                            f'{item_title(type_id)} за {price / 100:.2f} G. Внутри случайный приз. '
                            'Для подтверждения повторите покупку через 1–60 секунд.'))
                        return
                elif gift:
                    self.trade.season_quote = None
                if type_id == new_year.CERTIFICATE:
                    import ny27_certificate
                    refusal = ny27_certificate.reserve(self.store, owner, price, self.trade)
                    if refusal:
                        self.ack(RES_REFUSED, ny_reason=refusal)
                        return
                if type_id in new_year.DOSES:
                    import ny27_store
                    dose = new_year.DOSES[type_id]
                    if code != (UPD_BUY if dose.afro else UPD_BUY_GOLD):
                        self.ack(RES_REFUSED)
                        return
                    refusal = ny27_store.reserve_sale(self.store.db, self.char_id, type_id, n)
                    if refusal:
                        self.ack(RES_REFUSED, ny_reason=refusal, chat=False)
                        return
                if code == UPD_BUY_GOLD:
                    gold -= price
                else:
                    afro -= price
                with self.booked("shop_buy", type_id):
                    self.store.set_money(self.char_id, afro, gold)
                if items.heapable(type_id) and n <= si.get('max_count', 1):
                    bought = [self.create(type_id, n)]
                else:
                    bought = [self.create(type_id) for _ in range(n)]
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Shop purchase failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        ch = self.sess.character()
        ch.afro, ch.gold = afro, gold
        self.ack(RES_OK)
        for row in bought:
            self.push_status(row, 1)
            self.push_di(row)
        self.push_money()
        if type_id == new_year.CERTIFICATE:
            self.sess.send_npc_info(self.trade.npc_id)

    def sell(self, p):
        """ss_upd;s_status=2;obj=x<oid>;param=<n> -> cmdAck, then the bag,
        then the money.

        Price as ItemContainer.showCost draws it: cost x smod x sell_mod x
        remaining factory durability, per piece for a stack, scaled by use_count for a
        heal item, floored. On res=0 the client removes nothing
        (Trade.applyTransfer only raises an event), so a partial sale is
        reported with ss_di_heap and a whole one with ss_obj_status 0.
        """
        if getattr(self.trade, "trader_type", None) in mortimer.NPC_TYPES:
            self.sell_gold_valuable(p)
            return
        import eden_shop
        import eden
        buyer = eden_shop.is_buyer(getattr(self.trade, 'trader_type', None))
        if buyer and not eden_shop.available(self):
            self.ack(RES_REFUSED)
            return
        row = self.find(p.get("obj"))
        if not row:
            self.ack(RES_NOT_FOUND)
            return
        if buyer and (eden.restricted_item(row['type_id'])
                      or row['root'] != items.root_of(row['type_id'])):
            self.ack(RES_REFUSED)
            return
        if row['type_id'] in new_year.PERSONAL or row['type_id'] in items.PERSONAL_EQUIPMENT:
            self.ack(RES_REFUSED)
            return
        if buyer and eden_shop.nominal_item(row):
            self.sell_eden_item(p)
            return
        if row["type_id"] in mortimer.VALUABLES:
            self.sell_gold_item(p)
            return
        si = items.params_of(row["type_id"]) or {}
        import gold_trade
        if gold_trade.gold_priced(row["type_id"], si):
            self.sell_gold_item(p)
            return
        # A trophy is never sold: "Вы не можете продать трофеи", the stall
        # says by itself (TradeInterface.checkSellItem), and the cost the
        # wiki gives it is its registration fee (trophies.fee_of). A thing
        # priced in gold alone sells at its gold price in afro
        # (SELL_GOLD_ONLY).
        gold_only = SELL_GOLD_ONLY and si.get("cost", 0) <= 0 and si.get("g_cost", 0) > 0
        if ((si.get("cost", 0) <= 0 and not gold_only) or si.get("quest")
                or row["root"] == items.TROPHY):
            self.ack(RES_REFUSED)
            return
        heapable = items.heapable(row["type_id"])
        try:
            n = int(p.get("param", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            self.ack(RES_REFUSED)
            return
        if not heapable:
            n = 1
        elif n == 0:
            n = row["count"]
        elif not 1 <= n <= row["count"]:
            self.ack(RES_REFUSED)
            return
        # The client will not even offer a fully broken thing for sale
        # (TradeInterface.checkSellItem), so refusing it here is agreement
        # with it rather than a rule of our own.
        if row["root"] in items.BREAKABLE_ROOTS and row["brk"] <= 0:
            self.ack(RES_REFUSED)
            return
        cost = (si["g_cost"] * progression.GOLD_TO_AFRO_RATE / progression.GOLD_OUNCE
                if gold_only else si["cost"])
        unit = cost / float(si.get("sell_num", 1))
        quality = gold_trade.sale_quality(row, si)
        if quality <= 0:
            self.ack(RES_REFUSED)
            return
        # Never nothing: the client draws "if(!cost) cost = 1", and a trader
        # who takes a thing away for free is not what the player was shown.
        cap = gold_trade.afro_sale_cap(row["type_id"], si)
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                if self.find(p.get("obj")) != row:
                    self.ack(RES_REFUSED)
                    return
                if buyer and not eden_shop.available(self):
                    self.ack(RES_REFUSED)
                    return
                rates = self.current_trade_rates()
                if rates is None:
                    self.ack(RES_REFUSED)
                    return
                share = (gold_trade.BASE_SALE_SHARE if rates['smod'] == float(gold_trade.BASE_SALE_SHARE)
                         else gold_trade.NPC_SALE_SHARE)
                share = gold_trade.effective_sale_share(row['type_id'], share)
                sale_unit = gold_trade.afro_sale_unit(row['type_id'], si, share)
                price = max(1, int(math.floor((sale_unit if sale_unit else
                    unit * float(share) * si.get('sell_mod', 1)) * n * quality)))
                if cap:
                    price = min(price, max(1, int(math.floor(cap * n * quality))))
                owner = self.store.character(self.char_id)
                afro, gold = owner["afro"] + price, owner["gold"]
                if heapable and n < row["count"]:
                    self.store.update_item(row["uniq"], count=row["count"] - n)
                else:
                    self.store.delete_item(row["uniq"])
                with self.booked("shop_sell", row["type_id"]):
                    self.store.set_money(self.char_id, afro, gold)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Shop sale failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        character = self.sess.character()
        character.afro, character.gold = afro, gold
        self.ack(RES_OK)
        if heapable and n < row["count"]:
            self.push_di(self.store.item(row["uniq"]))
        else:
            self.forget_reload(row["uniq"])
            self.push_status(row, 0)
        self.push_money()

    def gold_sale_terms(self, p):
        """Validate a bag item and quote the existing shop condition rules."""
        import gold_trade
        import eden_shop
        import eden
        if eden_shop.is_buyer(getattr(self.trade, 'trader_type', None)):
            if not eden_shop.available(self):
                return None
            row = self.find(p.get('obj'))
            if row is not None and (eden.restricted_item(row['type_id'])
                                    or row['root'] != items.root_of(row['type_id'])):
                return None
            if eden_shop.nominal_item(row):
                return self.eden_sale_terms(p)
        trade = self.trade
        room = getattr(self.sess, "room", None)
        entry = room.npc(trade.npc_id) if trade and room else None
        if (not entry or entry[1] != trade.trader_type or entry[2] != world.TRADER
                or trade.loc_id != getattr(getattr(self.sess, "loc", None), "id", None)
                or trade.trader_type in mortimer.NPC_TYPES):
            return None
        row = self.find(p.get("obj"))
        if (row is None or row["slot"] != BAG or row["root"] == items.TROPHY
                or row['type_id'] in mortimer.VALUABLES):
            return None
        si = items.params_of(row["type_id"]) or {}
        rates = self.current_trade_rates()
        if rates is None:
            return None
        share = (gold_trade.BASE_SALE_SHARE if rates['smod'] == float(gold_trade.BASE_SALE_SHARE)
                 else gold_trade.NPC_SALE_SHARE)
        unit = gold_trade.sale_unit(row["type_id"], si, share)
        if not unit:
            return None
        try:
            n = int(p.get("param", 1) or 1)
        except (ValueError, TypeError, OverflowError):
            return None
        if not 1 <= n <= row["count"] or (not items.heapable(row["type_id"]) and n != 1):
            return None
        quality = gold_trade.sale_quality(row, si)
        if quality <= 0:
            return None
        price = max(1, int(math.floor(unit * n * quality)))
        return dict(row=row, n=n, price=price)

    def quote_gold_sale(self, p):
        """One short-lived quote per stall; this stage never changes the DB."""
        trade = self.trade
        if trade is not None:
            trade.sale_quote = None
        terms = self.gold_sale_terms(p)
        if terms is None:
            self.send("cmdAck", res=RES_REFUSED)
            return
        token = secrets.token_hex(16)
        trade.sale_quote = dict(terms, token=token, expires=time.monotonic() + GOLD_SALE_QUOTE_SECONDS)
        extra = dict(currency=int(terms['gold'])) if 'gold' in terms else {}
        import eden_shop
        if 'gold' in terms and eden_shop.is_buyer(trade.trader_type):
            extra['eden_sale'] = 1
        self.send("cmdAck", res=RES_OK, token=token, price=terms["price"], count=terms["n"], **extra)

    def eden_sale_terms(self, p):
        """Nominal native-currency value at the plantation's actual counter."""
        import eden_shop
        if not eden_shop.available(self):
            return None
        row = self.find(p.get('obj'))
        if row is None or row['slot'] != BAG:
            return None
        try:
            n = int(p.get('param', 1) or 1)
        except (TypeError, ValueError, OverflowError):
            return None
        if not 1 <= n <= row['count'] or (not items.heapable(row['type_id']) and n != 1):
            return None
        price, gold = eden_shop.sale_price(row, n)
        if price <= 0:
            return None
        return dict(row=row, n=n, price=price, gold=gold)

    def sell_eden_item(self, p):
        """The quote, current item, native payout and removal commit once."""
        trade = self.trade
        quote = getattr(trade, 'sale_quote', None)
        if trade is not None:
            trade.sale_quote = None
        if (not quote or 'gold' not in quote or p.get('confirmation') != 'ПРОДАТЬ'
                or p.get('sale_token') != quote['token']
                or time.monotonic() > quote['expires']):
            self.ack(RES_REFUSED)
            return
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                terms = self.eden_sale_terms(p)
                if terms is None or terms != {k: quote[k] for k in ('row', 'n', 'price', 'gold')}:
                    self.ack(RES_REFUSED)
                    return
                row, n, price = terms['row'], terms['n'], terms['price']
                owner = self.store.character(self.char_id)
                afro = owner['afro'] + (0 if terms['gold'] else price)
                gold = owner['gold'] + (price if terms['gold'] else 0)
                if n < row['count']:
                    self.store.update_item(row['uniq'], count=row['count'] - n)
                else:
                    self.store.delete_item(row['uniq'])
                with self.booked('eden_sale', row['type_id']):
                    self.store.set_money(self.char_id, afro, gold)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception('Eden sale failed for character %s', self.char_id)
            self.ack(RES_REFUSED)
            return
        character = self.sess.character()
        character.afro, character.gold = afro, gold
        self.ack(RES_OK)
        if n < row['count']:
            self.push_di(self.store.item(row['uniq']))
        else:
            self.forget_reload(row['uniq'])
            self.push_status(row, 0)
        self.push_money()

    def close_after_uncertain_commit(self):
        """Do not let logout overwrite a possibly committed purse."""
        try:
            self.sess.char = progression.Character.load(self.store, self.char_id)
        except Exception:
            self.sess.char = None
            log.exception("Recovering character after uncertain commit failed")
        self.sess.close(force=True)

    def sell_gold_item(self, p):
        """Consume a confirmed quote and pay under the character transaction."""
        trade = self.trade
        quote = getattr(trade, "sale_quote", None)
        if trade is not None:
            trade.sale_quote = None
        if (not quote or p.get("confirmation") != "ПРОДАТЬ"
                or p.get("sale_token") != quote["token"]
                or time.monotonic() > quote["expires"]):
            self.ack(RES_REFUSED)
            return
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                terms = self.gold_sale_terms(p)
                expected = {k: quote[k] for k in ('row', 'n', 'price')}
                if 'gold' in quote:
                    expected['gold'] = quote['gold']
                if terms is None or terms != expected:
                    self.ack(RES_REFUSED)
                    return
                row, n, price = terms["row"], terms["n"], terms["price"]
                owner = self.store.character(self.char_id)
                paying_gold = terms.get('gold', False)
                afro = owner['afro'] + (0 if paying_gold else price)
                gold = owner['gold'] + (price if paying_gold else 0)
                if n < row["count"]:
                    self.store.update_item(row["uniq"], count=row["count"] - n)
                else:
                    self.store.delete_item(row["uniq"])
                with self.booked("shop_sell", row["type_id"]):
                    self.store.set_money(self.char_id, afro, gold)
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Gold item sale failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        character = self.sess.character()
        character.afro, character.gold = afro, gold
        self.ack(RES_OK)
        if n < row["count"]:
            self.push_di(self.store.item(row["uniq"]))
        else:
            self.forget_reload(row["uniq"])
            self.push_status(row, 0)
        self.push_money()

    def sell_gold_valuable(self, p):
        """Atomically exchange allowed valuables for gold at Mortimer only.

        Lock the owner, re-read the stack and persisted purse, then commit
        both changes before updating the live Character or publishing frames.
        Existing ingot quests and other traders' afro sales are independent.
        """
        trade = self.trade
        room = getattr(self.sess, "room", None)
        entry = room.npc(trade.npc_id) if room is not None else None
        if (not entry or entry[1] != trade.trader_type
                or entry[2] != world.TRADER or trade.trader_type not in mortimer.NPC_TYPES):
            self.ack(RES_REFUSED)
            return
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.char_id):
                    self.ack(RES_REFUSED)
                    return
                row = self.find(p.get("obj"))
                if row is None or row["slot"] != BAG:
                    self.ack(RES_NOT_FOUND)
                    return
                unit = mortimer.unit_gold(row["type_id"])
                if not unit:
                    self.ack(RES_REFUSED)
                    return
                try:
                    n = int(p.get("param", 0) or 0)
                except (ValueError, TypeError, OverflowError):
                    self.ack(RES_REFUSED)
                    return
                if n == 0:
                    n = row["count"]
                if not 1 <= n <= row["count"]:
                    self.ack(RES_REFUSED)
                    return
                owner = self.store.character(self.char_id)
                afro, gold = owner["afro"], owner["gold"] + unit * n
                if n < row["count"]:
                    self.store.update_item(row["uniq"], count=row["count"] - n)
                else:
                    self.store.delete_item(row["uniq"])
                with self.booked("shop_sell", row["type_id"]):
                    self.store.set_money(self.char_id, afro, gold)
        except storage.CommitError:
            # The database reply may have been lost after a successful commit.
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Mortimer sale failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        character = self.sess.character()
        character.afro, character.gold = afro, gold
        self.ack(RES_OK)
        if n < row["count"]:
            self.push_di(self.store.item(row["uniq"]))
        else:
            self.push_status(row, 0)
        self.push_money()

    # --- the bank: ss_create s_type=3, ss_upd 0/1/2/6 -----------------------
    #
    # The client moves nothing by itself here. Bank.applyTransfer on res=0
    # only ADDS a put item to the banker's bag and only REMOVES a taken one
    # from it; the player's own bag changes solely by ss_obj_status, which
    # PersEquip handles -- 0 takes the id out of the bag, 1 puts the same
    # object back from ItemFactory.itemStore. So every success is the ack,
    # then that frame, then the new load for the caption.

    def bank_max(self):
        """Capacity in grams: the base plus every expansion bought."""
        row = self.store.character(self.char_id) if self.char_id else None
        steps = (row["bank_steps"] or 0) if row is not None else 0
        return BANK_BASE + steps * BANK_STEP

    def bank_weight(self, rows=None):
        unit_weights = {}
        if rows is None:
            rows = self.banked()
        return sum(weight_of(r, unit_weights=unit_weights) for r in rows)

    # Bank.ss_upd reads obj as Number("0x" + obj), and the parser hands an
    # x-value over as the raw string (SCDataParser.getBigUINTData), so the
    # grams go as a BigUInt: hex digits behind an "x". A decimal would be
    # read as hex, and protocol.Hex ("H..") parses as NaN on anything with
    # a letter in it.
    def push_bank_max(self):
        self.send("ss_upd", s_status=BANK_MAX, obj=BigUInt("%x" % self.bank_max()))

    def push_bank_cur(self):
        self.send("ss_upd", s_status=BANK_CUR, obj=BigUInt("%x" % self.bank_weight()))

    def answer_once(self, what, fn, *args):
        """Run one bank operation so the client hears exactly one cmdAck.

        Session.handle logs an exception and answers nothing, and a command
        that registered a handler and got no answer hands every later
        acknowledgement to the wrong one. So a failure before the answer
        went out is answered here with a refusal -- and one after it is only
        logged, because a second cmdAck shifts the queue just the same.
        """
        before = self.acks
        try:
            fn(*args)
        except Exception:
            log.exception("  !!    bank %s failed", what)
            if self.acks == before:
                self.ack(RES_REFUSED)

    def open_bank(self, p):
        """ss_create;s_type=3;target=<npc> -> cmdAck, then capacity and load.

        Bank.proposeBankAck opens the window on res=0 and asks ss_get;slot=24
        straight away; on anything else it shows the ErrorReport text for the
        code and nothing opens -- not the bank, and not the quests of the
        same NPC either, since the whole NPC window hangs off this answer.
        That is 2424 on the black markets, which gives and takes quests.

        The NPC must still be in the room and beside the completed local
        step. live_cell follows the animated walk, not its stored endpoint,
        so approaching and walking past use the same contact as the client.

        The two weights may follow at once: Bank keeps them until the window
        is drawn, and BankInterface.init reads them from there.
        """
        self.bank = None
        self.answer_once("open", self._open_bank, p)

    def _open_bank(self, p):
        import eden
        if eden.confined(self.sess):
            self.ack(RES_NOT_FOUND)
            return
        target = int(p.get("target", 0) or 0)
        room = self.sess.room
        entry = room.npc(target) if room is not None else None
        if (not entry or entry[2] != world.COMMONER or not is_bank(entry[1])
                or not self.char_id):
            self.ack(RES_NOT_FOUND)
            return
        if not self.npc_reachable(target):
            self.ack(progression.ERR_TOO_FAR)
            return
        # Prepare both counters before telling Flash to open the window.
        # Reuse the committed rows only for this command.
        capacity = self.bank_max()
        rows = bank_storage.consolidate(self.store, self.char_id, BANK)
        grams = self.bank_weight(rows)
        self.trade = None
        self.bank = target
        self.ack(RES_OK)
        self.send("ss_upd", s_status=BANK_MAX, obj=BigUInt("%x" % capacity))
        self.send("ss_upd", s_status=BANK_CUR, obj=BigUInt("%x" % grams))

    def bank_upd(self, p):
        """An operation in the open bank. False when none is open, so the
        caller can fall back to whatever else ss_upd means.

        Closing (s_status=0) is answered with nothing: Bank.close sends it
        without registering a handler. Put, take and expand each register
        one, and get exactly one answer whatever happens inside.
        """
        if self.bank is None:
            return False
        try:
            code = int(p.get("s_status", -1))
        except (TypeError, ValueError):
            code = -1
        if code == BANK_CLOSE:
            self.bank = None
            return True
        self.answer_once("update %d" % code, self._bank_upd, code, p)
        return True

    def _bank_upd(self, code, p):
        import eden
        if eden.confined(self.sess):
            self.ack(RES_NOT_FOUND)
            return
        room = self.sess.room
        if room is None or room.npc(self.bank) is None:
            # The banker is gone from under the window. The session stays
            # marked open, so the next put is refused here too rather than
            # falling through to ss_upd's generic yes and faking a success.
            self.ack(RES_NOT_FOUND)
            return
        if code == BANK_PUT:
            self.bank_put(p)
        elif code == BANK_GET:
            self.bank_get(p)
        elif code == BANK_INCREASE:
            self.bank_increase()
        else:
            self.ack(RES_REFUSED)

    def bank_put(self, p):
        self.bank_transfer(p, True)

    def bank_get(self, p):
        self.bank_transfer(p, False)

    def bank_transfer(self, p, putting):
        """The modern bank sends an expected size and one connection request token.

        No optimistic mutation: one committed operation, then changed rows only.
        A legacy bank cannot interpret merged stacks, so asks for an update.
        """
        if 'bank_request' not in p:
            self.bank_legacy_transfer(p, putting)
            return
        try:
            count, expected = int(p.get('bank_count', 0)), int(p.get('bank_expected', 0))
            token = int(p.get('bank_request', 0))
            if not (0 < token <= 2**53 - 1 and 0 < count <= expected <= bank_storage.MAX_COUNT):
                raise bank_storage.Refused('Обновите клиент или выберите количество заново')
            grouped = int(p.get('bank_group', 0)) == 1
            signature = (str(p.get('obj')), count, expected, putting, grouped)
            recent = getattr(self, '_bank_requests', {})
            if token in recent:
                self.ack(RES_OK if recent[token] == signature else RES_REFUSED)
                return
            if token <= getattr(self, '_bank_last_request', 0):
                self.ack(RES_REFUSED)
                return
            if not self.npc_reachable(self.bank):
                self.ack(progression.ERR_TOO_FAR)
                return
            result = bank_storage.transfer(self, p.get('obj'), count, expected, putting, grouped=grouped)
        except bank_storage.Refused as exc:
            self.sess.say(str(exc))
            self.ack(RES_REFUSED)
            return
        except (TypeError, ValueError, OverflowError):
            self.ack(RES_REFUSED)
            return
        except storage.CommitError:
            self.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Bank transfer failed for character %s", self.char_id)
            self.ack(RES_REFUSED)
            return
        recent[token] = signature
        if len(recent) > 64:
            del recent[next(iter(recent))]
        self._bank_requests = recent
        self._bank_last_request = token
        self.ack(RES_OK)
        bank = []
        withdrawn = []
        for old, new in result.changes:
            if old and old['slot'] == BAG and (new is None or new['slot'] != BAG):
                self.forget_reload(old['uniq'])
                self.push_status(old, 0)
            if new and new['slot'] == BAG:
                if old is None or old['slot'] != BAG:
                    self.push_status(new, 1)
                if not putting:
                    entry = oid_of(new) + ':' + str(new['count'])
                    if old is None and new['root'] == items.HEAL:
                        # A split has no cached instance. Supply the same
                        # charges and unit weight as its queued DI response.
                        info = di_params(new)
                        entry += f":{info['use_count']}:{info['weight']}"
                    withdrawn.append(entry)
                # A new id requests DI through ItemFactory itself. Existing
                # ids need an update because their count may have changed.
                if old is not None:
                    self.push_di(new)
            if old and old['slot'] == BANK and (new is None or new['slot'] != BANK):
                bank.append(oid_of(old) + ':0')
            if new and new['slot'] == BANK:
                bank.append(oid_of(new) + ':' + str(new['count']))
        # Include the actual destinations (merged, reused or newly split).
        # The open bag can render them before the initial item queue drains.
        extra = {'bag_delta': Str(','.join(withdrawn))} if withdrawn else {}
        self.send('ss_upd', s_status=7, obj=EMPTY, bank_delta=Str(','.join(bank)), **extra)
        # The delta carries heap sizes; a newly seen bank id requests its
        # other properties once through the normal ItemFactory queue.
        self.send("ss_upd", s_status=BANK_CUR, obj=BigUInt("%x" % result.bank_weight))

    def bank_legacy_transfer(self, p, putting):
        """Old whole-row protocol: preserve its id and never predict a merge."""
        if not self.npc_reachable(self.bank):
            self.ack(progression.ERR_TOO_FAR)
            return
        with storage.atomic(self.store.db):
            if not self.store.lock_quest_character(self.char_id):
                self.ack(RES_REFUSED)
                return
            row = self.find(p.get('obj')) if putting else self.find_banked(p.get('obj'))
            if row is None or (putting and row['slot'] != BAG):
                self.ack(RES_NOT_FOUND)
                return
            if (row['type_id'] == prison_armbands.TYPE
                    or (putting and row['type_id'] in new_year.DELIVERY_ITEMS)
                    or (putting and row['type_id'] in (new_year.DAILY_GIFT, new_year.BANANA, new_year.YAGA_KEY))):
                self.ack(RES_REFUSED)
                return
            if putting and self.bank_weight() + weight_of(row) > self.bank_max():
                self.ack(RES_BANK_FULL)
                self.sess.say('Хранилище заполнено')
                return
            if not putting:
                if self.total_weight() + weight_of(row) > self.carry_limit():
                    self.ack(RES_OVERLOAD)
                    return
                if bank_storage.key(row) is not None and row['count'] > items.params_of(row['type_id'])['max_count']:
                    self.sess.say('Обновите клиент, чтобы взять часть стопки')
                    self.ack(RES_REFUSED)
                    return
            self.store.update_item(row['uniq'], slot=BANK if putting else BAG)
        self.forget_reload(row['uniq'])
        self.ack(RES_OK)
        self.push_status(row, 0 if putting else 1)
        self.push_bank_cur()

    def bank_increase(self):
        """s_status=6: one ounce for another 50 kg, as the window says.

        BankInterface.increaseBank only checks that the purse holds a
        hundredth of an ounce, and increaseAck is empty, so a refusal is
        explained in chat and a success shows itself through the new
        capacity and the purse. The count of expansions lives in a column
        of its own, which Character.save does not touch, and is written
        with the purse in one transaction (Store.bank_expand).
        """
        if not self.npc_reachable(self.bank):
            self.ack(progression.ERR_TOO_FAR)
            return
        afro, gold = self.money()
        if gold < BANK_STEP_GOLD:
            self.ack(RES_NO_MONEY)
            self.sess.say("Не хватает золота: 50 кг хранилища стоят 1 унцию")
            return
        gold -= BANK_STEP_GOLD
        self.store.bank_expand(self.char_id, afro, gold)
        # The copy in memory follows only once the database has both: it is
        # what Character.save writes back, so charged here and not there it
        # would take the ounce at the next save with nothing given for it.
        ch = self.sess.character()
        if ch.char_id is not None:
            ch.afro, ch.gold = afro, gold
        self.ack(RES_OK)
        self.push_bank_max()
        self.push_money()
