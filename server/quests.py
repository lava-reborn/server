"""Quests: the table in data/quests.json, and the frames the client builds one from.

There is no dialogue tree in the client. Talking to an NPC opens
QuestInterface, a window listing what that NPC gives and takes, and a quest is
three things on the wire (lol/core/quests/QuestInspector.as):

  q_status      per type: may this player take or carry it now, and its name
  q_si_<kind>   per type, once: the static description
  q_di_<kind>   per instance: progress and the complete flag

kind travels in the frame name -- q_si_kill_mobs, q_si_bring_l_obj,
q_si_del_obj -- not in a field, and each kind has its own mission class on the
client (KillMobQuest, BringObjQuest, DeliverObjQuest) reading its own keys.
Every key has to be present in every frame. Quest.initGDSLStringData compares
start_desc == "" and otherwise applies Number() to it, so an absent key turns
into NaN, getString(NaN) stays null, and stringUpdate never completes: the
quest has no name and the window shows "Загружается описание..." for good.
The four texts therefore always travel as string ids, with EMPTY_STRING_ID
standing in for a description the quest does not have.

Strings ride as numbers the client resolves once, before login, against
texts.xml?all=1 (PROTOCOL.md 9); an id outside that preload costs the player
the login screen. Quest strings are numbered STRING_BASE + 4 * type + k, and
names.py folds them into the one table both processes serve.

What a row may ask for beyond the frames (the client shows none of it, so
it is the server's word alone, and the texts say it where the original
does):

  need_quest    a type, or a list of types, all handed in before this one is
                offered (the original's own key; q_si carries the first);
  need_any      a list of types, one of them handed in -- where two branches
                of a chain meet, as the valley's two starts do;
  until_done    stop offering and accepting this quest once the named quest is handed in;
  need_account_quest a type or list, all completed by the account; claims
                survive deletion of the character that earned the reward;
  excludes      a list of types: not offered to a character who has taken
                any of them or handed it in -- the other branch of a choice,
                as the valley's two tutorials are (the owner's «делай»,
                2026-09-26: one start, the starter gear once). The rows
                that exclude the same types are one branch (Quest.branch),
                and the branch a character handed a quest of in first
                stays open to him all the same: one that walked into both
                before the rule goes on with that one, not with neither. A
                quest already in the log stays his, and so does one that pays
                what a quest in the log asks for (Quest.feeds): a journal
                from before the rule is never stranded by it. Dropping a
                quest (q_ca) takes it back out of the reckoning;
  max_level     offered only while the best skill is at most this: the
                original's «недоступен после достижения третьего уровня
                любого навыка» is max_level 2;
  complete_skills
                base skill levels needed to hand in a talk, not to take it,
                e.g. {"shooting": 3}. Only del_obj with no item: the journal
                stays incomplete until the skills reach these levels. The
                requirement is appended after the original text is laid over;
  per_day       a repeatable quest handed in this many times since the
                day's reset is not offered again before the next one: the
                original's «данное задание можно выполнять не чаще 1 раза в
                сутки» is per_day 1 («На сегодня это всё. Приходи завтра.»).
                The day is the daily limit's (server.py DAILY_RESET_TIME),
                and the hand-in still counts against that limit too. The
                player is told: a start that does not say «в сутки» gets
                the original's note appended (_say_per_day), because the
                client prints «Задание является повторяемым» off the
                repeatable flag alone and the spent quest just leaves the
                giver's list, with no word why;
  cooldown      seconds: a repeatable quest handed in less than this long
                ago is not offered again yet -- the plant's lines, «Цикл
                закончен. Повторное использование возможно через 20 минут»
                (texts.xml 40304): 1200. Asked of the history like per_day
                (server.py Session.quest_available);
  start_obj     things put in the bag when the quest is taken -- a parcel,
                a bucket -- [{"obj": type, "num": pieces}]; taken back if the
                quest is dropped, and at the hand-in, wherever the character
                keeps them (START_OBJ_BACK_AT_HAND_IN); only things worth
                nothing away from the quest (START_OBJ_WORTHLESS_ONLY);
  lent          true on a row, or on one start_obj entry: what is handed over
                is lent, not given -- the Tir's training guns and rounds,
                the quarry's pick, «По завершению обучения заберу всё
                обратно» (59768). A lent thing may be worth something away
                from the quest (START_OBJ_WORTHLESS_ONLY does not ask it),
                because it never gets away: its frame carries the quest flag
                and no exchange (items.static_info), so no stall buys it and
                no barter, letter or lot takes it; it is not thrown on the
                ground and does not fall at a death, whatever the START_OBJ_*
                switches say; and the hand-in and the drop (q_ca) always take
                it back, from the bag, the hands, the body and the bank. A
                type a stall sells cannot be lent (check_items): the bought
                ones would be taken back with the lent;
  stay_in       a list of locations where what the quest lends stays: the
                quarry's pick in its five pits, a lesson's training gun in
                its range. Arriving anywhere else, whichever way -- the way
                out handed in, a death sent home, a login put back
                somewhere else -- takes it back as a drop would (server.py
                Session.keep_lent); the quest stays in the journal, to be
                finished on coming back or dropped. Only for a row that
                lends;
  rew_xp        experience into skills at the hand-in, {"medicine": 20}
                (SKILL_KEYS): the wiki's «+20 к Медицине»;
  rew_spec_xp   experience into specialisations at the hand-in,
                {"pistols": 20000} (SPEC_KEYS), the whole of it into the
                specialisation and none into its skill, premium share on
                top; a specialisation not learned by then takes nothing;
  requires_spec a key of SPEC_KEYS or a list of them: not offered, and not
                taken, unless every one of them is learned -- the
                original's «Требуется открытая специализация для зачисления
                опыта» (50441). A quest already in the log stays his;
  until_max     a lesson's (true): not offered, not taken and not handed in
                once all the experience it pays would go where there is no
                level left -- every skill of its rew_xp at
                progression.SKILL_XP_CAP, every specialisation of its
                rew_spec_xp at SPEC_MAX (Quest.maxed): its fee would buy
                nothing. A quest carried past that stays in the log, its
                hand-in refused with the reason in chat, and nothing paid;
  cost_afro, cost_gold
                a fee charged at the hand-in (gold in hundredths, as
                rew_gold): «с вашего счёта будет списано …». It is part of
                completeness: while the purse is short the journal is told
                the quest is not complete (the q_di_* complete flag, whatever
                the kills or the bag say), so the client shows the notfinish
                and no hand-in button, and nothing is taken; the moment the
                purse covers it the journal is told again (server.py
                Session.fee_gate, fee_recount). A kill quest pays it at the
                take instead (Quest.fee_at_take), is offered only to a purse
                that covers it, and gets it back when dropped: its journal
                cannot be told that a purse fell short after the last kill
                -- a q_di pushed with its kills unchanged makes the client
                print «Убит персонаж ... (undefined из undefined)» -- and
                the hand-in the client would still offer, refused, reads
                «дневной лимит» (QuestInspector.takeAck -> ErrorReport 44).
                A way whose move never comes gives its fee back (server.py
                Session.refund_fee);
  rew_random    [{"obj": type, "num": pieces, "w": weight}]: one entry drawn
                at the hand-in, by weight, and given beside rew_obj and
                rew_also (a lottery, «Любой предмет из вышеперечисленного
                списка в рандомном порядке»); announced by «Вы получили»
                like rew_also;
  holders       a site of data/holdings.json ("wh_sever"): the row is the
                holders' -- a warehouse box's «Патроны и афро владельцам
                склада» -- offered and handed in only to a member of the
                clan holding that site now, in it for a day at least, one
                character of an account a day (server/holdings.py
                box_refusal, asked by server.py Session.quest_available and
                cmd_q_co, a carried quest too);
  service       true: a repeatable row that is a service, not a task --
                cashing, lotteries, exams, assemblies, ammunition -- is
                neither counted nor refused by the daily limit (server.py
                DAILY_MAX) and takes no place in the server's own count of
                the journal (server.py QUEST_LOG_CAPACITY). A way (data/
                passages.json 'quest') is treated the same;
  rew_also      things given at the hand-in beside the one chosen from
                rew_obj, [{"obj": type, "num": pieces}]: the window
                shows one reward and the player gets more, the way
                the wiki's «Стреляем» reads -- «Вы получите: Наган» in the
                window, «Наган, 7.62х25 (OLD) КС 50 штук» in its reward
                list. The client has no field for them (QuestInterface
                draws rew_obj alone, and more than one icon there is a
                choice of one), so only «Вы получили: …» names them, which
                lists every thing that came into the bag between the q_co
                and its ack (QuestInspector.getRewardItem);
  own_texts     a list of the four texts' keys ("name", "start",
                "notfinish", "finish") the row keeps as written, where the
                original's own would otherwise be laid over it
                (_lay_original): a line of the original this server cannot
                stand behind -- 158's «у вас должен быть вид на жительство
                или гражданство», Мортимер's cashing (301-303) «Как для лица
                не имеющего гражданства или вида на жительство», a premium
                of the dead server's, the owner's cut of (P) of 2026-09-30
                -- is taken out of the row and stays out. The row's own text
                is still cleaned as the original's would be (orig_texts.text).

A slot of objs may carry "drop": a chance. Its mobs then drop the thing,
the way a «Квестовый» row of data/loot_manual.json does (mobs.QUEST_TIER):
only for somebody who brought the creature down with a quest open that asks
for the thing and holds fewer than it asks (wanted_things), never for
anybody else (quest_drops). A slot with a drop may also carry "one_of": a
group's name. The things of one group come off a corpse one at most: the
group is rolled once, at the highest chance of its wanted things, and one of
those drawn (drop_group, mobs.quest_roll) -- so what falls does not grow
with the number of such rows a player holds open.

A way (data/passages.json 'quest') is handed in as any quest is -- complete
or refused, what it asks for taken, what was handed over taken back, the fee
charged, the reward paid, the history written, so that per_day counts it and
need_quest opens after it -- and only then does it move the player (server.py
Session.cmd_q_co, hand_in_way).

Every thing a row names -- rew_obj, rew_also, rew_random, start_obj, obj,
objs -- has to be a thing the game has, or the hand-in that makes it fails
half-way: written into the history, nothing paid, no ack. load() cannot ask that
(items imports sets, which imports this module, so items is not there yet
when the table is read), and the server asks check_items before its first
socket instead.
"""
import json
import os
import random
import re

import progression                 # no imports of its own; safe at load

KILL_MOBS, BRING_L_OBJ, DEL_OBJ = "kill_mobs", "bring_l_obj", "del_obj"
KINDS = (KILL_MOBS, BRING_L_OBJ, DEL_OBJ)

# The lab's original experiment texts (49833..49850) name seven G pouches,
# MOD A1, five equipment parts and a researcher kit. The personal daily part
# and one server-wide completion per warehouse cycle are the owner's rules.
LABORANT_NPC, LABORANT_LOC = 1407, 128
LABORANT_DETAIL = 18300
LABORANT_SPOT = "quest:1407:experiment"
LABORANT_MOD = 3726
LABORANT_PART = 3741
LABORANT_RECIPES = {
    18301: (3604, 3740), 18302: (3603, 3739), 18303: (3601, 3737),
    18304: (5614, 5615), 18305: (3600, 3736), 18306: (3599, 3735),
    18307: (3602, 3738),
}
LABORANT_MOD_UPGRADES = {18308: 3722, 18309: 3723, 18310: 3724, 18311: 3725}
LABORANT_QUESTS = frozenset((LABORANT_DETAIL, *LABORANT_RECIPES, *LABORANT_MOD_UPGRADES))


