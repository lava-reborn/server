"""Every numeric string id the server may send, and the text behind it.

Names travel as numbers. The client resolves them over HTTP against
database/texts.xml, the one file missing from the shipped copy, and a name id
it has not already been handed is not merely a blank label: StringCollector
fetches a batch for it, and any batch arriving after login walks the player
back to the login screen. PROTOCOL.md 9 has the chain.

So the set the HTTP stub preloads and the set the game server is allowed to
put on the wire must be the same set. They were not -- the stub was built from
database/mobs.xml while locations spawn 670 creature types that file has no
record of -- and one wasteland mob was enough to bring the login screen back.
Both sides import this module now, and known() is what the server asks before
sending an id at all.
"""
import hashlib
import json
import os
import re

import craft
import effects
import items
import npcs
import orig_texts
import quests
import prototype
import sets
import setcraft
import transport
import world

# Creatures and items are numbered in separate spaces that overlap, while the
# strings they point at share one, so item ids carry items.STRING_ID_OFFSET.
try:
    MOB_NAMES = {t: n for t, (_r, n, _a) in world.mob_types().items()}
except Exception:
    MOB_NAMES = {}

try:
    ITEM_NAMES = {items.STRING_ID_OFFSET + t: n
                  for t, (_root, n) in items.catalogue().items()}
except Exception:
    ITEM_NAMES = {}

# Names recovered from the community wiki, which beat the internal ones.
try:
    _here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(_here, "data", "npc_names.json"),
              encoding="utf-8") as _fh:
        REAL_NAMES = {int(k): v for k, v in json.load(_fh)["names"].items()}
except Exception:
    REAL_NAMES = {}

# The selected legacy patrol has only an internal asset name in the source.
# The owner explicitly restored this type as the level-19 Magrib patrol.
REAL_NAMES[98] = 'Патрульный Магриба'

# Restored native Cobra names; mob_info supplies the unchanged 12/10 levels.
REAL_NAMES[801] = 'Песчаная Кобра'
REAL_NAMES[802] = 'Наемник Кобры'

# Item names from the wiki over the internal ones, under the same ids, and
# item descriptions under items.DESC_ID_OFFSET + type: the id ss_si_* puts in
# desc. Deliberately no try/except, for the reason given at QUEST_STRINGS: a
# wiki table that fails to load must stop both processes at start, not leave
# the ids items.py sends off the preload.
WIKI_ITEM_NAMES = {items.STRING_ID_OFFSET + t: n
                   for t, n in items.wiki_names().items()}
ITEM_DESCRIPTIONS = {items.DESC_ID_OFFSET + t: d
                     for t, d in items.wiki_descs().items()}

# Quest names and texts, numbered 2 000 000 + 4 * type + k by quests.py, and
# the one empty string (5 000 000) a quest points at where it has no
# description. Deliberately no try/except: a table that fails to load would
# leave every quest id off the preload, and the first q_status would cost the
# player the login screen. Better to fail at start, in both processes.
QUEST_STRINGS = quests.strings()

# Vehicle names and descriptions, numbered 6 000 000 / 6 100 000 + type by
# transport.py. Same rule, same reason: a lessor's window asks for a ts_si
# per type it offers, each one carries a name id, and an id the preload
# missed is a trip back to the login screen.
TRANSPORT_STRINGS = transport.strings()

# Clothing set names and descriptions, 7 000 000 / 7 100 000 + set_type
# (sets.py). The client asks for a set's name the moment ss_si_set arrives,
# which is as soon as a stall or a bag shows one of its pieces -- earlier than
# any tooltip. Same rule as above: sets.py loads its table with no try/except.
SET_STRINGS = sets.strings()

# The game's own words. In September 2026 the owner found the original
# res/database/texts.xml; data/build_orig_*.py work out which of our types
# each of its rows belongs to, and orig_texts cleans the text for the wire.
# They go on top of the wiki, because the wiki was only ever a reconstruction
# of this -- and where the two disagree it is the wiki that had it wrong (the
# Самопальный револьвер is level 0, not 2; the doctor is Гофус, not Гуфус).
#
# Under our own ids, never the original's: nothing in the client needs those,
# there being not one string id written into its code or its data. A name at
# STRING_ID_OFFSET + type, a description at DESC_ID_OFFSET + type. A type
# that had no description before now has one, and items.static_info starts
# sending its id the moment known() says it exists -- which it does, being
# here. Quests and vehicles take theirs at load, in quests.py and
# transport.py, so their frames and QUEST_/TRANSPORT_STRINGS already agree.
ORIG_ITEM_NAMES = {items.STRING_ID_OFFSET + t: n
                   for t, n in orig_texts.item_names().items()}
