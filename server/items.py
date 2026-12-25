"""Item catalogue: what a trader stocks, and what each item is.

The client knows 29 483 items by type id and internal name, and holds an icon
for each, but not one number about any of them: damage, weight, price and the
rest all lived on the server. So the static info assembled here is designed,
not recovered, and only its shape is taken from the client.

That shape matters more than it looks. Several fields the client divides by,
so a zero there is not a weak item but a broken one: target_size and max_range
feed the accuracy it computes itself, fire_mods doubles as the burst length
with zero meaning the mode is off, and sell_num and max_count divide prices
and stack sizes. action_map is a bitmask of the actions the item offers at
all; without the right bits a weapon cannot be loaded or fired.

Part of the numbers did survive, on the community wiki, whose tables were
copied off the game's own tooltips: data/items_wiki.json holds them for 1 255
types in the ss_si_* vocabulary, data/wiki_links.json ties wiki pages to type
ids, and data/trader_stock_wiki.json lists what 87 traders sold. Those are
laid over the designed frames here, field by field, never changing the shape
of a frame: a wiki table decides what a rifle does, the designed frame decides
which keys travel. The same files give the Russian names and descriptions
names.py serves. A few medicines no article describes take numbers of our
own, from data/heal_manual.json, laid over the same way (and the file
overrules one article's price, the kit «Эгоист»'s), and so do the
pieces of the clothing sets of data/sets.json (sets.py). Cold-arm archive
gaps are filled from data/coldarm_manual.json; the release's zero-AP player
swings override its old designed action costs last. And the
things the Nubian mine's marauders drop, whose articles the extractor could
not read or the linker could not tie, take their numbers from the "items" of
data/loot_manual.json, the file whose rows make them drop -- and so do
the gold ingots of 1, 5 and 10 ounces.
"""
import json
import logging
import math
import re
import os
from functools import lru_cache

import blueprint_prices
import craft
import item_templates
import npcs
import orig_texts
import own_items
import new_year
import personal_loot
import production
import prototype
import residence_gear
import progression
import quests
import sets
import shop_bands
import world

log = logging.getLogger("lava")

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
WIKI_ITEMS_PATH = os.path.join(DATA, "items_wiki.json")
WIKI_LINKS_PATH = os.path.join(DATA, "wiki_links.json")
WIKI_STOCK_PATH = os.path.join(DATA, "trader_stock_wiki.json")
HEAL_MANUAL_PATH = os.path.join(DATA, "heal_manual.json")
COLDARM_MANUAL_PATH = os.path.join(DATA, "coldarm_manual.json")
LOOT_MANUAL_PATH = os.path.join(DATA, "loot_manual.json")

# A wiki page names a type through a link with a confidence; below this the
# link is a candidate the linker could not settle (two firearm lines fitting
# one article), and a candidate is not a name, a stock entry or a price.
LINK_CONFIDENCE = 0.5

# Item.as:39-45. The root type decides which ss_si_* frame describes the item.
FIRE_ARM, WEAR, HEAL, AMMO, TRASH, COLD_ARM, TROPHY = range(7)
POISON_SYRINGE = 3552
EDEN_TICKETS = frozenset((4231, 4232, 4233))
EDEN_TICKET_STACK = 2_147_483_647  # INTEGER bound shared by SQLite and PostgreSQL.
HAND_VALENTINES = {1069: (progression.STRENGTH, 3), 1070: (progression.AGILITY, 3),
                   1071: (progression.PERCEPTION, 3), 1072: (progression.INTELLECT, 4)}

SI_COMMAND = {
    FIRE_ARM: "ss_si_firearm",
    WEAR: "ss_si_wear",
    HEAL: "ss_si_heal",
    AMMO: "ss_si_ammo",
    TRASH: "ss_si_simple_obj",
    COLD_ARM: "ss_si_coldarm",
    TROPHY: "ss_si_trophy",
}

# Item.as:48-55, as powers of two: load, use on self, use on target, use on
# item, fire, unload, switch fire mode.
ACT_LOAD, ACT_USE_IDLE, ACT_USE_TARGET, ACT_USE_ITEM = 1, 2, 4, 8
ACT_FIRE, ACT_UNLOAD, ACT_USEMODE = 16, 32, 64

# FireArm.as:38-43
PISTOL, SHOTGUN, ASSAULT, RIFLE, MACHINEGUN, SMG = range(6)
PROTOTYPE = prototype.WEAPON

# Ammunition, by calibre. objects.xml carries two families under root 3: the
# bare calibre records "_9mmNato", "_762x39", "_12mm", "_762x51" (ids 1, 8, 9,
# 23 and their _power/_med/_high variants below 500), which have no folder
# under classes/Ammo and so draw as nothing, and the Ammo_<calibre>_<mod>
# series from 6092 up, each with its icon. The mod suffix is the client's own
# vocabulary (Ammo.as:18-24): KS standard, ST steel core, OT tracer. Three
# mods per calibre are enough for a stall; the rest of the series (KS_P,
# OT_PS, gold) waits for real numbers from the wiki.
AMMO_9MM = [6092, 6104, 6116]        # Ammo_9mmNato_KS / _ST / _OT
AMMO_762x39 = [6098, 6110, 6122]     # Ammo_762x39_*
AMMO_762x51 = [6095, 6107, 6119]     # Ammo_762x51_*
AMMO_12MM = [6096, 6108, 6120]       # Ammo_12mm_*
# The other calibres the recovered pistols chamber. SP-10 has no tracer round.
AMMO_45 = [6093, 6105, 6117]         # Ammo_45_*
AMMO_762x25 = [6094, 6106, 6118]     # Ammo_762x25_*
AMMO_SP10 = [6103, 6115]             # Ammo_SP_10_12_KS / _ST
AMMO_SP_5_6 = [6100, 6112]           # ПАБ-9 КС, СП-6 СТ: АС Вал's (Ammo_SP_5_6_KS / _ST)

# The pistols the wiki named, by the line each one sits on (the pairing is
# data/firearm_lines_manual.json), cheapest first. Ordinary copies only: the
# _pm and _gold ones were never sold for afro. The five nameless pistols_1..5
# the stall used to hold stay where they are still needed -- the starter kit
# and a bandit's weapon (inventory.py, mobs.py) -- but a stall that can name
# its wares should. On the wire, in Вади-Хальфа, the black market's gun
# stalls sell their city's band instead (shop_bands.py): this table is the
# stalls' own list, where their rounds come from.
WIKI_PISTOLS = [
    25666,   # Самопальный револьвер, Стрельба 2, 100
    25566,   # Наган 1895,            Стрельба 1, 400
    25576,   # С. и В. специальный,   Стрельба 1, 400
    25586,   # Браунинг,              Стрельба 2, 800
    25596,   # Беретта 92,            Стрельба 2, 800
    25606,   # CZ 75,                 Стрельба 3, 1600
    25616,   # Colt 1911,             Стрельба 3, 1600
    25626,   # Walther P99,           Стрельба 4, 2800
    25636,   # Glock 17,              Стрельба 4, 2800
    25646,   # СПС,                   Стрельба 5, 4300
    25656,   # Desert Eagle,          Стрельба 6, 6400
]

# Designed stock, by the trader's own type id. The pistol stall holds the
# wiki's pistols, named; the other three gun stalls of the black market only
# the rounds their guns take, and their guns are the ones the wiki says they
# sold (data/trader_stock_wiki.json: Jackhammer, SPAS-12, Li-Enfield, MP-40
# and the rest, tied to their lines by data/firearm_lines_manual.json), which
# stock_table() puts first -- no longer the nameless placeholder series of
# objects.xml (shotgun_1..5, rifle_1..5, assrifle_1..5, the last an assault
# rifle in the stall of sub-machine guns). The weapons stay first: the client
# refers to a purchase by its index in this list, and a test relies on the
# head of the pistol stall being a firearm. stock_for() is what goes on the
# wire: data/npcs.json where the owner decided, else this table extended
# with what the wiki says each of these traders sold, and the wiki alone
# for the rest. Ваккас (1204) and Хамис (1205) are data/npcs.json's.
STOCK = {
    1200: WIKI_PISTOLS + AMMO_9MM + AMMO_45 + AMMO_762x25 + AMMO_SP10,  # wh_Pistols
    1202: AMMO_762x51,                                    # wh_Rifles
    1201: AMMO_12MM,                                      # wh_Shotguns
    # The sub-machine guns chamber 9 mm (their articles' «Тип патронов»),
    # beside the wiki's own 0.45 and 7.62x25 lines of this stall.
    1203: AMMO_9MM,                                       # wh_SubMachineGuns
    # Лавки по уровню городов (shop_bands.py) put guns on stalls whose own
    # rounds do not fit them: Абри and Донгола sell the 9 mm sub-machine guns
    # of 8-14 (Кустарный ПП to Бизон ПП-19) and the 12-bore shotguns of 8-12,
    # and no trader of either city sold those rounds. Each class's rounds go
    # to the stall of its class, ahead of the wiki's own (.45, SS190 and
    # 7.62x25 at Абри's, SS190 at Донгола's); Донгола has no shotgun stall,
    # so its shells go where its shotguns are, the oasis's general one; and
    # АС Вал (16, Донгола's and Абу-Хамед's) gets Донгола's assault rifle
    # stall the two rounds Абу-Хамед's sells for it (1217, the wiki's).
    1163: AMMO_9MM,                                       # Abri_SubMachineGuns_trd
    # 1162's list is data/npcs.json's since 2026-10-12 (these rounds alone,
    # without the knife blueprints the wiki's shifted link gave it), which
    # wins over this row; kept as the class's rounds should the file drop it.
    1162: AMMO_12MM,                                      # Abri_Shotguns_trd
    1211: AMMO_9MM,                                       # dn_SubMachineGuns
    1229: AMMO_12MM,                                      # dn_oasis_w_trd
    1209: AMMO_SP_5_6,                                    # dn_AssaultRifles
}

# Which weapon class a series belongs to, and the ammunition it accepts.
WEAPON_CLASS = {
    4380: PISTOL, 4381: PISTOL, 4382: PISTOL, 4383: PISTOL, 4384: PISTOL,
    4385: RIFLE, 4386: RIFLE, 4387: RIFLE, 4388: RIFLE, 4389: RIFLE,
    4392: SHOTGUN, 4393: SHOTGUN, 4394: SHOTGUN, 4395: SHOTGUN, 4396: SHOTGUN,
    4397: ASSAULT, 4398: ASSAULT, 4399: ASSAULT, 4400: ASSAULT, 4401: ASSAULT,
}

# Rough per-class shape: damage at tier one, range, action points per shot,
# magazine, how long a burst runs in each of the three fire modes, and the
# spread the tooltip shows («разброс на 100 метров», the client's 100 *
# target_size / max_range) -- the median of the class's wiki guns in their
# first mode (pistols 8.3 over 333 guns, shotguns 7.1, assault rifles 11.4,
# rifles 10, machine guns 2.9, SMGs 4.6), because the server now scatters
# bullets by it (combat.cone_of) and a designed gun has to stand beside a
# wiki one, not five times wider.
CLASS_SHAPE = {
    PISTOL:     dict(dmg=(12, 26), rng=14, ap=10, clip=8,  modes=(1, 0, 0), acc=8),
    SHOTGUN:    dict(dmg=(24, 52), rng=9,  ap=18, clip=6,  modes=(1, 2, 0), acc=7),
    ASSAULT:    dict(dmg=(18, 40), rng=22, ap=15, clip=30, modes=(1, 3, 6), acc=11),
    RIFLE:      dict(dmg=(30, 66), rng=30, ap=20, clip=10, modes=(1, 0, 0), acc=10),
    MACHINEGUN: dict(dmg=(20, 44), rng=20, ap=22, clip=50, modes=(1, 5, 9), acc=3),
    SMG:        dict(dmg=(14, 30), rng=12, ap=12, clip=25, modes=(1, 3, 5), acc=5),
}
# A burst scatters wider than a single shot: the wiki's second and third
# modes run 1.5 and 2 times the first's spread (a pistol's 8.3 -> 14, an
# SMG's 4.6 -> 6.8 -> 6.8).
MODE_SPREAD = (1.0, 1.5, 2.0)

# What each class chambers. This is comp_array on the wire, and the client
# checks it itself before asking to load (FireArm.compare): a weapon with an
# empty list accepts nothing at all and cannot be loaded.
AMMO_FOR = {
    PISTOL: AMMO_9MM,
    SMG: AMMO_9MM,
    SHOTGUN: AMMO_12MM,
    ASSAULT: AMMO_762x39,
    RIFLE: AMMO_762x51,
    MACHINEGUN: AMMO_762x51,
}

# Берт Гаммер's training guns, one of each class his lessons teach (the
# Tir's lessons lend them, quests.json 352-357): noob_Pistol, _Shotgun, _SMG,
# _AssaultGun, _MachineGun, _Rifle. They chamber the Tir's own rounds,
# noob_ammo, and nothing else, as the original says of both: «Предназначен
# для тренировочной стрельбы особыми пулями кал. 5,6 мм» (texts.xml 1815 to
# 1823, 2013) and «Могут быть использованы только в специальном,
# тренировочном оружии» (1095). The class and the rounds are RECOVERED; the
# numbers are the class's designed shape (CLASS_SHAPE), as for any gun the
# wiki has no table for.
TRAINING_GUNS = {3728: PISTOL, 3729: SHOTGUN, 3730: SMG, 3731: ASSAULT,
                 3732: MACHINEGUN, 3733: RIFLE}
TRAINING_ROUNDS = 3727