def laborant_cycle(now=None):
    """The lab and its personal part share the warehouse's 20:00 Moscow cycle."""
    import holdings
    return int(holdings.warehouse_reset_at(now))


def laborant_available(store, day, now=None):
    """The lab needs a live warehouse capture and an unused cycle's experiment.

    Reuse the ownership gate's expiry check, including an offline reset or
    a newly built room before the warehouse cleanup timer has run.
    """
    import holdings
    site = holdings.site_at(LABORANT_LOC)
    if site is None or holdings.holder(store, site, now) is None:
        return False
    claimed = store.boss_kills([LABORANT_SPOT]).get(LABORANT_SPOT)
    return claimed is None or claimed < day


def laborant_wear(quest, inv):
    """Final experiments create a factory-new pouch; A0 exchanges keep wear.

    The final recipe spends a kit and five personal daily parts and uses
    the shared daily experiment. Exchanging A0 for ordinary A1 is not that
    experiment and must not repair its oldest unlocked bag ingredient.
    """
    recipe = LABORANT_RECIPES.get(quest.type)
    upgrade = LABORANT_MOD_UPGRADES.get(quest.type)
    if recipe is None and upgrade is None:
        return None
    import items
    if recipe is not None:
        factory = items.params_of(recipe[1])["max_break_abs"]
        return factory, factory, factory
    import inventory
    import setcraft
    new_abs = items.params_of(LABORANT_MOD)["max_break_abs"]
    row = next(r for r in inv.rows() if r["type_id"] == upgrade
               and r["slot"] == inventory.BAG and r["uniq"] not in inv.locked)
    old_abs = items.params_of(upgrade)["max_break_abs"]
    brk, top = setcraft.worn_as((row["brk"], row["max_break_cur"], old_abs), new_abs)
    return brk, top, new_abs

# String id layout (recon/analysis/quests.md 4.4): 2 000 000 + 4 * type + k.
STRING_BASE = 2_000_000
STRINGS_PER_QUEST = 4
NAME, START, NOTFINISH, FINISH = range(STRINGS_PER_QUEST)
# The row's keys of the four, in the same order (own_texts, _lay_original).
TEXT_KEYS = ("name", "start", "notfinish", "finish")
# The one shared empty string, for a description a quest does not have.
EMPTY_STRING_ID = 5_000_000

# BringObjQuest.num: obj_1..obj_6, obj_num_1..6 and mobs_1..6 are read
# whether or not a slot is used, so all six are always sent.
BRING_SLOTS = 6

# The skills rew_xp may name. The fifth, production, is hidden on the card
# (its specialisations have no slide in the teacher's window), so a quest
# does not train it.
SKILL_KEYS = {"melee": progression.MELEE, "shooting": progression.SHOOTING,
              "medicine": progression.MEDICINE, "industry": progression.INDUSTRY}

# The specialisations rew_spec_xp and requires_spec may name, by their index
# on the card (PersAttributes.specMatrix; recon/analysis/progression.md 1.3):
# the twelve a teacher offers (progression.LEARNABLE). The production three
# are hidden, as their skill is.
SPEC_KEYS = {"unarmed": 0, "blades": 1, "pistols": 2, "shotguns": 3,
             "assault": 4, "rifles": 5, "machineguns": 6, "smg": 7,
             "surgery": 8, "first_aid": 9, "mining": 10, "recycling": 11}

# What rew_random draws with. Its own generator, seeded like the others by
# LAVA_SEED, so a suite gets the same prize twice.
RNG = (random.Random(int(os.environ["LAVA_SEED"])) if os.environ.get("LAVA_SEED")
       else random.Random())

# Whether what a quest puts in the bag at the take (start_obj) stays on the
# body at a death, the way a quest's own thing does (combat.drops_on_death).
# The owner's decision (2026-09-26), for this reason: a parcel fallen into a
# bag on the ground leaves a delivery that can never be handed in -- found
# only while the bag holds it -- and the one way on is to drop the quest and
# take it again. False lets it fall like any loot -- and into anybody's
# hands, the loop START_OBJ_NOT_ON_GROUND closes for a thing thrown down.
START_OBJ_KEPT_ON_DEATH = True

# Whether a thing one quest pays as its reward and another quest asks to be
# brought -- the cow's milk for Салех («Подоить корову» for «Друзья»), the
# box's tools for Ибрахим («Забрать инструменты» for «Друзья I») -- stays on
# the body at a death too, when it is worth nothing away from them (no
# price, no exchange: items.params_of). The same reason as a parcel's, and
# a harder one: the quest that pays it is a one-off, as the original's was
# («не повторяемым»), so a thing fallen into a bag on the ground is a chain
# that can never be walked on. False lets it fall like any loot. The
# owner's to change; DESIGNED on the owner's parcel rule (2026-09-26).
STEP_REWARD_KEPT_ON_DEATH = True

# Whether the hand-in takes back, besides what the quest asks for (wants),
# the rest of what its giver handed over at the take -- the bucket beside
# the parcel -- as much of it as the character still has, the way dropping
# the quest does (Quest.returns, Inventory.reclaim_pieces). The owner's
# decision (2026-09-26): what a quest hands over it «takes back at hand-in
# (or on cancel)». False leaves the rest with the player, and then a
# repeatable quest hands another one over at every take.
START_OBJ_BACK_AT_HAND_IN = True

# Whether a quest may hand over at the take only a thing worth nothing away
# from it: no stall pays for it (cost 0, or the quest flag -- Inventory.sell
# refuses those), it changes hands neither by barter, nor at the auction,
# nor by post (no exchang, or the quest flag -- barter.tradable, auction,
# mail.postable; the ground is START_OBJ_NOT_ON_GROUND's), and it is not used
# up by its use (not a medicine or a booster, not rounds: items.HEAL, AMMO).
# What left the character altogether -- sold, traded, eaten, fired, thrown
# away -- is not there to take back when the quest is dropped, so a thing
# that sold would be money made by taking the quest, selling it, dropping
# the quest and taking it again, as often as one likes, and a medicine a
# free one each time. The valley's parcels (3481 and the rest) are all
# worth nothing. Asked by check_items; a table that breaks it does not start
# the server. False lets a row hand over anything, and those loops with it.
# A thing lent (the docstring's lent) is not asked: it never gets away.
START_OBJ_WORTHLESS_ONLY = True

# Whether a thing a quest hands over at the take (start_obj) stays with the
# character it was handed to: it is not thrown on the ground (a loot bag's
# ss_upd 2, combat.Fighter.ss_upd -- the equipment window's «Выкинуть
# предмет?», PersEquip.dropItem), where whoever stands by picks it up. Worth
# nothing is not enough when another quest asks for the same thing:
# «Новые вопросы» (41) hands over Записи 234, the very notes «Последний удар»
# (40) asks to be taken from Ян Дуглас, and what went down is not there for
# the drop of 41 to take back (Inventory.reclaim_pieces), so taking 41 again
# handed over a new set -- a friend's 40 for every set thrown down, 500 afro
# and a body armour each, and no boss (and the antelope's meat of «Любимая
# антилопа (часть 2)», 61, is what «Еда», 62, asks for). The post is closed
# to it by the client's own rule (mail.postable: no exchang, or the quest
# flag), barter and the auction by theirs, a death keeps it on the body
# (START_OBJ_KEPT_ON_DEATH), and the bank is the character's own; the trash
# can still takes it, gone for everybody. Refused, the client puts it back
# in the bag (Loot.transferAck). DESIGNED (2026-09-26). False lets it go
# down like any thing, and that loop with it.
START_OBJ_NOT_ON_GROUND = True

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "data", "quests.json")


def quests_path():
    """data/quests.json, or the file LAVA_QUESTS names. The variable is for a
    suite that needs quests the world does not have yet -- a parcel, a chain,
    a cap -- on NPCs that stand where it plays (test_quest_mechanics); like
    LAVA_PASSAGES it replaces the table rather than adding to it."""
    return os.environ.get("LAVA_QUESTS") or PATH


def recover_cinema(store, char_id, at_loc=None):
    """Repair lost, worthless intermediates without reopening a paid reward.

    Called before the selected character's journal/inventory is sent. All
    slots count, including the bank; history and existing items are retained.
    The character lock also serializes this with quest hand-ins on Postgres.
    """
    import inventory
    import storage
    with storage.atomic(store.db):
        if not store.lock_quest_character(char_id):
            return []
        state = {r['type'] for r in store.db.execute(
            'SELECT type FROM char_quests_done WHERE char_id=? AND type BETWEEN 208 AND 218',
            (char_id,)).fetchall()}
        active = [r for r in store.quests(char_id) if 208 <= r['type'] <= 218]
        if not state and not active:
            return []
        for row in active:
            if row['type'] in state:
                store.drop_quest(row['q_id'], char_id)
        if state & {215, 218}:
            return []  # A used, sold or lost final syringe is never replaced.
        chosen = store.first_done(char_id, (212, 213))
        if chosen is None:
            branches = [r for r in active if r['type'] in (212, 213)]
            if branches:
                chosen = min(branches, key=lambda r: (r['taken_at'], r['q_id']))['type']
        other = {212: {213, 216, 217, 218}, 213: {212, 214, 215}}.get(chosen, set())
        for row in active:
            if row['type'] in other:
                store.drop_quest(row['q_id'], char_id)
        carried = {r['type'] for r in store.quests(char_id)}
        owned = {r['type_id'] for r in store.items_of(char_id)}
        restored = []
        steps = [(211, (212, 213), 3957), (212, (214,), 3958), (213, (216,), 3959)]
        if at_loc is None:
            at_loc = store.character(char_id)['loc']
        if at_loc != 688:
            # A death may send the player home before all four ghosts died.
            # The existing quest passage must remain usable on that branch.
            steps.append((216, (217,), 3959))
        for producer, consumers, item in steps:
            if not (producer in state or carried.intersection(consumers)) or state.intersection(consumers):
                continue
            if item in owned or set(consumers) <= other:
                continue
            fields = inventory.new_fields(item)
            root = fields.pop('root')
            store.create_item(char_id, item, root, **fields)
            restored.append(item)
            owned.add(item)
        return restored


def recover_water_stone(store, char_id):
    """Replace a lost one-off intermediate, never a finished quest's reward.

    The producer's persisted completion is required; the consumer's completion
    closes recovery forever. All owned slots count, including bank/equipment.
    Character locking serializes recovery and the ordinary transactional hand-in.
    """
    import inventory
    import storage
    with storage.atomic(store.db):
        if not store.lock_quest_character(char_id):
            return []
        if (not store.quest_done(char_id, 573) or store.quest_done(char_id, 574)
                or any(r['type_id'] == 5736 for r in store.items_of(char_id))):
            return []
        fields = inventory.new_fields(5736)
        root = fields.pop('root')
        store.create_item(char_id, 5736, root, **fields)
        return [5736]



# One-off intermediate rights; a completed consumer closes recovery forever.
BERT_CERTIFICATE = 3742
BERT_EXCHANGE_SPECS = {4: 2, 366: 4, 1829: 3, 1895: 6, 1971: 5, 2128: 7}
BERT_EXCHANGES = frozenset(BERT_EXCHANGE_SPECS)
MANUAL_EXAMS = range(379, 401)
RECOVERABLE_STEPS = (
    (889, (893,), 4197), (890, (894,), 4198),
    (891, (895,), 4199), (892, (896,), 4200),
    (897, (898,), 4210), (898, (899,), 4211),
    (18404, (18405,), 2186), (357, BERT_EXCHANGES, BERT_CERTIFICATE),
    (455, (457,), 3765), (460, (461,), 3766),
)
RECOVERABLE_CONSUMERS = frozenset(c for _p, cs, _t in RECOVERABLE_STEPS for c in cs)
RECOVERABLE_TYPES = frozenset(t for _p, _cs, t in RECOVERABLE_STEPS)
# These retained instances already prove old progress in recover_cinema()
# and accounts.preserve_maghrib_festival(). Quest 58 also predates the
# Schulz introduction (68): retain those already issued boss quests.
# Fresh offers still need history.
LEGACY_ACTIVE_PREREQUISITES = frozenset((58, 212, 213, 214, 216, 217, 224))
BOER_ROUTES = {4193 + i: (889 + i, 893 + i) for i in range(4)}
BOER_RECOVERY_SERVICES = {18430 + i: 4193 + i for i in range(4)}