ORIG_ITEM_DESCS = {items.DESC_ID_OFFSET + t: d
                   for t, d in orig_texts.item_descs().items()}

# The pieces of the clothing sets by the names and descriptions data/sets.json
# gives them, over the original's under the same ids. The one place the file
# beats the game's own words, and for a reason the file states: the owner
# chose Локсли's ladder by its icons, and the original's rows for those types
# are another set's -- a leather hat called "Гоглы с фильтром", a panama
# called "Очки-консервы".
SET_ITEM_NAMES = {items.STRING_ID_OFFSET + t: n for t, n in sets.item_names().items()}
SET_ITEM_DESCS = {items.DESC_ID_OFFSET + t: d for t, d in sets.item_descs().items()}

# The same pieces reworked (mod01-mod10) by their rung's name and the mod,
# and the clothing cheques (setcraft.py): over the original's words for the
# mods, which are another set's as the pieces' own are.
SETCRAFT_STRINGS = setcraft.strings()

ALL = dict(MOB_NAMES)
ALL.update(ITEM_NAMES)
ALL.update(WIKI_ITEM_NAMES)
ALL.update(ITEM_DESCRIPTIONS)
ALL.update(ORIG_ITEM_NAMES)
ALL.update(ORIG_ITEM_DESCS)
ALL.update(SET_ITEM_NAMES)
ALL.update(SET_ITEM_DESCS)
ALL.update(SETCRAFT_STRINGS)
ALL.update(REAL_NAMES)
ALL.update(QUEST_STRINGS)
ALL.update(TRANSPORT_STRINGS)
ALL.update(SET_STRINGS)
ALL.update(effects.strings())
import new_year
import ny27_quests
ALL.update({8200101: 'Злобный Санта', 8200102: 'Страж бункера', 8200103: 'Дед Мороз',
            8200104: 'Салага', 8200105: 'Пустынный волк', 8200106: 'Бармалей',
            new_year.FIELD_ELF_NAME_ID: ny27_quests.ELF_NAME})
import residence_gear
for _personal, _public in residence_gear.PERSONAL_REWARDS.items():
    ALL[items.STRING_ID_OFFSET + _personal] = ALL[items.STRING_ID_OFFSET + _public]
import personal_loot
for _personal, _public in personal_loot.POUCHES.items():
    ALL[items.STRING_ID_OFFSET + _personal] = ALL[items.STRING_ID_OFFSET + _public]


# The developers' own weapon (items.ADMIN_GUN) has an internal name and no
# article anywhere, so it would reach the player as "admin_gun". Named here
# in the same breath as the numbers that make it what it is.
ALL[items.STRING_ID_OFFSET + items.ADMIN_GUN] = "Админский ствол"

# Original Prototype identity and description.
ALL[items.STRING_ID_OFFSET + items.PROTOTYPE] = prototype.NAME
ALL[items.DESC_ID_OFFSET + items.PROTOTYPE] = prototype.DESCRIPTION

# Keep the legacy cigarette's name for already owned items. New fallback
# corpse loot uses the native cigarette pack (6930).
ALL[items.STRING_ID_OFFSET + 41] = "Сигарета"

# Some "inhabitants" are not people. Their sprite is a strongbox and they
# open the storage window instead of talking, but mobs.xml still calls them
# by the clerk who was once written beside them -- and the wiki is worse,
# since it recorded the clerk's given name: the black market's box (2424)
# comes back as "Аарон". A man's name floating over a steel cabinet is the
# kind of thing that makes a world look unfinished, so anything drawn as a
# safe is named for what it is.
#
# Matched on the art folder rather than a list of ids: the folder is what
# decides what the player actually sees, and a new location that puts down
# another box gets the right name without anyone remembering to add it.
SAFE_SPRITES = ("1f_Safe", "1f_BankSafe", "1f_Seif_Stary")
STORAGE_NAME = "Хранилище"

try:
    SAFES = frozenset(t for t, (_root, _n, art) in world.mob_types().items()
                      if art in SAFE_SPRITES)
except Exception:
    SAFES = frozenset()