# Rounds per trade pack, and the most one stack holds. The client divides the
# pack price by the first to show a per-round price, and caps the "how many"
# dialogue at the second; a purchase asks for rounds, never packs.
#
# The owner's rule (2026-09-25): up to 5000 rounds in one purchase. The
# window's ceiling IS the stack: a stall's rounds are drawn as a stack of
# max_count (TradeItem.initParams) and "Сколько штук купить?" runs from 1
# to that size (TradeInterface.createExchangePan), and the same max_count is
# what a stack in the bag holds -- the client joins two up to it
# (StuffManager.joinHeap) and inventory.ss_heap_c refuses past it. So a
# purchase of 5000 is one stack of 5000, and no other number could let the
# window offer it; it was 200. Rounds only: the client asks "how many" for
# nothing else (Trade.buy sends 1), and junk keeps its stack of 50.
STARTER_ROUNDS = 6188          # only Самострел and its modified variants
# Existing 9 mm shock round and designed counterparts, by standard calibre.
SHOCK_ROUNDS = {6104: 6189, 6105: 60011, 6106: 60012, 6107: 60013,
               6108: 60014, 6109: 60015, 6110: 60016, 6111: 60017,
               6112: 60018, 6113: 60019, 6114: 60020, 6115: 60021,
               7112: 60022, 35021: 60023, 35233: 60024, 41235: 60025, 42259: 60026}
# Finished laboratory pouches require their tier without the +3 allowance.
STRICT_LEVEL_GEAR = frozenset((3735, 3736, 3737, 3738, 3739, 3740, 5615))
AMMO_PACK = 20
AMMO_STACK = 5000

# Which slot classes a hand takes: PersEquip.checkUse and the drop targets in
# EquipInterface only ever put these three in primary/secondary. A heal item
# goes there by the client's own hand (PersEquip.as:339-349).
HAND_ROOTS = (FIRE_ARM, COLD_ARM, HEAL)
HEAPABLE_ROOTS = (AMMO, TRASH)
MEDICINE_STACK = 10
BREAKABLE_ROOTS = (FIRE_ARM, WEAR, COLD_ARM)

SLOT_HEAD, SLOT_CAMO, SLOT_ARMOR, SLOT_BELT, SLOT_LEGS, SLOT_BOOTS = range(6)

# Wear.as:44-56 wants a slot, and the series names say which.
SLOT_BY_PREFIX = {
    "helm": SLOT_HEAD, "warhat": SLOT_HEAD,
    "wear": SLOT_CAMO, "shirt": SLOT_CAMO,
    "vest": SLOT_ARMOR, "armor": SLOT_ARMOR,
    "belt": SLOT_BELT,
    "pants": SLOT_LEGS,
    "boots": SLOT_BOOTS,
}

# Creatures and items are numbered in separate spaces that overlap, while the
# strings they point at share one. The real texts.xml gave each its own string
# id; this offset keeps the stub's synthetic ones apart, so item 4380 no longer
# answers with the name of the creature that happens to share the number.
STRING_ID_OFFSET = 1000000

_CATALOGUE = None
_SERIES = re.compile(r"^([a-z_]+?)_(\d+)$")


def catalogue():
    """type_id -> (root_type_id, internal name), from the client's own table
    and the types of our own (data/own_items.json, own_items.py), which the
    release's objects.xml carries as rows of the same table. Rows of our
    range in the file read -- a release's, the launcher's install of it,
    perhaps an older one -- give way to the current ones (own_items.originals)."""
    global _CATALOGUE
    if _CATALOGUE is None:
        txt = world._read(os.path.join(world.RES, "database", "objects.xml"))
        table = own_items.originals(own_items.table(txt))
        table.update(own_items.rows(table))
        # The four 25 G gifts are knives even with an older client catalogue.
        for type_id in HAND_VALENTINES:
            if type_id in table:
                table[type_id] = (COLD_ARM, table[type_id][1])
        _CATALOGUE = table
    return _CATALOGUE


_OWN = None


def own(type_id):
    """Whether a type is one of ours rather than the original's
    (data/own_items.json, own_items.py)."""
    global _OWN
    if _OWN is None:
        _OWN = frozenset(own_items.load())
    return type_id in _OWN


def tier(name):
    """Trailing number of a series name, which is as close to a tier as we get."""
    m = _SERIES.match(name)
    return int(m.group(2)) if m else 1


# Original souvenir stalls. These are ordinary helmets, outside the seasonal schedule.
SOUVENIR_SELLERS = {35: 431, 50: 431, 104: 431, 197: 431, 446: 724}
FROST_HAT = new_year.FROST_HAT
HAT_CONSTITUTION = 5
SOUVENIR_HATS = {
    988: 'Шапка зайца',
    989: 'Шапка снеговика',
    1012: 'Шапка оленя',
    1007: 'Шапка-лампочка',
    1009: 'Шапка с сиськами',
    1010: 'Шапка-нимб',
    1011: 'Шапка-крейзя',
    1013: 'Шапка черта',
    1014: 'Шапка-черепок',
    1015: 'Шапка крокодила',
    1017: 'Шапка плюс один',
    1018: 'Шапка-уровень',
    1062: 'Влюбленность',
    1063: 'Святой Ламантин',
    1064: 'Копье и щит Марса',
    1065: 'Зеркало Венеры',
}


SOUVENIR_DESCRIPTIONS = {
    988: 'Судя по шапке, кто-то из беженцев воплощал свои давние фантазии.',
    989: 'Немного ваты, картона и вот от вас уже прямо-таки веет прохладой.',
    1012: 'Противопоказания:<br>- ношение в сезон охоты<br>- ношение одновременно с обручальным кольцом.',
    1007: 'Отличная симуляция идейности.',
    1009: 'Позволяет вам нести на своей голове доброе, светлое, вечное.',
    1010: 'Если человек наденет эту шапку, то будет видно, что он очень добрый, причем за версту. Остерегайтесь снайперов.',
    1011: 'Говорят, что это изображение какого-то полу божественного создания, во всяком случае, точно известно, что есть целый культ крейзи.',
    1013: 'От этой шапки веет недобрым.',
    1014: 'Отпугивает злых духов и людей.',
    1015: 'Говорят, что в этой шапке вы защищены от зубов бога крокодилов Геннадия.',
    1017: 'Шапка для лоялистов - посылает в космос сигнал полной гармонии и согласия с ноосферой.',
    1018: 'Теперь вы очень опасны. Последний штрих - оскальте зубы и сделайте страшные глаза.',
    1062: 'Розы и поющие птицы поддержат ваше настроение. Глаза светятся, а на лице читается одно и без сомнений - вы влюблены.',
    1063: 'Влюбленность это не ваша тема и вся эта воркующая суета вызывает лишь снисходительную улыбку. Но, все равно, это еще и ваш праздник - а почему бы и нет?',
    1064: 'Табак, борода и щетина...вроде ничего не забыто?',
    1065: 'Символ женственности и красоты.',
}


HEAD_SOUVENIRS = frozenset(SOUVENIR_HATS) | {FROST_HAT}


COSTUME_SETS = sets.COSTUME_SETS
COSTUME_SLOTS = {
    tid: slot for parts in COSTUME_SETS.values()
    for tid, slot in zip(parts, (SLOT_HEAD, SLOT_CAMO, SLOT_BOOTS, SLOT_ARMOR, SLOT_LEGS))
}


COSTUME_FOOTWEAR = {
    3125: 'Носки, стилизованные под лапы собаки.',
    3129: 'Носки стилизованные под лапы волкодава.',
    3133: 'Носки стилизованные под лапы гиены.',
    3137: 'Сапоги стилизованные под лапы крокодила.',
    3141: 'Ботинки стилизованные под лапы антилопы.',
    3145: 'Крысиный хвост, удачное дополнение костюма.',
}


def costume_names():
    result = {}
    for animal, (mask, shirt, boots, vest, pants) in COSTUME_SETS.items():
        result[mask] = 'Маска ' + animal
        result[shirt] = '1-я часть костюма ' + animal
        result[boots] = {'собаки': 'Собачьи лапы', 'антилопы': 'Копыта антилопы',
                         'крысы': 'Крысиный хвост'}.get(animal, 'Лапы ' + animal)
        result[vest] = '3-я часть костюма ' + animal
        result[pants] = '2-я часть костюма ' + animal
    return result


def slot_of(name):
    """The slot a piece of clothing goes in, read off its internal name.

    A numbered series ("helm_12") says it in its stem. Every other name says
    it in its first word: the 15 169 pieces of the LVL system are
    "<helm|shirt|armor|pants|boots>_<series>_M_LVL_<level>_...", the belts
    "belt_...". Reading the whole name instead found no slot in any of them,
    and the default put every helmet, boot and belt into the shirt's place --
    where inventory.fits then kept them, so no set could ever be worn whole.
    """
    m = _SERIES.match(name)
    prefix = m.group(1) if m else name.split("_", 1)[0].lower()
    return SLOT_BY_PREFIX.get(prefix, SLOT_CAMO)


def stock_for(trader_type, loc_id=None):
    """What this trader sells, as the list of type ids the client indexes.

    The owner's own list wins where there is one (data/npcs.json, written by
    tools/npc_editor.py): the wiki records what a dead server sold, which is
    a starting point and not a decision. An empty list there is a decision as
    much as a full one, so only a missing entry falls through -- to the
    wiki's list and what the weapon craft adds to it (craft.stock_extra).

    At a place of a city (loc_id, the room the trader stands in), a weapon
    or set seller's stall is its city's band (shop_bands.py, the owner's
    «по уровню городов» of 2026-10-10): what goes on the wire, and what a
    purchase indexes, is asked with the place. Without one it is the
    trader's own list, as the start-up checks read it.

    Either way an ordinary base belt on the list brings its gold copy
    right after it (GOLD_POUCHES, the owner's of 2026-10-11). The editor
    reads own_stock instead, the list without those copies: what it saves is
    the owner's choice, and the rule stays a rule.
    """
    if trader_type == new_year.SNOWMAN:
        import ny27_quests
        if loc_id not in ny27_quests.TREE_LOCATIONS:
            return []
        return [i for channel in ('treats', 'sales', 'ice') if new_year.enabled(channel)
                for i, d in new_year.DOSES.items() if d.afro and new_year.sale_channel(d) == channel]
    if trader_type == new_year.TREE:
        import ny27_gift_budget
        import ny27_certificate
        stock = ny27_gift_budget.stock(loc_id)
        if ny27_certificate.on_sale(trader_type, loc_id):
            stock.append(new_year.CERTIFICATE)
        return stock
    # Include editor changes and gold copies in the key, in display order.
    # Callers get their own list. Prices and eligibility stay per player.
    own = tuple(with_gold_pouches(_own_list(trader_type)))
    stock = list(_stock_ids(trader_type, loc_id, own))
    if trader_type is not None and SOUVENIR_SELLERS.get(loc_id) == trader_type:
        stock.extend(tid for tid in SOUVENIR_HATS if tid not in stock)
        import ny27_quests
        if ny27_quests.costumes_open():
            stock.extend(tid for tid in COSTUME_SLOTS if tid not in stock)
    if trader_type in shop_bands.BUFF_SELLERS and loc_id is not None:
        # Keep longer-lived goods first so closing a sale only removes the tail.
        for channel in ('treats', 'sales', 'ice'):
            if new_year.enabled(channel):
                stock.extend(i for i, d in new_year.DOSES.items()
                             if d.afro and new_year.sale_channel(d) == channel
                             and (new_year.FEAST_ANCHORS[i].intersection(stock)
                                  if i in new_year.FEAST else (d.stock_anchor or d.base) in stock))
    return stock


@lru_cache(maxsize=256)
def _stock_ids(trader_type, loc_id, own):
    chosen = _shop_stock(trader_type, loc_id, own)
    import effects
    owners = shop_bands.stock_owners(loc_id) if loc_id in shop_bands.CITY_OF else {}
    chosen = [t for t in chosen if owners.get(t, trader_type) == trader_type
              or (trader_type in shop_bands.BUFF_ASSISTANTS
                  and effects.definition(t) is not None)]
    # Ordinary gun counters keep compatible rounds after stock allocation.
    # Oases have dedicated weapon/ammunition counters within the same market.
    oasis = shop_bands.oasis_stock(trader_type, loc_id, chosen)
    return tuple(oasis if oasis is not None else
                 shop_bands.with_weapon_ammunition(chosen, trader_type))


# Existing coupons still redeem, but selling an unlimited discounted supply
# lets their gold ammunition be cashed out far above the purchase price.
DISCOUNT_AMMO_COUPONS = frozenset((6294, 6295, 6296))


def _shop_stock(trader_type, loc_id, own=None):
    """Unallocated stock; shared by the displayed list and the location owner map."""
    if own is None:
        own = with_gold_pouches(_own_list(trader_type))
    chosen = shop_bands.apply(trader_type, loc_id, list(own))
    available = [t for t in chosen if (not premium(t) or t in residence_gear.COUNTERPARTS
                                     or t in residence_gear.MEDICINES
                                     or t in residence_gear.STANDALONE_PRICES)
                 and not out_of_game(t) and not acquisition_blocked(t)
                 and not upgrade_blueprint_blocked(t) and t not in DISCOUNT_AMMO_COUPONS
                 and t not in REWARD_ONLY_EQUIPMENT]
    return residence_gear.market_stock(available)


def own_stock(trader_type):
    """The trader's own list, as tools/npc_editor.py shows and saves it.

    stock_for without a place, less the gold copies with_gold_pouches puts
    after the ordinary belts. Those are the rule's, like a city's band: the
    editor shows them apart and never writes them into data/npcs.json, so an
    untouched Save leaves the file as it was and an empty GOLD_POUCHES still
    takes every (G) pouch the rule put on a stall off it. A gold copy the
    owner put on the list by hand is the owner's, and stays."""
    return [t for t in _own_list(trader_type) if not out_of_game(t)
            and t not in REWARD_ONLY_EQUIPMENT and t not in residence_gear.PERSONAL_REWARDS]


def _own_list(trader_type):
    chosen = npcs.stock(trader_type)
    if chosen is None:
        chosen = stock_table().get(trader_type, [])
        chosen = chosen + [t for t in craft.stock_extra(trader_type) if t not in chosen]
    return list(chosen)


