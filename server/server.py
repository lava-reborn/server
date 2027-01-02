"""Minimal LAVA Online server: login, character creation, and entering a location.

Enough of the protocol to get a freshly made character standing in a location
and walking around. Everything not implemented is logged rather than ignored,
so the remaining surface stays visible.

Two rules govern nearly every handler here (see PROTOCOL.md):

  * cmdAck is a strict FIFO queue. Exactly one per command that expects one,
    in arrival order. selPers expects none, and answering it desynchronises
    every later reply.
  * Requests the client pipelines (q_list, ss_get, rp_get_info) must always be
    answered, including with empty payloads, or its request window never
    reopens and it stalls with no error shown.
"""
import asyncio
import copy
import json
import logging
import math
import os
import random
import re
import signal
import sys
import time
import secrets

import errlog
# Before the game's own modules: they read their tables and the environment
# as they are imported, and what they warn of there (a LAVA_BOSS_TZ with no
# such zone, the account store's migrations) or stop on is for the admin
# panel as well (errlog.install; nothing without LAVA_ERR_LOG).
if __name__ == "__main__":
    errlog.install()

import accounts
import auction
import barter
import bosses
import chat_blacklist
import clan_admin
import clans
import combat
import craft
import disconnected
import boss_switch
import login_history
import encounters
import caravans
import transmutation
import ufo_quests
import ny27_quests
import ny27_bunker_run as bunker_service
import ny27_rewards
import ny27_runtime
import ny27_arena
import ny27_bunker
import device_guard
import eden
import eden_map
import eden_shop
import events
import prison_armbands
import prototype
import holdings
import inventory
import items
import keepsakes
import mail
import mobs
import movement
import names
import npcs
import party
import rooms
import residence
import progression
import production
import quests
import quest_state
import sets
import setcraft
import site_orders
import storage
import spec_access_service
import stopwarn
import transport
import travel
import trophies
import upgrader
import world
import weapon_durability_migration
import location_entry
from training import api as training_ground
import outbound
import packetlog
from protocol import BigUInt, FrameReader, FrameTooLarge, RawList, decode, frame, Str

HOST = os.environ.get("LAVA_HOST", "0.0.0.0")
PORT = int(os.environ.get("LAVA_PORT", "9775"))
# Only incoming commands are bounded. Bulk server snapshots and test/client
# readers keep their existing limits and FIFO acknowledgement contracts.
MAX_COMMAND_FRAME_BYTES = 256 * 1024
COMMAND_TIME_SLICE = .01
# Flash's own port for the socket policy. Configurable because a container
# that drops NET_BIND_SERVICE cannot have it at all, and 0 turns the second
# listener off outright: the policy is also answered inline on the game port.
POLICY_PORT = int(os.environ.get("LAVA_POLICY_PORT", "843"))
COMBAT_LINGER = float(os.environ.get("LAVA_COMBAT_LINGER", "180"))
if not math.isfinite(COMBAT_LINGER) or COMBAT_LINGER < 0:
    raise ValueError("LAVA_COMBAT_LINGER must be finite and nonnegative")
# Retain the existing test/deployment opt-out and shortened test deadlines;
# an old fifteen-minute override must not extend the new ordinary deadline.
COMBAT_LINGER = min(COMBAT_LINGER, disconnected.NORMAL_DURATION)

# /goto, /give and /money in chat. Off unless a test run turns them on: they
# are the admin panel's business now, and on a server other people are on
# they would be a purse and an armoury for anyone who can type.
CHEATS = os.environ.get("LAVA_CHEATS", "").strip().lower() not in (
    "", "0", "no", "off", "false")
NY_TEST_COMMANDS = os.environ.get("LAVA_NY_TEST_COMMANDS") == "1"
TEST_SKIRMISH_PAIRS = 25
# What an admin's gift of an unreleased premium model comes back as in
# chat and in the panel log. Explicitly restored residence rewards follow
# the same model allowlist as ordinary quest issuance.
PREMIUM_REFUSED = "предмет %d — (P), выведен из игры, не выдаётся"
# And of a thing the owner took out by name (items.retired, data/retired.json
# items: Steyr TMP and Chang Feng, «убери их из игры», 2026-10-14), its name
# beside the number so the log says which.
RETIRED_REFUSED = "предмет %d (%s) — выведен из игры, не выдаётся"
# And of a premium vehicle (transport.premium: 8 «Газ 67 Б (P)», 12 «Летающая
# тарелка»), from Session.admin_transport and the panel's offline path.
PREMIUM_TRANSPORT_REFUSED = "транспорт %d — (P), выведен из игры, не выдаётся"
# The lines of chat the server says by itself, signed «Сервер» (Session.say):
# a refusal's reason, what fell on death, how a barter ended, a trophy
# registered, a fight holding a move. The owner took them out of the game's
# chat (2026-09-25); they go to the log instead, and LAVA_SERVER_CHAT=1 brings
# them back. The answer to a command the player typed himself -- /where, a
# /home refused -- is not one of them and always comes (Session.answer).
SERVER_CHAT = os.environ.get("LAVA_SERVER_CHAT", "").strip().lower() not in (
    "", "0", "no", "off", "false")
DEVICE_GUARD = device_guard.Policy.from_env()
STORE = accounts.Store()
if CHEATS and not storage.using_postgres(STORE.db):
    bosses._OFFSET = bosses.restore_test_offset(
        accounts.DB_PATH, (held["slot"] for held in STORE.holdings()
                           if held["site"] in holdings.base_keys()))

# Every connection with a Session behind it, so a stop can reach them all.
# handle_client adds on connect and removes in its finally.
SESSIONS = set()

# Commands whose sender registers a cmdAck handler, gathered from the client:
# mail, clans, party, auction, battlegrounds, item sessions, quests, map marks
# and chat all do. Anything here has to be answered, implemented or not.
#
# Not here, because the client sends them without registering anything, and
# an answer would be consumed by whichever command comes next:
#   ah_search  -- Auction.search waits on its own ah_sresult queue instead
#   updMark    -- GlobalMap.editMark just sends; insMark and rmMark do register
# Three more are in the set but only for some of their values; see
# expects_ack() below.
EXPECTS_ACK = {
    "chkml", "getml", "sndml", "rmvml", "uldml",
    "p_op", "admit", "apply", "head", "gg_info", "c_ga",
    "ah_create", "ah_op", "bg_op",
    "ss_move", "ss_use", "ss_heap_c", "ss_create", "ss_upd",
    "on_conv", "q_st", "q_co", "q_ca",
    "insMark", "rmMark",
    "userMsg", "resurrect", "actPlayer", "newPers", "lenter", "chWorld",
}


def expects_ack(cmd, params):
    """Whether this particular frame put a handler on the client's queue.

    For most commands that is a property of the command. For three it
    depends on a value in the frame, because the same CSM class is sent from
    several places in the client and only some of them call
    XMLCCallStack.addCall:

      bg_op  BattleGroundManager registers for 0 (join queue) and 2 (leave
             queue) only; 3/4 answer an invitation, 5/7 leave a battleground
             and 6 asks for its info, all fire-and-forget.
      p_op   op 5 asks for the party list and is sent from errorReport with
             no handler; every other op (invite, kick, yes/no, leader)
             registers one. Caveat: op 3 is also sent unregistered from the
             auto-decline branch of PartyManager, so a player with that
             setting on will drift by one there; nothing here can tell.
      ss_upd s_status=0 closes a session, and every session class sends it
             bare -- Trade, Bank, Upgrade, Training, Loot and Barter from
             close(), TrophyManager from closeSession(). The handlers keep
             quiet about it already; this is for the paths that answer on
             the handler's behalf, the dead filter first of all: a window
             closed in the same instant the body fell was answered with a
             refusal nobody waited for. Barter's bare 2/5/6 cannot be told
             from a trade's sell and repairs without the session: a live
             barter takes them in cmd_ss_upd, and one the server has just
             closed in Session.handle, before this is ever asked.
    """
    if cmd == "bg_op":
        return int(params.get("op", -1)) in (0, 2)
    if cmd == "p_op":
        return int(params.get("op", -1)) != 5
    if cmd == "ss_upd":
        try:
            return int(params.get("s_status", -1)) != 0
        except (TypeError, ValueError):
            return True
    return cmd in EXPECTS_ACK


# The value three commands' answer turns on (expects_ack), by command.
ACK_DECIDED_BY = {"bg_op": "op", "p_op": "op", "ss_upd": "s_status"}


def bad_frame_expects_ack(raw):
    """expects_ack for a frame protocol.decode could not read as a whole:
    by its name, and for the three commands whose answer turns on a value,
    by that value read on its own (;op=5;), where the rest of the frame is
    past reading. One whose value cannot be read either is not answered:
    whichever way that guessed, a wrong guess shifts the queue by one."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    cmd = text.split(";", 1)[0]
    key = ACK_DECIDED_BY.get(cmd)
    if key is None:
        return expects_ack(cmd, {})
    m = re.search(r";%s=(-?\d+);" % key, text)
    return bool(m) and expects_ack(cmd, {key: int(m.group(1))})


def bad_frame_res(raw):
    """What a frame that could not be read is refused with: RES_NOT_READY,
    but a clan command's own silent 20 (clans.NOT_ALLOWED). 3 is
    ErrorReport's «Сервер не отвечает» over the whole screen, and the clan
    window is the one place that promises never to show it (clans.NEVER)."""
    text = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    return (clans.NOT_ALLOWED if text.split(";", 1)[0] in clans.COMMANDS
            else RES_NOT_READY)


# Commands after which what is on the body may be different, so the gear's
# bonuses are recounted (Inventory.refresh_gear): ss_move puts things on and
# takes them off, ss_use deletes, ss_upd sells, mends a broken piece or drops
# a thing into a bag on the ground, sndml mails it away and ah_create puts it
# up for auction. The client offers only the bag for the last four, but the
# server takes a thing by its id wherever it is, and a bonus that outlived
# the item it came from would be one a modified client could keep. q_ca and
# q_co take back what a quest handed over from the hands and the body too
# (Inventory.reclaim_pieces). The recount pushes only what moved, so after a
# purchase, a shot or a hand-in of a parcel it sends nothing.
GEAR_COMMANDS = frozenset(("ss_move", "ss_use", "ss_upd", "sndml", "ah_create",
                           "q_ca", "q_co"))

# Commands after which the bag may hold a different number of something a
# bring_l_obj quest asks for, so the log is recounted (Session.count_bag,
# through Inventory.bag_changed): the ones that move a thing the client
# moves by itself, with no ss_obj_status for the server to notice -- ss_upd
# picking a bag on the ground up or putting a thing down into one, ss_move
# between the bag and the body, sndml mailing it away and uldml unpacking a
# letter, ah_create and ah_op at the auction. Everything else that changes
# the bag says so by ss_obj_status or a stack's size, which Inventory.push_status
# and push_di answer the same way. Nothing is sent when no count moved.
BAG_COMMANDS = frozenset(("ss_upd", "ss_move", "sndml", "uldml", "ah_create", "ah_op"))

# Where a new character starts: one of these map cells, drawn by weight at
# newPers (pick_start), (x, y, weight). The valley's tutorial begins twice,
# and each start is one of them (the owner's «видимо там случайный старт
# должен быть» -- «делай», 2026-09-26): 6268x1819 is «Нубийское поселение»
# (181), where Думисани gives the north «Добро пожаловать» (11), 6262x1825
# «Западный поселок» (183), where Джеррах gives the west one (15). Even odds.
# The branches exclude each other (the rows' "excludes", Session.excluded),
# so a character walks the one his start puts him beside -- or the other,
# if he walks there first -- and gets the starter gear once.
#
# Both are peaceful (war="0", so walking costs no action points) and pvp="0".
# The Nubian market is six cells south of the first and six east of the
# second at 6268x1825, and carries the rest of what a newcomer wants -- the
# specialisation trainer, the lessor, a bank and an auctioneer.
#
# The start is the character's home as well until a «Прописка» moves it
# (accounts.create_character), so /home and a resurrection come back here.
START_PLACES = (
    (6268, 1819, 1),
    (6262, 1825, 1),
)

# The start of old: a character with no home and no saved place -- one made
# before the start was drawn -- wakes here, and so does a socket before it
# selects anybody. The first of START_PLACES, which was the only one.
#
# LAVA_GX/LAVA_GY make it the one start of every new character too, which
# is how the suites fix where theirs wake; LAVA_START=181|183 picks one of
# START_PLACES by its location id instead.
GLOBAL_X = int(os.environ.get("LAVA_GX", START_PLACES[0][0]))
GLOBAL_Y = int(os.environ.get("LAVA_GY", START_PLACES[0][1]))

# The location follows from the cell, so the two cannot drift apart. LAVA_LOC
# overrides it for trying a particular file out.
START_LOC = int(os.environ.get("LAVA_LOC", "0")) or world.location_at(
    GLOBAL_X, GLOBAL_Y)


def start_places():
    """(loc_id, gx, gy, weight) of every place a new character may wake in:
    the one LAVA_START names, or the one cell LAVA_GX/LAVA_GY/LAVA_LOC make
    the start, or all of START_PLACES. A knob that names none of them, or a
    table with nothing to draw, does not start the server."""
    forced = os.environ.get("LAVA_START", "").strip()
    places = [(world.location_at(x, y), x, y, w) for x, y, w in START_PLACES]
    if forced:
        picked = [p[:3] + (1,) for p in places if str(p[0]) == forced]
        if not picked:
            raise SystemExit("LAVA_START=%s is none of START_PLACES (%s)"
                             % (forced, ", ".join(str(p[0]) for p in places)))
        return picked[:1]
    if any(os.environ.get(k) for k in ("LAVA_GX", "LAVA_GY", "LAVA_LOC")):
        return [(START_LOC, GLOBAL_X, GLOBAL_Y, 1)]
    if not places or any(w < 0 for *_p, w in places) or not sum(w for *_p, w in places):
        raise SystemExit("START_PLACES has nothing to draw from")
    return places


STARTS = start_places()

# Its own generator, so the draw neither moves nor is moved by combat's and
# the inventory's; LAVA_SEED fixes it the same way, for a replayable run.
START_RNG = (random.Random(int(os.environ["LAVA_SEED"])) if os.environ.get("LAVA_SEED")
             else random.Random())


def pick_start():
    """(loc_id, gx, gy): where the character being made now wakes."""
    loc_id, gx, gy, _w = START_RNG.choices(STARTS, weights=[p[3] for p in STARTS])[0]
    return loc_id, gx, gy

# Portrait and body come from two different fields of the same avatars/list.xml
# row and have to be taken together: res selects the portrait, sex selects the
# body, because PersInfo.set sex assigns persType as a side effect. Row 0 is
# the one the creation screen offers first.
AVATARS = world.avatars()
MAX_CHARACTERS_PER_ACCOUNT = 6
START_AVATAR = int(os.environ.get("LAVA_AVATAR", "0"))

MOB_TYPES = world.mob_types()


def default_character():
    res, sex = AVATARS[START_AVATAR % len(AVATARS)]
    return {"name": "Бродяга", "sex": sex, "res": res}


def saved_place(c):
    """The title of the location a saved character would wake up in, or ""
    when nothing resolves.

    The launcher's account card shows it beside the level (persInfo;loc).
    It is the location file's title, what the client writes over its own
    minimap (Location.locationName, less the cell). Resolved the way
    Session.restore does: one that left on the map is in the location of
    its cell, one never placed is at home.
    """
    loc_id = c["loc"]
    if c["on_map"] and c["gx"] is not None and c["gy"] is not None:
        loc_id = travel.destination(int(round(c["gx"])), int(round(c["gy"])))
    if loc_id is not None:
        try:
            return world.saved_location(loc_id).title
        except (KeyError, OSError):
            pass
    home = travel.home(c, (START_LOC, GLOBAL_X, GLOBAL_Y))[0]
    try:
        return world.location(home).title
    except (KeyError, OSError):
        return ""


# The map is a plain grid (world.MAP_X by world.MAP_Y) and the client labels
# its cells from res/database/locations.xml on its own. Every cell can be
# entered: 262 of them hold a settlement recovered into data/settlements.json,
# 2088 on the rim hold a rock scene from data/borders.json, and the rest
# resolve to open desert by world.location_at.
VIEW_RADIUS = 8
TRAVEL_SPEED = 0.35   # cells per second

# How often a walk-in passage held shut by a fight asks again, for as long as
# the player stays on its cell (Session.take_passage). Once is not enough:
# the client never sends a path to the cell it already stands on
# (Location.movePlayer), so a player refused there could otherwise only step
# off and back on.
PASSAGE_RETRY = 1.0

# Shared world state, one of each for the process: locations as rooms, the
# map as a room, and who is online. Entity ids come from here too, so a
# trader keeps its id between two players and between two visits.
ROOMS = rooms.Rooms(MOB_TYPES)
GMAP = rooms.GlobalMapRoom(VIEW_RADIUS)
# The wasteland's packs, met while walking the map (encounters.py).
ENCOUNTERS = encounters.Encounters(ROOMS)
CARAVANS = caravans.Caravans(ROOMS, STORE)
ONLINE = rooms.Directory()
NY = GMAP.ny = ny27_runtime.Runtime(GMAP, ROOMS, ONLINE, STORE)
# Parties outlive the sockets of their members (party.py), so they are
# kept here and not on the sessions.
PARTIES = party.Parties(ONLINE)
# Clans are in the database (clans.py), and this holds only what each
# client has been told and the invitations still open.
CLANS = clans.Clans(STORE, ONLINE, GMAP)
training_ground.install(parties=lambda: PARTIES, clans=lambda: CLANS, expects_ack=expects_ack)

log = logging.getLogger("lava")

# Flash asks for a socket policy before connecting to a non-default port.
POLICY = (
    b'<?xml version="1.0"?>'
    b'<!DOCTYPE cross-domain-policy SYSTEM '
    b'"http://www.adobe.com/xml/dtds/cross-domain-policy.dtd">'
    b'<cross-domain-policy>'
    b'<allow-access-from domain="*" to-ports="*"/>'
    b'</cross-domain-policy>\x00'
)

# Quest limits, sent in the constants frame and enforced here. The client
# refuses a take beyond quest_log_capacity on its own (QuestInterface.getQuest),
# but a modified one would not, so the server counts too. daily_reset_time is
# minutes past UTC midnight; the client only uses it for the journal caption.
# DAILY_MAX counts repeatable quests only (quests.repeatable_types; the
# owner's decision of 2026-09-26): the one-off quests of a chain -- the
# valley's tutorial alone is a dozen hand-ins -- are never held back by it,
# and the journal's «Сейчас вам доступно N ежедневных квестов» counts what
# its words say. Nor are the services (quests: service) and the ways (data/
# passages.json 'quest'): a cashing, a lottery, a ride is no day's task
# (Session.counts_daily).
#
# The journal: the client refuses a take by itself once it holds
# quest_log_capacity quests of any kind (QuestInterface.getQuest), before the
# server hears of it, so a journal full of errands would bar every way out
# of the Tir, the quarry or the mine. So the client is told QUEST_LOG_EXEMPT_
# ROOM more than the server's own QUEST_LOG_CAPACITY, which counts only the
# ordinary quests: the ways and the services are taken whatever the ordinary
# count, up to the client's own figure (UNDONE 5.x-журнал). The cost: a
# player with QUEST_LOG_CAPACITY ordinary quests who asks for one more is
# refused by the server (RES_LOG_FULL), which the client answers with
# nothing, where it used to put up «У вас слишком много заданий» itself.
# DESIGNED (2026-09-28). The ordinary count is the original's: «Максимальное
# их число 25» (the wiki's «Категория:Квесты»; the plan's correction г of
# 2026-09-28), up from the 20 this server began with. The client takes the
# whole of it: its journal is a list in a scroll pane (QuestInfoInterface.
# buildQuestList lays one row under the other in listPan, a ScrollPan whose
# chekSize raises the scroll bar once they outgrow its 380 pixels), and the
# only figure it holds anything against is the one the constants frame
# carries (GConstatns.getMaxNumberOfQuests, QuestInterface.getQuest).
QUEST_LOG_CAPACITY = 25
QUEST_LOG_EXEMPT_ROOM = 10
CLIENT_QUEST_LOG_CAPACITY = QUEST_LOG_CAPACITY + QUEST_LOG_EXEMPT_ROOM
DAILY_MAX = 10
DAILY_RESET_TIME = events.DAILY_RESET_TIME

# What a quest puts in the bag -- its reward, a parcel at the take -- goes in
# past the character's carry limit too (the owner's decision of 2026-09-26). A
# refusal cannot be worded: the client answers any non-zero q_co with «Вы
# сдали максимальное количество ежедневных квестов» (QuestInspector.takeAck,
# ErrorReport 44) and a q_st refused with nothing at all, the server's own
# chat is off, and the post knows one sender, the auction. The post's parcels
# go in past the limit already (mail.uldml), the client warns of the load by
# itself (WeightPan), and a player past it buys and picks up nothing more
# until he is lighter. False refuses the take or the hand-in instead
# (RES_OVERLOAD) and nothing moves.
QUEST_ITEMS_PAST_WEIGHT = True

# A medic's fee where data/npcs.json 'healer_price' names none for the
# healer's type (npcs.healer_price): the Nubian valley's. Вади-Хальфа's are
# the original's, 150 afro, 250 in the prison.
MEDIC_PRICE = 10

# cmdAck codes for quest and service refusals. Legacy clients show every
# q_co failure as ErrorReport 44; quest_window_client handles these as quest
# refusals and keeps the global login-error listener out of that callback.
# on_conv;op=2 retains the native GET_TRANSPORT_FAIL presentation.
RES_NO_SUCH = 1
RES_WRONG_NPC = 2
RES_NOT_READY = 3
RES_NOT_AVAILABLE = 4
# «Невозможно перейти в локацию.» (ErrorReport 7): the map asked for from a
# place left only by its own ways (travel.no_map).
RES_NO_WAY = 7
RES_LOG_FULL = 5
RES_NO_MONEY = 21
RES_OVERLOAD = inventory.RES_OVERLOAD
RES_DAILY_LIMIT = 44

# The journal of money (accounts.money_ledger): what a purse written while a
# command runs is booked under, by the command (Session.money_cause); a
# handler that knows better names its own source (STORE.booked_as) -- the
# quest and its type, the thing bought or sold. A command not listed is
# booked as "cmd:<command>", so no change of a purse is ever booked under
# nothing; one no command made (a timer's) is "other".
MONEY_CAUSE = {"q_co": "quest", "q_st": "quest_fee", "q_ca": "quest_refund",
               "c_ga": "c_ga", "on_conv": "npc", "ss_upd": "trade",
               "sndml": "mail", "uldml": "mail", "getml": "mail",
               "ah_create": "auction", "ah_op": "auction", "ah_search": "auction",
               "resurrect": "death", "userMsg": "admin",
               "head": "clan_create", "apply": "clan"}

# The key of a quest instance's progress (char_quests.progress_json) that
# keeps the fee a kill quest paid at the take, [afro, gold]: what a drop
# gives back (Session.cmd_q_ca), whatever the row asks by then. An instance
# without it paid nothing and gets nothing back.
FEE_PAID = "fee_paid"


# Game sessions run on one event loop. Tickets never leave this process
# except for the opaque random value sent to the requesting launcher.
_LAUNCH_TICKETS = {}
_LAUNCH_ACCOUNT_TICKETS = {}
_LAUNCH_TTL = 60
_LAUNCH_LIMIT = 4096


def take_launch_ticket(token):
    ticket = _LAUNCH_TICKETS.pop(token, None)
    if ticket and _LAUNCH_ACCOUNT_TICKETS.get(ticket[2]) == token:
        del _LAUNCH_ACCOUNT_TICKETS[ticket[2]]
    return ticket


def launch_ticket(account, selection, address):
    now = time.monotonic()
    while _LAUNCH_TICKETS:
        oldest = next(iter(_LAUNCH_TICKETS))
        if _LAUNCH_TICKETS[oldest][0] > now:
            break
        take_launch_ticket(oldest)
    # One pending launch per account, across all addresses and characters.
    # Refreshing a launcher cannot monopolise the global ticket capacity.
    previous = _LAUNCH_ACCOUNT_TICKETS.get(account['id'])
    if previous is not None:
        take_launch_ticket(previous)
    if len(_LAUNCH_TICKETS) >= _LAUNCH_LIMIT:
        return None
    token = 'T' + secrets.token_hex(16)
    _LAUNCH_TICKETS[token] = (now + _LAUNCH_TTL, address, account['id'], account['hash'], selection)
    _LAUNCH_ACCOUNT_TICKETS[account['id']] = token
    return token


class Session:
    def __init__(self, writer, peer):
        self.writer = writer
        self.peer = peer
        self.peer_ip = device_guard.peer_ip(peer)
        self.effective_ip = self.peer_ip
        self.device_id = ""
        self.via_gateway = False
        self.closed = False
        # A closed transport can still own a vulnerable body. A reconnect
        # hands that Session to handle_client through the fresh one's
        # resumed reference; transport identity protects it from old EOFs.
        self.linger = None
        self.resumed = None
        self.resume_loading = False
        # When this socket arrived, so the panel can show how long somebody
        # has been in the game.
        self.since = int(time.time())
        self.hash = None
        self.logged_in = False
        # Patched clients opt into the HUD counter in hello. Old clients
        # keep their original frame sequence, but still count as players.
        self.online_counter = False
        self.ny_trade_alerts = False
        self.ny_key = self.ny_origin = None
        self.account = None
        self.characters = []
        self.launcher_character_id = None
        self.char_id = None
        self.active = None
        # progression.Character of the selected one; None until selPers/newPers
        self.char = None
        # id of the teacher a training session is open with, or None
        self.training = None
        self.training_ground = None
        self.training_resume_char = None
        self.training_types_version = None
        # The rented vehicle as (type id, epoch second the rental ends), or
        # None on foot. Loaded with the character, written straight to the
        # characters table: Character.save does not carry these two columns,
        # so nothing overwrites a rental on the way out.
        self.transport = None
        self.admin_look = None
        self.admin_look_timer = None
        self.boss_switch_until = 0.0
        self.residence_timer = None
        self.loc = world.location(START_LOC)
        self.pos = self.loc.entry_cell()
        self.on_map = False
        # The cell the current location stands on, and where leaving returns
        # to. Fractional only while a leg of map travel is in flight.
        self.gx, self.gy = GLOBAL_X, GLOBAL_Y
        self.arrival = None
        # a leg in flight: (start time, from x, from y, vx, vy)
        self.leg = None
        self._map_leg_end = None  # accepted terrain-clipped endpoint of this leg
        # the player id being run down on the map, and the timer that keeps
        # re-aiming at them: the global map's "перехват".
        self.chase = None
        self.chase_timer = None
        self.chase_until = 0.0
        # s_type of an open NPC session nothing else keeps track of
        # (StuffManager.SESSION_*: 5 upgrade, 6 trophies), or None. Trade,
        # bank, training and loot live in their own objects, and a barter
        # (2) is barter.py's.
        self.npc_session = None
        # the Room this session stands in, from lenter until it leaves
        self.room = None
        # TimerHandle: a walk that ends on a walk-in passage, waiting for the
        # figure to get there (arm_passage), or for a fight to let the player
        # standing on it through (take_passage)
        self.passage = None
        # TimerHandle: a quest way handed in while a fight held the player,
        # asking again until it lets him go (hand_in_way, take_way), and
        # the quest it is: its fee comes back if the wait ends with no move
        self.way = None
        self.way_quest = None
        # q_id -> the complete flag the journal was last told for a quest
        # with a fee (fee_gate), so a change of purse tells it again only
        # where the answer moved (fee_recount).
        self.fee_shown = {}
        # Base skill requirements on carried talks, last shown to this client.
        self.skill_shown = {}
        self._skill_quest_types = {}
        self.spec_quest_statuses = {}
        # Items, slots and the open stall: inventory.py. Reads the character
        # off this session, so it needs no update when the character changes.
        self.inv = inventory.Inventory(self, STORE)
        # Letters: mail.py. Needs the directory to push a new letter to an
        # addressee who is online.
        self.mail = mail.Mail(self, STORE, ONLINE)
        self.chat_blacklist = chat_blacklist.Blacklist(self, STORE)
        # The auction house: auction.py. Letters it files reach whoever is
        # online through the same directory.
        self.auction = auction.Auction(self, STORE, ONLINE)
        # Action points, the shot in flight, death and the loot window:
        # combat.py. Rooms hold the mobs and the war state.
        self.combat = combat.Fighter(self)
        # Barter with another player: barter.py. The other side is found
        # through the directory, by the player id the client names.
        self.barter = barter.Barter(self, STORE, ONLINE)
        # Registering a trophy and the collection window: trophies.py.
        self.trophies = trophies.Collection(self, STORE)
        # The upgrader's window (s_type=5), weapons and sets: upgrader.py.
        self.upgrader = upgrader.Window(self)
        # What this connection's client has been told about clans (clans.View).
        self.clan_view = clans.View()

    @property
    def pid(self):
        """This player's entity id as every other client knows it. Never 0:
        that is what each client calls itself (Gamer.as:31)."""
        return rooms.player_id(self.char_id) if self.char_id else None

    @property
    def nick(self):
        return (self.active or default_character())["name"]

    # --- plumbing --------------------------------------------------------
    def send(self, *_cmd, **params):
        if _cmd[0] == 'cmdAck':
            # Flash matches replies by order. While the first step is pending,
            # unrelated commands may run, but their ACK cannot overtake fire.
            replies = getattr(self, '_after_reaim', None)
            if replies is not None:
                if self.combat.pending_reaim is not None:
                    replies.append(params)
                    return
                self._after_reaim = None
                self._send('cmdAck', params)
                for reply in replies:
                    self._send('cmdAck', reply)
                return
        self._send(_cmd[0], params)

    def can_group_shots(self):
        # Keep custom senders, recipient filters and congested sockets on
        # their normal per-frame path. No queued data survives a broadcast.
        return (type(self) is Session and type(self.writer) is asyncio.StreamWriter
                and getattr(self.send, '__func__', None) is Session.send
                and getattr(self._send, '__func__', None) is Session._send
                and getattr(self, 'training_ground', None) is None
                and self.writer.transport.get_write_buffer_size() < outbound.SOFT_LIMIT)

    def send_grouped_shots(self, parts, data):
        if self.closed or getattr(self, '_failed_fanout_writer', None) is self.writer:
            return
        if self.writer.transport.get_write_buffer_size() + len(data) >= outbound.SOFT_LIMIT:
            for command, params, _ in parts:
                self._send(command, params)
            return
        packetlog.outgoing_shots(parts)
        self.writer.write(data)
        outbound.observe(self, len(data))

    def send_batched(self, command, params, batch):
        # Training clones and test/custom sinks override send; retain their
        # ownership/filter policy rather than reaching their original writer.
        if getattr(self.send, '__func__', None) is not Session.send:
            self.send(command, **params)
            return
        self._send(command, params, batch)

    def _send(self, command, params, batch=None):
        """Send one frame. The command name is positional, because several
        commands carry a parameter literally called "name".

        Every q_di_* passes fee_gate on its way out, whoever built it -- the
        kills combat counts (quests.kill_progress), the bag's count, a take,
        the journal's own ask -- so a quest with a fee is complete on the
        client only while the purse covers it. skill_gate also keeps a
        talk incomplete until its base skill goals have been reached."""
        if self.closed or getattr(self, '_failed_fanout_writer', None) is self.writer:
            return
        if command == "userMsg":
            restrictions = getattr(self, 'chat_blacklist', None)
            if restrictions is not None and restrictions.blocks_frame(params):
                return
        if command == "userMsg" and params.get("from"):
            confined = eden.confined(self)
            group = params.get("group")
            if confined and group not in (0, 2):
                return
            if group == 0:
                sender = ONLINE.by_pid(params["from"])
                if sender is not None and confined != eden.confined(sender):
                    return
        if getattr(self, 'training_ground', None) is not None:
            params = training_ground.outgoing(self, command, params)
            if params is None:
                return
        if command.startswith("q_di_"):
            params = self.fee_gate(params)
            params = self.skill_gate(params)
        data = batch.frame(command, params) if batch is not None else frame(command, **params)
        packetlog.outgoing(command, params, data)
        self.writer.write(data)
        outbound.observe(self, len(data))

    def handle(self, cmd, params):
        packetlog.incoming(cmd, params)
        # A closed session acts on nothing. Its socket can still hold frames
        # that arrived before the close -- the same character logging in on
        # a new socket closes this one from inside another handler -- and
        # each of them would run against this session's Character, a copy
        # the new session no longer shares: a letter with money in it paid
        # from here is saved, then overwritten by the new copy's purse, and
        # the money exists twice.
        if self.closed:
            return
        if cmd == 'bl':
            self.chat_blacklist.handle(params)
            return
        if cmd == 'tg' or getattr(self, 'training_ground', None) is not None:
            if training_ground.handle(self, cmd, params):
                return
        # What a barter the server has just closed still sends, having sent
        # it before the close arrived: a bare ready or deny that the dead
        # filter below would answer as if it waited for something, or a
        # transfer whose handler the close took off the client's queue.
        if cmd == "ss_upd" and self.barter.stray(params):
            return
        # Dead: the client's own filter lets only resurrect through
        # (FilterManager.createDSFilter), so this is the server's copy of it.
        if self.combat.blocks(cmd, expects_ack(cmd, params), params):
            return
        fn = getattr(self, "cmd_" + cmd, None)
        if not fn:
            log.warning("  ??    unimplemented command %r", cmd)
            # Commands that register a handler must be answered even when the
            # feature does not exist yet. A refusal keeps the queue in step; a
            # silence shifts every later reply onto the wrong handler.
            if expects_ack(cmd, params):
                self.send("cmdAck", res=3)
            return
        try:
            # Whatever purse this command writes is booked under what it is
            # (money_cause), unless the handler names a narrower source.
            with STORE.booked_as(*self.money_cause(cmd, params)):
                fn(params)
        except Exception:
            log.exception("  !!    handler for %r failed", cmd)
            if cmd in {"hello", "login", "newPers", "selPers", "actPlayer", "lenter", "chWorld"}:
                # Entry has several different reply contracts, and may have
                # already sent success. A second ACK would corrupt FIFO;
                # disconnect so the client can retry instead of waiting forever.
                # A partially loaded character must not overwrite its durable
                # position or state with this session's initial defaults.
                self._failed_entry_before_presence = ONLINE.by_char.get(self.char_id) is not self
                if cmd in {'lenter', 'chWorld'} and self.char_id:
                    # Do not persist an unaccepted destination and trap the
                    # next login there. Preserve character/money changes; only
                    # the location falls back to the last completed entry.
                    self._failed_location_entry = True
                    try:
                        safe = getattr(self, '_accepted_place', None)
                        if safe is None:
                            start = world.location(START_LOC)
                            safe = (START_LOC, start.entry_cell(), GLOBAL_X, GLOBAL_Y, False)
                        STORE.save_position(self.char_id, *safe)
                    except Exception:
                        log.exception('could not restore accepted location for %s', self.char_id)
                self.close(force=True)
                return
        if self.closed:
            return
        if cmd in GEAR_COMMANDS:
            # After the handler, whatever it did: its cmdAck is already out,
            # and a handler that failed half-way may still have moved things.
            try:
                self.inv.refresh_gear()
            except Exception:
                log.exception("  !!    recounting the gear after %r failed", cmd)
        if cmd in BAG_COMMANDS:
            self.inv.bag_changed()

    @staticmethod
    def money_cause(cmd, params):
        """(source, ref) a purse this command writes is booked under
        (MONEY_CAUSE). A letter taken out of the mail is the auction's when
        the auction filed it (mail.SYSTEM_SENDER): the payout of a lot, a
        bid given back."""
        source = MONEY_CAUSE.get(cmd, "cmd:" + str(cmd))
        if cmd == "uldml":
            try:
                letter = STORE.mail_letter(mail.letter_id(params.get("id")))
            except Exception:                            # noqa: BLE001
                letter = None
            if letter is not None:
                return ("auction" if letter["from_char"] == mail.SYSTEM_SENDER
                        else source), int(letter["id"])
        return source, 0

    # --- session ---------------------------------------------------------
    def cmd_hello(self, p):
        # The client ignores these params; it only needs a frame named "hello"
        # within 20s, or Session.helloTimeOutFunction drops the connection.
        if getattr(self, 'account', None) is not None:
            self.send("hello", minor=2, major=0)
            return
        self.online_counter = p.get("online") in (1, 2)
        self.ny_trade_alerts = p.get("ny_trade") == 1
        self.via_gateway = DEVICE_GUARD.is_gateway_hello(self.peer_ip, p)
        self.effective_ip, self.device_id = DEVICE_GUARD.resolve_hello(self.peer_ip, p)
        self.send("hello", minor=2, major=0)

    def cmd_login(self, p):
        """The digest the client sends is the whole credential.

        Its login screen hashes password + login and sends only that, so there
        is nothing else to check it against: the digest identifies the account
        by itself. res=1 is what the client words as a wrong login, 2 as a ban.
        """
        # A selected Fighter must keep the account it was authenticated for.
        # Re-login on the same socket cannot rebind its future boss damage.
        if self.char_id is not None or self.char is not None:
            self.send("cmdAck", res=1)
            return
        # A failed identity/history read during a second authentication must
        # not leave the previous account's character list under the new owner.
        boss_switch.unbind(STORE, self)
        self.hash = p.get("hash") or ""
        self.account, self.characters, self.logged_in = None, [], False
        self.launcher_character_id = None
        issue = p.get("launch", 0)
        if not isinstance(self.hash, str) or type(issue) is not int or issue not in (0, 1):
            self.send("cmdAck", res=1)
            return
        selection = None
        if self.hash.startswith("T"):
            ticket = take_launch_ticket(self.hash)
            if (issue or not ticket or ticket[0] <= time.monotonic()
                    or ticket[1] != self.effective_ip):
                self.send("cmdAck", res=1)
                return
            _, _, aid, self.hash, selection = ticket
            row = STORE.account_by_id(aid)
            if row and row["hash"] != self.hash:
                row = None
        else:
            match = re.fullmatch(r'([0-9a-fA-F]{32})(?:\.(create|[1-9][0-9]{0,18}))?', self.hash)
            if not match:
                self.send("cmdAck", res=1)
                return
            self.hash, selection = match.groups()
            row = STORE.by_credential(self.hash)
        if not row or row["banned"]:
            self.send("cmdAck", res=2 if row else 1)
            return
        creating = selection == 'create'
        selected_id = int(selection) if selection and not creating else None
        characters = [dict(r) for r in STORE.characters(row["id"])]
        if ((creating and len(characters) >= MAX_CHARACTERS_PER_ACCOUNT) or
                (selected_id is not None and not any(c['id'] == selected_id for c in characters))):
            self.send("cmdAck", res=1)
            return
        if issue:
            if selection is None:
                self.send("cmdAck", res=1)
                return
            token = launch_ticket(row, selection, self.effective_ip)
            if token:
                self.send("cmdAck", res=0, token=Str(token))
            else:
                self.send("cmdAck", res=1)
            return
        STORE.record_login(row['id'], time.time(), self.effective_ip,
                           self.device_id, self.via_gateway)
        self.account = row
        try:
            boss_switch.bind(STORE, self, DEVICE_GUARD, history=True)
        except Exception:
            self.account = None
            raise
        self.characters = characters
        self.launcher_character_id = selected_id
        self.logged_in = True
        log.info("  ..    %s logged in, %d character(s)",
                 row["login"], len(self.characters))
        self.send("cmdAck", res=0)
        # Flash auto-selects slot zero on persInfo. In creator mode expose
        # no selectable slots until newPers has reloaded the full account.
        if creating:
            self.characters = []
        self.send_account()
        # A stop already announced (stopwarn.py) is news to whoever comes in
        # during it: the time left, as an unsolicited frame outside the
        # cmdAck queue.
        STOP.greet(self)

    def send_account(self):
        """Push the account state the client waits for but never asks for.

        PersGenerator.checkFullInfo opens the character screen only once the
        avatar list has loaded AND accountInfo has arrived. accountInfo is
        discarded outright unless can_create is truthy, so a zero there leaves
        the client idle with no error of any kind.
        """
        # Premium bonuses are shares, not multipliers: the client takes the
        # totals it is sent and splits a share of b/(1+b) back out as the
        # premium part (SpecSkillMessages.getRealAndBonus, WeightPan), so a
        # 1 here would tell it that half of everything is bonus.
        self.send("constants",
                  gold_to_afro_rate=progression.GOLD_TO_AFRO_RATE,
                  quest_log_capacity=CLIENT_QUEST_LOG_CAPACITY,
                  leave_combat_timeout=combat.LEAVE_COMBAT_TIMEOUT,
                  premium_weight_bonus_1=progression.PREMIUM_WEIGHT_BONUS[1],
                  premium_weight_bonus_2=progression.PREMIUM_WEIGHT_BONUS[2],
                  premium_break_bonus_1=0, premium_break_bonus_2=0,
                  premium_xp_bonus_1=progression.PREMIUM_XP_BONUS[1],
                  premium_xp_bonus_2=progression.PREMIUM_XP_BONUS[2],
                  # The repair window's two gold divisors, from the
                  # constants the server charges with (inventory.repair_prices).
                  gold_repair_price_mod=inventory.GOLD_RESTORE_PRICE_MOD,
                  gold_repair_mod=inventory.GOLD_REPAIR_MOD,
                  daily_max=DAILY_MAX, daily_reset_time=DAILY_RESET_TIME)
        visible = self.characters
        if self.launcher_character_id is not None:
            visible = [c for c in visible if c['id'] == self.launcher_character_id]
        for pers in visible:
            # death is a flag, not a count: PersGenerator.persInfo takes it
            # as Boolean(param.death) into PersInfo.dead, and that is what
            # Master.lenter and Master.gmap check to open the regeneration
            # window once the character is standing somewhere. A character
            # that logged out dead must come back to it.
            # level and loc are the launcher's, for its account card
            # (GameProbe.Characters). The client copies the five fields it
            # knows by name out of obj.param and never looks at the rest.
            self.send("persInfo", num=0 if self.launcher_character_id is not None else pers["slot"],
                      cid=pers['id'], name=Str(pers["name"]),
                      sex=pers["sex"], death=int(bool(pers["death"])),
                      res=Str(str(pers["res"])),
                      level=int(pers["level"] or 0),
                      loc=Str(saved_place(pers)))
        # Flash opens its creator whenever can_create is true.
        self.send("accountInfo", nPers=len(visible),
                  can_create=0 if visible else 1)

    def cmd_logout(self, p):
        self.close()

    def refuse_boss_switch(self, char_id=None, *, with_ack=False, lock=None):
        if not self.account:
            return False
        if lock is None:
            lock = boss_switch.restriction(STORE, self, char_id)
        if lock is None or lock.get('kind') == 'ip':
            return False
        seconds = max(1, math.ceil(lock['deadline'] - time.time()))
        reason = ('После участия в бою с боссом смена персонажа недоступна ещё %d:%02d. '
                  'Вы можете вернуться к прежнему персонажу.') % divmod(seconds, 60)
        try:
            if with_ack:
                self.send('cmdAck', res=4)
            self.send('sessionBlocked', reason=Str('boss_switch_lock'))
            self.send('kickban', admin=Str('Сервер'), seconds=0, reason=Str(reason))
        finally:
            self.close()
        return True

    def boss_switch_updated(self, owner, lock):
        # Identity subscribers include selected windows and historical devices.
        # Unrelated sessions are never scanned, including on the first hit.
        for sess in boss_switch.affected(STORE, self):
            if not sess.char_id or sess.closed or not sess.account:
                continue
            try:
                blocked = boss_switch.restriction(STORE, sess)
                if blocked is not None and blocked['kind'] == 'strict':
                    # The damage callback already resolved this account lock.
                    # Do not retry an uncertain DB write for each recipient.
                    sess.refuse_boss_switch(sess.char_id, lock=blocked)
                else:
                    was_active = sess.boss_switch_until > time.time()
                    sess.boss_switch_until = boss_switch.deadline(STORE, sess)
                    manager = getattr(sess, 'effects', None)
                    if manager is not None:
                        if not was_active or manager.status_timer is None:
                            manager.send_list()
                        else:
                            # Flash requests fresh time only after e_list.
                            # Coalesce renewals without unsolicited e_di, which
                            # would decrement its outstanding-request counter.
                            loop = asyncio.get_running_loop()
                            refresh_at = loop.time() + boss_switch.STATUS_REFRESH_SECONDS
                            if manager.status_timer.when() > refresh_at:
                                manager.status_timer.cancel()
                                manager.status_timer = loop.call_at(refresh_at, manager.send_list)
            except Exception:
                log.exception('Could not publish boss switch status to character %s', sess.char_id)

    def refuse_device_in_use(self, nick, conflict, *, with_ack=False):
        """Refuse entry when another account already holds this device or IP.

        WebSocket gateway sessions map sessionBlocked to WS 4002. Direct Flash
        clients ignore sessionBlocked and otherwise show a generic disconnect,
        so they also receive kickban with an explicit explanation.
        """
        log.info("  ..    refused %s: device/ip already active under %s",
                 nick, conflict.nick)
        if with_ack:
            self.send("cmdAck", res=4)
        self.send("sessionBlocked", reason=Str("device_in_use"))
        if not self.via_gateway:
            self.send(
                "kickban",
                admin=Str("Сервер"),
                seconds=0,
                reason=Str(
                    "На этом устройстве или IP уже активен другой аккаунт. "
                    "Выйдите из игры на другом аккаунте и попробуйте снова."
                ),
            )
        self.close()

    def evict_replaced(self, reason="other_device"):
        """Notify an active client that another device took over, then close it.

        Flash ignores unknown frames and returns to login on TCP close without
        auto-reconnecting; the Go gateway maps sessionReplaced to WS 4001.
        """
        if not self.closed:
            self.send("sessionReplaced", reason=Str(reason))
        self.close()

    def evict_other_account_sessions(self, *, keep_char_id=None):
        """Drop any other live session of this account so only one character plays at once."""
        if not self.account:
            return
        acc_id = self.account["id"]
        for other in list(ONLINE):
            if (other is not self and not other.closed
                    and getattr(other, "account", None)
                    and other.account["id"] == acc_id
                    and (keep_char_id is None or other.char_id != keep_char_id)):
                other.evict_replaced("other_device")

    def should_linger(self):
        """A disconnected ordinary character leaves a finite local presence."""
        return (COMBAT_LINGER > 0 and self.char_id and not self.combat.dead
                and self.training_ground is None)

    def presence_duration(self):
        """Map/dangerous ground retain the combat window; safe logout is 30s."""
        dangerous = (self.on_map or self.loc.war
                     and self.loc.id not in production.ORE_ROCKS
                     and self.loc.id not in {626, 628, 629, 630}
                     and self.loc.id not in world.SHOOT_OVER)
        return COMBAT_LINGER if dangerous else min(COMBAT_LINGER, disconnected.GLOBAL_DELAY)

    def presence_in_combat(self):
        """Only this actor's fight, including pursuers and its own PvP duels."""
        fighter, room = self.combat, self.room
        if fighter.dead or room is None or self not in room.players:
            return False
        if fighter.in_combat():
            return True
        rc = fighter.rc
        if any(m.alive and m.target is fighter for m in rc.mobs.values()):
            return True
        return any(not other.dead and other.sess in room.players
                   for other in fighter.duels)

    def cancel_bunker_load_timer(self):
        timer = getattr(self, '_bunker_load_timer', None)
        if timer is not None:
            timer.cancel()
            self._bunker_load_timer = None

    def check_bunker_load(self, deadline):
        if (self.closed or not self.resume_loading or deadline is None
                or deadline != getattr(self, '_bunker_deadline', None)):
            return
        loop = asyncio.get_running_loop()
        remaining = deadline - loop.time()
        if remaining <= 0:
            # No lenter arrived. Save the original entrance and drop the stale socket.
            self.close(force=True)
        else:
            self._bunker_load_timer = loop.call_later(remaining, self.check_bunker_load, deadline)

    def expire_linger(self):
        if self.linger is not None:
            self.linger.finish()

    def close(self, force=False):
        """Put the character away and drop the connection.

        Reached three ways -- logout, the finally in handle_client once the
        socket is gone, and a server stop -- and usually two of them in a
        row. A repeated transport close is a no-op; force finalizes a
        lingering body on timeout, death, kick or server shutdown.
        """
        outbound.cancel(self)
        match = getattr(self, 'local_test_skirmish', None)
        if match is not None:
            match.exit()
        training_ground.cancel_entry(self)
        was_training = getattr(self, 'training_ground', None) is not None
        if was_training:
            training_ground.suspend(self)
            force = True
        if self.closed and (not force or self.linger is None):
            return
        if getattr(self, 'bunker_death', None):
            ny27_bunker.fallen_connection(self)
        self.cancel_bunker_load_timer()
        retain = not force and not self.closed and self.should_linger()
        bunker = retain and not self.on_map and self.loc.id in ny27_arena.BUNKER_IDS
        if bunker:
            retain = ny27_bunker.can_resume(self, ROOMS)
        if not self.closed:
            boss_switch.remember_disconnect(self)
        started = asyncio.get_running_loop().time() if retain else None
        # Freeze before any persistence work, not at the end of a route or
        # after a potentially slow database write of paused effect time.
        if self.on_map:
            self.gx, self.gy = self.current_pos()
            self.cancel_travel()
        elif self.walk is not None:
            self.pos = self.live_cell()
            if retain and self.room is not None:
                self.room.broadcast(("userMove", dict(
                    id=self.pid, path=[self.pos, self.pos])), exclude=self)
        active = getattr(self, 'effects', None)
        if active is not None:
            active.pause()
        if retain:
            self.closed = True
            duration = self.presence_duration()
            if bunker:
                # A second drop during loading must not restart the five minutes.
                if getattr(self, '_bunker_deadline', None) is None:
                    self._bunker_deadline = started + ny27_bunker.RECONNECT_SECONDS
                self.linger = disconnected.Presence(
                    self, started=started, fixed_until=self._bunker_deadline)
            else:
                self.linger = disconnected.Presence(self, duration, started=started)
            try:
                self.barter.close()
                self.cancel_travel()
                self.cancel_passage()
                self.cancel_way()
                self.inv.close()
                self.upgrader.left()
                self.combat.close(preserve_interception=True)
                PARTIES.disconnected(self)
                CLANS.offline(self)
                broadcast_online_count()
                if self.on_map:
                    GMAP.moved(self)
                    self.update_chasers()
                elif self.room is None:
                    # A disconnect during loading still produces a real,
                    # safely placed target without waiting for client lenter.
                    self.cmd_lenter({})
                self.save_place()
                self.char.save(STORE)
            except Exception:
                log.exception('could not retain disconnected character %s', self.char_id)
                self._failed_location_entry = True
                self.close(force=True)
            finally:
                outbound.close_writer(self.writer)
            log.info("  ..    %s disconnected: ordinary %s seconds, maximum %s",
                     self.nick, duration, disconnected.MAX_DURATION)
            return
        if self.linger is not None:
            self.linger.cancel()
            self.linger = None
        self.closed = True
        boss_switch.unbind(STORE, self)
        ny27_quests.cancel_mandarin_timer(self)
        if getattr(self, "residence_timer", None) is not None:
            self.residence_timer.cancel()
            self.residence_timer = None
        if getattr(self, "admin_look_timer", None) is not None:
            self.admin_look_timer.cancel()
            self.admin_look_timer = None
        # Whatever fails in here, the transport still closes: a socket left
        # open by a bug in one subsystem would otherwise hold up shutdown()
        # and keep a ghost in every room it was in.
        try:
            # First, while everything it touches is still in place: the
            # other side of a barter is told, and gets its things back.
            self.barter.close()
            self.cancel_travel()
            self.inv.close()
            self.combat.close()         # never raises; see Fighter.close
            active = getattr(self, 'effects', None)
            if active is not None:
                active.close()
            # Whoever shared a room or the map with this player is told now:
            # a dropped socket sends no logout, so this is the only place
            # that covers every way out.
            self.leave_room()
            GMAP.leave(self)
            was_online = ONLINE.by_char.get(self.char_id) is self
            ONLINE.remove(self)
            if was_online:
                broadcast_online_count()
            # The party keeps the seat and tells the others "отключился";
            # the same character on a new socket takes it back.
            PARTIES.disconnected(self)
            # The clan's roster holders hear "offline", seen_at is written,
            # an invitation to this character is off. Never raises.
            CLANS.offline(self)
            if (self.char_id and not getattr(self, "_failed_entry_before_presence", False)
                    and not getattr(self, '_failed_location_entry', False)):
                if getattr(self, 'eden_sentence', None) or self.loc.id in ny27_arena.PRIVATE_LOCATIONS:
                    self.save_place()
                else:
                    STORE.save_position(self.char_id, self.loc.id, self.pos,
                                        self.gx, self.gy, self.on_map)
            if self.char and not getattr(self, "_failed_entry_before_presence", False):
                self.char.save(STORE)
        finally:
            outbound.close_writer(self.writer)

    def shutdown(self):
        """The server is going: say so, then close as on logout.

        Session.shutdown in the client (Session.as:216) answers the frame
        with an alert -- "Сервер будет остановлен через N секунд" -- and
        asks for a restart, so the socket closing right behind it is what
        the player has just been told to expect.
        """
        if self.linger is not None:
            self.close(force=True)
            return
        if self.closed:
            return
        self.send("shutdown", seconds=0)
        self.close(force=True)

    def kick(self, admin="Сервер", seconds=0, reason=""):
        """Put the player out with the game's own words for it.

        Session.kickban (Session.as:199) writes "Администратор <admin> ведет
        работу над вашим аккаунтом", adds how long the account will be
        unavailable when seconds is given, and the reason underneath. It only
        opens the window -- the leaving is the socket closing behind it, and
        close() saves the character on the way, so nothing is lost by it.
        """
        if self.linger is not None:
            self.close(force=True)
            return
        if self.closed:
            return
        self.send("kickban", admin=Str(admin), seconds=int(seconds),
                  reason=Str(reason or ""))
        log.info("  ..    kicked %s by %s: %s", self.nick, admin,
                 reason or "-")
        self.close(force=True)

    def leave_room(self):
        self.bunker_ready = self.bunker_request = self.bunker_offer = None
        self.cancel_bunker_load_timer()
        self._bunker_deadline = None
        self._bunker_admitted = None
        self._bunker_warned = False
        timer = getattr(self, '_bunker_timer', None)
        if timer is not None:
            timer.cancel()
            self._bunker_timer = None
        match = getattr(self, 'local_test_skirmish', None)
        if match is not None and not match.endurance:
            match.exit()
        # A barter is between two people standing side by side, so it ends
        # with the room, whichever way out this is.
        self.barter.left()
        # The bank window goes with the location it was opened in, and a
        # banker id means nothing in the next one. So does a walk onto a
        # walk-in (arm_passage), and a way handed in that a fight holds
        # (hand_in_way): whatever took the player out of this room first --
        # the map, /goto, a resurrection, a dropped socket -- wins.
        self.inv.bank = None
        self.inv.trade = None  # The client may leave without sending UPD_CLOSE.
        # The upgrader of an open upgrade window stays behind too: from
        # elsewhere the window upgrades nothing (upgrader.Window.left).
        self.upgrader.left()
        self.cancel_passage()
        self.cancel_way()
        if self.room is not None:
            self.combat.left()
            manager = getattr(self.room, 'caravans', None)
            if manager is not None and len(self.room.players) == 1 and self.room.combat is not None:
                # Retry an uncommitted death before saving surviving actors.
                rc = self.room.combat
                for mob in list(rc.mobs.values()):
                    if manager.is_actor(mob) and not mob.alive:
                        combat.RoomCombat.materialize_loot(rc, mob)
                manager.save_room(rc)
            self.room.leave(self)
            fight = getattr(self.room, 'ny_fight', None)
            if fight:
                if self.room.loc.id not in ny27_arena.BUNKER_IDS:
                    fight.contributors.pop(self.char_id, None)
                if self.combat.cryo_until:
                    self.combat.cryo_until = 0.0
                    if not self.closed:
                        self.effects.send_list()
                if self.ny_key == fight.key:
                    self.ny_key = None
                if not self.room.players and (fight.started or fight.done):
                    fight.finish(self.room)
                    ROOMS.rooms.pop(fight.key, None)
            if manager is not None:
                manager.room_left(self.room)
            self.room = None
        ENCOUNTERS.left(self)
        if self.on_map:
            CARAVANS.begin_visit(self)

    def load_character(self, char_id):
        """Bring the selected character's numbers into memory.

        Everything the client is later told about the character comes from
        this object, and it goes back to the database after each change
        that costs something and once more on the way out.
        """
        self._accepted_place = None  # never reuse another selected character's checkpoint
        self.char = progression.Character.load(STORE, char_id)
        import magazine_migration
        legacy_guns = [dict(r) for r in STORE.db.execute(
            "SELECT * FROM items WHERE char_id=? AND type_id=? AND ammo_count>?",
            (char_id, magazine_migration.BIZON_DAMAGE_CLIP_A, magazine_migration.CAPACITY)).fetchall()]
        magazine_migration.normalize(STORE, char_id, legacy_guns)
        ny27_rewards.restore_snow(STORE, char_id)
        ny27_quests.restore_quest_items(self.inv, STORE, char_id)
        quests.recover_cinema(STORE, char_id)
        quests.recover_water_stone(STORE, char_id)
        quests.recover_lost_intermediates(STORE, char_id)
        # Anything worn in a slot it does not fit (a row from before the
        # slot_type fix) goes back to the bag before the gear is counted,
        # and so does anything above the character's level (the level rule).
        self.inv.normalize_hand_valentines()
        self.inv.normalize_reward_stacks()
        self.inv.unfit_to_bag()
        self.inv.normalize_transmutation_figures()
        # Eligibility uses the same effective skills as the character card.
        # Recount after removals until no dependent weapon remains equipped.
        self.inv.refresh_gear(push=False)
        while self.inv.over_level_to_bag():
            self.inv.refresh_gear(push=False)
        # The initial refresh and each removal above leave gear current.
        # Nothing is pushed until the client asks for its character data.
        self.training = None
        # Whether this one is lying dead is the characters row's business,
        # not the Character's (accounts.CHARACTER_COLUMNS): combat.py wrote
        # it when the body fell and reads it back here, so a logout does not
        # undo a death. The client is told separately, by persInfo;death.
        # The rental rides in the same row and is read in the same breath.
        row = STORE.character(char_id)
        self.combat.restore(row)
        if not hasattr(self, '_boss_keys'):
            boss_switch.bind(STORE, self, DEVICE_GUARD, history=True)
        self.boss_switch_until = boss_switch.deadline(STORE, self)
        import effects
        previous = getattr(self, 'effects', None)
        if previous is not None:
            previous.close()
        self.effects = effects.Effects(self)
        self.effects.load()
        self.schedule_residence()
        kind = row["transport_type"] if row is not None else None
        self.transport = (int(kind), int(row["transport_until"] or 0))             if kind else None
        look = row["admin_look"] if row is not None else None
        look_until = row["admin_look_until"] if row is not None else None
        self.admin_look = (int(look), int(look_until) if look_until else None) if look else None
        if self.admin_look_now():
            self.inv.look = self.admin_look_now()
            self.schedule_admin_look()

    def schedule_residence(self):
        timer = getattr(self, "residence_timer", None)
        if timer is not None:
            timer.cancel()
        self.residence_timer = None
        self.residence_retries = 0
        ch = self.character()
        if not ch.premium or ch.premium_until is None or self.closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.residence_timer = loop.call_later(max(0, ch.premium_until-time.time()), self.expire_residence)

    def expire_residence(self):
        self.residence_timer = None
        if not self.char_id or (self.closed and getattr(self, "linger", None) is None):
            return
        ch = self.character()
        retries = getattr(self, "residence_retries", 0)
        if ch.premium_level() and not retries:
            self.schedule_residence()
            return
        try:
            # Entitlement is already expired by the server clock even when the
            # conditional status write must be retried. Remove cached P bonuses
            # first; attacks and armour also check the same live entitlement.
            if not ch.premium_level():
                self.inv.refresh_gear()
            changed = None
            if ch.premium:
                with storage.atomic(STORE.db):
                    changed = STORE.db.execute(
                        "UPDATE characters SET premium=0, premium_until=NULL WHERE id=?"
                        " AND premium=? AND premium_until=? AND premium_until<=?",
                        (self.char_id,ch.premium,ch.premium_until,time.time()))
                if changed.rowcount:
                    ch.premium, ch.premium_until = 0, None
                else:
                    current = STORE.character(self.char_id)
                    ch.premium, ch.premium_until = current["premium"],current["premium_until"]
                    if ch.premium_level():
                        self.schedule_residence()
            else:
                # The write may have succeeded before publishing failed.
                # Re-read the status instead of returning with stale UI.
                current = STORE.character(self.char_id)
                ch.premium, ch.premium_until = current["premium"],current["premium_until"]
                if ch.premium_level():
                    self.schedule_residence()
            if not ch.premium_level():
                self.inv.residence_to_bag()
            self.inv.refresh_gear()
            self._quest_status_snapshot = None
            self.push_money()
            self.push_stats(attribs=set(), skills=set(), specs=set())
            if changed is not None and changed.rowcount:
                self.answer("Срок статуса закончился. Оформить прописку или ВНЖ можно у Саида.")
        except Exception:
            # A one-shot deadline must survive temporary DB/publish failure,
            # including an uncertain COMMIT. Retry only the conditional
            # write/read and snapshot, never a paid quest or purse save.
            timer = self.residence_timer
            if timer is not None:
                timer.cancel()
            self.residence_retries = retries + 1
            delay = min(60, 5 * 2**min(retries, 4))
            log.exception("residence expiry deferred for %s; retry in %ss", self.char_id, delay)
            self._quest_status_snapshot = None
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                return
            self.residence_timer = loop.call_later(delay, self.expire_residence)
            return
        self.residence_retries = 0

    # --- where the figure stands -------------------------------------------
    # pos is where the player is going: the cell the last walk ends on, the
    # one lenter, a save, a barter or a bag ask about. The figure gets there
    # one hex every mobs.HEX_MS after the echo (LocWalker.startMove), and
    # until then a creature has to meet it where it is -- live_cell, what
    # the fight sees through Fighter.cell. Any other way the player is put
    # on a cell (a door, /goto, a resurrection) is instant, and drops the
    # walk with it.
    @property
    def pos(self):
        return self._pos

    @pos.setter
    def pos(self, cell):
        fighter = getattr(self, "combat", None)
        if fighter is not None:
            combat.Fighter.settle_walk(fighter, stop=True)
        clock = getattr(getattr(self, "room", None), "motion", None)
        if clock is not None:
            clock.forget(self)
        self._pos = cell
        self.walk = None
        self._completed_walk = None
        self._walk_origins = ()

    def live_cell(self, t=None):
        """The last hex the figure has finished stepping onto: the client's
        own walker.numPos, which it moves only at the end of each step
        (LocWalker.finishPathPart) and which the next moveTo starts from."""
        clock = getattr(getattr(self, "room", None), "motion", None)
        if clock is not None:
            clock.advance(t)
        if t is None and self.walk is not None:
            t = asyncio.get_running_loop().time()
        fighter = getattr(self, "combat", None)
        if fighter is not None:
            combat.Fighter.settle_walk(fighter, t=t)
        walk = self.walk
        if clock is not None and id(self) in clock.walks:
            state = clock.walks[id(self)]
            return state.cells[state.index]
        if walk is None:
            return self._pos
        cells, began = walk
        step = movement.elapsed_ms(t, began) // mobs.HEX_MS
        if step >= len(cells) - 1:
            self._completed_walk = walk
            self.walk = None
            return self._pos
        return cells[max(0, step)]

    def stop_walk(self, t=None):
        """Stop for an accepted action; retain only the traversed prefix.

        A click already in flight can still name a hex behind the figure.
        That history permits a safe replan, never the unwalked old tail.
        Teleports and room transitions continue to clear it through pos.
        """
        if t is None:
            t = asyncio.get_running_loop().time()
        walking = self.walk
        cell = self.live_cell(t)
        origins = self._walk_origins
        self.pos = cell
        if walking is not None:
            # An action stops the current edge, but earlier, already crossed
            # origins are still valid for clicks in flight from before a turn.
            self._walk_origins = origins
            cells, began = walking
            index = min(len(cells) - 1, max(0, movement.elapsed_ms(t, began) // mobs.HEX_MS))
            self._completed_walk = (cells[:index + 1], began)
        return cell

    def walk_of(self, cells):
        """Keep the current edge and replace only the unwalked route.

        A new client plans from the edge's destination. Older or delayed
        clicks can start behind us: reconnect from the actual edge, never
        replay the traversed prefix. The existing bounded grid search is
        used only when the requested route no longer meets that edge.
        """
        previous = self.walk or getattr(self, "_completed_walk", None)
        # A turn back may revisit the initial cell after finishing the
        # current edge. Its remaining path must still have no repeated cells.
        if (len(cells) < 2 or len(set(cells[1:])) != len(cells) - 1
                or (cells[0] in cells[1:] and previous is None)):
            return None
        loc = self.loc
        if (not all(mobs.adjacent(a, b, loc) for a, b in zip(cells, cells[1:]))
                or any(c in loc.obstacles for c in cells[1:])):
            return None
        now = asyncio.get_running_loop().time()
        here = self.live_cell(now)
        if previous is None:
            if cells[0] != self._pos:
                return None
            return (cells, now)

        walking, old_began = previous
        # A retained edge followed by a turn can contain the same hex twice.
        # Derive its index from time, rather than the first matching cell.
        index = min(len(walking) - 1, max(0, movement.elapsed_ms(now, old_began) // mobs.HEX_MS))
        passed = walking[:index + 1]
        if not (cells[0] in passed or cells[0] in getattr(self, '_walk_origins', ())
                or mobs.adjacent(cells[0], here, loc)):
            return None
        if cells[-1] == here:
            return ([here], now)

        active = self.walk is not None and index + 1 < len(walking)
        prefix = [here, walking[index + 1]] if active else [here]
        began = old_began + index * mobs.HEX_MS / 1000.0 if active else now
        anchor = prefix[-1]
        if anchor in cells:
            join = max(i for i, cell in enumerate(cells) if cell == anchor)
            tail = cells[join:]
        else:
            inhabitants = getattr(self.room, "npcs", {}).values()
            fight = getattr(self.room, "combat", None)
            if fight is None:
                blocked = {n.cell for n in inhabitants}
            else:
                blocked = {n.cell for n in inhabitants if n.root != world.MOB}
                blocked.update(m.cell for m in fight.mobs.values() if m.alive)
            for player in getattr(self.room, "players", ()):
                if player is not self and self.loc.war:
                    blocked.add(player.live_cell(now))
                    blocked.add(player.pos)
            blocked.discard(anchor)
            # A queued click can predate both the action stop and another
            # player's arrival. A blocked goal is complete from beside it.
            goal = cells[-1]
            if goal in blocked:
                tail = mobs.find_path(loc, anchor,
                    lambda c: progression.within_reach(c, goal, loc.width, loc.height),
                    blocked, toward=goal) or [anchor]
            else:
                tail = mobs.find_path(loc, anchor, lambda cell: cell == goal, blocked)
            if tail is None:
                return None
        return (prefix + tail[1:], began)

    def character(self):
        """The loaded character, or a newborn's numbers for a socket that
        asks before selecting one, so an early getInfo cannot fail."""
        return self.char or progression.Character()

    def transport_now(self):
        """The type id under the player, or None once the rental has run out.

        Expiry is noticed here rather than on a timer: nothing in the client
        counts the hours down on its own, and the only moments the number
        matters are the ones that pass through here -- a userInfo_Player, a
        step on the map. The database is cleared at the same time so the next
        login starts on foot.
        """
        if not self.transport:
            return None
        type_id, until = self.transport
        if transport.hours_left(until) > 0:
            return type_id
        self.transport = None
        if self.char_id:
            STORE.save_character_state(self.char_id, transport_type=None,
                                       transport_until=None)
        log.info("  ..    the rental of type %d has run out", type_id)
        return None

    def admin_look_now(self):
        """Temporary administrator-assigned look res, or 0 when absent/expired."""
        look = getattr(self, "admin_look", None)
        if not look:
            return 0
        res, until = look
        if until is not None and until <= time.time():
            self.admin_look = None
            if self.char_id:
                STORE.save_character_state(self.char_id, admin_look=None,
                                           admin_look_until=None)
            log.info("  ..    the admin look %d has expired", res)
            return 0
        return res

    def admin_look_for(self, char_id):
        """Active admin look override for any character id, online or stored."""
        if char_id == self.char_id:
            return self.admin_look_now()
        other = session_for(char_id)
        if other is not None:
            return other.admin_look_now()
        row = STORE.character(char_id)
        if row is None or not row["admin_look"]:
            return 0
        until = row["admin_look_until"]
        if until is not None and int(until) <= time.time():
            return 0
        return int(row["admin_look"])

    def schedule_admin_look(self):
        timer = getattr(self, "admin_look_timer", None)
        if timer is not None:
            timer.cancel()
        self.admin_look_timer = None
        look = getattr(self, "admin_look", None)
        if not look or self.closed:
            return
        _res, until = look
        if until is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self.admin_look_timer = loop.call_later(
            max(0.0, until - time.time()), self.expire_admin_look)

    def expire_admin_look(self):
        self.admin_look_timer = None
        look = getattr(self, "admin_look", None)
        if not self.char_id or not look:
            return
        _res, until = look
        if until is None or until > time.time():
            self.schedule_admin_look()
            return
        self.admin_look = None
        STORE.save_character_state(self.char_id, admin_look=None,
                                   admin_look_until=None)
        if not self.closed:
            self._refresh_admin_look()

    def _refresh_admin_look(self):
        """Update appearance in memory and refresh viewers when safe."""
        rows = self.inv.rows(slots=inventory.BODY_SLOTS)
        self.inv.look = self.inv.effective_look(rows)
        if self.closed or self.on_map or self.room is None:
            return False
        can_reload = (not self.room.ws
                      and not self.combat.dead
                      and not self.combat.in_combat()
                      and not self.inv.trade
                      and not self.inv.bank
                      and not self.barter.deal
                      and getattr(self, "training_effects", None) is None)
        if can_reload:
            self.pos = self.live_cell()
            self.enter_location()
            return True
        if not self.combat.in_combat():
            self.room.broadcast(
                ("lch", dict(newUser=self.pid, pos=self.live_cell(), rtype=-1)),
                exclude=self)
        return False

    # --- character -------------------------------------------------------
    def current_account(self):
        if not self.account or not self.hash:
            return False
        row = STORE.account_by_id(self.account["id"])
        return bool(row and not row["banned"] and row["hash"] == self.hash)

    def cmd_newPers(self, p):
        if not self.current_account():
            self.send("cmdAck", res=1)
            return
        if self.char_id is not None or self.char is not None or self.launcher_character_id is not None:
            self.send("cmdAck", res=1)
            return
        boss_switch.bind(STORE, self, DEVICE_GUARD, history=True)
        if self.refuse_boss_switch(with_ack=True):
            return
        if len(STORE.characters(self.account["id"])) >= MAX_CHARACTERS_PER_ACCOUNT:
            self.send("cmdAck", res=1)
            return
        conflict = DEVICE_GUARD.conflict(self, ONLINE, STORE)
        if conflict is not None:
            self.refuse_device_in_use(self.account["login"], conflict, with_ack=True)
            return
        raw = p.get("name")
        name = raw.strip() if isinstance(raw, str) else ""
        sex = p.get("sex", 0)
        avatar = str(p.get("res", AVATARS[0][0]))
        # Older clients use portrait 1 with body 0 even when the current
        # creation catalogue no longer lists it. Preserve that existing
        # request without allowing arbitrary portrait/body combinations.
        legacy_avatar = (avatar, sex) == ("1", 0)
        if (not 2 <= len(name) <= 20 or not name.isprintable()
                or any(c in name for c in ";@<>|") or type(sex) is not int
                or ((avatar, sex) not in AVATARS and not legacy_avatar)):
            self.send("cmdAck", res=5)          # invalid characters in name
            return
        # The auction house signs its letters "Аукцион" (mail.SYSTEM_NAME),
        # so that name is taken for good: a player under it would get the
        # replies meant for the house and could pass letters off as its own.
        if STORE.name_taken(name) or mail.is_system_name(name):
            self.send("cmdAck", res=6)          # name already in use
            return
        # Where it wakes (START_PLACES), written as its place and its home in
        # the same row: the intro's actPlayer, a relog before the first
        # save, /home and a resurrection all find it there.
        start = pick_start()
        char_id, slot = STORE.create_character(
            self.account["id"], name, sex, avatar, home=start)
        self.characters = [dict(r) for r in STORE.characters(self.account["id"])]
        CLANS.forget(char_id)
        self.char_id = char_id
        self.active = next(c for c in self.characters if c["slot"] == slot)
        self.on_map = False
        self.loc = world.location(start[0])
        self.pos = self.loc.entry_cell()
        self.gx, self.gy = start[1], start[2]
        # A pistol and a pack of rounds in the bag, so there is something to
        # wear, load and sell before the first stall is found. Before the
        # load, which counts what the character has on.
        self.inv.starter_kit(char_id)
        STORE.save_character_state(char_id, kit=1)
        self.load_character(char_id)
        log.info("  ..    created %r in slot %d, waking in %s (%d) at %d,%d", name,
                 slot, self.loc.title, self.loc.id, self.gx, self.gy)
        # The client plays its intro after this, then sends actPlayer itself.
        self.send("cmdAck", res=0)

    def cmd_selPers(self, p):
        # Deliberately no cmdAck: PersGenerator does not register a handler for
        # one, so replying here would be consumed by the next command's.
        if self.char_id is not None or self.char is not None:
            # Fighter and room ledgers belong to the selected character for
            # the life of this connection. A different choice needs a login.
            log.warning("  ??    selPers on an active character, ignoring")
            return
        slot = p.get("num")
        if not self.current_account() or type(slot) is not int or not 0 <= slot < 100:
            self.close(force=True)
            return
        cid = self.launcher_character_id
        if cid is not None and slot != 0:
            self.close(force=True)
            return
        key, target = ("slot", slot) if cid is None else ("id", cid)
        for listed in self.characters:
            if listed[key] == target:
                row = STORE.character(listed["id"])
                if (row is None or row["account_id"] != self.account["id"] or
                        (cid is None and row["slot"] != slot)):
                    self.close(force=True)
                    return
                c = dict(row)
                boss_switch.bind(STORE, self, DEVICE_GUARD, history=True)
                if self.refuse_boss_switch(c['id']):
                    return
                conflict = DEVICE_GUARD.conflict(self, ONLINE, STORE)
                if conflict is not None:
                    self.refuse_device_in_use(c["name"], conflict)
                    return
                self.evict_other_account_sessions(keep_char_id=c["id"])
                # The same character on another socket is put away before
                # this one is loaded, not after (ONLINE.add would close it
                # only at enter_location): its close() saves what it holds
                # in memory -- health and stamina live nowhere else until
                # then -- and the load below reads that, instead of a row
                # the older copy overwrites a moment later.
                old = ONLINE.by_char.get(c["id"])
                if old is not None and old is not self:
                    log.info("  ..    %s logged in again, dropping the older socket",
                             c["name"])
                    old.evict_replaced("other_device")
                    if old.linger is not None and getattr(old, '_bunker_deadline', None) is not None:
                        # Enforce the absolute timeout even if the event loop timer is late.
                        if (old.linger.loop.time() >= old._bunker_deadline
                                or not ny27_bunker.can_resume(old, ROOMS)):
                            old.expire_linger()
                            c = dict(STORE.character(c["id"]))
                    if old.linger is not None:
                        # Rebase persisted buffs before taking over the socket:
                        # a failed SQL write must leave the old body recoverable.
                        active = getattr(old, "effects", None)
                        if active is not None:
                            active.resume()
                        old.linger.cancel()
                        old.linger = None
                        old.writer, old.peer = self.writer, self.peer
                        old._failed_fanout_writer = None
                        old.peer_ip = self.peer_ip
                        old.effective_ip = self.effective_ip
                        old.device_id = self.device_id
                        old.inv.shown.clear()
                        old.inv.acked.clear()
                        old.closed = False
                        old.via_gateway = self.via_gateway
                        boss_switch.adopt(STORE, old, self)
                        # This body never left combat. Only a fresh load from
                        # storage needs the offline spawn/grace check.
                        old._boss_offline_anchor = None
                        # Reattach the absolute status deadline as well as the
                        # transport; a retained body never gains extra P time.
                        old.schedule_residence()
                        old.schedule_admin_look()
                        old.resume_loading = True
                        old.online_counter = self.online_counter
                        old.ny_trade_alerts = self.ny_trade_alerts
                        old.clan_view = clans.View()
                        self.closed = True
                        self.resumed = old
                        if getattr(old, '_bunker_deadline', None) is not None:
                            old.check_bunker_load(old._bunker_deadline)
                            if old.closed:
                                return
                        PARTIES.online(old)
                        CLANS.online(old)
                        broadcast_online_count()
                        if not old.on_map and old.enforce_event_entry():
                            return
                        if old.on_map:
                            old.resume_loading = False
                            old.send('gmap', x=old.gx, y=old.gy, v_rad=VIEW_RADIUS)
                            old.send_marks()
                            GMAP.enter(old, resumed=True)
                        else:
                            old.send("lcall", id=old.loc.id, ws=int(old.room.ws),
                                     ie=0, g_id=travel.geo_id(old.loc, old.gx, old.gy),
                                     **mail.location_fields(old))
                        return
                self.active = c
                self.char_id = c["id"]
                # A character from before the inventory existed has an
                # empty bag and no kit flag: give the same pistol and
                # rounds a newborn gets, once -- before the load, which
                # counts what the character has on.
                if not c.get("kit") and not STORE.items_of(c["id"]):
                    self.inv.starter_kit(c["id"])
                    STORE.save_character_state(c["id"], kit=1)
                    log.info("  ..    starter kit handed to %s", c["name"])
                self.load_character(c["id"])
                global_entry = self.restore(c)
                self._boss_offline_anchor = self.loc.id if not self.on_map else None
                break
        else:
            log.warning("  ??    selPers without a character, ignoring")
            return
        self.enter_location(global_entry=global_entry)

    def restore(self, c):
        """Put the character back where it was left.

        A saved location may no longer resolve -- the id could have come from
        an older table, or name a file this copy of the client does not have --
        so falling back to the starting cell has to be possible without
        losing the character. Both that and a row with no place saved at all
        go home (travel.home): the character's own start, or the old one
        for a character made before starts were drawn -- never whatever an
        earlier newPers on this socket left in the session.
        """
        if self.char_id:
            saved_home = travel.repair_nubian_home(
                STORE, self.char_id, (START_LOC, GLOBAL_X, GLOBAL_Y), self.skill_level())
            if saved_home is not None:
                c = dict(c)
                c.update((key, saved_home[key]) for key in ('home_loc', 'home_gx', 'home_gy'))
        home = travel.home(c, (START_LOC, GLOBAL_X, GLOBAL_Y))
        map_point = None
        if c['on_map']:
            try:
                point = float(c['gx']), float(c['gy'])
                valid = all(math.isfinite(value) and value >= 0 for value in point)
            except (TypeError, ValueError, OverflowError):
                valid = False
            if valid:
                import boundary_world
                record = boundary_world.cell_row(*point)
                valid = not boundary_world.blocked(*point) and (not record or record.get('global_entry', True))
            if valid:
                map_point = point
            else:
                # Older rows may have on_map=1 but NULL coordinates. Do not
                # make every subsequent login fail on floor(NULL), or enter
                # newly closed water/wall depth through a stale saved position.
                loc_id, gx, gy = home
                c = dict(c)
                c.update(loc=loc_id, pos=None, gx=gx, gy=gy, on_map=0)
        self.eden_sentence, c = eden.restore_state(STORE, self.char_id, c, home)
        self.__dict__.pop("ny_icon", None)
        self.ny_key = self.ny_origin = None
        self.bunker_death = (ny27_bunker.restore_death(ROOMS, self.char_id)
                             if c["loc"] == ny27_arena.OASIS and not c["on_map"] else None)
        self.bunker_returning = False
        loc_id, pos = c["loc"], c["pos"]
        if loc_id in ny27_arena.PRIVATE_LOCATIONS:
            loc_id, pos = travel.destination(int(c['gx']), int(c['gy'])), None
        if loc_id is None:
            loc_id, self.gx, self.gy = home
            pos = None
        elif c["gx"] and c["gy"]:
            self.gx, self.gy = c["gx"], c["gy"]
        # selPers is always answered with an lcall, so the client starts in
        # a location whichever way the last session ended. Someone who left
        # on the map starts in the location of the cell they were over --
        # the one saved with them is the last they walked out of, possibly
        # cells away -- and the server must not think them still on the
        # map, or their first chWorld re-enters instead of leaving.
        if map_point and (c['on_map'] or
                (self.eden_sentence and eden_map.inside_cell(*map_point))):
            self.gx, self.gy = math.floor(map_point[0]), math.floor(map_point[1])
            loc_id, pos = travel.destination(self.gx, self.gy), None
        else:
            map_point = None
        if not map_point and loc_id == ny27_arena.OASIS and time.time() >= ny27_runtime.ny.CLOSE:
            loc_id, pos, self.gx, self.gy = self.safe_bunker_origin((loc_id, pos, self.gx, self.gy))
        if not map_point:
            import boundary_world
            relocated=boundary_world.manifest().get('relocated_sources',{}).get(str(loc_id))
            if relocated and world.settlements().get((self.gx,self.gy))!=loc_id:
                # Keep a valid alias of the native masters' room, otherwise
                # move an old saved anchor to the approved trail pattern.
                self.gx,self.gy=relocated
        self.on_map = False
        if loc_id is not None:
            try:
                self.loc = world.saved_location(loc_id)
            except (KeyError, OSError) as exc:
                map_point = pos = None
                log.warning("  ..    location %s unreadable (%s), returning home",
                            loc_id, exc)
                loc_id, self.gx, self.gy = home
                self.loc = world.location(loc_id)
        # Legacy completions and disconnects between the reward and the lcall.
        # Only a committed final hand-in ends the expedition, never a kill alone.
        if (not map_point and self.char_id and self.loc.id in (192, 193)
                and STORE.quest_done(self.char_id, 475)):
            try:
                back = travel.plan_quest_way(world.location(193), 475, self.gx, self.gy)
                self.loc = world.location(back.loc_id)
                self.gx, self.gy, pos = back.gx, back.gy, back.pos
            except (KeyError, OSError, travel.Refused):
                # The manual return (474) must remain usable in the camp.
                log.warning("Vedich return unavailable for character %s", self.char_id)
        # A cell saved in one location means nothing in another, and a cell
        # outside the grid would put the player in a wall. So would one that
        # is a wall now: a location of ours changed since the player left it
        # (data/locations) may have put an obstacle on the very cell, and the
        # client cannot walk a figure off one -- it stands at the entry.
        if pos is not None and 0 <= pos < self.loc.width * self.loc.height \
                and pos not in self.loc.obstacles:
            self.pos = pos
        else:
            if pos and pos in self.loc.obstacles:
                log.info("  ..    saved on an obstacle at %d in %s, at the entry"
                         " instead", pos, self.loc.file)
            self.pos = self.loc.entry_cell()
        # Left standing on a walk-in -- a socket that dropped on the way
        # through, a logout while a fight held it shut: the login
        # does not take it, and puts the player beside it instead. Taking it
        # would move somebody who has asked for nothing since logging in,
        # with a second lcall straight behind the one this selPers is
        # answered with, and the client's own doors open nothing on a login
        # either: their window comes at the end of a walk and only then
        # (Location.finishMove). Left on it, though, the player could not
        # take it at all: the client sends no walk to the cell it stands on.
        beside = travel.off_walk_in(self.loc, self.pos)
        if beside != self.pos:
            log.info("  ..    left on the walk-in at %d in %s, back beside it"
                     " at %d", self.pos, self.loc.file, beside)
            self.pos = beside
        if map_point is not None:
            # Login also opens a local scene after a logout on the map.
            # Keep its fraction rather than rounding into the next square;
            # cmd_lenter rechecks live occupants after the artwork loads.
            self.pos = location_entry.choose(self.loc, *map_point)
            return (self.loc.id, self.gx, self.gy, *map_point)

    def cmd_actPlayer(self, p):
        if not self.char_id:
            self.send("cmdAck", res=1)
            return
        row = STORE.character(self.char_id)
        if not self.current_account() or not row or row["account_id"] != self.account["id"]:
            self.send("cmdAck", res=1)
            self.close(force=True)
            return
        boss_switch.bind(STORE, self, DEVICE_GUARD, history=True)
        if self.refuse_boss_switch(self.char_id, with_ack=True):
            return
        conflict = DEVICE_GUARD.conflict(self, ONLINE, STORE)
        if conflict is not None:
            self.refuse_device_in_use(self.nick, conflict, with_ack=True)
            return
        self.evict_other_account_sessions(keep_char_id=self.char_id)
        self.send("cmdAck", res=0)
        self.enter_location()

    # --- world -----------------------------------------------------------
    def enforce_event_entry(self):
        if not self.char_id or self.loc is None:
            return False
        if boss_switch.entering(self, STORE, ROOMS):
            return True
        base = holdings.base_for(self.loc.id)
        if (base is not None and self.loc.id != base.loc
                and holdings.paid_base_for(STORE, self.loc.id, self.char_id) is None):
            self.leave_restricted_location(base.loc, holdings.BUNKER_ACCESS_ENDED)
            return True
        import event_access
        policy = event_access.denied(STORE, self.loc.id, self.skill_level(),
                                     char_id=self.char_id, rooms=ROOMS)
        if policy is None:
            return False
        self.leave_restricted_event(policy)
        return True

    def leave_restricted_event(self, policy):
        import event_access
        self.leave_restricted_location(policy.anchor, event_access.message(policy))

    def leave_restricted_location(self, anchor, message):
        """Forced map return cancels room-owned work before exposing the map."""
        self._global_entry = None
        self.resume_loading = False
        self.on_map = True
        self.cancel_travel()
        self.leave_room()
        cell = world.cell_of(anchor)
        if cell is not None:
            self.gx, self.gy = cell
        self.send("gmap", x=self.gx, y=self.gy, v_rad=VIEW_RADIUS)
        self.send_marks()
        GMAP.enter(self)
        self.save_place()
        if message:
            self.answer(message)

    def enter_location(self, *, global_entry=None, reason='travel'):
        # Only an explicit map arrival carries its fractional entry point.
        # Doors, quests and resurrection keep their own placement rules.
        self._global_entry = global_entry
        source_loc = getattr(getattr(self, 'room', None), 'loc', None)
        source_loc = getattr(source_loc, 'id', None)
        if source_loc != self.loc.id and ny27_arena.OASIS in (source_loc, self.loc.id):
            other = source_loc if self.loc.id == ny27_arena.OASIS else self.loc.id
            if other is not None and other not in ny27_arena.BUNKER_IDS:
                NY.clearing_visits.pop(self.char_id, None)
        prison_armbands.enforce_entry(self, source_loc)
        if getattr(self, "eden_sentence", None) or eden.inside(self.loc):
            eden.enforce(self, STORE, travel.home(
                STORE.character(self.char_id), (START_LOC, GLOBAL_X, GLOBAL_Y)))
        # A move during reconnect loading starts a fresh location, so its
        # lenter must not reuse the previous body's AP ceiling or snapshot.
        self.resume_loading = False
        # An lcall makes the client drop its current Location (Master.lcall
        # builds a new LocGen), so whoever shared the old room is told now,
        # before the new one is even loading.
        if self.combat.interception is not None:
            self.combat.interception.cancel()
        self.leave_room()
        was_online = ONLINE.by_char.get(self.char_id) is self
        ONLINE.add(self)
        if not was_online:
            broadcast_online_count()
        # A party member back on a socket: the others hear "в сети" and
        # this client gets the roster. A no-op on every later lcall.
        if not self.closed:
            PARTIES.online(self)
        # The same for a clan: the client's own fellow, a member's standings,
        # "online" to the roster holders. Also once a session.
        if not self.closed:
            CLANS.online(self)
        if self.enforce_event_entry():
            return
        # Check the linked range once per selected character, not per move/map.
        if not self.closed and self.training_resume_char != self.char_id:
            # One attempt per selected character/session, including a failed
            # restore. Ordinary location changes must not retry a broken save.
            self.training_resume_char = self.char_id
            if (not getattr(self, "eden_sentence", None) and training_ground.resume(self)) or self.closed:
                return
        # ie != 1 means the client must confirm with lenter;accept=1 once it
        # has finished loading the location's XML and artwork. ws is the
        # room's actual war state, not the file's war flag: the flag only
        # says fighting is possible here, and a client told ws=1 spends
        # action points on every step from the moment it arrives. g_id is
        # the map cell, packed; beyond the map's edge it also says "no way
        # to the map from here" (travel.geo_id), and so does it for an
        # interior left only by its own ways (travel.no_map).
        self.keep_lent()
        # Things that exist in certain places only (data/schedule.json
        # keep_in: the prison's armbands) stay there.
        events.take_back(self, reason=reason, source_loc=source_loc)
        self.send("lcall", id=self.loc.id,
                  ws=int(ROOMS.get(self.room_key()).ws),
                  ie=0, g_id=travel.geo_id(self.loc, self.gx, self.gy),
                  **mail.location_fields(self))
        if self.closed and self.linger is not None:
            self.linger.entered(reason=reason)
            if self.linger is not None:
                self.cmd_lenter({})

    def keep_lent(self):
        """Take back what a quest lent to be used in certain places only
        (quests.json stay_in: the quarry's pick, a lesson's training gun)
        when the character arrives anywhere else, whichever way -- the way
        out handed in, a death sent home, a login put back elsewhere --
        as a drop takes it (cmd_q_ca, Inventory.reclaim_pieces). The quest
        stays in the journal. Before the lcall, while the client still has
        the bag and the hands it takes the things out of. Rounds or medicine
        lent (quests.lends_consumables) that all come back were not used,
        and the day's loan is struck as a drop strikes it (Store.forget_lent):
        the drop that follows finds nothing left to take back, and would
        otherwise keep a lesson carried out of its range, never fired, closed
        for the day."""
        if not self.char_id or self.loc is None:
            return
        taken = 0
        for row in STORE.quests(self.char_id):
            # Neither travel ticket lends an item or costs money. Retire
            # stale tickets only after the final reward and a safe return.
            if (row["type"] in (473, 474) and self.loc.id not in (192, 193)
                    and STORE.quest_done(self.char_id, 475)):
                STORE.drop_quest(row["q_id"], self.char_id)
                continue
            quest = quests.get(row["type"])
            if quest is None or not quest.stay_in or self.loc.id in quest.stay_in:
                continue
            short = False
            for obj, num in quest.start_obj:
                if obj in quest.lent:
                    back = self.inv.reclaim_pieces(obj, num)
                    taken += back
                    if back < num and items.root_of(obj) in (items.AMMO, items.HEAL):
                        short = True
            # Short -- some used up, or all taken back by an earlier arrival
            # (which struck the loan then if it was whole) -- the loan stands.
            if quests.lends_consumables(quest) and not short:
                STORE.forget_lent(self.char_id, quest.type)
        if taken:
            log.info("  ..    %d lent pieces stay behind: %s is not where they are used",
                     taken, self.loc.file)
            self.inv.refresh_gear()

    def safe_bunker_origin(self, origin):
        """Use the original settlement when the oasis has lost its exit NPC."""
        loc, pos, gx, gy = origin
        if loc != ny27_arena.OASIS:
            return origin
        if world.path_for(loc) is not None:
            oasis = ROOMS.get(self.clearing_key())
            if any(npc.type_id == ny27_quests.SNEGUROCHKA for npc in oasis.npcs.values()):
                return origin
        city = world.settlements().get((round(gx), round(gy)))
        if city and city != loc and city not in ny27_arena.PRIVATE_LOCATIONS and world.path_for(city) is not None:
            return city, None, gx, gy
        return START_LOC, None, GLOBAL_X, GLOBAL_Y

    def save_place(self):
        """Write down where the character stands, as close() does at the end:
        on every arrival, in a location (lenter) or on the map. close() is
        not reached when the process is killed -- serve_local.ps1 stops it
        with Stop-Process -Force, a crash does the same -- and a login then
        put the player back wherever the last logout left him, a mine's
        tier or a town away (the owner, 2026-10-09). Now it puts him in the
        location he last entered at worst; the cell within it and a walk on
        the map are still close()'s."""
        if self.char_id and self.loc is not None:
            loc_id, pos, gx, gy = self.loc.id, self.pos, self.gx, self.gy
            if loc_id in ny27_arena.PRIVATE_LOCATIONS and self.ny_origin:
                loc_id, pos, gx, gy = self.ny_origin
                if self.loc.id in ny27_arena.BUNKER_IDS:
                    loc_id, pos, gx, gy = self.safe_bunker_origin(self.ny_origin)
            elif loc_id in ny27_arena.BUNKER_IDS:
                # A partial transfer must not overwrite the last safe position.
                return
            if getattr(self, 'eden_sentence', None) and self.on_map:
                gx, gy = eden_map.clamp(*self.current_pos(), self.loc.id)
                loc_id, pos = eden_map.location_at(gx, gy), None
            STORE.save_position(self.char_id, loc_id, pos, gx, gy, self.on_map)

    def rejoin_bunker(self):
        instance = ny27_bunker.return_room(self)
        if not instance or not ny27_runtime.ready(self) or not ny27_runtime.at_bunker_return(self):
            return
        self.ny_origin = (self.loc.id, self.live_cell(), self.gx, self.gy)
        self.ny_key = instance.ny_fight.key
        self.bunker_returning = True
        self.go_to(instance.loc.id)

    def in_mansion(self):
        return (not self.on_map and getattr(self.loc, 'id', None) in ny27_runtime.mansion.FLOORS
                and bool(getattr(self, 'ny_origin', None)) and self.ny_origin[0] in (ny27_arena.OASIS, ny27_quests.MANSION_TOWN))

    def return_from_bunker(self, *, reason='travel'):
        """Use the participant's own route, even after the party or instance disappears."""
        if self.on_map or self.loc.id not in ny27_arena.BUNKER_IDS:
            return
        self.bunker_returning = False
        old_band = self.clearing_key()
        self.return_from_ny_fight(reason=reason)
        band = ny27_bunker.band(self.skill_level())
        if band and (ny27_arena.OASIS, band[2]) != old_band and self.loc.id == ny27_arena.OASIS:
            self.answer(f'В следующий раз Дед Мороз отправит тебя на поляну для бойцов {band[0]}–{band[1]} уровней.')

    def return_from_ny_fight(self, *, reason='travel'):
        origin = self.ny_origin
        if origin and origin[0] in (ny27_arena.OASIS, ny27_quests.MANSION_TOWN):
            loc, pos, self.gx, self.gy = self.safe_bunker_origin(origin)
        else:
            loc, pos = travel.destination(self.gx, self.gy), None
            if loc is None or loc in ny27_arena.PRIVATE_LOCATIONS:
                loc, self.gx, self.gy = START_LOC, GLOBAL_X, GLOBAL_Y
        self.ny_origin = self.ny_key = None
        self._accepted_place = None
        self.cancel_travel()
        self.go_to(loc, reason=reason, pos=pos)

    def expire_bunker(self, key):
        if (self.ny_key != key or self.on_map or self.loc.id not in ny27_arena.BUNKER_IDS
                or (self.closed and self.linger is None)):
            return
        timer = getattr(self, '_bunker_timer', None)
        if timer is not None:
            timer.cancel()
            self._bunker_timer = None
        now = time.time()
        ny = ny27_runtime.ny
        if now < ny.CLOSE:
            deadline = ny.BUNKER_LAST_ENTRY if now < ny.BUNKER_LAST_ENTRY else ny.CLOSE
            self._bunker_timer = asyncio.get_running_loop().call_later(
                max(.01, deadline - now), self.expire_bunker, key)
            if (now >= ny.BUNKER_LAST_ENTRY and not self.closed and not self.resume_loading
                    and self.room is not None and self in self.room.players
                    and not getattr(self, '_bunker_warned', False)):
                self._bunker_warned = True
                self.answer(ny27_bunker.CLOSING_NOTICE)
            return
        if self.closed:
            self.expire_linger()
            return
        self.return_from_bunker()

    def cmd_lenter(self, p):
        """Answer the client's "I have loaded, let me in".

        No cmdAck on success: Master.lenter cancels the handler it registered
        for one as soon as the lenter frame lands, so the acknowledgement is
        the failure path only.
        """
        self._quest_status_snapshot = None
        if not self.on_map and getattr(self.loc, 'id', None) in ny27_arena.BUNKER_IDS:
            instance = ROOMS.rooms.get(self.ny_key)
            if (not instance or instance.loc.id != self.loc.id
                    or (time.time() >= ny27_runtime.ny.BUNKER_LAST_ENTRY
                        and getattr(self, '_bunker_admitted', None) is not instance)
                    or (getattr(self, '_bunker_deadline', None) is not None
                        and (asyncio.get_running_loop().time() >= self._bunker_deadline
                             or not ny27_bunker.can_resume(self, ROOMS)))
                    or (getattr(self, 'bunker_returning', False)
                        and ny27_bunker.return_room(self) is not instance)
                    or time.time() >= ny27_runtime.ny.CLOSE):
                self.return_from_bunker()
                return
        elif (not self.on_map and getattr(self.loc, 'id', None) in ny27_arena.PRIVATE_LOCATIONS
              and self.ny_key not in ROOMS.rooms and self.ny_origin):
            loc, pos, self.gx, self.gy = self.ny_origin
            self.ny_origin = self.ny_key = None
            self.go_to(loc, pos=pos)
            return
        if not self.on_map and self.enforce_event_entry():
            return
        if self.on_map and getattr(self, 'eden_sentence', None):
            self.send('cmdAck', res=RES_NO_WAY)
            return
        if not self.char_id:
            # Not a player: nothing to put in a room. The refusal is the one
            # case where lenter is acknowledged (see above).
            self.send("cmdAck", res=1)
            return
        if (not self.resume_loading and self.room is not None
                and self in self.room.players):
            # A repeated load acknowledgement does not enter a second time.
            # No lenter frame: the client's already accepted LocGen is gone.
            self.combat.resend_room(resumed=True)
            return
        # aspd is the action-point gain per 600ms tick, amax the ceiling:
        # APManager.setAP takes both from here and nowhere else. The ceiling
        # is the card's ОД, gear included (Character.ap_ceiling), where
        # rp_info's ap_max goes without it for the card to add. The fight
        # keeps the bar in sync through c_ap when equipment/skills change;
        # entered() below fills the initial pool to it.
        if not self.resume_loading:
            destination = ROOMS.get(self.room_key())
            # Quest-controlled inhabitants must exist before a safe entry
            # cell is chosen and its authoritative lenter position is sent.
            transmutation.prepare_visit(self, STORE, destination)
            combat.room_combat(destination, STORE).keep_hours()
            pending = getattr(self, '_global_entry', None)
            if pending and pending[:3] == (self.loc.id, self.gx, self.gy):
                # Loading artwork can take seconds. Recheck both the entry
                # and its escape route against actors that arrived meanwhile.
                try:
                    self.pos = location_entry.choose(self.loc, *pending[3:],
                        occupied=self.entry_occupancy(destination),
                        near_exits=location_entry.has_combat_mobs(destination))
                except location_entry.NoSafeEntry:
                    # lcall has already replaced the client's old location.
                    # Refuse lenter, then let handle() close without saving
                    # an unaccepted spawn; reconnect uses the last safe place.
                    self.send('cmdAck', res=RES_NO_WAY)
                    raise
            else:
                allowed = None
                if self.char_id in getattr(destination, 'patrol_interceptions', ()):
                    import patrol_geometry
                    allowed = patrol_geometry.area(self.loc).open_cells
                self.pos = movement.get(destination).free_cell(self.pos, exclude=self, allowed=allowed)
            self._global_entry = None
        amax = (self.combat.ap_max if self.resume_loading
                else self.character().ap_ceiling)
        self.combat.amax_sent = amax
        self.send("lenter", pos=self.pos, aspd=progression.AP_REGEN, amax=amax)
        # How many quests may still be handed in today. Only QuestInspector
        # reads it, and that singleton exists from the first Entity built
        # (Entity.as:37), long before the location opens, so it lands.
        self.send("q_sys", daily_available=self.daily_available())
        if self.resume_loading and self.room is not None:
            self.resume_loading = False
            self.room.snapshot_for(self)
            self.combat.resend_room(resumed=True)
        else:
            self.enter_room()
            if self.on_map:
                return
        if (getattr(self, 'bunker_returning', False) and self.room is not None
                and self.room.loc.id in ny27_arena.BUNKER_IDS and self in self.room.players):
            if not hasattr(self.room, 'bunker_returned'):
                self.room.bunker_returned = set()
            self.room.bunker_returned.add(self.char_id)
            self.room.ny_fight.fallen_members.discard(self.char_id)
            getattr(ROOMS, 'bunker_fallen', {}).pop(self.char_id, None)
            self.bunker_returning = False
            self.bunker_death = None
        self.save_place()
        # A member's client asks for its roster now that it stands in a
        # location; one that has stopped listening is told to reload.
        CLANS.entered(self)
        if getattr(self, 'training_return', False):
            self.training_return = False
            self.combat.ap = min(getattr(self, 'training_return_ap', self.combat.ap), self.combat.ap_max)
            self.combat.c_ap()
            training_ground.returned(self)
            self.push_stats()
            self.send_player_info()
            self.push_vitals()
        # What the login took off for the level, now that there is a chat
        # to read it in (Inventory.over_level_to_bag); once.
        for line in self.inv.taken_off_lines():
            self.say(line)
        self._accepted_place = (self.loc.id, self.pos, self.gx, self.gy, self.on_map)
        # Flash may still remember the unavailable status sent just after
        # entering the instance. Refresh on return, including resurrection.
        if (not self.on_map and self.loc.id == ny27_quests.MANSION_TOWN
                and STORE.has_quest(self.char_id, ny27_quests.DAILY_TURN)):
            self.send_quest_status(ny27_quests.MANSION_ENTRY)
        if getattr(self, 'bunker_death', None) and not self.on_map and self.loc.id == ny27_arena.OASIS:
            ny27_bunker.fallen_connection(self, loaded=True)
            if ny27_bunker.return_room(self):
                bunker_service.notify(self, 'Отряд ещё в бою. У двери выбери «Вернуться к отряду».')
        if not self.on_map and self.loc.id in ny27_arena.BUNKER_IDS:
            self.cancel_bunker_load_timer()
            self._bunker_deadline = None
            self.expire_bunker(self.ny_key)

    def clearing_key(self):
        return NY.clearing_visits.get(self.char_id) or ny27_bunker.clearing_key(self.skill_level())

    def room_key(self):
        """Which room this location is, for us: see travel.room_key -- or the
        room of the pack that waylaid the player here (encounters.py)."""
        if self.loc.id in ny27_arena.PRIVATE_LOCATIONS and self.ny_key in ROOMS.rooms:
            return self.ny_key
        if self.loc.id == ny27_arena.OASIS:
            return self.clearing_key()
        if eden.inside(self.loc):
            return travel.room_key(self.loc, self.gx, self.gy)
        return (transmutation.room_key(self) or ENCOUNTERS.room_key(self)
                or travel.room_key(self.loc, self.gx, self.gy))

    def enter_room(self):
        """Join the location as a room: its inhabitants and other players
        come to us, and we are announced to them. The spawn points and their
        type ids come straight out of the location file; only behaviour was
        stripped. See rooms.Room.snapshot_for for the frame order."""
        self.room = ROOMS.get(self.room_key())
        transmutation.prepare_visit(self, STORE)
        # Bosses keep the clock, not the room's company: one whose hour came
        # or went while nobody stood here arrives or leaves now, before the
        # snapshot shows the newcomer who is in (combat.RoomCombat.keep_hours).
        self.combat.rc.keep_hours()
        if self.enforce_event_entry():
            return
        self.room.enter(self)
        if not hasattr(self, 'ny_icon'):
            self.ny_icon = ny27_rewards.style(STORE, self.char_id)
        if self.ny_icon:
            ny27_rewards.publish_style(self)
        for peer in self.room.players:
            if peer is not self and getattr(peer, 'ny_icon', ''):
                self.send('lch', ny_actor=peer.pid, ny_style=Str(peer.ny_icon))
        self._boss_offline_anchor = None
        self.combat.entered()
        # PlayerRegister keeps existing player entities between visits and
        # only reloads their gear. Refresh cached bars after the placements,
        # including a PvP opponent who has just returned from resurrection.
        self.room.broadcast(("usrUp", rooms.player_health(self)), exclude=self)

    def cmd_chWorld(self, p):
        """One command, both directions: the button is a toggle.

        GlobalMapInterface.toLocation and LocationInterface both call
        changeWorld with no argument, so which way the player goes is decided
        here, from where they currently are. The one variant is to=1, the
        exit window's "other location" button (Location.exitLoc): from an
        exit cell that goes to whatever lies beyond it, never to the map.
        """
        # The exit timer still running -- too soon after a hit given or
        # taken: res=39 instead, and nothing moves -- checked before any
        # door, or a fight could be walked out of. Run out, the way is open,
        # whatever is still after the player (combat.Fighter.in_combat).
        sentence = getattr(self, 'eden_sentence', None)
        if not self.on_map and (self.loc.id in ny27_arena.BUNKER_IDS or self.in_mansion()):
            if self.room is None or self.combat.dead:
                self.send("cmdAck", res=RES_NO_WAY)
                return
            fight = getattr(self.room, 'ny_fight', None)
            if not getattr(fight, 'done', False) and self.combat.refuse_leave():
                return
            through_exit = int(p.get('to', 0) or 0) == 1
            if (through_exit and self.loc.id in ny27_arena.BUNKER_IDS
                    and travel.side_at(self.loc, self.live_cell()) != 'a'):
                self.send('cmdAck', res=RES_NO_WAY)
                return
            mansion_door = self.in_mansion() and through_exit
            if mansion_door and getattr(fight, 'upstairs', False):
                # A delayed repeat of the downstairs request cannot evict the player.
                if travel.side_at(self.loc, self.live_cell()) != 'b':
                    self.send('cmdAck', res=RES_NO_WAY)
                    return
            elif mansion_door:
                now = time.time()
                error = ny27_runtime.mansion.stairs_error(self, fight, now)
                if error or not ny27_runtime.ready(self):
                    self.send('cmdAck', res=RES_NO_WAY)
                    self.answer(error or 'Заверши бой и торговлю перед переходом.')
                    return
                self.send('cmdAck', res=0)
                self.answer(NY.launch('santas', [self], now))
                return
            self.send("cmdAck", res=0)
            if self.in_mansion():
                self.return_from_ny_fight()
            else:
                ny27_bunker.remember_return(self.room, self)
                self.return_from_bunker()
            return
        through_exit = not self.on_map and int(p.get("to", 0) or 0) == 1
        if self.combat.refuse_leave():
            return
        # pos is the accepted walking destination, not necessarily reached.
        # The gate and map projection must use the same completed hex.
        cell = self.live_cell() if not self.on_map else None
        if through_exit:
            self.leave_through_exit(cell)
            return
        if (not self.on_map and self.combat.duels
                and travel.side_at(self.loc, cell) is None):
            # Both the map button and the exit window send plain chWorld.
            # A PvP pause opens only the exit window: require its cell even
            # if a stale or modified client asks from the middle of the room.
            self.send("cmdAck", res=RES_NO_WAY)
            return
        if not self.on_map and travel.no_map(self.loc.id) and not sentence:
            # An interior left only by its own ways (travel.no_map): the
            # client greys both map buttons out there (travel.geo_id) -- but
            # its LocationInterface.init lights the top one again, and its
            # hotkey does not look (widescreen.py wraps both) -- and anything
            # still asking is told no, staying in the location
            # (Master.changeWorldAck). 7, «Невозможно перейти в локацию.»:
            # the 4 it was printed «Аккаунт уже используется» (the owner,
            # 2026-10-09, in the Вади-Хальфа mine).
            self.send("cmdAck", res=RES_NO_WAY)
            return
        if self.on_map:
            self.enter_cell(acknowledge=True)
        else:
            gx, gy = travel.clamp(self.gx, self.gy)
            if sentence:
                gx, gy = eden_map.cell_of(self.loc.id) or eden_map.CENTER_CELL
            if sentence or (travel.in_map(self.gx, self.gy)
                            and ENCOUNTERS.room_key(self) is None):
                try:
                    gx, gy = location_entry.map_position(
                        self.loc, cell, gx, gy)
                except location_entry.NoSafeEntry:
                    self.send('cmdAck', res=RES_NO_WAY)
                    return
                gx, gy = (eden_map.clamp(gx, gy, self.loc.id) if sentence
                          else travel.clamp(gx, gy))
            self.send("cmdAck", res=0)
            # Leaving puts the player back on the cell the location stands
            # on -- or the nearest one the map has, from a location beyond
            # its edge: the client disables both map buttons there, but
            # the change-world hotkey (LocationInterface.toGlobal) does
            # not look, and a figure past the last tile would be lost.
            self.on_map = True
            self.cancel_travel()
            self.leave_room()
            self.gx, self.gy = gx, gy
            self.send("gmap", x=self.gx, y=self.gy, v_rad=VIEW_RADIUS)
            self.send_marks()
            # Only after gmap: newUser is an offset from the client's own
            # figure, which Master.gmap has just created.
            GMAP.enter(self)
            self.save_place()

    def leave_through_exit(self, cell):
        """chWorld;to=1: out through the exit the player is standing on.

        The client sends nothing about which exit that is (world.md §5), so
        travel reads the side off the cell. A side leads to the neighbouring
        map cell, arriving at the opposite edge; a door to the interior the
        table knows, or nowhere. Master.changeWorldAck treats any non-zero
        res but 39 as a silent return to the previous state, so the reason
        for a refusal goes to chat behind the acknowledgement.
        """
        if (self.loc.id, cell) == travel.AMAZON_UNUSED_EXIT:
            # Old Flash clients can still request the removed exit. Code 4
            # would display the unrelated "account already in use" alert.
            self.send("cmdAck", res=RES_NO_WAY)
            return
        side = travel.side_at(self.loc, cell)
        try:
            dest = travel.plan_exit(self.loc, cell,
                                    round(self.gx), round(self.gy))
        except travel.Refused as why:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.say(str(why))
            return
        # Ack first, lcall second: changeWorldAck must run while the client
        # is still in CW_STATE, before Master.lcall starts the loader.
        self.send("cmdAck", res=0)
        self.cancel_travel()
        self.gx, self.gy = dest.gx, dest.gy
        combat.remember_exit_cell(self)
        self.loc = world.location(dest.loc_id)
        self.pos = dest.pos
        log.info("  ..    exit %s -> %s (%s) at %d, cell %d,%d", side,
                 self.loc.title, self.loc.file, self.pos, self.gx, self.gy)
        self.enter_location()

    def go_home(self, *, reason='travel'):
        """Send the character home: an lcall into the location registered
        with on_conv;op=0, standing on its map cell -- the start it woke in
        until one is (cmd_newPers), the old start for a character made
        before that with none.

        For the combat side to call from resurrect. Resurrector.resurrectAck
        closes the window and returns the client to LOCAL_STATE on
        cmdAck;res=0, and this lcall is what then moves the body; HP and
        the dead flag are the caller's, this only travels. Works from the
        map too, under the ordinary "Переход в локацию": Master.lcall in
        GLOBAL_STATE is read as an interception ("На Вас напали") only with
        no chWorld since the last lenter, and the one that took the player
        to the map counts (Master.playerIntercepted).
        """
        if reason == prison_armbands.DEATH_RESPAWN and self.in_mansion():
            self.return_from_ny_fight(reason=reason)
            return
        if (reason == prison_armbands.DEATH_RESPAWN and not self.on_map
                and getattr(self.loc, 'id', None) in ny27_arena.BUNKER_IDS):
            self.return_from_bunker(reason=reason)
            return
        if (reason == prison_armbands.DEATH_RESPAWN and not self.on_map
                and getattr(self.loc, 'id', None) == ny27_arena.OASIS
                and getattr(self, 'bunker_death', None) and self.bunker_death()):
            self._accepted_place = None
            self.go_to(ny27_arena.OASIS, pos=self.pos, reason=reason)
            return
        row = (travel.repair_nubian_home(
            STORE, self.char_id, (START_LOC, GLOBAL_X, GLOBAL_Y), self.skill_level())
            if self.char_id else None)
        loc_id, gx, gy = travel.home(row, (START_LOC, GLOBAL_X, GLOBAL_Y))
        # A failed resurrection arrival must not put the revived character
        # back at the previous life's combat checkpoint.
        self._accepted_place = None
        self.on_map = False
        self.cancel_travel()
        GMAP.leave(self)
        self.gx, self.gy = gx, gy
        self.go_to(loc_id, reason=reason)
        log.info("  ..    %s goes home to %s (%s) at %d,%d",
                 self.nick, self.loc.title, self.loc.file, gx, gy)

    # --- map marks ---------------------------------------------------------
    # Bookmarks on the global map. Master.gmap builds a fresh GlobalMap every
    # time, and its markList only comes into being in GlobalMap.marks(), so
    # every gmap is followed by the whole list: dxdy as pairs of whole cells
    # relative to the player, title and info in parallel. Without the frame
    # addMark pushes into undefined and the panel is dead until relogin.
    # The position in that list is the id the client later edits and
    # removes by (GlobalMap.editMark, removeMark), so the store keeps the
    # same order and renumbers on removal as Array.splice does.

    def send_marks(self):
        rows = ny27_quests.navigator_marks(STORE, self.char_id) if self.char_id else []
        self.send("marks", **travel.marks_frame(rows, self.gx, self.gy))

    def cmd_insMark(self, p):
        """GlobalMap.addMark: appends its own copy on cmdAck;res=0 alone, so
        the answer decides both lists at once."""
        if not self.char_id:
            self.send("cmdAck", res=RES_NO_SUCH)
            return
        if len(STORE.marks(self.char_id)) >= travel.MARKS_MAX:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        x, y = travel.mark_cell(*self.current_pos(),
                                dx=int(p.get("dx", 0) or 0),
                                dy=int(p.get("dy", 0) or 0))
        STORE.insert_mark(self.char_id, x, y,
                          str(p.get("title") or ""), str(p.get("info") or ""))
        self.send("cmdAck", res=0)

    def cmd_updMark(self, p):
        """No acknowledgement: GlobalMap.editMark sends and applies at once,
        registering no handler, so an answer would be consumed by whatever
        the player does next."""
        if self.char_id:
            STORE.update_mark(self.char_id, int(p.get("id", -1)),
                              str(p.get("title") or ""),
                              str(p.get("info") or ""))

    def cmd_rmMark(self, p):
        """id is the index into the client's array; it splices on res=0."""
        ok = self.char_id and STORE.remove_mark(self.char_id,
                                                int(p.get("id", -1)))
        self.send("cmdAck", res=0 if ok else RES_NO_SUCH)

    def enter_cell(self, *, acknowledge=False, oriented=True):
        """Walk into whatever occupies the cell under the player.

        Combat locations use free inward neighbours of actual exits; peaceful
        rooms keep their declared entries. Keep the player on the map if all
        such entries are occupied; never fall
        back to a wall or an enclosed yard. Interceptions use their own pair
        of positions and deliberately retain the ordinary entry policy.
        """
        x, y = self.current_pos()
        if getattr(self, 'eden_sentence', None):
            x, y = eden_map.clamp(x, y, self.loc.id)
        gx, gy = math.floor(x), math.floor(y)
        destination = ny27_quests.map_destination(gx, gy) if oriented else world.location_at(gx, gy)
        import boundary_world
        installed = boundary_world.cell_row(gx, gy)
        if boundary_world.manifest() and (boundary_world.blocked(gx, gy) or installed and not installed.get('global_entry', True)):
            if acknowledge:
                self.send('cmdAck', res=RES_NO_WAY)
            self.say('В эту клетку нельзя войти с глобальной карты.')
            return False
        # A successful chWorld starts the client's scene switch. Decline a
        # closed camp while the current map and its fractional position are
        # still live, instead of acknowledging success and sending gmap again.
        # Keep enforce_event_entry for late changes and all other entry routes.
        if acknowledge and oriented and self.on_map and self.char_id:
            import event_access
            camp = event_access.camps().get(destination)
            if camp is not None and camp.max_level is not None:
                denied = event_access.denied(STORE, destination, self.skill_level(),
                                             char_id=self.char_id, rooms=ROOMS)
                if denied is not None:
                    self.send('cmdAck', res=RES_NO_WAY)
                    self.answer(event_access.message(denied))
                    return False
        loc = world.location(destination)
        pending = None
        if oriented and not (not getattr(self, 'eden_sentence', None) and eden.inside(destination)):
            room = ROOMS.get(travel.room_key(loc, gx, gy))
            combat.room_combat(room, STORE).keep_hours()
            try:
                pos = location_entry.choose(loc, x, y,
                    occupied=self.entry_occupancy(room),
                    near_exits=location_entry.has_combat_mobs(room))
            except location_entry.NoSafeEntry:
                if acknowledge:
                    self.send('cmdAck', res=RES_NO_WAY)
                self.say('Нет свободного безопасного входа в локацию. Попробуйте позже.')
                return False
            pending = (loc.id, gx, gy, x, y)
        else:
            pos = loc.entry_cell()
        if acknowledge:
            self.send('cmdAck', res=0)
        self.cancel_travel()
        # The cell under a position is its floor on the client
        # (DisplayGlobalMap.as:207): the icon sits at the square's corner.
        self.gx, self.gy = gx, gy
        self.on_map = False
        GMAP.leave(self)
        if not getattr(self, 'eden_sentence', None) and eden.inside(destination):
            self.go_home()
            return True
        if not oriented:
            self.go_to(destination)
            return True
        self.loc, self.pos = loc, pos
        self.enter_location(global_entry=pending)
        return True

    def entry_occupancy(self, room):
        """Disconnected arrivals cannot overlap even peaceful players/loaders."""
        occupied = movement.get(room).occupied(exclude=None if self.closed else self)
        if self.closed:
            occupied.update(s.pos for s in ONLINE if s is not self
                            and not s.on_map and s.room_key() == room.key)
        return occupied

    def go_to(self, loc_id, *, reason='travel', pos=None):
        """Open a location; only the resurrection handler names death_respawn."""
        if loc_id in ny27_arena.BUNKER_IDS:
            instance = ROOMS.rooms.get(self.ny_key)
            now = time.time()
            returning = (getattr(self, 'bunker_returning', False)
                         and instance is not None and ny27_bunker.return_room(self) is instance)
            if (not instance or instance.loc.id != loc_id
                    or not (returning or ny27_bunker.entry_open(now))):
                self.ny_origin = self.ny_key = None
                self.bunker_returning = False
                self.answer('Вход в бункер закрыт.')
                return
        if prison_armbands.prison_of(loc_id):
            why = prison_armbands.entry_error(loc_id, self.skill_level(), self.loc.id)
            if why:
                self.say(why)
                return
        combat.remember_exit_cell(self)
        if loc_id in ny27_arena.BUNKER_IDS and self.loc.id == ny27_arena.OASIS:
            NY.clearing_visits[self.char_id] = self.room.key
        self.loc = world.location(loc_id)
        self.pos = self.loc.entry_cell() if pos is None else pos
        self.enter_location(reason=reason)
        if loc_id in ny27_arena.BUNKER_IDS and self.loc.id == loc_id and self.ny_key is not None:
            # A transfer approved before cutoff may finish loading afterwards.
            self._bunker_admitted = instance
            self.expire_bunker(self.ny_key)

    def meet(self, loc_id, pos, gx, gy):
        """Waylaid on the map (encounters.py): the figure stops where it is,
        and the location of the cell opens unasked. The loader still reads
        «Переход в локацию» (Master.playerIntercepted counts the chWorld that
        brought him to the map); the pack, at war with him the moment he is
        in, says the rest (combat.RoomCombat.player_entered)."""
        x, y = self.current_pos()
        self.cancel_travel()
        self.arrive(x, y)
        GMAP.leave(self)
        self.on_map = False
        self.gx, self.gy = gx, gy
        self.loc = world.location(loc_id)
        self.pos = pos
        self.enter_location()

    # --- chat, and travel by name ----------------------------------------
    def say(self, text, group=0):
        """A line the server says by itself: a refusal's reason, what fell
        on death, how a barter ended. Off the chat unless SERVER_CHAT is on;
        either way it is in the log, with who it was for.

        Every module with something to tell the player calls this, so this
        is the one place that decides; an answer to what the player typed
        goes through answer() instead and is never held back.
        """
        if not SERVER_CHAT:
            log.info("  ..    not said to %s: %s", self.nick, text)
            return
        self.answer(text, group)

    def answer(self, text, group=0):
        """A line from the server, answered into the channel it was asked in.

        Not the event channel, tempting as it is. Chat.userMsg drops a message
        for a channel that is neither open nor switched on -- the event, help,
        world and trade channels each hang off a UserSettings flag -- and
        drops it silently, with no error anywhere. The channel the player just
        typed into is open by definition, and that is where they are looking.
        """
        self.send("userMsg", entry=Str(text), group=group,
                  nick=Str("Сервер"), **{"from": 0})

    def local_ny_commands(self):
        return ((NY_TEST_COMMANDS or CHEATS)
                and device_guard._is_loopback(self.peer_ip)
                and device_guard._is_loopback(self.effective_ip)
                and not getattr(self, 'via_gateway', False))

    def cmd_userMsg(self, p):
        """Chat, and the one way into locations the map cannot reach.

        /goto is ours, not the game's. The client parses nothing: whatever is
        typed goes to the server verbatim as userMsg, so there is no original
        command set to collide with and none was recovered.

        It exists because most of the 1381 location files are interiors.
        Players used to be sent through them from an outzone, but an outzone
        says only that leaving is possible here, never where to: the
        destination lived in the serverdata node, and that is the one node
        stripped from every shipped file. Until that graph is rebuilt by other
        means, this is how the rest of the world is reached.
        """
        raw = p.get("entry") or ""
        text = raw.strip()
        group = int(p.get("group", 0) or 0)
        # A private message carries to=@Nick@ and no group at all
        # (ChatPan.sendMessage): addressed by name, the id never travels.
        if "group" not in p and p.get("to"):
            self.whisper(p["to"], raw)
            return
        if text.startswith("/home") and not self.char_id:
            self.send("cmdAck", res=inventory.RES_REFUSED)
            return
        if eden.confined(self) and group not in (0, 2):
            self.send("cmdAck", res=inventory.RES_REFUSED)
            self.answer("На плантации Эдем доступны только чат локации и клановый чат.")
            return
        self.send("cmdAck", res=0)
        if text.casefold().split(None, 1)[:1] == ['/нг']:
            if not self.local_ny_commands():
                return
            args = text.casefold().split()[1:]
            with ny27_rewards.item_updates(self, STORE, (ny27_runtime.ny.SNOWFLAKE, ny27_runtime.ny.STOLEN_GIFT)):
                reply = NY.command(self, args)
                self.answer(reply if reply is not None else ny27_rewards.command(self, STORE, args))
            return
        # /goto, /give and /money make money, items and distance out of
        # nothing for whoever types them, which stopped being acceptable the
        # moment anyone else could log in. They are the admin panel's now,
        # and reach the game through admin_actions.
        #
        # They stay here behind a switch that is off everywhere but a test
        # run, because the suites use them to set a scene -- put the player
        # in the dump, give them the item that drops on death, take their
        # money away to check the refusal. Driving all of that through the
        # queue would test the queue instead of what the suite is about.
        # LAVA_CHEATS is set by no script that serves anybody: not run.sh,
        # not the compose file, not the deployment.
        if CHEATS and text.split(" ")[0] in ("/goto", "/give", "/money",
                                             "/skill", "/spec", "/base-respawn", "/boss-now",
                                             "/base-now", "/boss-spawn", "/test-bot", "/test-bot-stop", "/test-time-reset",
                                             "/test-allies", "/test-allies-stop", "/lab-respawn", "/box-now", "/test-contact",
                                             "/test-skirmish", "/test-skirmish-stop", "/test-load", "/test-load-stop"):
            args = text.split()[1:]
            try:
                if text.split()[0] in ('/test-load', '/test-load-stop'):
                    stop = text.split()[0] == '/test-load-stop'
                    out = (f'Используйте /test-load [пары 1–{TEST_SKIRMISH_PAIRS}] [минуты 1–30] или /test-load-stop.'
                           if len(args) > 2 or stop and args else self.admin_test_skirmish(
                               int(args[0]) if args else 5, int(args[1]) if len(args) == 2 else 20,
                               stop=stop, endurance=True))
                elif text.split()[0] in ('/test-skirmish', '/test-skirmish-stop'):
                    stop = text.split()[0] == '/test-skirmish-stop'
                    out = (f'Используйте /test-skirmish [пары 1–{TEST_SKIRMISH_PAIRS}] [минуты 1–30] [мин. уровень] [макс. уровень] или /test-skirmish-stop.'
                           if len(args) > 4 or stop and args else self.admin_test_skirmish(
                               int(args[0]) if args else 5, int(args[1]) if len(args) >= 2 else 10, stop=stop,
                               min_level=int(args[2]) if len(args) >= 3 else None,
                               max_level=int(args[3]) if len(args) >= 4 else None))
                elif text.split()[0] in ('/test-allies', '/test-allies-stop'):
                    count = int(args[0]) if len(args) == 1 else 4
                    out = ('Используйте /test-allies [1–9] или /test-allies-stop.' if len(args) > 1
                           or (text.split()[0] == '/test-allies-stop' and args) else
                           self.admin_test_allies(count, stop=text.split()[0] == '/test-allies-stop'))
                elif text.split()[0] in ('/boss-now', '/base-now', '/boss-spawn', '/test-bot', '/test-bot-stop', '/test-time-reset'):
                    command = text.split()[0]
                    if args:
                        out = 'Используйте %s без аргументов.' % command
                    elif command in ('/boss-now', '/base-now', '/boss-spawn'):
                        base = command == '/base-now' or (command == '/boss-spawn'
                                                       and holdings.base_for(self.loc.id) is not None)
                        out = self.admin_boss_now(base=base)
                    elif command == '/test-time-reset':
                        out = self.admin_test_clock(bosses._offset()) or (
                            'Тестовые часы возвращены к исходной настройке сервера.')
                    else:
                        out = self.admin_test_bot(stop=command == '/test-bot-stop')
                elif text.split()[0] == '/box-now':
                    out = ('Используйте /box-now или /box-now prepare.'
                           if args and args != ['prepare']
                           else self.admin_warehouse_reward(prepare=bool(args)))
                elif text.split()[0] == '/lab-respawn':
                    out = ('Используйте /lab-respawn без аргументов.' if args
                           else self.admin_laborant_respawn())
                elif text.startswith("/base-respawn"):
                    out = ("Используйте /base-respawn без аргументов."
                           if args else self.admin_base_respawn())
                elif text.split()[0] == '/test-contact':
                    out = self.admin_test_contact(int(args[0]))
                elif text.startswith("/goto"):
                    if len(args) >= 2:
                        out = self.admin_goto(None, args[0], args[1])
                    else:
                        out = self.admin_goto(args[0] if args else None)
                    # Silent when it worked, the way it always was: the
                    # location frame is the answer, and a line of chat behind
                    # it is one more frame every caller has to expect.
                    if out.startswith(self.nick + ":"):
                        return
                elif text.startswith("/give"):
                    out = self.admin_give(args[0], args[1] if len(args) > 1
                                          else 1)
                elif text.startswith("/skill"):
                    out = self.admin_skill(args[0], args[1])
                elif text.startswith("/spec"):
                    out = self.admin_spec(args[0], args[1])
                else:
                    out = self.admin_money(args[0] if args else 1000,
                                           args[1] if len(args) > 1 else 0)
            except (IndexError, ValueError):
                out = "не понял аргументы"
            self.answer(out, group)
            return
        if text.startswith("/where"):
            # Everything needed to report a cell that opens the wrong place:
            # the title as drawn, the file behind it, and the cell itself.
            self.answer("%s — %s [%s] — клетка %d,%d"
                        % (self.loc.title, self.loc.file, self.loc.fn or "-",
                           round(self.gx), round(self.gy)), group)
            return
        if text.startswith("/home"):
            if eden.confined(self):
                self.answer("С плантации Эдем можно выйти только после освобождения.", group)
                return
            # The same journey resurrect will make, on demand: the way to
            # check a registered home without dying for it. Not out of a
            # fight, though, or it would be the way round the exit timer
            # chWorld is held to -- and the refusal has to be a line of
            # chat, because this userMsg has already been acknowledged and
            # a second cmdAck would shift the client's queue by one.
            if self.combat.in_combat():
                self.answer("Из боя домой не уйти: подождите %d с"
                            % self.exit_seconds(), group)
                return
            # Nor out of a place left only by its own ways (travel.no_map):
            # Берт's course would be lost by it as by the map button.
            if travel.no_map(self.loc.id):
                self.answer("Отсюда домой не уйти: выбирайтесь тем же путём,"
                            " каким сюда попали", group)
                return
            self.go_home()
            return
        # Ordinary talk does NOT come back to the sender: Chat.delivery prints
        # the sender's own line the moment cmdAck;res=0 lands, and an echo
        # would show it twice. Everyone else gets the entry verbatim -- long
        # messages arrive split with ^0^/^1^/^2L^ prefixes and the receiver
        # reassembles them by (group, from) -- with the nick, since a
        # listener who has never seen the sender's entity would otherwise
        # print *** (Chat.getName).
        if group == 0:
            if self.on_map:
                GMAP.chat(self, raw)
            elif self.room is not None:
                self.room.broadcast(("userMsg", dict(
                    group=0, nick=Str(self.nick), entry=Str(raw),
                    **{"from": self.pid})), exclude=self)
        elif group == 1:
            # The party channel: ChatPan only opens it once a p_m or a
            # join has arrived, so a line here without a party is a
            # modified client's, and goes nowhere.
            if not PARTIES.chat(self, raw):
                log.info("  ..    party chat from %s, who has no party", self.nick)
        elif group in (4, 6):
            # Trade and world: everyone online, wherever they stand. Keep
            # the channel id so Chat.userMsg applies the matching tab/filter.
            for other in ONLINE:
                if other is not self:
                    other.send("userMsg", group=group, nick=Str(self.nick),
                               entry=Str(raw), **{"from": self.pid})
        elif group == 2:
            # The clan's channel, to the members holding its right (clans.py).
            if not CLANS.chat(self, raw):
                log.info("  ..    clan chat from %s, who may not use it", self.nick)
        else:
            log.info("  ..    chat on channel %d goes nowhere yet", group)

    def whisper(self, nick, raw):
        """A private message. res=9 is what the client words as "the character
        is offline, write a letter"; on res=0 it prints its own line."""
        target = ONLINE.by_nick(nick)
        if eden.confined(self) or (target is not None and eden.confined(target)):
            self.send("cmdAck", res=inventory.RES_REFUSED)
            self.answer("Приватные сообщения на плантации Эдем недоступны.")
            return
        own = getattr(self, 'chat_blacklist', None)
        other = getattr(target, 'chat_blacklist', None)
        own_block = own is not None and (own.blocks_nick(nick)
                    or (target is not None and own.blocks(target.char_id, private=True)))
        if own_block or (other is not None and other.blocks(self.char_id, private=True)):
            # Prefer the sender's own restriction when both sides block LС.
            # One FIFO acknowledgement; only the sender renders the notice.
            flags = dict(res=9, blocked=1)
            if own_block:
                flags['own'] = 1
            self.send("cmdAck", **flags)
            return
        if target is None or target is self:
            self.send("cmdAck", res=9)
            return
        self.send("cmdAck", res=0)
        # No group: Chat.userMsg treats a frame with from and no group as the
        # private channel.
        target.send("userMsg", nick=Str(self.nick), entry=Str(raw),
                    **{"from": self.pid})

    # --- what the admin panel asks for ------------------------------------
    #
    # These were chat commands once, open to whoever typed them, which was
    # fine while the only player was the person running the server. They are
    # driven from the panel now (admin_actions in the database, drained by
    # apply_admin_actions below) and the chat knows nothing about them.
    #
    # Each returns a line for the panel's log. They run against a character
    # that is online, so the change goes through the objects holding it --
    # money added behind Character's back is written over at logout.

    # Skills and specialisations set outright: /skill <0..4> <0..20> and
    # /spec <0..14> <-1..5>, chat cheats only (LAVA_CHEATS), never the
    # panel's. For a test of what a level changes -- the scatter of a shot
    # (combat.spread_factor), the card's crit, the action-point ceiling --
    # without the hours of play that raise it. Skills: 0 ближний бой,
    # 1 стрельба, 2 медицина, 3 промышленность, 4 производство;
    # specialisations as PersAttributes.specMatrix numbers them (2 пистолеты,
    # 3 дробовики, 4 автоматы, 5 винтовки, 6 пулемёты, 7 ПП).
    SKILL_NAMES = progression.SKILL_NAMES

    def admin_skill(self, idx, level):
        if not self.char_id:
            return "персонаж не выбран"
        ch = self.character()
        old_level = ch.level
        changed = ch.set_skill(int(idx), int(level))
        ch.save(STORE)
        self.push_stats(**changed)
        if ch.level != old_level:
            # rp_info carries the level too, but the client leaves a zero in
            # it alone (Character.rp_info: if(param) on every scalar), so a
            # skill set back to 0 left the card on the old level;
            # userInfo_Player's setter takes a 0.
            self.send_player_info()
        if progression.moves_vitals(changed):
            self.push_vitals()
        return "%s: %s теперь %d" % (self.nick, self.SKILL_NAMES[int(idx)],
                                     ch.skill[int(idx)][0])

    def admin_spec(self, idx, level):
        if not self.char_id:
            return "персонаж не выбран"
        ch = self.character()
        changed = ch.set_spec(int(idx), int(level))
        ch.save(STORE)
        self.inv.refresh_gear()
        self.push_stats(**changed)
        # Strength or agility moves a bar's maximum, and only usrUp says so.
        if progression.moves_vitals(changed):
            self.push_vitals()
        lvl = ch.spec[int(idx)][0]
        return "%s: специализация %d %s" % (
            self.nick, int(idx), "забыта" if lvl < 0 else "теперь %d" % lvl)

    def admin_progress(self, kind, args):
        """The admin queue's 'xp' and 'stat' (Character.admin_edit) on a
        character in the game: the card and the bars told as admin_skill
        tells them."""
        if not self.char_id:
            return "персонаж не выбран"
        ch = self.character()
        old_level = ch.level
        try:
            changed, state = ch.admin_edit(kind, args)
        except ValueError as exc:
            return str(exc)
        ch.save(STORE)
        if changed["specs"]:
            self.inv.refresh_gear()
        self.push_stats(**changed)
        if ch.level != old_level:
            self.send_player_info()
        if progression.moves_vitals(changed):
            self.push_vitals()
        return admin_progress_text(kind, args, state)

    def admin_money(self, afro=0, gold=0):
        if not self.char_id:
            return "персонаж не выбран"
        ch = self.character()
        ch.add_money(int(afro), int(gold))
        with STORE.booked_as("admin"):
            ch.save(STORE)
        self.push_money()
        # Gold is kept in hundredths of an ounce, the unit the client divides
        # by 100 to show; afro is whole.
        return "%s: теперь %d афро, %d голды" % (self.nick, ch.afro,
                                                 ch.gold // 100)

    def admin_give(self, type_id, count=1):
        """Put an item straight into the bag.

        Everything a purchase does on the server happens here too -- the
        instance, the ss_obj_status that adds it to the bag, and the ss_di_*
        the client asks for next -- because the client adds nothing itself.

        Never a premium thing (items.premium): (P) is out of the game, and
        this -- with the panel's offline path in apply_admin_action -- was
        the one way left for one to reach a bag (the owner's cut of (P),
        2026-09-30, «можно ли админу выдавать (P)? Нельзя»). Nor one the
        owner took out by name (items.retired: Steyr TMP and Chang Feng,
        2026-10-14), by the same rule (refused_gift).
        """
        if not self.char_id:
            return "персонаж не выбран"
        type_id, count = int(type_id), int(count)
        if items.params_of(type_id) is None:
            return "предмета %d нет в каталоге" % type_id
        refused = refused_gift(type_id)
        if refused:
            return refused
        if not items.heapable(type_id):
            count = 1
        count = max(1, min(count, 999))
        row = self.inv.create(type_id, count)
        self.inv.push_status(row, 1)
        self.inv.push_di(row)
        return "%s: выдано %s x%d" % (
            self.nick, names.text(items.STRING_ID_OFFSET + type_id), count)

    def admin_transport(self, type_id, days=None):
        """Hand a vehicle over, paying nobody and asking no lessor.

        This is the only way to the nine the lessors do not stock, the
        winged manatee among them -- a hundred times walking pace, where
        nothing else in the table passes five. Never the two premium ones
        of those nine (transport.premium: 8 «Газ 67 Б (P)», 12 «Летающая
        тарелка»): (P) is out of the game, for an admin too, as in
        admin_give (the owner's cut of (P), 2026-09-30).
        """
        if not self.char_id:
            return "персонаж не выбран"
        type_id = int(type_id)
        if type_id == 0:
            self.transport = None
            STORE.save_character_state(self.char_id, transport_type=None,
                                       transport_until=None)
            self.send_player_info()
            return "%s: транспорт снят" % self.nick
        vehicle = transport.get(type_id)
        if vehicle is None:
            return "транспорта %d нет в таблице" % type_id
        if transport.premium(type_id):
            return PREMIUM_TRANSPORT_REFUSED % type_id
        # Clamped rather than refused: valid_days answers whether the client
        # could have sent it, and this does not come from the client.
        days = transport.MAX_DAYS if days is None else int(days)
        days = max(1, min(days, transport.MAX_DAYS))
        self.transport = (type_id, transport.until_after(days))
        STORE.save_character_state(self.char_id, transport_type=type_id,
                                   transport_until=self.transport[1])
        # tr and tr_hours ride userInfo_Player and travel in nothing else.
        self.send_player_info()
        return "%s: %s на %d дн., скорость x%s" % (
            self.nick, vehicle["name"], days, vehicle["speed_mod"])

    def admin_set_look(self, res=0, minutes=None):
        """Assign or clear a temporary admin-only body look (res/personages/<res>)."""
        if not self.char_id:
            return "персонаж не выбран"
        parsed_res, duration, err = parse_admin_look(res, minutes)
        if err is not None:
            return err
        if parsed_res == 0:
            self.admin_look = None
            self.schedule_admin_look()
            STORE.save_character_state(self.char_id, admin_look=None,
                                       admin_look_until=None)
            self._refresh_admin_look()
            return "%s: облик снят" % self.nick
        until = int(time.time()) + duration * 60 if duration is not None else None
        self.admin_look = (parsed_res, until)
        STORE.save_character_state(self.char_id, admin_look=parsed_res,
                                   admin_look_until=until)
        self.schedule_admin_look()
        self._refresh_admin_look()
        title = sets.ADMIN_LOOKS[parsed_res]
        if duration is not None:
            return "%s: облик «%s» (%d) на %d мин." % (self.nick, title, parsed_res, duration)
        return "%s: облик «%s» (%d)" % (self.nick, title, parsed_res)

    def admin_warehouse_reward(self, prepare=False):
        """Prepare a local box test; grant and daily claim remain native."""
        if not CHEATS or not self.char_id:
            return 'Команда доступна только в локальном тестовом комплекте.'
        site = holdings.site_at(self.loc.id) if self.loc and not self.on_map else None
        if self.room is None or site is None or site.kind != 'warehouse' or not site.gold_quest:
            return 'Войдите на захватываемый склад; центр Абу-Хамеда: /goto 128.'
        with storage.atomic(STORE.db):
            if not STORE.lock_quest_character(self.char_id, clan_first=True):
                return 'Персонаж недоступен; повторите после входа.'
            held = holdings.holder(STORE, site)
            if not holdings.member_of(STORE, held, self.char_id):
                return 'Склад должен принадлежать твоему текущему клану.'
            refusal = holdings.gold_refusal(STORE, site, self.char_id, self.day_start())
            if refusal:
                return refusal
            # Only an explicit test preparation changes the join timestamp.
            # The default command preserves the 24-hour negative scenario.
            if prepare:
                joined = int(time.time() - holdings.table().tenure)
                STORE.db.execute('UPDATE clan_members SET joined_at = ? WHERE char_id = ?'
                                 ' AND clan_id = ? AND joined_at > ?',
                                 (joined, self.char_id, held['clan_id'], joined))
        if prepare:
            STORE.quests_changed(self.char_id)
        events.open_local_quest(site.gold_quest, site.box)
        events.keep(combat.room_combat(self.room, STORE))
        return ('Тестовое окно золотых слитков у ящика открыто на 15 минут. '
                + ('Твой стаж подготовлен до 24 часов. ' if prepare else 'Стаж членства сохранён. ')
                + 'Возьми и сдай задание у ящика; права казны, стаж, вес и суточный лимит действуют. '
                'Часы и обычное расписание сохранены.')

    def admin_laborant_respawn(self):
        """Local retry of the lab only; real schedules and other progress stay intact."""
        if not CHEATS or not self.char_id:
            return 'Команда доступна только в локальном тестовом комплекте.'
        if self.on_map or self.room is None or self.loc.id != quests.LABORANT_LOC:
            return 'Войдите в центр Абу-Хамеда: /goto 128.'
        day = quests.laborant_cycle()
        with storage.atomic(STORE.db):
            if not STORE.lock_quest_character(self.char_id, clan_first=True):
                return 'Персонаж недоступен; повторите после входа.'
            STORE.db.execute('DELETE FROM boss_kills WHERE spot = ?', (quests.LABORANT_SPOT,))
            STORE.db.execute('DELETE FROM char_quests_done WHERE char_id = ? AND type = ?'
                             ' AND done_at >= ? AND done_at < ?',
                             (self.char_id, quests.LABORANT_DETAIL, day, day + 86400))
        STORE.quests_changed(self.char_id)
        events.touch(quests.LABORANT_NPC)
        events.keep(combat.room_combat(self.room, STORE))
        return ('Лаборант возвращён. Тестовые лимиты общей сборки и твоей детали сброшены; '
                'часы, вещи и владения сохранены. Условия уровня и клана действуют.')

    def admin_base_respawn(self):
        """Local cheats only: restore this base's native scheduled wave."""
        if not CHEATS or self.room is None or self.room.combat is None:
            return "Команда доступна только в локальном тестовом комплекте."
        base = holdings.base_for(self.loc.id)
        if base is None or self.loc.id != base.loc:
            return "Войдите на поверхность клановой базы: /goto 1444, /goto 1442 или /goto 118."
        rc = self.room.combat
        due = rc.boss_slots(bosses.clock())
        if not any(slot is not None for slot in due.values()):
            return "Сначала откройте тестовое окно захвата или оплатите аренду базы."
        if (self.room.ws or any(m.target is not None or m.aim is not None
                               or not m.alive and not m.away for m in rc.bosses)):
            return "Дождитесь конца боя и исчезновения тел."
        with storage.atomic(STORE.db):
            for mob in rc.bosses:
                STORE.db.execute("DELETE FROM boss_kills WHERE spot IN (?, ?)",
                                 (rc.boss_spot(mob), rc.boss_spot(mob) + ':respawn'))
        for mob in rc.bosses:
            if mob.alive:
                rc.boss_leaves(mob)
            mob.slot = None
            mob.base_respawn_at = None
        rc.keep_hours()
        return "Охрана восстановлена; хозяин и телохранители появляются по таймеру в окно захвата."

    def admin_test_clock(self, offset):
        if not CHEATS:
            return 'Команда доступна только в локальном тестовом комплекте.'
        try:
            database = None if storage.using_postgres(STORE.db) else accounts.DB_PATH
            bosses.save_test_offset(database, offset)
        except (OSError, ValueError, OverflowError):
            log.exception('Could not persist local test clock')
            return 'Не удалось сохранить тестовые часы; время не изменено.'
        bosses._OFFSET = offset
        return None

    def admin_boss_now(self, base=False):
        """Use the existing local test clock; production schedules are unchanged."""
        if not CHEATS or self.on_map or self.room is None or self.room.combat is None:
            return 'Команда доступна только на локации локального тестового комплекта.'
        rc = self.room.combat
        site = holdings.base_for(self.loc.id)
        if base != bool(site) or site is not None and site.loc != self.loc.id:
            return 'Для базы используйте /base-now на поверхности; для лагеря — /boss-now.'
        if not rc.bosses:
            return 'На этой локации нет босса с расписанием.'
        # Native escorts share the boss's test reset. Do not interrupt an
        # escort's shot or remove its still-visible corpse either.
        actors = rc.bosses + [m for m in rc.escorts if m not in rc.bosses]
        if self.room.ws or any(m.target is not None or m.aim is not None
                               or not m.alive and not m.away for m in actors):
            return 'Дождитесь конца боя и исчезновения тел.'
        now = bosses.clock()
        held = holdings.holder(STORE, site) if site is not None else None
        start = max(now, float(held['slot']) + 3600) if held is not None and held['slot'] is not None else now
        def opens(t):
            if site is not None:
                slot = holdings.battle_slot(site, t)
                return slot is not None and (held is None or held['slot'] is None or slot > held['slot'])
            return any(bosses.slot_of(m.type_id, t, self.loc.id) is not None for m in rc.bosses)
        when = next((t for minute in range(7 * 24 * 60 + 1)
                     if opens(t := start if minute == 0 else int(start // 60) * 60 + minute * 60)), None)
        if when is None:
            return 'В ближайшую неделю нет доступного окна появления.'
        refusal = self.admin_test_clock(bosses._OFFSET + when - now)
        if refusal:
            return refusal
        if base:
            return self.admin_base_respawn() + ' Часы тестового сервера переведены к окну захвата.'
        with storage.atomic(STORE.db):
            for mob in rc.bosses:
                STORE.db.execute('DELETE FROM boss_kills WHERE spot = ?', (rc.boss_spot(mob),))
            warehouse = holdings.site_at(self.loc.id)
            if warehouse is not None and warehouse.kind == 'warehouse':
                # This command starts a fresh local attempt even in the same
                # spawn window; normal room entry must still restore damage.
                STORE.db.execute('DELETE FROM holding_battles WHERE site = ?', (warehouse.key,))
        for mob in actors:
            movement.get(self.room).forget(mob)
            if mob.alive:
                rc.boss_leaves(mob)
            mob.recalled = False
            mob.slot = None
        rc.keep_hours()
        for mob in actors:
            if mob.alive and not mob.away:
                self.room.broadcast(('lch', dict(lostUser=mob.eid)))
                mob.cell = movement.get(self.room).free_cell(self.live_cell(), exclude=mob)
                self.room.npcs[mob.eid] = self.room.npcs[mob.eid]._replace(cell=mob.cell)
                self.room.broadcast(('lch', dict(newUser=mob.eid, pos=mob.cell, rtype=world.MOB)))
                for viewer in list(self.room.players):
                    viewer.send_npc_info(mob.eid)
        return ('Босс появился рядом со штатной охраной этой локации. '
                'Часы тестового сервера переведены к его окну появления.')

    def admin_test_skirmish(self, pairs=5, minutes=10, stop=False, *, min_level=None, max_level=None,
                            endurance=False):
        if not CHEATS:
            return 'Команда доступна только в локальном тестовом комплекте.'
        previous = getattr(self, 'local_test_skirmish', None)
        if stop:
            if previous is not None:
                previous.exit()
            return 'Тестовый бой остановлен.'
        if not 1 <= pairs <= TEST_SKIRMISH_PAIRS or not 1 <= minutes <= 30:
            return f'Допустимы 1–{TEST_SKIRMISH_PAIRS} пар и 1–30 минут.'
        levels = None
        if min_level is not None or max_level is not None:
            max_level = min_level if max_level is None else max_level
            if min_level is None or not 1 <= min_level <= max_level <= progression.SKILL_XP_CAP:
                return 'Уровни ботов: от 1 до %d; минимальный не выше максимального.' % progression.SKILL_XP_CAP
            levels = tuple(range(min_level, max_level + 1))
        if self.on_map or self.room is None or self.combat.dead or not self.combat.pvp_allowed():
            return 'Войдите живым персонажем на локацию с разрешённым PvP.'
        import event_access
        if event_access.active(self.inv.store, self.loc.id, room=self.room) is not None:
            return 'Дождитесь завершения захвата или выберите локацию без активного события.'
        # Reserve respawn slots too: a dead actor may already have left the
        # room while its match is still active and about to recreate it.
        matches = {id(match): match for actor in self.room.players
                   if (match := getattr(actor, 'local_test_skirmish', None)) is not None
                   and getattr(match, 'room', self.room) is self.room}
        matches.update((id(m), m) for m in getattr(self.room, '_load_matches', ()))
        reserved = sum(getattr(match, 'reserved_slots', len(match.actors)) for match in matches.values()
                       if match is not previous and not match.closed)
        reserved += sum(getattr(actor, 'peer', None) == 'local-test-bot'
                        and getattr(getattr(actor, 'ground', None), 'controller', None) is None
                        for actor in self.room.players)
        if reserved + pairs * 2 > 2 * TEST_SKIRMISH_PAIRS:
            return f'На локации допускается не больше {2 * TEST_SKIRMISH_PAIRS} тестовых ботов.'
        if previous is not None:
            previous.exit()
        try:
            training_ground.local_skirmish(self, pairs, minutes, levels=levels, endurance=endurance)
        except (ValueError, IndexError) as exc:
            # Arguments were already validated. Keep the actual setup failure
            # in the local log instead of reporting a chat syntax error.
            log.exception("Local test battle failed: loc=%s pairs=%s load=%s", self.loc.id, pairs, endurance)
            reason = str(exc) if isinstance(exc, ValueError) else 'Ошибка подготовки бота'
            return f'Тестовый бой не запущен. {reason}. См. state/game.log.'
        if endurance:
            return ('Нагрузочный бой %d на %d в локации %d на %d мин. Боты ответят на атаку. '
                    'Бой продолжится после смерти и ухода. Остановка — /test-load-stop.'
                    % (pairs, pairs, self.loc.id, minutes))
        return ('Начат тестовый бой: %d против %d на %d минут. Боты копируют ваше снаряжение, '
                'сражаются между собой и возвращаются через 5 секунд после смерти. '
                'Для остановки: /test-skirmish-stop.') % (pairs, pairs, minutes)

    def admin_test_bot(self, stop=False):
        if not CHEATS:
            return 'Команда доступна только в локальном тестовом комплекте.'
        previous = getattr(self, 'local_test_bot', None)
        if previous is not None:
            previous.exit()
        if stop:
            return 'Тестовый противник удалён.'
        if self.on_map or self.room is None or self.combat.dead or not self.combat.pvp_allowed():
            return 'Войдите живым персонажем на локацию, где разрешён PvP.'
        if sum(getattr(s, 'peer', None) == 'local-test-bot' for s in self.room.players) >= 10:
            return 'На локации уже десять тестовых противников.'
        training_ground.local_bot(self)
        return 'Рядом появился противник с твоими навыками, надетым снаряжением и патронами на 5 минут, без наград.'

    def admin_test_allies(self, count=4, stop=False):
        if not CHEATS:
            return 'Команда доступна только в локальном тестовом комплекте.'
        if not stop and not 1 <= count <= 9:
            return 'Количество союзников: от 1 до 9.'
        if not stop and (self.on_map or self.room is None or self.combat.dead
                         or self.inv.store.clan_member(self.char_id) is None):
            return 'Войдите живым персонажем своего клана на нужную локацию.'
        previous = getattr(self, 'local_test_allies', [])
        if not stop:
            total = sum(actor.peer == 'local-test-bot' for actor in self.room.players)
            if total - len(previous) + count > 10:
                return 'На локации допускается не больше десяти тестовых ботов.'
        for ally in tuple(previous):
            ally.exit()
        self.local_test_allies = []
        if stop:
            return 'Тестовые союзники удалены.'
        try:
            for index in range(count):
                training_ground.local_bot(self, ally=True, index=index)
        except Exception:
            for ally in tuple(self.local_test_allies):
                ally.exit()
            raise
        return ('Рядом появились союзники твоего клана: %d. Снаряжение и навыки скопированы; '
                'у каждого 20 доз боевой G-медицины. Срок — 30 минут или до выхода с локации.' % count)

    def admin_test_contact(self, npc_id):
        """Place an isolated CHEATS fixture beside an actor, without a walk."""
        if not self.char_id or self.on_map or self.room is None or self.combat.dead:
            return 'Тестовый персонаж не находится в локации.'
        npc = self.room.npc(npc_id)
        if npc is None:
            return 'Персонаж для тестового контакта не найден.'
        occupied = movement.get(self.room).occupied(exclude=self)
        cells = [c for c in progression.hex_neighbours(npc.cell, self.loc.width, self.loc.height)
                 if c not in self.loc.obstacles and c not in occupied]
        if not cells:
            return 'Рядом нет свободного места для тестового контакта.'
        self.cancel_passage()
        self.pos = min(cells)
        self.send('actionCancel', pos=self.pos)
        self.room.broadcast(('actionCancel', dict(id=self.pid, pos=self.pos)), exclude=self)
        return 'Тестовая позиция установлена.'

    def admin_goto(self, loc_id=None, gx=None, gy=None):
        """Open a location, or the one standing on a map cell.

        This is how the rest of the world is reached at all: most of the 1381
        location files are interiors, and the graph that led into them lived
        in the serverdata node, which is stripped from every shipped file.
        """
        if not self.char_id:
            return "персонаж не выбран"
        try:
            if loc_id is None:
                gx, gy = int(gx), int(gy)
                loc_id = ny27_quests.map_destination(gx, gy)
            else:
                loc_id = int(loc_id)
                # A wilderness id names its own cell. A settlement has one in
                # the map table, and the player has to be moved onto it, or
                # leaving would drop them wherever they stood before. A true
                # interior has none, and there the old cell is right.
                if loc_id == ny27_quests.YAGA_HUT:
                    gx, gy = ny27_quests.YAGA_CELL
                elif world.is_wilderness(loc_id):
                    gx, gy = world.unpack(loc_id)
                else:
                    gx, gy = world.cell_of(loc_id) or (self.gx, self.gy)
        except (TypeError, ValueError):
            return "нужен номер локации или пара координат"
        try:
            loc = world.location(loc_id)
        except (KeyError, OSError):
            return "локации %d нет" % loc_id
        self.on_map = False
        self.cancel_travel()
        GMAP.leave(self)
        self.gx, self.gy = gx, gy
        self.go_to(loc.id)
        return "%s: перенесён в %s [%d]" % (self.nick, loc.title, loc.id)

    # --- running somebody down on the map ---------------------------------
    # How close counts as caught. A cell is a day's walk across the wasteland
    # and the figures are drawn at its centre, so anything under a third of
    # one is the two of them standing together.
    CHASE_CAUGHT = 0.3
    # How often the pursuit re-aims. The quarry is walking too, so a single
    # leg towards where they were is a leg to where they no longer are; this
    # is a chase, not a delivery. Under the map's own 2 s heartbeat, so the
    # figure turns as often as it is redrawn.
    CHASE_BEAT = 1.0
    # Long enough to cross the valley, short enough that a pursuit nobody is
    # watching does not run forever.
    CHASE_LIMIT = 300.0
    INTERCEPT_AUDIT_INTERVAL = 5.0

    def audit_hidden_intercept(self, pid):
        """Rate-limited evidence for review, not a verdict about the client."""
        now = asyncio.get_running_loop().time()
        self._hidden_intercepts = getattr(self, '_hidden_intercepts', 0) + 1
        if now < getattr(self, '_hidden_intercept_log_at', float('-inf')):
            return
        self._hidden_intercept_log_at = now + self.INTERCEPT_AUDIT_INTERVAL
        known = pid in GMAP.told.get(self, ())
        other = ONLINE.by_pid(pid)
        distance = None
        if self.on_map and other is not None and other.on_map:
            x, y = self.current_pos()
            ox, oy = other.current_pos()
            distance = round(math.hypot(ox - x, oy - y), 3)
        log.warning('map_guard denied_intercept char=%s nick=%r target=%s '
                    'previously_shown=%s distance=%s radius=%s total=%s',
                    self.char_id, self.nick, pid, known, distance,
                    GMAP.radius, self._hidden_intercepts)

    def lose_chase(self):
        """Stop a pursuit at our current position without following a hidden leg."""
        self.stop_chase()
        if self.on_map and not self.closed and self.leg is not None:
            x, y = self.current_pos()
            self.cancel_travel()
            self.arrive(x, y)

    def intercept(self, pid):
        """Only a currently visible map player can start a pursuit."""
        was_chasing = self.chase is not None
        self.stop_chase()
        if eden.confined(self):
            if was_chasing:
                self.lose_chase()
            return
        if pid == ny27_runtime.PID and not ONLINE.by_pid(pid):
            self.chase = pid
            self.chase_until = asyncio.get_running_loop().time() + self.CHASE_LIMIT
            NY.pursue(self)
            return
        other = ONLINE.by_pid(pid) if pid else None
        if other is None or not GMAP.can_see(self, other):
            # Old map figures may linger briefly on an unmodified client.
            # Refuse identically for an unknown, hidden or departed target.
            self.audit_hidden_intercept(pid)
            if was_chasing:
                self.lose_chase()
            return
        # Target-specific restrictions must not reveal a hidden player's state.
        if eden.confined(other):
            if was_chasing:
                self.lose_chase()
            return
        import event_access
        if event_access.interception_blocked(STORE, *other.current_pos(), ROOMS):
            if was_chasing:
                self.lose_chase()
            self.say('Во время события перехват здесь невозможен.')
            return
        self.chase = pid
        self.chase_until = asyncio.get_running_loop().time() + self.CHASE_LIMIT
        self.pursue()

    def pursue(self):
        """One beat of the chase: aim at where the quarry is now."""
        if self.chase_timer is not None:
            self.chase_timer.cancel()
            self.chase_timer = None
        pid = self.chase
        if pid is None:
            return
        loop = asyncio.get_running_loop()
        if pid == ny27_runtime.PID and not ONLINE.by_pid(pid):
            NY.pursue(self)
            return
        other = ONLINE.by_pid(pid)
        positions = GMAP.visible_positions(self, other) if other is not None else None
        if positions is None or loop.time() >= self.chase_until:
            self.lose_chase()
            return
        x, y, ox, oy = positions
        dx, dy = ox - x, oy - y
        if (dx * dx + dy * dy) ** 0.5 <= self.CHASE_CAUGHT:
            self.caught(other, ox, oy)
            return
        self.chase = pid
        self.step_on_map(dx, dy)
        self.schedule_chase()

    def schedule_chase(self):
        """Re-aim on the beat, but catch at first contact between the beats.

        Both legs are linear until an arrival or a new movement order. Solve
        their relative motion only over that interval; a changed leg calls
        this again. The contact callback keeps the predicted point even if
        the event loop wakes after the two figures have already crossed.
        """
        other = ONLINE.by_pid(self.chase) if self.chase else None
        positions = GMAP.visible_positions(self, other) if other is not None else None
        if positions is None:
            if self.chase is not None:
                self.lose_chase()
            return
        loop = asyncio.get_running_loop()
        now = loop.time()
        if now >= self.chase_until:
            self.lose_chase()
            return
        delay = min(self.CHASE_BEAT, self.chase_until - now)
        if self.chase_timer is not None:
            delay = min(delay, max(0.0, self.chase_timer.when() - now))
            self.chase_timer.cancel()
        for walker in (self, other):
            if walker.arrival is not None:
                delay = min(delay, max(0.0, walker.arrival.when() - now))
        x, y, ox, oy = positions
        vx, vy = self.leg[3:] if self.leg else (0.0, 0.0)
        ovx, ovy = other.leg[3:] if other.leg else (0.0, 0.0)
        dx, dy, dvx, dvy = ox - x, oy - y, ovx - vx, ovy - vy
        a = dvx * dvx + dvy * dvy
        b = dx * dvx + dy * dvy
        c = dx * dx + dy * dy - self.CHASE_CAUGHT ** 2
        hit = 0.0 if c <= 0 else None
        discriminant = b * b - a * c
        if hit is None and a > 0 and b < 0 and discriminant >= 0:
            hit = c / (-b + math.sqrt(discriminant))
        if hit is not None and hit <= delay:
            state = (self.leg, self.gx, self.gy, other.leg, other.gx, other.gy)
            self.chase_timer = loop.call_later(
                hit, self.chase_contact, other, state, ox + ovx * hit, oy + ovy * hit)
        else:
            self.chase_timer = loop.call_later(delay, self.pursue)

    def chase_contact(self, other, state, x, y):
        """A predicted contact is valid only while both movements still match."""
        if self.chase != other.pid:
            return
        self.chase_timer = None
        if (ONLINE.by_pid(other.pid) is other and GMAP.can_see(self, other)
                and asyncio.get_running_loop().time() < self.chase_until
                and state == (self.leg, self.gx, self.gy, other.leg, other.gx, other.gy)):
            self.caught(other, x, y)
        else:
            self.pursue()

    def update_chasers(self):
        """A changed vector can move contact ahead of a pursuer's next beat."""
        for pursuer in ONLINE:
            if pursuer is not self and pursuer.chase == self.pid:
                pursuer.schedule_chase()

    def caught(self, other, ox, oy):
        """Run down: both of them go into the location under that cell.

        Catching somebody on the open map and then standing next to them is
        not an interception, it is an escort -- the quarry walks on and the
        map has no way to stop them. So the ground itself decides: both are
        put into whatever occupies the cell, facing each other, and getting
        out of it is the ordinary way out of any location.

        The one who was caught has no say in it, which is the point and also
        the danger, so it is kept narrow: it happens on the pursuer's own
        cell, it cannot reach anyone already inside a location, and whether
        the two can then shoot each other is the location's business
        (combat.Fighter.pvp_allowed). Out in the open wasteland they can --
        that is what running somebody down was for ("Основа ПвП": перехват,
        then уход от врага по локациям) -- and in the Nubian valley they
        cannot, which this does not overrule either.
        """
        if (self.closed or not self.on_map or not other.on_map
                or other.closed and other.linger is None
                or eden.confined(self) or eden.confined(other) or eden_map.inside_cell(ox, oy)):
            self.stop_chase()
            return
        gx, gy = math.floor(ox), math.floor(oy)
        loc = world.location(world.location_at(gx, gy))
        import event_access
        if event_access.interception_blocked(STORE, ox, oy, ROOMS):
            self.stop_chase()
            self.say('Во время события перехват здесь невозможен.')
            return
        positions = None
        if loc.war and loc.pvp and not travel.newbie_ground(loc, gx, gy):
            room = ROOMS.get(travel.room_key(loc, gx, gy))
            # Include clients still loading: their reserved starting cells
            # are not in room.players until lenter arrives.
            occupied = {s.pos for s in ONLINE if s not in (self, other)
                        and not s.on_map and s.room_key() == room.key}
            positions = combat.interception_positions(room, occupied)
            if positions is None:
                self.stop_chase()
                log.info("  ..    no free interception pair in %s", loc.file)
                return
        self.stop_chase()
        self.cancel_travel()
        self.arrive(ox, oy)
        # The pursuer goes in first, so the cell is resolved from the
        # position that was just confirmed to both clients.
        if not self.enter_cell(oriented=False):
            return
        if self.on_map or self.loc.id != loc.id:
            return
        if event_access.interception_blocked(STORE, ox, oy, ROOMS):
            self.leave_restricted_event(event_access.configured(loc.id))
            return
        if other.on_map and (not other.closed or other.linger is not None):
            other.cancel_travel()
            other.gx, other.gy = self.gx, self.gy
            other.on_map = False
            GMAP.leave(other)
            if positions is not None:
                self.pos = positions[0]
            try:
                other.go_to(self.loc.id, reason='interception',
                            pos=positions[1] if positions is not None else None)
            except Exception:
                if other.closed and other.linger is not None:
                    other._failed_location_entry = True
                    other.expire_linger()
                raise
            if ((not other.closed or other.linger is not None) and not self.on_map
                    and not other.on_map and self.loc.id == other.loc.id):
                combat.prepare_interception(self.combat, other.combat)
                self.say("Вы настигли %s." % other.nick)
                other.say("%s настиг вас." % self.nick)

    def stop_chase(self):
        if self.chase_timer is not None:
            self.chase_timer.cancel()
            self.chase_timer = None
        self.chase = None

    def cancel_travel(self):
        """Drop any leg in flight, so the position stops extrapolating.

        A pursuit is a stream of legs, so it ends here too -- and that covers
        every way it can end without being caught: going into a location,
        logging out, being stopped by the lake, or simply pointing somewhere
        else. One place, rather than a stop_chase beside every one of them.
        """
        if (self.on_map and getattr(self, 'eden_sentence', None) and self.leg):
            # close() cancels before save_place(). Preserve the confined
            # position while its endpoint and interpolation still exist.
            self.gx, self.gy = self.current_pos()
        self.stop_chase()
        ENCOUNTERS.disarm(self)
        CARAVANS.disarm(self)
        if self.arrival:
            self.arrival.cancel()
            self.arrival = None
        self.leg = None
        self._map_leg_end = None
        self._eden_leg_end = None

    def cmd_moveTo(self, p):
        if self.on_map:
            self.move_on_map(p)
        else:
            self.move_in_location(p)

    def move_on_map(self, p):
        """dx and dy are hundredths of a cell, measured from where we stand.

        Native clients only read moveAck velocity. Updated clients also use
        its authoritative origin/endpoint to bound the same interpolation.
        Arrival still uses the original userMove carrying zero speed.

        The ground is the server's to keep: the client walks wherever it is
        pointed and asks nothing, so a leg that runs into the lake or off the
        edge of the world is cut here and the player stopped in front of it.
        """
        if "trg" in p:
            # The map's context menu, opened by holding shift and clicking
            # somebody (DisplayGlobalMap.playerMcOnPress): "перехват" sends
            # moveTo with the target's id and nothing else, because where
            # they are is the server's business, not the client's.
            self.intercept(int(p.get("trg", 0) or 0))
            return
        # Any ordinary order gives up the pursuit: the player pointed
        # somewhere else, and that is an answer.
        target = None
        try:
            if "tx" in p or "ty" in p:
                target = float(p["tx"]), float(p["ty"])
                if not all(math.isfinite(value) for value in target):
                    return
                dx, dy = 0, 0
            else:
                dx, dy = float(p.get("dx", 0)) / 100.0, float(p.get("dy", 0)) / 100.0
                if not math.isfinite(dx) or not math.isfinite(dy):
                    return
        except (KeyError, TypeError, ValueError, OverflowError):
            return
        self.stop_chase()
        if target is None:
            self.step_on_map(dx, dy)
        else:
            self.step_on_map(dx, dy, destination=target)

    def step_on_map(self, dx, dy, *, destination=None):
        """Lay one leg; optional absolute targets avoid latency shifting a click."""
        # Offsets are measured from where the player is standing right now, and
        # the client has been extrapolating since the last moveAck, so a stale
        # origin here sends them somewhere neither side expects.
        self.gx, self.gy = self.current_pos()
        if destination is not None:
            dx, dy = destination[0] - self.gx, destination[1] - self.gy
        sentence = getattr(self, 'eden_sentence', None)
        if not sentence and eden_map.inside_cell(self.gx, self.gy):
            self.go_home()
            return
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < 0.01:
            return
        # Only as far as the ground allows (world.passable: the lake and the
        # rectangle): the leg ends just inside the last open cell.
        if sentence:
            tx, ty = eden_map.walk(self.gx, self.gy, dx, dy, self.loc.id)
        else:
            tx, ty = travel.walk(self.gx, self.gy, dx, dy)
        dx, dy = tx - self.gx, ty - self.gy
        dist = (dx * dx + dy * dy) ** 0.5
        if dist < 0.01:
            # Nowhere to go. The map has no refusal frame: moveAck carries a
            # velocity and nothing else, so a zero one would stop the figure
            # wherever the client has already drawn it, and cor_pos is a
            # location frame the map never listens for (GlobalMap.as registers
            # userMove, moveAck and marks). userMove for id 0 says both things
            # at once -- GlobalMap.userMove assigns walker.x/y and then
            # startMove(0,0,0) -- which is exactly what an arrival sends, so
            # the same frame confirms standing still.
            self.cancel_travel()
            self.arrive(self.gx, self.gy)
            return
        # A rented vehicle is a plain multiplier on the pace, applied after
        # the ground has had its say: the mountains stop a rider exactly
        # where they stop a walker, only sooner. It has to go into both
        # halves at once -- the velocity the client extrapolates from, and
        # the timer that decides when the trip is over. Move one without the
        # other and the figure is somewhere else than the server thinks when
        # it stops it (world.md 4: the client computes no speed of its own).
        speed = TRAVEL_SPEED * self.travel_speed()
        vx, vy = dx / dist * speed, dy / dist * speed
        loop = asyncio.get_running_loop()
        self.leg = (loop.time(), self.gx, self.gy, vx, vy)
        self._map_leg_end = (tx, ty)
        self._eden_leg_end = (tx, ty) if sentence else None
        if self.arrival:
            self.arrival.cancel()
        self.arrival = loop.call_later(dist / speed, self.arrive, tx, ty)
        # Optional bounds are ignored by native older clients. Patched clients
        # use the same 100ms tick and cannot draw beyond this accepted leg.
        self.send("moveAck", dx=self.gx, dy=self.gy, vx=vx, vy=vy, t=0,
                  end_x=tx, end_y=ty)
        # A pack of the wasteland may be waiting on a cell of it.
        ENCOUNTERS.arm(self, self.gx, self.gy, tx, ty, speed)
        CARAVANS.arm(self, self.gx, self.gy, tx, ty, speed)
        # Whoever sees us on the map gets the new vector at once, not on the
        # next heartbeat.
        GMAP.moved(self)
        self.update_chasers()

    def travel_speed(self):
        """The multiplier on map travel: the vehicle's, or 1 on foot."""
        type_id = self.transport_now()
        return transport.speed_mod(type_id) if type_id is not None else 1.0

    def current_pos(self):
        """Sample a map leg without extrapolating past its accepted endpoint."""
        sentence = self.on_map and getattr(self, 'eden_sentence', None)
        if not self.leg:
            position = self.gx, self.gy
        else:
            started, sx, sy, vx, vy = self.leg
            dt = max(0, asyncio.get_running_loop().time() - started)
            end = getattr(self, '_map_leg_end', None)
            if end is None and sentence:
                end = getattr(self, '_eden_leg_end', None)
            if end is not None:
                speed = math.hypot(vx, vy)
                duration = math.hypot(end[0] - sx, end[1] - sy) / speed if speed else 0
                if dt >= duration:
                    position = end
                else:
                    position = sx + vx * dt, sy + vy * dt
            elif sentence:
                # Legacy saved/test legs have no endpoint. Their ray still
                # stops at the first closed edge of the confined region.
                return eden_map.walk(sx, sy, vx * dt, vy * dt, self.loc.id)
            else:
                position = sx + vx * dt, sy + vy * dt
        return eden_map.clamp(*position, self.loc.id) if sentence else position
    def arrive(self, tx, ty):
        self.arrival = None
        self.leg = None
        self._map_leg_end = None
        self._eden_leg_end = None
        if getattr(self, 'eden_sentence', None):
            tx, ty = eden_map.clamp(tx, ty, self.loc.id)
        elif eden_map.inside_cell(tx, ty):
            # An old island arrival must not move a released character back.
            if self.on_map:
                self.go_home()
            return
        self.gx, self.gy = tx, ty
        # zero speed is how the client is told to stop; it has no other signal
        self.send("userMove", id=0, dx=self.gx, dy=self.gy, vx=0, vy=0, t=0)
        GMAP.moved(self)
        self.update_chasers()
        # Deliberately no automatic entry here. Settlements occupy a whole
        # cell, so any short hop near one landed inside it and the map became
        # impossible to stay on. Going in is the button's job.

    def cmd_getInfo(self, p):
        who = int(p.get("id", 0))
        if who != 0:
            if rooms.is_player_id(who):
                self.send_other_player_info(who)
            else:
                self.send_npc_info(who)
            return
        self.send_player_info()
        self.push_vitals()

    # --- the character's numbers ------------------------------------------
    def send_player_info(self):
        """userInfo_Player for id 0, whole every time.

        Level, reputation, premium and money all ride here and only here:
        Gamer.userInfo is the one reader of afro/gold (setMoney is called by
        the mail window alone), so a purchase is followed by this frame
        again rather than by anything smaller.
        """
        pers = self.active or default_character()
        # No tr/tr_hours here until the player actually rents a transport.
        # Gamer.userInfo hands tr straight to TransportFactory.create, which
        # does not treat 0 as "none": it builds a TransObject(0), requests
        # its static info with ts_get_si and the player is riding a vehicle
        # type that does not exist. Leaving the key out leaves transport
        # undefined, which is what the client means by walking.
        #
        # With a rental in hand both go out together: MarksAndPlayersPan
        # draws the panel only when the object AND the hours are there, and
        # tr_hours is the countdown itself -- the client never recomputes it.
        riding = {}
        type_id = self.transport_now()
        if type_id is not None:
            riding = dict(tr=type_id,
                          tr_hours=transport.hours_left(self.transport[1]))
        self.send("userInfo_Player",
                  id=0, name=Str(pers["name"]), sex=pers["sex"],
                  res=Str(str(pers["res"])), ail=0, ally=1, clan=0, hl=0,
                  rental_type=type_id or 0,
                  rental_until=int(self.transport[1]) if type_id is not None else 0,
                  **self.character().player_info(), **riding)
        # The one frame that carries the purse: whatever moved it, a quest
        # whose fee it now covers, or no longer covers, is told (fee_recount).
        self.fee_recount()

    def push_money(self):
        self.send_player_info()

    def push_vitals(self):
        """HP and stamina go by usrUp, never by rp_info: Entity.userUpdate
        assigns hmax before hcur, while PersAttributes.rp_info assigns hp
        first and clamps it against the maximum it has not raised yet."""
        self.send("usrUp", id=0, **self.character().vitals())

    def push_stats(self, *, quest_xp=False, **groups):
        """Send rp_info unasked, whole or for the indexes named in
        attribs=/skills=/specs=. The client asks for this frame once per
        session and never again, so every change is pushed from here."""
        params = self.character().rp_info(**groups)
        if quest_xp:
            params['quest_xp'] = 1
        self.send("rp_info", **params)
        if getattr(self.combat, 'amax_sent', None) is not None:
            self.combat.sync_ap_ceiling()
        self.skill_recount()

    def _visible_player(self, pid):
        """Use the same visibility boundary for player cards and equipment."""
        other = ONLINE.by_pid(pid)
        if other is None or other.active is None or self.closed:
            return None
        if self.on_map:
            return other if GMAP.can_see(self, other) else None
        if (self.room is not None and other.room is self.room and not other.on_map
                and self in self.room.players and other in self.room.players):
            return other
        return None

    def send_other_player_info(self, pid):
        """Only describe players visible in this room or on the map."""
        if pid == ny27_runtime.PID and not ONLINE.by_pid(pid):
            NY.info(self)
            return
        other = self._visible_player(pid)
        if other is None and CHEATS and not self.on_map and self.room is not None:
            candidate = self.room.player(pid)
            if candidate is not None and candidate.peer == 'local-test-bot':
                training_ground.local_player_info(self, candidate)
                return
        if other is None:
            return
        self.send("userInfo_Player", **rooms.player_info(other))
        self.send("usrUp", **rooms.player_health(other))
        # The clan under his name: the figure exists now, and a fellow about
        # him before it did would have been lost (ClanInspector.fellow).
        CLANS.tag_for(self, other)

    def char_for_entity(self, entity_id):
        """Which character an entity id on this client's screen belongs to.

        Asked when the client wants somebody else's clothes and hands
        (ss_get;target=<id>;slot=3) so it can draw them. None for anything
        that is not a player -- the location's own inhabitants included --
        and the answer is then bare hands, which is what the client draws
        for a creature anyway. Hidden players receive the same empty answer.
        """
        if not rooms.is_player_id(entity_id):
            return None
        other = self._visible_player(entity_id)
        return other.char_id if other is not None else None

    def send_npc_info(self, npc_id):
        """Answer getInfo for one inhabitant.

        name is a numeric string id, not text: the client resolves it over HTTP
        against database/texts.xml. Passing the type id lets the stub there hand
        back the creature's internal name instead of a placeholder.

        ally must be truthy or every service this NPC offers is refused before
        a single frame is exchanged -- and false for a creature one fights
        (root MOB): the client draws an ally among creatures as a friend,
        green on the location's minimap, and one with no ally yet as a mob,
        yellow (DisplayMM.addPlayer). Every creature's dot is drawn on lch;
        newUser, before this frame, and redrawn later, so with ally=1 the
        same miners of one room came out half yellow, half green (the owner,
        2026-10-09, «Шахта: Третий ярус.»).
        """
        entry = self.room.npc(npc_id) if self.room is not None else None
        if not entry:
            return
        cell, type_id, root = entry
        if not ny27_quests.visible(self, type_id, cell):
            return
        cmd = world.USERINFO.get(root, "userInfo")
        # res is the creature's numeric type id. The client keeps its own copy
        # of mobs.xml and looks the record up by that id, then reads the art
        # folder off it, so neither the folder name nor the creature name works
        # here: both make the lookup miss and the path resolve to
        # mobs/undefined.xml.
        #
        # give_quests is indexed by the client: q_st;q_idx is a position in
        # this list (NPC.getGQIndex), so its order is part of the protocol
        # and quests.given_by keeps the table's. The client answers each
        # type here with a q_status, which is where availability is decided;
        # m_hello is a dead field (NPC.createHelloStrings never assigns).
        params = dict(id=npc_id, name=type_id, sex=0, res=type_id,
                      ail=0,
                      ally=0 if root == world.MOB else 1, lvl=1, rep=[0], bg_rep=0,
                      bg_pen=0,
                      give_quests=quests.given_by(type_id),
                      take_quests=quests.taken_by(type_id), m_hello=[],
                      can_set_home=0, can_banking=0, can_trophy=0,
                      can_repair=0, can_trade=0)
        # Flash caches the first status per NPC across visits. Avoid caching
        # a closed hatch before the player takes the mission from Frost.
        if (type_id == ny27_quests.MANSION_HATCH and self.loc.id == ny27_quests.MANSION_TOWN
                and ny27_runtime.mansion.entry_error(STORE, self, time.time())):
            params['give_quests'] = params['take_quests'] = []
        if type_id == ny27_quests.YAGA_CHEST:
            params['give_quests'] = params['take_quests'] = ny27_quests.chest_quests(self.loc, cell)
        if type_id == ny27_quests.BUNKER_GATE and self.loc.id == ny27_arena.OASIS:
            params['res'] = ny27_quests.BUNKER_DOOR_RES
        # These lifts offer only the bunker entry. Do not expose that list
        # to an unauthorized client: QuestInspector can still hold an earlier
        # positive q_status. Clearing the whole entry-only offer preserves
        # every remaining q_idx; the live take/hand-in checks also remain.
        if (params['give_quests']
                and all(t in quests.CLAN_BASE_ENTRIES for t in params['give_quests'])
                and not any(self.base_entry_allowed(quests.get(t)) for t in params['give_quests'])):
            params['give_quests'] = []
            params['take_quests'] = [t for t in params['take_quests']
                                     if t not in quests.CLAN_BASE_ENTRIES]
        holder = None
        if root == world.TRADER:
            rates = inventory.trade_rates(STORE, self.room.loc.id, type_id, self.char_id)
            # type_list is the price list itself, in order: the client builds a
            # TradeItem per entry and later refers to a purchase by that index,
            # not by the item's own id. It is the list at this place: a weapon
            # or set seller sells its city's band (shop_bands.py), and one
            # type stands in several cities; inventory.TradeSession keeps the
            # same place for the purchase.
            params.update(can_trade=1, can_repair=int(type_id not in (ufo_quests.MASTER, ny27_quests.TREE, ny27_quests.SNOWMAN)),
                          type_list=inventory.visible_stock(STORE, type_id, self.room.loc.id, self.char_id),
                          bg_objects=[], bg_obj_rep_req=[],
                          # One source, not two: the client draws prices
                          # with these and the server charges with the same.
                          **rates)
            if type_id in (ny27_quests.TREE, ny27_quests.SNOWMAN):
                self.inv.season_offers[self.room.loc.id, type_id] = tuple(params['type_list'])
                if not params['type_list']:
                    params['can_trade'] = 0
            if holdings.base_for(self.room.loc.id) is not None:
                params['can_repair'] = int(holdings.may_repair(
                    STORE, self.room.loc.id, type_id, self.char_id))
            if not holdings.may_serve(STORE, self.room.loc.id, type_id, self.char_id):
                params.update(can_trade=0, can_repair=0, type_list=[])
            if eden_shop.is_buyer(type_id):
                params.update(res=eden_shop.ART_TYPE, type_list=[], eden_shop=1)
            if trophies.is_registrar(type_id):
                # A trophy registrar sells and mends nothing: its only
                # service is "regTrophy" (NPCService.openService) -- but
                # Хассир, a trader first, keeps both (trophies.keeps_stall).
                params.update(can_trophy=1)
                if not trophies.keeps_stall(type_id):
                    params.update(can_trade=0, can_repair=0)
            # The flag of a warehouse a clan can take (holdings.py), in its
            # own room: it sells nothing and mends for the holders alone
            # (inventory.Inventory.repair refuses the rest), and names the
            # holder -- clan= here and a fellow about the flag right after
            # this frame. ClanInspector.userInfo can name only a clan the
            # client knows already and sets clanReg 0 on a frame with no
            # clan, so the fellow comes second: it makes the ClanInfo from
            # soc for any viewer, clanless ones too, and CharInfo draws
            # «Складом владеют:» over «<Клан>». Held by nobody, neither
            # goes and the caption stands alone. Every other warehouse's
            # flag is drawn as before.
            flag = holdings.flag_for(STORE, self.room.loc.id, type_id, self.char_id)
            if flag is not None:
                holder, mends = flag
                params.update(can_trade=0, can_repair=1 if mends else 0)
                if holder is not None:
                    params.update(clan=int(holder["clan_id"]))
                    if holder["paid_until"] and holdings.base_for(self.room.loc.id) is not None:
                        # A paid base has no second rent offer. Keep the flag
                        # and its open contact alive while the ACK retires.
                        params.update(give_quests=[], take_quests=[])
        elif root == world.MOB:
            base = (holdings.base_for(self.room.loc.id, type_id)
                    or holdings.guard_site(self.room.loc.id, type_id))
            if base is not None and base.kind == 'base':
                # Presentation only: warehouse identities and combat types stay native.
                if type_id == base.boss:
                    params['name'] = holdings.BASE_MASTER_NAME
                else:
                    params.update(name=(holdings.BASE_BODYGUARD_NAME if type_id in base.guards
                                        else holdings.BASE_GUARD_NAME), res=base.guards[0])
                holder = holdings.flag_for(STORE, base.loc, base.flag, self.char_id)[0]
                if holder is not None:
                    params.update(clan=int(holder['clan_id']))
                params['ally'] = int(holdings.member_of(STORE, holder, self.char_id))
        elif root == world.UPGRADER:
            # What its window turns into what, and for how many hundredths
            # of an ounce (upgrader.lists): the recipes a weapons master
            # gives, gun in and gun out (craft.py), and a set's rungs
            # (setcraft.py); empty lists for an upgrader of another service.
            params.update(upgrader.lists(type_id, self.room.loc.id))
        elif root == world.LESSOR:
            # Lessor.createTransList builds a TransObject per entry and asks
            # for its ts_si; the list is the whole of the rental window.
            params.update(give_transport=transport.offered_by(type_id, self.loc.id))
        elif root == world.HEALER:
            # Healer.as builds g_price from the same a_price, so only the
            # afro fee is ever shown; on_conv;op=1 charges this much: the
            # healer's own (npcs.healer_price, the original's 150 in
            # Вади-Хальфа), else MEDIC_PRICE. And «Прописка» beside the
            # healing, as the original's healers had it (NPC.userInfo puts
            # SET_HOME in the same support tab as HEAL).
            params.update(a_price=npcs.healer_price(type_id, MEDIC_PRICE),
                          can_set_home=1 if self.home_here(type_id) else 0)
        elif root == world.COMMONER:
            # A bank opens the storage (Gamer.proposeContact: Commoner plus
            # can_banking) and offers no "Прописка". With can_set_home the
            # client would put the support tab first (NPCService.openService),
            # and leaving the bank tab kills the bank (BankInterface.kill ->
            # Bank.kill clears gamer.bank) until the NPC is clicked again.
            # Other Commoners register homes only when explicitly listed
            # in npcs.json. An inhabitant with no service or quest opens
            # nothing (NPCService.openService has no tab to show).
            if inventory.is_bank(type_id):
                params.update(can_banking=1)
            elif self.home_here(type_id):
                params.update(can_set_home=1)
        # A mob's level paints the coloured shield beside its name; its usrUp
        # has to follow the userInfo at once, or the bar is drawn against a
        # maximum of 1200 (combat.md 5).
        params.update(self.combat.mob_info(npc_id))
        if root == world.MOB:
            rc = self.combat.rc
            mob = rc.mobs.get(npc_id) if rc is not None else None
            if mob is not None:
                # Use the final display type: base soldiers deliberately
                # share their guard's model, never their actual combat type.
                params['res'] = mobs.visual_type(params['res'], mob.stats.weapon_type_id)
        params.update(npcs.presentation(type_id, self.room.loc.id))
        fight = getattr(self.room, 'ny_fight', None)
        if fight and fight.route == 'bunker' and npc_id in self.room.combat.mobs:
            guard = self.room.combat.mobs[npc_id]
            params.update(name=guard.bunker_name, lvl=guard.level, res=type_id)
        elif fight and fight.mob and npc_id == fight.mob.eid:
            params.update(name=ny27_arena.NAMES[fight.route], lvl=fight.mob.level, res=type_id)
        self.send(cmd, **params)
        if holder is not None:
            self.send("fellow", id=npc_id, reg=int(holder["clan_id"]),
                      soc=Str(holder["name"]))
        self.combat.after_npc_info(npc_id)

    # --- transport --------------------------------------------------------
    def cmd_ts_get_si(self, p):
        """One vehicle's numbers, asked for every type a lessor offers.

        No cmdAck: TransportFactory.addCall sends this without registering
        one, and an acknowledgement here would be handed to whatever the
        player does next. What it does wait for is the ts_si itself --
        updateCall only reopens the five-deep request window when one
        arrives -- so a type this table has never heard of is still answered,
        with the placeholder frame transport.si_frame builds.
        """
        self.send("ts_si", **transport.si_frame(int(p.get("type", 0) or 0)))

    def cmd_rp_get_info(self, p):
        """Attributes, skills and specialisations, despite the name.

        Each group is a bitmask plus a dense list holding only the slots the
        mask sets. A specialisation with a negative value counts as not yet
        learned. The client sends this once per session (PersAttributes
        firstLoad), so this is the first and last time it asks.
        """
        self.push_stats()

    # --- training with a teacher ------------------------------------------
    def training_open(self, p):
        """ss_create;s_type=4: open the teacher's window.

        Training.proposeTrainingAck opens it on res=0 and shows "Невозможно
        начать обучение у <res>" otherwise. The window then needs nothing
        more from the server: it is built from the rp_info already held and
        from res/xmldocs/spec.xml over HTTP. The client only sends this from
        the teacher's own cell or a neighbouring one (Gamer.proposeContact),
        and the server asks for no less.
        """
        target = int(p.get("target", 0))
        # The room owns the inhabitants now; the record is still (cell, type, root).
        entry = self.room.npc(target) if self.room is not None else None
        if not entry or entry[2] != world.TEACHER:
            self.send("cmdAck", res=progression.ERR_NOT_FOUND)
            return
        if not progression.within_reach(self.pos, entry[0], self.loc.width,
                                        self.loc.height):
            self.send("cmdAck", res=progression.ERR_TOO_FAR)
            return
        self.training = target
        self.send("cmdAck", res=0)

    def training_upd(self, p):
        """ss_upd inside a training session: learn, forget, or close.

        Closing (s_status=0) is sent by Training.close without registering
        an acknowledgement handler, so answering it would hand the reply to
        whatever the client asks next. Learn and forget do register one, and
        its handler is empty: the window redraws from the rp_info that has
        to follow, and the purse from the userInfo_Player after it.
        """
        try:
            status = int(p.get("s_status", 0))
        except (TypeError, ValueError, OverflowError):
            self.send("cmdAck", res=progression.ERR_STATE)
            return
        if status == progression.UPD_CLOSE:
            self.training = None
            return
        # obj is a BigUINT: "x" plus the index in hex, no padding.
        try:
            idx = int(str(p.get("obj", "0")), 16)
        except ValueError:
            idx = -1
        char = self.character()
        bars = (char.hp_max, char.sp_max)
        try:
            res, (afro, gold) = spec_access_service.apply(STORE, char, status, idx)
        except storage.CommitError:
            self.inv.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Specialization operation failed for %s", self.char_id)
            self.send("cmdAck", res=progression.ERR_STATE)
            self.answer("Обучение не выполнено. Повторите попытку.")
            return
        why = None
        if status == progression.UPD_LEARN:
            if res == progression.ERR_SKILL:
                skill = progression.SPEC_SKILL[idx]
                why = 'Требует навык "%s" не ниже %d, у вас %d' % (
                    progression.SKILL_TITLES[skill], progression.SPEC_MIN_SKILL[idx],
                    char.skill_level(skill))
            elif res == progression.ERR_MONEY:
                # The purse keeps gold in hundredths: 7500 is the window's 75.
                cur = auction.AFRO if afro else auction.GOLD
                why = "Специализация стоит %s, у вас %s" % (
                    auction.money_text(afro or gold, cur),
                    auction.money_text(char.afro if afro else char.gold, cur))
        self.send("cmdAck", res=res)
        if res != 0:
            # The window shows nothing on a refusal (trainingAck is empty),
            # and ErrorReport has a text for 45 alone -- «не хватает навыков
            # для использования этого предмета» -- none for 20, the money.
            # So the reason goes to the chat the player has open, whatever
            # SERVER_CHAT says: it answers his own click on «Изучить», and
            # without it the button just did nothing.
            if why:
                self.answer(why)
            return
        # Pouch specialisations lend attributes only while learned. Recount
        # on learning as well as forgetting; neither changes the item row.
        self.inv.refresh_gear()
        if status == progression.UPD_FORGET:
            # Removing gear can remove a bonus supporting another weapon.
            while self.inv.over_level_to_bag(notify=True):
                self.inv.refresh_gear()
        attribs = ({progression.SPEC_ATTRIB[idx]}
                   if progression.SPEC_ATTRIB[idx] is not None else set())
        self.push_stats(attribs=attribs, skills=set(), specs={idx})
        if status == progression.UPD_FORGET and (char.hp_max, char.sp_max) != bars:
            # Forgetting a strength or agility specialisation takes its levels
            # off the attribute, and four of a bar's maximum with each: only
            # usrUp carries that (progression.moves_vitals).
            self.push_vitals()
        self.push_money()
        # Flash retains previously queried exam offers across NPC visits.
        for quest_type in self.spec_quest_statuses.get(idx, ()):
            self.send_quest_status(quest_type)

    def cmd_ss_get_si(self, p):
        """Static info for one item type.

        ItemFactory keeps at most five of these in flight and only releases a
        slot when the answer arrives, so an unknown type still has to be
        answered or the queue never drains and the shop stays empty.
        """
        type_id = int(p.get("type", 0))
        info = items.static_info(type_id)
        if not info:
            log.warning("  ??    no such item type %d", type_id)
            return
        command, params = info
        import gold_trade
        params = dict(params, **gold_trade.client_fields(type_id))
        params.update(eden_shop.client_fields(type_id))
        # The client's Q badge is independent of server-side binding and death protection.
        if type_id in ny27_quests.ny.PERSONAL:
            params['quest'] = 0
        self.send(command, **params)

    def windows_gone(self):
        """Forget every session window the server thinks is open: the stall,
        the bank, the teacher, a bag on the ground, any other NPC's.

        For a new ss_create, whichever it is. Every such window on the client
        is modal (SceneShifter's UIPanels, mode:true), so a player asking for
        a new one has none of the others open, whether or not their close
        ever arrived: a bank opened from 2424's quests tab and shut without
        the bank tab ever being drawn sends none. Left set, the old one would
        take the new session's ss_upd for its own, since cmd_ss_upd asks a
        bag on the ground first, then a stall, then the bank, then a teacher
        -- a teacher's "learn" (2) read as a stall's "sell" or a bank's
        "take", the repair window's afro repair (3) as a bag's "take all"."""
        self.inv.trade = None
        self.inv.bank = None
        self.training = None
        self.combat.loot = None
        self.upgrader.close()
        self.npc_session = None

    def cmd_ss_create(self, p):
        """Open a session with an NPC: trade, bank, training and the rest --
        or, with s_type=2, propose a barter to another player (barter.py)."""
        # Whatever a closed barter still had on its way has arrived.
        self.barter.new_session()
        if int(p.get("s_type", -1) or 0) == barter.SESSION_BARTER:
            self.barter.propose(p)
            return
        if self.barter.refuse_other_session():
            return
        self.windows_gone()
        if int(p.get("s_type", -1) or 0) == inventory.SESSION_BANK:
            self.inv.open_bank(p)
            return
        if int(p.get("s_type", 0) or 0) == progression.SESSION_TRAINING:
            self.training_open(p)
            return
        if int(p.get("s_type", -1) or 0) == inventory.SESSION_TRADE:
            self.inv.open_trade(p)
            return
        if int(p.get("s_type", -1) or 0) == combat.SESSION_LOOT:
            self.combat.open_loot(p)
            return
        if int(p.get("s_type", -1) or 0) == upgrader.SESSION_UPGRADE:
            self.upgrader.open(p)
            return
        self.npc_session = int(p.get("s_type", 0) or 0)
        self.send("cmdAck", res=0)

    def cmd_ss_upd(self, p):
        """Acknowledge only the ss_upd frames the client waits on.

        s_status=0 closes the session, and every session class sends it
        bare -- Trade, Bank, Upgrade, Training and Loot from close(), Barter
        from close(), TrophyManager from closeSession() -- with no
        XMLCCallStack.addCall. Answering it handed the acknowledgement to
        whatever the player did next, so closing a shop was enough to put
        the queue off by one for the rest of the session.

        Barter has three more that go out bare: 2 deny (denyBarter and the
        proposer's awaitingAnswer), 5 apply and 6 break (readyToBarter). The
        same numbers in a trade session are sell, gold repair and trophy
        registration, all of which do register, so the session has to be
        known -- and a deny comes from the side that never sent ss_create.
        Both sides of a barter hold it (barter.Barter.deal), so it is asked
        first; what a barter already closed still sends is handle()'s.
        """
        if self.barter.ss_upd(p):
            return
        # Inside an open stall the code is buy/sell/close, and close carries
        # no acknowledgement at all (Trade.close registers none). A loot
        # bag on the ground is the same shape (Loot.close).
        if self.combat.ss_upd(p):
            return
        if self.inv.ss_upd(p):
            return
        # The bank: put, take, expand, close (inventory.bank_upd).
        if self.inv.bank_upd(p):
            return
        # The trophy collection, s_type=6: the show (1, 3) and delete (4).
        if self.trophies.ss_upd(p):
            return
        # The upgrader's window, s_type=5: close (0, bare) and upgrade (1),
        # of a gun (craft.py) or a piece of a set (setcraft.py).
        if self.upgrader.ss_upd(p):
            return
        if self.training is not None:
            self.training_upd(p)
            return
        s_status = int(p.get("s_status", 0) or 0)
        if s_status == 0:
            self.npc_session = None
            return
        # A stale registration after leaving the trader is not a successful sale.
        if s_status == inventory.UPD_REG_TROPHY and p.get("obj"):
            self.send("cmdAck", res=progression.ERR_TOO_FAR)
            return
        self.send("cmdAck", res=0)

    def cmd_ss_get_di(self, p):
        # Every real instance the client meets asks for this, through the
        # same window of five as ss_get_si; the sixth item stalls without it.
        # A mob's weapon is an instance too, just not one in the database.
        parsed = inventory.parse_oid(p.get('obj'))
        if CHEATS and parsed and self.room is not None:
            for actor in self.room.players:
                if actor.peer == 'local-test-bot':
                    row = actor.inv.store.item(parsed[0])
                    if row and (row['type_id'], row['root']) == parsed[1:]:
                        self.send(inventory.DI_COMMAND[row['root']], **inventory.di_params(row, actor.inv.store))
                        return
        if parsed and parsed[0] >= training_ground.SERIAL_BASE:
            # Late replies after leaving a range are empty real-instance frames,
            # never a virtual mob weapon with a different dynamic-info schema.
            self.inv.ss_get_di(p)
            return
        if self.combat.ss_get_di(p):
            return
        self.inv.ss_get_di(p)

    def cmd_ss_move(self, p):
        self.inv.ss_move(p)

    def cmd_ss_use(self, p):
        self.inv.ss_use(p)

    def cmd_ss_heap_c(self, p):
        self.inv.ss_heap_c(p)

    def cmd_ss_get_s_si(self, p):
        """What a clothing set is: exactly one ss_si_set per request.

        SetManager holds five of these in flight and frees a place only when
        an answer arrives, so an unknown type is answered too, with a set that
        says nothing, and so is a request this handler fails on -- handle()
        would send nothing at all after an exception, and one place in the
        window would be gone for the rest of the session. Never a cmdAck: the
        client registers none for this command. The name ids sets.frame puts
        in are the ones names.ALL carries (sets.strings); the empty string of
        the fallback is too. There is no string 0 to fall back on: SetObject
        asks the collector for whatever id arrives, and a missing one costs
        the player the login screen.
        """
        raw = p.get("type", 0)
        try:
            set_type = int(raw)
        except (TypeError, ValueError):
            log.warning("  ??    ss_get_s_si for a type that is no number: %r", raw)
            self.send("ss_si_set", **sets.fallback(raw))
            return
        try:
            params = sets.frame(set_type)
        except Exception:
            log.exception("  !!    ss_get_s_si for %d failed; answering with an empty set", set_type)
            params = sets.fallback(set_type)
        self.send("ss_si_set", **params)

    def cmd_ss_get(self, p):
        if CHEATS and self.room is not None:
            actor = self.room.player(int(p.get('target', 0) or 0))
            mask = int(p.get('slot', 0) or 0)
            if (actor is not None and actor.peer == 'local-test-bot'
                    and mask in (inventory.MASK_WEAR, inventory.MASK_HANDS, inventory.MASK_WEAR | inventory.MASK_HANDS)):
                training_ground.local_equipment(self, actor, p)
                return
        # Answered whatever the target: the ss_ack queue is FIFO and the
        # client slices the list by the mask it remembers sending. A mob
        # answers with the weapon it holds, which picks its animation set.
        # The one exception is a barter window's bag request that its close
        # overtook: Barter.kill took the handler for it off that queue.
        if self.barter.swallow_get(p):
            return
        if self.combat.ss_get(p):
            return
        # The trophy collection's own list (slot=16 in an s_type=6 session),
        # and anybody's show (slot=32, the inspect window's too).
        if self.trophies.ss_get(p):
            return
        self.inv.ss_get(p)

    def cmd_resurrect(self, p):
        self.combat.resurrect(p)

    def cmd_e_get_si(self, p):
        # Effects are not modelled yet, but EffectsFactory keeps five of these
        # in flight and only releases a slot on the answer.
        self.combat.e_get_si(p)

    def cmd_e_get_di(self, p):
        self.combat.e_get_di(p)

    def cmd_q_list(self, p):
        """The quest log, asked for once per entry into a location or the map.

        Two parallel lists, instance ids and their types. For each entry the
        client then asks q_si for a type it has not seen and q_di for the
        instance -- one request in flight at a time, so a missing answer
        anywhere wedges the whole quest pipeline.
        """
        self._quest_status_snapshot = None
        rows = STORE.quests(self.char_id) if self.char_id else []
        rescue = next((r for r in rows if r['type'] == ny27_quests.RESCUE), None)
        if rescue and ny27_quests.mandarin_expired(rescue):
            with storage.atomic(STORE.db):
                expired = (STORE.lock_quest_character(self.char_id) and
                           ny27_quests.expire_mandarins_locked(STORE, self.char_id, rescue['q_id'], self.inv))
            if expired:
                self.answer(ny27_quests.expiry_notice())
            rows = STORE.quests(self.char_id)
            rescue = next((r for r in rows if r['type'] == ny27_quests.RESCUE), None)
        ny27_quests.watch_mandarins(self, STORE, rescue)
        self.send("q_list", q_id=[r["q_id"] for r in rows],
                  q_types=[r["type"] for r in rows])

    # --- mail ----------------------------------------------------------------
    # The whole cycle is in mail.py. The client asks for the inbox the
    # moment it lands in a location (LocationInterface.checkNewLetter) and
    # every one of the five commands expects an acknowledgement first.
    def cmd_chkml(self, p):
        self.mail.chkml(p)

    def cmd_getml(self, p):
        self.mail.getml(p)

    def cmd_sndml(self, p):
        self.mail.sndml(p)

    def cmd_uldml(self, p):
        self.mail.uldml(p)

    def cmd_rmvml(self, p):
        self.mail.rmvml(p)

    # --- auction ---------------------------------------------------------------
    # auction.py. ah_create and ah_op each get exactly one cmdAck (both are
    # in EXPECTS_ACK); ah_search gets none and exactly one ah_sresult.
    def cmd_ah_search(self, p):
        self.auction.search(p)

    def cmd_ah_create(self, p):
        self.auction.create(p)

    def cmd_ah_op(self, p):
        self.auction.op(p)

    # --- party -----------------------------------------------------------------
    def cmd_p_op(self, p):
        """One command for the whole party protocol (party.py). op 5 asks
        for the roster and is not acknowledged; see expects_ack."""
        PARTIES.op(self, int(p.get("op", -1) or 0), int(p.get("id", 0) or 0))

    def party(self):
        """This player's party, or None: combat asks it whom a stray round
        passes by (Fighter.allied)."""
        return PARTIES.party_of(self)

    # --- clans (clans.py) ----------------------------------------------------
    # Each of the four answers exactly one cmdAck whatever happens inside
    # (clans.Clans.command); the purse a founding or the treasury writes is
    # booked through MONEY_CAUSE and the Store's own sources.
    def cmd_head(self, p):
        CLANS.command(self, "head", p)

    def cmd_admit(self, p):
        CLANS.command(self, "admit", p)

    def cmd_apply(self, p):
        CLANS.command(self, "apply", p)

    def cmd_gg_info(self, p):
        CLANS.command(self, "gg_info", p)

    # --- quests ------------------------------------------------------------
    # The model is in quests.py and recon/analysis/quests.md 1-2. What matters
    # here: q_status/q_si/q_di are pipelined one at a time and must each be
    # answered with a frame, q_st/q_co/q_ca each expect exactly one cmdAck,
    # and after q_st the server itself has to push the new instance's q_di,
    # or the quest never reaches the journal (the client adds nothing on the
    # ack alone, QuestInspector.getAck).

    def skill_level(self):
        """The player's best skill level, the number quest.level is held to."""
        return self.character().level

    def base_entry_allowed(self, quest):
        """Recheck the paid lease even for an old or fight-delayed passage."""
        if quest.type not in quests.CLAN_BASE_ENTRIES:
            return True
        member = STORE.clan_member(self.char_id) if self.char_id else None
        # 0 and 16777215 are clanless wire sentinels, even if an old import
        # left matching rows. Never trust a cached character/clan label.
        loc = getattr(self, 'loc', None)
        return bool(member and type(member['clan_id']) is int
                    and 0 < member['clan_id'] <= accounts.Store.CLAN_MAX_ID
                    and loc is not None and travel.quest_way(loc, quest.type) is not None
                    and holdings.paid_base_for(STORE, loc.id, self.char_id) is not None)

    def bar_entry_allowed(self, quest):
        """Bar entry/vouchers need a current resident; the exit stays free.

        Read persisted status for these services only. A stale session or an
        expiring status cannot authorize a later hand-in or held passage.
        """
        if quest.type != quests.BAR_ENTRY and quest.type not in quests.BAR_RESIDENT_SERVICES:
            return True
        loc = getattr(self, "loc", None)
        target = quests.BAR_STREET if quest.type == quests.BAR_ENTRY else quests.BAR_LOCATION
        if loc is None or loc.id != target or not self.char_id:
            return False
        row = STORE.character(self.char_id)
        allowed = bool(row and row["premium"] in (residence.REGISTRATION, residence.PERMIT)
                       and (row["premium_until"] is None or row["premium_until"] > time.time()))
        if allowed and quest.type == quests.BAR_VOUCHER_ISSUE:
            # Old voucher holders redeem theirs; status renewal never creates
            # another entitlement, even after the paid voucher was removed.
            owned = quests.recovery_owned_counts(STORE, self.char_id, (quests.BAR_VOUCHER,))
            return (owned is not None and not owned[quests.BAR_VOUCHER]
                    and not STORE.account_quest_claimed(
                        self.char_id, (quests.BAR_VOUCHER_PAYOUT,)))
        return allowed

    def quest_available(self, quest, state=None):
        """Whether this player may take or carry the quest right now.

        "Available" on the client gates both lists: a type with status=0
        drops out of the giver's offers and out of the taker's unfinished
        list alike (QuestInspector.getGQs/getTQs check quest.available), so
        a quest already in the log must stay available until handed in --
        unless its level requirement no longer holds. A quest past its cap
        (max_level) is nobody's above it, carried or not, or «Назад, в долину»
        taken at the second level would stay a ticket back for good. A raised
        minimum also applies to old active quests. The taker's window drops
        it then, and the journal can still drop it (q_ca).

        A chain (need_quest, need_any) offers a quest only once what comes
        before it is handed in, and a one-off quest handed in is gone for
        good; a quest of once a day (per_day) handed in today is gone until
        the day's reset. All three are asked of the history,
        char_quests_done. The last needs no word at the hand-in: one
        instance at a time, and none taken on a day it was handed in, is
        never two hand-ins in a day. The other branch of a choice
        (excludes) is gone once one of its quests is in the log or the
        history, unless one of this one's own was handed in first
        (excluded) -- which q_st asks through here, and q_co
        writes: the hand-in that makes the history is what closes it. A
        quest that pays into a specialisation may ask for it learned
        (requires_spec), and a lesson is gone once what it trains is at
        the top (until_max, quests.Quest.maxed). A kill quest whose fee is
        paid at the take (quests.Quest.fee_at_take) is not offered to a
        purse short of it, and a quest that lends what is used up by its
        use -- rounds, medicine (quests.lends_consumables) -- lends it once
        a day: the day it did, it is not offered again (Store.lent_at),
        whether it was handed in or dropped since -- unless it was dropped
        with all of it back, nothing used (cmd_q_ca strikes the loan, and so
        does keep_lent taking all of it back away from its stay_in): a
        lesson dropped by mistake is the player's to take again at once.
        """
        if quest.type in ny27_quests.TYPES and not ny27_quests.available(self, STORE, quest.type, state):
            return False
        if quest.type in ufo_quests.QUESTS and not ufo_quests.available(self, quest, STORE):
            return False
        if quest.type == transmutation.EXCAVATION and not transmutation.available(self):
            return False
        if quest.type in quests.BOER_RECOVERY_SERVICES and (not self.char_id
                or quests.boer_recovery_plan(
                    STORE, self.char_id, quest.type, self.inv.bag_pieces()) is None):
            return False
        if not eden.allowed(self, quest):
            return False
        if not self.base_entry_allowed(quest):
            return False
        if not self.bar_entry_allowed(quest):
            return False
        if (quest.type in quests.CLAN_BASE_EXITS
                and (getattr(self, 'loc', None) is None
                     or travel.quest_way(self.loc, quest.type) is None)):
            return False
        if quest.type == training_ground.EXIT_QUEST:
            return False
        if quest.type == training_ground.ENTRY_QUEST and not training_ground.entry_available(self):
            return False
        if quest.type in residence.QUESTS and not residence.allowed(self.character(), residence.QUESTS[quest.type]):
            return False
        base = holdings.rent_site(quest.type)
        if base is not None:
            loc = getattr(self, "loc", None)
            if loc is None or holdings.rent_refusal(STORE, base, self.char_id, loc.id, check_funds=False):
                return False
        if (quests.acquisition_blocked(quest) or quest.over_cap(self.skill_level())
                or not quest.base_level_ready(self.skill_level())):
            return False
        if quest.type in quests.LABORANT_QUESTS:
            loc = getattr(self, "loc", None)
            lab_now = bosses.clock()
            lab_cycle = quests.laborant_cycle(lab_now)
            if (loc is None or loc.id != quests.LABORANT_LOC
                    or not quests.laborant_available(STORE, lab_cycle, now=lab_now)):
                return False
        carried = bool(self.char_id) and (quest.type in state.active if state is not None
                                        else STORE.has_quest(self.char_id, quest.type))
        done = state.done if state is not None else lambda t: STORE.quest_done(self.char_id, t)
        if quest.type in (215, 218) and self.char_id and any(done(t) for t in (215, 218)):
            return False
        if quest.type == 216 and self.char_id and any(done(t) for t in (215, 217, 218)):
            return False
        # A previously repeatable quest may have become one-off while its
        # next instance was still in the journal. History wins over it;
        # cancellation remains available and does not consume its inputs.
        if self.char_id and not quest.repeatable and done(quest.type):
            return False
        if self.char_id and quest.account_daily_gold and STORE.account_daily_quest_claimed(
                self.char_id, quest.type, self.day_start()):
            return False
        if state is not None and quest.type in ny27_quests.YAGA_QUESTS:
            history = ny27_quests.yaga_history(STORE, self.char_id, state)
            if history.intersection(quest.account_once_group) or not history.issuperset(quest.need_account):
                return False
        else:
            if (self.char_id and quest.account_once_group
                    and STORE.account_quest_claimed(self.char_id, quest.account_once_group)):
                return False
            if not quest.account_prerequisites_met(STORE, self.char_id):
                return False
        # A row a timed window keeps (events.py, data/schedule.json quests):
        # on offer -- and, carried, at its taker's -- only while it is open.
        if not events.quest_open(quest.type, carried):
            return False
        # A warehouse box's row (quests: holders) only to the holders, and
        # carried too: the site may have changed hands since the take.
        if quest.holders and self.box_refusal(quest) is not None:
            return False
        gold_site = holdings.gold_site(quest.type)
        if gold_site is not None and holdings.gold_refusal(
                STORE, gold_site, self.char_id, self.day_start()) is not None:
            return False
        if not quest.prerequisites_met(done, carried=carried):
            return False
        if not prototype.cellar_allowed(STORE, self.char_id, quest.type):
            return False
        if (quest.requires_spec or quest.rew_spec_xp or quest.type in quests.BERT_EXCHANGES) and (
                not self.char_id or not quest.training_skill_ready(self.character())):
            return False
        if carried:
            return True
        if quest.type in (887, 888) and not quests.boer_letters_available(STORE, self.char_id):
            return False
        # A craftsman's step (setcraft.py) only for the piece in the bag.
        if not setcraft.offered(quest, self.inv.bag_pieces):
            return False
        if not self.char_id:
            return not (quest.need_all or quest.need_any or quest.need_account or quest.requires_spec)
        if any(self.character().spec[i][0] < 0 for i in quest.requires_spec):
            return False
        if quest.maxed(self.character().skill, self.character().spec):
            return False
        if quest.fee_at_take and not self.fee_ready(quest):
            return False
        if quests.lends_consumables(quest):
            lent_at = (state.loans.get(quest.type) if state is not None
                       else STORE.lent_at(self.char_id, quest.type))
            if lent_at is not None and lent_at >= self.day_start():
                return False
        if quest.per_day:
            if quest.type == quests.LABORANT_DETAIL:
                last = state.last(quest.type) if state is not None else None
                count = (int(last is not None and last >= lab_cycle) if state is not None
                         else STORE.quests_done_since(self.char_id, lab_cycle, [quest.type]))
            else:
                count = (state.today(quest.type) if state is not None
                         else STORE.quests_done_since(self.char_id, self.day_start(), [quest.type]))
            if quest.done_for_today(count):
                return False
        # A plant's line resting after its cycle (quests: cooldown).
        if quest.cooldown:
            since = int(time.time()) - quest.cooldown
            if state is not None:
                last = state.last(quest.type)
                cooling = last is not None and last >= since
            else:
                cooling = STORE.quests_done_since(self.char_id, since, [quest.type])
            if cooling:
                return False
        excluded = self.excluded(quest, state) if state is not None else self.excluded(quest)
        if excluded:
            return False
        return True

    def excluded(self, quest, state=None):
        """Whether the other branch keeps this quest from this character
        (quests: excludes): one of the types it names is in his log or his
        history. Not when a quest of its own branch (Quest.branch) was the
        first of the two handed in (STORE.first_done): a character that
        walked into both of the valley's tutorials before the rule goes on
        with the one he handed a quest of in first -- its slippers and its
        panama once, not never -- and the other's rest is shut. The history
        only grows, so that first hand-in stays first. Nor while a quest in
        his log asks for what this one pays (Quest.feeds): such a character
        with Зула's «Друзья» in the journal still gets the cow's milk for
        it, whichever branch came first. A character made under the rule
        never has a step of the other branch in his log or his history, so
        for him neither opens anything."""
        cid = self.char_id
        touched = (lambda t: t in state.active or state.done(t)) if state is not None else \
                  (lambda t: STORE.has_quest(cid, t) or STORE.quest_done(cid, t))
        if not quest.excluded_by(touched):
            return False
        first = (state.first_done(quest.branch + quest.excludes) if state is not None
                 else STORE.first_done(cid, quest.branch + quest.excludes))
        if first in quest.branch:
            return False
        types = state.active if state is not None else (r["type"] for r in STORE.quests(cid))
        carried = (quests.get(t) for t in types)
        return not any(q is not None and quest.feeds(q) for q in carried)

    def quest_status_state(self, quest_type=None):
        """Share history across status requests, never across an entry/write.

        Two-second expiry also bounds stale display after an external DB edit.
        Action handlers deliberately keep using uncached availability checks.
        """
        if not self.char_id:
            return None
        now = time.monotonic()
        loc = getattr(self, "loc", None)
        key = (self.char_id, STORE.quest_revisions.get(self.char_id, 0),
               self.day_start(), getattr(loc, "id", None))
        cached = getattr(self, "_quest_status_snapshot", None)
        requested = set()
        if quest_type is not None:
            requested.add(quest_type)
            if quest_type in ny27_quests.CHILDREN or quest_type == ny27_quests.CAMP_TOYS:
                requested.update(ny27_quests.CHILDREN)
            elif quest_type in ny27_quests.YAGA_QUESTS:
                requested.update(ny27_quests.YAGA_QUESTS)
            elif quest_type in ny27_quests.BUNKER_BONUSES:
                requested.update(ny27_quests.BUNKER_BONUSES)
            elif quest_type in ny27_quests.EXCHANGE_LIMITS:
                requested.update(ny27_quests.EXCHANGE_LIMITS)
            if quest_type in (215, 216, 218):
                requested.update((215, 217, 218))
            q = quests.get(quest_type)
            if q is not None:
                requested.update(q.need_all + q.need_any + q.until_done + q.branch + q.excludes)
        missing = (cached is not None and cached[2].types is not None
                   and not requested <= cached[2].types)
        if cached is None or cached[0] != key or cached[1] <= now or missing:
            types = None
            if loc is not None:
                room = getattr(self, "room", None)
                npcs_here = ({n.type_id for n in room.npcs.values()} if room is not None
                             else {t for _cell, t in loc.spawns})
                offered = quests.status_types_for(npcs_here)
                offered.update(requested)
                if missing and cached[0] == key:
                    offered.update(cached[2].types)
                types = set(offered)
            state = quest_state.QuestState(STORE.db, self.char_id, key[2], types)
            self._quest_status_snapshot = (key, now + quest_state.SNAPSHOT_TTL, state)
            return state
        return cached[2]

    def box_refusal(self, quest):
        """Why a warehouse box's row (quests: holders) is not this
        character's now, or None (holdings.box_refusal: the holding clan,
        a day in it, one character of the account since the day's reset)."""
        account = self.account["id"] if self.account else None
        return holdings.box_refusal(STORE, quest, self.char_id, account, self.day_start())

    @staticmethod
    def day_start(now=None):
        """The last daily reset (DAILY_RESET_TIME minutes past UTC
        midnight), as a unix time: the day of the daily limit and of the
        once-a-day quests alike."""
        return events.day_start(time.time() if now is None else now, DAILY_RESET_TIME)

    def daily_available(self):
        """Repeatable hand-ins left today, counted from the last daily reset
        (DAILY_MAX: a one-off quest does not count, nor a service or a way,
        counts_daily)."""
        if not self.char_id:
            return DAILY_MAX
        return max(0, DAILY_MAX - STORE.quests_done_since(
            self.char_id, self.day_start(),
            [t for t in quests.repeatable_types() if not travel.is_quest_way(t)]))

    @staticmethod
    def counts_daily(quest):
        """Whether a hand-in of this quest is one of the day's (DAILY_MAX):
        a repeatable quest that is neither a service (quests: service) nor
        a way (travel.is_quest_way) -- a ride or a cashing is no day's
        task, and the ways were never counted."""
        return bool(quest.repeatable) and not quest.service \
            and not travel.is_quest_way(quest.type)

    @staticmethod
    def log_exempt(quest):
        """Whether a quest takes no place in the server's count of the
        journal (QUEST_LOG_CAPACITY): a way or a service."""
        return quest is not None and (quest.service or travel.is_quest_way(quest.type))

    def fee_ready(self, quest):
        """Whether the purse covers the quest's fee (cost_afro, cost_gold) --
        and the bag holds what a craft row asks beyond its things (a
        salvage's broken gun, craft.ready), which is told and refused the
        same way."""
        quest = eden.priced(quest, getattr(self, "eden_sentence", None))
        if not eden.allowed(self, quest):
            return False
        if quest.type == training_ground.EXIT_QUEST:
            return False
        if quest.type == training_ground.ENTRY_QUEST and not training_ground.entry_available(self):
            return False
        if quest.type in residence.QUESTS and not residence.allowed(self.character(), residence.QUESTS[quest.type]):
            return False
        if not quest.has_fee:
            return craft.ready(self, quest)
        return quest.affordable(*self.inv.money()) and craft.ready(self, quest)

    def fee_gate(self, params):
        """A q_di_*'s complete flag, AND the purse covering the quest's fee
        (quests: cost_afro, cost_gold): the client shows the hand-in button
        on complete=1 alone (QuestInterface.openDescription), and any
        non-zero answer to q_co it words as the daily limit
        (QuestInspector.takeAck -> ErrorReport 44), so a fee refused at the
        hand-in could not be explained. Short of it, the journal says not
        complete and the NPC shows the notfinish. What the client was told
        is kept (fee_shown) for fee_recount. The stored complete flag stays
        the task's own: the kills, the bag. A kill quest paid its fee at the
        take (quests.Quest.fee_at_take): its flag is the kills' alone."""
        quest = quests.get(params.get("q_type", 0) or 0)
        if quest is None or not quest.has_fee or quest.fee_at_take or not self.char_id:
            return params
        shown = bool(params.get("complete")) and self.fee_ready(quest)
        self.fee_shown[int(params.get("q_id", 0) or 0)] = shown
        return dict(params, complete=1 if shown else 0)

    def fee_recount(self):
        """The purse changed: every quest with a fee whose journal entry the
        client holds (fee_shown) is told again where the answer moved --
        complete now that the purse covers the fee, or no longer. Not a kill
        quest: it paid its fee at the take (quests.Quest.fee_at_take),
        because a q_di_kill_mobs whose kills did not change makes the client
        print «Убит персонаж для задания ... (undefined из undefined)»
        (LocationInterface.killMob), so a purse that fell short after its
        last kill could not be told, and the hand-in the client still
        offered would be refused as «дневной лимит» (QuestInspector.takeAck
        -> ErrorReport 44)."""
        if not quests.HAS_FEES or not self.fee_shown or self.closed or not self.char_id:
            return
        for row in STORE.quests(self.char_id):
            q_id = row["q_id"]
            quest = quests.get(row["type"])
            if q_id not in self.fee_shown or quest is None or not quest.has_fee \
                    or quest.kind == quests.KILL_MOBS:
                continue
            if (bool(row["complete"]) and self.fee_ready(quest)) != self.fee_shown[q_id]:
                cmd, params = quest.di_frame(q_id, json.loads(row["progress_json"]),
                                             row["complete"])
                self.send(cmd, **params)

    def skills_ready(self, quest):
        """Only trained base levels count, never equipment bonuses or other skills."""
        return all(self.character().skill[i][0] >= level
                   for i, level in quest.complete_skills)

    def _forget_skill_quest(self, q_id):
        self.skill_shown.pop(q_id, None)
        types = getattr(self, "_skill_quest_types", None)
        if types is not None:
            types.pop(q_id, None)

    def skill_gate(self, params):
        """A talk can be taken before its skill goal, but not handed in.

        The stored flag remains the mission's own, as with fee_gate. Track
        skill readiness separately so purse changes cannot cause duplicate
        journal updates. The client shows the unfinished reply on complete=0.
        """
        quest = quests.get(params.get("q_type", 0) or 0)
        if quest is None or not quest.complete_skills or not self.char_id:
            return params
        q_id = int(params.get("q_id", 0) or 0)
        ready = self.skills_ready(quest)
        self.skill_shown[q_id] = ready
        types = getattr(self, "_skill_quest_types", None)
        if types is None:
            types = {}
            self._skill_quest_types = types
        types[q_id] = quest.type
        return dict(params, complete=int(bool(params.get("complete")) and ready))

    def skill_recount(self):
        """A skill changed: tell the journal only when its level goal crosses."""
        if not self.skill_shown or self.closed or not self.char_id:
            return
        types = getattr(self, "_skill_quest_types", None)
        if types is not None:
            changed = False
            for q_id, shown in self.skill_shown.items():
                q_type = types.get(q_id)
                quest = quests.get(q_type) if q_type is not None else None
                if quest is None or not quest.complete_skills \
                        or self.skills_ready(quest) != shown:
                    changed = True
                    break
            if not changed:
                return
        for row in STORE.quests(self.char_id):
            quest = quests.get(row["type"])
            if row["q_id"] not in self.skill_shown or quest is None \
                    or not quest.complete_skills:
                continue
            if self.skills_ready(quest) != self.skill_shown[row["q_id"]]:
                cmd, params = quest.di_frame(row["q_id"], json.loads(row["progress_json"]),
                                             row["complete"])
                self.send(cmd, **params)

    def npc_type(self, npc_id):
        """type_id of an inhabitant of this location, or None."""
        # The room owns the inhabitants; the record is still (cell, type, root).
        entry = self.room.npc(int(npc_id or 0)) if self.room is not None else None
        return entry[1] if entry else None

    def quest_npc_reachable(self, npc_id):
        """Quest mutations require the native contact cell, not a walk's endpoint."""
        entry = self.room.npc(int(npc_id or 0)) if self.room is not None else None
        if (entry and not self.on_map and progression.within_reach(
                self.live_cell(), entry[0], self.loc.width, self.loc.height)):
            return True
        self.send("cmdAck", res=progression.ERR_TOO_FAR)
        return False

    def cmd_q_status(self, p):
        """Availability of one type, asked once per type per NPC visit.

        name is a string id and has to be one the preload carried; q_type is
        the category (marker frame over the NPC). A type not in the table is
        simply unavailable, but the frame is still owed.
        """
        self.send_quest_status(int(p.get("q_type", 0)), refresh=False)

    def send_quest_status(self, quest_type, *, refresh=True):
        """Unsolicited changes must not acknowledge a different Flash quest request."""
        quest = quests.get(quest_type)
        if not quest:
            self.send("q_status", type=quest_type, status=0, name=0, q_type=0)
            return
        for idx in quest.requires_spec:
            self.spec_quest_statuses.setdefault(idx, set()).add(quest_type)
        state = self.quest_status_state(quest_type)
        status = int(bool(self.quest_available(quest, state)))
        name = ny27_quests.quest_name_id(self, STORE, quest, state)
        if status and quest_type in getattr(self, '_season_previews', {}):
            self.send_season_preview(quest, refresh=True, name=name)
        params = dict(type=quest_type, status=status, name=name, q_type=quest.q_type)
        if refresh:
            params['q_refresh'] = 1
        self.send("q_status", **params)

    def send_season_preview(self, quest, *, refresh=False, name=None):
        cmd, params = quest.si_frame()
        params['name'] = name if name is not None else ny27_quests.quest_name_id(self, STORE, quest)
        ny27_quests.reward_preview(self, STORE, quest, params)
        if not hasattr(self, '_season_previews'):
            self._season_previews = {}
        if not refresh or self._season_previews.get(quest.type) != params:
            self._season_previews[quest.type] = params
            self.send(cmd, **params)

    def cmd_q_si(self, p):
        """Static description of a type, once per session per type."""
        quest = quests.get(int(p.get("q_type", 0)))
        if quest and self.char_id and quest.type in ny27_quests.TYPES:
            name = None
            if quest.type in ny27_quests.EXCHANGE_LIMITS:
                name = ny27_quests.quest_name_id(self, STORE, quest, self.quest_status_state(quest.type))
            self.send_season_preview(quest, name=name)
            return
        cmd, params = quest.si_frame() if quest else quests.stub_si(p.get("q_type", 0))
        self.send(cmd, **params)
        if quest and quest.type in (eden.GOLD_EXIT, eden.AFRO_EXIT) and getattr(self, "eden_sentence", None):
            self.answer(eden.price_text(self.eden_sentence))

    def cmd_q_di(self, p):
        """Progress of one instance. Only the character's own are known.

        A quest the bag decides (Quest.counts_bag: things asked for, a thing
        delivered) answers from the bag as it is: the journal is asked for
        on every entry into a location, so whatever changed the bag out of
        sight of count_bag is set right there.
        """
        q_id = int(p.get("q_id", 0))
        row = STORE.quest(q_id)
        quest = quests.get(row["type"]) if row and row["char_id"] == self.char_id else None
        if not quest:
            cmd, params = quests.stub_di(q_id)
        else:
            progress, complete = json.loads(row["progress_json"]), row["complete"]
            if quest.type == ny27_quests.BUNKER_CLAIM and quest.type in getattr(self, '_season_previews', {}):
                self.send_season_preview(quest, refresh=True)
            if quest.counts_bag:
                progress, moved = quests.recount(quest, progress, self.inv.bag_pieces(), complete)
                if moved:
                    complete = quest.is_complete(progress)
                    STORE.update_quest(q_id, progress, complete)
            cmd, params = quest.di_frame(q_id, progress, complete)
        self.send(cmd, **params)

    def count_bag(self):
        """Every quest in the log the bag decides against the bag as it is
        now, and the journal told of each whose count moved (q_di_*,
        quests.bring_progress): the client counts nothing itself, and shows
        the hand-in only on complete=1. Asked by Inventory.bag_changed once
        a command that changed the bag is done."""
        if self.closed or not self.char_id:
            return
        for cmd, params in quests.bring_progress(STORE, self.char_id, self.inv.bag_pieces):
            self.send(cmd, **params)
        # What a craft row asks of the bag beyond its things moves with it
        # (a salvage's broken gun, fee_ready).
        self.fee_recount()

    def quest_write(self, handler, p, clan_first=False):
        """Commit resources/history together, then publish the original frames."""
        if not self.char_id:
            return handler(p)
        character = self.character()
        before = copy.deepcopy(character.__dict__)
        fee_shown, skill_shown = dict(self.fee_shown), dict(self.skill_shown)
        skill_types = dict(getattr(self, "_skill_quest_types", {}))
        original_send = self.send
        had_send = "send" in self.__dict__
        frames = []
        self.send = lambda command, **params: frames.append((command, params))
        failed = None
        way = None
        try:
            with storage.atomic(STORE.db):
                locked = (STORE.lock_quest_character(self.char_id, clan_first=True) if clan_first
                          else STORE.lock_quest_character(self.char_id))
                if not locked:
                    raise ValueError("quest character no longer exists")
                with prison_armbands.operation(self):
                    way = handler(p)
        except Exception as exc:
            failed = exc
            character.__dict__.clear()
            character.__dict__.update(before)
            self.fee_shown, self.skill_shown = fee_shown, skill_shown
            if hasattr(self, "_skill_quest_types"):
                self._skill_quest_types = skill_types
            self._quest_status_snapshot = None
            if not isinstance(exc, ny27_rewards.ExchangeRefused):
                log.exception("  !!    quest operation failed for character %s", self.char_id)
        finally:
            if had_send:
                self.send = original_send
            else:
                del self.send
        if isinstance(failed, ny27_rewards.ExchangeRefused):
            self.season_quest_refusal(str(failed))
            return False
        if isinstance(failed, (storage.CommitError, residence.StaleState)):
            # A lost database reply can mean COMMIT already succeeded. Never
            # save the old purse/stats over it or continue with stale items.
            eden_exit = bool(way and way[1].type in eden.EXIT_QUESTS)
            if eden_exit:
                self._failed_location_entry = True
            try:
                self.char = progression.Character.load(STORE, self.char_id)
                if eden_exit:
                    # The release may have committed, including its fee and
                    # home position. Never save this socket's old Eden body.
                    self.eden_sentence = eden.assigned(STORE, self.char_id)
                if (way is not None and way[1].type not in eden.EXIT_QUESTS
                        and STORE.quest(way[0]) is None):
                    # The paid trip committed but will not run on this socket.
                    self.refund_way(way[1])
            except Exception:
                self.char = None
                log.exception("  !!    recovering quest character %s failed", self.char_id)
            self.close(force=True)
            return
        if failed is not None:
            self.send("cmdAck", res=1)
            self.answer("Операция не выполнена. Предметы и награда не изменены. Повторите попытку.")
            return False
        if character.premium_until != before.get("premium_until"):
            self.schedule_residence()
        try:
            for command, params in frames:
                original_send(command, **params)
        finally:
            # The hand-in is committed even if its reply cannot be delivered.
            # A paid way must still move the player or arrange its refund.
            if way is not None:
                if way[1].type == ny27_quests.MANSION_ENTRY:
                    if ny27_runtime.ready(self) and ny27_runtime.at_mansion_hatch(self):
                        self.answer(NY.launch('santas', [self], time.time()))
                elif way[1].type == ny27_quests.BUNKER_RETURN:
                    self.rejoin_bunker()
                elif way[1].type in (ny27_quests.BUNKER_LEAD, ny27_quests.BUNKER_READY, ny27_quests.BUNKER_SOLO):
                    bunker_service.committed(NY, self, way[1].type, way[2])
                else:
                    self.hand_in_way(*way)
        return True

    def recover_water_stone(self):
        restored = quests.recover_water_stone(STORE, self.char_id)
        if restored:
            for row in self.inv.rows():
                if row['type_id'] in restored:
                    self.inv.push_status(row, 1)
                    self.inv.push_di(row)
            self.count_bag()

    def recover_lost_intermediates(self, consumer):
        restored = quests.recover_lost_intermediates(STORE, self.char_id, consumer)
        if restored:
            for row in self.inv.rows():
                if row['type_id'] in restored:
                    self.inv.push_status(row, 1)
                    self.inv.push_di(row)
            self.count_bag()

    def cmd_q_st(self, p):
        had_transmutation = bool(self.char_id and STORE.has_quest(
            self.char_id, transmutation.TRANSMUTATION))
        try:
            previous = (getattr(self, 'bunker_offer', None), getattr(self, 'bunker_request', None))
            self._new_mandarins = None
            self._bunker_signup = False
            if self.quest_write(self.take_quest, p):
                bunker_service.after_take(NY, self, previous)
                if getattr(self, '_bunker_signup', None):
                    self._bunker_signup = False
                    leader = NY.online.by_char.get(self.party().leader) if self.party() else None
                    if leader:
                        rooms._deliver_to(leader, leader.answer, f'{self.nick} у двери бункера. Начни сбор отряда у входа.')
                if self._new_mandarins is not None:
                    ny27_quests.watch_mandarins(self, STORE, self._new_mandarins)
                    self._new_mandarins = None
        finally:
            # Accepted quest state survives a lost ACK. The new scene must
            # still leave its old membership and activate on the next lenter.
            transmutation.refresh_after_take(self, STORE, had_transmutation)

    def season_quest_refusal(self, reason):
        # Web renders 4 as unmet quest conditions. Flash maps it to a login error.
        code = RES_NOT_AVAILABLE if self.via_gateway else RES_NOT_READY
        self.send("cmdAck", res=code, loot_error=Str(reason))
        if self.via_gateway:
            self.send("medicineNotice", message=reason)

    def quest_unavailable(self, quest, *, hand_in=False):
        if quest.type == ny27_quests.BUNKER_READY and getattr(self, 'bunker_ready', None):
            self.season_quest_refusal('Ты уже готов. Жди командира у двери.')
        elif quest.type in (ny27_quests.BUNKER_LEAD, ny27_quests.BUNKER_READY, ny27_quests.BUNKER_SOLO):
            self.season_quest_refusal('Условия входа изменились. Проверь состав отряда и снова подойди к двери.')
        elif quest.type in ny27_quests.TYPES:
            reason = None
            if not ny27_quests.ny.enabled('quests'):
                reason = 'Сейчас новогодние задания недоступны.'
            elif quest.type in ny27_quests.LETTERS:
                reason = 'Можно выбрать одно письмо. До вручения его можно отменить в журнале.'
            elif quest.type in ny27_quests.SNOW_EXCHANGES:
                kind = ny27_quests.SNOW_EXCHANGES[quest.type]
                if ny27_rewards.limit_reached(STORE.db, self.active['account_id'], kind):
                    reason = 'На этом аккаунте исчерпан лимит обменов по этому заданию за сезон.'
            elif quest.type in ny27_quests.BOOK_NPCS:
                reason = ny27_quests.book_limit(STORE, self, quest.type)
                if reason and hand_in:
                    reason += (' При отмене задания страницы пропадут.' if quest.type == ny27_quests.BOOK_BIND
                               else ' При отмене книга останется в рюкзаке.')
            elif quest.type == ny27_quests.MANSION_ENTRY and self.loc.id == ny27_quests.MANSION_TOWN:
                reason = ny27_runtime.mansion.entry_error(STORE, self, time.time())
            elif quest.type == ny27_quests.DAILY_TURN:
                reason = ny27_quests.ledger.calendar_block(
                    STORE.db, self.account['id'], ny27_quests.ledger.day_of(time.time()))
            elif quest.type == ny27_quests.BUNKER_CLAIM and bunker_service.rewarded_today(STORE, self):
                reason = 'Сегодня победа уже засчитана на аккаунте. Сброс в 00:00 МСК.'
            if not hand_in and not reason and STORE.has_quest(self.char_id, quest.type):
                reason = 'Задание уже есть в журнале.'
            self.season_quest_refusal(reason or 'Сейчас задание недоступно.')
        else:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)

    def oversized_bunker_party(self, quest):
        if quest.type in (ny27_quests.BUNKER_LEAD, ny27_quests.BUNKER_READY):
            party = self.party()
            if party and len(party.members) > 5:
                self.season_quest_refusal(bunker_service.GROUP_LIMIT)
                return True
        return False

    def take_quest(self, p):
        """Take a quest: q_idx is a position in the NPC's give_quests, not a type.

        On success the ack is followed at once by the instance's q_di_*,
        which is what puts it in the journal. A delivery with no item is
        complete the moment it is taken unless complete_skills keeps its
        hand-in pending, and a quest that asks for things
        starts from what the bag already holds. What the giver hands over
        (start_obj: a parcel, a bucket) is in the bag before the ack, so a
        delivery of the parcel starts found and complete. A quest that is a
        way somewhere (travel.is_quest_way) is taken the same way and moves
        nobody yet: its hand-in is the way (cmd_q_co, hand_in_way).
        """
        npc_type = self.npc_type(p.get("mob"))
        offered = quests.given_by(npc_type) if npc_type is not None else []
        if npc_type == ny27_quests.YAGA_CHEST:
            offered = ny27_quests.chest_quests(self.loc, self.room.npc(int(p['mob']))[0])
        idx = int(p.get("q_idx", -1))
        if not self.char_id or not (0 <= idx < len(offered)):
            self.send("cmdAck", res=RES_NO_SUCH)
            return
        quest = quests.get(offered[idx])
        if self.oversized_bunker_party(quest):
            return
        if quest.type in ny27_quests.TYPES and not ny27_quests.contact(self, p.get("mob"), quest.type):
            self.quest_unavailable(quest)
            return
        if not self.quest_npc_reachable(p.get("mob")):
            return
        if quest.type in quests.RECOVERABLE_CONSUMERS:
            self.recover_lost_intermediates(quest.type)
        if quest.type == 574:
            self.recover_water_stone()
        if quest.type == 216:
            restored = quests.recover_cinema(STORE, self.char_id, at_loc=self.loc.id)
            for row in self.inv.rows():
                if row['type_id'] in restored:
                    self.inv.push_status(row, 1)
                    self.inv.push_di(row)
        if quest.type == ny27_quests.RESCUE:
            for current in STORE.quests(self.char_id):
                if ny27_quests.mandarin_expired(current):
                    ny27_quests.expire_mandarins_locked(STORE, self.char_id, current['q_id'], self.inv)
        if quest.type in ny27_quests.CHILDREN:
            # Fresh, transaction-local history. Never use the UI snapshot for a write.
            state = ny27_quests.children_state(STORE, self.char_id)
            allowed = quest.type not in state.active and self.quest_available(quest, state)
        else:
            allowed = not STORE.has_quest(self.char_id, quest.type) and self.quest_available(quest)
        if not allowed:
            self.quest_unavailable(quest)
            return
        if holdings.rent_site(quest.type) is not None:
            npc = self.room.npc(int(p.get("mob", 0))) if self.room else None
            if not npc or not progression.within_reach(
                    self.live_cell(), npc[0], self.loc.width, self.loc.height):
                self.send("cmdAck", res=progression.ERR_TOO_FAR)
                return
        # Asked of the whole table, not of this location's rows: a way
        # handed in where the table does not say where it leads could not
        # be handed in at all (cmd_q_co), so given by somebody standing
        # where the table has not caught up with him it is refused here,
        # not left in the journal for good. A fight refuses nothing: taking
        # the quest moves nobody.
        if travel.is_quest_way(quest.type):
            try:
                travel.plan_quest_way(self.loc, quest.type,
                                      round(self.gx), round(self.gy))
            except travel.Refused as why:
                log.info("  ..    quest %d (%s) leads nowhere from %s",
                         quest.type, quest.name, self.loc.file)
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.say(str(why))
                return
        # The journal (QUEST_LOG_CAPACITY): the ordinary quests against the
        # server's own figure, a way or a service against the client's only.
        log_rows = STORE.quests(self.char_id)
        ordinary = sum(1 for r in log_rows if not self.log_exempt(quests.get(r["type"])))
        if len(log_rows) >= CLIENT_QUEST_LOG_CAPACITY or (
                not self.log_exempt(quest) and ordinary >= QUEST_LOG_CAPACITY):
            # Web has a dedicated journal message for 5. Flash treats it as an invalid name.
            if quest.type in ny27_quests.TYPES and not self.via_gateway:
                self.season_quest_refusal('Журнал заданий полон. Заверши или отмени одно из заданий.')
            else:
                self.send("cmdAck", res=RES_LOG_FULL)
            return
        if not QUEST_ITEMS_PAST_WEIGHT and self.over_weight(quest.start_obj):
            self.send("cmdAck", res=RES_OVERLOAD)
            return
        # A kill quest's fee is paid here, not at the hand-in (quests.Quest.
        # fee_at_take); short of it -- a purse spent since the window was
        # opened -- the take is refused with nothing taken, which the client
        # shows as nothing at all (QuestInspector.getAck reads a 0 only).
        if quest.fee_at_take:
            if not self.fee_ready(quest):
                self.send("cmdAck", res=RES_NO_MONEY)
                return
            ch = self.character()
            ch.add_money(-quest.cost_afro, -quest.cost_gold)
            with STORE.booked_as("quest_fee", quest.type):
                ch.save(STORE)
            self.push_money()
        # What the giver hands over (start_obj) goes into the bag first --
        # ss_obj_status 1 and its dynamic info, as a purchase comes -- so
        # that a delivery of it starts found: the bag decides (counts_bag).
        for obj, num in quest.start_obj:
            self.inv.give_pieces(obj, num)
        # Rounds or medicine lent: once a day (quest_available).
        if quests.lends_consumables(quest):
            STORE.note_lent(self.char_id, quest.type)
        progress = quest.fresh_progress()
        if quest.type == ny27_quests.BUNKER_CLAIM and bunker_service.pending(STORE, self.char_id):
            progress['kill_num'] = [1]
        if quest.counts_bag:
            progress.update(quest.bag_progress(self.inv.bag_pieces()))
        # The fee paid, kept with the instance: a drop gives back what was
        # paid (cmd_q_ca), not what the row asks by then.
        if quest.fee_at_take:
            progress[FEE_PAID] = [quest.cost_afro, quest.cost_gold]
        complete = quest.is_complete(progress)
        q_id = STORE.take_quest(self.char_id, quest.type, progress, complete)
        if quest.type == ny27_quests.RESCUE:
            self._new_mandarins = STORE.quest(q_id)
            self.answer(ny27_quests.collection_notice(self._new_mandarins))
        if quest.type in (ny27_quests.BUNKER_LEAD, ny27_quests.BUNKER_READY, ny27_quests.BUNKER_SOLO):
            try:
                bunker_service.on_take(NY, self, quest.type, q_id)
            except ValueError as exc:
                STORE.drop_quest(q_id, self.char_id)
                self.season_quest_refusal(str(exc))
                return
        # Its hand-in kept by a shut window: its takers marked afresh.
        events.taken(quest.type)
        log.info("  ..    quest %d (%s) taken as #%d%s%s", quest.type, quest.name,
                 q_id, ", already complete" if complete else "",
                 ", handed %s" % quest.start_obj if quest.start_obj else "")
        self.send("cmdAck", res=0)
        cmd, params = quest.di_frame(q_id, progress, complete)
        self.send(cmd, **params)
        if quest.type in ny27_quests.LETTERS:
            for other in ny27_quests.LETTERS:
                if other != quest.type:
                    self.send_quest_status(other)
        if quest.type == ny27_quests.BUNKER_CLAIM:
            bunker_service.refresh_gate(self)
        if quest.type in ny27_quests.YAGA_QUESTS:
            ny27_quests.mark_hut(STORE, self.char_id)
        if quest.type == ny27_quests.YAGA_KEYS:
            ny27_quests.show_chests(self)

    def over_weight(self, pieces, less=()):
        """Whether (type, pieces) more, and less taken away, would take the
        load past the character's carry limit: what QUEST_ITEMS_PAST_WEIGHT=False
        refuses."""
        weigh = self.inv.pieces_weight
        return bool(pieces) and self.inv.total_weight() \
            - sum(weigh(t, n) for t, n in less) \
            + sum(weigh(t, n) for t, n in pieces) > self.inv.carry_limit()

    def cmd_q_co(self, p):
        q_id = int(p.get("q_id", 0))
        row = STORE.quest(q_id)
        base = (holdings.rent_site(row["type"])
                if row and row["char_id"] == self.char_id else None)
        gold_site = (holdings.gold_site(row["type"])
                     if row and row["char_id"] == self.char_id else None)
        lab = bool(row and row["char_id"] == self.char_id
                   and row["type"] in quests.LABORANT_RECIPES)
        lab_access = bool(row and row["char_id"] == self.char_id
                          and row["type"] in quests.LABORANT_QUESTS)
        astro_room = (self.room if row and row["char_id"] == self.char_id
                      and row["type"] == transmutation.EXCAVATION else None)
        gold_room = self.room if gold_site is not None else None
        try:
            committed = self.quest_write(self.hand_in_quest, p,
                                        clan_first=base is not None or gold_site is not None or lab_access)
        finally:
            failed_delivery = sys.exc_info()[0] is not None
            # Reconcile durable shared state even when post-COMMIT ACK delivery
            # fails or the sender disconnects. Rollback keeps the site visible.
            manager = getattr(astro_room, 'caravans', None)
            if manager is not None:
                manager.restore_room(astro_room)
            gold_combat = getattr(gold_room, 'combat', None)
            if gold_combat is not None:
                # Read durable state even if COMMIT succeeded but ACK delivery
                # failed. Never publish a disappearance from inside a transaction.
                try:
                    events.keep(gold_combat)
                except Exception:
                    if not failed_delivery:
                        raise
                    log.exception("  !!    refreshing warehouse box after failed delivery")
        if (committed and row and row['char_id'] == self.char_id
                and row['type'] == ny27_quests.RESCUE and STORE.quest(q_id) is None
                and ny27_quests.rescued(STORE, self.char_id)):
            ny27_quests.cancel_mandarin_timer(self)
            for eid, npc in getattr(self.room, 'npcs', {}).items():
                if npc.type_id == ny27_quests.FROST:
                    self.send_npc_info(eid)
        if committed and base is not None and STORE.quest(q_id) is None:
            # Other sessions' frames must follow COMMIT, just like the
            # payer's buffered quest ACK. No stale treasury on rollback.
            holdings.refresh_paid_services(ONLINE, base)
            held = holdings.holder(STORE, base)
            if held is not None:
                clans.clan_treasury.tell_balance(CLANS, held["clan_id"])
        if committed and lab and STORE.quest(q_id) is None:
            events.laborant_finished(combat.room_combat(self.room, STORE))

    def hand_in_quest(self, p):
        """Hand a quest in. Rewards go out before the ack: the client listens
        for them between sending and the ack (QuestInspector.takeQuest), and
        the purse only changes through a fresh userInfo_Player. Afterwards
        the client re-asks q_status for every NPC here, and quest_available
        answers from the history this writes.

        A quest the bag decides (Quest.counts_bag) is counted against the
        bag here, not taken on the journal's word: what left the bag since
        the last count is not handed in. Short of it, the refusal comes with
        the journal set right (q_di). A fee (cost_afro, cost_gold) is part of
        completeness: short of it the refusal comes with the journal told
        not complete (fee_gate), which the client should have been shown
        already -- the refusal is for a purse that moved in between. Enough,
        and the things go -- each slot's number of pieces, the one thing a
        delivery carries, oldest first (Quest.wants, Inventory.take_pieces)
        -- and with them the rest of what the giver handed over at the take,
        wherever it is kept, as a dropped quest gives it back (Quest.returns,
        Inventory.reclaim_pieces), all before the reward.

        The history and reward are written inside quest_write's transaction:
        neither can commit alone. A failure rolls back the instance, its
        inputs and rewards; success frames are published after the commit.

        The reward, in this order, all before the ack: the thing chosen
        (rew_obj[obj_idx], Quest.reward_item) as num_rew_obj pieces into
        the bag -- ss_obj_status 1 and its dynamic info each, which is what
        the client's «Вы получили: <...>» is made of (Inventory.give_pieces)
        -- and after it what the row gives beside it (rew_also: the rounds
        beside «Стреляем»'s Наган) and the one thing drawn (rew_random),
        announced the same way though the window showed none of it; the
        experience (rew_xp, rew_spec_xp: pay_xp); the money, the fee taken
        off it in the same stroke. A reward index naming none of the rewards
        is a modified client's and is refused before anything moves. Then,
        for a quest the daily limit counts (counts_daily), the day's count,
        which the journal's caption reads (q_sys). A one-off quest, a
        service and a way are not counted and not held back by the limit.

        A quest that is a way (travel.is_quest_way) is handed in the same
        way, all of it -- a lesson of the Tir counts its kills and pays, a
        way writes the history its need_quest children ask for and per_day
        counts -- and only after the ack moves the player (hand_in_way).
        Where the table does not say where it leads from here, it is refused
        before anything else, with the reason in chat, and stays in the
        journal. Which inhabitant it is handed to is asked of the room first,
        as for any quest, so one handed in anywhere but beside its NPC moves
        nobody. A quest past its cap (max_level) is refused first, a way
        too: the taker's window no longer lists it (quest_available). So is
        a lesson whose skill or specialisation has reached the top since it
        was taken (quests: until_max), the reason in chat and no fee taken.
        """
        q_id = int(p.get("q_id", 0))
        row = STORE.quest(q_id)
        if not row or row["char_id"] != self.char_id:
            self.send("cmdAck", res=RES_NO_SUCH)
            return
        if ny27_quests.mandarin_expired(row):
            ny27_quests.expire_mandarins_locked(STORE, self.char_id, q_id, self.inv)
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer(ny27_quests.expiry_notice())
            self.cmd_q_list({})
            return
        quest = quests.get(row["type"])
        npc_type = self.npc_type(p.get("mob"))
        if not quest or npc_type not in quest.take:
            self.send("cmdAck", res=RES_WRONG_NPC)
            return
        if self.oversized_bunker_party(quest):
            return
        if quest.type in ny27_quests.TYPES and (
                not ny27_quests.contact(self, p.get("mob"), quest.type)
                or not ny27_quests.available(self, STORE, quest.type)):
            self.quest_unavailable(quest, hand_in=True)
            return
        if not self.quest_npc_reachable(p.get("mob")):
            return
        if quest.type == ny27_quests.MANSION_ENTRY:
            if (p.get('obj_idx', 0) != 0 or not ny27_runtime.ready(self)
                    or not ny27_runtime.at_mansion_hatch(self) or self.resume_loading
                    or self.ny_key is not None or getattr(self, 'eden_sentence', None)):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
            STORE.drop_quest(q_id, self.char_id)
            self.send("cmdAck", res=0)
            return q_id, quest
        if quest.type in (ny27_quests.DAILY_TURN, ny27_quests.DAILY_CLAIM):
            import ny27_gifts
            # The tree's quest tab shares its NPC with the open shop.
            trader_id = int(p['mob']) if quest.type == ny27_quests.DAILY_CLAIM else None
            if p.get("obj_idx", 0) != 0 or not ny27_runtime.ready(self, trader_id=trader_id):
                self.season_quest_refusal('Заверши бой или закрой другую торговлю и повтори сдачу.')
                return
            if quest.type == ny27_quests.DAILY_TURN:
                with ny27_rewards.item_updates(self, STORE, (ny27_runtime.ny.SNOWFLAKE, ny27_runtime.ny.STOLEN_GIFT)):
                    level = ny27_runtime.mansion.attempt_level(STORE, self.char_id, self.skill_level())
                    if self.inv.bag_pieces().get(ny27_runtime.ny.STOLEN_GIFT, 0) < 10:
                        self.season_quest_refusal('Собери 10 подарков в особняке и вернись к Деду Морозу.')
                        return
                    error = ny27_arena.turn_in_locked(STORE, self.char_id, level, include_past=True)
            else:
                result = ny27_gifts.command(self, [], True, quest=True)
                error = None if result is True else result
            if error:
                self.season_quest_refusal(error)
                return
            STORE.drop_quest(q_id, self.char_id)
            self.send("cmdAck", res=0)
            return
        if quest.type in (ny27_quests.BUNKER_LEAD, ny27_quests.BUNKER_READY, ny27_quests.BUNKER_CLAIM, ny27_quests.BUNKER_SOLO):
            if p.get("obj_idx", 0) != 0:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
            if quest.type == ny27_quests.BUNKER_CLAIM:
                row = bunker_service.pending(STORE, self.char_id)
                with ny27_rewards.item_updates(self, STORE):
                    ok = row and bunker_service.claim(self, STORE, q_id, row['day'])
                self.send("cmdAck", res=0 if ok else RES_NOT_AVAILABLE)
                return
            try:
                snapshot = bunker_service.validate(NY, self, quest.type, q_id)
            except ValueError as exc:
                self.season_quest_refusal(str(exc))
                return
            if quest.type == ny27_quests.BUNKER_READY:
                for signup in STORE.quests(self.char_id):
                    if signup['type'] == ny27_quests.BUNKER_LEAD:
                        STORE.drop_quest(signup['q_id'], self.char_id)
            STORE.drop_quest(q_id, self.char_id)
            self.send("cmdAck", res=0)
            return q_id, quest, snapshot
        if quest.type == ny27_quests.BUNKER_RETURN:
            if not ny27_runtime.ready(self) or not ny27_runtime.at_bunker_return(self):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
            # This service neither awards loot nor records another completed daily.
            STORE.drop_quest(q_id, self.char_id)
            self.send("cmdAck", res=0)
            return q_id, quest
        # Re-read declared chain gates under quest_write's character lock.
        # An old active instance is not permission to skip an earlier stage.
        if not quest.prerequisites_met(
                lambda kind: STORE.quest_done(self.char_id, kind), carried=True):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Сначала завершите предыдущие задания этой цепочки. Задание и предметы сохранены.")
            return
        if not prototype.cellar_allowed(STORE, self.char_id, quest.type):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Условия входа изменились. Снова поговорите с Наимом.")
            return
        # Recheck the whole UFO entitlement under quest_write's character
        # lock: an old journal is not another knife or another conversion.
        if quest.type in ufo_quests.QUESTS:
            why = ufo_quests.refusal(self, quest, STORE, int(p.get("mob", 0)))
            if why:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer(why)
                return
        # A purchase journal saved before the restored route gate is not
        # another way around the first four-fragment map assembly.
        if quest.type == 18480 and not quest.prerequisites_met(
                lambda kind: STORE.quest_done(self.char_id, kind)):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Сначала соберите карту сокровищ Зубери у Камала.")
            return
        if not self.base_entry_allowed(quest):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("В бункер могут входить только участники клана, оплатившего аренду этой базы.")
            return
        if not self.bar_entry_allowed(quest):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Для входа в бар нужна действующая прописка или ВНЖ.")
            return
        if quest.type in eden.QUESTS:
            # Both placement and sentence are checked again under the quest
            # character lock. A forged/stale journal cannot pay for an escape.
            sentence = eden.assigned(STORE, self.char_id)
            npc = self.room.npc(int(p.get("mob", 0))) if self.room else None
            if not sentence or not eden.inside(self.loc):
                self.send("cmdAck", res=RES_NO_SUCH)
                return
            if not eden.allowed(self, quest, sentence=sentence):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
            if not npc or not progression.within_reach(
                    self.live_cell(), npc[0], self.loc.width, self.loc.height):
                self.send("cmdAck", res=progression.ERR_TOO_FAR)
                return
            quest = eden.priced(quest, sentence)
        if quest.type == residence.WINTER_PERMIT:
            # Standard q_co has no confirmation field in the web client.
            ch = self.character()
            key = (self.char_id, q_id, ch.premium_until)
            pending, started = getattr(self, '_winter_permit_prompt', (None, 0))
            now = time.monotonic()
            confirmed = pending == key and 1 <= now - started <= 60
            why = residence.refusal(ch, quest.type, p, winter_confirmed=confirmed)
            if why and ch.premium_level() == residence.REGISTRATION:
                if pending != key or now - started > 60:
                    self._winter_permit_prompt = (key, now)
            else:
                self._winter_permit_prompt = (None, 0)
        else:
            why = residence.refusal(self.character(), quest.type, p)
        if why:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer(why)
            return
        if quests.acquisition_blocked(quest) or quest.over_cap(self.skill_level()) \
                or not quest.base_level_ready(self.skill_level()) \
                or not events.quest_open(quest.type, True):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            if quest.type in quests.DISABLED_ACADEMY_LESSONS:
                self.answer("Учебные занятия на получение опыта отключены. Задание можно отменить в журнале.")
            elif quest.type in quests.TEMPORARILY_DISABLED_QUESTS:
                self.answer("Задания на получение компонентов и сборку Паладина временно отключены.")
            elif quest.type in quests.REPLACED_WAREHOUSE_REWARDS:
                self.answer("Личные награды склада заменены общей выдачей слитков для клана."
                            " Старое задание можно отменить в журнале.")
            return
        if quest.type in quests.LABORANT_QUESTS:
            lab_now = bosses.clock()
            lab_cycle = quests.laborant_cycle(lab_now)
            npc = self.room.npc(int(p.get("mob", 0))) if self.room else None
            if (self.loc.id != quests.LABORANT_LOC
                    or not quests.laborant_available(STORE, lab_cycle, now=lab_now)):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Лаборант доступен после захвата склада и до первой сборки пояса в текущем цикле."
                            " Сброс — ежедневно в 20:00 МСК.")
                return
            if (quest.type == quests.LABORANT_DETAIL and STORE.quests_done_since(
                    self.char_id, lab_cycle, [quest.type])):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Деталь этого цикла вы уже получили. Сброс — ежедневно в 20:00 МСК.")
                return
            if not npc or not progression.within_reach(
                    self.live_cell(), npc[0], self.loc.width, self.loc.height):
                self.send("cmdAck", res=progression.ERR_TOO_FAR)
                return
        # Read live history while quest_write holds the character lock,
        # before taking any input or paying anything. This also closes old
        # active instances after a repeatable quest becomes one-off.
        if not quest.repeatable and STORE.quest_done(self.char_id, quest.type):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Это задание уже выполнено этим персонажем. Повторная награда недоступна.")
            return
        if quest.account_daily_gold and STORE.account_daily_quest_claimed(
                self.char_id, quest.type, self.day_start()):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Это задание уже выполнено сегодня одним из персонажей аккаунта. Повторите после суточного сброса.")
            return
        if (quest.account_once_group
                and STORE.account_quest_claimed(self.char_id, quest.account_once_group)):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Эта награда уже получена одним из персонажей аккаунта. Задание и предметы сохранены.")
            return
        if not quest.account_prerequisites_met(STORE, self.char_id):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Сначала завершите предыдущее задание одним из персонажей аккаунта. Предметы сохранены.")
            return
        if (quest.type == transmutation.TRANSMUTATION
                and (self.skill_level() < transmutation.QUEST_LEVEL
                     or not STORE.quest_done(self.char_id, transmutation.ENTRANCE))):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Трансмутация доступна с 15-го уровня после активации устройства.")
            return
        if (quest.type == transmutation.TRANSMUTATION and quest.done_for_today(
                STORE.quests_done_since(self.char_id, self.day_start(), [quest.type]))):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Трансмутация доступна один раз в сутки.")
            return
        # A warehouse box's row: the hand-in asks the holders' gate again
        # (holdings.box_refusal) -- a member who took it at half past seven
        # and has since left the clan, or whose clan has lost the site, or
        # whose other character collected meanwhile, hands nothing in.
        refusal = self.box_refusal(quest) if quest.holders else None
        if refusal is not None:
            log.info("  ..    quest #%d (%s) not handed in by %s: %s",
                     q_id, quest.name, self.nick, refusal)
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        # A lesson taken before its skill or specialisation reached the top
        # (quests: until_max) takes no fee for nothing: refused, the reason
        # in chat, the quest left in the journal to be dropped.
        ch = self.character()
        if not quest.training_skill_ready(ch):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Недостаточный уровень навыка для обучения. Задание и предметы сохранены.")
            return
        if any(ch.spec[i][0] < 0 for i in quest.requires_spec):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Для сдачи задания требуется изученная специализация. Задание и предметы сохранены.")
            return
        if quest.maxed(ch.skill, ch.spec):
            log.info("  ..    quest #%d (%s) not handed in by %s: nothing left to train",
                     q_id, quest.name, self.nick)
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.say("Урок ничего не даст: %s уже на высшем уровне"
                     % ("специализация" if quest.rew_spec_xp else "навык"))
            return
        training_entry = quest.type == training_ground.ENTRY_QUEST
        if training_entry:
            try:
                training_ground.check_entry(self, dict(npc=p.get("mob", 0)))
            except ValueError as why:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer(str(why))
                return
        eden_exit = quest.type in eden.EXIT_QUESTS
        way = training_entry or eden_exit or travel.is_quest_way(quest.type)
        if way and not (training_entry or eden_exit):
            try:
                travel.plan_quest_way(self.loc, quest.type,
                                      round(self.gx), round(self.gy))
            except travel.Refused as why:
                log.info("  ..    quest #%d (%s) handed in where it leads nowhere, %s",
                         q_id, quest.name, self.loc.file)
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.say(str(why))
                return
        if not prison_armbands.hand_in_allowed(self, quest):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Повязки можно сдать медикам только в своей тюрьме до конца текущего события.")
            return
        if quest.type in quests.RECOVERABLE_CONSUMERS:
            self.recover_lost_intermediates(quest.type)
        if quest.type == 574:
            self.recover_water_stone()
        progress = json.loads(row["progress_json"])
        complete = row["complete"]
        if quest.counts_bag:
            progress, moved = quests.recount(quest, progress, self.inv.bag_pieces(), complete)
            if moved:
                complete = quest.is_complete(progress)
                STORE.update_quest(q_id, progress, complete)
                cmd, params = quest.di_frame(q_id, progress, complete)
                self.send(cmd, **params)
        if not self.skills_ready(quest):
            cmd, params = quest.di_frame(q_id, progress, complete)
            self.send(cmd, **params)
            self.send("cmdAck", res=RES_NOT_READY)
            return
        if not complete:
            self.send("cmdAck", res=RES_NOT_READY)
            return
        base = holdings.rent_site(quest.type)
        if base is not None:
            why = holdings.rent_refusal(STORE, base, self.char_id, self.loc.id)
            if why is not None:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer(why)
                return
            npc = self.room.npc(int(p.get("mob", 0))) if self.room else None
            if not npc or not progression.within_reach(
                    self.live_cell(), npc[0], self.loc.width, self.loc.height):
                self.send("cmdAck", res=progression.ERR_TOO_FAR)
                return
            if holdings.pay_rent(STORE, base, self.char_id) is None:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Оплата недоступна: проверьте казну, права и владение базой.")
                return
            STORE.finish_quest(q_id, self.char_id, quest.type, require_active=True)
            self.fee_shown.pop(q_id, None)
            self._forget_skill_quest(q_id)
            self._quest_status_snapshot = None
            self.answer("Аренда клановой базы оплачена из казны до следующей субботы, 19:55 по Москве.")
            self.send("cmdAck", res=0)
            return
        if not quest.fee_at_take and not self.fee_ready(quest):
            cmd, params = quest.di_frame(q_id, progress, complete)
            self.send(cmd, **params)
            self.send("cmdAck", res=RES_NO_MONEY)
            return
        if self.counts_daily(quest) and self.daily_available() <= 0:
            self.send("cmdAck", res=RES_DAILY_LIMIT)
            return
        chosen = quest.reward_item(p.get("obj_idx", 0))
        if quest.rew_obj and chosen is None:
            self.send("cmdAck", res=RES_NO_SUCH)
            return
        # Re-read route history and every store under quest_write's lock.
        # A stale reward window must not consume another set of fragments.
        if quest.type in (887, 888):
            if quest.type == 888 and quest.done_for_today(
                    STORE.quests_done_since(self.char_id, self.day_start(), [888])):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Повторное письмо Крюгера уже собрано сегодня. Эта сборка доступна раз в сутки; части сохранены.")
                return
            why = quests.boer_letter_refusal(STORE, self.char_id, chosen[0])
            if why:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer(why)
                return
        boer_plan = None
        if quest.type in quests.BOER_RECOVERY_SERVICES:
            npc = self.room.npc(int(p.get("mob", 0))) if self.room else None
            if self.loc.id != 127 or not npc or not progression.within_reach(
                    self.live_cell(), npc[0], self.loc.width, self.loc.height):
                self.send("cmdAck", res=progression.ERR_TOO_FAR)
                return
            boer_plan = quests.boer_recovery_plan(
                STORE, self.char_id, quest.type, self.inv.bag_pieces())
            if boer_plan is None:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Восстановление этого письма недоступно. Проверьте незавершённые архивы, банк, почту и аукцион; лишнее или неактуальное письмо для замены положите в рюкзак.")
                return
            if chosen != (boer_plan[0], 1):
                raise ValueError("unexpected Boer recovery reward")
        drawn = quest.draw()
        reward = ([chosen] if chosen else []) + quest.rew_also + ([drawn] if drawn else [])
        if quest.type in ny27_quests.YAGA_OPEN:
            reward = [(ny27_quests.chest_prize(STORE, self.char_id, quest.type), 1)]
        elif quest.type in ny27_quests.BUNKER_BONUSES:
            reward = ny27_quests.bunker_bonus(STORE.db, self.active['account_id'], self.char_id, quest.type)
            if not reward or p.get('obj_idx', 0) != 0:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
        elif quest.type == ny27_quests.TICKET_EXCHANGE:
            ticket = ny27_rewards.gold_ticket(self.skill_level())
            if not ticket or p.get('obj_idx', 0) != 0:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
            reward = [(ticket, 1)]
        elif quest.type == ny27_quests.FEAST_EXCHANGE:
            if p.get('obj_idx', 0) != 0:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
            reward = ny27_quests.feast_reward(self.skill_level())
        if quest.type in ny27_quests.TREATS:
            expected, reward = ny27_quests.treat_balance(STORE, self.char_id, self.skill_level())
            if expected != quest.type:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                return
        if quest.type == transmutation.EXCAVATION:
            reward = transmutation.excavation_reward(self, STORE, int(p.get("mob", 0)), reward)
            if reward is None:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Эта астроблема уже исследована или недоступна.")
                return
        taken = craft.quest_inputs(quest, self.inv.bag_pieces())
        if taken is None:
            self.send("cmdAck", res=RES_NOT_READY)
            return
        if boer_plan is not None and boer_plan[1]:
            taken = taken + [(boer_plan[1], 1)]
        limited_equipment = quest.account_equipment_rewards.intersection(obj for obj, _n in reward)
        equipment_claimed = bool(limited_equipment and STORE.account_quest_claimed(
            self.char_id, (quest.type,)))
        if equipment_claimed:
            reward = [(obj, num) for obj, num in reward if obj not in limited_equipment]
        gold_site = holdings.gold_site(quest.type)
        if (gold_site is not None or (not QUEST_ITEMS_PAST_WEIGHT and quest.type not in ny27_quests.TYPES)) and self.over_weight(reward, taken):
            self.send("cmdAck", res=RES_OVERLOAD)
            return
        lab_wear = quests.laborant_wear(quest, self.inv)
        if quest.type in quests.LABORANT_QUESTS and (
                quests.laborant_cycle() != lab_cycle or self.box_refusal(quest) is not None):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Цикл склада или его владелец изменился. Компоненты сохранены.")
            return
        if quest.type in quests.LABORANT_RECIPES and not STORE.boss_claim(
                quests.LABORANT_SPOT, lab_cycle):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Эксперимент этого цикла уже завершил другой персонаж. Компоненты сохранены.")
            return
        if gold_site is not None:
            npc = self.room.npc(int(p.get("mob", 0))) if self.room else None
            if self.loc.id != gold_site.loc:
                self.send("cmdAck", res=RES_WRONG_NPC)
                return
            if not npc or not progression.within_reach(
                    self.live_cell(), npc[0], self.loc.width, self.loc.height):
                self.send("cmdAck", res=progression.ERR_TOO_FAR)
                return
            why = holdings.gold_refusal(STORE, gold_site, self.char_id, self.day_start())
            if why is not None:
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer(why)
                return
            if not STORE.holding_gold_claim(gold_site.key, self.day_start(), self.char_id,
                                            holdings.table().tenure,
                                            owner_since=holdings.warehouse_reset_at):
                self.send("cmdAck", res=RES_NOT_AVAILABLE)
                self.answer("Награда недоступна: проверьте владение складом, права и срок членства в клане.")
                return
        # Last refusal before the shared CAS: rewards/history below are in
        # this same quest_write transaction; a failed reward rolls it all back.
        if quest.type == transmutation.EXCAVATION and not transmutation.claim(
                self, STORE, int(p.get("mob", 0))):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Эта астроблема уже исследована или недоступна.")
            return
        daily_gold_at = time.time() if quest.account_daily_gold else None
        if (quest.account_once_group
                and not STORE.claim_account_quest(self.char_id, quest.account_once_group)):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Эта награда уже получена одним из персонажей аккаунта. Предметы сохранены.")
            return
        if daily_gold_at is not None and not STORE.claim_account_daily_quest(
                self.char_id, quest.type, self.day_start(daily_gold_at)):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Это задание уже выполнено сегодня одним из персонажей аккаунта. Предметы сохранены.")
            return
        # Reserve only after every refusal, before consuming inputs/history.
        # A concurrent hand-in by another character can win this CAS; that
        # removes only the equipment prize, never the story completion.
        if limited_equipment and not equipment_claimed:
            equipment_claimed = not STORE.claim_account_quest(self.char_id, (quest.type,))
            if equipment_claimed:
                reward = [(obj, num) for obj, num in reward if obj not in limited_equipment]
        # A craftsman's step changes the mod, not the wear (setcraft.py), and
        # so does a gun's upgrade or a knife's sharpening, the gun's rounds
        # given back first (craft.py).
        worn = setcraft.wear(quest, self.inv)
        worn_gun = craft.before_take(quest, self.inv)
        if quest.type in trophies.SURRENDERS:
            if not trophies.surrender(self, STORE, quest):
                return
        else:
            for obj, num in taken:
                if self.inv.take_pieces(obj, num) != num:
                    raise ValueError("quest input changed during hand-in")
        for obj, num in quest.returns():
            self.inv.reclaim_pieces(obj, num)
        if quest.type in ny27_quests.TYPES:
            with ny27_rewards.item_updates(self, STORE):
                ny27_quests.finish(STORE, self.char_id, quest.type, self.skill_level(), reward)
        craft.hand_in(self, quest)
        if quest.type in quests.LABORANT_QUESTS:
            STORE.finish_quest(q_id, self.char_id, quest.type, when=lab_now, require_active=True)
        elif daily_gold_at is not None:
            STORE.finish_quest(q_id, self.char_id, quest.type, when=daily_gold_at, require_active=True)
        else:
            STORE.finish_quest(q_id, self.char_id, quest.type, require_active=True)
        # Replace the completed step in the same character transaction.
        next_chest = ny27_quests.YAGA_NEXT.get(quest.type)
        if next_chest:
            step = quests.get(next_chest)
            progress = step.fresh_progress()
            next_id = STORE.take_quest(self.char_id, next_chest, progress, step.is_complete(progress))
        elif quest.type in ny27_quests.YAGA_QUESTS:
            ny27_quests.navigator_marks(STORE, self.char_id)
        self.fee_shown.pop(q_id, None)
        self._forget_skill_quest(q_id)
        for obj, num in reward:
            given = self.inv.give_pieces(obj, num)
            setcraft.keep_wear(worn, given, self.inv)
            craft.keep_wear(worn_gun, given, self.inv)
            if lab_wear is not None:
                for piece in given:
                    setcraft.pass_wear(lab_wear, piece, self.inv)
        # Now and then a piece of a collection besides, for a collector
        # (keepsakes.py).
        for obj, num in keepsakes.find(quest, quests.wanted_things(
                STORE, self.char_id, self.inv.bag_pieces())):
            self.inv.give_pieces(obj, num)
        if quest.rew_xp or quest.rew_spec_xp:
            self.pay_xp(quest.rew_xp, quest.rew_spec_xp)
        # A kill quest paid its fee at the take (quests.Quest.fee_at_take).
        if quest.type in residence.QUESTS:
            residence.grant(STORE, self.character(), quest.type)
        paid = 0 if quest.fee_at_take else 1
        afro = quest.rew_afro - paid * quest.cost_afro
        gold = quest.rew_gold - paid * quest.cost_gold
        if quest.type == ny27_quests.BOOK_GOLD:
            gold = ny27_quests.book_gold(self.skill_level())
        if afro or gold or quest.has_fee:
            # Through the Character, never the row: Character.save writes
            # the purse back on logout and would undo a reward paid past it.
            ch = self.character()
            ch.add_money(afro, gold)
            with STORE.booked_as("quest", quest.type):
                ch.save(STORE)
            self.push_money()
        if quest.type == ny27_quests.BOOK_GOLD:
            self.answer(f"За Волшебную книгу со сказками получено {gold // progression.GOLD_OUNCE} G.")
        if quest.type in residence.QUESTS:
            self._quest_status_snapshot = None
            self.push_stats(attribs=set(), skills=set(), specs=set())
        if self.counts_daily(quest):
            self.send("q_sys", daily_available=self.daily_available())
        if equipment_claimed:
            self.answer("Снаряжение за это задание уже получено другим персонажем аккаунта. Задание завершено; остальные награды сохранены.")
        log.info("  ..    quest #%d (%s) handed in: %+d afro %+d gold, items %s, xp %s%s",
                 q_id, quest.name, afro, gold, reward,
                 quest.rew_xp or "-",
                 ", spec xp %s" % quest.rew_spec_xp if quest.rew_spec_xp else "")
        if eden_exit:
            eden.complete_release(self, STORE, travel.home(
                STORE.character(self.char_id), (START_LOC, GLOBAL_X, GLOBAL_Y)))
        self.send("cmdAck", res=0)
        if quest.type in ny27_quests.YAGA_OPEN:
            self.send("lch", lostUser=int(p["mob"]))
        if next_chest:
            # Flash appends tasks by ID. Re-reading unchanged missions emits phantom
            # kill/delivery notifications. Web expects a complete journal snapshot.
            if self.via_gateway:
                self.cmd_q_list({})
            else:
                self.send("q_list", q_id=[next_id], q_types=[next_chest], q_append=1)
        if way:
            return q_id, quest

    def pay_xp(self, rewards, spec_rewards=()):
        """Experience a quest pays (rew_xp: (skill, points)), all of it into
        the skill -- rew_xp trains no specialisation -- at its written value,
        without residence, calendar or consumable bonuses; and into a
        specialisation alone (rew_spec_xp: (spec, points),
        Character.gain_spec_xp), where it is learned. The card and the
        client's own «Медицина: +20 опыта» follow from the rp_info pushed
        for the indexes that moved (SpecSkillMessages); a level gained moves
        constitution and the bars, which go by usrUp, and so does a level of
        a strength or agility specialisation (progression.moves_vitals)."""
        ch = self.character()
        changed = {"skills": set(), "specs": set(), "attribs": set()}
        for skill, xp in rewards:
            for group, idxs in ch.gain_xp(skill, xp, premium=False).items():
                changed[group] |= idxs
        for spec, xp in spec_rewards:
            for group, idxs in ch.gain_spec_xp(spec, xp, premium=False).items():
                changed[group] |= idxs
        ch.save(STORE)
        if any(changed.values()):
            self.push_stats(quest_xp=True, **changed)
        if progression.moves_vitals(changed):
            self.push_vitals()

    def hand_in_way(self, q_id, quest):
        """The move that follows the hand-in of a quest that is a way
        (travel.quest_ways) -- Рудо's "Отправка в шахту" down into the Nubian
        mine, Камал's "Выведи меня отсюда" back up, Демир's rides -- once
        cmd_q_co has handed it in like any other quest and acked it.

        Taking it was a take like any other: the ack and its q_di, which is
        what puts it in the journal (QuestInspector.createQuestTask) and, the
        giver taking it back, into his window's "Завершенные задания" with
        the finish text and the hand-in button (QuestInspector.getTQs,
        QuestInterface.openDescription). rew_loc=1 in its q_si is the
        client's own word for what follows: "после выполнения задания Вас
        переместят в другое место", in the NPC's window and in the journal
        alike (QuestInfoInterface).

        The hand-in is cmd_q_co's, all of it: complete or refused, what it
        asks for taken and what was handed over taken back, the fee, the
        reward, and the history (char_quests_done), so a way can be a lesson
        that counts its kills and pays, a need_quest of the next, a per_day
        row. None of it counts against the day (counts_daily) or takes a
        place in the server's count of the journal (log_exempt), and a
        repeatable way is offered again at once, as before. On the ack the
        client takes the quest out of the journal, says "Задание <...>
        завершено" and starts re-asking q_status of the room's inhabitants
        (QuestInspector.takeAck, requestAllNPC) -- each answered, wherever
        the player is by then. The move follows it: an lcall with no ack of
        its own, as /goto and the walk-ins make, which takes the window down
        with the location (SceneShifter.locationScene), to where
        travel.door_arrival puts a player coming that way.

        A fight holds the move (fight_hold), or the quest would be the way
        out of every fight in the mine -- and it has to be held, not
        refused: any non-zero answer to q_co the client words as the daily
        limit (QuestInspector.takeAck -> ErrorReport 44), and on a zero one
        it takes the quest out of its journal. So the hand-in is accepted
        and the move waits, asked again every PASSAGE_RETRY for as long as
        the player stays in the room (take_way), with the reason in chat
        once. Leaving the room ends the wait, and so do death and a dropped
        socket (leave_room, follow_way); a second hand-in replaces the first
        wait, so one lcall at most. A second q_co of the same instance finds
        no row. A wait that ends with nobody moved gives the fee back
        (refund_way): paid for a ride, it is not kept for none -- unless the
        hand-in paid a reward too. The rest of the hand-in stands -- the
        history, a reward -- as before.
        """
        if quest.type in eden.EXIT_QUESTS:
            eden.departure(self, STORE)
            return
        if quest.type == training_ground.ENTRY_QUEST:
            try:
                training_ground.enter_from_quest(self)
            except ValueError as why:
                self.answer(str(why))
            except Exception:
                log.exception('Could not enter range after quest hand-in for %s', self.char_id)
                self.answer('Не удалось открыть полигон. Настройки сохранены; повторите задание у Берта.')
            return
        log.info("  ..    quest #%d (%s) handed in: the way", q_id, quest.name)
        self.cancel_way()
        self.follow_way(quest, self.room, source_cell=self.live_cell())

    def cancel_way(self):
        """End the wait of a held way: the room left, the socket gone, a
        second way handed in. Nobody moved, so its fee comes back."""
        if self.way is not None:
            self.way.cancel()
            self.way = None
            quest, self.way_quest = self.way_quest, None
            self.refund_way(quest)

    def refund_way(self, quest):
        """The fee of a way whose move never came (cancel_way, follow_way):
        given back when the hand-in paid nothing else. One that also paid a
        reward keeps its fee with the reward: the hand-in stands, and giving
        the fee back too would pay the reward for nothing, as often as the
        move could be made to fail (a fight, a step out of the room)."""
        if quest is not None and not quest.pays:
            self.refund_fee(quest)

    def refund_fee(self, quest, afro=None, gold=None):
        """A fee paid for nothing, given back into the purse: a kill quest
        dropped after it paid at the take (quests.Quest.fee_at_take; the
        afro and gold its instance paid, FEE_PAID), or a way handed in whose
        move never came (refund_way; the row's fee, paid a moment ago).
        Through the Character, as every purse, booked as quest_refund;
        pushed to a client that is still there."""
        if quest is None or self.char is None:
            return
        afro = quest.cost_afro if afro is None else int(afro)
        gold = quest.cost_gold if gold is None else int(gold)
        if not (afro or gold):
            return
        ch = self.character()
        ch.add_money(afro, gold)
        with STORE.booked_as("quest_refund", quest.type):
            ch.save(STORE)
        log.info("  ..    quest %d (%s): its fee of %d afro %d gold given back",
                 quest.type, quest.name, afro, gold)
        if not self.closed:
            self.push_money()

    def take_way(self, quest, room, said, source_cell=None):
        """The timer of a held way: asked again (follow_way)."""
        self.way = None
        # A timer, not a command: nothing in handle() is around this to
        # keep a bug from taking the player's session with it.
        try:
            self.follow_way(quest, room, said, source_cell=source_cell)
        except Exception:
            log.exception("  !!    quest way %d from %s failed", quest.type,
                          self.loc.file)

    def follow_way(self, quest, room, said=frozenset(), *, source_cell=None):
        """Move the player along a way handed in (hand_in_way), or wait for
        the fight that holds him and ask again.

        Asked again rather than trusted, since a second may have passed: the
        player must be in the room he handed it in in, and alive. Where he
        stands in it does not matter -- he may well have to walk to get out
        of reach of what keeps hitting him. said holds the reasons already
        told, so the wait is one line of chat per reason, not one a second.
        Whatever ends it with nobody moved -- gone from the room, dead, the
        socket closed, the way refused -- gives the fee back (refund_way).
        """
        self.way = None
        self.way_quest = None
        if source_cell is None:
            source_cell = self.live_cell()
        if (self.closed or self.on_map or self.room is not room
                or self.combat.dead):
            self.refund_way(quest)
            return
        if (quest.over_cap(self.skill_level()) or quest.level > self.skill_level()
                or not self.base_entry_allowed(quest) or not self.bar_entry_allowed(quest)):
            self.refund_way(quest)
            return
        hold = self.hold_line("отправитесь")
        if hold is not None:
            reason, line = hold
            if reason not in said:
                log.info("  ..    quest way %d (%s) held: %s", quest.type,
                         quest.name, reason)
                if line:
                    self.say(line)
                said = said | {reason}
            self.way = asyncio.get_running_loop().call_later(
                PASSAGE_RETRY, self.take_way, quest, room, said, source_cell)
            self.way_quest = quest
            return
        try:
            dest = travel.plan_quest_way(self.loc, quest.type,
                                         round(self.gx), round(self.gy), source_cell=source_cell)
            if prison_armbands.prison_of(dest.loc_id):
                why = prison_armbands.entry_error(dest.loc_id, self.skill_level(), self.loc.id)
                if why:
                    raise travel.Refused(why)
        except travel.Refused as why:
            self.say(str(why))
            self.refund_way(quest)
            return
        if travel.quest_way(self.loc, quest.type).get('set_home'):
            # Persist the ride and its home together before the lcall: a
            # disconnect while loading must not keep the previous city home.
            with storage.atomic(STORE.db):
                STORE.save_position(self.char_id, dest.loc_id, dest.pos,
                                    dest.gx, dest.gy, False)
                STORE.set_home(self.char_id, dest.loc_id, dest.gx, dest.gy)
        self.cancel_travel()
        self.gx, self.gy = dest.gx, dest.gy
        combat.remember_exit_cell(self)
        self.loc = world.location(dest.loc_id)
        self.pos = dest.pos
        log.info("  ..    quest %d (%s) -> %s (%s) at %d, cell %d,%d",
                 quest.type, quest.name, self.loc.title, self.loc.file,
                 self.pos, self.gx, self.gy)
        self.enter_location()

    def cmd_q_ca(self, p):
        offer = getattr(self, 'bunker_offer', None)
        if (self.quest_write(self.cancel_quest, p) and offer
                and offer.qid == int(p.get('q_id', 0)) and not STORE.quest(offer.qid)):
            bunker_service.clear_offer(NY, offer, cancelled=True)

    def cancel_quest(self, p):
        """Drop a quest from the journal; nothing is recorded of it.

        What its giver handed over at the take (start_obj) goes back with
        it, as much of it as the character still has: the bag first, then
        the hands and the body, then the bank (Inventory.reclaim_pieces): a
        parcel is not a thing to keep by giving up the errand, nor one to
        hoard by taking the quest again and again. What left the bag, a
        hand or the body goes before the ack (ss_obj_status 0, or a stack's
        new size), like a hand-in's; the gear it took away is recounted
        after it (GEAR_COMMANDS). A kill quest that paid its fee at the take
        (quests.Quest.fee_at_take) gets back what it paid, as the instance
        keeps it (FEE_PAID), the purse before the ack. Rounds or medicine
        lent (quests.lends_consumables) that all come back were not used:
        the day's loan is struck (Store.forget_lent) and the quest is
        offered again at once; one used up keeps it for the day."""
        q_id = int(p.get("q_id", 0))
        row = STORE.quest(q_id)
        if not row or row["char_id"] != self.char_id:
            # Flash removes stale journal entries only on a successful cancel.
            # Nothing belonging to this character remains to cancel.
            self.send("cmdAck", res=0 if q_id > 0 else RES_NO_SUCH)
            return
        quest = quests.get(row["type"])
        STORE.drop_quest(q_id, self.char_id)
        self.fee_shown.pop(q_id, None)
        self._forget_skill_quest(q_id)
        if row['type'] in ny27_quests.YAGA_QUESTS:
            if self.on_map:
                self.send_marks()
            else:
                ny27_quests.navigator_marks(STORE, self.char_id)
        if row['type'] == ny27_quests.DAILY_TURN:
            ny27_runtime.mansion.reset_attempt(STORE, self)
            if self.in_mansion():
                self.room.ny_fight.finish(self.room)
        if row['type'] == ny27_quests.CAMP_TOYS:
            for tid in ny27_runtime.ny.CAMP_TOYS:
                self.inv.reclaim_pieces(tid, 1)
        if row['type'] == ny27_quests.BOOK_BIND:
            for page in ny27_runtime.ny.BOOK_PAGES:
                self.inv.reclaim_pieces(page, 1)
        if row['type'] == ny27_quests.YAGA_KEYS:
            self.inv.reclaim_pieces(ny27_quests.ny.YAGA_KEY, ny27_quests.ny.YAGA_KEY_COUNT)
            ny27_quests.hide_chests(self)
        if row['type'] == ny27_quests.RESCUE:
            self.inv.reclaim_pieces(ny27_quests.ny.MANDARIN, ny27_quests.ny.MANDARIN_COUNT)
        if row['type'] == ny27_quests.BANANAS:
            self.inv.reclaim_pieces(ny27_quests.ny.BANANA, ny27_quests.ny.BANANA_COUNT)
        short = False
        for obj, num in (quest.start_obj if quest else ()):
            back = self.inv.reclaim_pieces(obj, num)
            if back < num and obj in quest.lent \
                    and items.root_of(obj) in (items.AMMO, items.HEAL):
                short = True
        if quest is not None and quests.lends_consumables(quest) and not short:
            STORE.forget_lent(self.char_id, quest.type)
        paid = json.loads(row["progress_json"] or "{}").get(FEE_PAID)
        if quest is not None and paid:
            self.refund_fee(quest, *paid)
        self.send("cmdAck", res=0)
        if row['type'] == ny27_quests.DAILY_TURN and self.loc.id == ny27_quests.MANSION_TOWN:
            self.send_quest_status(ny27_quests.MANSION_ENTRY)
        if row["type"] in ny27_quests.LETTERS:
            for letter in ny27_quests.LETTERS:
                self.send_quest_status(letter)

    @staticmethod
    def offers_home(type_id):
        """Whether an inhabitant of this type registers a home («Прописка»,
        on_conv;op=0): a healer or an explicitly listed Commoner, never a
        bank. The same rule governs the advertised service and the command,
        including NPCs built as Traders for their trophies."""
        root = MOB_TYPES.get(type_id, (None,))[0]
        return not inventory.is_bank(type_id) and world.offers_home(type_id, root)

    def home_here(self, type_id):
        """offers_home, where a home can be: not in a place left only by its
        own ways (travel.no_map) -- the prison's blocks, the range's rooms,
        the quarry -- or /home and a death would lead in past its one way
        in, at any hour: into the prison with its gates shut."""
        return self.offers_home(type_id) and not (
            self.loc is not None and travel.no_map(self.loc.id))

    def cmd_c_ga(self, p):
        """c_ga;gold=<hundredths>: gold into afro at the one rate
        (progression.GOLD_TO_AFRO_RATE). Not a bank's service: the window is
        opened from a button on the global map's top frame
        (GlobalMapInterface -> GoldToAfroInterface, BankAccount.
        convertGoldToAfro), anywhere, with no NPC. It prints «G 1 = A
        <rate>» off the constants frame and sends the ounces typed times
        100, hundredths, the unit the purse is kept in (rounded here: the
        client multiplies a decimal by 100 in floating point). Exactly one
        cmdAck, which the window reads as done or «Не удалось произвести
        операцию» (GoldToAfroInterface.converted), then the purse by
        userInfo_Player. The afro is floored: a hundredth of an ounce is
        rate/100 afro. A figure no purse can hold -- 1e400 is inf to
        float(), and int(round(inf)) is an OverflowError, nan a ValueError
        -- is no figure: refused like a zero, with its one ack (only a
        modified client sends one: the window clamps to the purse)."""
        try:
            gold = int(round(float(p.get("gold", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            gold = 0
        if not self.char_id or gold <= 0:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        ch = self.character()
        if ch.gold < gold:
            self.send("cmdAck", res=RES_NO_MONEY)
            return
        afro = gold * progression.GOLD_TO_AFRO_RATE // progression.GOLD_OUNCE
        ch.add_money(afro, -gold)
        with STORE.booked_as("c_ga"):
            ch.save(STORE)
        log.info("  ..    %d hundredths of gold into %d afro", gold, afro)
        self.send("cmdAck", res=0)
        self.push_money()

    def cmd_on_conv(self, p):
        """Not a conversation: the NPC services with no session of their own.

        op=0 registers this location as home (Attendance.SET_HOME), op=1 buys
        healing from a medic (Attendance.HEAL), op=2 rents transport
        (Rent.getTransport: p1 type, p2 days). Each expects one cmdAck and
        nothing else from the client's side; the effect is all ours. A
        non-zero answer to op=2 is what the client reports as the rental
        failing. op=0 only at a healer or an explicitly listed Commoner
        (offers_home), and not where the map is out of reach (home_here);
        op=1 costs the healer's own fee (npcs.healer_price,
        MEDIC_PRICE where the file names none).
        """
        op = int(p.get("op", -1))
        npc_type = self.npc_type(p.get("mob"))
        if npc_type is None or not self.char_id:
            self.send("cmdAck", res=RES_NO_SUCH)
            return
        if op == 0:
            if not self.home_here(npc_type):
                self.send("cmdAck", res=RES_WRONG_NPC)
                return
            # The cell goes with it: an interior does not know which map
            # cell it stands on, and going home has to end on one.
            STORE.set_home(self.char_id, self.loc.id,
                           round(self.gx), round(self.gy))
            log.info("  ..    home set to %d (%s)", self.loc.id, self.loc.title)
            self.send("cmdAck", res=0)
        elif op == 1:
            if MOB_TYPES[npc_type][0] != world.HEALER:
                self.send("cmdAck", res=RES_WRONG_NPC)
                return
            ch = self.character()
            price = npcs.healer_price(npc_type, MEDIC_PRICE)
            if ch.afro < price:
                self.send("cmdAck", res=RES_NO_MONEY)
                return
            ch.add_money(-price)
            # None is how the Character spells "full" (progression.py).
            ch.hp = None
            ch.sp = None
            with STORE.booked_as("healer", npc_type):
                ch.save(STORE)
            self.push_money()
            self.push_vitals()
            self.send("cmdAck", res=0)
        elif op == 2:
            self.rent_transport(p)
        else:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)

    def rent_transport(self, p):
        """on_conv;op=2;mob=N;p1=<type>;p2=<days> -- hire a vehicle.

        Rent.getTransportAck reads nothing but res: zero is the rental, any
        other number is the one alert "У вас недостаточно денег". So the
        codes below are for the log, and the frames that follow are what the
        player actually sees -- a userInfo_Player carrying the new purse and
        the new tr/tr_hours, which the client does not ask for and cannot
        derive.

        The reach check is the teacher's (training_open): the client only
        opens a rental desk from its own cell or a neighbouring one
        (Gamer.proposeContact), so the server asks for no less.
        """
        entry = self.room.npc(int(p.get("mob", 0) or 0)) \
            if self.room is not None else None
        if not entry or entry[2] != world.LESSOR:
            log.info("  ..    rent refused: %r is no lessor here", p.get("mob"))
            self.send("cmdAck", res=progression.ERR_NOT_FOUND)
            return
        cell, npc_type, _root = entry
        if not progression.within_reach(self.pos, cell, self.loc.width,
                                        self.loc.height):
            log.info("  ..    rent refused: the desk is out of reach")
            self.send("cmdAck", res=progression.ERR_TOO_FAR)
            return
        try:
            type_id, days = int(p.get("p1", 0)), int(p.get("p2", 0))
        except (TypeError, ValueError):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        vehicle = transport.get(type_id)
        if vehicle is None or type_id not in transport.offered_by(npc_type, self.loc.id):
            log.info("  ..    rent refused: type %d is not on this desk's list",
                     type_id)
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        if not transport.valid_days(days):
            log.info("  ..    rent refused: %d days is outside 1..%d",
                     days, transport.MAX_DAYS)
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        char = self.character()
        # The residence permit gate. TransRentInterface refuses this one
        # before it sends anything, so reaching it means a modified client.
        required = max(vehicle["premium"], vehicle.get("required_status",0))
        if required > char.premium_level():
            log.info("  ..    rent refused: type %d needs premium %d",
                     type_id, vehicle["premium"])
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            return
        now = time.time()
        base = transport.until_after(0,now,current=self.transport,type_id=type_id)
        if vehicle.get("required_status") and days > residence.rent_days(char,now,base):
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("Срок аренды превышает оставшийся срок статуса. Если осталось меньше суток, доступна аренда на сутки.")
            return
        afro, gold = transport.price(type_id, days)
        if not char.can_afford(afro, gold):
            log.info("  ..    rent refused: %d afro / %d gold is more than"
                     " the purse holds", afro, gold)
            self.send("cmdAck", res=RES_NO_MONEY)
            return
        before = copy.deepcopy(char.__dict__)
        until = transport.until_after(days,now,current=self.transport,type_id=type_id)
        if type_id in transport.WINTER_RENTALS and until > now + transport.WINTER_MAX_DAYS * 86400:
            self.send("cmdAck", res=RES_NOT_AVAILABLE)
            self.answer("С учётом продления зимний транспорт можно арендовать максимум на 120 дней.")
            return
        try:
            with storage.atomic(STORE.db):
                if not STORE.lock_quest_character(self.char_id):
                    raise ValueError("rental character gone")
                row = STORE.character(self.char_id)
                saved_rental = (row["transport_type"],row["transport_until"]) if row["transport_type"] else None
                if saved_rental != self.transport:
                    raise residence.StaleState("rental changed externally")
                if (row["afro"],row["gold"]) != (char.afro,char.gold):
                    raise residence.StaleState("rental purse changed externally")
                # Every payment saves Character, including its status. Even
                # a gold offer must not overwrite an external status change.
                if (row["premium"],row["premium_until"]) != (char.premium,char.premium_until):
                    raise residence.StaleState("rental status changed externally")
                if required and (char.premium_level() < required
                                 or days > residence.rent_days(char,base=base)):
                    raise residence.StaleState("rental status changed")
                if type_id not in transport.offered_by(npc_type, self.loc.id):
                    self.send("cmdAck", res=RES_NOT_AVAILABLE)
                    return
                char.add_money(-afro, -gold)
                with STORE.booked_as("transport", type_id):
                    char.save(STORE)
                STORE.save_character_state(self.char_id, transport_type=type_id,
                                           transport_until=until)
        except (storage.CommitError,residence.StaleState):
            try:
                self.char = progression.Character.load(STORE,self.char_id)
            except Exception:
                self.char = None
                log.exception("recovering uncertain rental commit failed")
            self.close(force=True)
            return
        except Exception:
            char.__dict__.clear()
            char.__dict__.update(before)
            log.exception("rental was rolled back for %s",self.char_id)
            self.send("cmdAck",res=RES_NOT_AVAILABLE)
            self.answer("Аренда не оформлена, оплата не списана. Повторите попытку.")
            return
        self.transport = (type_id, until)
        log.info("  ..    %s rented type %d for %d day(s), %d afro / %d gold",
                 self.nick, type_id, days, afro, gold)
        # The purse and the vehicle ride the same frame, and it is the only
        # one either travels in. Sent before the acknowledgement, the way a
        # medic's fee is (op=1 above): the ack is the last word on the
        # command, and the client's handler for it only raises an alert.
        self.push_money()
        self.send("cmdAck", res=0)

    def move_in_location(self, p):
        """Echo the path back; the client renders no step until we do.

        Location.movePlayer only records the destination and sends the frame.
        The walk animation starts solely from a server userMove, including for
        the player who asked.
        """
        path = p.get("path")
        # Location.movePlayer registers a cmdAck handler for every single step
        # it asks for. Leaving those unanswered does not stall movement, since
        # that handler is empty, but the queue is strictly ordered: each later
        # reply is then handed to a stale mover instead of the command that
        # earned it, and things like opening a shop quietly stop working.
        if self.room is None and "path" in p:
            self.cancel_passage()
            self.refuse_walk_between_rooms()
            return
        if combat.Fighter.refuse_immobility(self.combat):
            return
        # A refusal is not an acknowledgement with a non-zero res, it is a
        # breakMv, and it goes INSTEAD of the cmdAck: Location.breakMv starts
        # with skipCall("cmdAck", moveCmdAck), taking that handler off the
        # queue itself, and then snaps the walker to pos. Sending both would
        # hand the ack to the next command. id=0 is the player's own walker
        # (Location.getWalker treats a falsy id as the gamer).
        # Interception freezes both starting positions until the shared
        # countdown ends. Refuse exactly like an invalid walk so the client
        # consumes its movement callback without an extra cmdAck.
        if self.combat.preparing() or not self.valid_path(path):
            self.cancel_passage()
            cell = self.live_cell()
            self.pos = cell
            self.send("breakMv", id=0, pos=cell)
            if self.room is not None:
                self.room.broadcast(("actionCancel", dict(id=self.pid, pos=cell)), exclude=self)
            self.combat.c_ap()
            return
        cells = [int(c) for c in path]
        was_walking = self.walk is not None
        walk = self.walk_of(cells)
        if walk is None and len(cells) > 1:
            self.cancel_passage()
            cell = self.live_cell()
            self.pos = cell
            self.send("breakMv", id=0, pos=cell)
            if self.room is not None:
                self.room.broadcast(("actionCancel", dict(id=self.pid, pos=cell)),
                                    exclude=self)
            self.combat.c_ap()
            return
        if walk is not None and self.walk is not None:
            old_cells, old_began = self.walk
            offset = round((walk[1] - old_began) * 1000 / mobs.HEX_MS)
            if 0 <= offset < len(old_cells) and walk[0] == old_cells[offset:]:
                # An old client or an in-flight duplicate can still resend
                # the accepted tail. Consume exactly its movement callback;
                # keep the original clock, AP tracking and passage timer.
                self.send("cmdAck", res=0)
                return
        clock = movement.get(self.room)
        here = self.live_cell()
        if len(cells) == 1:
            cells, walk = [here], None
        elif walk is not None:
            blocked = clock.occupied(self)
            route, began = walk
            if any(c in blocked for c in route[1:]):
                # One bounded search, only when someone occupies the requested
                # route. Clicking an occupied destination stops beside it.
                anchor = route[1] if was_walking and len(route) > 1 else here
                prefix = route[:2] if was_walking and anchor not in blocked else [here]
                goal = cells[-1]
                found = mobs.find_path(self.loc, prefix[-1],
                    lambda c: c == goal if goal not in blocked else progression.within_reach(c, goal, self.loc.width, self.loc.height),
                    blocked, toward=goal)
                route = prefix + found[1:] if found else prefix
                walk = (route, began) if len(route) > 1 else None
                cells = route
        # A delayed stop or a blocked adjacent goal can resolve to no step.
        # Consume the Flash callback, but do not reset an action's timer or
        # send actionCancel (which also clears the owner's progress bar).
        if self.walk is None and (walk is None or len(walk[0]) == 1):
            pending = any(getattr(self.combat, name, None) is not None
                          for name in ('aim', 'strike', 'healing', 'reloading'))
            # Switching the primary slot stops the walk without a timer.
            # Assigning pos again would forget the crossed cells needed by
            # the next queued click, even though we never left this hex.
            if pending or self._completed_walk is not None:
                self.send("cmdAck", res=0, walk_stopped=1)
                if not pending and self.passage is None:
                    self.arm_passage(1)
                return
        # A genuinely new route replaces the pending walk-in as before.
        combat.Fighter.cancel_reaim(self.combat)
        self.cancel_passage()
        self.send("cmdAck", res=0)
        if walk is not None:
            cells = walk[0]
        # Replacing a walk drops its prefix. Flash can still have clicks
        # in flight from those hexes. Remember only actually crossed origins,
        # never a planned tail. A stop, collision or teleport clears them.
        origins = ()
        # A stopped action keeps only its traversed prefix. Carry that
        # prefix through the first restart too: several clicks can be queued.
        previous = self.walk or self._completed_walk
        if walk is not None and previous is not None:
            old_cells, old_began = previous
            crossed = min(len(old_cells) - 1, movement.elapsed_ms(walk[1], old_began) // mobs.HEX_MS)
            origins = (self._walk_origins + tuple(old_cells[max(0, crossed - 8):crossed]))[-8:]
        self.pos = cells[-1]
        self._walk_origins = origins
        # The figure starts from cells[0] on the echo below and is not at
        # pos for another HEX_MS a step (live_cell).
        self.walk = walk
        if walk is not None:
            clock.accept(self, cells, walk[1])
        try:
            # Walking drops the aim (the client cancels its own bar on this
            # userMove) and costs a point a hex while the room is at war.
            self.combat.moved(cells)
            if len(cells) == 1:
                self.pos = cells[0]
                # LocWalker.startMove needs two cells. A stop has no new
                # movement callback to consume: never use breakMv here.
                self.send("actionCancel", pos=cells[0])
                if self.room is not None:
                    self.room.broadcast(("actionCancel", dict(id=self.pid, pos=cells[0])),
                                        exclude=self)
                self.combat.c_ap()
                self.arm_passage(1)
                return
            step_ms = (min(mobs.HEX_MS - 1,
                           movement.elapsed_ms(asyncio.get_running_loop().time(), walk[1]))
                       if walk is not None else 0)
            self.send("userMove", id=0, path=cells, step_ms=step_ms, ap=self.combat.ap)
            # The same walk under our real id for everyone else in the room:
            # Location.userMove looks the walker up by id and 0 is always the
            # viewer's own figure (Location.getWalker).
            if self.room is not None:
                self.room.broadcast(("userMove", dict(id=self.pid, path=cells, step_ms=step_ms)),
                                    exclude=self)
        finally:
            # A barter needs the two side by side; a step away ends it --
            # the step is taken (pos above) whatever failed on the way.
            self.barter.moved()
        self.arm_passage(len(cells))

    def refuse_walk_between_rooms(self):
        """A walk that arrives after an lcall and before its lenter.

        enter_location has left the old room and enter_room has not joined
        the next, and self.loc and self.pos are already the next location's.
        The walk was sent from the location being left -- the client stops
        sending moveTo only once the lcall reaches it (FilterManager.
        createCWFilter) -- so its cells are numbered for that file's grid:
        taken, they would land wherever those numbers fall in the new one,
        on rock as readily as not, and lenter would stand the player there.
        Every lcall opens this gap -- a door, a quest way, /goto, a walk-in,
        a resurrection -- for the one round trip the lcall takes to arrive.

        It is refused, and nothing moves: lenter puts the player on the cell
        the server moved him to. The step is still owed its cmdAck -- the
        location being left keeps its moveCmdAck on the queue until lenter
        (Location.kill), and the handler reads nothing in the answer -- and
        this once the refusal is that ack, not a breakMv: the location being
        left and the one being built both listen for breakMv, and both would
        move the one walker (Location.getWalker gives master.gamer's) to a
        cell numbered for the new grid and looked up in the old one
        (LocWalker.breakMove), whose finishMove opens the exit window if the
        cell happens to be a zone there.

        A frame without a path is left to move_in_location's own refusal: a
        map's moveTo in flight registers no cmdAck (GlobalMap.playerMove),
        so an ack for it would be handed to whatever command came next.
        """
        log.info("  ..    walk between rooms, into %s: refused", self.loc.file)
        self.send("cmdAck", res=RES_NOT_READY)

    # --- walk-in passages ----------------------------------------------------
    # A way a location file draws without a zone on it: the client never
    # opens its exit window there (Location.finishMove asks for the zone
    # flag). data/passages.json lists such cells under walk_in, and a walk
    # that ends on one moves the player through once the figure has arrived
    # -- or, if a fight holds it shut then, the moment the fight lets them
    # go, for as long as they stay on the cell (take_passage). No place has
    # one now: the Nubian mine's mouth and EXIT sign were the two, and its
    # quests are the way in and out again (hand_in_way); test_walk_in
    # keeps the mechanism running on a table of its own.
    # Nothing on the client side waits for this -- no chWorld was sent, no
    # handler is queued -- so it is an lcall and nothing else, the way /goto
    # and a resurrection move a player.

    def arm_passage(self, path_len):
        """After a walk: if it ends on a walk-in cell, go through when the
        figure gets there (travel.walk_seconds)."""
        if self.room is None or travel.walk_in_at(self.loc, self.pos) is None:
            return
        delay = travel.walk_seconds(path_len)
        if self.walk is not None:
            delay = max(0, self.walk[1] + delay - asyncio.get_running_loop().time())
        self.passage = asyncio.get_running_loop().call_later(
            delay, self.take_passage,
            self.room, self.pos)

    def cancel_passage(self):
        if self.passage is not None:
            self.passage.cancel()
            self.passage = None

    def take_passage(self, room, pos, said=frozenset()):
        """The walk has ended on a walk-in cell: open what lies beyond.

        Asked again rather than trusted, because a second has passed: the
        player must still be standing there, in the same room, alive, and not
        held by a fight -- the same hold chWorld keeps, or the passage would
        be the way out of every fight at its mouth. A refusal is a line of chat:
        there is no command of the client's to refuse.

        A fight only postpones it. The player who stays on the cell has not
        changed their mind, and cannot say so again -- the client sends no
        path to the cell it stands on -- so the passage asks once more every
        PASSAGE_RETRY for as long as they stand there, and goes the moment
        the fight lets them. Whatever ends that wait ends it here or before:
        a new moveTo and leaving the room cancel the timer (move_in_location,
        leave_room: the map, /goto, a resurrection, a dropped socket), and a
        death leaves the player lying on the cell, which the check below
        refuses without asking again. said holds the reasons already told,
        so the wait is one line of chat per reason and not one a second.
        """
        self.passage = None
        if (self.closed or self.on_map or self.room is not room
                or self.pos != pos or self.combat.dead):
            return
        # A timer, not a command: nothing in handle() is around this to
        # keep a bug from taking the player's session with it.
        try:
            self.go_through_passage(said)
        except Exception:
            log.exception("  !!    walk-in from %s failed", self.loc.file)

    def fight_hold(self):
        """Why the player may not be moved out of this room just now, or
        None: "timer", the exit timer in_combat keeps (the one chWorld is
        refused by), which a creature still after the player does not
        prolong -- only a hit given or taken does -- or "acting": a shot, a
        swing or a heal of the player's own still in the air. The lcall
        would cancel that half-way (Fighter.left), and a shot at a creature
        that nothing was after turns it on the shooter when it lands -- the
        fight the player has just started."""
        fighter = self.combat
        if fighter.in_combat():
            return "timer"
        if fighter.acting():
            return "acting"
        return None

    def exit_seconds(self):
        """Whole seconds the exit timer has left, at least one: what the
        client's own countdown shows (LocationInterface.exitTimer)."""
        return max(1, math.ceil(self.combat.exit_timer_left()))

    def hold_line(self, verb):
        """(reason, line of chat) while a fight holds the player where he
        is, or None: what a walk-in ("пройдёте") and a way handed in
        ("отправитесь") wait for. The line is None for a hold nobody needs
        telling about: the move goes by itself the moment a shot in the air
        lands."""
        reason = self.fight_hold()
        if reason == "timer":
            return reason, "Идёт бой: %s через %d с" % (verb, self.exit_seconds())
        if reason == "acting":
            return reason, None
        return None

    def passage_hold(self):
        """hold_line for a walk-in: while the player may not go through."""
        return self.hold_line("пройдёте")

    def go_through_passage(self, said=frozenset()):
        """What leave_through_exit does for a door, minus the cmdAck: the
        client sent no chWorld and holds no handler for one."""
        hold = self.passage_hold()
        if hold is not None:
            reason, line = hold
            if line and reason not in said:
                self.say(line)
                said = said | {reason}
            self.passage = asyncio.get_running_loop().call_later(
                PASSAGE_RETRY, self.take_passage, self.room, self.pos, said)
            return
        try:
            dest = travel.plan_walk_in(self.loc, self.pos,
                                       round(self.gx), round(self.gy))
        except travel.Refused as why:
            self.say(str(why))
            return
        self.cancel_travel()
        self.gx, self.gy = dest.gx, dest.gy
        combat.remember_exit_cell(self)
        self.loc = world.location(dest.loc_id)
        self.pos = dest.pos
        log.info("  ..    walk-in -> %s (%s) at %d, cell %d,%d",
                 self.loc.title, self.loc.file, self.pos, self.gx, self.gy)
        self.enter_location()

    def valid_path(self, path):
        """The structural check only: a real one is task 1.8.

        Cells must exist in this location's grid. The client's own findPath
        never produces anything else, so whatever fails here came from a
        modified client or a desync, and either way the walker is put back
        where the server has it.

        In a location of ours (data/locations, world.Location.ours) no step
        may land on a wall either: a client still on the release before the
        place draws a desert template there and paths straight through the
        walls the editor drew. The first cell is where the walker stands,
        wherever that is.
        """
        if not isinstance(path, list) or not path or len(path) > self.loc.width * self.loc.height + 1:
            return False
        cells = self.loc.width * self.loc.height
        if not all(type(c) is int and 0 <= c < cells for c in path):
            return False
        if getattr(self.loc, "ours", False):
            walls = self.loc.obstacles
            steps = path[1:] or path
            if any(c in walls and c != self.pos for c in steps):
                return False
        return True


# Pure read-only item-catalogue frames that may interleave inside one
# ss_get_di burst without touching inventory rows or session state.
DI_BATCH_READONLY = frozenset(("ss_get_di", "ss_get_si", "ss_get_s_si"))
DI_BATCH_MAX = 64


def _di_prefetch_oids(sess, frames):
    """Parsed DB-backed OIDs for one contiguous read-only ss_get_di burst."""
    if (sess.closed or getattr(sess, "training_ground", None) is not None
            or getattr(sess, "inv", None) is None):
        return []
    if CHEATS and sess.room is not None and any(
            actor.peer == "local-test-bot" for actor in sess.room.players):
        return []
    oids = []
    for name, params in frames:
        if name != "ss_get_di":
            continue
        parsed = inventory.parse_oid(params.get("obj"))
        if not parsed:
            continue
        uniq = parsed[0]
        if mobs.VIRTUAL_BASE <= uniq < training_ground.SERIAL_BASE:
            continue
        oids.append(parsed)
    return oids


async def _dispatch_raw_frames(sess, writer, raw_frames, loop, yield_at):
    """Decode and dispatch one socket read's complete frames.

    Consecutive read-only item-info requests (ss_get_di, optionally
    interleaved with ss_get_si / ss_get_s_si) are prefetched in one batch
    and discarded before any other command or event-loop yield.
    """
    idx = 0
    total = len(raw_frames)
    while idx < total:
        # drain/read may both complete immediately while a socket has
        # buffered traffic. Yield between complete commands so one
        # connection cannot starve combat timers and other players.
        if loop.time() >= yield_at:
            await asyncio.sleep(0)
            yield_at = loop.time() + COMMAND_TIME_SLICE
        # Closed under our feet (a relogin elsewhere, a kick): the
        # rest of what this socket sent is not read at all, see
        # Session.handle.
        if sess.closed or sess.writer is not writer:
            break
        raw = raw_frames[idx]
        idx += 1
        if raw == b"<policy-file-request/>":
            writer.write(POLICY)
            continue
        try:
            name, params = decode(raw)
        except Exception as exc:
            packetlog.malformed(raw, exc)
            # One answer to every command the client waits on, even
            # one that cannot be read (a modified client's
            # «c_ga;gold=nan;»): its name says whether it waits,
            # and a silence would hand every later reply to the
            # wrong handler.
            if bad_frame_expects_ack(raw):
                sess.send("cmdAck", res=bad_frame_res(raw))
            continue
        if name in DI_BATCH_READONLY and idx < total:
            run = [(name, params)]
            di_count = int(name == "ss_get_di")
            while idx < total and di_count < DI_BATCH_MAX:
                nxt = raw_frames[idx]
                if nxt == b"<policy-file-request/>":
                    break
                try:
                    n_name, n_params = decode(nxt)
                except Exception:
                    break
                if n_name not in DI_BATCH_READONLY:
                    break
                run.append((n_name, n_params))
                if n_name == "ss_get_di":
                    di_count += 1
                idx += 1
            run_started = loop.time()
            slice_start = 0
            window = len(run)
            prefetched_inv = None
            try:
                for step, (r_name, r_params) in enumerate(run):
                    if step and loop.time() >= yield_at:
                        if prefetched_inv is not None:
                            prefetched_inv.clear_di_prefetch()
                            prefetched_inv = None
                        # A short first slice may have been spent on earlier commands.
                        # Retry the full tail once in that case. Otherwise bound rereads
                        # by actual progress to avoid quadratic work on slow bursts.
                        if slice_start or loop.time() - run_started >= COMMAND_TIME_SLICE:
                            window = step - slice_start
                        slice_start = step
                        await asyncio.sleep(0)
                        yield_at = loop.time() + COMMAND_TIME_SLICE
                    if sess.closed or sess.writer is not writer:
                        break
                    if step == slice_start and di_count >= 2 and window >= 2:
                        oids = _di_prefetch_oids(sess, run[step:step + window])
                        if len(oids) >= 2:
                            prefetched_inv = sess.inv
                            try:
                                prefetched_inv.prefetch_di(oids)
                            except Exception:
                                log.exception("  !!    ss_get_di prefetch failed; falling back to per-item reads")
                                prefetched_inv.clear_di_prefetch()
                    sess.handle(r_name, r_params)
                    if sess.resumed is not None:
                        SESSIONS.discard(sess)
                        sess = sess.resumed
                        SESSIONS.add(sess)
                        break
            finally:
                if prefetched_inv is not None:
                    prefetched_inv.clear_di_prefetch()
            if sess.closed or sess.writer is not writer:
                break
            continue
        sess.handle(name, params)
        if sess.resumed is not None:
            SESSIONS.discard(sess)
            sess = sess.resumed
            SESSIONS.add(sess)
    return sess, yield_at


async def handle_client(reader, writer):
    loop = asyncio.get_running_loop()
    yield_at = loop.time() + COMMAND_TIME_SLICE
    peer = writer.get_extra_info("peername")
    log.info("connect %s", peer)
    sess = Session(writer, peer)
    SESSIONS.add(sess)
    fr = FrameReader(policy=True, max_frame_bytes=MAX_COMMAND_FRAME_BYTES)
    try:
        while True:
            data = await reader.read(4096)
            if not data:
                break
            sess, yield_at = await _dispatch_raw_frames(
                sess, writer, fr.feed(data), loop, yield_at)
            if sess.closed or sess.writer is not writer:
                break
            await writer.drain()
            if sess.closed or sess.writer is not writer:
                break
    # ConnectionError: a reset, and a broken pipe too -- a write to a socket
    # the client has already shut (the online list going out while it
    # quits) raises BrokenPipeError out of the next read.
    except FrameTooLarge:
        log.warning("incoming command frame too large from %s; closing connection", peer)
    except (ConnectionError, asyncio.IncompleteReadError):
        pass
    finally:
        # A link that simply breaks lands here too, with no logout before
        # it, and the position is written all the same; close() is what
        # makes that safe after a logout already wrote it.
        log.info("disconnect %s", peer)
        if sess.writer is writer:
            SESSIONS.discard(sess)
            sess.close()


async def handle_policy(reader, writer):
    """The socket policy, on its own port (LAVA_POLICY_PORT): whatever the
    Flash player sends, the file goes back and the socket is closed.

    A player that hangs up first -- the page closed or reloaded while it
    asked, a scanner knocking, a link that died -- is no fault of ours: a
    reset, a broken pipe or a read that timed out is one line of the log.
    Raised out of here it was asyncio's «Unhandled exception in
    client_connected_cb» with a traceback, an ERROR in the error log the
    admin panel shows (production, 2026-10-09)."""
    try:
        await reader.read(64)
        writer.write(POLICY)
        await writer.drain()
    except (ConnectionError, TimeoutError) as exc:
        log.info("  policy %s hung up: %s", writer.get_extra_info("peername"),
                 type(exc).__name__)
    finally:
        writer.close()


async def main():
    # The error log's file is on the root since the imports (errlog.install
    # above), and basicConfig does nothing to a root that has a handler: it
    # comes off for it and goes back on after.
    errlog.detach()
    logging.basicConfig(level=os.environ.get("LAVA_LOG_LEVEL", "INFO").upper(),
                        format="%(asctime)s %(message)s")
    # WARNING and above to LAVA_ERR_LOG as well, the file the admin panel
    # shows (errlog, README «Журнал ошибок»). What goes to stderr stays as
    # it is: the deploy gate reads it.
    errlog.install()
    packetlog.configure()
    # Content is read before the first socket is open, never inside a
    # handler: a lazy load of the wiki tables once stalled the loop for two
    # seconds on whichever request touched an item first.
    items.preload()
    if CHEATS:
        try:
            training_ground.preload_local_loadout()
        except ValueError:
            log.warning("Local load-test catalogue unavailable", exc_info=True)
    if training_ground.enabled():
        training_ground.preload()
    # A quest row naming a thing the game does not have, or handing over one
    # worth something, stops the server here, as a broken chain stops it at
    # the import (quests.check_items): at a hand-in it would be a quest
    # written as done, nothing paid and no ack.
    quests.check_items()
    # So does a data/questgen_setcraft.json built off another ladder than
    # data/sets.json is now: its prices would not be the stalls' (setcraft).
    setcraft.check_rows()
    # So does an inhabitant put down by hand who cannot stand where the
    # table says (rooms.check_placements): a room is built on its first
    # entry, and there the player would meet a creature the client cannot
    # draw, or one on the exit.
    rooms.check_placements(MOB_TYPES)
    # And so does a timed window whose rows cannot work (events.check).
    events.check(MOB_TYPES)
    # And a warehouse a clan could not take or collect at: its boss, flag or
    # box not in its room, its box's row missing or out of its window
    # (holdings.check).
    holdings.check()
    import event_access
    event_access.check()
    holdings.reset_warehouses(STORE)
    names.document()
    # Preserve old instances before ground rows are cached or clients connect.
    if accounts.run_once(STORE.db, weapon_durability_migration.MIGRATION,
                         weapon_durability_migration.migrate):
        log.info("preserved durability proportions (%s)",
                 weapon_durability_migration.MIGRATION)
    # Bags left lying when the last process ended go back where they lay,
    # for the rest of their time; what ran out meanwhile, or has no place
    # written down, is cleared (combat.restore_ground).
    swept, back = combat.restore_ground(ROOMS, STORE)
    if swept:
        log.info("cleared %d item(s) the last run left on the ground", swept)
    if back:
        log.info("%d item(s) back on the ground where the last run left them", back)
    # The admin panel's gifts to players not in the game, given bare before
    # 2026-09-29: once per database, here rather than in accounts.migrate,
    # which the registration page runs too and which knows no catalogue.
    if accounts.run_once(STORE.db, inventory.OFFLINE_GIFTS_FIX,
                         inventory.fill_offline_gifts):
        log.info("filled the admin panel's offline gifts (%s)",
                 inventory.OFFLINE_GIFTS_FIX)
    # Upgrade existing gifts for offline owners as well as parcels/lots.
    # The new marker also runs when the earlier parcel-only fix already ran.
    if accounts.run_once(STORE.db, inventory.HAND_VALENTINES_FIX,
                         inventory.repair_legacy_hand_valentines):
        log.info("repaired old valentines in all storage (%s)",
                 inventory.HAND_VALENTINES_FIX)
    # From the first socket on, the error log takes no more than twenty
    # records of one kind a minute: anybody can send unknown commands by
    # the thousand. Everything above went in whole (errlog.serving).
    prison_armbands.start(STORE, ONLINE)
    NY.field_camps.start()
    snow_task = asyncio.create_task(ny27_rewards.snow_deadline(STORE, ONLINE))
    errlog.serving()
    game = await asyncio.start_server(handle_client, HOST, PORT)
    log.info("game server on %s:%d", HOST, PORT)
    log.info("%s", bosses.describe())
    log.info("%s", events.describe())
    log.info("%s", holdings.describe())
    servers = [game]
    admin_task = asyncio.ensure_future(drain_admin_actions())
    # Lots that ran out while the server was down are settled by the first
    # pass, before anybody can search for them.
    auction_task = asyncio.ensure_future(auction.run(STORE, ONLINE))
    history_task = asyncio.ensure_future(login_history.maintain(STORE))
    if POLICY_PORT:
        try:
            pol = await asyncio.start_server(handle_policy, HOST, POLICY_PORT)
            log.info("policy server on %s:%d", HOST, POLICY_PORT)
            servers.append(pol)
        except PermissionError:
            log.warning("no permission for port %d; policy served inline only",
                        POLICY_PORT)
        except OSError as e:
            # Taken, by another server of ours as a rule: on Linux a second
            # one is refused 843 as non-root and lands above; on Windows
            # anybody may bind it, so the first holds it and the rest came
            # down here and died at start, with every suite on the machine.
            # The policy is answered inline on the game port regardless.
            log.warning("port %d is taken (%s); policy served inline only",
                        POLICY_PORT, e.strerror or e)
    # run.sh stop sends SIGTERM and a terminal sends SIGINT. Either one only
    # raises the flag; the leaving is done below, on the loop, so a handler
    # in the middle of a frame finishes it first. Without this the loop just
    # died with every handle_client parked in read(), no finally ran, and
    # whoever was online came back wherever they had logged out the time
    # before.
    global STOPPING
    loop = asyncio.get_running_loop()
    stopping = STOPPING = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, stopping.set)
        except NotImplementedError:
            # Windows: the proactor loop has no signal handlers, and the
            # process used to die right here before it had served a frame.
            # A plain handler raises the same flag from the loop's thread;
            # Ctrl-C reaches it, a TerminateProcess from outside does not
            # and takes the loop with it, as it does any process.
            signal.signal(sig, lambda *_a: loop.call_soon_threadsafe(stopping.set))
    await stopping.wait()
    NY.field_camps.stop()
    snow_task.cancel()
    admin_task.cancel()
    auction_task.cancel()
    history_task.cancel()
    prison_armbands.stop(STORE)
    await shutdown(servers)


ADMIN_POLL_SECONDS = float(os.environ.get("LAVA_ADMIN_POLL", "1.0"))
# The flag main() waits on to stop: a signal raises it, and so does an
# admin's "halt" (apply_admin_action).
STOPPING = None

# The stop announced ahead of a restart, and the frames that count it down
# (stopwarn.py): to everyone logged in, the people a stop disconnects -- not
# the healthcheck's probe nor a socket still at the login screen.
STOP = stopwarn.Countdown(
    lambda: [s for s in list(SESSIONS) if not s.closed and s.account], STORE)


def session_for(char_id):
    """The in-memory owner, including a body without a socket."""
    body = ONLINE.by_char.get(char_id)
    if body is not None and body.linger is not None:
        return body
    for sess in SESSIONS:
        if sess.char_id == char_id and not sess.closed:
            return sess
    return None


def admin_progress_text(kind, args, state):
    """What the queue's 'xp' and 'stat' write back: «+6000 опыта: стрельба
    7 (5733/12800)», «-500 опыта: специализация «Пистолеты» 1 (0/10000)»,
    «уровень: стрельба 3 (0/800)»."""
    if kind == "xp":
        return "%+d опыта: %s" % (int(args.get("xp") or 0), state)
    return "уровень: %s" % state


def parse_admin_look(res, minutes=None):
    """Validate admin look action arguments -> (res, duration_minutes, error)."""
    try:
        parsed_res = int(0 if res is None else res)
    except (TypeError, ValueError):
        return None, None, "отказ: нужен номер облика"
    if parsed_res == 0:
        return 0, None, None
    if parsed_res not in sets.ADMIN_LOOKS:
        return None, None, "отказ: неизвестный облик %d" % parsed_res
    if minutes is None or minutes == "":
        return parsed_res, None, None
    try:
        duration = int(minutes)
    except (TypeError, ValueError):
        return None, None, "отказ: срок должен быть целым числом минут"
    if duration <= 0:
        return None, None, "отказ: срок должен быть положительным числом минут"
    return parsed_res, min(duration, sets.ADMIN_LOOK_MAX_MINUTES), None


def refused_gift(type_id):
    """What an admin's gift of this type is refused with, or None: closed P
    models (PREMIUM_REFUSED) and models retired by name
    (RETIRED_REFUSED, items.retired) are out of the game for an admin too,
    in the game (Session.admin_give) and out of it (apply_admin_action)."""
    if items.premium_out_of_game(type_id):
        return PREMIUM_REFUSED % type_id
    if items.retired(type_id):
        return RETIRED_REFUSED % (
            type_id, names.text(items.STRING_ID_OFFSET + type_id).split("$")[0].strip())
    if items.weapon_use_error(type_id):
        return items.WEAPON_UNAVAILABLE
    if items.acquisition_blocked(type_id):
        return "Выдача оружия и брони выше %d уровня временно недоступна" % items.PLAYER_GEAR_MAX_LEVEL
    return None


def apply_admin_action(row):
    """Carry out one queued action and say what happened.

    A character who is online is changed through the session holding it,
    because Character.save() writes its own numbers back at logout and would
    undo anything done behind it. A character who is not online has no such
    copy, so the database is the truth and is written directly.
    """
    args = json.loads(row["args_json"] or "{}")
    kind = row["kind"]
    sess = session_for(row["char_id"]) if row["char_id"] else None

    if kind == "kick" or kind == "ban":
        if kind == "ban":
            STORE.set_banned(row["account_id"], bool(args.get("banned", True)))
        target = None
        for s in SESSIONS | {s for s in ONLINE if s.linger is not None}:
            if s.account and s.account["id"] == row["account_id"]:
                target = s
                break
        if target is None:
            return ("забанен, в игре его нет" if kind == "ban"
                    else "в игре его нет")
        target.kick(row["admin"], args.get("seconds", 0), args.get("reason", ""))
        return "выкинут из игры"

    # A clan's action names a clan, not a character, so it goes before the
    # question of one (clan_admin.py).
    if kind == "clan":
        return clan_admin.apply(row, CLANS)

    # So does a stop announced ahead, and its calling off: the whole
    # server's (stopwarn.py). Only an admin's row reaches here -- the panel
    # behind its sign-in, or stopwarn.py inside the game's container.
    if kind == "stop":
        return STOP.start(args.get("seconds"), row["admin"], made_at=row["made_at"],
                          skip_empty=bool(args.get("skip_empty")))
    if kind == "stop_cancel":
        return STOP.cancel(row["admin"])
    # The stop itself, now, the way SIGTERM makes it (shutdown): everyone
    # told, saved and dropped, then the process ends. For Windows, where no
    # signal reaches a process from outside but TerminateProcess, which saves
    # nobody: serve_local.ps1 queued this (stopwarn.py halt) and came back
    # the next time wherever the last logout had left whoever was online
    # (the owner, 2026-10-09).
    if kind == "halt":
        if STOPPING is None:
            return "отказ: сервер ещё не запущен"
        STOPPING.set()
        return "сервер останавливается: места записаны при выходе каждого"

    if row["char_id"] is None:
        return "действию нужен персонаж"

    if kind in ("eden", "eden_release"):
        try:
            return eden.admin_apply(STORE, row, sess, travel.home(
                STORE.character(row["char_id"]), (START_LOC, GLOBAL_X, GLOBAL_Y)))
        except storage.CommitError:
            if sess is not None:
                # A lost COMMIT reply must not leave an ordinary online body
                # while the durable sentence already confines its character.
                try:
                    sess.char = progression.Character.load(STORE, sess.char_id)
                    sess.eden_sentence = eden.assigned(STORE, sess.char_id)
                finally:
                    sess._failed_location_entry = True
                    sess.close(force=True)
            raise

    if sess is not None:
        if kind == "money":
            return sess.admin_money(args.get("afro", 0), args.get("gold", 0))
        if kind == "item":
            return sess.admin_give(args["type_id"], args.get("count", 1))
        if kind == "transport":
            return sess.admin_transport(args["type_id"], args.get("days"))
        if kind == "look":
            return sess.admin_set_look(args.get("res", 0), args.get("minutes"))
        if kind == "goto":
            return sess.admin_goto(args.get("loc_id"), args.get("gx"),
                                   args.get("gy"))
        if kind in ("xp", "stat"):
            return sess.admin_progress(kind, args)
        return "неизвестное действие: %s" % kind

    # Offline: nothing is holding this character, so the row is the truth.
    row_c = STORE.character(row["char_id"])
    if row_c is None:
        return "персонажа нет"
    if kind == "money":
        with STORE.booked_as("admin"):
            STORE.save_character_state(
                row["char_id"],
                afro=int(row_c["afro"]) + int(args.get("afro", 0)),
                gold=int(row_c["gold"]) + int(args.get("gold", 0)))
        return "начислено (не в игре)"
    if kind in ("xp", "stat"):
        ch = progression.Character.load(STORE, row["char_id"])
        try:
            _changed, state = ch.admin_edit(kind, args)
        except ValueError as exc:
            return str(exc)
        ch.save(STORE)
        return admin_progress_text(kind, args, state) + " (не в игре)"
    if kind == "item":
        type_id = int(args["type_id"])
        if items.params_of(type_id) is None:
            return "предмета %d нет в каталоге" % type_id
        refused = refused_gift(type_id)      # as Session.admin_give
        if refused:
            return refused
        count = int(args.get("count", 1))
        if not items.heapable(type_id):
            count = 1
        # Factory-fresh, as Session.admin_give's Inventory.create makes it:
        # the bare row this was gave a gun 0 of 0, past any repair window
        # (inventory.OFFLINE_GIFTS_FIX mends the ones already given).
        fields = inventory.new_fields(type_id, max(1, min(count, 999)))
        STORE.create_item(row["char_id"], type_id, fields.pop("root"), **fields)
        return "положено в рюкзак (не в игре)"
    if kind == "transport":
        type_id = int(args["type_id"])
        if type_id == 0:
            STORE.save_character_state(row["char_id"], transport_type=None,
                                       transport_until=None)
            return "транспорт снят (не в игре)"
        if transport.get(type_id) is None:
            return "транспорта %d нет в таблице" % type_id
        if transport.premium(type_id):        # as Session.admin_transport
            return PREMIUM_TRANSPORT_REFUSED % type_id
        days = max(1, min(int(args.get("days") or transport.MAX_DAYS),
                          transport.MAX_DAYS))
        STORE.save_character_state(
            row["char_id"], transport_type=type_id,
            transport_until=transport.until_after(days))
        return "выдан на %d дн. (не в игре)" % days
    if kind == "look":
        parsed_res, duration, err = parse_admin_look(args.get("res", 0), args.get("minutes"))
        if err is not None:
            return err
        if parsed_res == 0:
            STORE.save_character_state(row["char_id"], admin_look=None,
                                       admin_look_until=None)
            return "облик снят (не в игре)"
        until = int(time.time()) + duration * 60 if duration is not None else None
        STORE.save_character_state(row["char_id"], admin_look=parsed_res,
                                   admin_look_until=until)
        title = sets.ADMIN_LOOKS[parsed_res]
        if duration is not None:
            return "облик «%s» (%d) на %d мин. (не в игре)" % (title, parsed_res, duration)
        return "облик «%s» (%d) (не в игре)" % (title, parsed_res)
    if kind == "goto":
        loc_id = args.get("loc_id")
        if loc_id is None:
            gx, gy = int(args["gx"]), int(args["gy"])
            loc_id = ny27_quests.map_destination(gx, gy)
        else:
            loc_id = int(loc_id)
            gx, gy = (ny27_quests.YAGA_CELL if loc_id == ny27_quests.YAGA_HUT
                      else world.unpack(loc_id) if world.is_wilderness(loc_id)
                      else world.cell_of(loc_id) or (row_c["gx"], row_c["gy"]))
        STORE.save_character_state(row["char_id"])       # no-op, keeps the API
        STORE.db.execute(
            "UPDATE characters SET loc = ?, gx = ?, gy = ?, on_map = 0"
            " WHERE id = ?", (loc_id, gx, gy, row["char_id"]))
        STORE.db.commit()
        return "перенесён (войдёт там)"
    return "неизвестное действие: %s" % kind


def broadcast_online_count():
    """Publish only the entered-player count, never a global roster.

    Directory membership survives room changes and excludes the login and
    character creation screens. Legacy hello;online=2 still opts into the
    count, but cannot request names. Unpatched clients keep their original
    frame sequence; this push never participates in the cmdAck queue.
    """
    connected = [s for s in ONLINE if not s.closed]
    count = len(connected)
    for sess in connected:
        if sess.online_counter and not sess.closed:
            rooms.send_to(sess, "online", dict(count=count))


def publish_online():
    """Write down who is playing, for the panel in the other process.

    It cannot see the sessions -- they are objects in this one -- so the
    snapshot goes through the database with the rest of the traffic between
    the two. Each pass samples all sessions so an abrupt end needs no extra
    event. Store replaces a changed snapshot and stamps an unchanged one.
    """
    rows = []
    for sess in list(SESSIONS):
        if sess.closed or not sess.char_id:
            continue
        loc = getattr(sess, "loc", None)
        rows.append(dict(
            char_id=sess.char_id,
            nick=sess.nick or "",
            login=(sess.account["login"] if sess.account else ""),
            loc=(loc.id if loc is not None else None),
            title=("на карте" if sess.on_map else
                   (loc.title if loc is not None else "")),
            gx=int(sess.gx or 0), gy=int(sess.gy or 0),
            since=int(getattr(sess, "since", time.time()))))
    STORE.set_online(rows)
    # Persist online time in one batch, not a write per buff or per hit.
    STORE.checkpoint_effects([row["char_id"] for row in rows])


async def drain_admin_actions():
    """Watch the queue the admin panel writes into, and the site's stance
    orders after it (site_orders.py, a table of their own).

    Polling, and not a socket between the two processes: one small indexed
    read a second costs nothing, needs no port, no second protocol and no
    second thing to authenticate, and it keeps working when the panel is
    restarted under the game or the other way round.
    """
    warehouse_cycle = None
    while True:
        try:
            cycle = holdings.warehouse_reset_at()
            if cycle != warehouse_cycle:
                holdings.reset_warehouses(STORE, ROOMS)
                warehouse_cycle = cycle
            publish_online()
            for row in STORE.admin_pending():
                try:
                    result = apply_admin_action(row)
                except Exception as exc:                 # noqa: BLE001
                    log.exception("admin action %d failed", row["id"])
                    result = "ошибка: %s" % exc
                log.info("  ..    admin %s: %s -> %s",
                         row["admin"], row["kind"], result)
                STORE.admin_done(row["id"], result)
            # Then the stance steps ordered on the site: a table of their
            # own and a handler that knows nothing but a stance step
            # (site_orders.py) -- never apply_admin_action, which carries
            # out whatever an admin may order. It logs its own failures.
            site_orders.drain(STORE, CLANS)
            # The stop's row, for the panel and the deploy (stopwarn.py):
            # written only when it changes, who is logged in included.
            STOP.publish()
        except Exception:                                # noqa: BLE001
            # A failure here must not take the game down with it.
            log.exception("admin queue")
        await asyncio.sleep(ADMIN_POLL_SECONDS)


async def shutdown(servers):
    """Stop listening, warn and save everyone online, then let the loop end.

    Each client is told with a shutdown frame before its position is
    written and its socket closed, and the writers are awaited so that
    frame is actually on the wire before the process is gone.
    """
    log.info("shutting down, %d session(s) online", len(SESSIONS))
    for srv in servers:
        srv.close()
    # The stop the players were told of, if one was announced: its row is
    # cleared now, so nothing reads a countdown this process will not finish.
    try:
        STOP.forget()
    except Exception:                                    # noqa: BLE001
        log.exception("  ..    clearing the stop's row failed")
    live = list(SESSIONS | {s for s in ONLINE if s.linger is not None})
    for sess in live:
        sess.shutdown()
    await asyncio.gather(*(sess.writer.wait_closed() for sess in live),
                         return_exceptions=True)
    # Every connection has been closed above, so this only waits for their
    # handlers to notice; the timeout is a guard, not an expectation.
    try:
        await asyncio.wait_for(
            asyncio.gather(*(srv.wait_closed() for srv in servers)), 5)
    except asyncio.TimeoutError:
        log.warning("listeners did not close in time; leaving anyway")
    log.info("stopped")


if __name__ == "__main__":
    asyncio.run(main())