# The people of the world by the original's own names, over the wiki's.
# A mob goes by its name alone, without the level the original writes in
# front of it (orig_texts.person_name; the owner's word of 2026-10-12). Of
# the level the client shows only a shield beside the name, the difference
# from the player's own clamped to -4 .. +4, which the lvl of the mob's
# userInfo paints (combat.mob_info); the number itself nowhere.
ORIG_PERSON_NAMES = orig_texts.person_names()
ALL.update(ORIG_PERSON_NAMES)
# This exact native UFO crate is the quest find, not a Northern Alliance till.
ALL[6521] = 'Неопознанный ящик'
# Native caravan captions, after the old table's misbound person names.
import caravan_loot
ALL.update(caravan_loot.NPC_NAMES)

# A safe the original names keeps its own name: the Nubian market's bank is
# "Хранилище<br>личных вещей" there, which says more than the generic one.
for _t in SAFES - set(ORIG_PERSON_NAMES):
    ALL[_t] = STORAGE_NAME

# Preserve the original bonuses and $BP artwork suffix. Only the explicit
# A/G double-blueprint pairs are restricted; shared recipes keep both lines.
_blueprint_lines = {}
for _recipe in craft.rows().values():
    if _recipe.get("family") == "upgrade" and _recipe.get("line") in ("A", "P", "G"):
        _blueprint_lines.setdefault(_recipe["blueprint"], set()).add(_recipe["line"])
    elif _recipe.get("family") == "knife":
        _blueprint_lines.setdefault(_recipe["blueprint"], set()).add("G")
for _type in items.catalogue():
    _line = craft.blueprint_line(_type)
    _lines = {_line} if _line else _blueprint_lines.get(_type)
    if _lines and 'P' in _blueprint_lines.get(_type, ()):
        _lines = _lines | {'P'}
    if not _lines:
        continue
    _sid = items.STRING_ID_OFFSET + _type
    if _line:
        _label, _sep, _suffix = ALL[_sid].partition("$")
        ALL[_sid] = _label + " (" + _line + ")" + _sep + _suffix
    _did = items.DESC_ID_OFFSET + _type
    _labels = ['(' + _v + ')' for _v in ('A', 'P', 'G') if _v in _lines]
    _note = 'Только для ' + (' и '.join(_labels) if len(_labels) < 3
                            else ', '.join(_labels[:-1]) + ' и ' + _labels[-1]) + ' оружия.'
    ALL[_did] = (ALL[_did] + "<br>" if ALL.get(_did) else "") + _note

# Keep original/wiki ammunition prose. Missing descriptions use the original
# quality text, or the cached wiki's «Категория:Боеприпасы» (revision 1640).
# Built once: both HTTP preloads and the static export carry the same IDs.
_AMMO_QUALITY_DESCS = {'KS': 6092, 'ST': 6104, 'OT': 6116, 'OT_PS': 6140,
                       'EK': 6152, 'BB': 6164, 'SB': 6176, 'SHK': 6189}
_AMMO_GENERIC = ('Боевые припасы — составная часть вооружения, непосредственно '
                 'предназначенная для поражения живой силы противника.')
for _type, (_root, _internal_name) in items.catalogue().items():
    if _root == items.AMMO:
        _did = items.DESC_ID_OFFSET + _type
        if not ALL.get(_did):
            _quality = re.search(r'_(OT_PS|KS|ST|OT|EK|BB|SB|SHK)(?:_G)?$', _internal_name, re.I)
            _source = _AMMO_QUALITY_DESCS.get(_quality[1].upper()) if _quality else None
            ALL[_did] = ORIG_ITEM_DESCS.get(items.DESC_ID_OFFSET + _source, _AMMO_GENERIC) if _source else _AMMO_GENERIC
        if items.ammunition_use_error(_type):
            ALL[_did] += '<br>' + items.AMMUNITION_UNAVAILABLE + '.'

EMITTER_NAMES = {
    items.EMITTER_KNIFE: 'Излучатель (Нож)',
    1569: 'Излучатель (Пистолет)',
    1570: 'Излучатель (Дробовик)',
    1571: 'Излучатель',
    items.EMITTER_HEALER: 'Излучатель (Лекалка)',
}
for _type, _title in EMITTER_NAMES.items():
    ALL[items.STRING_ID_OFFSET + _type] = _title
# Native texts.xml 1619, 1921 and 837; pistol/shotgun prose is already in the wiki.
ALL[items.DESC_ID_OFFSET + items.EMITTER_KNIFE] = (
    'Излучает. Как-то, куда-то... Хммм... а это что за кнопочка? А рычажок?')
ALL[items.DESC_ID_OFFSET + 1571] = (
    'Автомат. Однако, судя по всему, к нему подойдут стандартные аккумуляторные элементы.')