# Голдовые подсумки, the owner's «добавь еще голдовые подсумки» (2026-10-11,
# after «чтобы была и голдовая версия, и обычная» of the city bands): the
# base belt of each weapon class -> its gold copy, the seven lines of the
# original's run of belts (texts.xml 47822-47856) and of their articles
# (data/wiki_links.py MANUAL: the A column the ordinary one, the G column the
# gold one). Every stall that sells the ordinary belt sells the gold one
# right after it (with_gold_pouches), whatever list it came from -- the
# owner's (data/npcs.json), the wiki's or the designed one; the editor shows
# those copies apart and does not save them (own_stock). The gold copy is
# priced in gold alone, its article's G price, and is not exchanged or sold
# back: a gold thing (combat.gold_item). The МОД. А1./А2. pouches, Jons',
# the event's and the U_ series are other lines and stay where they are.
GOLD_POUCHES = {
    3582: 3604,    # belt_pistols          Подсумки пистолетные    3 000 afro / 0.5 G
    3581: 3603,    # belt_shotguns         Подсумки охотника       8 000 / 1.6 G
    3578: 3600,    # belt_rifles           Подсумки снайпера      20 000 / 4 G
    3579: 3601,    # belt_sub_machineguns  Подсумки спецназовца   40 000 / 8 G
    5613: 5614,    # belt_knife            Подсумки рукопашника   40 000 / 8 G
    3577: 3599,    # belt_assault_rifles   Подсумки автоматчика   50 000 / 10 G
    3580: 3602,    # belt_machineguns      Подсумки пулемётчика  100 000 / 20 G
}


def with_gold_pouches(ids):
    """The list with each ordinary base belt's gold copy right after it.

    A gold copy already on the list moves there; one whose ordinary twin is
    not on the list stays where it is. Nothing else moves."""
    ids = list(ids)
    present = set(ids)
    moved = {GOLD_POUCHES[t] for t in present if t in GOLD_POUCHES}
    out, placed = [], set()
    for t in ids:
        if t in moved:
            continue
        out.append(t)
        gold = GOLD_POUCHES.get(t)
        if gold is not None and gold not in placed:
            out.append(gold)
            placed.add(gold)
    return out


def premium(type_id):
    """Whether the type is a premium item, the "(P)" of its name.

    Native classification is retained for residence requirements. The
    explicitly restored reward models are separate from the rest of the
    closed catalogue (premium_out_of_game); no P model enters ordinary
    NPC shops or random loot merely because it became a quest reward.

    The frame's premium flag alone is not enough: it is set only where the
    wiki or a data file said so, and most premium types have neither. The
    client's own internal name says it for all of them -- _P_modNN on the
    clothing series, _pm on the guns, a trailing _P on the medicines, 6 848
    types -- and the original's "(P)" catches the rest.
    """
    global _ORIG_NAMES
    cached = _PREMIUM.get(type_id)
    if cached is None:
        if _ORIG_NAMES is None:
            _ORIG_NAMES = orig_texts.item_names()
        entry = catalogue().get(type_id)
        p = params_of(type_id)
        cached = _PREMIUM[type_id] = bool(
            (p and p.get("premium"))
            or (entry and _PREMIUM_NAME.search(entry[1]))
            or "(P)" in (_ORIG_NAMES.get(type_id) or ""))
    return cached


_PREMIUM = {}
_ORIG_NAMES = None
_PREMIUM_NAME = re.compile(r"(?:^|_)(?:P|pm)(?:_|$)")


# Things the owner took out of the game by name, type by type: data/
# retired.json "items", type id -> why, the list beside the places and the
# creatures. The first of them (2026-10-14, «у STEYR TMP нет картинки и у
# Chang Feng тоже, убери их из игры»): every type the original names Steyr
# TMP or Chang Feng, 106 of them -- the A, (G) and (P) guns, their
# modifications, the mobs' copies and Le Mon's (S) (CL) ones. The client
# draws no picture for most: classes/FireArm/<name>/ico.swf of the whole
# Steyr TMP line and of a part of Chang Feng's is no SWF in the original
# (the owner's own client and client/base.txt alike), and the owner took
# both guns out whole. One list, asked through out_of_game by every place
# that hands a thing out or passes it on, so a stall, a table or a builder
# added later (a city's band, a weapon craft) leaves them out with no word
# of its own.
_RETIRED = None


def retired_items():
    """type id -> why, of data/retired.json 'items', read once. No file or
    no such section is nothing retired; a key that is no type id stops the
    server, since a list read wrong would quietly sell what the owner took
    out."""
    global _RETIRED
    if _RETIRED is None:
        out = {}
        try:
            with open(os.path.join(DATA, "retired.json"), encoding="utf-8") as fh:
                rows = json.load(fh).get("items") or {}
        except OSError:
            rows = {}
        for k, why in rows.items():
            if str(k).startswith("_"):
                continue
            try:
                out[int(k)] = str(why)
            except ValueError:
                raise ValueError("data/retired.json items: %r is no type id" % k)
        _RETIRED = out
    return _RETIRED


def retired(type_id):
    """Whether the owner took this type out of the game (retired_items)."""
    return int(type_id) in retired_items()


def premium_out_of_game(type_id):
    """The closed P catalogue, excluding explicitly released models."""
    return premium(type_id) and not residence_gear.restored(type_id)


def residence_gear_use_error(type_id, character):
    """Shared ordinary P gear entitlement; private training templates stay private.

    Classification and status are server-owned. premium_level checks the saved
    deadline against the clock without querying the database on each attack.
    """
    if item_templates.contains(type_id) or not premium(type_id):
        return None
    return residence_gear.status_error(type_id, character)


def out_of_game(type_id):
    """Retired models and the unreleased P catalogue, for ordinary issuance.

    Transfer policy is separate: historical P items may change hands like G
    items unless personally bound; explicitly retired models never may.
    """
    return retired(type_id) or premium_out_of_game(type_id)


# Temporary content ceiling, owner 2026-10-27. This is NOT retirement:
# existing items, their names, stats and saved ownership must survive.
PLAYER_GEAR_MAX_LEVEL = 18
TRANSFERABLE_MANUALS = frozenset(range(4312, 4323))

# Released quest equipment whose native models must not enter NPC retail or
# random loot. This is not retirement or an ownership/equipping restriction.
ZUBERI_EQUIPMENT = frozenset(range(35836, 35841))
# Jay's Ess ICE-2X NARO and the native Zuberi quest set.
REWARD_ONLY_EQUIPMENT = frozenset((2185, FROST_HAT)) | ZUBERI_EQUIPMENT | frozenset(personal_loot.POUCHES)

# Owner 2026-12-04: Joe's token rewards may change hands and be auctioned,
# but no NPC buys them. Preserve catalogue and repair valuations.
MAGHRIB_WEAPON_REWARDS = frozenset((26087, 25556, 25145, 25851, 25335))
FESTIVAL_WEAPONS = MAGHRIB_WEAPON_REWARDS | {25666}  # Joe also offers the Mauser.
# Golden khopesh and the two original Lewis upgrades retain player trade
# and their own repair valuation, without NPC cashout.
NO_NPC_BUYBACK = MAGHRIB_WEAPON_REWARDS | frozenset((FROST_HAT, 5269, 25146, 25147, new_year.BARMALEY_VACCINE))


def npc_buyback_forbidden(type_id):
    """Keep a reward's NPC-sale restriction on every native modification."""
    type_id = int(type_id)
    if (type_id in new_year.TREE_GIFTS or type_id == new_year.CERTIFICATE or type_id in new_year.PARCELS
            or type_id in new_year.DOSES or type_id in new_year.CAMP_TOYS or type_id in NO_NPC_BUYBACK):
        return True
    modified = craft.mod_of(type_id)
    return bool(modified and modified[0] in NO_NPC_BUYBACK)


# Owner-approved temporary pause, separate from retirement/confiscation.
# Exact ordinary IDs only: native MP-40 level 9, its modifications, event
# Schmeisser MP 43 and private simulator copies are not these models.
TEMPORARILY_DISABLED_WEAPONS = {
    26692: 'MP-40 (11): unreleased extra model, owner pause 2026-11-28',
    26695: 'MP-40 (15): unreleased extra model, owner pause 2026-11-28',
    26698: 'MP-40 (17): unintended ordinary mob drop, owner pause 2026-11-28',
}
WEAPON_UNAVAILABLE = 'Это оружие временно недоступно для использования'

# Explicit pause, never retirement: owned stacks and loaded rounds survive.
# All native SB calibres, including currently unreleased weapons' rounds.
TEMPORARILY_DISABLED_AMMUNITION = frozenset((
    6176, 6177, 6178, 6179, 6180, 6181, 6182, 6183, 6184, 6185, 6186, 6187,
    7118, 35027, 35239, 41241, 42265,
))
AMMUNITION_UNAVAILABLE = 'Патроны СБ временно недоступны для использования'


def ammunition_use_error(type_id):
    """Constant-time lookup; no item rewriting, catalogue or database reads."""
    return AMMUNITION_UNAVAILABLE if type_id in TEMPORARILY_DISABLED_AMMUNITION else None


def weapon_use_error(type_id):
    """O(1), no catalogue/DB lookup; never retire or rewrite an existing item."""
    return WEAPON_UNAVAILABLE if type_id in TEMPORARILY_DISABLED_WEAPONS else None


def wear_acquisition_blocked(type_id, level):
    """Clothing release gate usable with raw set data, without static frames."""
    return (level > PLAYER_GEAR_MAX_LEVEL
            or level == 18 and type_id not in residence_gear.STANDALONE_TYPES)


def acquisition_blocked(type_id):
    """Ordinary acquisition refuses private templates and unreleased equipment.

    Ammunition also needs a released player firearm that can chamber it.
    Ordinary medicine, blueprints and other non-equipment are unaffected.
    Keep this separate from out_of_game: it must not trigger confiscation.
    """
    if type_id == new_year.CERTIFICATE or type_id in new_year.DOSES:
        return True  # dedicated seasonal issuance only, never ordinary loot or trade
    if weapon_use_error(type_id) or ammunition_use_error(type_id) or item_templates.contains(type_id):
        return True
    if root_of(type_id) == AMMO:
        return type_id not in player_ammunition()
    if type_id == 5269:
        # The tomb reward has its own release rule, separate from retail tiers.
        return False
    if root_of(type_id) not in (FIRE_ARM, COLD_ARM, WEAR):
        return False
    si = params_of(type_id) or {}
    level = max(si.get("need_skills") or [0])
    entry = catalogue().get(type_id)
    # Clothing art names do NOT define the owner's set level (e.g. Echo).
    if entry and (root_of(type_id) != WEAR or type_id not in sets.ITEMS):
        declared = re.search(r"_lvl_(\d+)(?:_|$)", entry[1], re.I)
        if declared:
            level = max(level, int(declared.group(1)))
    if level == 18:
        if root_of(type_id) == WEAR:
            return wear_acquisition_blocked(type_id, level)
        # Release only reviewed 18th-level families; collectible SVD/PKM wait.
        # This acquisition gate never retires an already owned item.
        modified = craft.mod_of(type_id)
        source = modified[0] if modified else type_id
        verified = source if (type_id in residence_gear.MODIFICATIONS
                              or type_id in craft.level18_upgrades()) else type_id
        return (source not in (25039, 25040, 25041, 25055, 25056, 25057,
                               25819, 25820, 25821, 6270, 6271, 6272, 6273, 6274, 7071)
                or max((wiki().get(verified) or {}).get('need_skills') or [0]) != 18)
    return level > PLAYER_GEAR_MAX_LEVEL


@lru_cache(maxsize=1)
def player_ammunition():
    """Qualities of released calibres, including quest and starter weapons."""
    rounds = set()
    for type_id, (root, _name) in catalogue().items():
        if (root == FIRE_ARM and type_id != ADMIN_GUN
                and not out_of_game(type_id) and not acquisition_blocked(type_id)):
            rounds.update(params_of(type_id).get('comp_array', ()))
    def family(type_id):
        name = re.sub(r'_(?:KS|ST|OT(?:_PS)?|BB_G|EK_G|SHK_G|SB_G|shock)$',
                      '', catalogue()[type_id][1])
        return 'Ammo_SP_5_6' if name == 'Ammo_SP_5' else name
    families = {family(t) for t in rounds if root_of(t) == AMMO}
    return frozenset(t for t, (root, _name) in catalogue().items()
                     if root == AMMO and not ammunition_use_error(t) and family(t) in families)


def upgrade_blueprint_blocked(type_id):
    """Temporarily close level 19-20 upgrade blueprints, keeping owned items."""
    entry = catalogue().get(type_id)
    if not entry or not entry[1].startswith(("bpg_", "bpb_")):
        return False
    level = re.search(r"_lvl(\d+)(?:_|$)", entry[1])
    return bool(level and 19 <= int(level.group(1)) <= 20)


BATTLE_HEAL_AP_MULTIPLIER = 2.5
BATTLE_HEAL_AFRO_AP_MULTIPLIER = 1.5
GOLD_VALENTINES = tuple(HAND_VALENTINES)


def battle_medicine(type_id):
    """All battle health/stamina medicines, including G dose packs."""
    root, name = catalogue().get(item_templates.source_type(type_id), (None, ""))
    return root == HEAL and name.startswith("Med_Battle_")


def heapable(type_id):
    """Native heaps, plus single-use health/stamina medicine of one type."""
    root = root_of(type_id)
    return root in HEAPABLE_ROOTS or (root == HEAL
        and (params_of(type_id) or {}).get('max_count', 1) > 1)


def no_combat(type_id):
    """Whether a medicine is for peace only: the Med_Pacific_ series, 24
    types, each described "<b>Нельзя использовать в бою.</b>" in the
    original's own words -- and exactly those; the Med_Battle_ ones say
    nothing of the kind. Their heal_cost is 0, as a thing never spent in a
    fight needs none, so nothing but this refusal keeps them out of one: the
    client's own quick heal picks the strongest medicine in the bag with no
    look at the war state (PersEquip.useHealItem), 1035-1380 health for
    0 AP among them."""
    entry = catalogue().get(item_templates.source_type(type_id))
    return type_id in new_year.DOSES or bool(entry and entry[0] == HEAL and entry[1].startswith("Med_Pacific_"))


# TODO(buff-effects): remove this temporary gate only after timed effects
# alter combat/progression, expire correctly and survive relog as intended.
# Then update test_stimulant_block.py; purchasing stays available meanwhile.
STIMULANT_EFFECTS_ENABLED = False
STIMULANT_UNAVAILABLE = (
    "Использование стимуляторов временно недоступно: их эффекты пока не работают. "
    "Предмет не израсходован.")