def recovery_owned_counts(store, char_id, types):
    """Count pieces in every owned slot and legacy mail/auction escrow.

    One SQL snapshot sees an item on either side of an atomic escrow move,
    never between the two representations. Barter offers stay in items.
    Count both sides of old mail conservatively, including hidden outboxes;
    an existing parcel is not lost property. Nothing is removed or returned.
    Unknown/malformed escrow data blocks recovery rather than becoming zero.
    """
    import logging
    types = tuple(sorted({int(t) for t in types}))
    counts = dict.fromkeys(types, 0)
    if not types:
        return counts
    marks = ','.join('?' for _t in types)
    rows = store.db.execute(
        "SELECT 'item' AS source, uniq AS source_id, type_id AS item_type,"
        " count AS pieces, '' AS payload FROM items"
        " WHERE char_id=? AND type_id IN (" + marks + ")"
        " UNION ALL SELECT 'mail', id, 0, 0, items_json FROM mail"
        " WHERE (to_char=? OR from_char=?) AND items_json <> '[]'"
        " UNION ALL SELECT 'lot', id, type_id, 0, item_json FROM auction_lots"
        " WHERE seller=? AND type_id IN (" + marks + ")",
        (char_id, *types, char_id, char_id, char_id, *types)).fetchall()
    for row in rows:
        try:
            if row['source'] == 'item':
                snapshots = [dict(type_id=row['item_type'], count=row['pieces'])]
            else:
                payload = json.loads(row['payload'])
                if row['source'] == 'mail':
                    if not isinstance(payload, list):
                        raise ValueError('mail attachments are not a list')
                    snapshots = payload
                else:
                    if (not isinstance(payload, dict)
                            or payload.get('type_id') != row['item_type']):
                        raise ValueError('lot snapshot differs from its type')
                    snapshots = [payload]
            for snap in snapshots:
                if not isinstance(snap, dict) or type(snap.get('type_id')) is not int:
                    raise ValueError('invalid attachment identity')
                item_type = snap['type_id']
                if item_type not in counts:
                    continue
                count = snap.get('count', 1)
                if type(count) is not int or count < 1:
                    raise ValueError('invalid attachment count')
                counts[item_type] += count
        except (TypeError, ValueError):
            logging.getLogger('lava').warning(
                'quest recovery refused for character %s: malformed %s #%s',
                char_id, row['source'], row['source_id'])
            return None
    return counts


def recover_lost_intermediates(store, char_id, consumer=None):
    """Restore only a proven unfinished intermediate, under the quest lock.

    No history reset, final reward or new right is written. All existing
    slots/parcels/lots count; a restart or another request sees the new item.
    """
    import inventory
    import storage
    steps = [s for s in RECOVERABLE_STEPS if consumer is None or consumer in s[1]]
    if not steps:
        return []
    with storage.atomic(store.db):
        if not store.lock_quest_character(char_id):
            return []
        relevant = sorted({q for p, cs, _t in steps for q in (p, *cs)})
        done = {r['type'] for r in store.db.execute(
            'SELECT type FROM char_quests_done WHERE char_id=? AND type IN ('
            + ','.join('?' for _q in relevant) + ')', (char_id, *relevant)).fetchall()}
        eligible = [(p, cs, t) for p, cs, t in steps
                    if p in done and not done.intersection(cs)
                    and not (t in (2186, BERT_CERTIFICATE) and
                             store.account_quest_claimed(char_id, cs))]
        owned = recovery_owned_counts(store, char_id, [t for _p, _cs, t in eligible])
        if owned is None:
            return []
        restored = []
        for _producer, _consumers, item_type in eligible:
            if owned[item_type]:
                continue
            fields = inventory.new_fields(item_type)
            root = fields.pop('root')
            store.create_item(char_id, item_type, root, **fields)
            owned[item_type] += 1
            restored.append(item_type)
        return restored


def boer_route_open(store, char_id, letter):
    """Neither the rock nor Tom's final payout may have closed this route."""
    return letter in boer_open_letters(store, char_id)


def boer_open_letters(store, char_id):
    done = {r['type'] for r in store.db.execute(
        'SELECT DISTINCT type FROM char_quests_done WHERE char_id=? AND type BETWEEN 889 AND 896',
        (char_id,)).fetchall()}
    return {t for t, route in BOER_ROUTES.items() if not done.intersection(route)}


def boer_letter_refusal(store, char_id, letter):
    """Fresh route/ownership checks; never spend fragments for a duplicate."""
    available = boer_open_letters(store, char_id)
    if not available:
        return 'Все четыре архива уже найдены. Повторная сборка не нужна; задание можно отменить. Части сохранены.'
    owned = recovery_owned_counts(store, char_id, BOER_ROUTES)
    if owned is None:
        return 'Не удалось проверить письма в почте или на аукционе. Части сохранены.'
    if all(owned[t] for t in available):
        return ('Письма ко всем оставшимся оазисам уже у вас. Используйте их; '
                'повторная сборка не нужна. Части сохранены.')
    if letter not in available:
        return 'Этот архив уже найден. Выберите письмо к другому оазису. Части сохранены.'
    if owned[letter]:
        return ('Письмо к этому оазису уже есть в рюкзаке, банке, почте или на аукционе. '
                'Используйте его или выберите другое письмо. Части сохранены.')
    return None


def boer_letters_available(store, char_id):
    """Only unfinished routes without a whole letter need another assembly."""
    open_routes = boer_open_letters(store, char_id)
    if not open_routes:
        return False
    owned = recovery_owned_counts(store, char_id, BOER_ROUTES)
    return owned is not None and any(not owned[t] for t in open_routes)


def boer_recovery_plan(store, char_id, service, bag_pieces):
    """(one new letter, obsolete bag letter to exchange or 0), or None.

    P is the first hand-in (once) plus all repeat hand-ins; C is the number
    of distinct closed archive routes, including old final receipts. Whole
    letters in every owned store are O. A free replacement requires P-C-O>0.
    An obsolete letter can instead be exchanged only while an unused right
    remains beyond ALL existing letters to open routes; a foreign/extra copy
    never creates that right. Proven earned duplicates can be redistributed
    one for one while retaining another copy of their unfinished route.
    This is the legacy compensation rule,
    not a claim that the old chosen reward survived in quest history.
    The hand-in must call this again while holding the character lock.
    """
    letter = BOER_RECOVERY_SERVICES.get(service)
    if letter is None:
        return None
    history = [r['type'] for r in store.db.execute(
        'SELECT type FROM char_quests_done WHERE char_id=? AND type BETWEEN 887 AND 896',
        (char_id,)).fetchall()]
    done = set(history)
    if 887 not in done:
        return None
    closed = {t for t, route in BOER_ROUTES.items() if done.intersection(route)}
    if letter in closed:
        return None
    owned = recovery_owned_counts(store, char_id, BOER_ROUTES)
    if owned is None or owned[letter]:
        return None
    produced = 1 + history.count(888)  # 887 is one-off, even in old duplicate history.
    unused = produced - len(closed)
    useful = sum(n for t, n in owned.items() if t not in closed)
    if unused < useful:
        return None
    # Redistribute an earned duplicate before issuing another free copy.
    # The number of letters stays constant and never exceeds proven rights.
    duplicate = next((t for t in sorted(owned)
                      if t not in closed and owned[t] > 1 and bag_pieces.get(t, 0) > 0), None)
    if duplicate is not None:
        return letter, duplicate
    if unused == useful:
        return None
    if unused > sum(owned.values()):
        return letter, 0
    obsolete = next((t for t in sorted(closed) if bag_pieces.get(t, 0) > 0), None)
    return (letter, obsolete) if obsolete is not None else None


def companion_paths(path):
    """The tables that come with data/quests.json: every data/questgen_*.json
    beside it, in name order, each {"quests": [...]} like the main one (not
    quests_*: data/quests_wiki.json is the wiki's raw material). They
    hold the rows a builder writes by the hundred (a recipe family, a
    region's generated work), so that the hand-written table stays readable
    and two builders never edit one file. Only the real table has them: a
    table LAVA_QUESTS names, or any other path, stands alone."""
    if os.path.abspath(path) != os.path.abspath(PATH):
        return []
    here = os.path.dirname(PATH)
    return [os.path.join(here, f) for f in sorted(os.listdir(here))
            if f.startswith("questgen_") and f.endswith(".json")]


def table_rows(path=None):
    """Every row of the table and its companions, in file order."""
    path = path or quests_path()
    rows = []
    for p in [path] + companion_paths(path):
        with open(p, encoding="utf-8") as fh:
            rows += json.load(fh)["quests"]
    return rows


def _types(v):
    """A type or a list of types, as a list."""
    if v in (None, "", 0):
        return []
    if isinstance(v, (list, tuple)):
        return [int(x) for x in v if int(x)]
    return [int(v)]