ALL[items.DESC_ID_OFFSET + 1572] = (
    'Под воздействием греющего излучения раны быстро затягиваются')

import caravan_cargo
for _type, _title in caravan_cargo.TITLES.items():
    ALL[items.STRING_ID_OFFSET + _type] = _title
    ALL[items.DESC_ID_OFFSET + _type] = (
        'Эддай в жилом квартале Вади-Хальфы откроет тюк за '
        f'{caravan_cargo.OPENING_FEES[_type]:,} афро и выдаст одну случайную главу самоучителя.').replace(',', ' ')
ALL[items.STRING_ID_OFFSET + 2186] = 'Вексель ЦСЦ'
ALL[items.DESC_ID_OFFSET + 2186] = (
    'Бармен Чакки в баре «Пьяный Ослик» в Донголе выплатит 10 G '
    'при действующей прописке или ВНЖ с 12-го уровня. Один раз на аккаунт.')

# These four original gifts are hand items (COLD_ARM), not the MOD A0 belts.
for _type_id, (_attribute, _amount) in items.HAND_VALENTINES.items():
    _title = ("силе", "ловкости", "телосложению", "восприятию", "интеллекту")[_attribute]
    ALL[items.DESC_ID_OFFSET + _type_id] = (
        "Послание от любящего человека.<br>Режущее оружие. Не надевается на пояс.<br>Держите валентинку в любой руке: "
        f"она даёт +{_amount} к {_title}, пока находится в руке.")

# Stat stimulants name only what they actually add, without five zero rows.
for _type in range(3468, 3477):
    _bonuses = effects.definition(_type)['bonuses']['attribs']
    if any(_bonuses):
        _parts = [f"+{_value} к {_title}" for _value, _title in zip(
            _bonuses, ("силе", "ловкости", "телосложению", "восприятию", "интеллекту")) if _value]
        ALL[items.DESC_ID_OFFSET + _type] = "Временно даёт " + ", ".join(_parts) + "."

# Both scanner grades share the same loot policy; duration stays in the effect.
for _type in (3789, 3826):
    ALL[items.DESC_ID_OFFSET + _type] = (
        'Утраивает количество выпавшего мусора и патронов с мобов. '
        'Для золотых ценностей, оружия, частей сетов и подсумков '
        'повышает шанс выпадения максимум в 2 раза, но не выше 100%. '
        'Количество ценностей и снаряжения не меняется. '
        'Для другого обычного лута без прибавки количества шанс повышается на 200%, но не выше 100%. '
        'На квестовые награды и гарантированные награды боссов не влияет.')

# Battle medicine states its AP cost inside the original HTML description.
# Use the same final value as ss_si_heal / actual use, without rewriting the
# text, price or restoration numbers. Built once for both text preloads.
_BATTLE_AP_ROW = re.compile(r"(Расход ОД:\s*</b>\s*)\d+(?:[.,]\d+)?")
for _type, (_root, _internal_name) in items.catalogue().items():
    if _root == items.HEAL and _internal_name.startswith("Med_Battle_"):
        _cost = items.params_of(_type).get("heal_cost", 0)
        _did = items.DESC_ID_OFFSET + _type
        if _did in ALL:
            ALL[_did] = _BATTLE_AP_ROW.sub(
                lambda match: match.group(1) + format(_cost, "g"), ALL[_did], count=1)

# Wear limits apply to the final description, after original/set overrides.
# Both HTTP text preloads read this table; no per-trader text or changed skill
# requirement is needed. Training copies have their own equipment rules.
for _type in items.catalogue():
    _note = items.equipment_level_text(_type)
    if _note:
        _did = items.DESC_ID_OFFSET + _type
        ALL[_did] = (ALL[_did] + "<br>" if ALL.get(_did) else "") + _note

# The quest reward has a finite supply; the description follows its rules.
ALL[items.DESC_ID_OFFSET + items.POISON_SYRINGE] = (
    'Только против других игроков. Хватает на 20 попыток применения, '
    'включая промахи. После последней попытки исчезает. '
    'Нельзя отремонтировать или восстановить.')

# The table as the game's own sources leave it, before anybody had a say.
# tools/npc_editor.py compares against this to tell a name that was chosen
# from one that was merely sitting in the field when Save was pressed.
BASE = dict(ALL)