def stimulant_unavailable(type_id):
    """Block only HEAL items promising an unimplemented temporary effect."""
    if item_templates.supports_effects(type_id):
        return False
    import effects
    if effects.definition(type_id) is not None:
        return False
    if STIMULANT_EFFECTS_ENABLED or root_of(type_id) != HEAL:
        return False
    p = params_of(type_id) or {}
    return bool(p.get("bonus_act_time") or p.get("effects") or
                any(p.get(k) for k in ("str_bonus", "dex_bonus", "sta_bonus",
                                       "per_bonus", "int_bonus")))


# --- the wiki -------------------------------------------------------------
# Each table is read once, on first use, and a table that cannot be read is
# a failure at start (TASKS 1.10), not a silently emptier world: names.py
# pulls the names at import, so both processes fall over before any client
# can be handed an id that would have been missing from the preload.

def _load_wiki(path, *keys):
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        return tuple(doc[k] for k in keys) if len(keys) > 1 else doc[keys[0]]
    except (OSError, ValueError, KeyError) as e:
        raise RuntimeError("wiki table %s cannot be loaded: %s: %s -- the server "
                           "does not start without it" % (path, type(e).__name__, e))


_WIKI = None
_LINKS = None
_STOCK = None
_HEAL_MANUAL = None
_HEAL_OVER_ARTICLE = None
_COLDARM_MANUAL = None
_LOOT_MANUAL = None
_ORIG_DESCRIBED = None


def wiki():
    """type_id -> the wiki's ss_si_* fields for it (data/items_wiki.json)."""
    global _WIKI
    if _WIKI is None:
        _WIKI = {int(k): v for k, v in _load_wiki(WIKI_ITEMS_PATH, "items").items()}
    return _WIKI


def heal_manual():
    """type_id -> designed ss_si_heal fields (data/heal_manual.json).

    For the medicine a trader sells that no wiki article describes: the
    (P) kits between "Мини" and "Стандарт" and the 20-dose injector packs.
    The numbers are ours, and the file says which and how they were chosen.
    They travel the way a wiki record does, through _overlay, so the frame
    keeps its shape; a wiki table for the same type, should one turn up,
    wins. Loaded like the wiki tables: unreadable means no start.
    An explicit drop_on_death policy is read separately by combat; it is
    not a static-info field and never changes the medicine's wire shape.
    """
    global _HEAL_MANUAL
    if _HEAL_MANUAL is None:
        _HEAL_MANUAL = {int(k): v for k, v in _load_wiki(HEAL_MANUAL_PATH, "items").items()}
    return _HEAL_MANUAL


def heal_over_article():
    """type_id -> ss_si_heal numbers laid over its wiki article on purpose
    (the "over_article" of data/heal_manual.json).

    The one exception to «a wiki table wins»: a number the medicine ladder
    of the cities needs and the article gets wrong for it -- the kit
    «Эгоист» (6904), whose 0.01 G made the gold kit of tier 0_3 cheaper a
    use than the afro food and water it stands beside (2026-10-12). Laid
    after the article, key by key, so the rest of the article stands; a
    type without an article takes nothing from here. Each record says why.
    Loaded like the wiki tables: unreadable means no start.
    """
    global _HEAL_OVER_ARTICLE
    if _HEAL_OVER_ARTICLE is None:
        _HEAL_OVER_ARTICLE = {int(k): v for k, v in
                              _load_wiki(HEAL_MANUAL_PATH, "over_article").items()}
    return _HEAL_OVER_ARTICLE


def coldarm_manual():
    """type_id -> designed ss_si_coldarm fields (data/coldarm_manual.json).

    Unlike the medicines of heal_manual, these types have a wiki table; it
    just leaves out what a stall needs -- the level-0 Булыжник has no price
    and a strike for 0 action points, which is a free swing without end. So
    the file fills holes (_holes) instead of standing in for a table, and
    says in each record which numbers are ours. Loaded like the wiki tables.
    """
    global _COLDARM_MANUAL
    if _COLDARM_MANUAL is None:
        _COLDARM_MANUAL = {int(k): v for k, v in
                           _load_wiki(COLDARM_MANUAL_PATH, "items").items()}
    return _COLDARM_MANUAL


def loot_manual():
    """type_id -> the numbers of a hand-dropped thing (the "items" of
    data/loot_manual.json): the Nubian mine's gold sand and emeralds, and
    the gold ingots of 1, 5 and 10 ounces.

    Recovered, unlike heal_manual's: each record is its wiki article's own
    figures, which data/items_wiki.json lacks because the article writes
    them as sections the extractor does not read (Золотой песок) or carries
    an icon named after no type (Небольшие изумруды, the ingots) -- but
    for the ingots' afro price, which the file designs out of the
    article's gold one and says why (GOLD_INGOTS lays both). Laid over the
    frame like a heal_manual record, and like one only where the wiki has
    no table of its own. drop_on_death rides along for combat.drops_on_death and,
    being no key of any frame, stays off the wire. Loaded like the wiki
    tables: unreadable means no start.
    """
    global _LOOT_MANUAL
    if _LOOT_MANUAL is None:
        _LOOT_MANUAL = {int(k): v for k, v in _load_wiki(LOOT_MANUAL_PATH, "items").items()}
    return _LOOT_MANUAL


def _holes(rec, fix):
    """The part of a hand-made record that fills what a wiki table leaves out.

    A key the table gives a positive value for stays the table's, and a
    price stays out altogether when the table names one in either currency:
    an afro price laid next to the wiki's gold one would be an item priced
    twice, which the client buys for gold and the server buys back for afro.
    """
    rec = rec or {}
    has = lambda k: _number(rec.get(k)) and rec[k] > 0
    priced = has("cost") or has("g_cost")
    return {k: v for k, v in fix.items()
            if not has(k) and not (priced and k in ("cost", "g_cost"))}


def _orig_described():
    """Type ids the original string table has a description for."""
    global _ORIG_DESCRIBED
    if _ORIG_DESCRIBED is None:
        _ORIG_DESCRIBED = frozenset(orig_texts.item_descs())
    return _ORIG_DESCRIBED


def links():
    """(page title -> type ids of its standard (A) variants,
    page title -> type ids of every variant, type_id -> page titles), from
    data/wiki_links.json with candidate links below LINK_CONFIDENCE left out."""
    global _LINKS
    if _LINKS is None:
        pages, by_type = _load_wiki(WIKI_LINKS_PATH, "pages", "by_type")
        standard, every, columns = {}, {}, {}
        for title, page in pages.items():
            a_ids, all_ids = [], []
            for link in page.get("links", []):
                if link.get("confidence", 0) < LINK_CONFIDENCE:
                    continue
                a_ids += (link.get("variants") or {}).get("A", [])
                all_ids += link.get("type_ids", [])
                # Ammunition is linked calibre-wide, one id per quality
                # column, and a stall names the column it sells.
                for col, ids in (link.get("by_column") or {}).items():
                    columns.setdefault(title, {})[col] = list(ids)
            if all_ids:
                # A page with no (A) column at all -- a gold-only item, say --
                # stands for whatever it lists.
                standard[title] = _unique(a_ids or all_ids)
                every[title] = _unique(all_ids)
        _LINKS = (standard, every, {int(k): v for k, v in by_type.items()},
                  columns)
    return _LINKS


# A stall lists a round by its page and the quality column: "0.45 калибр СТ".
# "(OLD)" marks the pre-patch copy of a round the wiki kept a single page for,
# and names the same column.
_OLD = re.compile(r"\s*\(OLD\)")


def resolve_stock_title(title):
    """Type ids for one line of a trader's list, the column suffix included.

    resolve_title answers for a page; this also answers for "<page> <column>",
    which is how the wiki's stock lists name a single quality of a round.
    """
    ids = resolve_title(title)
    if ids:
        return ids
    columns = links()[3]
    words = _OLD.sub("", title).split()
    for k in (1, 2):
        if len(words) <= k:
            break
        page, col = " ".join(words[:-k]), " ".join(words[-k:])
        got = columns.get(page, {}).get(col)
        if got:
            return list(got)
    return []


def _unique(ids):
    out = []
    for i in ids:
        if i not in out:
            out.append(i)
    return out


def resolve_title(title, all_variants=False):
    """Type ids behind a wiki page title, or [] when the page is not linked.

    The standard variants by default -- what a stall sells and a quest
    asks for; all_variants adds the gold and premium copies, for the list
    of rounds a gun chambers.
    """
    return list(links()[1 if all_variants else 0].get(title, []))


# Stock order on the wire: guns first, rounds last, the rest between, so a
# stall opens on its wares and the client's index-based purchase keeps the
# head of a gunsmith's list a firearm.
_STOCK_ORDER = {FIRE_ARM: 0, COLD_ARM: 1, WEAR: 2, HEAL: 3, TRASH: 4, TROPHY: 5, AMMO: 6}


def stock_table():
    """trader type_id -> type ids on sale, built once.

    The designed table (STOCK) is the base for the stalls it names and the
    wiki (data/trader_stock_wiki.json) extends it; every other trader in the
    wiki list sells what its page lists. A title the linker never tied to a
    type id is logged once and left out rather than guessed.
    """
    global _STOCK
    if _STOCK is None:
        table = {t: list(ids) for t, ids in STOCK.items()}
        unresolved = {}
        for key, rec in _load_wiki(WIKI_STOCK_PATH, "by_type").items():
            trader = int(key)
            goods = []
            for title in rec.get("items", []):
                ids = [i for i in resolve_stock_title(title) if i in catalogue()]
                if not ids:
                    unresolved.setdefault(rec.get("npc", key), []).append(title)
                    continue
                goods += ids
            if not goods:
                continue
            base = table.get(trader, [])
            extra = [i for i in _unique(goods) if i not in base]
            extra.sort(key=lambda i: _STOCK_ORDER.get(root_of(i), 4))
            if base:
                # keep the guns of the designed stall ahead of the new rounds
                guns = [i for i in base if root_of(i) == FIRE_ARM]
                rest = [i for i in base if root_of(i) != FIRE_ARM]
                new_guns = [i for i in extra if root_of(i) == FIRE_ARM]
                new_rest = [i for i in extra if root_of(i) != FIRE_ARM]
                table[trader] = guns + new_guns + rest + new_rest
            else:
                table[trader] = extra
        for npc, titles in sorted(unresolved.items()):
            log.warning("stock: %s: %d wiki titles without a type id, left out: %s",
                        npc, len(titles), ", ".join(titles))
        _STOCK = table
    return _STOCK


def root_of(type_id):
    """Root class of a type, or None when the client has no such type."""
    entry = catalogue().get(item_templates.source_type(type_id))
    return entry[0] if entry else None


def params_of(type_id):
    """The static fields of a type as one dict, or None. What ss_si_* sends,
    read back here for prices, weight, clip size and slot."""
    info = static_info(type_id)
    return info[1] if info else None


def first_mode(fire_mods):
    """The first fire mode that is switched on. cur_mode must name one: the
    client reads fire_costs[cur_mode] and refuses to shoot on undefined."""
    for i, burst in enumerate(fire_mods):
        if burst:
            return i
    return 0


def _common(type_id, name, root, price, weight):
    return dict(
        type=type_id,
        name=STRING_ID_OFFSET + type_id,   # string id, not the item id
        desc="",
        vis=0, weight=weight, tech_dif=1, exchang=1,
        # No bg_p_cost here. Trade.buy switches to UPD_BGPOINTS_BUY the moment
        # the field is defined and numeric -- zero included -- so a 0 sent
        # "for completeness" turned every purchase into one for battleground
        # points, which the server then refused. Items actually priced that
        # way set the key themselves.
        cost=price, g_cost=0,
        # A trade pack of one. The client divides the price by this, so leaving
        # it out makes the shop show an undefined price rather than no price.
        sell_num=1,
        repair_mod=1, sell_mod=1, premium=0,
        quest=0, need_pvp_rep=0,
        action_map=0)


# The gold ingots of 1, 5 and 10 ounces (New_Gold_Ingot_1/_5/_10, texts.xml
# 7636-7641), by what each is worth in hundredths of an ounce: the articles'
# «Базовая цена 1 G / 5 G / 10 G». An ingot carries both prices. Its g_cost
# is that worth, for which Мортимер sells it (data/npcs.json 1188, the
# owner's of 2026-10-09): the shipped client buys anything with a g_cost for
# gold (Trade.buy sends UPD_BUY_GOLD) and the stall draws the gold price
# (ItemContainer, showPriseInGold). Its cost is the same worth in afro at
# the one rate (progression.GOLD_TO_AFRO_RATE), which keeps it loot: a
# corpse's bag holds nothing without an afro price (mobs.droppable), and it
# falls off a dead player like any loot (combat.gold_item answers no for
# every ingot). A stall pays SMOD of the afro price, less than c_ga gives
# for the same ounces and less than Мортимер's cashing (0.95, 4.95, 9.95
# ounces) or Джеррах's ounce for each of the valley boss's ingots; and no
# stall sells one for afro (Inventory.buy), which would turn afro into gold.
GOLD_INGOTS = {7620: 100, 4796: 500, 4797: 1000}