class Quest:
    """One row of the table, and the frames it produces."""

    def __init__(self, row):
        self.type = int(row["type"])
        self.kind = row["kind"]
        if self.kind not in KINDS:
            raise ValueError("quest %d: unknown kind %r" % (self.type, self.kind))
        # Exactly four texts, in string-id order.
        self.texts = (row["name"], row.get("start", ""),
                      row.get("notfinish", ""), row.get("finish", ""))
        # The texts the original's are not laid over (the docstring's
        # own_texts, _lay_original).
        self.own_texts = frozenset(row.get("own_texts") or ())
        unknown = sorted(self.own_texts - set(TEXT_KEYS))
        if unknown:
            raise ValueError("quest %d: own_texts names no text %s" % (self.type, unknown))
        self.give = [int(x) for x in row.get("give", [])]
        self.take = [int(x) for x in row.get("take", [])]
        self.rew_afro = int(row.get("rew_afro", 0))
        self.rew_gold = int(row.get("rew_gold", 0))
        self.rew_obj = [int(x) for x in row.get("rew_obj", [])]
        self.num_rew_obj = [int(x) for x in row.get("num_rew_obj", [])]
        if len(self.num_rew_obj) != len(self.rew_obj):
            self.num_rew_obj = [1] * len(self.rew_obj)
        # Beside the one chosen, never instead of it (the docstring).
        self.rew_also = [(int(o["obj"]), int(o.get("num", 1)))
                         for o in row.get("rew_also", [])]
        if any(n < 1 for _obj, n in self.rew_also):
            raise ValueError("quest %d: rew_also pieces must be positive" % self.type)
        self.repeatable = 1 if row.get("repeatable") else 0
        self.level = int(row.get("level", 0))
        if self.type in (9, 10):
            self.repeatable = 0
        if self.type in BERT_EXCHANGES:
            self.repeatable = 0
            self.level = max(self.level, progression.SPEC_MIN_SKILL[
                BERT_EXCHANGE_SPECS[self.type]])
        self.q_type = int(row.get("q_type", 0))
        self.party_size = int(row.get("party_size", 0))
        # geoIDs for the map markers; 0 and -1 are the client's "none".
        self.loc = int(row.get("loc", 0))
        self.finish_loc = int(row.get("finish_loc", -1))
        self.rew_loc = int(row.get("rew_loc", 0))
        # Chains (the module's docstring): every type of need_all handed in,
        # and one of need_any. q_si's need_quest is the first of need_all;
        # the client keeps it and shows it nowhere.
        self.need_all = _types(row.get("need_quest"))
        self.need_any = _types(row.get("need_any"))
        self.until_done = _types(row.get("until_done"))
        self.need_account = _types(row.get("need_account_quest"))
        self.need_quest = self.need_all[0] if self.need_all else 0
        if self.type in self.need_all + self.need_any + self.need_account:
            raise ValueError("quest %d needs itself" % self.type)
        # The other branch (the docstring); asked of the log and the history.
        self.excludes = _types(row.get("excludes"))
        if self.type in self.excludes:
            raise ValueError("quest %d excludes itself" % self.type)
        # Its own branch, the rows that exclude the same; load fills it in.
        self.branch = [self.type]
        cap = row.get("max_level")
        self.max_level = None if cap is None else int(cap)
        # Hand-ins a day (the docstring); 0 is no such limit. Only a
        # repeatable quest has a second day: a one-off is gone once done.
        self.per_day = int(row.get("per_day", 0))
        if self.per_day < 0 or (self.per_day and not self.repeatable):
            raise ValueError("quest %d: per_day is for a repeatable quest, at least 1"
                             % self.type)
        # Seconds before it is offered again (the docstring's cooldown).
        self.cooldown = int(row.get("cooldown", 0))
        if self.cooldown < 0 or (self.cooldown and not self.repeatable):
            raise ValueError("quest %d: cooldown is for a repeatable quest, in seconds"
                             % self.type)
        self.start_obj = [(int(o["obj"]), int(o.get("num", 1)))
                          for o in row.get("start_obj", [])]
        if any(n < 1 for _obj, n in self.start_obj):
            raise ValueError("quest %d: start_obj pieces must be positive" % self.type)
        # Lent, not given (the docstring): the whole row's hand-over, or one
        # entry's.
        self.lent = frozenset(int(o["obj"]) for o in row.get("start_obj", [])
                              if row.get("lent") or o.get("lent"))
        # Where the lent things stay (the docstring's stay_in).
        self.stay_in = frozenset(_types(row.get("stay_in")))
        if self.stay_in and not self.lent:
            raise ValueError("quest %d: stay_in keeps what is lent, and it lends nothing"
                             % self.type)
        xp = row.get("rew_xp", {}) or {}
        unknown = sorted(set(xp) - set(SKILL_KEYS))
        if unknown:
            raise ValueError("quest %d: rew_xp names no skill %s" % (self.type, unknown))
        self.rew_xp = [(SKILL_KEYS[k], int(v)) for k, v in xp.items() if int(v) > 0]
        spec_xp = row.get("rew_spec_xp", {}) or {}
        needs = row.get("requires_spec") or []
        needs = [needs] if isinstance(needs, str) else list(needs)
        unknown = sorted((set(spec_xp) | set(needs)) - set(SPEC_KEYS))
        if unknown:
            raise ValueError("quest %d: rew_spec_xp/requires_spec name no specialisation %s"
                             % (self.type, unknown))
        self.rew_spec_xp = [(SPEC_KEYS[k], int(v)) for k, v in spec_xp.items() if int(v) > 0]
        self.requires_spec = [SPEC_KEYS[k] for k in needs]
        if self.type in MANUAL_EXAMS:
            # Show the same skill threshold the trainer uses, including for old saves.
            self.level = progression.SPEC_MIN_SKILL[self.requires_spec[0]]
        # A lesson stops at the top (the docstring's until_max).
        self.until_max = bool(row.get("until_max"))
        if self.until_max and not (self.rew_xp or self.rew_spec_xp):
            raise ValueError("quest %d: until_max, and it pays no experience" % self.type)
        # The fee, charged at the hand-in and part of completeness (the
        # docstring); gold in hundredths, as rew_gold.
        self.cost_afro = int(row.get("cost_afro", 0))
        self.cost_gold = int(row.get("cost_gold", 0))
        if self.cost_afro < 0 or self.cost_gold < 0:
            raise ValueError("quest %d: a fee cannot be negative" % self.type)
        self.rew_random = [(int(o["obj"]), int(o.get("num", 1)), int(o.get("w", 1)))
                           for o in row.get("rew_random", [])]
        if any(n < 1 or w < 1 for _obj, n, w in self.rew_random):
            raise ValueError("quest %d: rew_random pieces and weights must be positive"
                             % self.type)
        self.service = bool(row.get("service"))
        # The site whose holders alone take it (the docstring's holders);
        # holdings.check asks that the site is there and its box gives it.
        holders = row.get("holders")
        if holders is not None and (not isinstance(holders, str) or not holders.strip()):
            raise ValueError("quest %d: holders names a site of data/holdings.json" % self.type)
        self.holders = holders.strip() if holders else None
        # kind-specific goals
        self.mobs_kill = [int(x) for x in row.get("mobs_kill", [])]
        self.num_kill = [int(x) for x in row.get("num_kill", [])]
        if len(self.num_kill) != len(self.mobs_kill):
            raise ValueError("quest %d: num_kill must match mobs_kill" % self.type)
        # Other creature types a kill of which counts for a slot: type -> the
        # slot's type in mobs_kill. The client shows the slot's own creature
        # and its count; a kin of it under another type id (the mine's [9]
        # miners beside the [8] the raid names) moves the same count.
        self.kill_also = {int(k): int(v) for k, v in row.get("kill_also", {}).items()}
        if any(v not in self.mobs_kill for v in self.kill_also.values()):
            raise ValueError("quest %d: kill_also must count for a slot of mobs_kill"
                             % self.type)
        objs = row.get("objs", [])
        if len(objs) > BRING_SLOTS:
            raise ValueError("quest %d: at most %d objects" % (self.type, BRING_SLOTS))
        self.objs = [(int(o["obj"]), int(o.get("num", 1)),
                      [int(m) for m in o.get("mobs", [])]) for o in objs]
        # A slot's own drop (the docstring): (mob, thing, chance), and the
        # group it falls one of (thing -> "one_of").
        self.drops = []
        self.drop_groups = {}
        for o in objs:
            if o.get("drop") is None:
                continue
            chance = float(o["drop"])
            if not 0 < chance <= 1 or not o.get("mobs"):
                raise ValueError("quest %d: a slot's drop is a chance in (0, 1] and needs"
                                 " its mobs" % self.type)
            self.drops += [(int(m), int(o["obj"]), chance) for m in o["mobs"]]
            if o.get("one_of"):
                self.drop_groups[int(o["obj"])] = str(o["one_of"])
        self.obj = int(row.get("obj", 0))
        goals = row.get("complete_skills") or {}
        if set(goals) - set(SKILL_KEYS):
            raise ValueError("quest %d: complete_skills names an unknown skill" % self.type)
        self.complete_skills = [(SKILL_KEYS[k], int(v)) for k, v in goals.items()]
        if self.complete_skills and (self.kind != DEL_OBJ or self.obj
                                     or any(not 1 <= v <= progression.SKILL_MAX
                                            for _, v in self.complete_skills)):
            raise ValueError("quest %d: complete_skills needs a talk and levels 1..20"
                             % self.type)

    @property
    def name(self):
        return self.texts[NAME]

    @property
    def has_fee(self):
        return bool(self.cost_afro or self.cost_gold)

    @property
    def account_once_group(self):
        if self.type in (19511, 19538, 19539, 19540) or 19564 <= self.type <= 19569:
            return (self.type,)
        if self.type in BERT_EXCHANGES:
            return BERT_EXCHANGES
        if self.type == BAR_VOUCHER_ISSUE:
            return (BAR_VOUCHER_ISSUE, BAR_VOUCHER_PAYOUT)
        if self.type == BAR_VOUCHER_PAYOUT:
            return (BAR_VOUCHER_PAYOUT,)
        return (self.type,) if self.type in (9, 10) else ()

    @property
    def account_daily_gold(self):
        """Daily G rewards share one hand-in across an account's characters."""
        return bool(self.repeatable and self.per_day and self.rew_gold > 0)

    @property
    def account_equipment_rewards(self):
        """Reserved quest 269's equipment stays once per account.

        Other story prizes are per character; repeatable production,
        exchanges and event rewards keep their own rules. Consumables and
        other prizes in the same quest are unchanged.
        """
        if self.repeatable or self.type != 269:
            return frozenset()
        import items
        candidates = set(self.rew_obj) | {t for t, _n in self.rew_also} | {
            t for t, _n, _w in self.rew_random}
        return frozenset(t for t in candidates
                         if items.root_of(t) in (items.FIRE_ARM, items.COLD_ARM, items.WEAR)
                         and (items.premium(t) or items.gold_item_fields(t, items.params_of(t))))

    @property
    def fee_at_take(self):
        """Whether the fee is paid when the quest is taken, not at the
        hand-in: a kill quest's (the docstring's cost_afro)."""
        return self.has_fee and self.kind == KILL_MOBS

    @property
    def pays(self):
        """Whether the hand-in pays anything: money, a thing, experience."""
        return bool(self.rew_afro or self.rew_gold or self.rew_obj or self.rew_also
                    or self.rew_random or self.rew_xp or self.rew_spec_xp)

    def affordable(self, afro, gold):
        """Whether a purse of afro and gold (hundredths) covers the fee."""
        return afro >= self.cost_afro and gold >= self.cost_gold

    def draw(self, rng=None):
        """(type, pieces) of rew_random drawn by weight, or None."""
        if not self.rew_random:
            return None
        obj, num, _w = (rng or RNG).choices(
            self.rew_random, weights=[w for _o, _n, w in self.rew_random])[0]
        return obj, num

    @property
    def counts_bag(self):
        """Whether the bag decides the progress: a quest that asks for
        things, and a delivery of a real thing (obj), which is "found" --
        DeliverObjQuest's flag, the journal's «найден, но не доставлен» --
        while the bag holds one. A delivery with no thing is a message."""
        return self.kind == BRING_L_OBJ or (self.kind == DEL_OBJ and self.obj != 0)

    def wants(self):
        """(type, pieces) the hand-in takes out of the bag: each slot of a
        quest that asks for things, the one thing a delivery carries."""
        if self.kind == BRING_L_OBJ:
            return [(obj, num) for obj, num, _mobs in self.objs]
        if self.kind == DEL_OBJ and self.obj:
            return [(self.obj, 1)]
        return []

    def missing(self, have):
        for obj, num in self.wants():
            remaining = num - int(have.get(obj, 0))
            if remaining > 0:
                yield obj, remaining

    def returns(self):
        """(type, pieces) the hand-in takes back besides wants(): what the
        giver handed over at the take (start_obj) and the quest does not ask
        for -- the buckets beside the parcel -- taken as a dropped quest
        takes it, as much as is left (Inventory.reclaim_pieces). With
        START_OBJ_BACK_AT_HAND_IN off, only what was lent (lent)."""
        asked = {}
        for obj, num in self.wants():
            asked[obj] = asked.get(obj, 0) + num
        out = []
        for obj, num in self.start_obj:
            covered = min(num, asked.get(obj, 0))
            asked[obj] = asked.get(obj, 0) - covered
            if num > covered and (START_OBJ_BACK_AT_HAND_IN or obj in self.lent):
                out.append((obj, num - covered))
        return out

    def things(self):
        """(field, type) of every thing the row names: what it pays, hands
        over, carries and asks to be brought (check_items)."""
        return [("rew_obj", t) for t in self.rew_obj] + \
            [("rew_also", t) for t, _n in self.rew_also] + \
            [("rew_random", t) for t, _n, _w in self.rew_random] + \
            [("start_obj", t) for t, _n in self.start_obj] + \
            ([("obj", self.obj)] if self.obj else []) + \
            [("objs", t) for t, _n, _mobs in self.objs]

    def prerequisites_met(self, done, *, carried=False):
        """Declared history gates, also checked for saved active instances."""
        if any(done(t) for t in self.until_done):
            return False
        if carried and self.type in LEGACY_ACTIVE_PREREQUISITES:
            return True
        return all(done(t) for t in self.need_all) and \
            (not self.need_any or any(done(t) for t in self.need_any))

    def account_prerequisites_met(self, store, char_id):
        """Account-wide predecessors use the same persistent reward history."""
        if not self.need_account:
            return True
        if not char_id:
            return False
        return all(store.account_quest_claimed(char_id, (t,)) for t in self.need_account)

    def training_skill_ready(self, character):
        """An old learned spec or a saved exam cannot bypass its skill gate.

        Afro exams award parent-skill XP, but still name requires_spec.
        Gold exams award spec XP; both use the same parent-skill threshold.
        """
        specs = set(self.requires_spec) | {i for i, _xp in self.rew_spec_xp}
        if self.type in BERT_EXCHANGES:
            specs.add(BERT_EXCHANGE_SPECS[self.type])
        return all(character.spec_skill_ready(i) for i in specs)

    def excluded_by(self, touched):
        """Whether the other branch keeps this quest back (excludes);
        touched(type) answers whether this character has that type in his
        log or has handed it in."""
        return any(touched(t) for t in self.excludes)

    def feeds(self, other):
        """Whether this quest pays -- the thing chosen or one beside it -- a
        thing the other asks for (wants): the cow's milk for Зула's
        «Друзья», the box's tools for Ибрахим's."""
        paid = set(self.rew_obj) | {t for t, _n in self.rew_also}
        return any(t in paid for t, _n in other.wants())

    def base_level_ready(self, level):
        """Bert exchanges and book exams display effective skill thresholds.

        Those exchanges defer to training_skill_ready; ordinary quests
        retain their independent base character-level requirement.
        """
        return self.type in BERT_EXCHANGES or self.type in MANUAL_EXAMS or self.level <= level

    def over_cap(self, level):
        """Past max_level: the quest is no longer this player's."""
        return self.max_level is not None and level > self.max_level

    def maxed(self, skill, spec):
        """Whether a lesson (until_max) would pay nothing: the levels of
        every skill of its rew_xp at progression.SKILL_XP_CAP and of every
        specialisation of its rew_spec_xp at SPEC_MAX, skill and spec being
        a character's tables ([level, xp, xp to next] by index). False for
        a quest that is no lesson. A specialisation not learned is
        requires_spec's to refuse."""
        if not self.until_max:
            return False
        return all(skill[i][0] >= progression.SKILL_XP_CAP for i, _xp in self.rew_xp) \
            and all(spec[i][0] >= progression.SPEC_MAX for i, _xp in self.rew_spec_xp)

    def done_for_today(self, handed_today):
        """Whether per_day is spent, handed_today being this type's hand-ins
        since the day's reset: not offered again before the next one."""
        return bool(self.per_day) and handed_today >= self.per_day

    # --- strings -----------------------------------------------------------
    def string_id(self, k):
        """The id the client is sent for text k; the shared empty id when blank."""
        if not self.texts[k]:
            return EMPTY_STRING_ID
        return STRING_BASE + STRINGS_PER_QUEST * self.type + k

    def string_ids(self):
        return tuple(self.string_id(k) for k in range(STRINGS_PER_QUEST))

    def strings(self):
        return {self.string_id(k): self.texts[k]
                for k in range(STRINGS_PER_QUEST) if self.texts[k]}

    # --- frames ------------------------------------------------------------
    def si_frame(self):
        """q_si_<kind> with every key the client reads (Quest.initialize and
        the mission class), in the order recon/analysis/protocol.md 3.8 lists."""
        p = dict(type=self.type, repeatable=self.repeatable,
                 party_size=self.party_size, loc=self.loc,
                 finish_loc=self.finish_loc, level=self.level,
                 rew_obj=list(self.rew_obj), rew_afro=self.rew_afro,
                 rew_gold=self.rew_gold, rew_loc=self.rew_loc,
                 num_rew_obj=list(self.num_rew_obj), need_quest=self.need_quest,
                 q_type=self.q_type,
                 name=self.string_id(NAME), start_desc=self.string_id(START),
                 notfinish_desc=self.string_id(NOTFINISH),
                 finish_desc=self.string_id(FINISH))
        if self.kind == KILL_MOBS:
            p.update(mobs_kill=list(self.mobs_kill), num_kill=list(self.num_kill))
        elif self.kind == BRING_L_OBJ:
            for i in range(BRING_SLOTS):
                obj, num, mobs = self.objs[i] if i < len(self.objs) else (0, 0, [])
                p["obj_%d" % (i + 1)] = obj
                p["obj_num_%d" % (i + 1)] = num
                p["mobs_%d" % (i + 1)] = list(mobs)
        else:
            p["obj"] = self.obj
        return "q_si_" + self.kind, p

    def fresh_progress(self):
        """Progress of a just-taken instance, as stored in progress_json."""
        if self.kind == KILL_MOBS:
            return {"kill_num": [0] * len(self.mobs_kill)}
        if self.kind == BRING_L_OBJ:
            return {"obj_num": [0] * len(self.objs)}
        # A delivery with no item is a message: carried the moment it is
        # taken, so obj (DeliverObjQuest's "found" flag) is set at once. One
        # with an item is found by the bag (bag_progress).
        return {"obj": 0 if self.obj else 1}

    def bring_count(self, have):
        """obj_num as the bag answers it, have being type -> pieces in the
        bag (inventory.Inventory.bag_pieces): per slot, the pieces of its
        type, never more than the slot asks for -- the journal counts
        towards the goal, the way kill_num stops at num_kill."""
        import craft
        return [min(sum(int(have.get(t, 0)) for t in craft.quest_item_types(self, obj)), num)
                for obj, num, _mobs in self.objs]

    def bag_progress(self, have):
        """The part of the progress the bag answers (counts_bag): obj_num
        of a quest that asks for things, obj -- found or not -- of a
        delivery of a thing."""
        if self.kind == BRING_L_OBJ:
            return {"obj_num": self.bring_count(have)}
        return {"obj": 1 if int(have.get(self.obj, 0)) >= 1 else 0}

    def is_complete(self, progress):
        if self.kind == KILL_MOBS:
            got = progress.get("kill_num", [])
            return all(g >= n for g, n in zip(got, self.num_kill)) and \
                len(got) == len(self.num_kill)
        if self.kind == BRING_L_OBJ:
            got = progress.get("obj_num", [])
            return all(g >= o[1] for g, o in zip(got, self.objs)) and \
                len(got) == len(self.objs)
        return bool(progress.get("obj", 0))

    def di_frame(self, q_id, progress, complete):
        """q_di_<kind>. Note q_type here is the quest's type id, not the
        category q_si carries under the same key (QuestInspector.q_di_*)."""
        p = dict(q_id=q_id, q_type=self.type, complete=1 if complete else 0)
        if self.kind == KILL_MOBS:
            p["kill_num"] = list(progress.get("kill_num", [0] * len(self.mobs_kill)))
        elif self.kind == BRING_L_OBJ:
            p["obj_num"] = list(progress.get("obj_num", [0] * len(self.objs)))
        else:
            p["obj"] = 1 if progress.get("obj", 0) else 0
        return "q_di_" + self.kind, p

    def reward_item(self, obj_idx):
        """The reward chosen by obj_idx, or None.

        Quest.createRewardItems first reverses rew_obj: AS2 for..in walks
        array indexes backwards and pushes each prototype into a new array.
        QuestInterface.buildRewardItems assigns id = n - 1 - i in that
        reversed array, so the wire index is back in the original order.
        """
        n = len(self.rew_obj)
        i = int(obj_idx)
        if 0 <= i < n:
            return self.rew_obj[i], self.num_rew_obj[i]
        return None