# The names the owner gave by hand in tools/npc_editor.py -- except where the
# original names somebody. That was his own decision when the original turned
# up (2026-09-23): the game's own names over the ones chosen in its absence.
# A hand-given name now fills a gap the original leaves, and the editor still
# decides everyone the original is silent about.
ALL.update({t: n for t, n in npcs.NAMES.items() if t not in ORIG_PERSON_NAMES})
ALL.update(ny27_quests.NAMES)

# Location-scoped captions have their own preloaded IDs. Never rename the
# shared NPC or let an unknown string trigger a late client text request.
for _sid, _caption in npcs.PRESENTATION_NAMES.items():
    if _sid in ALL and ALL[_sid] != _caption:
        raise ValueError('NPC presentation name overlaps an existing string id')
    ALL[_sid] = _caption

# Owner, 2026-10-28: set upgrades moved to Joseph; former exchangers
# retain only personal names until the service is restored.
ALL.update({
    2241: "Эрих Френкель",
    2242: "Фриденсрайх Шнеерсон",
    5770: "Мастер Гуго Борхардт<br>Чертежи для оружия [Q]<br>Уровни 2, 6, 10, 14 и 16",
    5771: "Аббас ибн Заглюль<br>Улучшение оружия [Q]",
    7548: "Жозеф де Гобино<br>Оружейный механик<br>Обмен комплектов",
})


def known(string_id):
    """Whether this id can be sent at all without costing the player a login."""
    return string_id in ALL


def text(string_id):
    """The name behind an id, or a visible placeholder rather than a blank."""
    return ALL.get(string_id, "#%d" % string_id)


_SEALED = False


def seal():
    global _SEALED
    _SEALED = True



def validate_strings(strings):
    """Check the whole batch without changing the published string table."""
    if _SEALED or _DOCUMENT is not None:
        raise RuntimeError("Text preload has already been published or sealed")
    values = dict(strings)
    for key, value in values.items():
        if type(key) is not int or key <= 0 or not isinstance(value, str):
            raise ValueError("Invalid additional string")
        if key in ALL and ALL[key] != value:
            raise ValueError("Additional string overlaps an existing id")
    return values


def register_strings(strings):
    """Add startup strings; never replace ids or change a published preload."""
    ALL.update(validate_strings(strings))


_DOCUMENT = None


def document():
    """The whole table as one <s id> run, built once.

    Sizeable -- 35 470 rows, 1.6 MB -- but the original file was 20.8 MB and
    the client was built to swallow it in one request.
    """
    global _DOCUMENT
    if _DOCUMENT is None:
        import mode_extensions
        mode_extensions.seal()
        _DOCUMENT = "".join(
            "<s id='%d'>%s</s>" % (i, _escape(n)) for i, n in sorted(ALL.items()))
    return _DOCUMENT


def _escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# The byte order mark and the client's own single-quoted declaration, with no
# encoding attribute -- which is how every XML file under res/ is written,
# whatever its declaration claims.
#
# It lives here rather than in tools/ because three different readers have to
# agree on it byte for byte: the file exported onto the player's disk for
# LOCAL mode, the ?all=1 reply for WEB mode, and now the update endpoint the
# launcher compares a digest against. A second copy anywhere is a digest that
# will not match for a reason nobody can see. server/ is also the only
# directory that reaches the container -- .dockerignore keeps tools/ out -- so
# this is the one place all three can import from.
PROLOGUE = "﻿<?xml version='1.0'?>"

_BLOB = None
_SHA = None


def document_bytes():
    """The table as the bytes the client reads, built once and kept.

    Safe to cache for the life of the process: ALL is assembled at import
    out of res/ and data/. Optional strings must be registered before the
    first document is built; later registration is rejected. Five processes under
    PYTHONHASHSEED 0, 1, 12345 and random, on 3.11 and on the 3.12 of the
    container image, all produce the same 1 915 490 bytes and the same digest,
    because document() joins sorted(ALL.items()) and every key is an int.
    """
    global _BLOB
    if _BLOB is None:
        _BLOB = (PROLOGUE + "<data>" + document() + "</data>").encode("utf-8")
    return _BLOB


def document_sha256():
    """Hex digest of document_bytes() -- what the launcher checks against.

    The digest describes the res/ mounted on THIS server, not the state of the
    repository: names.ALL is read from LAVA_RES and data/, and the deploy
    deliberately does not carry res/. That is the point of the whole exercise
    -- the launcher is told what this server will actually put on the wire.
    """
    global _SHA
    if _SHA is None:
        _SHA = hashlib.sha256(document_bytes()).hexdigest()
    return _SHA