# Things a table prices in both currencies that are sold for gold alone:
# their afro price is dropped from the frame. The gold lottery's ticket
# (1333; its article: 500 afro or 0.5 G) buys prizes priced in gold -- five
# expansive rounds (quests.json 309) -- and for 500 afro it would turn afro
# into five times as much gold at the one rate (fifty before the rounds fell
# to a hundredth, GOLD_AMMO_ROUND). DESIGNED (2026-09-28); take a type out to
# sell it for both again.
#
# So is the gold line's own blueprint, «Урон и размер обоймы» of the (G)
# guns (bpg_damage_25_gold_lvl4..20, objects.xml 37664-37680; the upgrade
# rows of data/questgen_weaponcraft.json line "G" ask 37665-37668): its
# article prices it in both, 6 000 afro or 1.50 G at level 5, and afro
# bought a gold gun's upgrade. The owner's gold line is paid in gold
# (2026-09-28). Gold alone, it is a gold thing (combat.gold_item): it never
# falls off a body, and a stall does not buy it (inventory.SELL_GOLD_ONLY).
# The blueprints both lines share (bpg_damage_lvl2 ...) and the afro line's
# own (bpg_damage_25_afro_*) keep both prices.
#
# So are the gold things Абри's stalls sell whose articles no record of
# data/items_wiki.json carries (their icons are named after no type,
# data/build_orig_items.py rule 7k), at their articles' gold prices, in
# hundredths of an ounce (ARTICLE_GOLD_PRICE): the gold lottery's tickets
# «Лотерейный билет (G)(10)» and «(G)(12)», 2 G and 2.5 G (1000 and 1700
# afro beside them, which would buy gold prizes for afro, as 1333's), and
# Говард Хаксли's coupons «Купон на 20 / 300 / 5000 патронов», 0.1 G, 1 G
# and 10 G (their articles name no afro price). A coupon is the wiki's
# discount: 5000 rounds of ЭК cost 50 G a pack at a time (GOLD_AMMO_ROUND)
# and 10 G by the coupon -- gold leaving the game all the same, since no
# stall pays gold for rounds. RECOVERED prices (2026-10-12). And Донгола's
# gold lottery's ticket «Лотерейный билет (G)(14)» (712, the black market),
# 3 G, its article's, gold alone as its Абри twins' (2400 afro beside it in
# the article), RECOVERED (2026-10-13).
#
# And Абу-Хамед's (2026-10-14, the owner's «сделай потом абу хамед в таком
# же формате»), RECOVERED, each its article's gold price and gold alone:
# the gold lottery's (742, the pier 446) «Лотерейный билет (G)(16)»,
# «(G)(18)», «(G)(19)», 3 G, 3.5 G and 4.5 G (3000, 3700 and 4730 afro
# beside them in the articles, the plain tickets' prices); the bus tickets
# Bus ticket prices match the direct fares in quests 276 and 277.
GOLD_LINE_BLUEPRINTS = frozenset(range(37664, 37681))
ARTICLE_GOLD_PRICE = {2649: 200, 2650: 250,           # DnLoteryKey_g_9_10, _g_11_12
                      2651: 300,                      # DnLoteryKey_g_13_14
                      2654: 300, 2655: 350, 3575: 450,  # AhLoteryKey_g_15_16, _17_18, _19_19
                      1567: 5, 1639: 1,             # ah_ticket, ah_dongola_ticket_g
                      3826: 150,                      # Owner: two-hour scanner, 1.50 G (2026-11-26).
                      # Plus is the stronger dose above MK IX. Scale its
                      # price by the bonus, rounded up to the next 0.05 G.
                      4935: 200, 4936: 220, 4956: 220,  # Salus MK IX/+, Anesthetic +
                      6294: 10, 6295: 100, 6296: 1000}  # kupon_ammo_20, _300, _5000
GOLD_PRICE_ONLY = frozenset({1333}) | GOLD_LINE_BLUEPRINTS | frozenset(ARTICLE_GOLD_PRICE)

# The price of a gold round, in hundredths of an ounce a ROUND: the owner's
# «цену патронам снизь до 0.01 голды (которые голдовые)» (2026-09-28). A
# round is gold when it is priced in gold alone and is not premium
# (gold_round). Ordinary supply keeps (G) ЭК, ББ, ШК and the prison's (Q) ОТ.
# Paused СБ retain their historical price on owned stacks; availability is
# controlled separately and must never confiscate them. The premium КС
# (_KS_P) keep their price, out of the game with every premium thing
# (premium), and so do the few priced in both, which no stall stocks but
# the 9мм даренные, already a hundredth a round. It replaces the wiki's
# columns, 10 hundredths a round (a pack of 20 at 2 G) for ЭК, ББ, ОТ and
# ШК and 20 (4 G a pack) for СБ:
# a pack is now 20 hundredths, 0.20 G, and 5000 rounds 50 G. A hundredth is
# the least a round can cost at all -- Ammo.initialize rounds the pack's
# g_cost over sell_num to whole hundredths -- and it is nearer the original
# than the columns were: its own gift lists offer «Купон на 500 патронов
# [G]» as the alternative to «Слиток 1 унция золота» (texts.xml 26121). On
# the wire g_cost is the pack's price (_overlay), so a pack of sell_num
# rounds is GOLD_AMMO_ROUND * sell_num; Ammo.initialize divides it back to
# 1 a round, the tooltip's «Базовая цена: 0.01 G», and the stall's
# «Сколько штук купить?» asks n hundredths for n rounds (inventory.buy_price).
GOLD_AMMO_ROUND = 1


@lru_cache(maxsize=None)
def scanner_quantity_item(type_id):
    """Cheap afro trash and ammunition; valuables use probability instead."""
    import mortimer
    root, name = catalogue().get(type_id, (None, ''))
    if (root not in (TRASH, AMMO) or name.startswith('ValuableLoot_LvL_')
            or type_id in mortimer.VALUABLES or type_id == mortimer.SAND):
        return False
    si = params_of(type_id) or {}
    return bool(si.get('cost') and not (si.get('g_cost') or si.get('quest')))


def scanner_rare_multiplier(scanner):
    """The scanner's probability bonus for valuables and equipment is at most x2."""
    return min(2, max(1, scanner))


def scanner_quantity_multiplier(type_id, scanner):
    """Apply the quantity bonus once to both trash and ammunition."""
    return scanner if scanner_quantity_item(type_id) else 1


def gold_round(p):
    """Whether a frame of rounds is gold ammunition (GOLD_AMMO_ROUND)."""
    return p.get("g_cost", 0) > 0 and not p.get("cost") and not p.get("premium")


# The afro price of a thing whose wiki record is another article's. The
# Вади-Хальфа lottery's own ticket, LoteryKey 1307 («Лотерейный билет [8]»,
# texts.xml 6918; what the lottery man 662 sells and «Лотерея Вади-Хальфы
# (0-9)» takes), carries the record of «Билет в Вади Хальфу», a train
# ticket's article that borrowed LoteryKey.png (data/wiki_links.py links
# by icon), and with it that ticket's 400 afro; its own article,
# «Лотерейный билет (8)» -- seller «Лотерейщик», quest «Лотерея
# Вади-Хальфы (0-9)» -- says 500. RECOVERED (2026-09-28).
#
# And of the afro things Абри's stalls sell that have an article and no
# record (their icons are named after no type, data/build_orig_items.py
# rule 7k), so that the designed frame's 10 afro stood: the bus tickets
# «Билет в Абри из Вади Хальфы» 100 and «Билет в Вади Хальфу из Абри» 150
# (Хассир's and Луиджи's), the lottery tickets «Лотерейный билет (10)» 1000
# and «(12)» 1700, and the junkyard's twelve tools, 100 each («Все по 100
# афро», МакКэндлесс; the articles «Паяльная лампа», «Молоток геолога» ...
# say the same). RECOVERED (2026-10-12). The gypsum, wire and bandages
# Одноухий sells for Марис Дамбис's chain have no article and no price in
# the original: 50 afro each, DESIGNED -- a bandage's worth (Бинт
# Обыкновенный 61), so the chain's errand costs 150.
#
# And of Донгола's (2026-10-13): «Билет в Абри из Донголы» 110, Нур-ад-Дин's
# (his article's), and «Лотерейный билет (14)» 2400, the lottery man 663's
# -- RECOVERED; «Билет в Донголу из Абри», Луиджи's, 100, DESIGNED: its
# article says 200, and Луиджи takes 100 afro for the same ride (texts.xml
# 46966, data/quests.json 275), so a ticket at 200 nobody would buy. In Абри
# no ticket costs more than its ride either (6544 100 against 100, 6545 150
# against 400).
#
# And of Абу-Хамед's (2026-10-14): Муамар's (741, the pier 446) «Лотерейный
# билет (16)» 3000, «(18)» 3700 and «(19)» 4730, their articles' --
# RECOVERED.
CRAT_TOOLS = (7025, 7026, 7027, 7028, 7029, 7036, 7037, 7038, 7039, 7040, 7041, 7042)
OWN_ARTICLE_PRICE = {1307: 500,
                     5268: 50000,  # Meteorite shards: 35,000 Afro at the ordinary 70% buyback.
                     4934: 84000,                   # Salus MK IX above MK VIII
                     6544: 100, 6545: 150,          # ticket_WH_to_Abri, ticket_Abri_to_WH
                     6546: 100, 6547: 110,          # ticket_Abri_to_DN, ticket_DN_to_Abri
                     2646: 1000, 2647: 1700,        # DnLoteryKey_9_10, _11_12
                     2648: 2400,                    # DnLoteryKey_13_14
                     2652: 3000, 2653: 3700,        # AhLoteryKey_15_16, _17_18
                     3574: 4730,                    # AhLoteryKey_19_19
                     5740: 50, 5741: 50, 5742: 50}  # qGypsum_2012, qWire_2012, qBandages_2012
OWN_ARTICLE_PRICE.update((t, 100) for t in CRAT_TOOLS)

# Things a quest hands out for free that no stall may pay for, though the
# wiki prices them: they go with no price (cost 0), so Inventory.sell refuses
# them as it refuses the corn and the flour they are made of. The server
# keeps no "sellable" flag of its own (the wiki's «Допустимость продажи: Нет»
# is not read, UNDONE «Зафиксированные умолчания Абри», 38); where the thing
# is free, a price would be a tap. «Кукурузный хлеб» (3914), the bread of
# Абри's corn chain (480 and 482, level 0, in peaceful places): its article
# says 5000 afro and «Допустимость продажи: Нет»; at 5000 a stall paid 3500 a
# loaf, two loaves a character, and a fresh character's errands made about
# 6700 afro (the owner's Абри, 2026-10-12; RECOVERED: the article's own
# rule). It keeps its use: strength and dexterity +1 for an hour, two bites.
# Bagira's usable Bone Knife, not the separate ritual quest object 3944.
# The lab's daily equipment part cannot be pooled from other characters.
# Classic UFO forms only; later Impulsoverter/event aliases are separate items.
# Owner, 2026-12-02: the initial knife and every transformed form are
# personal, unsellable and retained on death. Keep repair prices intact.
EMITTER_KNIFE = 1547
EMITTER_HEALER = 1572
PERSONAL_EMITTERS = frozenset((EMITTER_KNIFE, 1569, 1570, 1571, EMITTER_HEALER))
# All five Transmutation figures are personal quest loot after pickup.
# The explicit overlay takes precedence over inconsistent historical wiki flags.
TRANSMUTATION_FIGURES = frozenset((4167, 4302, 4790, 4791, 4792))
PERSONAL_EQUIPMENT = PERSONAL_EMITTERS | frozenset((prototype.WEAPON, FROST_HAT)) | ZUBERI_EQUIPMENT
PERSONAL_QUEST_REWARDS = (frozenset({3941, 5736, quests.LABORANT_PART}) | new_year.PERSONAL
                          | PERSONAL_EQUIPMENT | frozenset(personal_loot.POUCHES))
QUEST_GIFTS_UNSOLD = frozenset({3914, quests.LABORANT_PART})

# Things a quest asks for that fall only for it (mobs.QUEST_TIER) and that the
# wiki prices for a stall: no price either (cost 0). «Алмаз» (5545), the
# fare Гатера takes for «Отправиться к X» (data/quests.json 949-953): the Dark
# Mine's miners (930, 931) drop it at 0.1 while a quest of one who hurt them
# asks for it, and his bag holds fewer than it asks. The bag sets the bound:
# «Отправиться к X» is repeatable, a way that takes no place in the journal,
# and its taker who never picks a diamond up keeps it asking.
# At the article's 100 000 a stall paid 70 000 a diamond, some 7 000 afro a
# miner's kill against some 360 for any other creature of 16-20, with no
# ceiling but the miners' respawn -- a tap past the bosses' gold (the owner's
# Абу-Хамед, 2026-10-14, DESIGNED; abuhamed/DESIGN.md 9 named this lever).
# The shipped client refuses the sale by itself on cost 0 (TradeInterface.
# checkSellItem: «Вы не можете продать некоторые предметы», see inventory.
# SELL_GOLD_ONLY). The fare, the drop (mobs.quest_droppable asks no price),
# the barter and the post are as before; the auction takes no thing without
# an afro price (its commission is a share of that price, as its window
# shows it), so diamonds change hands by barter and by post.
QUEST_FARES_UNSOLD = frozenset({5545})

# The miner's clothes «Шахтерская одежда» (5181) sells: Вади-Хальфа's
# helm_..boots_minecraft_U_LVL_WH_A_mod00 34480-34484 and their gold copies
# 34490-34494, named and described by the original (texts.xml 22856-22875,
# data/build_orig_items.py rule 7h). Neither the wiki nor the original has a
# number for them, so each piece takes those of the same slot of the owner's
# Колонист[2] (data/sets.json 11167 for A, 11169 for G): armour, wear,
# weight, price -- afro for A, gold for G --, what it asks and what it adds;
# and nothing of the set itself: a miner's piece is in none (set_type 0) and
# counts towards no set bonus. DESIGNED (2026-09-28): work clothes a rung
# above the refugee's rags, at a price the ladder already asks, following
# the owner's numbers of that rung if he moves them.
MINER_WEAR = {first + k: sets.SETS[like]["members"][slot]
              for first, like in ((34480, 11167), (34490, 11169))
              for k, slot in enumerate(sets.SLOTS)}

# The developers left themselves a weapon: objects.xml carries type 1534 under
# the name admin_gun, in no trader's stock and in no location's spawns. It is
# given the numbers that name implies, so a tester can settle a fight without
# arguing with the balance. Ours, and openly so; nothing sells it.
ADMIN_GUN = 1534

# All PMM variants use the same ten-round magazine.
# Capacity is type metadata, so existing instances get the same limit.
PMM_CLIP_SIZES = {7055: 10, 7056: 10, 7057: 10, 7058: 10}

# Ordinary collectible KS-12 baseline, owner decision 2026-10-27:
# Keep x2 of the original AP cost, except level 5 -> 32 and level 9 -> 27.
# Two shots + one A combat bandage + five steps are a MINIMUM guarantee
# in a full nearest-lower A set at that weapon level, without AP regen.
# Only lower a prior cost when that minimum would not fit (levels 4/6/7).
# Fixed per-type costs, NOT a fee recalculated from each player's gear.
# Named/clan copies keep their own baseline. The 2026-11-24 reduction
# applies to every KS-12 below, including the costs sent to the client.
KS12_FIRE_COST_PERCENT = 95  # All KS-12 copies; nearest integer, halves round up.
KS12_FIRE_COSTS = {
    7072: 31, 7073: 32, 7074: 33, 7075: 36, 7076: 24,
    7077: 27, 7078: 38, 7079: 38, 7080: 46, 7070: 46, 7081: 46,
}