def load(path=None):
    """type -> Quest, in file order. Errors are fatal: a table that fails to
    load would leave every quest id off the string preload. So is a chain
    that cannot be walked -- a prerequisite the table does not have, or a
    ring of them: its quests would never be offered to anybody -- and an
    exclusion the table does not have, or one of the quest's own
    prerequisites, however far back: it would never be offered either.
    The first problem check_rows finds is raised, as it was found."""
    out, found = check_rows(table_rows(path))
    if found:
        raise found[0]
    return out


def check_rows(rows):
    """type -> Quest for every row that makes one, and every problem of the
    table, each an exception, in the order load meets them: a row that does
    not make a quest (Quest raises), a type listed twice, then the chains
    (table_problems). load raises the first; the quest editor
    (tools/quest_editor) shows them all, so that one save is told everything
    a table holds wrong rather than one thing per try."""
    out, found = {}, []
    for row in rows:
        try:
            q = Quest(row)
        except (ValueError, KeyError, TypeError) as exc:
            found.append(exc)
            continue
        if q.type in out:
            found.append(ValueError("quest type %d listed twice" % q.type))
            continue
        out[q.type] = q
    found += [ValueError(m) for m in table_problems(out)]
    return out, found


def table_problems(out):
    """What is wrong with the chains of a table (type -> Quest), in words:
    a prerequisite or an exclusion the table does not have, a ring, an
    exclusion of what the quest itself needs. Fills in each quest's branch
    (the rows that exclude the same) on the way. A quest whose chain is
    already wrong one way is not asked the next: the first word is the one
    worth reading."""
    found, wrong = [], set()
    for q in out.values():
        missing = [t for t in q.need_all + q.need_any + q.need_account + q.until_done if t not in out]
        if missing:
            found.append("quest %d needs %s, which the table does not have"
                         % (q.type, missing))
            wrong.add(q.type)
    for q in out.values():
        if q.type in wrong:
            continue
        seen, todo = set(), list(q.need_all + q.need_any + q.need_account)
        while todo:
            t = todo.pop()
            if t == q.type:
                found.append("quest %d needs itself through its chain" % q.type)
                wrong.add(q.type)
                break
            if t not in seen and t in out:
                seen.add(t)
                todo += out[t].need_all + out[t].need_any + out[t].need_account
    for q in out.values():
        if q.type in wrong:
            continue
        missing = [t for t in q.excludes if t not in out]
        if missing:
            found.append("quest %d excludes %s, which the table does not have"
                         % (q.type, missing))
            continue
        # Required character/account completions, and their prerequisites.
        needed, todo = set(), list(q.need_all + q.need_account)
        while todo:
            t = todo.pop()
            if t not in needed and t in out:
                needed.add(t)
                todo += out[t].need_all + out[t].need_account
        blocked = sorted(needed & set(q.excludes))
        if blocked or (q.need_any and set(q.need_any) <= set(q.excludes)):
            found.append("quest %d excludes what it needs (%s): it would never be"
                         " offered" % (q.type, blocked or q.need_any))
            continue
        # Its own branch: every row that excludes the same, itself among
        # them -- none of which it can exclude, as none excludes itself.
        if q.excludes:
            q.branch = sorted(t for t, o in out.items() if set(o.excludes) == set(q.excludes))
    return found


QUESTS = load()