ADMIN_OVERRIDES = {
    ADMIN_GUN: dict(
        # One action point a shot, the whole clip in a burst if wanted.
        fire_costs=[1, 1, 1],
        fire_times=[200, 200, 200],
        fire_mods=[1, 3, 9],
        h_damage_min=[999, 999, 999],
        h_damage_max=[999, 999, 999],
        st_damage_min=[99, 99, 99],
        st_damage_max=[99, 99, 99],
        # Reaches across any location and never misses for spread: a
        # scatter of 0.01 over 64 hexes stays inside the target at any
        # distance a location has (combat.cone_of); the client divides by
        # target_size, so it may be small but never zero.
        max_range=[64, 64, 64],
        opt_range=[1, 1, 1],
        end_opt_range=[64, 64, 64],
        target_size=[0.01, 0.01, 0.01],
        piercing=[99, 99, 99],
        clip_size=99,
        reload_time=200,
        reload_cost=1,
        max_break_abs=9999,
        weight=100,
        cost=0,
        # Takes the rounds a starting pistol takes, so /give 6092 feeds it.
        comp_array=[AMMO_9MM[0], AMMO_9MM[1], AMMO_9MM[2]],
    ),
}


_GOLD_NAME = re.compile(r"(?:^|_)(?:G|g|gold|Gold|GOLD)(?:_|$)")
_CURRENCY_NAMES = None


def _positive_price(rec, key):
    value = rec.get(key)
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0


def gold_item_fields(type_id, params):
    """Classify a completed frame without recursively requesting static_info.

    Shared by death rules and ordinary repair. Written prices override a
    guessed frame's internal name; the original explicit G label is retained.
    """
    global _CURRENCY_NAMES
    type_id = int(type_id)
    if type_id in GOLD_INGOTS:
        return False
    if _positive_price(params, 'g_cost') and not _positive_price(params, 'cost'):
        return True
    if _CURRENCY_NAMES is None:
        _CURRENCY_NAMES = orig_texts.item_names()
    if '(G)' in (_CURRENCY_NAMES.get(type_id) or ''):
        return True
    for rec in (wiki().get(type_id), sets.item(type_id), heal_manual().get(type_id),
                loot_manual().get(type_id), coldarm_manual().get(type_id), ADMIN_OVERRIDES.get(type_id)):
        if rec and (_positive_price(rec, 'cost') or _positive_price(rec, 'g_cost')):
            return False
    entry = catalogue().get(type_id)
    return bool(entry and _GOLD_NAME.search(entry[1]))