# Static table: build the NPC/dependency index once at server startup, rather
# than scanning every quest for every NPC during a character's location load.
_STATUS_TYPES_BY_NPC = {}
for _q in QUESTS.values():
    _related = {_q.type, *_q.need_all, *_q.need_any, *_q.need_account, *_q.until_done, *_q.branch, *_q.excludes}
    for _npc in set(_q.give + _q.take):
        _STATUS_TYPES_BY_NPC.setdefault(_npc, set()).update(_related)


def status_types_for(npc_types):
    """Quest types and direct availability dependencies of these NPCs."""
    out = set()
    for npc in npc_types:
        out.update(_STATUS_TYPES_BY_NPC.get(npc, ()))
    return out


def check_items(table=None):
    """Every thing a quest row names is one the game has (items.params_of)
    and no closed premium one (items.premium_out_of_game) or one the
    owner took out by name (items.retired,
    data/retired.json items), and what one hands over at the take is worth
    nothing away from it
    (START_OBJ_WORTHLESS_ONLY): of this module's table, or of the one given
    (type -> Quest, as load returns it).

    Fatal, like a chain that cannot be walked (load), and asked by the
    server once the items are read, before its first socket (server.main).
    load() itself cannot: items imports sets and sets imports this module,
    so the table is read before items is there to ask, and items is
    imported here, late, for the same reason. A reward that is no item
    would fail the hand-in half-way -- written into the history, nothing
    paid, no cmdAck, the one-off quest gone for good -- and one handed over
    at the take would hand the pieces before it, write no quest and ack
    nothing, so that a retry hands them again. A delivery or a thing to
    bring that is no item could never be handed in. What is lent (the
    docstring's lent) may be worth something, but no stall may sell it:
    the lent type's frame carries the quest flag, so a bought copy could not
    be sold again, and the hand-in would take it back with the lent one.
    Returns None; raises ValueError naming the quest and the types -- the
    first of item_problems.
    """
    found = item_problems(table)
    if found:
        raise ValueError(found[0])


# Temporary release gate: keep definitions, NPC indices and journal instances
# intact. Both taking and handing in call acquisition_blocked before writes.
# 943-947 award Paladin components; 960-964 assemble the five armour pieces.
TEMPORARILY_DISABLED_QUESTS = (frozenset(range(943, 948)) | frozenset(range(960, 965))
                               | frozenset((18481,)))
# Reopen native weapon salvage and assembly on the mountain trails.
# Other master services stay closed; reward acquisition caps still apply.
MOUNTAIN_SALVAGE_QUESTS = frozenset(range(10500, 10528))
MOUNTAIN_ASSEMBLY_QUESTS = frozenset(range(10600, 10673))
DISABLED_MOUNTAIN_TRAIL_NPCS = frozenset((238, 239, 242, 243, 244, 246,
                                         247, 249, 730, 732, 733))
# Preserve lesson definitions and journal ids, but close all paid academy XP.
# Quest 967 (knives for the unarmed teacher) and entry/exit 965/966 stay open.
DISABLED_ACADEMY_LESSONS = frozenset(range(12000, 12075))
# Replaced by one shared ingot payout per warehouse/day. Keep the old
# definitions and journal ids so cancellation and NPC indices stay valid.
REPLACED_WAREHOUSE_REWARDS = frozenset(range(765, 772))
# Downward passages require the paid owner. The courtyard and the return
# lifts remain open, including for a character who left the clan inside.
CLAN_BASE_ENTRIES = frozenset((18201, 18203, 18205))
CLAN_BASE_EXITS = frozenset((18202, 18204, 18206))
BAR_ENTRY, BAR_EXIT = 18401, 18402
BAR_LOCATION, BAR_STREET = 1010, 79
BAR_VOUCHER_ISSUE, BAR_VOUCHER_PAYOUT = 18404, 18405
BAR_VOUCHER = 2186
BAR_RESIDENT_SERVICES = frozenset((BAR_VOUCHER_ISSUE, BAR_VOUCHER_PAYOUT))



def acquisition_blocked(quest):
    """Close temporary quests, mountain masters and unreleased upgrades.

    Keep rows and journal instances intact so cancelling stays possible.
    Block the whole mixed reward rather than silently deleting a prize.
    """
    import craft
    recipe = craft.rows().get(quest.type, {})
    mountain = (DISABLED_MOUNTAIN_TRAIL_NPCS.intersection(quest.give)
                or DISABLED_MOUNTAIN_TRAIL_NPCS.intersection(quest.take))
    salvage = quest.type in MOUNTAIN_SALVAGE_QUESTS and recipe.get('family') == 'salvage'
    assembly = quest.type in MOUNTAIN_ASSEMBLY_QUESTS and recipe.get('family') == 'assembly'
    if (quest.type in TEMPORARILY_DISABLED_QUESTS or quest.type in DISABLED_ACADEMY_LESSONS
            or quest.type in REPLACED_WAREHOUSE_REWARDS
            or (mountain and not (salvage or assembly))):
        return True
    import items
    if recipe.get("family") in ("upgrade", "knife") and any(
            items.upgrade_blueprint_blocked(t) for t, _n, _mobs in quest.objs):
        return True
    given = list(quest.rew_obj)
    given += [t for t, _n in quest.start_obj + quest.rew_also]
    given += [t for t, _n, _w in quest.rew_random]
    import ny27_quests
    if quest.type == ny27_quests.INTRO:
        return (quest.repeatable or quest.start_obj != [(60122, 1)] or quest.wants() != [(60122, 1)]
                or quest.rew_obj != [ny27_quests.ny.FESTIVE_BUNDLE] or quest.num_rew_obj != [1]
                or bool(quest.rew_also or quest.rew_random or quest.has_fee or quest.rew_gold or quest.rew_afro))
    if quest.type in (19506, 19510, ny27_quests.RESCUE):
        parcel = [(60123, 1)] if quest.type == 19510 else []
        extras = [(60124, 1), (60125, 1)]
        if quest.type != ny27_quests.RESCUE:
            extras.append((items.FROST_HAT, 1))
        return (quest.rew_obj != [60118] or quest.num_rew_obj != [1]
                or quest.rew_also != extras
                or quest.start_obj != parcel or bool(quest.rew_random))
    if quest.type == ny27_quests.CAMP_TOYS:
        npc = ny27_quests.TOY_CHILD
        return (quest.kind != BRING_L_OBJ or not quest.repeatable or quest.give != [npc]
                or quest.take != [npc] or quest.wants() != [(t, 1) for t in ny27_quests.ny.CAMP_TOYS]
                or bool(given or quest.rew_gold or quest.has_fee) or quest.rew_afro != 10000)
    if quest.type in ny27_quests.BOOK_NPCS:
        bind = quest.type == ny27_quests.BOOK_BIND
        npc = ny27_quests.BOOK_NPCS[quest.type]
        inputs = ny27_quests.ny.BOOK_PAGES if bind else (ny27_quests.ny.STORYBOOK,)
        return (quest.kind != BRING_L_OBJ or quest.give != [npc] or quest.take != [npc]
                or quest.level != 6 or not quest.repeatable or not quest.service
                or quest.wants() != [(t, 1) for t in inputs]
                or given != ([ny27_quests.ny.STORYBOOK] if bind else [])
                or quest.num_rew_obj != ([1] if bind else [])
                or bool(quest.rew_gold or quest.has_fee or quest.start_obj or quest.rew_random)
                or quest.rew_afro != (50000 if quest.type == ny27_quests.BOOK_AFRO else 0))
    if quest.type in ny27_quests.YAGA_MILESTONES:
        _, _, expected = ny27_quests.YAGA_MILESTONES[quest.type]
        return (quest.kind != DEL_OBJ or quest.repeatable or tuple(quest.need_account) != (ny27_quests.YAGA_OPEN[-1],)
                or quest.give != [ny27_quests.YAGA] or quest.take != [ny27_quests.YAGA]
                or tuple(quest.rew_also) != expected
                or bool(quest.rew_obj or quest.rew_random or quest.start_obj or quest.rew_afro
                        or quest.rew_gold or quest.has_fee))
    if quest.type == ny27_quests.MASQUERADE:
        masks = [(parts[0], 1) for parts in items.COSTUME_SETS.values()]
        return (quest.kind != BRING_L_OBJ or quest.repeatable or quest.wants() != masks
                or quest.rew_also != [(ny27_quests.ny.FESTIVE_BUNDLE, 1)]
                or bool(quest.rew_obj or quest.rew_random or quest.start_obj or quest.rew_afro or quest.rew_gold))
    if quest.type in ny27_quests.YAGA_OPEN:
        return (quest.kind != DEL_OBJ or quest.repeatable or not quest.service or quest.obj
                or quest.give != [ny27_quests.YAGA_CHEST] or quest.take != quest.give
                or tuple(quest.need_account) != (ny27_quests.YAGA_PREV[quest.type],)
                or quest.rew_obj or quest.num_rew_obj
                or bool(quest.rew_also or quest.rew_random or quest.start_obj or quest.has_fee
                        or quest.rew_gold or quest.rew_afro))
    if quest.type == ny27_quests.YAGA_KEYS:
        return (quest.kind != BRING_L_OBJ or bool(given)
                or quest.wants() != [(ny27_quests.ny.YAGA_KEY, ny27_quests.ny.YAGA_KEY_COUNT)])
    if quest.type == ny27_quests.BANANAS:
        return (tuple(quest.rew_also) != ny27_quests.BANANA_REWARD
                or bool(quest.rew_obj or quest.rew_random or quest.start_obj)
                or quest.wants() != [(ny27_quests.ny.BANANA, ny27_quests.ny.BANANA_COUNT)])
    if quest.type in ny27_quests.SNOW_EXCHANGES:
        expected = ny27_quests.SNOW_ITEMS.get(quest.type)
        npc = ny27_quests.SNOWMAN
        return (quest.kind != DEL_OBJ or not quest.repeatable or not quest.service
                or quest.give != [npc] or quest.take != [npc] or quest.wants()
                or bool(quest.rew_also or quest.rew_random or quest.start_obj or quest.has_fee or quest.rew_gold)
                or given != ([expected[0]] if expected else [])
                or quest.num_rew_obj != ([expected[1]] if expected else []))
    if quest.type == ny27_quests.CERT_EXCHANGE:
        return given != [ny27_quests.ny.CERTIFICATE] or quest.num_rew_obj != [1]
    if quest.type == 19523:
        return given != [60118]
    if quest.type in ny27_quests.TREATS:
        rank = (quest.type - ny27_quests.TREATS.start) % 4
        pair = ny27_quests.ledger.choices('rescue1', rank)
        return tuple(given) != pair or quest.rew_also != [(tid, 2) for tid in pair]
    return any(items.acquisition_blocked(t) for t in given)


def item_problems(table=None):
    """check_items's findings, every one of them, in words: per quest the
    things the game does not have, closed premium models, the ones retired by
    name, the lent ones a stall sells, the dear ones handed over (the order
    check_items raises them in)."""
    import items                       # late: see check_items
    import npcs
    table = QUESTS if table is None else table
    found = []
    sold = {}
    if any(q.lent for q in table.values()):
        for trader in set(items.stock_table()) | set(npcs.STOCK):
            for t in items.stock_for(trader):
                sold.setdefault(t, trader)
    for q in table.values():
        unknown = ["%s %d" % (field, t) for field, t in q.things()
                   if items.params_of(t) is None]
        if unknown:
            found.append("quest %d names things the game does not have: %s"
                         % (q.type, ", ".join(unknown)))
        # Only explicitly restored P rewards may be named by a quest.
        # Their classification and residence requirements remain intact;
        # this does not add them to ordinary shops or random loot.
        premium = ["%s %d" % (field, t) for field, t in q.things()
                   if items.params_of(t) is not None and items.premium_out_of_game(t)]
        if premium:
            found.append("quest %d names premium things, out of the game: %s"
                         % (q.type, ", ".join(premium)))
        # Nor one the owner took out by name (data/retired.json items,
        # items.retired: Steyr TMP and Chang Feng, 2026-10-14), by the same
        # rule: a row naming one -- a weapon craft's recipe built before the
        # cut, a reward written by hand -- stops the server, rather than
        # handing out what no stall or corpse may.
        gone = ["%s %d" % (field, t) for field, t in q.things()
                if items.params_of(t) is not None and items.retired(t)
                and not items.premium(t)]
        if gone:
            found.append("quest %d names things out of the game (data/retired.json items): %s"
                         % (q.type, ", ".join(gone)))
        on_sale = ["%d (trader %d)" % (t, sold[t]) for t in sorted(q.lent) if t in sold]
        if on_sale:
            found.append("quest %d lends what a stall sells: %s"
                         % (q.type, ", ".join(on_sale)))
        if not START_OBJ_WORTHLESS_ONLY:
            continue
        dear = []
        for t, _n in q.start_obj:
            if t in q.lent:
                continue
            si = items.params_of(t)
            if si is None:
                continue                # told above, among the unknown
            if items.root_of(t) in (items.HEAL, items.AMMO):
                dear.append("%d (used up by its use)" % t)
            elif not si.get("quest") and (si.get("cost", 0) > 0 or si.get("exchang")):
                dear.append("%d (cost %s, exchang %s)" % (t, si.get("cost", 0),
                                                         si.get("exchang", 0)))
        if dear:
            found.append("quest %d hands over what is worth something away from "
                         "it: %s (quests.START_OBJ_WORTHLESS_ONLY)"
                         % (q.type, ", ".join(dear)))
    return found


def _lay_original():
    """The original's texts of our quests, over the ones we had.

    Only where the original has the text: a slot it leaves empty keeps ours,
    and so does one the row names in own_texts (the module's docstring),
    whose words were changed from the original's on purpose. orig_texts has
    already cleaned them -- the doubled "%sex??" that would show a man
    "гол?ым", the escaped quotes -- and kept the <hint> numbers and the
    %имя% macros, which the client fills in itself (Quest.as:169-181).

    An own text gets the same cleaning (orig_texts.text). It is the
    original's line with a sentence taken out, and the rows were copied from
    texts.xml before that cleaning existed: 158's start went out with the
    original's '\\"Охранять\\"', which the tooltip never unescapes -- the
    ВНЖ sentence gone, and the line reading worse than the original's
    (2026-10-02). The rows are written clean now; this is the net under the
    next one copied by hand.
    """
    import orig_texts                  # no imports of its own; safe at load
    originals = orig_texts.quests()
    for q in QUESTS.values():
        _lay(q, originals)


def _lay(q, originals):
    """_lay_original for one quest: originals is orig_texts.quests()."""
    import orig_texts
    texts = originals.get(q.type) or {}
    q.texts = tuple(orig_texts.text(old) if key in q.own_texts
                    else texts.get(key) or old
                    for key, old in zip(TEXT_KEYS, q.texts))


_lay_original()


# The note the original writes at the end of a daily quest's start, in the
# words of «В поисках артефактов» (405) and nine others of its rows.
PER_DAY_NOTE = "<Br><Br><b>Примечание:</b> данное задание можно выполнять не чаще %s в сутки."
# Breaks a start ends on (181 «Курьер» on <Br>, 182 «Медик Умар» on </Br><Br>):
# the note brings its own two, and a blank line between would be a third.
_TRAILING_BREAKS = re.compile(r"(?:\s|</?br\s*/?>)+$", re.IGNORECASE)


def per_day_times(n):
    """«1 раза», «3 раз»: the count as the note declines it."""
    n = int(n)
    return "%d раза" % n if n % 10 == 1 and n % 100 != 11 else "%d раз" % n


def per_day_start(start, per_day):
    """A start as the player reads it: as written for a quest that is not
    daily or whose start says «в сутки» already, else with PER_DAY_NOTE in
    place of its trailing breaks."""
    if not per_day or "в сутки" in start:
        return start
    return _TRAILING_BREAKS.sub("", start) + PER_DAY_NOTE % per_day_times(per_day)


def _exam_text(q, k, line):
    """Keep the original tutor's greeting, without the legacy deferred-level advice."""
    if k == NOTFINISH:
        return line.replace("Возми книжку", "Возьми книжку")
    if k == FINISH:
        return line.partition("<Br><Br><b>Внимание:")[0]
    if k != START or not line.startswith("Я приму у тебя экзамен"):
        return line
    greeting = line.partition(" (")[0].replace("как оказывать первую помощь",
                                              "по оказанию первой помощи")
    if q.cost_gold:
        price = f"{q.cost_gold / 100:g} G"
        reward = "80 000 очков опыта специализации"
    else:
        price = f"{q.cost_afro:,} афро".replace(",", " ")
        reward = "40 000 очков опыта навыка и 40 000 очков опыта специализации"
    return (greeting + ". Только сперва проштудируй самоучитель."
            "<Br><Br><b>Задача:</b> принести самоучитель по этой специальности и "
            + price + ". Специализация должна быть открыта."
            "<Br><Br><b>Награда:</b> " + reward + ".")


def served(q, k, line):
    """The original's line for slot k of quest q (NAME..FINISH) as this
    server serves it: the start carries its daily note and any skill goal
    after the original overlay (_say_per_day). What the suites hold the laid
    texts to (every «laid over the table's» check)."""
    if q.type in MANUAL_EXAMS:
        return _exam_text(q, k, line)
    if q.type in (161, 162, 634, 635, 882, 883) and k in (START, NOTFINISH):
        line = line.replace('они появятся за 5 минут до завершения турнира',
                            'они появятся после 30 минут боя и останутся на 10 минут')
    if k != START:
        return line
    if 233 <= q.type <= 236:
        first = 1 + 4 * (q.type - 233)
        line += f"<Br><Br><b>Задача:</b> принести Натти страницы № {first}–{first + 3}."
    # Keep restored prison invitation/ride texts aligned with the owner's
    # schedule, including lines loaded from the original text archive.
    line = line.replace("12:00, 16:00 и 23:00", "13:00, 17:00 и 21:00")
    line = line.replace("12:00, 16:00 или 23:00", "13:00, 17:00 или 21:00")
    if q.type in (161, 162, 634, 635, 882, 883):
        note = ('<Br><Br>При смерти выпадает не больше 30% повязок, остаток сохраняется '
                'до конца текущего события. Можно вернуться в ту же тюрьму. '
                'При добровольном выходе и после ухода медиков остаток исчезает.')
        if note not in line:
            line += note
    if q.type in (158, 161, 162, 634, 635, 636, 882, 883, 884):
        band = ('от %d-го уровня' % q.level if q.max_level is None
                else '%d-%d уровни' % (q.level, q.max_level))
        note = '<Br><Br>Вход в тюрьму: %s.' % band
        if note not in line:
            line += note
    line = per_day_start(line, q.per_day)
    if q.type in BERT_EXCHANGES:
        minimum = progression.SPEC_MIN_SKILL[BERT_EXCHANGE_SPECS[q.type]]
        note = ('Сертификат можно обменять один раз на аккаунт: выберите одно из шести заданий. '
                'Требуется навык «Стрельба» не ниже %d-го уровня.' % minimum)
        if note not in line:
            line += '<Br><Br><b>Примечание:</b> ' + note
    if q.account_daily_gold:
        note = 'Задание можно выполнить один раз в сутки на аккаунт.'
        line, replaced = re.subn(
            r'(?:данное\s+)?задание можно выполнять не чаще \d+ раза? в сутки\.?',
            note, line, flags=re.IGNORECASE)
        if not replaced and note not in line:
            line += '<Br><Br><b>Примечание:</b> ' + note
    if q.complete_skills:
        labels = ("Ближний бой", "Стрельба", "Медицина", "Промышленность")
        goals = "; ".join("%s: %d-й уровень" % (labels[i], level)
                          for i, level in q.complete_skills)
        objective = "вернуться к Шульцу" if q.type == 68 else "вернуться к наставнику"
        line += f"<Br><Br><b>Задача:</b> {objective}. {goals}."
    return line


def _say_per_day():
    """Append daily notes and skill goals after the original overlay.

    The original's own dailies say it in their text; the rows this server
    made daily (DESIGNED per_day: the prison's armbands, the quarry's
    stones) did not, and the client has no flag to say it for
    them: Quest.repeatable alone makes it print «Задание является
    повторяемым», and a quest handed in today is simply not offered
    (server.py Session.quest_available), so a player read «повторяемым»,
    found the quest gone, and reported a fault (2026-10-02). After the
    original's texts are laid, so that an original start keeps its own note
    and a row the overlay replaces (118) is read as the player will see it.
    """
    for q in QUESTS.values():
        _note(q)


def _note(q):
    """_say_per_day for one quest."""
    q.texts = tuple(served(q, k, text) for k, text in enumerate(q.texts))


_say_per_day()


# What a start writes where the boss hours go: the starts of 10, 131 and 132
# tell the player when the boss is there, and the hours are LAVA_BOSS_HOURS's
# (bosses.py), so the text is made from them rather than written down and
# left behind when they change.
BOSS_HOURS_MARKS = {"{boss_hours}": False, "{boss_hours_short}": True}


def _say_boss_hours():
    for q in QUESTS.values():
        _hours(q)


def _hours(q):
    """_say_boss_hours for one quest."""
    import bosses                      # world only; safe at load
    texts = list(q.texts)
    for k, text in enumerate(texts):
        for mark, short in BOSS_HOURS_MARKS.items():
            if text and mark in text:
                text = text.replace(mark, bosses.say_hours(short))
        texts[k] = text
    q.texts = tuple(texts)


_say_boss_hours()


def player_texts(row, originals=None):
    """The four texts of a row as the client will show them, keyed by
    TEXT_KEYS: the original's laid over (_lay), the daily note and the
    skill goal on the start (_note), the boss hours filled in (_hours) --
    the steps the table goes through at load, on one row that need not be
    in it. What the quest editor previews. Raises what Quest raises."""
    import orig_texts
    q = Quest(row)
    _lay(q, orig_texts.quests() if originals is None else originals)
    _note(q)
    _hours(q)
    return dict(zip(TEXT_KEYS, q.texts))


def original_texts(quest_type, originals=None):
    """The original's own texts of a quest type (orig_texts.quests), the
    ones _lay puts over a row's unless own_texts keeps the row's: {} for a
    type the original never had."""
    import orig_texts
    originals = orig_texts.quests() if originals is None else originals
    return dict(originals.get(int(quest_type)) or {})


def get(quest_type):
    return QUESTS.get(int(quest_type))


def _npc_index(field):
    # q_st;q_idx indexes table order. A repeated NPC in one row still
    # contributes only one entry, as in the original membership check.
    index = {}
    for quest in QUESTS.values():
        for npc in set(getattr(quest, field)):
            index.setdefault(npc, []).append(quest.type)
    return index


_GIVEN = _npc_index('give')
_TAKEN = _npc_index('take')


def given_by(npc_type):
    """Return a fresh list for the recipient's NPC snapshot and service filters."""
    return list(_GIVEN.get(npc_type, ()))


def taken_by(npc_type):
    return list(_TAKEN.get(npc_type, ()))