def static_info(type_id):
    """Everything the client needs to describe one item type.

    Returns (command, params) or None when the type is unknown. The frame is
    the designed one, with the wiki's numbers laid over it where the wiki
    has a table for this type (see _overlay), or the hand-made numbers of
    data/heal_manual.json or data/loot_manual.json where it has none;
    data/coldarm_manual.json then
    fills what a cold arm's table leaves out (_holes). A piece of a set
    takes the numbers of data/sets.json last: the owner's file for the whole
    ladder of a set, which a wiki table of the old system has no say in.
    """
    if type_id in HEAD_SOUVENIRS:
        fields = _common(type_id, catalogue()[type_id][1], WEAR, 1500, 10)
        fields.update(desc=DESC_ID_OFFSET + type_id, armor_class=0, slot_type=SLOT_HEAD, max_break_abs=500, set_type=0,
                      need_attribs_m=1 << progression.CONSTITUTION, need_attribs=[HAT_CONSTITUTION])
        if type_id == FROST_HAT:
            fields.update(exchang=0, sell_mod=0)
        return SI_COMMAND[WEAR], fields
    if type_id in new_year.BAG_USE_ITEMS:
        # Both clients expose backpack use for HEAL. No healing or target action:
        # inventory.ss_use consumes the exact instance in the reward transaction.
        import ny27_gift_budget
        gift = type_id in new_year.TREE_GIFTS
        gold = new_year.CERT_PRICE if type_id == new_year.CERTIFICATE else ny27_gift_budget.PRICES.get(type_id, 0)
        cmd, base = static_info(39679)
        return cmd, dict(base, type=type_id, name=STRING_ID_OFFSET + type_id,
                         desc=DESC_ID_OFFSET + type_id, weight=0, cost=0, g_cost=gold,
                         exchang=int(gift), quest=int(not gift), sell_mod=0,
                         action_map=ACT_USE_IDLE, use_count=1, max_count=1,
                         min_h_rest=0, max_h_rest=0, min_st_rest=0, max_st_rest=0,
                         heal_time=0, heal_cost=0, effects=[], effects_prob=[])
    if type_id in new_year.PARCELS:
        source = new_year.PARCELS[type_id][0]
        cmd, base = designed_info(type_id) if source == type_id else static_info(source)
        return cmd, dict(base, type=type_id, name=STRING_ID_OFFSET + type_id,
                         desc=DESC_ID_OFFSET + type_id, cost=0, g_cost=0,
                         exchang=0, quest=1,
                         max_count={new_year.MANDARIN: new_year.MANDARIN_COUNT, new_year.STOLEN_GIFT: 1000,
                                    new_year.BANANA: new_year.BANANA_COUNT, new_year.SNOWFLAKE: 1000,
                                    new_year.YAGA_KEY: new_year.YAGA_KEY_COUNT}.get(type_id, 1),
                         weight=250 if type_id == new_year.BANANA else 0,
                         action_map=base.get("action_map", 0))
    dose = new_year.DOSES.get(type_id)
    if dose:
        cmd, base = static_info(dose.base)
        import effects
        fields = dict(base, type=type_id, name=STRING_ID_OFFSET + type_id,
                      desc=DESC_ID_OFFSET + type_id, cost=dose.afro, g_cost=dose.gold,
                      exchang=0, quest=1, use_count=1, max_count=1,
                      buff_level=0,
                      bonus_act_time=dose.minutes * 60, effects=[effects.FIRST + type_id])
        if type_id == new_year.FROZEN_TIME:
            fields.update(weight=10)
        if dose.stat == 'ice':
            fields.update(bonus_hp=dose.value, bonus_st=70)
        elif dose.stat in new_year.ATTRIBUTES:
            for stat in new_year.ATTRIBUTES:
                fields[stat + '_bonus'] = dose.value if stat == dose.stat else 0
            fields['bonus_attribs_m'] = 1 << new_year.ATTRIBUTES.index(dose.stat)
            fields['bonus_attribs'] = [dose.value]
        elif dose.stat in ('hp', 'sp', 'od'):
            fields['bonus_' + ('st' if dose.stat == 'sp' else dose.stat)] = dose.value
        return cmd, fields
    if item_templates.contains(type_id):
        info = item_templates.static_info(type_id)
        if root_of(type_id) == HEAL:
            import effects
            if effects.definition(type_id) is not None:
                info[1]['heal_time'] = 0
        return info
    personal = residence_gear.personal_source(type_id)
    if personal is not None:
        # Clone the finished frame: repair and weapon modifiers have already
        # been applied once to the public model.
        from copy import deepcopy
        command, params = static_info(personal)
        params = deepcopy(params)
        params.update(type=type_id, name=STRING_ID_OFFSET + type_id,
                      cost=0, g_cost=0, quest=1, exchang=0, premium=1)
        return command, params
    modification = residence_gear.MODIFICATIONS.get(type_id)
    upgrade = craft.level18_upgrades().get(type_id) or craft.festival_upgrades().get(type_id)
    if modification is not None or upgrade:
        # Apply effects once to the finished playable base, preserving its tier.
        base, effect = upgrade or (modification['base'], modification['effect'])
        from copy import deepcopy
        import repair_policy
        command, params = static_info(base)
        params = deepcopy(params)
        craft._apply(params, effect)
        # Archive Mod tables specify capacities and geometry, not an extra
        # damage effect on accuracy upgrades. Inactive modes remain untouched.
        if type_id in (26174, 25559):
            params['clip_size'] = 100
        if type_id in (25148, 26175):
            for m, scatter in enumerate((2.2,) if type_id == 25148 else (2.7, 3.3, 14.9)):
                reach = params['max_range'][m] = params['max_range'][m] + 1
                params['target_size'][m] = round(scatter * reach / 100, 4)
        # Restored variants return early, before the ordinary range overlay.
        import battle_balance
        for key in ('opt_range', 'end_opt_range'):
            override = battle_balance.equipment_changes().get(type_id, {}).get(key)
            if override is not None:
                params[key] = list(override)
        params.update(type=type_id, name=STRING_ID_OFFSET + type_id)
        if type_id in _orig_described():
            params['desc'] = DESC_ID_OFFSET + type_id
        if modification:
            params['repair_cost'] = repair_policy.residence_valuation(modification['gold'])
        return command, params
    if type_id in personal_loot.POUCHES:
        from copy import deepcopy
        command, params = static_info(personal_loot.POUCHES[type_id])
        params = deepcopy(params)
        params.update(type=type_id, exchang=0, sell_mod=0, gold_trade_restricted=1)
        return command, params
    info = designed_info(type_id)
    if info:
        rec = wiki().get(type_id)
        if rec:
            _overlay(type_id, info[1], rec)
            # A medicine's number the cities' ladder overrules (heal_over_article).
            over = heal_over_article().get(type_id)
            if over:
                _overlay(type_id, info[1], over)
        elif type_id in heal_manual():
            _overlay(type_id, info[1], heal_manual()[type_id])
            # A designed record has no wiki text to show; the original's
            # description, where the game had one, is already under this
            # id in names.ALL (names.ORIG_ITEM_DESCS).
            if type_id in _orig_described():
                info[1]["desc"] = DESC_ID_OFFSET + type_id
        elif type_id in loot_manual():
            _overlay(type_id, info[1], loot_manual()[type_id])
            # The same: the original's description, where it has one, is
            # under this id in names.ALL (names.ORIG_ITEM_DESCS).
            if type_id in _orig_described():
                info[1]["desc"] = DESC_ID_OFFSET + type_id
        # The weapon craft's things (craft.lay_frame): a modified gun with no
        # table of its own takes its base's and its blueprint's effect, a
        # blueprint with no price its level's.
        craft.lay_frame(type_id, info[1], rec)
        if craft.blueprint_line(type_id) or type_id in craft.upgrade_blueprints():
            info[1]["desc"] = DESC_ID_OFFSET + type_id
        fix = coldarm_manual().get(type_id)
        if fix:
            _overlay(type_id, info[1], _holes(rec, fix))
            # Without a table there is no wiki text; the original's, as for
            # the medicines above.
            if not rec and type_id in _orig_described():
                info[1]["desc"] = DESC_ID_OFFSET + type_id
        piece = sets.item(type_id)
        if piece:
            _overlay(type_id, info[1], piece)
            # Its description is the file's own or else the original's;
            # either is under this id in names.ALL (names.SET_ITEM_DESCS,
            # names.ORIG_ITEM_DESCS).
            if sets.described(type_id) or type_id in _orig_described():
                info[1]["desc"] = DESC_ID_OFFSET + type_id
        # A miner's piece: the numbers of its rung's piece (MINER_WEAR), the
        # original's words (names.ORIG_ITEM_DESCS).
        like = MINER_WEAR.get(type_id)
        if like:
            _overlay(type_id, info[1], sets.item(like))
            if type_id in _orig_described():
                info[1]["desc"] = DESC_ID_OFFSET + type_id
        # A reworked piece of the owner's ladder (mod01-mod10: its rung's
        # numbers stepped up, its set) or a clothing cheque (its price):
        # setcraft.py's, with its words (names.SETCRAFT_STRINGS; a reworked
        # piece's description is its rung's, setcraft.desc_of).
        import setcraft                    # late: setcraft imports this module
        reworked = setcraft.record(type_id)
        if reworked:
            _overlay(type_id, info[1], reworked)
            desc = setcraft.desc_of(type_id)
            if desc:
                info[1]["desc"] = desc
        # A trophy changes hands (trophies.py): the game's own template, the
        # wiki's "Описание трофея", says «Допустимость обмена: Да» and
        # «Допустимость продажи: Нет», and the auction has a «Трофеи»
        # category. Each trophy's article lists "Допустимость обмена" twice,
        # Да and then Нет -- the second is the sale row under the wrong
        # label -- and the table took the last. Selling one to a trader is
        # refused whatever this says (Inventory.sell).
        if root_of(type_id) == TROPHY:
            info[1]["exchang"] = 1
        if type_id in TRANSFERABLE_MANUALS:
            info[1]["exchang"] = 1
        # A simple object is nothing but its name and its words: a dog's
        # fang, a quest's gun part, an ingot. One the wiki does not describe
        # takes the original's description where the game had one
        # (names.ORIG_ITEM_DESCS, data/build_orig_items.py rules 7d and 7e):
        # without this the table carried the text and no frame pointed at
        # it, so the tooltip stayed empty -- the valley's animal parts and
        # quest things, the 1- and 10-ounce ingots. Every other root keeps
        # the rule above (a wiki or hand-made record first), UNDONE.
        if root_of(type_id) == TRASH and not info[1].get("desc") \
                and type_id in _orig_described():
            info[1]["desc"] = DESC_ID_OFFSET + type_id
        # The ore and what the plant makes of it: price, weight, stack
        # (production.item_numbers).
        made = production.item_numbers(type_id)
        if made:
            info[1].update(made)
        blueprint_prices.apply(catalogue()[type_id][1], info[1])
        if type_id in ARTICLE_GOLD_PRICE:
            info[1]["g_cost"] = ARTICLE_GOLD_PRICE[type_id]
        if type_id in GOLD_PRICE_ONLY:
            info[1]["cost"] = 0
        if type_id in OWN_ARTICLE_PRICE:
            info[1]["cost"] = OWN_ARTICLE_PRICE[type_id]
        if type_id in TRANSMUTATION_FIGURES:
            # Personal collection after the first ordinary ground pickup.
            info[1].update(quest=1, exchang=0)
        if type_id in PERSONAL_QUEST_REWARDS:
            info[1]["exchang"] = 0
        if type_id in PERSONAL_EQUIPMENT or npc_buyback_forbidden(type_id):
            info[1]['sell_mod'] = 0
        if type_id in (5736, 2189):
            # Personal intermediates: Maris's stone and Jay's Cobra amulet.
            # Final quest equipment retains its independent trade/death rules.
            info[1].update(quest=1, exchang=0, cost=0, g_cost=0)
        if type_id in quests.BOER_PAPERS or type_id == quests.BERT_CERTIFICATE:
            # Personal papers/certificates stay with their owner after death.
            info[1].update(quest=1, exchang=0, cost=0, g_cost=0)
        if type_id == quests.BAR_VOUCHER:
            info[1].update(quest=1, exchang=0, cost=0, g_cost=0,
                           desc=DESC_ID_OFFSET + type_id)
        if type_id in PERSONAL_EMITTERS or type_id == EMITTER_KNIFE:
            info[1]["desc"] = DESC_ID_OFFSET + type_id
        import caravan_cargo
        if type_id in caravan_cargo.PACKS:
            info[1].update(quest=0, exchang=1, desc=DESC_ID_OFFSET + type_id,
                           weight=caravan_cargo.WEIGHTS[type_id])
        if type_id in QUEST_GIFTS_UNSOLD or type_id in QUEST_FARES_UNSOLD:
            info[1]["cost"] = 0
        # A gold ingot is worth its ounces: in gold, and in afro at the one
        # rate (GOLD_INGOTS).
        ounces = GOLD_INGOTS.get(type_id)
        if ounces:
            info[1].update(cost=ounces * progression.GOLD_TO_AFRO_RATE
                           // progression.GOLD_OUNCE, g_cost=ounces)
        # A gold round costs the owner's hundredth, the pack its rounds'
        # worth (GOLD_AMMO_ROUND).
        if root_of(type_id) == AMMO and gold_round(info[1]):
            price = 2 if catalogue()[type_id][1].endswith(('_EK_G', '_BB_G')) else GOLD_AMMO_ROUND
            info[1]["g_cost"] = price * info[1]["sell_num"]
        # Gift rounds must remain affordable through the ordinary client.
        if type_id == STARTER_ROUNDS:
            info[1].update(cost=AMMO_PACK, g_cost=0)
        # Owner's provision rebalance: the same grams are sent to the
        # client and used by inventory carry/purchase checks.
        if type_id in (333, 334):
            info[1]["weight"] = {333: 5000, 334: 2000}[type_id]
        # A thing a quest lends (quests.lent) is the quest's, not the
        # player's: the quest flag and no exchange, the two things the
        # stall, the barter, the post and the auction ask (Inventory.sell,
        # barter.tradable, mail.postable, Auction.create), and a death and
        # the ground ask quests.kept_on_death/not_on_ground. The client
        # files it with the quest things and will not post or barter it.
        # So is a thing that exists in certain places only, theirs
        # (events.kept, data/schedule.json keep_in: the prison's armbands).
        import events                   # late: it reads data/schedule.json
        if quests.lent(type_id) or events.kept(type_id):
            info[1].update(quest=1, exchang=0)
        # Existing machine-gun ladder: 16..20 require spec 0..4.
        # Owner, 2026-10-29: smuggled PKM 7051 again requires learned spec 0.
        # Ordinary/gold variants, modifications and other guns keep their
        # previous requirements, including a learned spec at level zero.
        if root_of(type_id) == FIRE_ARM:
            level = max(info[1].get("need_skills") or [0])
            requirement = None
            if info[1].get("weapon_type") == MACHINEGUN and 16 <= level <= 20:
                requirement = (6, level - 16)
            elif catalogue()[type_id][1].startswith('lamantin_shotgun_') and level >= 7:
                # The ordinary shotgun ladder through 12; KS-12 at 15 needs IV.
                requirement = (3, 1 if level == 7 else 2 if level < 10 else 3 if level < 15 else 4)
            if requirement is not None:
                spec, required = requirement
                mask = info[1].get("need_specs_m", 0) or 0
                bit = 1 << spec  # PersAttributes order.
                offset = (mask & (bit - 1)).bit_count()
                values = list(info[1].get("need_specs") or [])
                values.extend([0] * max(0, mask.bit_count() - len(values)))
                if mask & bit:
                    values[offset] = required
                else:
                    values.insert(offset, required)
                info[1].update(need_specs_m=mask | bit, need_specs=values)
        if type_id in PMM_CLIP_SIZES:
            info[1]["clip_size"] = PMM_CLIP_SIZES[type_id]
        if type_id in KS12_FIRE_COSTS:
            costs = list(info[1]["fire_costs"])
            costs[2] = KS12_FIRE_COSTS[type_id]
            info[1]["fire_costs"] = costs
        if catalogue()[type_id][1].startswith('lamantin_shotgun_'):
            info[1]['fire_costs'] = [
                max(1, (value * KS12_FIRE_COST_PERCENT + 50) // 100) if value else 0
                for value in info[1]['fire_costs']]
            info[1]['fire_mods'] = [min(value, 10) for value in info[1]['fire_mods']]
        import battle_balance
        for field, value in battle_balance.equipment_changes().get(type_id, {}).items():
            info[1][field] = list(value) if isinstance(value, list) else value
        if type_id == PROTOTYPE:
            info[1].update(prototype.profile())
            info[1]["comp_array"] = list(_prototype_rounds())
            info[1]["desc"] = DESC_ID_OFFSET + type_id
        if root_of(type_id) == FIRE_ARM:
            compatible = info[1]['comp_array']
            info[1]['comp_array'] = list(dict.fromkeys(compatible + [SHOCK_ROUNDS[t]
                for t in compatible if t in SHOCK_ROUNDS]))
            info[1]['comp_array'] = [t for t in info[1]['comp_array'] if not ammunition_use_error(t)]
        # Last, so neither the design nor the wiki can argue with it.
        admin = ADMIN_OVERRIDES.get(type_id)
        if admin:
            info[1].update(admin)
        if type_id in HAND_VALENTINES:
            attribute, amount = HAND_VALENTINES[type_id]
            info[1].update(cost=0, g_cost=2500, action_map=ACT_FIRE,
                           desc=DESC_ID_OFFSET + type_id,
                           h_damage_min=1, h_damage_max=1,
                           st_damage_min=1, st_damage_max=1,
                           max_range=1.7, strike_cost=1, strike_mod=1,
                           strike_time=600, can_aimed=1, max_break_abs=30000,
                           need_skills_m=1, need_skills=[0],
                           bonus_attribs_m=1 << attribute, bonus_attribs=[amount])
            info[1].pop('slot_type', None)
        if root_of(type_id) == HEAL:
            import effects
            effect = effects.definition(type_id)
            if effect is not None:
                info[1].update(heal_time=0, bonus_act_time=effect['duration'],
                               effects=[effects.FIRST + type_id], effects_prob=[100])
                for field, amount in zip(("str_bonus", "dex_bonus", "sta_bonus", "per_bonus", "int_bonus"),
                                         effect['bonuses']['attribs']):
                    info[1][field] = amount
                # Ordinary A stimulants use the agreed strict character-level
                # ladder; G stimulants are unrestricted. Neither asks for PvP
                # reputation or independent shooting/melee levels.
                level = (max(info[1].get('need_skills') or [0])
                         if info[1].get('cost') and not info[1].get('g_cost') else 0)
                info[1].update(buff_level=level, need_pvp_rep=0,
                               need_skills_m=0, need_skills=[])
                # Packed masks and their dense lists must change together.
                # Zero rows are noise in a stimulant's requirements/bonuses.
                for prefix in ('need', 'bonus'):
                    for field in ('attribs', 'skills', 'specs'):
                        key = prefix + '_' + field
                        mask = int(info[1].get(key + '_m', 0))
                        values = iter(info[1].get(key, ()))
                        kept, dense = 0, []
                        for i in range(mask.bit_length()):
                            if mask & (1 << i):
                                value = next(values)
                                if value:
                                    kept |= 1 << i
                                    dense.append(value)
                        if mask:
                            info[1][key + '_m'], info[1][key] = kept, dense
            name = catalogue()[type_id][1]
            if type_id == new_year.BARMALEY_VACCINE:
                info[1].update(cost=0, g_cost=0, heal_cost=0, use_count=1,
                               min_h_rest=0, max_h_rest=0, min_st_rest=0, max_st_rest=0,
                               bonus_prob=100, desc=DESC_ID_OFFSET + type_id)
            if name.startswith("Med_Battle_") and (name.endswith('_A') or '_G' in name):
                multiplier = (BATTLE_HEAL_AFRO_AP_MULTIPLIER if name.endswith('_A')
                              else BATTLE_HEAL_AP_MULTIPLIER)
                cost = info[1].get("heal_cost", 0) * multiplier
                # AS2 Math.round; retired P medicine keeps its original cost.
                info[1]["heal_cost"] = math.floor(cost + 0.5)
        import repair_policy
        residence_gear.lay_frame(type_id, info[1])
        repair_cost = repair_policy.valuation(type_id, info[1])
        if repair_cost is not None:
            info[1]['repair_cost'] = repair_cost
        if type_id in repair_policy.SCARCE_EQUIPMENT:
            info[1]['repair_factory_scale'] = 1
        repair_multiplier = repair_policy.ordinary_multiplier(type_id, info[1])
        if repair_multiplier != 1:
            info[1]['repair_mod'] = info[1].get('repair_mod', 1) * repair_multiplier
        if type_id == POISON_SYRINGE:
            info[1].update(max_break_abs=20, desc=DESC_ID_OFFSET + type_id)
    if info and info[1].get('max_count') == 50:
        info[1]['max_count'] = 100
    if info and type_id in EDEN_TICKETS:
        info[1]['max_count'] = EDEN_TICKET_STACK
    if info and root_of(type_id) == HEAL:
        name = catalogue()[type_id][1]
        single = (name.startswith(('Med_Battle_', 'Med_Pacific_'))
                  and info[1].get('use_count') == 1 and effects.definition(type_id) is None)
        info[1]['max_count'] = MEDICINE_STACK if single else 1
    if info:
        info[1].update(equipment_level_fields(type_id, info[1]))
        if root_of(type_id) == AMMO:
            info[1]['desc'] = DESC_ID_OFFSET + type_id
    return info


def designed_info(type_id):
    """The designed frame alone: (command, params) or None. What the client
    gets for the 28 000 types the wiki says nothing about."""
    entry = catalogue().get(type_id)
    if not entry:
        return None
    root, name = entry
    t = tier(name)

    if root == FIRE_ARM:
        cls = WEAPON_CLASS.get(type_id, TRAINING_GUNS.get(type_id, PISTOL))
        sh = CLASS_SHAPE[cls]
        lo, hi = sh["dmg"][0] + 4 * (t - 1), sh["dmg"][1] + 9 * (t - 1)
        modes = sh["modes"]
        p = _common(type_id, name, root, 120 * t, 1800 + 300 * t)
        p.update(
            action_map=ACT_LOAD | ACT_FIRE | ACT_UNLOAD | ACT_USEMODE,
            weapon_type=cls,
            clip_size=sh["clip"], reload_time=1500, reload_cost=4,
            max_break_abs=100 + 20 * t,
            # One entry per fire mode. A mode with fire_mods 0 is switched off,
            # and the client reads the same list as the burst length.
            fire_mods=list(modes),
            h_damage_min=[lo, int(lo * 0.8), int(lo * 0.7)],
            h_damage_max=[hi, int(hi * 0.8), int(hi * 0.7)],
            st_damage_min=[lo // 3, lo // 4, lo // 5],
            st_damage_max=[hi // 3, hi // 4, hi // 5],
            max_range=[sh["rng"], max(1, sh["rng"] - 4), max(1, sh["rng"] - 8)],
            opt_range=[2, 2, 1],
            end_opt_range=[sh["rng"] - 2, sh["rng"] - 6, max(2, sh["rng"] - 10)],
            # The class's spread at each mode's range (CLASS_SHAPE acc,
            # MODE_SPREAD); never zero, the client divides by it.
            target_size=[max(0.05, round(sh["acc"] * r / 100.0 * m, 2))
                         for r, m in zip([sh["rng"], max(1, sh["rng"] - 4),
                                          max(1, sh["rng"] - 8)], MODE_SPREAD)],
            piercing=[t, t, t],
            fire_costs=[sh["ap"], sh["ap"] + 4, sh["ap"] + 8],
            fire_times=[700, 800, 900],
            comp_array=([TRAINING_ROUNDS] if type_id in TRAINING_GUNS
                        else AMMO_FOR.get(cls, AMMO_9MM)))
        return SI_COMMAND[root], p

    if root == WEAR:
        p = _common(type_id, name, root, 80 * t, 900 + 200 * t)
        p.update(armor_class=t, slot_type=slot_of(name),
                 max_break_abs=60 + 15 * t, set_type=sets.set_of(type_id))
        if type_id in COSTUME_SLOTS:
            slot = COSTUME_SLOTS[type_id]
            p.update(slot_type=slot, armor_class=1, max_break_abs=600, desc=DESC_ID_OFFSET + type_id,
                     cost=1500 if slot == SLOT_HEAD else 500, g_cost=0)
        return SI_COMMAND[root], p

    if root == AMMO:
        # cost is the price of one pack of sell_num rounds; the client
        # divides, so the two have to be read together.
        p = _common(type_id, name, root, 40, 12)
        p.update(max_count=AMMO_STACK, sell_num=AMMO_PACK, range_mod=1,
                 acc_mod=1, dam_mod=1, st_mod=1, piercing=1)
        return SI_COMMAND[root], p

    if root == HEAL:
        p = _common(type_id, name, root, 60 * t, 200)
        p.update(min_h_rest=20 * t, max_h_rest=35 * t,
                 min_st_rest=5 * t, max_st_rest=10 * t,
                 heal_time=1200, heal_cost=6, use_count=1,
                 bonus_prob=0, bonus_act_time=0, can_rest_br=0,
                 str_bonus=0, dex_bonus=0, sta_bonus=0,
                 per_bonus=0, int_bonus=0,
                 effects=[], effects_prob=[],
                 action_map=ACT_USE_IDLE | ACT_USE_TARGET)
        return SI_COMMAND[root], p

    if root == COLD_ARM:
        p = _common(type_id, name, root, 70 * t, 1200)
        if type_id in (40397, 40398):
            p['desc'] = DESC_ID_OFFSET + type_id
        p.update(h_damage_min=10 + 3 * t, h_damage_max=22 + 6 * t,
                 st_damage_min=4, st_damage_max=9,
                 max_range=1, can_aimed=1, strike_cost=8, strike_mod=1,
                 strike_time=600, max_break_abs=80 + 15 * t,
                 action_map=ACT_FIRE)
        return SI_COMMAND[root], p

    # Trash and trophies: stackable, no behaviour of their own.
    p = _common(type_id, name, root, 10 * t, 150)
    if type_id in new_year.CAMP_TOYS:
        p.update(weight=10, desc=DESC_ID_OFFSET + type_id, quest=1, exchang=0, cost=0, sell_mod=0)
    p.update(max_count=50, range_mod=1, st_mod=1, dam_mod=1)
    return SI_COMMAND[TRASH if root != TROPHY else TROPHY], p


# --- the wiki laid over the designed frame ----------------------------------

# Requirements and bonuses the client reads on any item beyond the keys the
# designed frames carry (Item.parseNeedBonus, Item.as:110-221): a bit mask
# and the dense list of values for the bits set. The wiki tables keep them in
# exactly that form.
NEED_BONUS_KEYS = (
    "need_attribs_m", "need_attribs", "need_skills_m", "need_skills",
    "need_specs_m", "need_specs", "bonus_attribs_m", "bonus_attribs",
    "bonus_skills_m", "bonus_skills", "bonus_specs_m", "bonus_specs",
    "bonus_hp", "bonus_st", "bonus_od", "bonus_cp", "bonus_ce")

# String ids of item descriptions (recon/analysis/quests.md 4.4). The name
# of a type is STRING_ID_OFFSET + type, its description DESC_ID_OFFSET + type;
# quests sit between the two ranges at 2 000 000 and the shared empty string
# at 5 000 000, so none of the four overlap.
DESC_ID_OFFSET = 3_000_000


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _overlay(type_id, p, rec):
    """Lay a wiki table over a designed frame, in place.

    Only keys the frame already carries are taken, plus the need/bonus
    family, so nothing the wiki adds on its own (sellable, auction, the
    linker's notes) reaches the wire and the frame's shape never depends on
    what one article happened to tabulate. Then the invariants the client's
    arithmetic rests on are restored where a table left a hole: a zero
    divisor keeps the designed value, a firearm keeps at least one fire
    mode, a heal item at least one use, and a pack of rounds a stack it
    fits in.
    """
    root = root_of(type_id)
    designed = dict(p)
    for key, value in rec.items():
        if key not in designed and key not in NEED_BONUS_KEYS:
            continue
        if isinstance(designed.get(key), list) or (
                key in NEED_BONUS_KEYS and key.endswith(("_attribs", "_skills", "_specs"))):
            if not isinstance(value, list) or not all(_number(x) for x in value):
                continue
            if key in designed and len(value) != len(designed[key]):
                continue
            p[key] = list(value)
        elif _number(value):
            p[key] = value
    # Grams, like the client's; one table carries a fraction.
    p["weight"] = int(round(p["weight"]))

    # Priced in gold and not in afro: say so rather than let the designed
    # frame's guess stand. Without this a gold copy arrives with the 120 afro
    # the frame invents for a tier it could not read, and the trader buys it
    # back for them.
    if _number(rec.get("g_cost")) and rec["g_cost"] > 0 and not _number(rec.get("cost")):
        p["cost"] = 0

    if root == FIRE_ARM:
        if not any(p["fire_mods"]):
            p["fire_mods"] = list(designed["fire_mods"])
        for key in ("max_range", "target_size"):
            p[key] = [v if v > 0 else d for v, d in zip(p[key], designed[key])]
        if p["clip_size"] < 1:
            p["clip_size"] = designed["clip_size"]
        if p["weapon_type"] not in range(len(CLASS_SHAPE)):
            p["weapon_type"] = designed["weapon_type"]
        p["comp_array"] = _calibre(rec) or AMMO_FOR.get(p["weapon_type"], AMMO_9MM)
    elif root == AMMO:
        if p["max_count"] < 1:
            p["max_count"] = designed["max_count"]
        if p["sell_num"] > p["max_count"]:
            p["sell_num"] = p["max_count"]
        # The wiki's price is the tooltip's, per round; on the wire cost is
        # the price of a pack of sell_num rounds, which the client divides.
        for key in ("cost", "g_cost"):
            if _number(rec.get(key)):
                p[key] = rec[key] * p["sell_num"]
    elif root == HEAL:
        if p["use_count"] < 1:
            p["use_count"] = designed["use_count"]
    elif root == WEAR:
        if p["slot_type"] not in range(6):
            p["slot_type"] = designed["slot_type"]
    elif root == COLD_ARM:
        if p["max_range"] <= 0:
            p["max_range"] = designed["max_range"]
    if "max_count" in p and p["max_count"] < 1:
        p["max_count"] = designed["max_count"]
    if clean_text(rec.get("desc_ru", "")):
        p["desc"] = DESC_ID_OFFSET + type_id


def _calibre(rec):
    """The rounds a wiki firearm table names, as ammunition type ids of
    every variant, or [] when the table names none the linker knows."""
    names = rec.get("ammo_calibre") or []
    if isinstance(names, str):
        names = [names]
    out = []
    for name in names:
        for part in str(name).split(","):
            for i in resolve_title(part.strip(), all_variants=True):
                if root_of(i) == AMMO and i not in out:
                    out.append(i)
    return out


@lru_cache(maxsize=1)
def _prototype_rounds():
    """Resolve the four published calibres once, never enumerate per shot."""
    return tuple(_calibre({"ammo_calibre": prototype.CALIBRES}))


# Wiki markup that survives in a table cell or a quest text: [[page|shown]]
# and [[page]] links, ''italic'' and '''bold''' quotes, the odd <br />.
_MARKUP = (
    (re.compile(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]"), r"\1"),
    (re.compile(r"'{2,}"), ""),
    (re.compile(r"<br\s*/?>", re.I), "<br>"),
)


def clean_text(s):
    """A wiki text as the client renders it: markup stripped, line breaks
    as the <br> the client's HTML fields understand."""
    for rx, rep in _MARKUP:
        s = rx.sub(rep, s)
    # One break per run of newlines and <br>s: a tooltip has no paragraphs.
    s = re.sub(r"(?:\s*(?:<br>|\r?\n))+\s*", "<br>", s.strip())
    return s.strip()


def wiki_names():
    """type_id -> the wiki's Russian name, for every type a page is tied to.

    A type with a table takes that record's name: rounds get their column
    (9мм НАТО КС / СТ / ОТ, the page's own captions) and gold or premium
    copies their (G) / (P) mark, so the three rows of one calibre on a stall
    read apart. A type with a page but no table takes the page title, unless
    the linker tied it to several pages.
    """
    out = {}
    for t, titles in links()[2].items():
        if len(titles) == 1 and t in catalogue():
            out[t] = titles[0]
    for t, rec in wiki().items():
        meta = rec.get("_wiki", {})
        name = rec.get("name_ru") or meta.get("page")
        if not name or t not in catalogue():
            continue
        if root_of(t) == AMMO:
            label = re.sub(r"\[\d+\]$", "", meta.get("column", ""))
            if label not in ("", "-", "bullets"):
                name = "%s %s" % (name, label)
        else:
            variant = (meta.get("variant") or "A")[:1]
            if variant in ("G", "P") and not name.endswith("(%s)" % variant):
                name = "%s (%s)" % (name, variant)
        out[t] = name
    for t, name in out.items():
        out[t] = _WIKI_DISAMBIGUATION.sub("", name)
    # The weapon craft's names for what the original names only in words
    # (craft.item_names: the gunsmith's parts), where the wiki has none;
    # the original's own names still go over them (names.py).
    for t, name in craft.item_names().items():
        if t in catalogue():
            out.setdefault(t, name)
    # Recovered objects without a wiki-to-type match still have a hand-made
    # record (loot_manual). Keep its words beside its numerical overlay,
    # without replacing an existing wiki or original name.
    for t, rec in {**heal_manual(), **loot_manual()}.items():
        if t in catalogue() and rec.get("name_ru"):
            out.setdefault(t, clean_text(rec["name_ru"]))
    out.update(SOUVENIR_HATS)
    out.update(costume_names())
    out[FROST_HAT] = 'Шапка Деда Мороза'
    out[new_year.BARMALEY_VACCINE] = 'Вакцина W.A.L-O'
    out.update(new_year.TREE_GIFTS)
    out.update(new_year.CAMP_TOYS)
    out[new_year.CERTIFICATE] = new_year.CERT_NAME
    out.update({i: parcel[1] for i, parcel in new_year.PARCELS.items()})
    out.update({i: d.title for i, d in new_year.DOSES.items()})
    return out


# A page title's disambiguation, which is not part of the name: the wiki
# keeps the junk bottle (TrashLoot_LvL_2, «Пластиковая бутылка (trash)»,
# category «Треш лут») apart from another page of the same name, and the
# page's own heading says «Пластиковая бутылка». The original's text has no
# row for it, so the title is what a player reads, and every man of level 2
# to 4 carries one (mobs.junk).
_WIKI_DISAMBIGUATION = re.compile(r"\s*\((?:trash|треш)\)\s*$", re.I)


def wiki_descs():
    """type_id -> the wiki's description, for the types that have one."""
    out = {}
    for t, rec in wiki().items():
        text = clean_text(rec.get("desc_ru", ""))
        if text and t in catalogue():
            out[t] = text
    for t, text in craft.item_descs().items():         # as wiki_names
        if t in catalogue():
            out.setdefault(t, text)
    for t, rec in {**heal_manual(), **loot_manual()}.items():
        text = clean_text(rec.get("desc_ru", ""))
        if text and t in catalogue():
            out.setdefault(t, text)
    out.update(SOUVENIR_DESCRIPTIONS)
    out[FROST_HAT] = 'В этой шапке положено дарить радость и счастье.'
    out[new_year.BARMALEY_VACCINE] = new_year.VACCINE_DESC
    out.update(dict.fromkeys(new_year.TREE_GIFTS, new_year.TREE_GIFT_DESC))
    out.update(dict.fromkeys(new_year.CAMP_TOYS,
        'Ясин ждёт самолётик и ёлочную игрушку у навеса на юго-востоке жилого квартала Вади-Хальфы.'))
    out[new_year.CERTIFICATE] = new_year.CERT_DESC
    out.update({i: parcel[2] for i, parcel in new_year.PARCELS.items()})
    out.update({i: d.description() for i, d in new_year.DOSES.items()})
    for animal, parts in COSTUME_SETS.items():
        mask, shirt, boots, vest, pants = parts
        out[mask] = f'Очень натуральная. Часть костюма {animal}.'
        out[boots] = COSTUME_FOOTWEAR[boots]
        for tid in (shirt, vest, pants):
            out[tid] = f'Настоящая шкура {animal}, адаптированная под человека.'
        for tid in parts:
            out[tid] += f'<br>Для смены облика наденьте все пять частей костюма {animal}.'
    for tid in (*new_year.SEASONAL_PERSONAL, *COSTUME_SLOTS):
        out[tid] += '<br>До 1 марта 2027 г. (00:00 МСК).'
    return out


def equipment_level_allowance(type_id):
    """The +3 equip allowance belongs only to weapons and set pieces."""
    if type_id == PROTOTYPE or type_id in STRICT_LEVEL_GEAR:
        return 0
    root = root_of(type_id)
    if root in (FIRE_ARM, COLD_ARM):
        return 3
    if root == WEAR:
        import setcraft
        if sets.set_of(setcraft.base_of(type_id)):
            return 3
    return 0


def equipment_level_fields(type_id, si):
    """Presentation of the native character-level gate, not a new requirement.

    Item templates use separate equip rules. Medicine and buffs have their
    own requirements and must not advertise an equipment allowance.
    """
    if (type_id == PROTOTYPE or root_of(type_id) not in (WEAR, FIRE_ARM, COLD_ARM)
            or item_templates.contains(type_id)):
        return {}
    level = max(si.get("need_skills") or [0]) if si.get("need_skills_m") else 0
    if level <= 0:
        return {}
    fields = dict(equip_level=level, equip_allowance=equipment_level_allowance(type_id))
    if root_of(type_id) == WEAR:
        import armor_policy
        fields.update(armor_policy.fields(type_id, si, level))
    return fields


def equipment_level_text(type_id):
    """Explain the equip allowance without suggesting an upper wearing limit."""
    fields = equipment_level_fields(type_id, params_of(type_id) or {})
    if not fields:
        return ""
    level = fields['equip_level']
    if not fields['equip_allowance']:
        return "Можно надеть только с %d-го уровня." % level
    return ("Можно надеть с %d-го уровня. Без ускоренного износа — с %d-го."
            % (max(0, level - 3), level))


def preload():
    """Read every table now, before the first connection is accepted.

    The wiki files run to megabytes and were parsed on first use -- inside
    whatever handler happened to touch an item first, which held the event
    loop for a couple of seconds and delayed every reply to every client.
    A server may read its content at start; a request may not wait for it.
    """
    catalogue()
    wiki()
    _prototype_rounds()
    retired_items()
    heal_manual()
    heal_over_article()
    coldarm_manual()
    loot_manual()
    _orig_described()
    links()
    stock_table()
    # The city bands' wares (every weapon line, knife and set piece sorted
    # out of the catalogue by level and price): over a second on a quiet
    # machine, and the first stall of a city entered after a restart held
    # the loop for it -- in CI, test_terrain_move, which starts on Хальфа's
    # black market (102), read that market's stalls after the map's frames.
    shop_bands.wares()
    # Resolve the explicit random-loot retail witnesses before the first kill.
    import equipment_release
    equipment_release.available_types()