def repeatable_types():
    """The types the daily limit counts: repeatable ones only, so that the
    one-off quests of a chain -- the valley's tutorial is a dozen of them --
    are never held back by it; and of those not the services (service), a
    cashing or a lottery being no day's task. The ways are left out by the
    server, which knows them (server.py Session.counts_daily)."""
    return [q.type for q in QUESTS.values() if q.repeatable and not q.service]


# Original quest objects without the usual q-prefixed client resource.
# UFO wing, ritual ingredients, crocodile legs and the May dressing.
_ARCHIVE_QUEST_OBJECTS = frozenset((3463, 4354, 4355, 4910, 4912, 4913, 26590))


def personal_supply(type_id):
    """Bound quest supplies and effect consumables cannot change hands via ground loot."""
    import items
    root, resource = items.catalogue().get(type_id, (None, ''))
    if root == items.HEAL:
        import effects
        if type_id not in effects.live_definitions():
            return False
    elif root == items.TRASH:
        if (type_id not in _QUEST_INPUTS and type_id not in _ARCHIVE_QUEST_OBJECTS
                and not resource.startswith('q')):
            return False
    elif type_id != items.POISON_SYRINGE:
        # A weapon upgrade recipe can also request an ordinary starter gun.
        return False
    import gold_trade
    return not gold_trade.transferable(type_id)


def kept_on_death(type_id):
    """Whether a thing of this type stays on a dead player because a quest
    hands it over at the take (start_obj, START_OBJ_KEPT_ON_DEATH) -- or
    lends it, whatever the switch says -- or because one quest pays it and
    another asks for it and it is worth nothing away from them
    (STEP_REWARD_KEPT_ON_DEATH). The lab's daily part is personal too."""
    t = int(type_id)
    from new_year import PERSONAL
    if (t == LABORANT_PART or t in PERSONAL or t in _LENT
            or (START_OBJ_KEPT_ON_DEATH and t in _HANDED)):
        return True
    return personal_supply(t) or (STEP_REWARD_KEPT_ON_DEATH and t in _STEPS and _worthless(t))


# Personal supplies for the two permanent Academy medical errands.
ACADEMY_MEDICAL_MATERIALS = frozenset((60040, 60041))

# Personal fragments and selected letters of the Kruger archive chain.
BOER_PAPERS = frozenset(range(4189, 4197))


def not_on_ground(type_id):
    """Whether a thing of this type may not be thrown on the ground because
    a quest hands it over at the take (start_obj, START_OBJ_NOT_ON_GROUND),
    or lends it, whatever the switch says -- whoever has it, and however it
    came: Ян Дуглас's notes out of his bag are 41's notes too. Neither may
    the lab's daily part be passed to another character through a bag."""
    t = int(type_id)
    from maghrib_tokens import FESTIVAL
    from items import TRANSMUTATION_FIGURES
    from new_year import PERSONAL
    return (t in (LABORANT_PART, FESTIVAL, 2189) or t in PERSONAL or t in TRANSMUTATION_FIGURES
            or t in ACADEMY_MEDICAL_MATERIALS
            or t in BOER_PAPERS or t in RECOVERABLE_TYPES or t in _LENT
            or (START_OBJ_NOT_ON_GROUND and t in _HANDED) or personal_supply(t))


def lent(type_id):
    """Whether some quest lends a thing of this type (the docstring's lent):
    its frame carries the quest flag and no exchange (items.static_info)."""
    return int(type_id) in _LENT


def lends_consumables(quest):
    """Whether the quest lends something used up by its use -- rounds, a
    medicine (items.AMMO, items.HEAL): lent once a day (the docstring's
    lent). Use it, drop the quest, take it again was a free supply; so the
    day it lent, the quest is not offered again (server.py Session.
    quest_available) -- unless it was dropped with all of it back, nothing
    used (Session.cmd_q_ca), or all of it was taken back on leaving where
    it stays (stay_in, Session.keep_lent)."""
    if not quest.lent:
        return False
    import items                       # late: see check_items
    return any(items.root_of(t) in (items.AMMO, items.HEAL) for t in quest.lent)


def quest_drops(mob_type):
    """[(type, chance)] of the slots that name this creature with a drop
    (the docstring): the thing it drops for a quest that asks for it, the
    highest chance where two slots name the same (mobs.quest_table)."""
    got = {}
    for q in QUESTS.values():
        for mob, obj, chance in q.drops:
            if mob == int(mob_type):
                got[obj] = max(chance, got.get(obj, 0.0))
    return sorted(got.items())


def drop_group(type_id):
    """The group a slot's drop of this thing falls one of ("one_of", the
    docstring), or None."""
    return _ONE_OF.get(int(type_id))


def _worthless(type_id):
    """No stall pays for it and it changes no hands: no price, no exchange
    (asked late, at a death: items imports this module)."""
    import items                       # late: see check_items
    si = items.params_of(type_id) or {}
    return not si.get("cost", 0) and not si.get("exchang")


_HANDED = frozenset(obj for q in QUESTS.values() for obj, _n in q.start_obj)
_LENT = frozenset(t for q in QUESTS.values() for t in q.lent)
_ONE_OF = {t: g for q in QUESTS.values() for t, g in q.drop_groups.items()}
# Whether any row has a fee: the server looks at the journal on a change of
# purse only then (server.py Session.fee_recount).
HAS_FEES = any(q.has_fee for q in QUESTS.values())
# Paid by one quest (the one chosen, or beside it) and asked for by another.
_QUEST_INPUTS = frozenset(t for q in QUESTS.values() for t, _n in q.wants())
_STEPS = frozenset(
    {t for q in QUESTS.values() for t in q.rew_obj}
    | {t for q in QUESTS.values() for t, _n in q.rew_also}) & _QUEST_INPUTS


def strings():
    """Every quest string id and its text, plus the shared empty one."""
    import ny27_quests
    out = {EMPTY_STRING_ID: ""}
    out.update(ny27_quests.exchange_titles(QUESTS))
    for q in QUESTS.values():
        out.update(q.strings())
    return out


def kill_progress(store, char_id, mob_type, *, mandarin=False):
    """A mob of this type died by this character's hand: advance every
    kill_mobs instance in the log that wants it.

    Returns the q_di_kill_mobs frames to push, one per instance that moved.
    KillMobQuest.update reads kill_num against what it holds and prints
    "Убито N целей из M" for the slot that changed; the client counts
    nothing itself, so a kill the server does not report never happened.
    """
    out = []
    for row in store.quests(char_id):
        quest = get(row["type"])
        if not quest or quest.kind != KILL_MOBS:
            continue
        # Only the committed squad victory can advance the Barmaley objective.
        if quest.type == 19528:
            continue
        if quest.type == 19541:
            import ny27_quests
            if not mandarin or not ny27_quests.YagaWindow.slot(None):
                continue
            counted = quest.mobs_kill[0]
        else:
            counted = quest.kill_also.get(mob_type, mob_type)
        if counted not in quest.mobs_kill:
            continue
        progress = json.loads(row["progress_json"])
        kill_num = list(progress.get("kill_num", [0] * len(quest.mobs_kill)))
        kill_num += [0] * (len(quest.mobs_kill) - len(kill_num))
        moved = False
        for i, wanted in enumerate(quest.mobs_kill):
            if wanted == counted and kill_num[i] < quest.num_kill[i]:
                kill_num[i] += 1
                moved = True
        if not moved:
            continue
        progress["kill_num"] = kill_num
        complete = quest.is_complete(progress)
        store.update_quest(row["q_id"], progress, complete)
        out.append(quest.di_frame(row["q_id"], progress, complete))
    return out


def wanted_things(store, char_id, have, *, natty_recovery_pages=None):
    """The types an open instance in this character's log asks for (Quest.
    wants: a slot of a quest that asks for things, the thing a delivery
    carries) and the bag (have: type -> pieces, Inventory.bag_pieces) holds
    fewer of than it asks. What a creature's quest rows of loot may drop
    for him (mobs.QUEST_TIER): nothing once he has enough."""
    out = set()
    for row in store.quests(char_id):
        quest = get(row["type"])
        if quest is None:
            continue
        out.update(obj for obj, _ in quest.missing(have))
    import natty_pages
    pages = out & natty_pages.PAGES
    if natty_recovery_pages is not None:
        relevant = pages & set(natty_recovery_pages)
        out -= pages - relevant
        pages = relevant
    if pages:
        # Only the unfinished first journal can recover pages through the
        # grey cutoff. Normal passive drops do not use wanted_things.
        if store.quest_done(char_id, natty_pages.FINAL):
            out -= pages
        else:
            owned = recovery_owned_counts(store, char_id, pages)
            out -= pages if owned is None else {t for t in pages if owned[t]}
    return out


def recount(quest, progress, have, complete=None):
    """Recount bag objectives, including readiness after a requirement change.

    Counts can stay the same while an old instance's stored completion flag
    becomes stale. Callers with a persisted flag must reconcile it as well.
    """
    counted = quest.bag_progress(have)
    if all(progress.get(k) == v for k, v in counted.items()):
        return progress, complete is not None and bool(complete) != quest.is_complete(progress)
    return dict(progress, **counted), True


def bring_progress(store, char_id, have):
    """The bag changed: every instance in the log the bag decides
    (Quest.counts_bag) against what it holds now. Supply a type -> pieces
    mapping or a reader that takes the required types for this recount.

    Returns the q_di_* frames to push, one per instance whose count moved,
    having stored each. BringObjQuest.update reads obj_num against what it
    holds and prints "Найдено N <имя>" -- or the loss of one -- for the
    slot that changed; DeliverObjQuest takes obj as found or not, and the
    client says «Получен предмет <имя> для задания» either way
    (LocationInterface.delObject does not look at the flag). The hand-in
    button waits for complete=1 (QuestInterface.openDescription), so a
    count the server does not push leaves a quest that cannot be handed
    in, or one that shows a hand-in the bag no longer covers -- which the
    hand-in counts again anyway (server.py Session.cmd_q_co).
    """
    active = []
    for row in store.quests(char_id):
        quest = get(row["type"])
        if quest and quest.counts_bag:
            active.append((row, quest))
    if not active:
        return []
    if callable(have):
        import craft
        needed = set()
        for _, quest in active:
            if quest.kind == DEL_OBJ:
                needed.add(quest.obj)
            else:
                for obj, _count in quest.wants():
                    needed.update(craft.quest_item_types(quest, obj))
        have = have(needed)
    out = []
    for row, quest in active:
        progress, moved = recount(quest, json.loads(row["progress_json"]), have, row["complete"])
        if not moved:
            continue
        complete = quest.is_complete(progress)
        store.update_quest(row["q_id"], progress, complete)
        out.append(quest.di_frame(row["q_id"], progress, complete))
    return out


def stub_si(quest_type):
    """An answer for a type we do not have.

    QuestInspector allows one quest request in flight and only frees it on a
    q_si_*/q_di_* frame, so an unknown type still has to be answered with a
    complete frame. The client only touches a Quest object it already created
    from q_list or q_status, so the values here are never shown.
    """
    p = dict(type=int(quest_type), repeatable=0, party_size=0, loc=0,
             finish_loc=-1, level=0, rew_obj=[], rew_afro=0, rew_gold=0,
             rew_loc=0, num_rew_obj=[], need_quest=0, q_type=0,
             name=EMPTY_STRING_ID, start_desc=EMPTY_STRING_ID,
             notfinish_desc=EMPTY_STRING_ID, finish_desc=EMPTY_STRING_ID,
             obj=0)
    return "q_si_" + DEL_OBJ, p


def stub_di(q_id):
    """An answer for an instance we do not have: complete=0, same reason."""
    return "q_di_" + DEL_OBJ, dict(q_id=int(q_id), q_type=0, complete=0, obj=0)
