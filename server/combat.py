"""Combat: shooting, striking, being shot, dying, looting -- and the frames.

The client is a renderer. It computes no hit, no damage and no crit: every
number arrives ready (recon/analysis/combat.md), and what it does insist on is
the ORDER of the frames, because its state machine is built around it:

    cmdAck;res=0                      exactly one per ss_use, before anything else
    faAim;id;ang;num_shots            the figure raises the gun; the aim bar starts
    N x ( faShot;id;status=1          a bullet leaves; AP are charged once per burst
          faHit | faMiss | faWall     what it did, only inside the pair
          faShot;id;status=0 )        the pair closes; on the Nth the damage lands
    usrUp;id=<target>                 absolute HP/SP, after the last pair
    c_ap;ap=<N>                       absolute AP of the shooter -- autofire waits for it
    ss_di_firearm;ammo_count          the magazine

Location.as keeps ONE curFireEvent for the whole scene, so the N pairs of one
shooter go out back to back with nothing else in between; only the aim pause
before them may interleave with other traffic. The count of pairs must equal
num_shots or the walker's counter never reaches zero and the next burst
inherits a broken event. Strikes are one frame: caHit or caMiss.

The formulas are the wiki's "Игромеханика" (the developers' own design
document) where the client shows nothing, and the client's own card
(gpui/CharInterface.as, mirrored in progression.py) where it does, so that
the crit chance a player reads off the card is the one the server rolls.
Mob figures come from data/mob_curves.json through mobs.py.

Two objects: a Fighter per session (action points, timers, the loot window,
death), and a RoomCombat per room (war state, the AP clock, the mobs and
their brains, the corpses and bags). Both are reached from server.Session
through a handful of hooks; nothing here writes to the database behind the
Character's back, and HP travels only as usrUp.
"""
import asyncio
import logging
import math
import os
import random
import re
import time
from collections import namedtuple

import action_animation
import battle_medicine
import accounts
import battle_balance
import bosses
import boss_switch
import coasts
import mob_equipment_loot
import eden
import eden_harvest
import eden_ground
import effects
import events
import prison_armbands
import foliage
import holdings
import inventory
import item_templates
import items
import new_year
import residence_gear
import mobs
import movement
import names
import orig_texts
import pace
import production
import prototype
import progression
import quests
import rooms
import sets
import storage
import travel
import trophies
import transmutation
import world
import weapon_accuracy
from protocol import BigUInt

log = logging.getLogger("lava")

# StuffManager.SESSION_LOOT: the s_type of a bag on the ground.
SESSION_LOOT = 0

# The exit timer, in seconds: the owner's «таймер», after which a player may
# leave a location whatever is still after him, and before which he may not
# (chWorld is refused with 39, "Вы не можете выйти из локации в режиме боя
# в течение N сек..."; the walk-ins, the quest ways and /home wait). It is
# the countdown the client itself shows -- "Выход возможен через N сек." --
# and runs exactly as that one does (Fighter.in_combat): restarted by every
# hit the player gives or takes, a faHit or caHit with him at either end
# (Location.faHit/caHit -> LocationInterface.startExitTimer), and cancelled
# when the room goes to peace (lch;ws=0 -> battleMode ->
# deleteTimerLeaveLocation). Sent to the client in the constants frame as
# leave_combat_timeout, which is what its countdown counts down from.
#
# This timer opens the exits, not the map button. A PvP encounter keeps the
# room at war until one opponent dies or leaves (RoomCombat.hostilities).
LEAVE_COMBAT_TIMEOUT = int(os.environ.get("LAVA_LEAVE_COMBAT", "15"))
# A dead mob lies for this long before lch;lostUser fades it and the bag
# appears; then it comes back after RESPAWN_DELAY. The bag stays LOOT_LIFETIME.
CORPSE_DELAY = 2.5
# Five minutes for a creature, the owner's rule of 2026-10-09 («поменяем
# стандартный респ мобов на 5 минут»); it was 45 seconds. A thing of the
# role "object" -- a Tir target, a camp's box, a quarry stone
# (world.STANDING_OBJECTS) -- keeps the 45 seconds, by the owner's choice
# the same day: a Tir lesson wants its target shot down three times
# (quests 352-357), and five minutes a time would be a quarter of an hour
# of waiting at the counter. LAVA_RESPAWN shortens both for a test;
# LAVA_OBJECT_RESPAWN sets the objects' alone.
RESPAWN_DELAY = float(os.environ.get("LAVA_RESPAWN", "300"))
OBJECT_RESPAWN_DELAY = float(os.environ.get(
    "LAVA_OBJECT_RESPAWN", os.environ.get("LAVA_RESPAWN", "45")))
# How long a thing lies on the ground, in seconds: fifteen minutes from the
# moment it was put down, and then it is gone -- the owner's rule of
# 2026-09-28, «лут должен быть на локации 15 минут, даже если там никого
# нет». Every kind alike: a creature's loot, what fell off a dead player, a
# thing thrown down, a trophy. Nobody need be there: the clock runs in an
# empty room as in a full one, whoever walks in meanwhile is shown the bag
# (Fighter.entered), a pack's room hands its ground to its location's when
# it goes (RoomCombat.hand_over), and a restart stops nothing either (the
# ground table, restore_ground). Each thing keeps its own clock, so one put
# into a bag already lying there neither shortens nor stretches the time of
# what was in it before (RoomCombat.add_to_bag). The environment moves it
# for a test that cannot wait a quarter of an hour (test_ground); nothing
# that serves anybody sets it.
LOOT_LIFETIME = float(os.environ.get("LAVA_LOOT_LIFETIME", str(15 * 60)))
# Whose quests a corpse's quest rows of loot are rolled for (mobs.QUEST_TIER,
# RoomCombat.quest_wants): everybody still here who harmed the mob, and the
# one who struck the last blow -- so a friend's shot does not rob a player of
# the letter his quest sends him for. False: the last blow's alone, the way a
# kill counts towards a kill quest (Fighter.count_kill).
QUEST_LOOT_FOR_ALL_WHO_HARMED = True
# Whether a creature of the role "object" -- a box, a Tir target, a quarry
# stone (world.STANDING_OBJECTS, data/mob_curves.json roles.object) -- pays
# experience for the harm done to it. It never fights back and stands again
# after OBJECT_RESPAWN_DELAY, so paying was a farm without risk: 32 of Стрельба a
# level-5 stone at skill 4, every 45 seconds. False (the owner's plan,
# 2026-09-28): it still dies, counts as a kill for a kill quest
# (Fighter.count_kill) and rolls its loot, and teaches nothing. True pays
# it at the role's xp_mult, as before.
OBJECTS_PAY_XP = False
# APManager.dt: the client adds aspd to the bar every 600 ms while ws=1, and
# the server keeps the same clock so c_ap rarely has to correct anything.
AP_TICK = 0.6
AI_TICK = 0.4
REGEN_PERIOD = 60.0
BOSS_REGEN_BASE = 50
BOSS_REGEN_PER_LEVEL = 15
# A bare-handed strike costs 5 AP (PersEquip.as:86, wiki).
FIST_AP = 5
# ErrorReport codes beyond inventory's, and the resurrection prices
# RegenerationInterface checks (5 hundredths of an ounce / 500 afro; free
# at any time).
#
# The gold figure stays as the window writes it. Unlike the training window,
# which only prints its price, this one compares: it greys the button while
# attributes.gold < GOLD_COST, and attributes.gold is the purse in hundredths
# of an ounce. So its 5 is five hundredths, and the server charges what the
# button lets the player press. (Training's prices are whole ounces and are
# scaled in progression.SPEC_COST; the two windows simply disagree.)
RES_NO_LEAVE = 39
RES_TOO_FAR = progression.ERR_TOO_FAR
# An attack on a player where that is not allowed. ErrorReport has no text
# for 22, so the figure lowers its weapon (Location.fireFailed) and nothing
# pops up; the reason goes to chat (Fighter.refuse_pvp).
RES_NO_PVP = 22
# The three buttons of the regeneration window, in its own numbering
# (RegenerationInterface.RESURECT_FREE/GOLD/AFRO).
RES_FREE, RES_GOLD, RES_AFRO = 0, 1, 2
# GOLD_COST=5 is checked against attributes.gold, which is the same number
# userInfo_Player sent: hundredths of an ounce, the whole part of which the
# purse panel shows (MoneyPan.set value divides by 100): 0.05 G. payAfro
# checks 500 afro, which at the gold_to_afro_rate the server's own constants
# frame carries (progression.GOLD_TO_AFRO_RATE, 50 000: "G 1 = A 50000",
# GoldToAfroInterface) is a hundredth of an ounce -- a fifth of the gold
# button. Both stay as the client has them; only a hand-made
# frame reaches the afro one (see resurrect()).
RESURRECT_GOLD = 5
RESURRECT_AFRO = 500
# What the free button ("Частичное восстановление") wakes up with, in per cent
# of the maximum. The window prints it under the button, in the static text
# of regenerationInterface in main.swf: "Я выкарабкаюсь сам ... 10% здоровья,
# 10% выносливости" -- and 100% of both under "Полное восстановление".
FREE_SHARE_PERCENT = 10
# char_id of item rows lying in a bag on the ground: no character has id 0.
LOOT_OWNER = 0
# What a dead player loses, in per cent -- the owner's rules of 2026-09-25,
# for every death, whoever or whatever did the killing («При любой смерти»):
# each piece of clothing on the body falls with WEAR_DROP_CHANCE if it is
# an afro thing (5% per eligible piece; gold equipment stays bound),
# and each thing in the backpack with BAG_DROP_CHANCE
# («Каждая вещь с шансом 30%»). See death_losses. The environment moves them
# for a test that has to know what falls (test_death_drops sets both to
# 100); nothing that serves anybody sets either.
WEAR_DROP_CHANCE = int(os.environ.get("LAVA_WEAR_DROP", "5"))
BAG_DROP_CHANCE = int(os.environ.get("LAVA_BAG_DROP", "30"))

# What the server still accepts from a client it knows to be dead. Two
# families, and neither of them moves anything in the world:
#
#   the way in and the way out, because DEAD_STATE is entered after lenter,
#   never before it. A character that logged out dead selects, loads and
#   walks into a location alive as far as the client is concerned, and only
#   when Master.lenter (or gmap) reads persInfo;death does the regeneration
#   window open. Refusing lenter here would leave it standing in nowhere;
#
#   the pipelined requests, each of which carries a window on the client's
#   side that only an answer reopens (PROTOCOL 7): a dropped ss_get leaves
#   its ss_ack queue waiting for ever, and a dropped q_si wedges the journal.
#
#   and gg_info, the clan's questions, which change nothing and which the
#   client asks by itself at the very moment a dead member logs in:
#   Master.lenter enters LOCAL_STATE, ClanInspector.firstRequest sends
#   gg_info;det=1 (and det=5) on that change of state, and only then does
#   the resurrector put the client into DEAD_STATE. Refused, the roster was
#   answered «Сервер не отвечает» (res 3) and never asked for again
#   (ClanInspector.infoReceived) on that connection.
#
# Everything else is an action, and the client's own filter
# (FilterManager.createDSFilter) never sends one while dead.
RECOVERY_COMMANDS = frozenset(('ss_use', 'ss_move', 'chWorld', 'ss_create'))

DEAD_PASSES = frozenset((
    "hello", "login", "logout", "selPers", "newPers", "actPlayer", "lenter",
    "resurrect",
    "getInfo", "rp_get_info", "q_list", "q_si", "q_di", "q_status",
    "ss_get", "ss_get_si", "ss_get_di", "ss_get_s_si", "e_get_si", "e_get_di",
    "gg_info",
))

# What an action refused by the dead filter is answered with, where it is
# not RES_REFUSED (3). 3 is ErrorReport's «Сервер не отвечает», an alert over
# the whole screen; the clan's own commands are refused with the silent 20
# every clan refusal uses (clans.NOT_ALLOWED), whatever the server and the
# client happen to think of the body at that moment.
DEAD_REFUSAL = {"head": 20, "admit": 20, "apply": 20}

# The specialisation each firearm class trains (PersAttributes.specMatrix,
# CharInterface.showKrit): pistols 2, shotguns 3, assault 4, rifles 5,
# machine guns 6, SMGs 7. Fists train 0, blades 1. Medicine: surgery 8,
# first aid 9 (PersAttributes.specMatrix and spec.xml).
SPEC_OF_WEAPON = {items.PISTOL: 2, items.SHOTGUN: 3, items.ASSAULT: 4,
                  items.RIFLE: 5, items.MACHINEGUN: 6, items.SMG: 7}
SPEC_FIST, SPEC_BLADE, SPEC_SURGERY, SPEC_FIRST_AID = 0, 1, 8, 9

# One generator, seedable for a replayable session (LAVA_SEED).
RNG = (random.Random(int(os.environ["LAVA_SEED"])) if os.environ.get("LAVA_SEED")
       else random.Random())

# What a round that leaves the barrel takes off the gun's durability. The
# wiki gives a Walther P99 a ceiling of 500 and players of the original
# remember a thousand rounds and more through one without a break, so a
# point a round wore guns out two or three times as fast as the game they
# played. Half a point brings the P99 to a thousand rounds; every gun keeps
# its own ceiling (max_break_abs), this one figure is the rate for all of
# them. LAVA_WEAR_PER_ROUND moves it (1 is the old point a round).
WEAR_PER_ROUND = float(os.environ.get("LAVA_WEAR_PER_ROUND", "0.5"))
# A generator of its own for the share of a point a burst leaves over, so
# that changing the rate leaves the seeded fight (RNG) as it was.
WEAR_RNG = (random.Random(int(os.environ["LAVA_SEED"])) if os.environ.get("LAVA_SEED")
            else random.Random())


def round_wear(rounds, rate=None, rng=None):
    """The whole points rounds of fire take off a gun. Durability is stored
    in whole points (accounts.Store writes it through int()), so the share
    of a point is rounded up with its own chance: half a point a round is a
    point every other round on average, and never a bar that does not move."""
    exact = rounds * (WEAR_PER_ROUND if rate is None else rate)
    whole = int(math.floor(exact))
    if (WEAR_RNG if rng is None else rng).random() < exact - whole:
        whole += 1
    return whole


def pull(si, mode, ammo):
    """Return (projectiles, rounds) for the actual magazine.

    The public emitter fires three rays per battery, up to 1/2/3 batteries.
    Other shotguns, including private templates, spend one shell per charge.
    """
    shots = si["fire_mods"][mode]
    if si.get("weapon_type") == items.SHOTGUN:
        if si.get("type") == 1570:
            capacity = mode + 1
            rounds = min(capacity, ammo)
            return shots * rounds // capacity, rounds
        return shots, 1
    shots = min(shots, ammo)
    return shots, shots


# What one trigger pull is resolved with. cone is how wide the bullets
# scatter per hex of flight (cone_of); crit is a chance in percent before the
# target's evasion; opt_lo..opt_hi is the optimal band where crits are
# possible and the damage floor rises (wiki); skill and spec say where the
# experience goes (None for a mob). through: a round that hits goes on into
# the next body on its line (THROUGH_TYPES); at_players: a round may hit a
# player it was not aimed at (not with a gun a quest lends, quests.lent).
# sdmin/sdmax are the gun's independent stamina damage. Creature curves
# define only health damage, so their extra stamina component stays zero.
# hit_cap bounds the ordinary player's accuracy through that same scatter;
# the range's original rules and NPC attacks retain the default of 1.
Weapon = namedtuple("Weapon", "num_shots dmin dmax opt_lo opt_hi max_range "
                              "piercing cone crit skill spec through at_players sdmin sdmax hit_cap hp_multiplier sp_multiplier base_crit accuracy_curve accuracy_floor player_hit_multiplier player_hit_falloff mg_profile",
                    defaults=(False, True, 0, 0, 1.0, 1.0, 1.0, None, None, None, 1.0, 0.0, None))


def prepare_ammunition(weapon, ammo):
    """Keep G-ammo damage outside base bounds and the critical chance."""
    if not items.gold_round(ammo):
        return weapon, ammo
    prepared = weapon._replace(hp_multiplier=weapon.hp_multiplier * ammo.get('dam_mod', 1),
                               sp_multiplier=weapon.sp_multiplier * ammo.get('st_mod', 1))
    return prepared, dict(ammo, dam_mod=1, st_mod=1)


def ammunition_damage(weapon, hp, sp, stamina_left, *, overflow_to_health=False, pvp_ranged=False):
    """Apply bonuses once without discarding the armour's HP/SP split.

    Keep the raw split available to policies and legacy callers. Native
    Ordinary projectiles retain penetrating HP damage; only unspent SP
    damage, including ammunition bonuses, overflows into health.
    Critical stamina is handled by final_damage after the HP guard instead.
    """
    total = hp + sp
    hp = math.floor(hp * weapon.hp_multiplier + 1e-9)
    sp = math.floor(sp * weapon.sp_multiplier + 1e-9)
    left = max(0, stamina_left)
    if overflow_to_health:
        if pvp_ranged and sp >= left and weapon.sp_multiplier >= weapon.hp_multiplier:
            # The common damage bonus can overflow. Extra stamina-only
            # power (e.g. SHK) cannot turn better armour into more HP loss.
            # Round the common pool once at exhaustion, keeping direct HP.
            return max(hp, math.floor(total * weapon.hp_multiplier + 1e-9) - left), left
        return hp + max(0, sp - left), min(sp, left)
    return hp, min(left, sp)


def final_damage(hp, sp, *, critical=False, hp_limit=None, pvp_ranged=False):
    """Apply impact limits and the per-projectile critical stamina policy.

    Ranged PvP critical projectiles drain health only. Other critical hits
    retain their stamina cap after ammunition and the HP guard. Ordinary
    projectiles have already spent available SP in ammunition_damage; this
    cap affects only their HP component, never their ordinary SP loss.
    """
    if hp_limit is not None:
        hp = min(hp, max(0, hp_limit))
    if critical:
        sp = 0 if pvp_ranged else min(sp, hp)
    return hp, sp


def machinegun_burst_limit(shooter, target, weapon):
    """Above 90% HP, leave at least 30% of impact HP after one MG pull.

    Players three or more levels below the shooter are excluded. Once hurt
    to 90% or less the player may be finished normally. Check once per body;
    final_damage applies the critical stamina policy after this HP limit.
    Accuracy, critical chance, ammunition and AP keep their own rules.
    """
    if not target.is_player or weapon.num_shots <= 1:
        return None
    if shooter.is_player:
        if weapon.spec != SPEC_OF_WEAPON[items.MACHINEGUN]:
            return None
    else:
        type_id = getattr(shooter.stats, 'weapon_type_id', None)
        params = items.params_of(type_id) if type_id is not None else None
        if not params or params.get('weapon_type') != items.MACHINEGUN:
            return None
    if shooter.level - target.level >= 3:
        return None
    vital = target.vitals()
    if vital['hcur'] * 10 <= vital['hmax'] * 9:
        return None
    return vital['hcur'] * 7 // 10


def checked_weapon(original, prepared):
    """Validate optional attack preparation before any acceptance side effect."""
    if not isinstance(prepared, Weapon):
        raise ValueError("Weapon preparation must return a Weapon")
    weapon_accuracy.validate(prepared.accuracy_curve)
    weapon_accuracy.validate_floor(prepared.accuracy_floor)
    if (isinstance(prepared.player_hit_multiplier, bool)
            or not isinstance(prepared.player_hit_multiplier, (int, float))
            or not math.isfinite(prepared.player_hit_multiplier)
            or not 0 < prepared.player_hit_multiplier <= 1
            or prepared.player_hit_multiplier < 1 and prepared.accuracy_curve is None):
        raise ValueError('Invalid prepared player accuracy multiplier')
    if prepared.mg_profile not in (None, 'bren', 'm60'):
        raise ValueError('Invalid machinegun accuracy profile')
    if (isinstance(prepared.player_hit_falloff, bool)
            or not isinstance(prepared.player_hit_falloff, (int, float))
            or not 0 <= prepared.player_hit_falloff < 1
            or prepared.player_hit_falloff and prepared.accuracy_curve is None):
        raise ValueError('Invalid prepared player accuracy falloff')
    if (isinstance(prepared.hit_cap, bool) or not isinstance(prepared.hit_cap, (int, float))
            or not math.isfinite(prepared.hit_cap) or not 0 < prepared.hit_cap <= 1):
        raise ValueError("Invalid prepared weapon field: hit_cap")
    for field in ('hp_multiplier', 'sp_multiplier'):
        value = getattr(prepared, field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError("Invalid prepared weapon field: " + field)
    if prepared.base_crit is not None:
        value = prepared.base_crit
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or not 0 <= value <= prepared.crit):
            raise ValueError("Invalid prepared weapon field: base_crit")
    if prepared is original:
        return original
    for field in ('num_shots', 'skill', 'spec', 'through', 'at_players'):
        if getattr(prepared, field) != getattr(original, field):
            raise ValueError("Weapon preparation changed attack identity: " + field)
    for field in ('dmin', 'dmax', 'sdmin', 'sdmax', 'opt_lo', 'opt_hi', 'max_range', 'piercing', 'cone', 'crit'):
        value = getattr(prepared, field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError("Invalid prepared weapon field: " + field)
        if field != 'crit' and value < 0:
            raise ValueError("Negative prepared weapon field: " + field)
        if field in ('dmin', 'dmax', 'sdmin', 'sdmax') and type(value) is not int:
            raise ValueError("Prepared damage must use integer bounds: " + field)
    if prepared.dmin > prepared.dmax or prepared.sdmin > prepared.sdmax or prepared.opt_lo > prepared.opt_hi:
        raise ValueError("Invalid prepared weapon bounds")
    return prepared


def checked_melee(bounds):
    if (not isinstance(bounds, (tuple, list)) or len(bounds) != 2
            or any(type(value) is not int or value < 0 for value in bounds)
            or bounds[0] > bounds[1]):
        raise ValueError("Invalid prepared melee bounds")
    return tuple(bounds)


def now():
    return asyncio.get_running_loop().time()


def roll(chance, rng=None):
    """The wiki's test: a number from 1 to 100, at or under the chance."""
    return (RNG if rng is None else rng).randint(1, 100) <= chance


def roll_fractional(chance, rng=None):
    """Continuous percent roll for opposed ordinary PvP ratings only."""
    return (RNG if rng is None else rng).random() * 100 < chance


# --- what a dead player loses -----------------------------------------------

_GOLD = {}


def gold_item(type_id):
    """Whether a type is a gold thing -- one of the owner's «голд-предметы»,
    which never fall off a dead player.

    A thing's currency is its price: cost is what a stall asks in afro, g_cost
    in hundredths of an ounce (items._common), and a type priced in gold
    alone is sold for gold alone (Inventory.buy refuses the afro code for
    it, and repair() restores it for its g_cost). That decides first. A type
    with both prices -- the tickets, the upgrade blueprints, the 9 mm rounds
    a newcomer is given -- is bought with afro and is an afro thing.

    Then the game's own label: the original's name tag [G], which reaches
    the player as "(G)" (orig_texts.item_name), is a gold copy whatever a
    wiki column linked to it by its icon says. And where no table names a
    price at all the designed frame's afro figure is a guess, so the gold
    mark of the internal name decides: a "_G_" piece of
    clothing is the gold copy of its [A] twin even though the frame prices
    both at 80 afro. A written afro price is believed over the name: the
    stun bolts "Ammo_stun_bolt_gold_10" are sold for afro in their article.
    (The gold line's upgrade blueprints "bpg_damage_25_gold_lvl*", which
    their articles price in both, are sold for gold alone since 2026-09-28,
    items.GOLD_PRICE_ONLY, so the price makes them gold things.)

    A gold ingot of 1, 5 or 10 ounces (items.GOLD_INGOTS, "New_Gold_Ingot_*")
    is never a gold thing, whatever its name and its prices: gold is what
    it is made of, and the bosses drop it -- the Nubian valley's and
    Вади-Хальфа's. The owner's «голдовое оружие и сэты не падают» is about
    gear bought for gold -- «это не лут» -- and the ingot is loot, which
    falls («любой лут должен падать»). It carries a gold price since
    2026-10-09, for which Мортимер sells it, beside its afro one; the
    rule above would still say afro, and the ingot is named here so that no
    change of a price can move it.
    """
    type_id = int(type_id)
    cached = _GOLD.get(type_id)
    if cached is None:
        cached = _GOLD[type_id] = _gold_item(type_id)
    return cached


def _gold_item(type_id):
    return items.gold_item_fields(type_id, items.params_of(type_id) or {})


def drops_on_death(type_id):
    """Whether a thing of this type may fall off a dead player at all; how
    likely it is to, and how much of a stack, is death_losses'.

    Every thing may: the owner's rule is «Каждая вещь с шансом 30%». Kept
    on the body whatever the roll:

      * a gold thing (gold_item) -- «если голд-предметы, то они не падают»;
      * a P item (items.premium), including released Afro-priced P gear;
        and one the owner took out by name (items.out_of_game,
        data/retired.json items): a bag on the ground would pass it on;
      * a quest's own thing, the quest flag of its frame: it belongs to the
        quest, as at the stall, in the post, at the auction and in a barter
        (Inventory.sell, mail, auction, barter.tradable), and no mob drops
        one either (mobs.droppable);
      * a weapon with an applied blueprint, including a sharpened knife;
      * a thing a quest hands over when it is taken -- a parcel, provisions
        to carry (quests.kept_on_death, the owner's decision of 2026-09-26):
        fallen into a bag on the ground, it would leave a delivery that
        can never be handed in;
      * a thing whose hand-made record in data/loot_manual.json or
        data/heal_manual.json says drop_on_death 0, including the sleeping
        bag exchanged for camel skins. The mine's emeralds, which the
        game itself said could not be lost («Падающие в шахте изумруды
        нельзя потерять при гибели персонажа», texts.xml 59937), fall by
        the owner's rule («любой лут должен падать в том числе из шахты»),
        as the gold sand does and the gold ingots;
      * the developers' own gun (items.ADMIN_GUN), which is a tester's and
        nothing a player can buy: dropped by a tester killed in the open,
        it would be one.

    The wiki's own column, "Шанс выпадения при смерти", is not asked any
    more. It reached data/items_wiki.json as a flag: 88 of the 1 270 records
    say "да", 556 say "нет" and 626 do not tabulate it. Read as a rule, the
    556 would keep most of what a player carries -- the quest parts, the
    tickets, the blueprints, whole families of rounds and medicines -- out
    of the owner's "each thing", so it stays a note of the old game's and
    decides nothing here.
    """
    type_id = int(type_id)
    for rec in (items.loot_manual().get(type_id), items.heal_manual().get(type_id)):
        if rec is not None and "drop_on_death" in rec and not rec["drop_on_death"]:
            return False
    si = items.params_of(type_id)
    import caravan_cargo
    import craft
    if type_id in new_year.TREE_GIFTS:
        return False
    if si is None or si.get("quest") or type_id == items.ADMIN_GUN \
            or type_id in caravan_cargo.PACKS \
            or type_id in prototype.KEPT_ON_DEATH or type_id == items.EMITTER_KNIFE \
            or type_id in items.PERSONAL_QUEST_REWARDS:
        return False
    if craft.modified_weapon(type_id):
        return False
    if quests.kept_on_death(type_id):
        return False
    return not items.premium(type_id) and not items.out_of_game(type_id) and not gold_item(type_id)


def pieces_of(row):
    """How many of a thing a row is: a stack's size, one of anything else."""
    return row["count"] if items.heapable(row["type_id"]) else 1


def bag_share(row, rng=None):
    """How many pieces of one backpack row fall.

    A single thing, and a stack of one or two, fall whole with
    BAG_DROP_CHANCE. A stack of three and more loses a third of itself,
    round(count / 3), every time, and keeps the rest under its own serial.

    The owner's "each thing with a chance of 30%" counts pieces: two hundred
    rounds are two hundred things, and thirty per cent of each is sixty on
    average. A third is the whole-number share nearest that which a player
    can be told in one word ("стопка теряет треть") -- 67 of 200, 7 of 20,
    1 of 3 or 4 -- and it is the same share every time, so a stack is never
    wiped out or spared whole by luck. It fails only where a third is less
    than one piece: round(1/3) is 0, a stack that could never fall, and
    round(2/3) is 1, a half. So one and two roll as a single thing does,
    and go whole or not at all. count / 3 is never a half, so round() has
    no tie to break.
    """
    n = pieces_of(row)
    if row['root'] == items.HEAL and items.heapable(row['type_id']):
        # Stacking must keep the old independent 30% loss per single dose.
        return sum(roll(BAG_DROP_CHANCE, rng) for _ in range(n))
    if n >= 3:
        return int(round(n / 3.0))
    return n if roll(BAG_DROP_CHANCE, rng) else 0


def death_losses(rows, locked=(), rng=None):
    """What falls off a dead player: (row, pieces) for each row that loses
    anything, in the order of the rows given (Inventory.rows: by serial).

    Only two places are looked in. The six clothing slots (inventory.
    WEAR_SLOTS: head, shirt, armour, belt, trousers, boots -- everything the
    client draws on the body and describes by ss_si_wear, the belt as much
    as the rest) are the owner's «одежда»: each piece that may fall at all
    does so with WEAR_DROP_CHANCE. The backpack (inventory.BAG) is his
    «рюкзак»: each row there loses bag_share. The two hands hold weapons and
    medicines, which are neither, and keep what they hold; the bank is not
    on the body; what lies on the table in a barter (locked) is not in the
    backpack either -- though Fighter.die ends the barter first, and it
    comes back to it. At most one worn armour piece is lost; the belt
    rolls separately. Multiple successful armour rolls choose uniformly,
    so inventory order does not favour the first slot. Backpack losses
    retain their existing rules.
    """
    out = []
    for row in rows:
        # Storage and hands never lose items here. Exclude them before the
        # static death-protection lookup, especially for a large bank.
        if row['slot'] not in inventory.WEAR_SLOTS and row['slot'] != inventory.BAG:
            continue
        if row["uniq"] in locked or not drops_on_death(row["type_id"]):
            continue
        if row["slot"] in inventory.WEAR_SLOTS:
            if roll(WEAR_DROP_CHANCE, rng):
                out.append((row, pieces_of(row)))
        elif row["slot"] == inventory.BAG:
            n = bag_share(row, rng)
            if n:
                out.append((row, n))
    armour = [row["uniq"] for row, _n in out
              if row["slot"] in inventory.WEAR_SLOTS and row["slot"] != inventory.BELT]
    if len(armour) > 1:
        chosen = armour[(rng or RNG).randint(0, len(armour) - 1)]
        out = [(row, n) for row, n in out if row["uniq"] not in armour or row["uniq"] == chosen]
    return out


# At most this many things are named in the line about what fell; the rest
# are counted, so that a full backpack does not make a screenful of chat.
LOST_NAMED = 8


def lost_line(plan):
    """The chat line that tells a dead player what fell off the body:
    plan is Fighter.drop_on_death's, (row, None for whole or the pieces
    split off). The names are the ones the client shows (names.ALL, the
    class line after "$" cut off, as the client cuts it)."""
    said = []
    for row, part in plan:
        name = names.text(items.STRING_ID_OFFSET + row["type_id"]).split("$")[0].strip()
        n = pieces_of(row) if part is None else part
        said.append("%s (%d шт.)" % (name, n) if items.heapable(row["type_id"])
                    else name)
    text = ", ".join(said[:LOST_NAMED])
    if len(said) > LOST_NAMED:
        text += " и ещё %d" % (len(said) - LOST_NAMED)
    return ("При гибели выпало: %s. Всё это лежит в мешке там, где вы погибли."
            % text)


def notify_medicine_refusal(session, refusal):
    code, message = refusal
    if code == inventory.RES_UNWORDED:
        session.send("medicineNotice", message=message)
    else:
        session.answer(message)


def medicine_refusal(healer, vitals, params):
    """Normal healing only. Recheck both the user and patient before spending."""
    mask = params.get("need_skills_m", 0)
    if mask and mask & (1 << progression.MEDICINE):
        required = inventory.unpacked(mask, params.get("need_skills"),
                                      progression.SKILLS)[progression.MEDICINE]
        if healer.character().skill_level(progression.MEDICINE) < required:
            return inventory.RES_LEVEL, f"Для применения нужен навык «Медицина» {required}."
    hp = params.get("max_h_rest", 0) > 0
    sp = params.get("max_st_rest", 0) > 0
    if hp or sp:
        if ((hp and vitals["hcur"] < vitals["hmax"]) or
                (sp and vitals["scur"] < vitals["smax"])):
            return None
        if hp and sp:
            return inventory.RES_UNWORDED, "Здоровье и выносливость уже полностью восстановлены."
        if hp:
            return inventory.RES_UNWORDED, "Здоровье уже полностью восстановлено."
        return inventory.RES_UNWORDED, "Выносливость уже полностью восстановлена."
    return None


def remember_exit_cell(sess):
    """Some transfers set the destination before the old room is left."""
    fighter = getattr(sess, 'combat', None)
    visit = getattr(fighter, '_aim_visit', None)
    if visit is not None and 'exit_cell' not in visit:
        visit['exit_cell'] = fighter.cell


def parse_target(value):
    """(target type, id) from the ss_use target BigUINT: one hex digit of
    type, then the id padded to eight (MDString.createBigUINT). 1 is an
    entity, 0 a hex. None, None for anything else."""
    text = str(value or "").strip().lower()
    if not text:
        return None, None
    try:
        return int(text[:-8] or "0", 16), int(text[-8:], 16)
    except ValueError:
        return None, None


# --- the formulas ---------------------------------------------------------

def spec_or_zero(ch, idx):
    """An unlearned specialisation counts as 0 in a chance, not as -1."""
    return max(0, ch.spec_level(idx)) if idx is not None else 0


def melee_hit_chance(ch, spec):
    return 49 + 1.25 * ch.skill_level(progression.MELEE) + 5 * spec_or_zero(ch, spec)


# --- a bullet's flight, wiki "Расчет углового отклонения" ---------------------
#
# No dodge against a bullet: the design scatters the shot and lets the ground
# decide. Spread modifier МР = (1 + (0.7 - 0.65/20 * Стрельба) + (0.8 - 0.75/5
# * spec)) * TargetSize * Ammo.Precision_Mod, a random direction inside it,
# a flight simulated hex by hex, the target 0.3 m wide. The gun's TargetSize
# is read as the client reads it (FireArm.countAccuracy: the tooltip's
# «разброс на 100 метров» = 100 * target_size / max_range): the width the
# scatter has grown to at max_range, in hexes, a hex being a metre. So the
# scatter is a cone, cone_of() wide per hex of flight, and a bullet that
# lands within TARGET_SIZE of its line hits. «Наиточнейшее оружие имеет
# разброс равный площади цели»: a 0.3 gun in a master's hands (factor 1.1)
# at its full range is 0.33 wide, the target itself. A novice's factor is
# 2.5, so the same gun hits every time inside 0.9 of its range, a Walther
# (0.8 over 10 hexes) past two hexes one time in three at five.
TARGET_SIZE = 0.3


def spread_factor(skill, spec):
    """The МР bracket: 2.5 for nobody, 1.1 at Стрельба 20 and spec 5."""
    skill = max(0, min(progression.SKILL_MAX, skill))
    spec = max(0, min(progression.SPEC_MAX, spec))
    return 1 + (0.7 - 0.65 / 20.0 * skill) + (0.8 - 0.75 / 5.0 * spec)


def cone_of(factor, target_size, acc_mod, max_range):
    """How wide the scatter is per hex of flight: a bullet's sideways reach
    at distance d is cone * d / 2 either way."""
    if max_range <= 0:
        return 0.0
    return factor * target_size * acc_mod / float(max_range)


def hit_probability(cone, dist, hit_cap=1.0):
    """What the scatter leaves of a shot at this distance, 0..1: the
    target's width over the cone's, limited by the prepared accuracy cap."""
    width = cone * dist
    return min(hit_cap, 1.0 if width <= TARGET_SIZE else TARGET_SIZE / width)


def weapon_hit_probability(weapon, dist):
    """The accepted ordinary curve, or the unchanged native/range profile."""
    if weapon.accuracy_curve is not None:
        return min(weapon.hit_cap, weapon_accuracy.probability(
            weapon.accuracy_curve, dist, weapon.max_range, weapon.accuracy_floor))
    return hit_probability(weapon.cone, dist, weapon.hit_cap)


def _smoothstep(distance, start, end):
    x = min(1., max(0., (distance - start) / max(1., end - start)))
    return x * x * (3. - 2. * x)


def player_hit_probability(weapon, dist):
    """Apply the burst penalties after blueprint floors, on the same ray."""
    chance = weapon_hit_probability(weapon, dist) * weapon.player_hit_multiplier
    if weapon.accuracy_curve is None or weapon.spec != SPEC_OF_WEAPON[items.MACHINEGUN]:
        return chance
    # Each family shares its distance adjustments across modes, including
    # partial magazines. Critical bands still come from the selected mode.
    if weapon.player_hit_falloff and dist > 4:
        chance *= 1. - weapon.player_hit_falloff * _smoothstep(dist, 4., weapon.opt_hi)
    if weapon.mg_profile in ('bren', 'm60'):
        if weapon.mg_profile == 'bren':
            chance *= .76 + .24 * _smoothstep(dist, 7., 12.)
        else:
            chance *= 1. - .12 * _smoothstep(dist, 19., 25.)
        chance *= 1. - .32 * _smoothstep(dist, 16., 34.)
    elif weapon.player_hit_multiplier < 1 and dist > 14:
        chance *= 1. - .40 * _smoothstep(dist, 14., 34.)
    return chance


def bullet_offset(cone, dist, rng=None):
    """Where in the cone this bullet went: a sideways distance from the line
    of aim, at the target's distance, signed."""
    half = cone * dist / 2.0
    return (RNG if rng is None else rng).uniform(-half, half)


# --- the line of fire: who else stands on it, DESIGNED (2026-10-04) ----------
#
# The wiki kept the scatter and lost the rest, so these three are the
# owner's choice. A round that misses flies on and hits the first body on
# its way (a stray). A rifle's or a machine gun's round that hits goes on
# into the next body on its line for half the damage, and stops there. A
# body on the line between the shooter and the mark is cover: each one
# takes a third of the target's width off the window a round has to land
# in, and a round that would have hit but for the cover hits the cover.
#
# A body is what a round may hit (RoomCombat.bodies): for a player's round
# a creature that fights (MobStats.can_attack -- a box, a heap of ore or a
# Tir target is not one, nor are the traders, who are no mobs at all) and
# where players may be attacked any player outside the shooter's party;
# for a creature's round any player. Whoever cannot be hit is no cover
# either: a round passes a party member as if he were not there.
THROUGH_TYPES = frozenset((items.RIFLE, items.MACHINEGUN))
THROUGH_SHARE = 0.5
COVER_SHARE = 1.0 / 3
BUSH_DAMAGE_NUMERATOR, BUSH_DAMAGE_DENOMINATOR = foliage.damage_ratio()


def on_target(offset, window=TARGET_SIZE):
    return abs(offset) <= window / 2.0


def cover_window(covers):
    """The width a round has to land in with this many bodies in front of
    the mark: a third of the target off for each, nothing left at three."""
    return TARGET_SIZE * max(0.0, 1.0 - COVER_SHARE * covers)


def bodies_between(loc, a, b, bodies):
    """The bodies (cell -> body) on the straight line strictly between two
    hexes, nearest first: the hexes line_of_fire samples for a wall."""
    w = loc.width
    ax, ay = mobs.real(a, w)
    bx, by = mobs.real(b, w)
    steps = max(1, int(math.ceil(mobs.hex_distance(a, b, w) * 2)))
    out = []
    for i in range(1, steps):
        t = i / float(steps)
        c = mobs.cell_at(ax + (bx - ax) * t, ay + (by - ay) * t, w, loc.height)
        body = bodies.get(c) if c not in (a, b) else None
        if body is not None and body not in out:
            out.append(body)
    return out


def stray(loc, a, aim, offset, max_range):
    """Where a bullet that passed its mark comes down: flight() over an
    empty room."""
    return flight(loc, a, aim, offset, max_range)[1]


_FlightGeometry = namedtuple('_FlightGeometry', 'key ax ay tx ty dx dy distance ux uy steps')


def _flight_geometry(loc, origin, aim, max_range):
    """Fixed geometry for one synchronous burst, not for individual rays."""
    ax, ay = mobs.real(origin, loc.width)
    tx, ty = mobs.real(aim, loc.width)
    dx, dy = tx - ax, ty - ay
    distance = math.hypot(dx, dy)
    ux, uy = (dx / distance, dy / distance) if distance else (0., 0.)
    steps = max(1, int(math.ceil(max_range * 2))) if distance else 1
    return _FlightGeometry((origin, aim, loc.width, max_range),
                           ax, ay, tx, ty, dx, dy, distance, ux, uy, steps)


def ray_body_distance(loc, origin, aim, offset, body_cell, *, geometry=None):
    """Position of a body's center along this bullet's actual ray."""
    if geometry is None or geometry.key[:3] != (origin, aim, loc.width):
        geometry = _flight_geometry(loc, origin, aim, 0)
    _key, ax, ay, _tx, _ty, dx, dy, distance, _ux, _uy, _steps = geometry
    if not distance:
        return 0.0
    # Keep this projection's arithmetic distinct from flight's normalization.
    rx, ry = dx - dy / distance * offset, dy + dx / distance * offset
    ray_length = math.hypot(rx, ry)
    bx, by = mobs.real(body_cell, loc.width)
    return ((bx - ax) * rx + (by - ay) * ry) / ray_length


def flight(loc, a, aim, offset, max_range, bodies=None, past=0.0, *, bush_hits=None, ground=None,
           body_width=None, geometry=None):
    """A round's way out from hex a: (the bodies it passes through, nearest
    first, and faWall at the first obstacle or else faMiss where it runs out
    at max_range). Its line goes through the point offset sideways at the
    aim. bodies is cell -> body; a body is passed when its hex is, and only
    farther out than past hexes (a round that hit its mark goes on from
    there).

    bush_hits optionally receives the distance to the first crossed bush.
    ground reuses the burst's obstacle view instead of rebuilding it per pellet.
    geometry reuses fixed inputs for the same origin, aim and prepared range.
    body_width narrows body collisions without changing wall or foliage geometry;
    None keeps the legacy hex collision used by uncapped weapons.

    A mark on the hex the round starts from -- a creature come back on its
    spawn hex under the player, one he walked onto, the ground at his own
    feet -- gives the line no direction: it passes nobody and lands about
    the aim. That answer is the same pair as every other: when flight()
    began to name the bodies (2026-10-04) this one kept the bare end, and
    burst read the letters of "faMiss" as the bodies a round went through
    (production, 2026-10-09: 'str' object has no attribute 'sp_now')."""
    bodies = bodies or {}
    w, h = loc.width, loc.height
    if geometry is None or geometry.key != (a, aim, w, max_range):
        geometry = _flight_geometry(loc, a, aim, max_range)
    _key, ax, ay, tx, ty, _dx, _dy, d, ux, uy, steps = geometry
    if d == 0:
        return [], ("faMiss", miss_at(tx, ty))
    px, py = tx - uy * offset, ty + ux * offset
    bx, by = px - ax, py - ay
    b = math.hypot(bx, by)
    bx, by = bx / b, by / b
    bushes = getattr(loc, 'bushes', ())
    first_bush = foliage.ray_crossing(
        bushes, w, h, (ax, ay), (bx, by), max_range, mobs.ROW_H
    ) if bush_hits is not None else None
    if ground is None:
        ground = _Sights(loc) if getattr(loc, "shoot_over", None) or bushes else loc
    x, y = tx, ty
    crossed = []
    for i in range(1, steps + 1):
        t = min(max_range, i / 2.0)
        nx, ny = ax + bx * t, ay + by * t
        if not (-0.5 <= nx < w and -mobs.ROW_H / 2 <= ny <= (h - 0.5) * mobs.ROW_H):
            break
        x, y = nx, ny
        c = mobs.cell_at(x, y, w, h)
        if c == a:
            continue
        if c in ground.obstacles:
            return crossed, ("faWall", dict(hex=c))
        if (bush_hits is not None and not bush_hits
                and first_bush is not None and first_bush <= t):
            bush_hits.append(first_bush)
        body = bodies.get(c)
        if body is None or body in crossed:
            continue
        distance = mobs.hex_distance(a, c, w)
        if distance <= past:
            continue
        if body_width is not None:
            # A crossed hex can be wider than the body or overlap max_range.
            cx, cy = mobs.real(c, w)
            along = (cx - ax) * ux + (cy - ay) * uy
            across = (cy - ay) * ux - (cx - ax) * uy
            if not weapon_accuracy.within_range(distance, max_range) or abs(across - offset * along / d) > body_width / 2:
                continue
        crossed.append(body)
    return crossed, ("faMiss", dict(x=round(x, 2), y=round(y, 2)))


def melee_crit(ch, spec):
    """Wiki: agility + melee * 2.5 + specialisation * 6, and the gear's crit
    on top. The card shows no melee crit to agree with; a "Крит +N" on a
    piece of clothing or a set is still a crit, whatever is in the hand."""
    return ch.attr(progression.AGILITY) + 2.5 * ch.skill_level(progression.MELEE) \
        + 6 * spec_or_zero(ch, spec) + ch.bonus_cp


def melee_crit_evade(ch):
    """Wiki: (agility + perception) / 2 + melee / 4 + specialisation, and
    the gear's anti-crit on top, as melee_crit takes its crit."""
    return (ch.attr(progression.AGILITY) + ch.attr(progression.PERCEPTION)) / 2.0 \
        + ch.skill_level(progression.MELEE) / 4.0 + spec_or_zero(ch, SPEC_FIST) \
        + ch.bonus_ce


def split_damage(dmg, armor, piercing, crit, sp_left, st_dmg=0):
    """(to HP, to SP) of a bullet. On a critical hit, the owner's rule
    (2026-10-10) is H to health and min(H, remaining SP) to stamina, with
    no overflow into health and no additional weapon stamina component.
    On an ordinary hit armour redirects part of H to stamina, as in wiki
    "Броня", on top of the weapon's S; missing stamina spills into health.
    """
    if crit:
        return dmg, min(dmg, max(0, sp_left))
    comp = max(0, int(armor - piercing))
    redirected = min(dmg, comp)
    s = st_dmg + redirected
    h = dmg - redirected
    if s > sp_left:
        h += s - max(0, sp_left)
        s = max(0, sp_left)
    return h, s


def melee_split(dmg, crit, sp_left):
    """A blow lands on stamina first and only the remainder on HP (wiki
    "Ближний бой"); a crit goes straight to HP."""
    if crit:
        return dmg, 0
    s = min(dmg, max(0, sp_left))
    return dmg - s, s


def miss_at(rx, ry):
    """faMiss lands near the aim point: x/y are in hex units (rx, ry), which
    DisplayLocScene scales by the cell size itself."""
    return dict(x=round(rx + RNG.uniform(-0.7, 0.7), 2),
                y=round(ry + RNG.uniform(-0.7, 0.7), 2))


class _Sights(object):
    """Hard terrain only: bullets pass range counters and verified bushes."""

    def __init__(self, loc):
        self.width, self.height = loc.width, loc.height
        self.obstacles = (loc.obstacles - getattr(loc, 'shoot_over', frozenset())
                          - getattr(loc, 'bushes', frozenset()))


def shot_wall(loc, a, b):
    """mobs.line_of_fire for a shot: the first obstacle between the hexes, or
    None. A range counter and verified bushes do not stop the shot; all
    remaining obstacles retain the original line_of_fire behaviour."""
    ground = _Sights(loc) if getattr(loc, "shoot_over", None) or getattr(loc, 'bushes', None) else loc
    return mobs.line_of_fire(ground, a, b)


# --- a bag on the ground --------------------------------------------------

def _visible_personal_drop(fighter, row):
    if row['type_id'] not in new_year.PERSONAL:
        return True
    mark = fighter.store.db.execute(
        'SELECT drop_owner, drop_reason FROM ground WHERE uniq=?', (row['uniq'],)).fetchone()
    return bool(mark and new_year.can_pick_up(row['type_id'], mark['drop_owner'], mark['drop_reason'],
                                             fighter.sess.char_id, time.time(), fighter.store))


def _ground_items(store, uniqs, *, lock=False):
    """Read an ordered bag snapshot. Lock by serial inside the pickup transaction."""
    if not uniqs:
        return []
    suffix = " FOR UPDATE" if lock and storage.using_postgres(store.db) else ""
    if len(uniqs) == 1:
        if not suffix:
            return [store.item(uniqs[0])]
        row = store.db.execute("SELECT * FROM items WHERE uniq = ? FOR UPDATE", uniqs).fetchone()
        return [dict(row) if row is not None else None]
    ordered = sorted(uniqs) if lock else uniqs
    found = {}
    for start in range(0, len(ordered), 256):
        part = ordered[start:start + 256]
        marks = ','.join('?' for _ in part)
        rows = store.db.execute(
            f"SELECT * FROM items WHERE uniq IN ({marks}) ORDER BY uniq" + suffix, part)
        for row in rows.fetchall():
            found[row['uniq']] = dict(row)
    # Keep missing entries and the caller's order, even across batch boundaries.
    return [found.get(uid) for uid in uniqs]


class LootBag:
    def __init__(self, cell, uniqs):
        self.cell = cell
        self.uniqs = list(uniqs)
        # uniq -> the epoch second that thing goes (LOOT_LIFETIME after it
        # was put down); expiry is the timer for the first of them.
        self.until = {}
        self.expiry = None
        self.expiry_failed = False
        self.published = False
        self.dropped_by = {}
        self.killers = set()
        self.marked_for = set()
        self.pending_removals = {}

    def remember_removal(self, row):
        # A retry may find no row after a lost commit reply or an armband sweep.
        self.pending_removals[row['uniq']] = dict(
            uniq=row['uniq'], type_id=row['type_id'], root=row['root'])

    def owns(self, char_id):
        return bool(char_id and char_id in self.killers)


INTERCEPT_PREPARE = 15.0


def interception_positions(room, occupied=(), rng=None):
    """Random free cells 8..15 hexes apart, connected without crossing exits.

    A bounded breadth-first search also keeps the walking distance at most
    fifteen steps. If the map has no such pair, the catch must not force
    two players into an adjacent or disconnected fight.
    """
    rng = RNG if rng is None else rng
    loc = room.loc
    blocked = set(loc.obstacles) | set(travel.exit_sides(loc)) | set(occupied)
    blocked.update(s.pos for s in room.players)
    for cells, _rec in travel.walk_ins(loc):
        blocked.update(cells)
    if room.combat is None:
        blocked.update(n.cell for n in room.npcs.values())
    else:
        blocked.update(n.cell for n in room.npcs.values() if n.root != world.MOB)
        blocked.update(m.cell for m in room.combat.mobs.values() if m.alive)
    starts = [c for c in range(loc.width * loc.height) if c not in blocked]
    rng.shuffle(starts)
    for start in starts:
        seen, fringe, choices = {start}, [start], []
        for _step in range(15):
            next_fringe = []
            for cell in fringe:
                for nb in progression.hex_neighbours(cell, loc.width, loc.height):
                    if nb in seen or nb in blocked:
                        continue
                    seen.add(nb)
                    next_fringe.append(nb)
                    if 8 <= mobs.hex_distance(start, nb, loc.width) <= 15:
                        choices.append(nb)
            fringe = next_fringe
            if not fringe:
                break
        if choices:
            return start, rng.choice(choices)
    return None


class Interception:
    """One shared loading grace period, followed by a duel without a shot."""

    def __init__(self, first, second):
        self.fighters = (first, second)
        self.until = now() + INTERCEPT_PREPARE
        for fighter in self.fighters:
            if fighter.interception is not None:
                fighter.interception.cancel()
            fighter.interception = self
        self.timer = asyncio.get_running_loop().call_later(INTERCEPT_PREPARE, self.finish)

    def finish(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        remaining = self.until - now()
        if remaining > 0:
            self.timer = asyncio.get_running_loop().call_later(remaining, self.finish)
            return
        first, second = self.fighters
        # A slow loader gets no new countdown. Start the duel when both
        # lenter handshakes have arrived; unloading or disconnect cancels it.
        rc = first.rc
        if (rc is None or second.rc is not rc
                or not first.present(rc) or not second.present(rc)):
            for fighter in self.fighters:
                fighter.show_prepare(0)
            return
        self.cancel()
        for fighter in self.fighters:
            rc.acquire_entry_targets(fighter)
        if not all(f.sess.loc.war and f.pvp_allowed() for f in self.fighters):
            return
        first.engage_player(second)
        rc.mark_foe(first, second)
        rc.mark_foe(second, first)
        rc.set_ws(True)

    def cancel(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        for fighter in self.fighters:
            if fighter.interception is self:
                fighter.interception = None
                fighter.show_prepare(0)


def prepare_interception(first, second):
    """Only a location permitting PvP can turn a map catch into a duel."""
    if all(not f.dead and f.sess.loc.war and f.pvp_allowed() for f in (first, second)):
        Interception(first, second)


# --- one player -----------------------------------------------------------

class Fighter:
    """The combat side of one session. Owned by server.Session as .combat."""
    is_player = True

    def __init__(self, sess):
        self.sess = sess
        self.ap = 0
        # Opponent -> last exchange time. A duel needs two living players;
        # one timestamp per player kept the winner fighting a corpse.
        self.duels = {}
        # loop time of the last hit this player gave or took -- a creature's
        # or a player's, his on anything -- from which the exit timer runs
        # (LEAVE_COMBAT_TIMEOUT, in_combat). Forgotten whenever the client
        # forgets its countdown: the room going to peace, and a new location.
        self.last_hit = -1e9
        # Entity ids of the players this client has been told are its enemies
        # here (lch;enemy, RoomCombat.mark_foe). The mark lives on the other's
        # walker in the client, so it is good until either of them walks in
        # afresh and the figure is built again.
        self.foes = set()
        self.interception = None
        self.dead = False
        self._aim_visit = None
        self.aim = None         # TimerHandle: a burst waiting for fire_times
        self.pending_attack = None
        self.aim_pose = None
        self.aim_started_at = None
        self.strike = None      # TimerHandle: a swing waiting for strike_time
        self.healing = None     # TimerHandle: a heal waiting for heal_time
        self.reloading = None   # TimerHandle: ammunition is applied on completion
        self.reload_plan = None
        self.healing_peace = True
        self.action_revision = 0
        self.hostile_action = False
        self.recovery_until = 0.0  # Committed attack; cannot be cancelled by a new command.
        self.reaim_after_move = 0.0
        self.pending_reaim = None
        self.immobile_until = self.cryo_until = 0.0
        self.camel_spit_next_at = 0.0  # One shared spit interval for both camels.
        self.walk_ap = None     # (cells, start time, already charged steps)
        self.damage_revision = 0  # Damage since the start of peaceful healing.
        self.hit_revision = 0     # Hits given/taken since healing started.
        self.loot = None        # cell of the bag the loot window is open on
        # Index sets of an rp_info being held back (hold_stats): a burst
        # that kills is paid twice in one breath, for the harm and at the
        # kill, and the client prints a «+N» for each rp_info it gets.
        self.held_stats = None
        # Things that ran out of that bag while its window was open, as
        # (uniq, type_id, root) rows: the window still shows them, since
        # nothing can tell it otherwise (RoomCombat.expire_bag), and a
        # take-all moves them into the bag on the client (ss_upd 3).
        self.ran_out = []
        self.regen_at = 0.0
        # The AP maximum last sent by lenter or c_ap, None before first entry.
        self.amax_sent = None

    # --- plumbing ------------------------------------------------------------
    @property
    def store(self):
        return self.sess.inv.store

    @property
    def rc(self):
        """The room's combat state, or None off any room (the map)."""
        room = self.sess.room
        return room_combat(room, self.store) if room is not None else None

    def ack(self, res):
        self.sess.send("cmdAck", res=res)

    def character(self):
        return self.sess.character()

    # --- as an entity in a fight -------------------------------------------
    @property
    def eid(self):
        return self.sess.pid

    @property
    def cell(self):
        """Where the figure is now, not where it is going: a walk takes
        HEX_MS a hex on the client, and a creature must not bite, nor take
        for a target, a player still running towards it from across the
        room (Session.live_cell). A seat without walks (the suites' own
        sessions) stands on its pos."""
        live = getattr(self.sess, "live_cell", None)
        return live() if live is not None else self.sess.pos

    @property
    def alive(self):
        return not self.dead

    @property
    def level(self):
        return self.character().level

    @property
    def hp_max(self):
        return self.character().hp_max

    @property
    def ap_max(self):
        """AP ceiling last sent to the bar, including equipment and skill bonuses."""
        if self.amax_sent is not None:
            return self.amax_sent
        return self.character().ap_ceiling

    def vitals(self):
        return self.character().vitals()

    def sp_now(self):
        return self.vitals()["scur"]

    def apply_damage(self, hdmg, sdmg):
        """Take a hit. Through the Character, whose save() writes hp/sp back
        on logout; anything written past it would be undone."""
        ch = self.character()
        v = ch.vitals()
        ch.hp = max(0, v["hcur"] - hdmg)
        ch.sp = max(0, v["scur"] - sdmg)
        # Armour is what took the blow, so armour is what it costs. One piece
        # per hit, chosen by the roll -- this is the only place every hit on a
        # player passes through, from a mob, from a burst or from a blade.
        if hdmg > 0 or sdmg > 0:
            self.damage_revision = getattr(self, "damage_revision", 0) + 1
            try:
                self.sess.inv.wear_worn(1)
            except Exception:                    # never let a bag fault stop a fight
                log.exception("  ..    wearing armour failed")
        return ch.hp <= 0

    def dodge_melee(self):
        return progression.melee_evade(self.character())

    def crit_evade_melee(self):
        return melee_crit_evade(self.character())

    def crit_evade_ranged(self):
        """The card's anti-crit for the weapon in hand (CharInterface.showKrit);
        with no firearm, the pistol row, the one the card would show first --
        but the card shows nothing then, so its set counted twice
        (inventory.card_repeat) is left out, as melee leaves it out."""
        gun = self.primary()
        if gun is not None and gun["root"] == items.FIRE_ARM:
            wt = (items.params_of(gun["type_id"]) or {}).get("weapon_type", items.PISTOL)
            pair = progression.crit_chance(self.character(), wt)
        else:
            pair = progression.crit_chance(self.character(), items.PISTOL, card=False)
        return pair[1] if pair else 0

    def armor(self):
        """The card's armour: base plus armor_class over the six clothing
        slots (CharInterface.showArmorLevel)."""
        import armor_policy
        worn = sum(armor_policy.effective(items.params_of(r["type_id"]) or {}, self.character().level)
                   for r in self.sess.inv.rows(slots=inventory.WEAR_SLOTS)
                   if r["slot"] in inventory.WEAR_SLOTS and r['brk'] > 0
                   and not items.residence_gear_use_error(r["type_id"], self.character()))
        active = getattr(self.sess, 'effects', None)
        return progression.armor_class(self.character(), worn, active.bonus['armor'] if active else 0)

    def present(self, rc, *, allow_preparing=False):
        if (self.dead or rc is None or (not allow_preparing and self.preparing())
                or self.sess not in rc.room.players):
            return False
        import event_access
        if event_access.configured(getattr(rc.room.loc, 'id', None)) is None:
            return True
        return event_access.denied(rc.store, rc.room.loc.id, self.level,
                                   char_id=self.sess.char_id, room=rc.room) is None

    def preparing(self):
        grace = getattr(self, "interception", None)
        return grace is not None and now() < grace.until

    def show_prepare(self, seconds, viewer=None):
        """Player.prepare subtracts two; time=0 must clear its stored flag."""
        room = self.sess.room
        if room is None or self.sess not in room.players:
            return
        params = dict(id=self.eid, time=math.ceil(seconds) + 2 if seconds > 0 else 0)
        if viewer is None:
            room.broadcast(("prepare", params))
        else:
            cmd, fields = rooms.viewer_frame("prepare", params)(viewer)
            viewer.send(cmd, **fields)

    def primary(self):
        return self.sess.inv.in_slot(inventory.PRIMARY)

    # --- session hooks -----------------------------------------------------
    def entered(self):
        """After Room.enter: start the room's clock and hand the client the
        empty effect list it would otherwise never hear about."""
        rc = self.rc
        if rc is None:
            Fighter.send_medicine_cooldown(self)
            return
        self.ap = self.ap_max
        self.regen_at = now() + REGEN_PERIOD
        # Every figure here is new to this client, and neutral.
        self.foes = set()
        # And its exit countdown is not running: a new location is a new
        # LocationInterface (SceneShifter.locationScene), which starts with
        # the way out open until a hit here starts the count.
        self.last_hit = -1e9
        rc.player_entered(self)
        # A full replacement of the list (EffectManager.e_list); empty is a
        # list too, and mobi_id=0 resolves to the gamer (PlayerRegister).
        self.resend_room()

    def resend_room(self, resumed=False):
        """Restore a client's view without resetting the ongoing fight."""
        Fighter.send_medicine_cooldown(self)
        rc = self.rc
        if rc is None:
            return
        active = getattr(self.sess, 'effects', None)
        if active is not None:
            active.send_list()
        else:
            self.sess.send("e_list", mobi_id=0, effects=[])
        if resumed:
            self.sess.send("lch", ws=int(rc.room.ws))
            self.sess.send("c_ap", ap=self.ap)
            for foe in self.foes:
                if rc.actor(foe) is not None:
                    self.sess.send("lch", enemy=foe)
            for mob in rc.mobs.values():
                if mob.target is self:
                    self.sess.send("lch", enemy=mob.eid)
            for other in rc.fighters():
                if other.preparing():
                    other.show_prepare(other.interception.until - now(), viewer=self.sess)
            # Death while the new client was loading may precede its
            # Location; persInfo was still alive at login.
            if self.dead:
                self.sess.send("lch", dead=0)
        # Corpses, both ways round. Someone who logged out dead walks in as
        # one, and the figure the room has just built for them has to fall
        # over (DisplayLocScene.dead); anyone already lying here has to be a
        # corpse on the newcomer's screen too. Never about oneself:
        # Resurrector.lch reads lch;dead=0 as "open the regeneration window",
        # and that window is already up from persInfo;death.
        if self.dead:
            self.sess.room.broadcast(("lch", dict(dead=self.eid)),
                                     exclude=self.sess)
        for other in rc.fighters():
            if other is not self and other.dead:
                self.sess.send("lch", dead=other.eid)
        # And the bags lying here, in one frame (Location.ss_loot takes a
        # list of hexes). The ss_loot that drew each went to whoever stood
        # here when it was put down, and a bag lies its LOOT_LIFETIME
        # whoever is in the room: without this a player back for his own
        # gear walked over it unseen. DisplayLocScene reads the Location's
        # list when it is built, so this lands whether the scene is up yet
        # or not.
        cells = rc.ground_cells()
        if cells:
            own = [c for c in cells if rc.loot[c].owns(self.sess.char_id)]
            self.sess.send("ss_loot", s_status=1, hex=cells, own_hex=own)
            # The snapshot already publishes marks; avoid duplicate updates.
            for cell in own:
                rc.loot[cell].marked_for.add(self.sess.char_id)

    def left(self):
        """Before Room.leave: whatever was in flight aims at nothing now,
        and the exit timer and a duel stay with the room they ran in. A duel
        whose last blow missed no longer holds anybody (in_combat), so the
        one who walks out of it must not carry its war into the next room."""
        # Timers in this room must never follow a player into the next one.
        if self._aim_visit is not None:
            remember_exit_cell(self.sess)
            self._aim_visit = None
        self._recent_fire = None
        if self.interception is not None:
            self.interception.cancel()
        self.cancel_timers()
        self.loot = None
        self.recovery_until = 0.0
        self.reaim_after_move = 0.0
        self.last_hit = -1e9
        self.end_duels()
        rc = self.rc
        if rc is not None:
            for mob in rc.mobs.values():
                if mob.target is self or mob.spit_target is self:
                    rc.mob_release(mob)

    def moved(self, cells):
        """The player walked. The client drops its aim bar and autofire on
        its own userMove (WeaponPan.breakTimeBar, AutoCommandManager), and
        the wiki says running cancels the aim at no cost, so the burst is
        cancelled here and nothing is charged. Steps cost 1 AP each while
        the room is at war, which the client also subtracts by itself
        (APManager.gamerMove); c_ap after the next action corrects drift."""
        Fighter.settle_walk(self, stop=True)
        # A cancelled aim must not repeatedly snap a moving PvP sprite back
        # before the first step completes. Only gate attacks, never walking.
        if (len(cells) > 1 and getattr(self, 'aim', None) is not None
                and getattr(self.sess.loc, 'pvp', False)):
            self.reaim_after_move = now() + mobs.HEX_MS / 1000.0
        Fighter.cancel_pending(self, notify=True, moving=True)
        walk = getattr(self.sess, "walk", None)
        if walk is not None:
            path, began = walk
            self.walk_ap = (path, began, 0)
            return
        rc = self.rc
        if rc is not None and rc.room.ws:
            self.ap = max(0, self.ap - max(0, len(cells) - 1))

    def settle_walk(self, t=None, stop=False, completed_steps=None):
        """Charge completed steps, never the unwalked end of a route."""
        pending = getattr(self, "walk_ap", None)
        if pending is None:
            return
        cells, began, paid = pending
        t = now() if t is None else t
        steps = (movement.elapsed_ms(t, began) // mobs.HEX_MS
                 if completed_steps is None else completed_steps)
        if completed_steps is None and getattr(self, 'pending_reaim', None) is not None:
            # Motion stops this route after one edge. A late combat tick
            # can precede Motion.advance and must not charge the unused tail.
            steps = min(steps, 1)
        steps = min(len(cells) - 1, max(0, steps))
        cost = max(0, steps - paid)
        rc = self.rc
        if cost and rc is not None and rc.room.ws:
            self.ap = max(0, self.ap - cost)
        self.walk_ap = None if stop or steps == len(cells) - 1 else (cells, began, steps)

    def stop_movement(self):
        """Stop at a completed step, once, without changing unrelated actions."""
        sess = self.sess
        if getattr(sess, 'walk', None) is None:
            return False
        cell = sess.stop_walk()
        sess.cancel_passage()
        if sess.room is not None:
            sess.room.broadcast(('actionCancel', dict(id=self.eid, pos=cell)))
        else:
            sess.send('actionCancel', pos=cell)
        self.c_ap()
        return True

    def primary_changed(self):
        """An accepted active-slot change abandons aim and reloading.

        Invalidate the callback even if the player switches back before its
        deadline. Melee swings and healing keep their existing behaviour.
        """
        Fighter.cancel_reaim(self)
        Fighter.stop_movement(self)
        had_reload = getattr(self, "reloading", None) is not None
        if getattr(self, "aim", None) is not None or had_reload:
            Fighter.cancel_pending(self, notify=True)
            if not had_reload:  # cancel_pending already corrected reload AP.
                self.c_ap()

    def cancel_timers(self):
        Fighter.settle_walk(self, stop=True)
        Fighter.cancel_pending(self)

    def cancel_pending(self, notify=False, replacing=False, moving=False):
        """Invalidate callbacks as well as removing their timer handles."""
        Fighter.cancel_reaim(self)
        had = False
        had_heal = getattr(self, "healing", None) is not None
        had_aim = getattr(self, "aim", None) is not None
        had_reload = getattr(self, "reloading", None) is not None
        for name in ("aim", "strike", "healing", "reloading"):
            handle = getattr(self, name, None)
            if handle is not None:
                handle.cancel()
                setattr(self, name, None)
                had = True
        if had_reload:
            self.sess.inv.cancel_reloads()
        self.aim_pose = None
        self.aim_started_at = None
        self.pending_attack = None
        self.action_revision = getattr(self, "action_revision", 0) + 1
        self.hostile_action = False
        if had and notify:
            Fighter.action_cancelled(self, release=not replacing, stop_aim=had_aim, moving=moving)
            if had_heal or had_reload:
                self.c_ap()

    def action_cancelled(self, release=True, stop_aim=False, moving=False):
        """Stop the owner's UI and, for aiming, the observers' animation."""
        params = dict(release=int(release))
        if moving:
            params["moving"] = 1
        if stop_aim:
            params["stop_aim"] = 1
        self.sess.send("actionCancel", **params)
        room = getattr(self.sess, "room", None)
        if stop_aim and room is not None:
            room.broadcast(("actionCancel", dict(id=self.eid, stop_aim=1)),
                           exclude=self.sess)

    def recovering(self):
        until = getattr(self, 'recovery_until', 0.0)
        if not until or self.dead:
            return False
        if now() + movement.TIME_EPSILON < until:
            return True
        self.recovery_until = 0.0
        return False

    def immobilized(self):
        return (not self.dead and now() + movement.TIME_EPSILON
                < max(getattr(self, 'immobile_until', 0.0), getattr(self, 'cryo_until', 0.0)))

    def refuse_immobility(self):
        if not Fighter.immobilized(self):
            return False
        self.sess.cancel_passage()
        self.sess.send('breakMv', id=0, pos=self.cell)
        self.c_ap()
        return True

    def refuse_recovery(self, moving=False, *, attack=False):
        if not Fighter.recovering(self):
            return False
        if moving:
            remaining = max(1, math.ceil((self.recovery_until - now()) * 1000))
            self.sess.send('breakMv', id=0, pos=self.cell, recovery_ms=remaining)
        elif attack:
            # Preserve the refusal and the client's action queue, only mute the banner.
            self.sess.send("cmdAck", res=inventory.RES_NOT_READY, attack_retry=1)
        else:
            self.ack(inventory.RES_NOT_READY)
        self.c_ap()
        return True

    def commit_animation(self, params=None, shots=1, *, aimed_for=0, mode=0):
        duration = action_animation.duration_ms(self.sess, params, shots, aimed_for=aimed_for, mode=mode)
        self.recovery_until = now() + duration / 1000.0
        return duration

    def begin_action(self, *, attack_cost=None):
        """Use the same step boundary for the final AP check and stop."""
        t = None
        if attack_cost is not None:
            if getattr(self.sess, "walk", None) is not None:
                t = now()
                # Resolve any collision before charging the completed prefix.
                motion = getattr(self.rc.room, "motion", None)
                if motion is not None:
                    motion.advance(t)
            Fighter.settle_walk(self, t=t)
            if self.rc.room.ws and self.ap < attack_cost:
                self.refuse_no_ap()
                return None
            self.walk_ap = None  # Only an accepted action ends step accounting.
        else:
            Fighter.settle_walk(self, stop=True)
        Fighter.cancel_pending(self, notify=True, replacing=True)
        sess = self.sess
        if getattr(sess, "walk", None) is not None:
            stop = getattr(sess, "stop_walk", None)
            if stop is not None:
                cell = stop(t) if t is not None else stop()
            else:
                cell = sess.live_cell()
                sess.pos = cell
            sess.cancel_passage()
            sess.send("actionCancel", pos=cell)
            if sess.room is not None:
                sess.room.broadcast(("actionCancel", dict(id=self.eid, pos=cell)),
                                    exclude=sess)
            self.c_ap()  # breakMove emits finishPart; correct its AP prediction.
        return self.action_revision

    def finish_action(self, revision, kind, callback, args):
        if revision != getattr(self, "action_revision", 0) or self.dead:
            return
        setattr(self, kind, None)
        if kind in ("aim", "strike"):
            self.pending_attack = None
        # Consume the revision before execution: a duplicate callback is inert.
        self.action_revision += 1
        try:
            callback(*args)
        finally:
            if kind in ("healing", "reloading"):
                self.c_ap()

    def schedule_action(self, revision, kind, delay, callback, *args):
        handle = asyncio.get_running_loop().call_later(
            delay, Fighter.finish_action, self, revision, kind, callback, args)
        setattr(self, kind, handle)

    def restore(self, row):
        """A character has just been loaded: take its death back up.

        The flag is the characters row's (accounts.CHARACTER_COLUMNS), not
        the Character's, and this is the one place it comes back out of the
        database. The client learns of it from persInfo;death, sent before
        the selection, and raises the regeneration window by itself the
        moment it is standing somewhere (Master.lenter/gmap).
        """
        self.dead = bool(row is not None and row["death"])

    def close(self, *, preserve_interception=False):
        """Connection gone. Must not raise: Session.close runs this before
        the position and the character are written.

        The dead stay dead: characters.death was written in die(), and the
        Character carries hp=0 out with it, so the next login finds a corpse
        where a corpse was left.
        """
        try:
            if self.interception is not None and not preserve_interception:
                self.interception.cancel()
            self.cancel_timers()
            self.loot = None
        except Exception:
            log.exception("  !!    combat close failed")

    def blocks(self, cmd, wants_ack, params=None):
        """The dead filter (FilterManager.createDSFilter): the client sends
        nothing but resurrect while dead, so an action that arrives anyway
        came from a modified one and is refused -- with an ack where one is
        owed, and an empty page for a search that waits on its own queue,
        so every queue stays in step. What still goes through, and why, is
        DEAD_PASSES."""
        firing = cmd == 'ss_use' and (params or {}).get('type') in (inventory.USE_FIRE, '16')
        if not self.dead and cmd in RECOVERY_COMMANDS and not firing:
            if Fighter.refuse_recovery(self):
                return True
        if not self.dead or cmd in DEAD_PASSES:
            return False
        if wants_ack:
            self.ack(DEAD_REFUSAL.get(cmd, inventory.RES_REFUSED))
        elif cmd == "ah_search":
            # Its handler waits on a queue of its own, ah_sresult, and every
            # later search of the session is answered through the same
            # queue: one swallowed search hands each later page to a stale
            # handler for good (auction.py). A server that thinks the player
            # dead while the client does not is exactly the case this
            # filter cannot rule out, so it answers with an empty page.
            self.sess.send("ah_sresult", page=0, count=0, next=0)
        return True

    def hit_exchanged(self, t=None):
        """A hit with this player at one end has just gone out, a faHit or a
        caHit: the client has restarted its exit countdown on it, and so
        does the server (in_combat)."""
        self.last_hit = now() if t is None else t
        self.hit_revision = getattr(self, "hit_revision", 0) + 1
        if (getattr(self, "healing", None) is not None
                and getattr(self, "healing_peace", True)):
            Fighter.cancel_pending(self, notify=True)

    def medicine_blocked(self, peace):
        """Medicine category follows room war only, never the exit timer."""
        return bool(peace and self.rc is not None and self.rc.room.ws)

    def engage_player(self, other, t=None):
        """Remember this pair, without refreshing unrelated opponents."""
        t = now() if t is None else t
        self.duels[other] = other.duels[self] = t

    def end_duels(self):
        """Death or departure ends only this player's exchanges."""
        for other in self.duels:
            other.duels.pop(self, None)
        self.duels.clear()

    def exit_timer_left(self):
        """Seconds the exit timer still runs, 0 once it has run out -- the
        client's countdown to the second (LocationInterface.exitTimer): it
        opens the way when leave_combat_timeout whole seconds have passed
        since the last hit given or taken, and the server, which sent that
        hit before the client could count from it, is never the later of
        the two. Nothing runs off any room."""
        if self.sess.on_map or self.sess.room is None:
            return 0.0
        return max(0.0, LEAVE_COMBAT_TIMEOUT - (now() - self.last_hit))

    def in_combat(self):
        """Whether this player is barred from walking out: during interception
        preparation, then while the hit-based exit timer runs.

        The question is not who is after you. A creature that has taken you
        as its target keeps you for as long as you stay (mobs.Mob.think),
        and the room at war with it (RoomCombat.hostilities) -- but the way
        out is yours once the timer has run out, the creature still at your
        heels. A shot at an opponent in range can keep the room at war
        even when it misses or cover stops it, but only a hit given or
        taken restarts this personal countdown.

        It is the client's own countdown, which is why it has to be exactly
        that one. The exit window of a zone cell -- the one way out a player
        still has while ws=1 greys the map button (LocationInterface.
        battleMode) -- lights its buttons when that countdown ends
        (ExitLocationInterface.exitEnabled), and the server answers the
        chWorld they send by the same clock: refused while the window is
        dark, never refused when it is lit.

        Asked and not answered, for a caller that has already acknowledged the
        command in hand (/home) and must not ack twice.
        """
        return (self.preparing() or Fighter.immobilized(self)
                or self.exit_timer_left() > 0)

    def acting(self):
        """Whether a shot, a swing or a heal of this player's is still in
        the air, waiting on its timer."""
        return (self.aim is not None or self.strike is not None
                or self.healing is not None)

    def refuse_leave(self):
        """chWorld while in_combat: Master.changeWorldAck words res=39 as
        "leave_combat_timeout seconds after your last shot", the text the
        client has; what is actually held is the exit timer's countdown."""
        if not self.in_combat():
            return False
        self.ack(RES_NO_LEAVE)
        return True

    def sync_ap_ceiling(self):
        """Publish a changed AP maximum without refilling AP or restarting timers."""
        if self.amax_sent is None or self.sess.room is None:
            return False
        ceiling = self.character().ap_ceiling
        if ceiling == self.amax_sent:
            return False
        Fighter.settle_walk(self)
        self.amax_sent = ceiling
        self.ap = min(self.ap, ceiling)
        self.c_ap(amax=True)
        return True

    def c_ap(self, *, amax=False):
        Fighter.settle_walk(self)
        params = dict(ap=self.ap)
        if amax:
            params['amax'] = self.ap_max
        self.sess.send("c_ap", **params)

    def newbie_ground(self):
        """Standing on the Nubian valley's ground (travel.newbie_ground):
        the file the client reads here lets a player be attacked, and the
        valley does not."""
        sess = self.sess
        return travel.newbie_ground(sess.loc, sess.gx, sess.gy)

    def pvp_allowed(self):
        """Whether another player may be shot or struck here: where the
        location's file allows it, as the client reads it, and not on the
        valley's ground whatever the file says."""
        return bool(self.sess.loc.pvp) and not self.newbie_ground()

    def same_clan(self, other):
        if not other.is_player:
            return False
        for fighter in (self, other):
            ground = getattr(getattr(fighter, 'sess', None), 'ground', None)
            if getattr(ground, 'ally', False):
                if fighter is self:
                    self = ground.owner.combat
                else:
                    other = ground.owner.combat
        same_clan = getattr(self.store, 'same_clan', None)
        return bool(other.is_player and getattr(other, 'store', self.store) is self.store and same_clan
                    and same_clan(self.sess.char_id, other.sess.char_id))

    def allied(self, other):
        """Only members of the shooter's party are immune to friendly fire."""
        party = getattr(self.sess, "party", None)
        mine = party() if party is not None else None
        return bool(other.is_player and mine is not None
                    and getattr(other.sess, 'party_member_id', other.sess.char_id) in mine.members)

    def starts_war(self, target):
        return not (target is not None and target.is_player
                    and Fighter.same_clan(self, target))

    def refuse_pvp(self):
        """A shot or a blow at another player where that is not allowed.

        Where the location's own file says pvp="0" the client never sends
        this (ItemActivator.fire/strike show "В этой локации Вы не можете
        нападать на других игроков" instead), so it is a modified client's.
        In the Nubian valley it is not: the client reads the desert template
        or the pocket of rock, which say nothing or pvp="1", and lets the blow
        go (travel.newbie_ground). Either way the answer is a code the client
        has no text for -- res=3 would pop "Сервер не отвечает" over a rule
        -- and the reason goes to chat: the client's own sentence, or for the
        valley one that says where a fight is allowed."""
        self.ack(RES_NO_PVP)
        if self.newbie_ground():
            self.sess.say("Нубийская долина — земля новичков: здесь нельзя "
                          "нападать на других игроков. Для поединков есть "
                          "Арена Нубии.")
        else:
            self.sess.say("В этой локации Вы не можете нападать на других "
                          "игроков")

    def refuse_no_ap(self):
        """res=11, and then the pool as it stands here. The client let the
        command through on its own bar (ItemActivator.canUse,
        AutoCommandManager.canFire), so its bar is ahead of this pool --
        steps and heals it charged by itself, a tick it counted early --
        and a refusal alone would leave it there to let the next one
        through as well. c_ap takes no handler, so the queue is untouched."""
        self.ack(inventory.RES_NO_AP)
        self.c_ap()

    # --- mobs as the client sees them ----------------------------------------
    def mob_info(self, npc_id):
        """Extra userInfo keys for an inhabitant that is a mob: its level,
        which paints the coloured shield beside its name -- the mob's level
        less the player's, -4 .. +4 (CharInfo.addLevelMc, mobLevel_mc). Since
        the names lost their "[N] " (orig_texts.person_name, 2026-10-12) it
        is all a player sees of a mob's level."""
        rc = self.rc
        mob = rc.mobs.get(npc_id) if rc is not None else None
        if mob is None:
            return {}
        shown = mob.level
        if (mob.stats.role == 'boss' and not getattr(mob, '_holding_prepared', False)
                and mob.type_id not in bosses.WAREHOUSE_MASTERS
                and getattr(mob, 'training_ground', None) is None):
            # Presentation only: keep the old fixed shield level without
            # changing combat, recovery, contribution XP or loot eligibility.
            source = battle_balance.data()
            index = source['mobs'].get(str(mob.type_id))
            shown = (source['mob_records'][index]['level'] if index is not None
                     else mobs.TYPES.get(str(mob.type_id), {}).get('level', shown))
            shown = max(1, shown)
        # Explicit action policy, not a rule inferred from the visual model.
        info = dict(lvl=shown)
        if getattr(mob, 'camp_santa', None) is not None or mob.type_id in (2430, 2432, 2434):
            info['name'] = new_year.FIELD_ELF_NAME_ID
        if mobs.is_caravan_camel(mob.type_id):
            info['free_melee'] = 1
        return info

    def after_npc_info(self, npc_id):
        """usrUp right behind a mob's userInfo, or the bar over its head
        is drawn against maxHealth = 1200 (PersAttributes.as:55)."""
        rc = self.rc
        mob = rc.mobs.get(npc_id) if rc is not None else None
        if mob is not None:
            self.sess.send("usrUp", id=mob.eid, **mob.vitals())

    def ss_get(self, p):
        """ss_get;target=<mob>;slot=<mask>: the creature's clothes and hands.

        Mob.as asks with mask 3 the moment the entity is built, and
        PersEquip.ss_ack splices six wear slots then two hands off the list
        whatever came, so the shape is fixed; the weapon in primary is what
        picks the animation set. True when answered here."""
        target = int(p.get("target", 0) or 0)
        rc = self.rc
        mob = rc.mobs.get(target) if rc is not None and target else None
        if mob is None:
            return False
        mask = int(p.get("slot", 0) or 0)
        weapon = mob.weapon_oid()
        out = []
        if mask & inventory.MASK_WEAR:
            out += [inventory.EMPTY] * len(inventory.WEAR_SLOTS)
        if mask & inventory.MASK_HANDS:
            out += [BigUInt(weapon) if weapon else inventory.EMPTY, inventory.EMPTY]
        if mask & inventory.MASK_SESSION:
            out.append(inventory.EMPTY)
        self.sess.send("ss_ack", o_list=out)
        return True

    def ss_get_di(self, p):
        """Dynamic info of a virtual instance (a mob's weapon). True when
        the id was one of ours; the window of five needs the answer."""
        parsed = inventory.parse_oid(p.get("obj"))
        if not parsed:
            return False
        uniq, type_id, root = parsed
        ammo_type = None
        room = getattr(self.sess, 'room', None)
        npc = room.npcs.get(uniq - mobs.VIRTUAL_BASE) if room is not None else None
        if npc is not None and npc.root == world.MOB:
            state = getattr(room, 'combat', None)
            live = state.mobs.get(uniq - mobs.VIRTUAL_BASE) if state is not None else None
            stats = live.stats if live is not None else mobs.stats(npc.type_id)
            if stats.weapon_type_id == type_id:
                ammo_type = stats.loot_ammo_type
        di = mobs.virtual_di(uniq, type_id, root, ammo_type=ammo_type)
        if di is None:
            return False
        cmd, fields = di
        self.sess.send(cmd, obj=BigUInt(inventory.oid(uniq, type_id, root)), **fields)
        return True

    # --- ss_use 16 / 2 / 4 -------------------------------------------------
    def cancel_reaim(self):
        handle = getattr(self, 'pending_reaim', None)
        if handle is not None:
            self.pending_reaim = None
            handle.cancel()
            if not getattr(self.sess, 'closed', False):
                self.sess.send("cmdAck", res=inventory.RES_NOT_READY, attack_retry=1)
            else:
                self.sess._after_reaim = None

    def defer_reaim(self, p):
        """Only buffer a primary firearm during the PvP step after cancelled aim."""
        sess = self.sess
        until = self.reaim_after_move
        if now() + movement.TIME_EPSILON >= until:
            self.reaim_after_move = 0.0
            return False
        if (self.dead or sess.on_map or sess.room is None
                or not sess.loc.pvp or self.preparing() or Fighter.recovering(self)
                or self.aim is not None or self.strike is not None):
            return False
        row = sess.inv.find(p.get('obj'))
        if not row or row['root'] != items.FIRE_ARM or row['slot'] != inventory.PRIMARY:
            return False
        kind, tid = parse_target(p.get('target'))
        if kind not in (0, 1):
            return False
        room = sess.room
        target = self.rc.actor(tid) if kind == 1 else None
        if kind == 1 and target is None:
            return False
        request = dict(obj=p.get('obj'), target=p.get('target'))
        loop = asyncio.get_running_loop()

        def resume():
            nonlocal handle
            if self.pending_reaim is not handle:
                return
            # call_at may run up to one clock tick early.
            if now() + movement.TIME_EPSILON < until:
                handle = self.pending_reaim = loop.call_at(until, resume)
                return
            try:
                if sess.closed or self.dead or sess.room is not room:
                    Fighter.cancel_reaim(self)
                    return
                # The reserved stop belongs to the shooter. Resolve it while
                # the handle is live, even when the target has disappeared.
                if sess.walk is not None:
                    movement.get(room).advance()
                if target is not None and self.rc.actor(tid) is not target:
                    Fighter.cancel_reaim(self)
                    return
                self.pending_reaim = None
                Fighter.use_fire(self, request)
            except Exception:
                log.exception('Failed to resume fire for %s', self.eid)
            finally:
                self.pending_reaim = None
                # send() clears the slot on the first reply. Never issue a
                # second ACK if the exception came after acceptance.
                if sess._after_reaim is not None:
                    sess.send('cmdAck', res=inventory.RES_NOT_READY, attack_retry=1)

        handle = self.pending_reaim = loop.call_at(until, resume)
        sess._after_reaim = []
        return True

    def ss_use(self, kind, p):
        """The combat bits of ss_use; inventory.py keeps load/unload/mode/
        delete. One cmdAck whatever happens, before any fa*/ca* frame."""
        if kind == inventory.USE_FIRE:
            if (getattr(self, 'pending_reaim', None) is not None
                    and self.sess.walk is not None and now() >= self.reaim_after_move):
                # Buffered input may run ahead of both overdue timers.
                movement.get(self.sess.room).advance()
            Fighter.cancel_reaim(self)
            if getattr(self, 'reaim_after_move', 0) and Fighter.defer_reaim(self, p):
                return
            self.use_fire(p)
        elif kind in (inventory.USE_IDLE, inventory.USE_TARGET):
            self.use_heal(p, kind)
        else:
            self.ack(inventory.RES_REFUSED)

    def prepare_weapon(self, weapon, ammo, row):
        """Pure preparation before action replacement, ACK, war or ammo/AP costs.

        May return a Weapon changing only damage, spread, range, piercing or
        critical chance. Shot count, skill/spec and targeting flags are fixed;
        timing and costs belong to the original item/mode. A raised exception
        or invalid result refuses preparation without replacing an old action.
        row is the held firearm; ammo is its immutable-by-contract static data.
        """
        return battle_balance.weapon(weapon, self.character(), row, ammo)

    def reject_event_action(self, rc):
        """Deferred work cannot run between an event boundary and its next tick."""
        import event_access
        loc = getattr(rc.room, 'loc', None) if rc is not None else None
        if loc is None or event_access.configured(getattr(loc, 'id', None)) is None:
            return False
        policy = event_access.denied(rc.store, rc.room.loc.id, self.level,
                                     char_id=self.sess.char_id, room=rc.room)
        if policy is None:
            return False
        Fighter.action_cancelled(self, stop_aim=True)
        self.sess.leave_restricted_event(policy)
        return True

    def prepare_melee(self, bounds, row):
        """Pure integer damage bounds, before accepting a swing; row=None for fists.

        Return ordered nonnegative integer bounds. Do not change timing, costs,
        inventory or the actor; errors leave any previous action untouched.
        """
        return battle_balance.melee(bounds, self.character(), row)

    def healing_spec(self, vitals):
        """Pure specialisation index, resolved at completion before any healing cost."""
        return SPEC_SURGERY if vitals["hcur"] < 0.3 * vitals["hmax"] else SPEC_FIRST_AID

    def healing_multiplier(self, character):
        """Pure finite nonnegative scale, validated before HP, items or AP change."""
        return battle_balance.healing_multiplier(character)

    def medicine_cooldown_seconds(self):
        """Pure duration in (0, default cooldown], validated before consuming a dose."""
        return battle_medicine.COOLDOWN_SECONDS

    def use_fire(self, p):
        """type=16: a shot with the primary firearm, or a strike with a blade
        or the bare fist (obj=x0, ItemActivator.strike)."""
        # A new attack cannot replace an accepted aim/swing or overlap the
        # committed animation. The native client keeps one deferred input.
        sess = self.sess
        rc = self.rc
        if rc is None or sess.on_map or self.dead:
            self.ack(inventory.RES_REFUSED)
            return
        if self.preparing():
            self.ack(inventory.RES_NOT_READY)
            return
        if Fighter.refuse_recovery(self, attack=True):
            return
        until = getattr(self, 'reaim_after_move', 0.0)
        if until and now() + movement.TIME_EPSILON < until:
            sess.send("cmdAck", res=inventory.RES_NOT_READY, attack_retry=1)
            return
        if self.aim is not None or self.strike is not None:
            self.ack(inventory.RES_OK)
            return
        if not sess.loc.war:
            # The client refuses this itself in a peaceful location
            # (ItemActivator.fire: locInfo.battle); a modified one is refused here.
            self.ack(inventory.RES_REFUSED)
            return
        obj = str(p.get("obj", "0") or "0").strip().lower()
        row = None if obj in ("", "0") else sess.inv.find(obj)
        if obj not in ("", "0") and row is None:
            self.ack(inventory.RES_NOT_FOUND)
            return
        if row is not None and items.weapon_use_error(row['type_id']):
            self.ack(inventory.RES_REFUSED)
            sess.answer(items.WEAPON_UNAVAILABLE)
            return
        if row is not None and row['root'] == items.FIRE_ARM and row['ammo_count'] > 0 \
                and items.ammunition_use_error(row['ammo_type']):
            self.ack(inventory.RES_REFUSED)
            sess.answer(items.AMMUNITION_UNAVAILABLE)
            return
        why = inventory.weapon_requirement_error(row, self.character()) if row is not None else None
        if why:
            self.ack(inventory.RES_LEVEL)
            sess.answer(why)
            return
        ttype, tid = parse_target(p.get("target"))
        if ttype is None:
            self.ack(inventory.RES_REFUSED)
            return
        target = hexcell = None
        if ttype == 1:
            target = rc.actor(tid)
            if target is None:
                recent = getattr(self, '_recent_fire', None)
                if recent and recent[0] == tid and now() < recent[1]:
                    self.sess.send("cmdAck", res=inventory.RES_NOT_FOUND, attack_retry=1)
                else:
                    self.ack(inventory.RES_NOT_FOUND)
                return
            if holdings.defender_friendly(rc, target, self):
                self.ack(inventory.RES_REFUSED)
                return
            if target.is_player and target.preparing():
                self.ack(inventory.RES_NOT_READY)
                return
            if target.is_player and target is not self and Fighter.allied(self, target):
                self.ack(RES_NO_PVP)
                self.sess.say("Участников своего отряда атаковать нельзя")
                return
            if target is self:
                # The client never aims at its own figure (ItemActivator:
                # targetActionMap[Gamer] = null), so this is a modified one;
                # res=3 would read "Сервер не отвечает", and 22 only lowers
                # the weapon (RES_NO_PVP).
                self.ack(RES_NO_PVP)
                return
            if target.is_player and not self.pvp_allowed():
                self.refuse_pvp()
                return
            if target.is_player and row is not None and quests.lent(row["type_id"]):
                # What a quest lends (quests.lent) is the quest's tool, not
                # a weapon: the stonecutter's pick breaks a stone of the
                # quarry in one strike (its article: 2250-2750) and the
                # training guns are for the Tir's targets, and neither is
                # turned on a player -- the quarry's pits are pvp="1".
                # DESIGNED (2026-09-28). The same answer as a peaceful
                # location's: the client lowers the weapon.
                self.ack(RES_NO_PVP)
                self.sess.say("Казённым инструментом на людей не нападают")
                return
        else:
            if not (0 <= tid < sess.loc.width * sess.loc.height):
                self.ack(inventory.RES_NOT_FOUND)
                return
            hexcell = tid
        if (row is not None and item_templates.source_type(row['type_id']) == items.POISON_SYRINGE
                and (target is None or not target.is_player)):
            self.ack(inventory.RES_REFUSED)
            return
        if eden_harvest.try_attack(self, row, target, hexcell):
            return
        if row is None or row["root"] == items.COLD_ARM:
            self.strike_with(row, target, hexcell)
            return
        if row["root"] != items.FIRE_ARM or row["slot"] != inventory.PRIMARY:
            self.ack(inventory.RES_NOT_FOUND)
            return
        si = items.params_of(row["type_id"]) or {}
        mode = row["cur_mode"]
        modes = si.get("fire_mods", [])
        if not (0 <= mode < len(modes)) or not modes[mode]:
            self.ack(inventory.RES_REFUSED)
            return
        if row["ammo_count"] <= 0:
            self.ack(inventory.RES_NO_AMMO)
            return
        if row["brk"] <= 0:
            self.ack(inventory.RES_BROKEN)
            return
        aim_cell = target.cell if target is not None else hexcell
        width = sess.loc.width
        # A mark beyond max_range is not refused: the shot goes, the rounds
        # and the action points go with it, and every bullet drops at the
        # range (RoomCombat.burst). The refusal used to be res=8, which the
        # client prints as «Невозможно пройти», its own words for a path it
        # cannot walk, and nothing in its table says «too far»; a player who
        # sees the bullets fall short needs no words.
        cost = si["fire_costs"][mode]
        ch = self.character()
        wt = si.get("weapon_type", items.PISTOL)
        spec = SPEC_OF_WEAPON.get(wt)
        crit = progression.crit_chance(ch, wt)
        ammo_si = items.params_of(row["ammo_type"]) or {}
        cone = cone_of(spread_factor(ch.skill_level(progression.SHOOTING),
                                     spec_or_zero(ch, spec)),
                       si["target_size"][mode], ammo_si.get("acc_mod", 1) or 1,
                       si["max_range"][mode])
        num_shots, rounds = pull(si, mode, row["ammo_count"])
        weapon = Weapon(num_shots=num_shots,
                        dmin=si["h_damage_min"][mode], dmax=si["h_damage_max"][mode],
                        sdmin=si.get("st_damage_min", [0, 0, 0])[mode],
                        sdmax=si.get("st_damage_max", [0, 0, 0])[mode],
                        opt_lo=si["opt_range"][mode], opt_hi=si["end_opt_range"][mode],
                        max_range=si["max_range"][mode],
                        piercing=ammo_si.get("piercing", 1),
                        cone=cone, crit=crit[0] if crit else 0,
                        skill=progression.SHOOTING, spec=spec,
                        through=wt in THROUGH_TYPES,
                        at_players=not quests.lent(row["type_id"]))
        weapon = checked_weapon(weapon, self.prepare_weapon(weapon, ammo_si, row))
        revision = Fighter.begin_action(self, attack_cost=cost)
        if revision is None:
            return
        self.ack(inventory.RES_OK)
        self._recent_fire = (tid, now() + 2) if ttype == 1 else None
        # Only a live shot may start combat. Preserve existing hostile aims.
        self.hostile_action = rc.room.ws and (target is None or (
            target.is_player and Fighter.starts_war(self, target)))
        direction = mobs.direction(self.cell, aim_cell, width)
        self.aim_pose = (direction, weapon.num_shots)
        rc.room.broadcast(("faAim", dict(id=self.eid, pos=self.cell, ap=self.ap,
                                         ang=direction, num_shots=weapon.num_shots)))
        # The aim bar on the client runs fire_times[cur_mode] from faAim to
        # the first faShot (WeaponPan.aim); the burst waits the same.
        args = (row["uniq"], target, aim_cell, weapon, cost, rounds)
        palm_cycle = eden_harvest.attack_cycle(rc, target)
        args += (palm_cycle, mode)
        if target is not None and target.is_player:
            if target._aim_visit is None:
                target._aim_visit = {}
            args += (target._aim_visit,)
        self.aim_started_at = now()
        self.pending_attack = (target, aim_cell)
        Fighter.schedule_action(self, revision, "aim",
            pace.paced(si.get("fire_times", [700])[mode] / 1000.0),
            self.fire_now, *args)

    def fire_now(self, uniq, target, hexcell, weapon, cost, rounds=None, palm_cycle=None, mode=0, visit=None):
        """After aim, cancel an empty magazine or send all num_shots pairs.
        The client has already counted them from faAim. rounds is what the
        pull takes from the magazine (one for a shotgun's charge of shot,
        num_shots for a burst); what the magazine lost meanwhile leaves its
        share of the pairs empty."""
        self.aim = None
        began = getattr(self, 'aim_started_at', None)
        self.aim_pose = None
        self.aim_started_at = None
        rc = self.rc
        if rc is None or self.dead:
            return
        if Fighter.reject_event_action(self, rc):
            return
        aimed_for = max(0, now() - began) if began is not None else 0
        if palm_cycle is not None and not eden_harvest.same_cycle(rc, target, palm_cycle):
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        # Keep the original target for clan rules even if the round goes to the exit cell.
        intended_target = target
        if target is not None and target.is_player:
            if not self.pvp_allowed() or Fighter.allied(self, target) or (
                    target.present(rc) and not target.pvp_allowed()):
                Fighter.action_cancelled(self, stop_aim=True)
                self.c_ap()
                return
            if visit is not None and ('exit_cell' in visit or not target.present(rc)):
                hexcell, target = visit.get('exit_cell', hexcell), None
        if rc.room.ws and self.ap < cost:
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        row = self.store.item(uniq)
        if row is not None and row["char_id"] != self.sess.char_id:
            row = None
        if row is not None and items.weapon_use_error(row['type_id']):
            Fighter.action_cancelled(self, stop_aim=True)
            self.sess.answer(items.WEAPON_UNAVAILABLE)
            self.c_ap()
            return
        if row is not None and row['root'] == items.FIRE_ARM and row['ammo_count'] > 0 \
                and items.ammunition_use_error(row['ammo_type']):
            Fighter.action_cancelled(self, stop_aim=True)
            self.sess.answer(items.AMMUNITION_UNAVAILABLE)
            self.c_ap()
            return
        if (row is None or row["slot"] != inventory.PRIMARY or row["brk"] <= 0
                or inventory.weapon_requirement_error(row, self.character())):
            # Requirements may have changed during aiming. Finish the animation
            # without damage, ammunition, durability or AP consumption.
            for _ in range(weapon.num_shots):
                rc.room.broadcast(("faShot", dict(id=self.eid, status=1)))
                rc.room.broadcast(("faShot", dict(id=self.eid, status=0)))
            # faShot animates a shot and predicts AP use on the client.
            # Restore the authoritative balance after the last pair; an
            # invalidated attack still consumes no server-side resources.
            self.c_ap()
            return
        if rounds is None:
            rounds = weapon.num_shots
        spent = min(rounds, row["ammo_count"]) if row else 0
        live = weapon.num_shots * spent // rounds if rounds else 0
        if not live:
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        # Intent depends on range, not cover. Both creatures and players
        # react to a paid shot at their figure; only actual hits hold exits.
        shot_in_range = (live > 0 and self.is_player and target is not None
                         and target is not self and self.sess.room is rc.room
                         and self.present(rc)
                         and rc.within_fire(self, target, weapon.max_range))
        pool = target.hp if target is not None and not target.is_player else 0
        others = []
        try:
            # Decide before burst publishes frames and applies damage. A player
            # who left still determines clan policy, never projectile geometry.
            check_intent = not rc.room.ws and began is not None
            pvp_target = (shot_in_range and target.is_player
                          and target.sess.room is rc.room
                          and self.pvp_allowed() and target.pvp_allowed())
            hostile = (check_intent or pvp_target) and Fighter.starts_war(self, intended_target)
            pvp_shot = pvp_target and hostile and not Fighter.allied(self, target)
            member = holdings.contribution_member(self)
        except Exception:
            # Refuse before damage, ammunition or recovery is committed: a
            # missing clan lookup must not silently erase a paid capture hit.
            log.exception('Could not prepare shot for %s', self.eid)
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        capture = {} if member is holdings.CONTRIBUTION_UNSET else {'capture_member': member}
        params = items.params_of(row['type_id'])
        recovery_ms = Fighter.commit_animation(self, params, weapon.num_shots,
                                               aimed_for=aimed_for, mode=mode)
        h, s, hits, killed = rc.burst(self, target, hexcell, weapon, live, others,
                                     recovery_ms=recovery_ms)
        # A paid miss also costs AP, including a shot at a vacant cell.
        if not rc.room.ws and ((target is not None and not target.is_player)
                               or (check_intent and hostile)):
            rc.set_ws(True)
        if row is not None:
            # WEAR_PER_ROUND of durability per round that left the barrel. The
            # starter pistol holds 120 points, a median firearm 1000 -- and
            # the refusal when it reaches nothing is already written and
            # waiting (res=16, at the top of fire()). A gun a quest lends does not
            # wear: Берт's training pistol holds 120 and a level-0 cadet can
            # spend more than that on one lesson's targets, and a gun broken
            # halfway would lock the lesson until the next day (quests.lent).
            if quests.lent(row["type_id"]):
                wear = 0
            elif item_templates.source_type(row["type_id"]) == prototype.WEAPON:
                wear = spent  # One of its 30 points per shot, with no random rounding.
            else:
                wear = round_wear(spent, WEAR_PER_ROUND * inventory.wear_multiplier(row, self.character()))
            self.store.update_item(uniq, ammo_count=row["ammo_count"] - spent,
                                   brk=max(0, row["brk"] - wear))
        if rc.room.ws:
            self.ap = max(0, self.ap - cost)
        self.c_ap()
        if row is not None:
            self.sess.inv.push_di(self.store.item(uniq))
        # The burst's pay and the kill's settlement in one rp_info
        # (hold_stats); release even if the kill raises.
        blueprint_killer_level = (self.level if killed or any(
            dead for _body, _h, _s, dead, _pool in others) else None)
        self.hold_stats()
        try:
            # Every damaged body must reach its ledger, even if an earlier
            # victim's XP handler failed (including a warehouse behind it).
            failure = None
            outcomes = ([(target, h, s, killed, pool)] if target is not None else []) + others
            for body, oh, os_, _dead, opool in outcomes:
                if not body.is_player:
                    try:
                        self.award_xp(weapon.skill, weapon.spec, min(oh, opool) + os_, body, **capture)
                    except Exception as exc:
                        log.exception('Damage XP accounting failed for mob %s', body.eid)
                        if failure is None:
                            failure = exc
            if failure is not None:
                raise failure
        finally:
            # Damage has already landed. An XP failure must not leave a
            # zero-HP actor alive, holding aggro and the room at war.
            try:
                if pvp_shot or (shot_in_range and not target.is_player):
                    rc.after_hostile(self, target)
                for body, _h, _s, _dead, _pool in others:
                    rc.after_hostile(self, body)
                victims = ([target] if killed else []) + [
                    body for body, _h, _s, dead, _pool in others if dead]
                failure = None
                for body in victims:
                    try:
                        if body is not target:
                            # kill() releases held stats; group each later kill.
                            self.hold_stats()
                        rc.kill(body, self, blueprint_killer_level=blueprint_killer_level,
                                killing_weapon_type=row['type_id'])
                    except Exception as exc:
                        # One failed reward must not leave the burst's other
                        # lethal victims alive. Surface the failure afterwards.
                        log.exception("Death finalization failed for burst victim %s", body.eid)
                        if failure is None:
                            failure = exc
                if failure is not None:
                    raise failure
            finally:
                self.release_stats()

    def strike_with(self, row, target, hexcell):
        """A swing: fist (5 AP, damage from strength) or the blade in hand."""
        if row is not None and items.weapon_use_error(row['type_id']):
            self.ack(inventory.RES_REFUSED)
            self.sess.answer(items.WEAPON_UNAVAILABLE)
            return
        if self.strike is not None:
            # Space/click spam must not restart a melee wind-up. Acknowledge
            # the repeated request silently, keeping the original target and
            # deadline; caHit/caMiss will release the client's AP latch once.
            self.ack(inventory.RES_OK)
            return
        sess = self.sess
        rc = self.rc
        ch = self.character()
        strength = ch.attr(progression.STRENGTH)
        if row is None:
            cost, delay, spec = FIST_AP, 0.0, SPEC_FIST
            dmin, dmax = int(strength / 2), int(strength * 1.5)
        else:
            if row["slot"] != inventory.PRIMARY:
                self.ack(inventory.RES_NOT_FOUND)
                return
            if row["brk"] <= 0:
                self.ack(inventory.RES_BROKEN)
                return
            si = items.params_of(row["type_id"]) or {}
            cost, spec = si.get("strike_cost", 0), SPEC_BLADE
            if target is not None and not target.is_player and mobs.is_caravan_camel(target.type_id):
                cost = 0
            delay = si.get("strike_time", 0) / 1000.0
            dmin = si.get("h_damage_min", 1) + strength
            dmax = si.get("h_damage_max", 1) + strength
        bounds = checked_melee(self.prepare_melee((max(1, dmin), max(1, dmax)), row))
        revision = Fighter.begin_action(self, attack_cost=cost)
        if revision is None:
            return
        self.ack(inventory.RES_OK)
        self.hostile_action = Fighter.starts_war(self, target)
        if self.hostile_action:
            rc.set_ws(True)
        # The blade is carried into strike_now so the swing can wear it:
        # a fist has no uniq and wears nothing.
        args = (target, hexcell, bounds, spec, cost,
                row["uniq"] if row is not None else None)
        palm_cycle = eden_harvest.attack_cycle(rc, target)
        if palm_cycle is not None:
            args += (palm_cycle,)
        if delay:
            # The strike bar runs strike_time from the send to caHit/caMiss
            # (WeaponPan.strike); a fist has none and lands at once.
            self.pending_attack = (target, hexcell)
            Fighter.schedule_action(self, revision, "strike",
                pace.paced(delay), self.strike_now, *args)
        else:
            Fighter.finish_action(self, revision, "strike", self.strike_now, args)

    def strike_now(self, target, hexcell, dmg_range, spec, cost, uniq=None, palm_cycle=None):
        self.strike = None
        rc = self.rc
        if rc is None or self.dead:
            return
        if Fighter.reject_event_action(self, rc):
            return
        if palm_cycle is not None and not eden_harvest.same_cycle(rc, target, palm_cycle):
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        if target is not None and target.is_player and Fighter.allied(self, target):
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        if rc.room.ws and self.ap < cost:
            self.sess.send("actionCancel", release=1)
            self.c_ap()
            return
        sess = self.sess
        ch = self.character()
        loc = sess.loc
        syringe = False
        if uniq is not None:
            row = self.store.item(uniq)
            if row is not None and items.weapon_use_error(row['type_id']):
                Fighter.action_cancelled(self, stop_aim=True)
                self.sess.answer(items.WEAPON_UNAVAILABLE)
                self.c_ap()
                return
            if (row is None or row["char_id"] != sess.char_id
                    or row["slot"] != inventory.PRIMARY or row["brk"] <= 0
                    or inventory.weapon_requirement_error(row, ch)):
                rc.room.broadcast(("caMiss", dict(id=self.eid, hex=hexcell if target is None else target.cell)))
                return
            syringe = item_templates.source_type(row['type_id']) == items.POISON_SYRINGE
            if syringe:
                if target is None or not target.is_player:
                    Fighter.action_cancelled(self, stop_aim=True)
                    return
                # Commit the finite dose before damage/notifications. A failed
                # reply or damage handler must not leave a reusable last dose.
                sess.inv.wear(row, 1)
        aim_cell = target.cell if target is not None else hexcell
        killed = False
        reach = (target is not None and target.present(rc)
                 and mobs.adjacent(self.cell, target.cell, loc))
        if reach and boss_switch.damage_denied(self, rc.room, target):
            Fighter.action_cancelled(self, stop_aim=True)
            self.c_ap()
            return
        hit = (reach and not holdings.defender_friendly(rc, target, self)
               and roll(melee_hit_chance(ch, spec) - target.dodge_melee()))
        capture = {}
        if hit:
            try:
                member = holdings.contribution_member(self, target)
            except Exception:
                log.exception('Could not prepare warehouse contribution for %s', self.eid)
                Fighter.action_cancelled(self, stop_aim=True)
                self.c_ap()
                return
            if member is not holdings.CONTRIBUTION_UNSET:
                capture['capture_member'] = member
        recovery_ms = Fighter.commit_animation(self, items.params_of(row['type_id']) if uniq is not None else None)
        if hit:
            crit = rc.melee_critical(self, target, melee_crit(ch, spec) - target.crit_evade_melee())
            dmg = RNG.randint(dmg_range[0], dmg_range[1])
            h, s = rc.melee_damage(self, target, dmg, crit, target.sp_now())
            h, s = final_damage(h, s, critical=crit)
            pool = target.hp if not target.is_player else 0
            fields = dict(id=self.eid, target=target.eid, dmg=h, sdmg=s,
                          crit=int(crit), recovery_ms=recovery_ms)
            if target.is_player and Fighter.same_clan(self, target):
                fields['no_war'] = 1
            rc.room.broadcast(("caHit", fields))
            rc.hit_landed(self, target, h, s)
            eden_harvest.before_native_damage(rc, target)
            killed = RoomCombat.apply_damage(rc, self, target, h, s)
            rc.push_vitals(target)
        else:
            # Not adjacent, or the roll failed: the wiki makes no roll for a
            # non-neighbour, and either way the client wants a caMiss on a hex.
            rc.room.broadcast(("caMiss", dict(id=self.eid, hex=aim_cell, recovery_ms=recovery_ms)))
        if rc.room.ws:
            self.ap = max(0, self.ap - cost)
        self.c_ap()
        # The swing costs the blade a point whether or not it landed: the
        # edge meets something either way, and a miss that cost nothing would
        # make flailing free.
        if uniq is not None and not syringe:
            self.sess.inv.wear_uniq(uniq, 1)
        # The blow's pay and the kill's settlement in one rp_info
        # (hold_stats), as for a burst.
        blueprint_killer_level = self.level if killed else None
        self.hold_stats()
        try:
            if hit and not target.is_player:
                # A blow that does not crit lands on stamina first, and a mob
                # has as much of it as of health: counting the health alone
                # left the first half of every knife fight training nothing.
                # melee_split never takes more stamina than there is; health
                # is capped here.
                self.award_xp(progression.MELEE, spec, min(h, pool) + s, target, **capture)
        finally:
            # A swing at anything that was never within reach provokes
            # nothing: no duel with a player, no creature turned on him. The
            # client strikes only a neighbour (Gamer.strike: isSiblings), so
            # this is one who stepped away while the blade was coming down --
            # or a modified client swinging from across the room, which would
            # otherwise hold its mark there (res=39) for as long as it kept
            # throwing a fist every half minute, or pull a creature to him
            # from where it stood.
            try:
                if reach:
                    rc.after_hostile(self, target)
                if killed:
                    rc.kill(target, self, blueprint_killer_level=blueprint_killer_level)
            finally:
                self.release_stats()

    def send_medicine_cooldown(self, remaining=None):
        if remaining is None:
            remaining = battle_medicine.remaining_ms(self.store, self.sess.char_id, now())
        self.sess.send("medCooldown", time_ms=remaining, description=battle_medicine.DESCRIPTION)

    def medicine_cooldown_blocked(self, type_id):
        if not items.battle_medicine(type_id):
            return False
        return battle_medicine.remaining_ms(self.store, self.sess.char_id, now())

    # --- healing: ss_use 2 (self) and 4 (another) -----------------------------
    def use_heal(self, p, kind):
        """Medicine waits for heal_time; supported buffs activate immediately.
        Both keep the same checks, ACK, AP cost and dose accounting."""
        if Fighter.refuse_recovery(self):
            return
        sess = self.sess
        rc = self.rc
        row = sess.inv.find(p.get("obj"))
        if row is None or row["root"] != items.HEAL:
            self.ack(inventory.RES_NOT_FOUND)
            return
        if items.premium(row['type_id']):
            error = items.residence_gear_use_error(row['type_id'], self.character())
            if error:
                # Flash translates 3 as a server timeout. Use the native
                # skill warning, or just the precise status reason in chat.
                skill = (row['type_id'] in residence_gear.MEDICINES
                         and error != residence_gear.STATUS_REQUIRED)
                self.ack(inventory.RES_LEVEL if skill else inventory.RES_UNWORDED)
                sess.answer(error)
                return
        if items.stimulant_unavailable(row["type_id"]):
            self.ack(inventory.RES_UNWORDED)
            sess.answer(items.STIMULANT_UNAVAILABLE)
            return
        if row["use_count"] <= 0:
            self.ack(inventory.RES_NO_ITEM)
            return
        if (getattr(self, "healing", None) is not None
                and effects.definition(row["type_id"]) is None):
            # Keep the accepted dose, patient and deadline. The native client
            # predicts an AP debit for every successful medicine ACK.
            self.ack(inventory.RES_OK)
            self.c_ap()
            return
        target = self
        if kind == inventory.USE_TARGET and p.get("target") is not None:
            ttype, tid = parse_target(p.get("target"))
            other = rc.actor(tid) if rc is not None and ttype == 1 else None
            if other is None or not other.is_player:
                self.ack(inventory.RES_NOT_FOUND)
                return
            if other is not self and not progression.within_reach(
                    self.cell, other.cell, sess.loc.width, sess.loc.height):
                self.ack(RES_TOO_FAR)
                return
            target = other
        if getattr(target, "dead", False):
            self.ack(inventory.RES_NOT_FOUND)
            return
        si = items.params_of(row["type_id"]) or {}
        error = effects.use_error(self, target, row['type_id'])
        if error:
            self.ack(inventory.RES_UNWORDED)
            sess.answer(error)
            return
        cost = si.get("heal_cost", 0)
        peace = items.no_combat(row["type_id"])
        if Fighter.medicine_blocked(self, peace):
            self.ack(inventory.RES_NOT_READY)
            sess.answer("Обычное лечение недоступно во время боя.")
            return
        remaining = Fighter.medicine_cooldown_blocked(self, row["type_id"])
        if remaining:
            self.ack(inventory.RES_NOT_READY)
            Fighter.send_medicine_cooldown(self, remaining)
            return
        effect = effects.definition(row["type_id"])
        if effect is not None:
            wait = effects.reuse_status(target, effect)
            if wait:
                self.ack(inventory.RES_UNWORDED)
                sess.send("buffCooldown", **wait)
                return
        else:
            refusal = medicine_refusal(self, target.character().vitals(), si)
            if refusal:
                self.ack(refusal[0])
                notify_medicine_refusal(sess, refusal)
                return
        Fighter.settle_walk(self)
        if rc is not None and rc.room.ws and self.ap < cost:
            self.refuse_no_ap()
            return
        revision = Fighter.begin_action(self)
        self.ack(inventory.RES_OK)
        ap_cost = cost if rc is not None and rc.room.ws else 0
        peace_damage = (getattr(self, "damage_revision", 0) + getattr(self, "hit_revision", 0),
                        getattr(target, "damage_revision", 0) + getattr(target, "hit_revision", 0)) if peace else None
        self.healing_peace = peace
        if effect is not None:
            # Finish in this request, including AP correction on refusal.
            # Do not publish a healing bar or queue a zero-delay callback.
            Fighter.finish_action(self, revision, "healing", self.heal_now,
                                  (row["uniq"], target, peace_damage, ap_cost))
            # Only a committed effect has a new deadline. Never start a
            # countdown on an unsuccessful activation or from the ACK alone.
            status = effects.reuse_status(target, effect)
            if status:
                sess.send("buffCooldown", **status)
            return
        # Recreate the accepted medicine's bar after old-action cancellation.
        # The item id avoids relying on ItemActivator's mutable __usedItem.
        delay = pace.paced(si.get("heal_time", 0) / 1000.0)
        sess.send("actionStart", heal_obj=BigUInt(inventory.oid_of(row)),
                  duration=int(delay * 1000))
        Fighter.schedule_action(self, revision, "healing",
            delay,
            self.heal_now, row["uniq"], target, peace_damage, ap_cost)

    def heal_now(self, uniq, target, peace_damage=None, ap_cost=0):
        self.healing = None
        if Fighter.reject_event_action(self, self.rc):
            return
        row = self.store.item(uniq)
        if (row is None or row['char_id'] != self.sess.char_id or self.dead
                or row['root'] != items.HEAL or row['use_count'] <= 0
                or row.get('count', 1) <= 0 or row.get('slot', inventory.BAG) == inventory.BANK
                or uniq in getattr(self.sess.inv, 'locked', ())):
            self.sess.send("actionCancel", release=1)
            return
        if items.premium(row['type_id']):
            error = items.residence_gear_use_error(row['type_id'], self.character())
            if error:
                self.sess.send('actionCancel', release=1)
                self.sess.answer(error)
                return
        if row is not None and effects.definition(row['type_id']) is not None:
            return effects.activate(self, uniq, target, ap_cost, peace_damage)
        if items.stimulant_unavailable(row["type_id"]):
            self.sess.send("actionCancel", release=1)
            self.sess.answer(items.STIMULANT_UNAVAILABLE)
            return
        if target.dead:
            self.sess.send("actionCancel", release=1)
            return
        if target is not self:
            rc = self.rc
            if (rc is None or target.sess.room is not rc.room
                    or not target.present(rc)
                    or not progression.within_reach(
                        self.cell, target.cell, rc.room.loc.width, rc.room.loc.height)):
                self.sess.send("actionCancel", release=1)
                return
        si = items.params_of(row["type_id"]) or {}
        peace = items.no_combat(row["type_id"])
        if Fighter.medicine_blocked(self, peace):
            self.sess.send("actionCancel", release=1)
            self.sess.answer("Обычное лечение прервано: начался бой.")
            return
        if peace and peace_damage is not None and peace_damage != (
                getattr(self, "damage_revision", 0) + getattr(self, "hit_revision", 0),
                getattr(target, "damage_revision", 0) + getattr(target, "hit_revision", 0)):
            self.sess.send("actionCancel", release=1)
            self.sess.answer("Лечение прервано полученным уроном. Предмет не израсходован.")
            return
        remaining = Fighter.medicine_cooldown_blocked(self, row["type_id"])
        if remaining:
            self.sess.send("actionCancel", release=1)
            Fighter.send_medicine_cooldown(self, remaining)
            return
        ch = self.character()
        patient = target.character()
        v = patient.vitals()
        if v["hcur"] <= 0:
            self.sess.send("actionCancel", release=1)
            return
        refusal = medicine_refusal(self, v, si)
        if refusal:
            self.sess.send("actionCancel", release=1)
            notify_medicine_refusal(self.sess, refusal)
            return
        if self.ap < ap_cost:
            self.sess.send("actionCancel", release=1)
            return
        # Wiki "Медицина": the skill moves the floor towards the ceiling by
        # skill/20 of the span; the specialisation (surgery under 30% HP,
        # first aid above) scales both by 1 + 0.2 per level.
        lo, hi = si.get("min_h_rest", 0), si.get("max_h_rest", 0)
        lo = lo + ch.skill_level(progression.MEDICINE) * (hi - lo) / 20.0
        spec = self.healing_spec(v)
        multiplier = self.healing_multiplier(ch)
        if type(spec) is not int or not 0 <= spec < progression.SPECS:
            raise ValueError("Invalid healing specialisation")
        if (isinstance(multiplier, bool) or not isinstance(multiplier, (int, float))
                or not math.isfinite(multiplier) or multiplier < 0):
            raise ValueError("Invalid healing multiplier")
        in_combat = ap_cost > 0 or (self.rc is not None and self.rc.room.ws)
        cooldown = (battle_medicine.validate_duration(self.medicine_cooldown_seconds())
                    if items.battle_medicine(row["type_id"]) and in_combat else None)
        if cooldown is not None:
            cooldown = min(cooldown, battle_medicine.duration(row['type_id']))
        mult = (1 + 0.2 * spec_or_zero(ch, spec)) * multiplier
        healed = min(v["hmax"] - v["hcur"], int(RNG.uniform(lo, hi) * mult))
        slo, shi = si.get("min_st_rest", 0), si.get("max_st_rest", 0)
        rested = min(v["smax"] - v["scur"], int(RNG.uniform(slo, shi) * mult))
        # Consume the checked dose before granting vitals/AP or broadcasting
        # success. A failed write must not heal for free or start cooldown.
        left = row["use_count"] - 1
        stacked = left <= 0 and items.heapable(row['type_id']) and row.get('count', 1) > 1
        try:
            if stacked:
                self.store.update_item(uniq, count=row['count'] - 1)
            elif left <= 0:
                self.store.delete_item(uniq)
            else:
                self.store.update_item(uniq, use_count=left)
        except storage.CommitError:
            self.sess.inv.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Medicine consumption failed for character %s", self.sess.char_id)
            self.sess.send("actionCancel", release=1)
            return
        # A committed dose must start its cooldown even if a later send fails.
        if cooldown is not None:
            remaining = battle_medicine.start(
                self.store, self.sess.char_id, now(), cooldown)
        patient.hp = v["hcur"] + max(0, healed)
        patient.sp = v["scur"] + max(0, rested)
        arena = getattr(getattr(self.sess, 'room', None), 'ny_fight', None)
        if arena and self is not target:
            import ny27_bunker
            restored = max(0, healed) + max(0, rested)
            if self.sess.room.loc.id in ny27_bunker.BUNKER_IDS:
                ny27_bunker.record_contribution(arena, self, restored, now(), patient=target)
            else:
                arena.record(self, restored, now())
        if ap_cost:
            self.ap -= ap_cost
        room = self.sess.room
        frame = ("heal", dict(id=self.eid, target=target.eid,
                              hp=patient.hp, sp=patient.sp))
        if room is not None:
            room.broadcast(frame)
        else:
            self.sess.send(frame[0], **frame[1])
        if stacked:
            self.sess.inv.push_di(self.store.item(uniq))
        elif left <= 0:
            self.sess.inv.push_status(row, 0)
        else:
            self.sess.inv.push_di(self.store.item(uniq))
        if cooldown is not None:
            Fighter.send_medicine_cooldown(self, remaining)
        if healed > 0 and hi:
            # Wiki: experience = healed * min(2, patient's max HP / the
            # item's ceiling), half to the skill, half to the specialisation.
            mo = min(2.0, v["hmax"] / float(hi))
            changed = ch.gain_xp(progression.MEDICINE, int(healed * mo), spec,
                                 xp_factor=effects.skill_xp_factor(self.sess))
            if any(changed.values()):
                self.sess.push_stats(**changed)
            if progression.moves_vitals(changed):
                self.sess.push_vitals()

    # --- experience ---------------------------------------------------------
    def award_xp(self, skill, spec, dealt, target, *, capture_member=holdings.CONTRIBUTION_UNSET):
        """Record actual HP/SP harm; experience is paid only at the death.

        Each skill/spec keeps its own harm and damage-time reward, including
        the trained skill's level and active XP bonuses. Regeneration cannot
        mint another kill price, and a late weapon or buff cannot inherit
        somebody else's earlier contribution. A character's stable ID keeps
        a reconnect from retaining its old Fighter/Session until the kill.
        """
        if getattr(getattr(self.sess, 'room', None), 'ny_fight', None):
            return
        if eden_harvest.is_palm(self.sess.loc, target):
            return
        st = getattr(target, "stats", None)
        if st is None or dealt <= 0 or not getattr(target, "alive", True):
            return
        try:
            ledger = getattr(target, "xp_ledger", None)
            if ledger is not None:
                owner = getattr(self.sess, "char_id", None)
                key = owner if owner is not None else self
                row = ledger.setdefault(key, [0.0, 0.0, skill, spec, {}, owner])
                row[0] += dealt
                row[2], row[3] = skill, spec
                ch = self.character()
                trained_spec = (spec if spec is not None and 0 <= spec < progression.SPECS
                                and ch.spec[spec][0] >= 0 else None)
                bucket = row[4].setdefault((skill, trained_spec), [0.0, 0.0])
                bucket[0] += dealt
                bucket[1] += Fighter.xp_reward(self, skill, dealt, target)
                # Later levelling or departure must not lower the level used
                # for loot. Keep the contributor's level at the time of the hit.
                target.loot_level = max(getattr(target, 'loot_level', 0), self.level)
            # The same harm on the capture ledger, by character: what a
            # warehouse's boss is taken by (holdings.py; mobs.Mob.capture_harm).
            harm = getattr(target, "capture_harm", None)
            char_id = getattr(self.sess, "char_id", None)
            if harm is not None and char_id:
                harm[int(char_id)] = harm.get(int(char_id), 0) + dealt
        finally:
            if getattr(target, 'type_id', None) in bosses.WAREHOUSE_MASTERS:
                try:
                    holdings.record_contribution(self, target, dealt, member=capture_member)
                except Exception:
                    # The complete in-memory ledger survives a failed write;
                    # lethal settlement persists it atomically with the winner.
                    log.exception('Warehouse contribution checkpoint failed for mob %s',
                                  getattr(target, 'eid', target.type_id))

    def xp_reward(self, skill, share, target):
        """Value at the damaging action, before any fractional rounding."""
        ch = self.character()
        st = target.stats
        if not OBJECTS_PAY_XP and getattr(st, "role", None) == "object":
            return 0.0
        return (progression.combat_mob_xp(
            target.level, ch.skill[skill][0], share, getattr(st, "xp_mult", 1))
            # Content bonus follows the ordinary capped kill, including spec-only XP.
            * getattr(st, "kill_xp_multiplier", 1)
            * effects.multiplier(self.sess, 'mob_exp',
                                 bonus=(progression.PREMIUM_XP_BONUS[ch.premium_level()]
                                        + progression.combat_calendar_multiplier() - 1)))

    def credit_xp(self, skill, spec, share, target, *, reward=None):
        """Pay a settled share, or an explicit damage-time reward snapshot.

        Skill and spec keep separate fractions so switching weapons cannot
        move the first weapon's residue into the next. Combat skill stops at
        18; the learned specialisation continues on its existing capped curve.
        """
        if share <= 0:
            return
        ch = self.character()
        if not OBJECTS_PAY_XP and getattr(target.stats, "role", None) == "object":
            return
        spec_only = (skill in (progression.SHOOTING, progression.MELEE)
                     and ch.skill[skill][0] >= progression.COMBAT_SKILL_CAP)
        spec_on = spec is not None and 0 <= spec < progression.SPECS and ch.spec[spec][0] >= 0
        if reward is None:
            reward = Fighter.xp_reward(self, skill, share, target)
        changed = {"skills": set(), "specs": set(), "attribs": set()}
        if not spec_only:
            xp = ch.carry_xp(skill, reward)
            if xp > 0:
                changed = ch.gain_xp(skill, xp, skill_cap=progression.COMBAT_SKILL_CAP,
                                     premium=False)
        if spec_on:
            xp = ch.carry_spec_xp(spec, reward)
            if xp > 0:
                for name, indexes in ch.gain_spec_xp(spec, xp, premium=False).items():
                    changed[name] |= indexes
        if any(changed.values()):
            self.stats_changed(changed)
        if progression.moves_vitals(changed):
            self.sess.push_vitals()

    # --- one rp_info for a burst that kills ---------------------------------
    def hold_stats(self):
        """Keep the rp_info of what follows until release_stats: the harm of
        a killing blow and the rest of the kill's price (settle_xp) arrive
        in one breath, and the client prints «Стрельба +5» twice for one
        shot, once per frame, where one «+10» is what happened."""
        if self.held_stats is None:
            self.held_stats = {"skills": set(), "specs": set(), "attribs": set()}

    def stats_changed(self, changed):
        """What gain_xp moved: pushed now, or kept for release_stats."""
        if self.held_stats is None:
            self.sess.push_stats(**changed)
            return
        for group, idxs in changed.items():
            self.held_stats[group] |= idxs

    def release_stats(self):
        held, self.held_stats = self.held_stats, None
        if held and any(held.values()):
            self.sess.push_stats(**held)

    def count_kill(self, mob_type, *, mandarin=False):
        """A mob died by this player's hand: kill quests advance and the
        journal is told (KillMobQuest.update reads kill_num)."""
        if not self.sess.char_id:
            return
        # Commit all matching counters together; publish only committed progress.
        with storage.atomic(self.store.db):
            frames = quests.kill_progress(self.store, self.sess.char_id, mob_type, mandarin=mandarin)
            self.character().save(self.store)
        for cmd, params in frames:
            self.sess.send(cmd, **params)

    def pvp_kill(self, victim):
        """Another player died by this one's hand: the trophy.

        Skills and specialisations learn from creatures only (the wiki's
        "Игромеханика": experience is paid when the harm was done to a mob),
        and award_xp keeps to that. What a fight between people trains is the
        card's other number, «Навык бойца» -- rep, whose ranks run from
        Странник to Ассасин and whose rise the client announces by itself
        («Навык бойца повышен на: N», SpecSkillMessages.increase_reputation)
        when userInfo_Player brings a larger one. The kill itself pays none
        of it any more. The owner's rule: «навык бойца качается, если убить
        кого-то, получить с него трофей и сдать». So a killer at the
        victim's level or up to two above gets at most one trophy per
        victim per hour, in the bag the death
        has just left on the victim's cell (die() put down what fell off
        the body first), and the skill is paid when that trophy is
        registered (trophies.Collection.register).
        """
        trophies.drop(self, victim, LOOT_OWNER, inventory.BAG)

    # --- death and resurrection ----------------------------------------------
    def die(self, killer):
        self._recent_fire = None
        """hcur reached 0. lch;dead=<me> puts the client into DEAD_STATE and
        opens the regeneration window; until resurrect, blocks() holds.

        The flag goes to the database as well as into memory. A death a
        logout undoes is no death at all, and characters.death is what the
        next login is told about by persInfo;death (Session.send_account).
        """
        # A barter ends with the life, and before anything falls off the
        # body: what was on the table is the dead player's again, as much a
        # thing that can fall as the rest of the backpack. getattr, because
        # the suites fight with sessions of their own that have no barter.
        barter = getattr(self.sess, "barter", None)
        if barter is not None:
            barter.died()
        if getattr(self.sess, "walk", None) is not None:
            cell = self.sess.stop_walk()
            self.sess._completed_walk = None
            self.sess.cancel_passage()
            self.sess.stop_chase()
        if self.sess.room is not None:
            # A viewer may still animate the final step after the server has
            # completed it. Freeze even a completed route before the corpse.
            self.sess.room.broadcast(("actionCancel", dict(
                id=self.eid, pos=self.cell, stop_aim=1, release=1)))
        self.dead = True
        self.recovery_until = 0.0
        was_immobilized = self.immobile_until > 0 or self.cryo_until > 0
        self.immobile_until = self.cryo_until = 0.0
        if was_immobilized:
            self.sess.effects.send_list()
        self.end_duels()
        self.cancel_timers()
        self.loot = None
        ch = self.character()
        ch.hp = 0
        ch.save(self.store)
        if self.sess.char_id:
            self.store.save_character_state(self.sess.char_id, death=1)
        room = self.sess.room
        if room is not None:
            room.broadcast(("lch", dict(dead=self.eid)))
            # PvE deaths retain their ordinary losses. A player cannot farm
            # possessions from a victim four or more levels below them.
            if not getattr(room, 'ny_fight', None) and (
                    killer is None or not killer.is_player or killer.level - self.level < 4):
                self.drop_on_death(killer)
        # Nothing here to shoot at any more. think() would notice on its
        # next tick (present() is false for a corpse), but until then the
        # room stays at war over a target that cannot be hit.
        rc = self.rc
        if rc is not None:
            for mob in rc.mobs.values():
                if mob.target is self or mob.spit_target is self:
                    rc.mob_release(mob)
        log.info("  ..    %s died%s", self.sess.nick,
                 "" if killer is None else " to %s" % killer.eid)

    def drop_on_death(self, killer=None):
        """What the corpse leaves lying on its cell: death_losses decides,
        the owner's rules for every death.

        All of it goes into ONE bag on the cell of the death, the ordinary
        one a mob's loot lands in, so the killer -- or anybody -- picks it up
        through the loot session that already exists (ss_create;s_type=0,
        ss_get;slot=24, ss_upd), and it expires with it (LOOT_LIFETIME).

        Every move of the death is one transaction (Store.drop_items): a
        thing that falls whole changes owner under its own serial, a stack
        that loses a part keeps the rest under its serial and the part
        becomes a row of its own. Then the client is told, the way it is
        told of every other removal, since it takes nothing away by itself:
        ss_obj_status;status=0 for a thing that left whole -- PersEquip.
        ss_obj_status looks for the id in the bag, both hands and all six
        clothing slots, and its removeItem runs checkFullSet, so the wearer's
        own figure is redrawn there -- and ss_di_heap with the new size for a
        stack that kept the rest (inventory.push_status, push_di). When
        anything came off the body the gear is recounted (Inventory.
        refresh_gear): the bonuses of the pieces and of their sets, pushed
        to the victim and the bars to the room, and the figure to everybody
        else in the room. A line in the chat says what fell.
        """
        rc = self.rc
        if rc is None or not self.sess.char_id:
            return
        inv = self.sess.inv
        rows = inv.rows(slots=inventory.BODY_SLOTS + (inventory.BAG,))
        losses = death_losses(rows, inv.locked)
        # None moves the row whole; a number splits that many pieces off.
        plan = [(row, None if n >= pieces_of(row) else n) for row, n in losses]
        if any(row['type_id'] == prison_armbands.TYPE for row in rows):
            try:
                plan, ground = prison_armbands.death_drop(inv, plan)
            except storage.CommitError:
                inv.close_after_uncertain_commit()
                return
        else:
            if not plan:
                return
            ground = self.store.drop_items(self.sess.char_id, plan, LOOT_OWNER,
                                           inventory.BAG)
        if not plan:
            return
        if ground is None:
            # A row was no longer as it was read a moment ago, and nothing
            # at all was written: better nothing lost than half a death.
            log.warning("  !!    %s died, but the things to drop changed under"
                        " the write: nothing falls", self.sess.nick)
            return
        off_body = False
        for row, part in plan:
            if part is None:
                inv.forget_reload(row["uniq"])
                inv.push_status(row, 0)
                off_body = off_body or row["slot"] in inventory.WEAR_SLOTS
            else:
                inv.push_di(dict(row, count=row["count"] - part))
        # die() froze the walk before announcing the corpse. Loot and the
        # PvP trophy use that authoritative death hex.
        # The visual marker belongs only to the player who caused this death.
        # It is independent of trophy eligibility and never grants pickup rights.
        finisher = (getattr(getattr(killer, 'sess', None), 'char_id', None)
                    if killer is not None and killer.is_player else None)
        if finisher == self.sess.char_id:
            finisher = None
        rc.add_to_bag(self.sess.pos, ground, dropped_by=finisher,
                      drop_owner=self.sess.char_id,
                      drop_reason="pvp_death" if finisher else "pve_death")
        if off_body:
            inv.refresh_gear()
        self.sess.say(lost_line(plan))
        log.info("  ..    %s drops %s on cell %d", self.sess.nick,
                 ", ".join("%d%s (type %d)" % (row["uniq"], "" if part is None
                                               else "/%d" % part, row["type_id"])
                           for row, part in plan), self.sess.pos)

    def resurrect(self, p):
        """resurrect;res_type=0|1|2 -- the buttons of the regeneration window
        (gpui/RegenerationInterface.as), and what each one costs.

        RESURECT_FREE=0 is the button main.swf labels "Частичное
        восстановление" (freeOfCharge_btn): "Я выкарабкаюсь сам", 10% of
        health and 10% of stamina, "this option will be chosen automatically
        in N s". It is enabled from the moment the window opens, and the
        countdown only presses it for a player who does not; so it is taken
        whenever it comes, and FREE_SHARE_PERCENT of both is what the body
        wakes up with. A refusal here would not be silent: ErrorReport
        listens to every cmdAck, so a 17 ("wait for the countdown") shows
        "Объект не готов" over a button the window lets the player press,
        and the press does nothing.

        RESURECT_GOLD=1 is "Полное восстановление" (paymentGold_btn, 100% of
        both): it costs GOLD_COST=5 and hides itself when the purse is short
        of it (init/uiUpd, with a link to the top-up page in its place).
        RESURECT_AFRO=2 costs the 500 payAfro checks for; the class wires a
        paymentAfro_btn, but the window in main.swf places none, so only a
        hand-made frame sends it. The two are not one price: GOLD_COST is
        five hundredths of an ounce (0.05 G), and at the gold_to_afro_rate
        this server sends (progression.GOLD_TO_AFRO_RATE, 50 000) 500 afro
        are 0.01 of an ounce. Both give HP and stamina back whole.

        Then home, always: the location registered with a resident
        (on_conv;op=0), or the starting cell when none was. resurrectAck
        closes the window and returns the client to LOCAL_STATE on res=0, so
        the acknowledgement goes first and Session.go_home's lcall second.
        """
        if not self.dead:
            # The window is not up. Nothing to do, but the ack is owed.
            self.ack(inventory.RES_OK)
            return
        res_type = int(p.get("res_type", 0) or 0)
        ch = self.character()
        if res_type == RES_GOLD:
            if ch.gold < RESURRECT_GOLD:
                self.ack(inventory.RES_NO_MONEY)
                return
            ch.add_money(gold=-RESURRECT_GOLD)
        elif res_type == RES_AFRO:
            if ch.afro < RESURRECT_AFRO:
                self.ack(inventory.RES_NO_MONEY)
                return
            ch.add_money(afro=-RESURRECT_AFRO)
        if res_type in (RES_GOLD, RES_AFRO):
            # None is how the Character spells "full" (progression.py).
            ch.hp = None
            ch.sp = None
        else:
            ch.hp = max(1, ch.hp_max * FREE_SHARE_PERCENT // 100)
            ch.sp = ch.sp_max * FREE_SHARE_PERCENT // 100
        self.dead = False
        # Resurrection puts the character at their home, well away from
        # whoever killed them; carrying the duel's timer across would lock
        # them out of the map on arrival.
        self.end_duels()
        ch.save(self.store)
        if self.sess.char_id:
            self.store.save_character_state(self.sess.char_id, death=0)
        self.ack(inventory.RES_OK)
        if res_type:
            self.sess.push_money()
        log.info("  ..    %s resurrects (res_type=%d) and goes home",
                 self.sess.nick, res_type)
        self.sess.go_home(reason=prison_armbands.DEATH_RESPAWN)

    # --- the loot window ------------------------------------------------------
    def open_loot(self, p):
        """ss_create;s_type=0;target=<cell>: Loot.createSession from a click
        on a bag, after Gamer.gotoLoot walked onto its cell -- or from
        PersEquip.dropItem, a thing dragged out of the equipment window onto
        the ground, which opens a session with no window on the player's own
        cell, bag or no bag.

        So the player's own cell opens with nothing on it too, and the first
        thing dropped there puts the bag down (ss_upd). Refused, Loot.status
        would stay false and every drop after it would wait in dropStack for
        a session that never comes: nothing could be thrown away on empty
        ground at all."""
        rc = self.rc
        cell = int(p.get("target", 0) or 0)
        bag = rc.loot.get(cell) if rc is not None else None
        if bag is None and (rc is None or cell != self.cell):
            self.ack(inventory.RES_NOT_FOUND)
            return
        loc = self.sess.loc
        if not progression.within_reach(self.cell, cell, loc.width, loc.height):
            self.ack(RES_TOO_FAR)
            return
        Fighter.stop_movement(self)
        if bag is not None:
            # Reopening must not refresh deadlines or cancel the pending
            # cleanup retry while the persisted state is uncertain.
            if getattr(bag, 'expiry_failed', False):
                inventory.refuse_loot(self, 'Добыча обновляется. Попробуйте ещё раз.')
                return
            try:
                deadlines = self.store.extend_ground(rc.place, cell, time.time(), LOOT_LIFETIME)
            except storage.CommitError:
                self.sess.inv.close_after_uncertain_commit()
                return
            except Exception:
                log.exception('Could not refresh ground at %s/%s', rc.place, cell)
                inventory.refuse_loot(self, 'Не удалось открыть добычу. Попробуйте ещё раз.')
                return
            for uniq in bag.uniqs:
                if uniq in deadlines:
                    bag.until[uniq] = deadlines[uniq]
            if rc.expire_bag(cell) is False:
                inventory.refuse_loot(self, 'Не удалось открыть добычу. Попробуйте ещё раз.')
                return
            if cell not in rc.loot and cell != self.cell:
                self.ack(inventory.RES_NOT_FOUND)
                return
        self.loot = cell
        self.ran_out = []           # a new window, listed afresh (ss_get)
        self.ack(inventory.RES_OK)

    def session_items(self):
        """Rows behind the 0 divider of ss_get;slot=24 while a bag is open."""
        rc = self.rc
        loc = self.sess.loc
        if self.loot is not None and not progression.within_reach(self.cell, self.loot, loc.width, loc.height):
            self.loot = None
            return []
        bag = rc.loot.get(self.loot) if rc is not None and self.loot is not None else None
        if bag is None or getattr(bag, 'expiry_failed', False):
            return []
        rows = _ground_items(self.store, bag.uniqs)
        visible = [r for r in rows if r is not None
                   and eden_ground.visible(self, r, bag.cell) and _visible_personal_drop(self, r)]
        if any(r['type_id'] in new_year.COLLECTIBLES for r in visible):
            import ny27_quests
            return list(ny27_quests.collection_rows(visible, self.sess.inv.bag_pieces()))
        return visible

    def ss_upd(self, p):
        """Loot.UPD_*: 1 to the bag, 2 back to the ground, 3 everything,
        0 close (sent bare, no ack). False when no bag is open."""
        if self.loot is None:
            return False
        try:
            code = int(p.get("s_status", -1))
        except (TypeError, ValueError):
            code = -1
        if code == 0:
            self.loot = None
            return True
        rc = self.rc
        loc = self.sess.loc
        if not progression.within_reach(self.cell, self.loot, loc.width, loc.height):
            self.loot = None
            self.ack(RES_TOO_FAR)
            return True
        Fighter.stop_movement(self)
        if rc is not None and prison_armbands.prison_of(getattr(loc, 'id', None)):
            prison_armbands.expire_ground(rc)
        bag = rc.loot.get(self.loot) if rc is not None else None
        if bag is not None and getattr(bag, 'expiry_failed', False):
            inventory.refuse_loot(self, 'Добыча обновляется. Попробуйте ещё раз.')
            return True
        if bag is not None and eden.inside(loc):
            eden_ground.refresh_bag(rc, bag)
            bag = rc.loot.get(self.loot)
        # A session on the player's own cell outlives its bag (close_bag):
        # the window or the equipment's drop is still open on the client,
        # and the next thing put down there puts a new bag down.
        underfoot = rc is not None and self.loot == self.cell
        if bag is None and not (underfoot and code == 2):
            if not underfoot:
                self.loot = None
            self.ack(inventory.RES_NOT_FOUND)
            return True
        inv = self.sess.inv
        if code == 1:
            parsed = inventory.parse_oid(p.get("obj"))
            row = self.store.item(parsed[0]) if parsed else None
            if (row is None or row["uniq"] not in bag.uniqs
                    or not _visible_personal_drop(self, row)
                    or tuple(parsed[1:]) != (row["type_id"], row["root"])):
                self.ack(inventory.RES_NOT_FOUND)
                return True
            if eden.restricted_item(row["type_id"]):
                if tuple(parsed[1:]) != (row['type_id'], row['root']):
                    self.ack(inventory.RES_NOT_FOUND)
                else:
                    eden_ground.take(self, bag, [row])
                return True
            if (items.acquisition_blocked(row["type_id"])
                    or row["type_id"] == quests.LABORANT_PART
                    or row["type_id"] in items.PERSONAL_EQUIPMENT):
                inventory.refuse_loot(self, 'Этот предмет нельзя забрать.')
                return True
            if inv.total_weight() + inventory.weight_of(row) > inv.carry_limit():
                self.ack(inventory.RES_OVERLOAD)
                return True
            if row['type_id'] == prison_armbands.TYPE:
                if tuple(parsed[1:]) != (row['type_id'], row['root']):
                    self.ack(inventory.RES_NOT_FOUND)
                    return True
                prison_armbands.pickup(self, bag, [row])
                return True
            # take commits before acknowledging; an emptied bag marker
            # still follows the acknowledgement the native client expects.
            self.take(bag, [row])
        elif code == 2:
            row = inv.find(p.get("obj"))
            if row is None:
                self.ack(inventory.RES_NOT_FOUND)
                return True
            if items.weapon_use_error(row['type_id']):
                # A paused item must not be put into a bag nobody can pick up.
                inventory.refuse_loot(self, items.WEAPON_UNAVAILABLE)
                return True
            if (row['type_id'] == prison_armbands.TYPE
                    or eden.restricted_item(row["type_id"]) or gold_item(row["type_id"])):
                # A shared ground bag must not bypass gold gear's binding.
                # Plantation property cannot be handed to another worker or
                # left behind to outlive its owner's release and cleanup.
                # Refuse before changing ownership or creating a bag; the
                # failed transfer ack restores the item on the client.
                inventory.refuse_loot(self, 'Этот предмет нельзя оставить на земле.')
                return True
            if (quests.not_on_ground(row["type_id"])
                    or row["type_id"] in items.PERSONAL_EQUIPMENT):
                # A quest's parcel stays with whoever it was handed to
                # (quests.START_OBJ_NOT_ON_GROUND). Before any bag is put
                # down; on anything but 0 Loot.transferAck puts it back in
                # the bag, and the session stays open for the next drop.
                log.info("  ..    %s keeps %d: a quest hands it over",
                         self.sess.nick, row["type_id"])
                inventory.refuse_loot(self, 'Этот предмет нельзя выбросить из рюкзака.')
                return True
            # Persist the new owner and its recoverable ground position as
            # one unit. A failed ground write must leave the item in the bag.
            ground = rc
            while ground.heir is not None:
                ground = ground.heir
            until = {row["uniq"]: time.time() + LOOT_LIFETIME}
            try:
                with storage.atomic(self.store.db):
                    if not self.store.lock_quest_character(self.sess.char_id):
                        inventory.refuse_loot(self, 'Не удалось выбросить предмет. Попробуйте ещё раз.')
                        return True
                    if inv.find(p.get("obj")) != row:
                        self.ack(inventory.RES_NOT_FOUND)
                        return True
                    self.store.update_item(row["uniq"], char_id=LOOT_OWNER, slot=inventory.BAG)
                    self.store.lay_down(until, ground.place, self.loot,
                                        drop_owner=self.sess.char_id, drop_reason="manual")
            except storage.CommitError:
                inv.close_after_uncertain_commit()
                return True
            except Exception:
                log.exception("Dropping item failed for character %s", self.sess.char_id)
                inventory.refuse_loot(self, 'Не удалось выбросить предмет. Попробуйте ещё раз.')
                return True
            # The client moves it on this ack; publish only committed state.
            # until prevents add_to_bag from persisting the ground a second time.
            try:
                self.ack(inventory.RES_OK)
            finally:
                rc.add_to_bag(self.loot, [row], until)
        elif code == 3:
            rows = self.session_items()
            if not rows:
                # A nonempty shared bag may contain only another player's drops.
                self.ack(inventory.RES_NOT_FOUND)
                return True
            now = time.time()
            reserved = {row['uniq'] for row in rows
                        if row['root'] == items.TROPHY
                        and (rec := self.store.trophy(row['uniq']))
                        and rec['killer_id'] != self.sess.char_id
                        and rec['pickup_until'] > now}
            remaining = ()
            if reserved:
                # Legacy clients move the whole visible bag on a success ACK.
                # Only a client advertising selective pickup can accept a subset.
                if p.get('partial') != 1:
                    inventory.refuse_loot(self, 'Трофей пока может забрать только победитель.')
                    return True
                remaining = tuple(row for row in rows if row['uniq'] in reserved)
                rows = [row for row in rows if row['uniq'] not in reserved]
            # A shared bag can change after ss_get. Only clients requesting
            # exact IDs understand a full receipt instead of the native ACK.
            receipt = dict(partial=bool(reserved), confirmed=p.get('confirm_loot') == 1,
                           remaining=remaining)
            if any(eden.restricted_item(r['type_id']) for r in rows):
                eden_ground.take(self, bag, rows, **receipt)
                return True
            if any(items.acquisition_blocked(r["type_id"])
                   or r["type_id"] == quests.LABORANT_PART
                   or r["type_id"] in items.PERSONAL_EQUIPMENT for r in rows):
                inventory.refuse_loot(self, 'Не все предметы можно забрать. Выберите их по одному.')
                return True
            if inv.total_weight() + sum(inventory.weight_of(r) for r in rows) \
                    > inv.carry_limit():
                # All or nothing: on res=0 the client moves every item itself.
                self.ack(inventory.RES_OVERLOAD)
                return True
            if any(row['type_id'] == prison_armbands.TYPE for row in rows):
                prison_armbands.pickup(self, bag, rows, **receipt)
                return True
            self.take(bag, rows, all_items=True, **receipt)
        else:
            inventory.refuse_loot(self, 'Неизвестное действие с добычей. Откройте окно заново.')
        return True

    def take(self, bag, rows, all_items=False, partial=False, confirmed=False, remaining=()):
        """Commit current ground rows before the native transfer acknowledgement."""
        inv = self.sess.inv
        try:
            with storage.atomic(self.store.db):
                if not self.store.lock_quest_character(self.sess.char_id):
                    inventory.refuse_loot(self, 'Не удалось забрать добычу. Попробуйте ещё раз.')
                    return
                ids = [row['uniq'] for row in rows]
                locked = _ground_items(self.store, ids, lock=True)
                present = set(bag.uniqs) if len(ids) > 1 else bag.uniqs
                for shown, current in zip(rows, locked):
                    if (current != shown or current["char_id"] != LOOT_OWNER
                            or shown["uniq"] not in present):
                        self.ack(inventory.RES_NOT_FOUND)
                        return
                if inv.total_weight() + sum(inventory.weight_of(row) for row in rows) > inv.carry_limit():
                    self.ack(inventory.RES_OVERLOAD)
                    return
                self.store.pick_up(ids, self.sess.char_id, inventory.BAG)
        except accounts.TrophyReserved:
            inventory.refuse_loot(self, 'Трофей пока может забрать только победитель.')
            return
        except storage.CommitError:
            inv.close_after_uncertain_commit()
            return
        except Exception:
            log.exception("Ground pickup failed for character %s", self.sess.char_id)
            inventory.refuse_loot(self, 'Не удалось забрать добычу. Попробуйте ещё раз.')
            return
        # Update the shared bag before any socket publication can fail.
        if len(ids) == 1:
            bag.uniqs.remove(ids[0])
        elif ids:
            taken = set(ids)
            bag.uniqs[:] = [uid for uid in bag.uniqs if uid not in taken]
        for uid in ids:
            bag.until.pop(uid, None)
            bag.dropped_by.pop(uid, None)
        try:
            inventory.pickup_ack(self, rows, partial, confirmed, remaining)
            if all_items:
                for row in self.ran_out:
                    inv.push_status(row, 0)
                self.ran_out = []
        finally:
            if not bag.uniqs:
                self.rc.close_bag(bag.cell)
            else:
                self.rc.mark_bag(bag)

    # --- effects (6.12, the minimum) -------------------------------------------
    def e_get_si(self, p):
        """e_si with every key Effect.clone reads, all neutral. Five of these
        may be in flight (EffectsFactory.packageLength) and each must be
        answered. name is a string id: the shared empty string."""
        active = getattr(self.sess, 'effects', None)
        if active is not None and active.static(int(p.get('type', 0) or 0)):
            return
        self.sess.send("e_si", type=int(p.get("type", 0) or 0),
                       name=quests.EMPTY_STRING_ID, work_time=0, update_delta=0,
                       attribs_mask=0, attribs=[], skills_mask=0, skills=[],
                       specs_mask=0, specs=[], max_hp=0, max_sp=0, max_od=0,
                       critical_probability=0, critical_evade=0, armor=0,
                       mob_exp=0, pl_exp=0, mob_drop=0, pl_drop=0, res_icon=1,
                       immob=0, stun=0)

    def e_get_di(self, p):
        active = getattr(self.sess, 'effects', None)
        if active is not None and active.dynamic(int(p.get('type', 0) or 0)):
            return
        self.sess.send("e_di", type=int(p.get("type", 0) or 0),
                       mobi_id=int(p.get("mobi_id", 0) or 0), time=0)

    # --- regeneration ----------------------------------------------------------
    def regen(self):
        """Wiki: once a minute, +constitution HP (or +1 under 30%), each
        point paid with a point of stamina, and +1 stamina. Only a change
        is announced, as usrUp, so the "+N" floats over the head."""
        if self.dead:
            return
        ch = self.character()
        v = ch.vitals()
        hp, sp = v["hcur"], v["scur"]
        if hp < v["hmax"]:
            gain = ch.attr(progression.CONSTITUTION) if hp >= 0.3 * v["hmax"] else 1
            gain = max(0, min(gain, v["hmax"] - hp, sp))
            hp += gain
            sp -= gain
        sp = min(v["smax"], sp + 1)
        if (hp, sp) != (v["hcur"], v["scur"]):
            ch.hp, ch.sp = hp, sp
            rc = self.rc
            if rc is not None:
                rc.push_vitals(self)


# --- one room -------------------------------------------------------------

def show_mob_death(room, mob):
    if getattr(room, 'motion', None) is not None:
        room.motion.advance()
    cell = (mob.walk_cell(now()) if getattr(mob, 'walk', None) is not None
            and getattr(room, 'motion', None) is None else mob.cell)
    mob.cell, mob.walk = cell, None
    room.broadcast(("actionCancel", dict(id=mob.eid, pos=cell, stop_aim=1)))
    if getattr(room, 'motion', None) is not None:
        room.motion.forget(mob)
    mob.alive = False
    mob.target = None
    mob.spit_target = None
    mob.spit_next_at = None
    if mob.aim is not None:
        mob.aim.cancel()
        mob.aim = None
    # lch;dead plays the death animation and clears the figure's nick and
    # focus; the corpse stays until lostUser (DisplayLocScene.dead).
    room.broadcast(("lch", dict(dead=mob.eid)))

def fade_mob(room, eid, witnesses):
    for sess in witnesses:
        if sess in room.players:
            rooms.send_to(sess, "lch", dict(lostUser=eid))


class RoomCombat:
    """War state and target-resolution policies shared by players and mobs.

    Fighter preparation owns only the attacker's final parameters, before an
    action is accepted. These pure policies run at impact, with live attacker
    and target; they must accept both mob and player actors and must not mutate
    them. Critical hooks return bool, damage hooks nonnegative (HP, SP) pairs.
    Exceptions must never be used as an ordinary miss/refusal. Actual damage,
    costs and broadcasts remain in the shared resolution code.
    """

    def __init__(self, room, store):
        self.room = room
        self.store = store
        self.mobs = {eid: mobs.Mob(eid, npc.type_id, npc.cell)
                     for eid, npc in room.npcs.items() if npc.root == world.MOB}
        coasts.prepare_room(self)
        eden_harvest.prepare_room(self)
        holdings.prepare_room(self)
        battle_balance.prepare_world_boss_defence(self)
        caravan_manager = getattr(room, 'caravans', None)
        if caravan_manager is not None:
            caravan_manager.bind_combat(self)
        # The ones that keep hours instead of the respawn timer (bosses.py):
        # keep_hours brings them in and sends them away.
        self.bosses = [m for m in self.mobs.values()
                       if bosses.keeps_hours(m.type_id, self.room.loc.id)]
        self.recall_kills()
        # A boss's escort (data/placements.json "escort", rooms.Room.escorts):
        # while the room has a boss keeping hours, one killed waits for its
        # next arrival rather than the respawn timer.
        escorts = getattr(room, "escorts", ())
        self.escorts = [m for m in self.mobs.values() if m.eid in escorts]
        self.loot = {}          # cell -> LootBag
        # The combat state of the room that took this one's ground over when
        # a pack's room was taken away (hand_over): a corpse still fading
        # here then drops its bag there.
        self.heir = None
        self.timer = None
        self.ap_last = 0.0

    # --- pure target-resolution policies ------------------------------------------
    def ranged_defence(self, target):
        cache = getattr(self, '_ranged_defences', None)
        if cache is None or not isinstance(target, Fighter):
            return None
        # A P entitlement may expire even during a synchronous pull. Keep its
        # live clock gate; no defence survives this resolve or an entitlement edge.
        key = target, target.character().premium_level()
        return cache.setdefault(key, {})

    def ranged_critical(self, shooter, target, weapon, optimal):
        return battle_balance.ranged_critical(shooter, target, weapon, optimal, ordinary=True,
                                              defence=self.ranged_defence(target) if self is not None else None)

    def melee_critical(self, attacker, target, chance):
        return battle_balance.melee_critical(attacker, target, chance, ordinary=True)

    def bullet_damage(self, shooter, target, weapon, damage, stamina_damage, critical, stamina_left):
        rifle = (weapon.spec == SPEC_OF_WEAPON[items.RIFLE] if shooter.is_player
                 else getattr(shooter.stats, 'weapon_class', None) == 'rifle')
        return battle_balance.split(shooter, target, damage, weapon.piercing, critical,
                                    stamina_left, stamina_damage, rifle=rifle, ordinary=True,
                                    defence=self.ranged_defence(target) if self is not None else None)

    def melee_damage(self, attacker, target, damage, critical, stamina_left):
        return battle_balance.split(attacker, target, damage, 1, critical, stamina_left,
                                    melee=True, ordinary=True)

    # --- who is here -------------------------------------------------------------
    def fighters(self):
        return [s.combat for s in list(self.room.players)]

    def actor(self, entity_id):
        """A living mob or a living player of this room by entity id."""
        mob = self.mobs.get(entity_id)
        if mob is not None:
            return mob if mob.alive else None
        if rooms.is_player_id(entity_id):
            sess = self.room.player(entity_id)
            if sess is not None and not sess.combat.dead:
                return sess.combat
        return None

    def nearest_fighter(self, cell, radius, mob=None):
        width = self.room.loc.width
        best, best_d = None, radius
        for f in self.fighters():
            if not f.present(self):
                continue
            d = mobs.hex_distance(cell, f.cell, width)
            if d > best_d:
                continue
            if mob is not None and (holdings.defender_friendly(self, mob, f)
                                    or holdings.warehouse_defender_passive(self, mob, f)):
                continue
            best, best_d = f, d
        return best

    def push_vitals(self, actor):
        """usrUp for anyone: the viewer's own id reads as 0 (rooms.viewer_frame)."""
        self.room.broadcast(("usrUp", dict(id=actor.eid, **actor.vitals())))

    # --- the clock -------------------------------------------------------------------
    def player_entered(self, fighter):
        # The newcomer's figure is built afresh on every screen here
        # (lch;newUser -> Location.addPlayer, a new LocWalker, relation
        # "neutral"), so a mark it carried from an earlier visit is gone.
        for f in self.fighters():
            f.foes.discard(fighter.eid)
            if f is not fighter and f.preparing():
                f.show_prepare(f.interception.until - now(), viewer=fighter.sess)
        if fighter.preparing():
            fighter.show_prepare(fighter.interception.until - now())
        elif fighter.interception is not None:
            fighter.interception.finish()
        if self.timer is None:
            self.ap_last = now()
            self._arm()
        self.acquire_entry_targets(fighter)

    def acquire_entry_targets(self, fighter):
        """Apply native entry quotas after arrival or a finished preparation."""
        manager = getattr(self.room, 'caravans', None)
        ambush = getattr(self.room, "ambush", None) is not None
        patrol = (getattr(getattr(fighter, 'sess', None), 'char_id', None)
                  in getattr(self.room, 'patrol_interceptions', ()))
        # A manual entry or fresh login to the native patrol scene is the
        # same danger as interception. Ordinary generated ambushes keep
        # their whole-pack acquisition rule; caravans have their own quota.
        patrol = patrol or (not ambush and manager is None and any(
            m.type_id == 98 and m.alive for m in self.mobs.values()))
        if (ambush or patrol) and not fighter.dead:
            candidates = [m for m in self.mobs.values()
                          if m.alive and m.stats.can_attack and (not patrol or m.type_id == 98)]
            if patrol:
                candidates = self.nearest_guards(fighter, candidates, 1)
            for mob in candidates:
                if mob.target is None:
                    self.aggro(mob, fighter)
        if manager is not None and not fighter.dead:
            for mob in manager.entry_guards(self, fighter):
                if mob.target is None:
                    self.aggro(mob, fighter)

    def nearest_guards(self, fighter, candidates, count):
        # Include already engaged guards in this quota: a new arrival must not
        # wake further ranks merely because the closest ones are fighting.
        return sorted(candidates, key=lambda m: (
            mobs.hex_distance(m.cell, fighter.cell, self.room.loc.width), m.eid))[:count]

    def _arm(self):
        self.timer = asyncio.get_running_loop().call_later(AI_TICK, self._tick)

    def _tick(self):
        self.timer = None
        try:
            self._step()
        except Exception:
            log.exception("  !!    combat tick in %s failed", self.room.loc.title)
        if self.room.players:
            self._arm()
        else:
            # Nobody left to fight or to tell: the room goes quiet, and the
            # next arrival finds it at peace (lcall;ws reads room.ws).
            self.room.ws = False
            for mob in self.mobs.values():
                if mob.target is not None or mob.spit_target is not None:
                    self.mob_release(mob)
                if mob.aim is not None:
                    mob.aim.cancel()
                    mob.aim = None

    def _step(self):
        # Before the brains, so a boss whose stay is over is gone before it
        # thinks again.
        self.keep_hours()
        t = now()
        fighters = self.fighters()
        for f in fighters:
            Fighter.settle_walk(f, t)
        if self.room.ws:
            ticks = int((t - self.ap_last) / AP_TICK)
            if ticks:
                for f in fighters:
                    f.ap = min(f.ap_max, f.ap + ticks * progression.AP_REGEN)
                for mob in self.mobs.values():
                    gain = ticks * progression.MOB_AP_REGEN
                    if getattr(mob, 'barmaley_phase', False) is True:
                        gain *= 1.15
                    mob.ap = min(mob.ap_max, mob.ap + gain)
                self.ap_last += ticks * AP_TICK
        else:
            self.ap_last = t
        self._defender_cache = {}
        arena = getattr(self.room, 'ny_fight', None)
        try:
            if arena:
                arena.step(self, t)
            for mob in (() if arena else list(self.mobs.values())):
                if mob.target is not None and holdings.defender_friendly(self, mob, mob.target):
                    if mob.aim is not None:
                        mob.aim.cancel()
                        mob.aim = None
                        self.room.broadcast(('actionCancel', dict(id=mob.eid, stop_aim=1)))
                    self.mob_release(mob)
                # Settle quiet time before a returning player can start a fight.
                if bosses.uses_camp_recovery(self.room.loc.id, mob.type_id):
                    self.regen_mob(mob, t)
                mob.think(self, t)
        finally:
            self._defender_cache = None
        self.calm(t)
        for f in fighters:
            if t >= f.regen_at:
                f.regen()
                f.regen_at = t + REGEN_PERIOD
        for mob in self.mobs.values():
            if not arena and not bosses.uses_camp_recovery(self.room.loc.id, mob.type_id):
                self.regen_mob(mob, t)

    def regen_mob(self, mob, t):
        """Camp bosses recover by elapsed quiet minutes, even while a room sleeps."""
        if eden_harvest.is_palm(self.room.loc, mob):
            return
        if holdings.keep_battle_damage(self, mob):
            return
        import camel_spit
        if not mob.alive or mob.target is not None or camel_spit.engaged(self, mob):
            return
        boss = bosses.uses_camp_recovery(self.room.loc.id, mob.type_id)
        if mob.homing and not boss:
            return
        if boss and mob.regen_at <= 0:
            mob.regen_at = t + REGEN_PERIOD
            return
        if t < mob.regen_at:
            return
        if boss:
            periods = 1 + int((t - mob.regen_at) // REGEN_PERIOD)
            gain = BOSS_REGEN_BASE + BOSS_REGEN_PER_LEVEL * max(0, mob.level - 1)
            hp_gain = sp_gain = gain * periods
            mob.regen_at += periods * REGEN_PERIOD
        else:
            hp_gain, sp_gain = mob.level + 1, 1
            mob.regen_at = t + REGEN_PERIOD
        if getattr(mob, 'no_passive_hp_recovery', False):
            hp_gain = 0
        if (hp_gain and mob.hp < mob.hp_max) or mob.sp < mob.sp_max:
            mob.hp = min(mob.hp_max, mob.hp + hp_gain)
            mob.sp = min(mob.sp_max, mob.sp + sp_gain)
            if mob.hp >= mob.hp_max and mob.sp >= mob.sp_max:
                mob.capture_harm = {}
            self.push_vitals(mob)

    def hostilities(self, t):
        """Whether the room is still at war.

        A creature after somebody here, a duel between living players still
        here, or a shot or swing still in the air -- anyone's,
        so that the bar a burst was charged on does not reset under it. That
        is all. The room used to stay at war for leave_combat_timeout after
        anybody's last shot or strike as well, and ws is not a detail the
        client shrugs off: while it is 1, LocationInterface.battleMode greys
        the exit button and toGlobal refuses, so a player who had killed the
        only creature that was after him -- or swung at nothing -- stood in a
        finished fight unable to leave for half a minute, however freely the
        server would have answered a chWorld (Fighter.in_combat).

        A creature after somebody keeps it at war for as long as it keeps
        its target, which is until he leaves or dies (mobs.Mob.think). The
        player is not shut in by that: ws=1 greys the map button, but the
        exit window of a zone cell opens by the exit timer alone.
        """
        import camel_spit
        # Idle guards on either dungeon map do not keep the room at war.
        arena = getattr(self.room, 'ny_fight', None)
        if arena and self.mobs and arena.route not in ('bunker', 'santas'):
            return True
        for mob in self.mobs.values():
            if not mob.alive:
                continue
            engaged = (camel_spit.engaged(self, mob) if getattr(mob, 'caravan_camel', False)
                       else mob.target is not None)
            if engaged or mob.aim is not None:
                return True
        fighters = self.fighters()
        living = {f for f in fighters if not f.dead}
        for f in living:
            if (f.aim is not None or f.strike is not None) and getattr(f, 'hostile_action', True):
                return True
            for other in list(f.duels):
                if other in living:
                    return True
                f.duels.pop(other, None)
        return False

    def calm(self, t=None):
        """Peace, the moment there is nothing left to be at war over. Asked
        on every tick and straight after every death: the kill of the last
        creature that was after anybody must not leave the room at war for
        the rest of a tick either, because lch;ws=0 is what lights the
        client's exit button again (LocationInterface.battleMode) and
        cancels the countdown its faHit/caHit started
        (deleteTimerLeaveLocation)."""
        if self.room.ws and not self.hostilities(now() if t is None else t):
            self.set_ws(False)
        # Reuse the room's existing combat clock and immediate death/peace
        # notifications; no separate polling loop or database reads.
        for fighter in self.fighters():
            presence = getattr(fighter.sess, 'linger', None)
            if presence is not None:
                presence.check()

    def set_ws(self, on):
        """lch;ws to everyone here. The client resets its bar to maxAP on
        either edge (APManager.warState) and only spends AP while ws=1, so
        the server's pools follow the same edges."""
        on = bool(on)
        if self.room.ws == on:
            return
        t = now()
        for f in self.fighters():
            Fighter.settle_walk(f, t)
        self.room.ws = on
        self.room.broadcast(("lch", dict(ws=int(on))))
        self.ap_last = now()
        for f in self.fighters():
            f.ap = f.ap_max
            if not on:
                # Peace cancels the client's exit countdown (battleMode ->
                # deleteTimerLeaveLocation), and the next war does not bring
                # it back: the server's timer goes with it.
                f.last_hit = -1e9
        for mob in self.mobs.values():
            mob.ap = mob.ap_max

    def within_fire(self, shooter, target, max_range):
        """A present intended target in range, independently of cover/scatter.

        The burst still traces obstacles before applying damage. This check
        only decides whether the intended opponent reacts to the shot.
        """
        if target is None or not target.present(self):
            return False
        width = self.room.loc.width
        return weapon_accuracy.within_range(mobs.hex_distance(shooter.cell, target.cell, width), max_range)

    def after_hostile(self, attacker, target):
        """Bookkeeping after any shot or swing: the encounter of two players
        who exchanged it, and a mob that was attacked turns on its attacker.
        Nothing else is remembered: a shot at nobody leaves nobody after
        anyone, and the room returns to peace on its next tick."""
        t = now()
        if target is None:
            return
        if target.is_player:
            if attacker.is_player:
                # Keep both participants at war until death or departure;
                # the hit timer independently opens the edge exits.
                if Fighter.same_clan(attacker, target) or Fighter.allied(attacker, target):
                    return
                self.set_ws(True)
                attacker.engage_player(target, t)
                self.mark_foe(target, attacker)
        elif target.alive and attacker.is_player:
            # Only group bosses use contribution-based targeting.
            arena = getattr(self.room, 'ny_fight', None)
            if arena and arena.route not in ('santas', 'bunker'):
                return
            if arena and arena.route == 'bunker':
                arena.alert(self, target, attacker, t)
                return
            manager = getattr(self.room, 'caravans', None)
            if manager is not None and manager.is_actor(target):
                # A guard or its camel calls only its own persisted group.
                # Stale/foreign caravan figures must not fall through to a
                # standalone retaliation when group validation rejects them.
                manager.provoke_group(self, target, attacker, t)
            elif target.stats.can_attack and target.target is not attacker:
                # Objects never retaliate: an ore heap at war would keep
                # the client's autofire striking a zero-damage object.
                self.aggro(target, attacker, t, retaliation=True)

    def mark_foe(self, fighter, foe):
        """A player was shot at or swung at by another: the one attacked is
        told who by, the frame a mob's aggro sends. lch;enemy is not a mob's
        frame (Location.setEnemy takes any id in the room): the attacker's
        name and minimap mark turn red on the victim's screen
        (DisplayLocScene.enemy, DisplayMM.enemy), as a hostile clan's do
        (CharInfo.checkColor, standing -1). Once per figure: a duel is many
        blows, and the mark stays on the walker until it is built again
        (Fighter.foes). The attacker is marked on the other side the moment
        the victim answers, by the same rule."""
        if foe.eid in fighter.foes:
            return
        fighter.foes.add(foe.eid)
        fighter.sess.send("lch", enemy=foe.eid)

    def aggro(self, mob, fighter, t=None, *, retaliation=False):
        """A mob picks a player: the room goes to war and the player's client
        paints the mob red (lch;enemy -> Location.setEnemy) and remembers it
        for autofire."""
        if (fighter.preparing() or holdings.defender_friendly(self, mob, fighter)
                or (not retaliation and holdings.warehouse_defender_passive(self, mob, fighter))):
            return
        t = now() if t is None else t
        mob.target = fighter
        mob.next_attack = max(mob.next_attack, t + 0.3)
        self.set_ws(True)
        fighter.sess.send("lch", enemy=mob.eid)

    # --- what mobs do -------------------------------------------------------------------
    def mob_walk(self, mob, goal, t):
        """One leg of a walk towards the nearest cell satisfying goal, as
        userMove;id;path to everyone. The shared motion clock exposes its
        current hex; busy_until prevents acting before the leg ends."""
        if not mob.stats.moves or getattr(mob, 'caravan_camel', False):
            return
        loc = self.room.loc
        blocked = movement.get(self.room).occupied(mob)
        # A player's hex now and the one his walk ends on: neither is free
        # to step onto while he is on the way.
        blocked |= {s.pos for s in self.room.players}
        blocked |= {f.cell for f in self.fighters()}
        # Where it is going, for a goal beyond the search's reach: the
        # target's cell while it chases, its spawn on the way home.
        toward = mob.target.cell if mob.target is not None else mob.home
        path = mobs.find_path(loc, mob.cell, goal, blocked, toward=toward)
        if not path or len(path) < 2:
            # Nothing nearer to step to: it waits and looks again, holding
            # on to its target all the same (Mob.think).
            mob.busy_until = t + mobs.STUCK_WAIT
            return
        leg = path[:mobs.LEG + 1]
        self.room.broadcast(("userMove", dict(id=mob.eid, path=leg, step_ms=0)))
        mob.walk = (leg, t)
        mob.cell = leg[-1]
        clock = movement.get(self.room)
        mob._motion = clock
        clock.accept(mob, leg, t)
        npc = self.room.npcs.get(mob.eid)
        if npc is not None:
            self.room.npcs[mob.eid] = npc._replace(cell=leg[-1])
        mob.busy_until = t + mobs.HEX_MS / 1000.0 * (len(leg) - 1) + 0.1

    def mob_release(self, mob):
        """The target has left the room, died or dropped its socket: forget
        it. Not whole again on the spot -- the walk home follows on the next
        ticks; camp bosses regenerate, other mobs heal at home. Healed where it
        let go, a creature whose target was still in reach took him again a
        tick later, whole every time."""
        mob.target = None
        mob.spit_target = None
        mob.spit_next_at = None
        mob.homing = not getattr(mob, 'caravan_camel', False)
        if bosses.uses_camp_recovery(self.room.loc.id, mob.type_id):
            # Time spent fighting must not become banked regeneration.
            mob.regen_at = now() + REGEN_PERIOD

    def mob_recover(self, mob):
        """Scheduled bosses retain damage; ordinary mobs recover at home.

        Warehouse pools and capture credit belong to one daily encounter.
        They reset on its next spawn, never on a participant's departure.
        """
        mob.homing = False
        if (bosses.uses_camp_recovery(self.room.loc.id, mob.type_id)
                or holdings.keep_battle_damage(self, mob)):
            return
        recover_hp = not getattr(mob, 'no_passive_hp_recovery', False)
        if (recover_hp and mob.hp < mob.hp_max) or mob.sp < mob.sp_max:
            if recover_hp:
                mob.hp = mob.hp_max
            mob.sp = mob.sp_max
            if mob.hp >= mob.hp_max:
                mob.capture_harm = {}
            self.push_vitals(mob)

    def mob_attack(self, mob, target, t):
        if holdings.defender_friendly(self, mob, target):
            self.mob_release(mob)
            return
        if mob.stats.ranged and hasattr(mob.stats, 'balanced_modes'):
            distance = mobs.hex_distance(mob.cell, target.cell, self.room.loc.width)
            selected = battle_balance.mob_mode(mob.stats, distance)
            if selected is None or selected[1] > mob.ap:
                return
            weapon, cost, delay = selected
            mob.next_attack = t + delay + mobs.ATTACK_PAUSE
            self.room.broadcast(('faAim', dict(id=mob.eid,
                ang=mobs.direction(mob.cell, target.cell, self.room.loc.width), num_shots=weapon.num_shots)))
            mob.aim = asyncio.get_running_loop().call_later(pace.paced(delay),
                                                          self.mob_burst, mob, target, weapon, cost)
            return
        st = mob.stats
        mob.next_attack = t + st.attack_time + mobs.ATTACK_PAUSE
        loop = asyncio.get_running_loop()
        if st.ranged:
            width = self.room.loc.width
            self.room.broadcast(("faAim", dict(
                id=mob.eid, ang=mobs.direction(mob.cell, target.cell, width),
                num_shots=st.shots)))
            # A creature shoots with its level for Стрельба and the curve's
            # spec (mobs.Stats), through the scatter of the gun in its hand.
            cone = spread_factor(st.level, st.spec) * st.scatter
            weapon = Weapon(num_shots=st.shots, dmin=st.dmg_min, dmax=st.dmg_max,
                            opt_lo=1, opt_hi=st.range, max_range=st.range, piercing=1,
                            cone=cone, crit=st.crit, skill=None, spec=None,
                            hit_cap=battle_balance.MOB_HIT_CAP)
            mob.aim = loop.call_later(pace.paced(st.attack_time),
                                      self.mob_burst, mob, target, weapon)
        elif st.attack_time:
            mob.aim = loop.call_later(pace.paced(st.attack_time), self.mob_strike, mob, target)
        else:
            self.mob_strike(mob, target)

    def mob_burst(self, mob, target, weapon, ap_cost=None):
        mob.aim = None
        if not mob.alive:
            return
        if holdings.defender_friendly(self, mob, target):
            self.room.broadcast(("actionCancel", dict(id=mob.eid, stop_aim=1)))
            return
        others = []
        h, s, hits, killed = self.burst(mob, target, target.cell, weapon,
                                        weapon.num_shots, others)
        mob.ap = max(0, mob.ap - (mob.stats.attack_ap if ap_cost is None else ap_cost))
        if getattr(mob, 'on_burst', None):
            mob.on_burst(self, target, hits and not killed, now())
        self.after_hostile(mob, target)
        if killed:
            self.kill(target, mob)
        for body, _h, _s, dead, _pool in others:
            if dead:
                self.kill(body, mob)

    def mob_strike(self, mob, target):
        mob.aim = None
        if not mob.alive:
            return
        if holdings.defender_friendly(self, mob, target):
            self.room.broadcast(("actionCancel", dict(id=mob.eid, stop_aim=1)))
            return
        st = mob.stats
        killed = False
        if target.present(self) and mobs.adjacent(mob.cell, target.cell, self.room.loc) \
                and roll(st.hit - target.dodge_melee()):
            crit = self.melee_critical(mob, target, st.crit - target.crit_evade_melee())
            dmg = RNG.randint(st.dmg_min, st.dmg_max)
            h, s = self.melee_damage(mob, target, dmg, crit, target.sp_now())
            h, s = final_damage(h, s, critical=crit)
            arena = getattr(self.room, 'ny_fight', None)
            if arena and h + s > arena.ceiling // 4:
                s = min(s, arena.ceiling // 4)
                h = arena.ceiling // 4 - s
            self.room.broadcast(("caHit", dict(id=mob.eid, target=target.eid,
                                               dmg=h, sdmg=s, crit=int(crit))))
            self.hit_landed(mob, target)
            killed = target.apply_damage(h, s)
            self.push_vitals(target)
        else:
            self.room.broadcast(("caMiss", dict(id=mob.eid, hex=target.cell)))
        mob.ap = max(0, mob.ap - st.attack_ap)
        self.after_hostile(mob, target)
        if killed:
            self.kill(target, mob)

    # --- the shot resolver, shared -------------------------------------------------------
    def bodies(self, shooter, target, weapon):
        """cell -> body: whoever else a round of this burst may hit, the
        shooter and the mark left out (the rule over THROUGH_TYPES). One
        body a hex; a creature and a player never share one."""
        out = {}
        if shooter.is_player:
            for mob in self.mobs.values():
                if mob is not target and mob.present(self) and mob.stats.can_attack:
                    out.setdefault(mob.cell, mob)
        if not weapon.at_players:
            return out
        for f in self.fighters():
            if f is shooter or f is target or not f.present(self):
                continue
            if shooter.is_player and (not shooter.pvp_allowed() or f.newbie_ground()
                                      or shooter.allied(f)):
                continue
            out.setdefault(f.cell, f)
        return out

    def burst(self, shooter, target, hexcell, weapon, live, others=None, *, recovery_ms=0):
        """num_shots pairs of faShot around what each bullet did, then usrUp
        of everyone hit. live is how many chambers held a round; the rest
        click (a miss). Returns (hp damage, sp damage, hits, killed) of the
        target; every other body a round hit (a stray, a cover, the one
        behind) goes into others as (body, hp, sp, killed, hp before).

        The client shows the damage of one body a burst: endOfShot reads
        what faHit piled on the last body hit (Location.as endOfShot,
        LocWalker.damageWalker) and clears that one only. So the pairs that
        hit the mark go last, and every other body's faHit carries no
        damage -- what was piled on it would have been shown with its next
        burst. Its health is in its usrUp all the same."""
        loc = self.room.loc
        width = loc.width
        if target is not None and not target.present(self):
            hexcell = target.cell
            target = None
        aim = target.cell if target is not None else hexcell
        if aim is None or not (0 <= aim < width * loc.height):
            aim = shooter.cell
        try:
            pairs, struck = self.resolve(shooter, target, aim, weapon, live)
        except Exception:
            # faAim has told every client here how many pairs this burst is
            # (Location.faAim, currNumOfShot), and only their last faShot
            # lowers the gun, closes the aim bar and lets the autofire go
            # again (AutoCommandManager.fireShotHandler). A fault in working
            # out where the rounds went -- the zero-length line of
            # 2026-10-09 was one -- sent none of them: the figure stood with
            # its gun raised and the autofire stopped, shot after shot. It
            # goes to the error log whole, and the burst goes out as the
            # miss it has become, every pair of it, and is paid for as one
            # (Fighter.fire_now): rounds, action points and the c_ap after.
            log.exception("  !!    a burst of %s at hex %d of %s failed: its %d round(s)"
                          " go out as misses", shooter.eid, aim, loc.title,
                          weapon.num_shots)
            tx, ty = mobs.real(aim, width)
            pairs = [(("faMiss", miss_at(tx, ty)), []) for _ in range(weapon.num_shots)]
            struck = {}
        # The body the client is shown the damage of: the mark if it was
        # hit, else whoever took the most.
        shown = target if target in struck else max(
            struck, key=lambda b: struck[b][0] + struck[b][1], default=None)
        pairs.sort(key=lambda pair: any(f[0] is shown for f in pair[1]))
        messages = []
        for pair_index, (end, fates) in enumerate(pairs):
            start = dict(id=shooter.eid, status=1)
            if pair_index == 0:
                # A viewer can enter after faAim. Repeat the actual pair count
                # once so reports also start cleanly after a cancelled aim.
                start['num_shots'] = len(pairs)
                # Arm the input guard before native faShot releases its ack latch.
                start['recovery_ms'] = recovery_ms
            messages.append(("faShot", start))
            if end is not None:
                messages.append(end)
            for body, h, s, crit in sorted(fates, key=lambda f: f[0] is shown):
                mine = body is shown
                fields = dict(target=body.eid, dmg=h if mine else 0,
                              sdmg=s if mine else 0, crit=int(crit))
                if shooter.is_player and body.is_player and Fighter.same_clan(shooter, body):
                    fields['no_war'] = 1
                messages.append(("faHit", fields))
            fields = dict(id=shooter.eid, status=0)
            if pair_index == len(pairs) - 1:
                fields['recovery_ms'] = recovery_ms
            messages.append(("faShot", fields))
        rooms.broadcast_shots(self.room, messages)
        # The pairs are out. What follows is the server's own account, and
        # its caller settles the shot by it: pays the rounds and the action
        # points, turns or kills whoever was hit. So each body's outcome is
        # written down the moment its damage is applied, before the frames
        # that tell of it, and a fault on the way ends the loop without
        # taking the account with it: raised out of here, it left the shot
        # unpaid and a body brought to 0 alive.
        result = (0, 0, 0, False)
        try:
            for body, (h, s, hits, _sp) in struck.items():
                pool = 0 if body.is_player else body.hp
                eden_harvest.before_native_damage(self, body)
                killed = RoomCombat.apply_damage(self, shooter, body, h, s)
                if body is target:
                    result = (h, s, hits, killed)
                elif others is not None:
                    others.append((body, h, s, killed, pool))
                self.hit_landed(shooter, body, h, s)
                self.push_vitals(body)
        except Exception:
            log.exception("  !!    applying the burst of %s at hex %d of %s failed after"
                          " its pairs went out", shooter.eid, aim, loc.title)
        return result

    def resolve(self, shooter, target, aim, weapon, live):
        previous = getattr(self, '_ranged_defences', None)
        self._ranged_defences = {}
        try:
            return self._resolve(shooter, target, aim, weapon, live)
        finally:
            # Damage/wear is applied by burst afterwards. Re-entrant policies
            # restore their caller; exceptions cannot retain players or gear.
            self._ranged_defences = previous

    def _resolve(self, shooter, target, aim, weapon, live):
        """Where each round of a burst went, nothing sent and nothing
        applied yet: (pairs, struck). A pair is (the faMiss or faWall it
        ends in, or None, and its fates: (body, hp, sp, crit) for each body
        it hit, nearest first); struck is body -> [hp, sp, hits, sp left]
        over the whole burst. target is the mark, present, or None for the
        ground at aim."""
        loc = self.room.loc
        width = loc.width
        origin = shooter.cell
        dist = mobs.hex_distance(origin, aim, width)
        # The line to the mark is the bullets' line only as far as the gun
        # reaches: past max_range they come down (stray), and a wall beyond
        # that is nothing to them. stray finds one within reach on each
        # bullet's own line; asking the whole line drew the rounds flying 30
        # hexes into a rock the gun could never reach.
        # Reuse the obstacle view for every pellet in this burst.
        ground = _Sights(loc) if getattr(loc, 'shoot_over', None) or getattr(loc, 'bushes', None) else loc
        wall = shot_wall(ground, shooter.cell, aim) if weapon_accuracy.within_range(dist, weapon.max_range) else None
        geometry = _flight_geometry(loc, origin, aim, weapon.max_range)
        tx, ty = geometry.tx, geometry.ty
        reach = target is not None and wall is None and weapon_accuracy.within_range(dist, weapon.max_range)
        bodies = self.bodies(shooter, target, weapon) if live and wall is None else {}
        covers = bodies_between(loc, shooter.cell, aim, bodies) if reach else []
        window = cover_window(len(covers))
        depth = 2 if weapon.through else 1
        struck = {}                 # body -> [hp, sp, hits, sp left]
        machinegun_limits = {}      # one impact-vitals snapshot per body/pull
        friendly_defenders = {}     # live clan rights once per pull
        body_width = TARGET_SIZE if weapon.hit_cap < 1 else None
        pairs = []
        scatter_cone, scatter_dist = weapon.cone, dist
        curved = weapon.accuracy_curve is not None
        # These contexts belong only to this final prepared weapon and aim.
        # No damage/critical result or mutable stamina is cached with them.
        ray = None
        body_probabilities = {}     # (origin, body cell) -> distance/probability
        if curved:
            # The inverse distance curve produces an aim-independent ray.
            # Free aim before/beyond a body cannot erase its distance penalty.
            scatter_dist = dist if dist > 0 else 1.0
            body_width = TARGET_SIZE
            ray = weapon_accuracy.prepare_ray(weapon.accuracy_curve, scatter_dist,
                weapon.max_range, weapon.hit_cap, TARGET_SIZE, weapon.accuracy_floor)
        elif weapon.hit_cap < 1:
            # One native scatter draw, widened only where it would otherwise
            # exceed the cap. At zero distance a virtual metre samples the
            # same width; range, walls and flight still use the real distance.
            scatter_dist = dist if dist > 0 else 1.0
            scatter_cone = max(weapon.cone * dist, TARGET_SIZE / weapon.hit_cap) / scatter_dist
        # Keep the native angular spread for flight. The cap's virtual width
        # decides accuracy, not the ray's angle: otherwise aiming at nearby
        # ground widens the ray and unfairly penalizes bodies farther away.
        flight_scale = (weapon.cone * dist / (scatter_cone * scatter_dist)
                        if weapon.hit_cap < 1 and not curved else 1)
        for k in range(weapon.num_shots):
            if curved:
                sample = bullet_offset(1.0, 1.0)
                quantile = abs(sample) * 2
                offset = ray.offset(sample)
            else:
                offset = bullet_offset(scatter_cone, scatter_dist)
                quantile = 0
            flight_offset = offset * flight_scale
            bush_hits = []
            if k >= live:
                # An empty chamber: the pair was counted from faAim already.
                pairs.append((("faMiss", miss_at(tx, ty)), []))
                continue
            if wall is not None:
                pairs.append((("faWall", dict(hex=wall)), []))
                continue
            if reach and on_target(offset, window):
                behind, _end = flight(loc, shooter.cell, aim, flight_offset,
                                      weapon.max_range, bodies, past=dist, bush_hits=bush_hits, ground=ground,
                                      body_width=body_width, geometry=geometry)
                chain = [target] + [b for b in behind if b not in covers]
            elif reach and on_target(offset):
                # It would have hit, and the cover took it; through the
                # cover it goes on along the line to the mark.
                chain = covers + [target]
                _end = None
                if getattr(loc, 'bushes', None):
                    flight(loc, shooter.cell, aim, flight_offset, weapon.max_range,
                           bush_hits=bush_hits, ground=ground, geometry=geometry)
            else:
                # Aimed at the ground, at a mark the gun does not reach, or
                # past the mark: on to where it lands, max_range at the
                # most, and into the first body on the way. Not into a
                # cover: what it had to give the cover is the window above.
                passed, _end = flight(loc, shooter.cell, aim, flight_offset,
                                      weapon.max_range, bodies, bush_hits=bush_hits, ground=ground,
                                      body_width=body_width, geometry=geometry)
                chain = [b for b in passed if b not in covers]
            # The same scatter sample caps every collision, including free aim
            # and stray rounds. A nearer body must not recover the miss tail
            # merely because its hex is wider than the intended target.
            if not curved and weapon.hit_cap < 1 and abs(offset) > scatter_cone * scatter_dist * weapon.hit_cap / 2:
                chain = []
            chain = chain[:depth]
            if not chain:
                pairs.append((_end, []))
                continue
            fates = []
            for n, body in enumerate(chain):
                # A captured clan's own guard still stops its bullet, but takes
                # no harm, including free aim and a penetrating round.
                if holdings.defender_friendly(self, body, shooter, cache=friendly_defenders):
                    break
                if boss_switch.damage_denied(shooter, self.room, body):
                    break
                # Reuse the one native scatter quantile; only player attacks
                # receive this coefficient. Geometry, NPC attacks and crit rolls
                # retain their original prepared weapon and independent state.
                # Fighter.cell can settle a timed walk even without an await.
                # Reuse values only for the same actual source/target cells.
                cell_pair = shooter.cell, body.cell
                if cell_pair not in body_probabilities:
                    d = mobs.hex_distance(cell_pair[0], cell_pair[1], width)
                    if curved:
                        probability = player_hit_probability if shooter.is_player else weapon_hit_probability
                        hit_probability = probability(weapon, d)
                    else:
                        hit_probability = 1
                    body_probabilities[cell_pair] = d, hit_probability
                d, hit_probability = body_probabilities[cell_pair]
                if curved and quantile > hit_probability:
                    continue
                rec = struck.setdefault(body, [0, 0, 0, body.sp_now()])
                optimal = weapon_accuracy.in_optimal(d, weapon.opt_lo, weapon.opt_hi)
                crit = self.ranged_critical(shooter, body, weapon, optimal)
                lo, hi = weapon.dmin, weapon.dmax
                slo, shi = weapon.sdmin, weapon.sdmax
                if optimal:
                    lo = (hi - lo) // 2 + lo
                    slo = (shi - slo) // 2 + slo
                dmg = RNG.randint(lo, max(lo, hi))
                st_dmg = RNG.randint(slo, max(slo, shi)) if shi > 0 else 0
                if curved:
                    factor = weapon_accuracy.damage_scale(weapon.opt_hi, weapon.max_range, d)
                    dmg = max(1, math.floor(dmg * factor)) if dmg > 0 else 0
                    st_dmg = math.floor(st_dmg * factor)
                if n:
                    dmg = max(1, int(dmg * THROUGH_SHARE)) if dmg > 0 else 0
                    st_dmg = max(1, int(st_dmg * THROUGH_SHARE)) if st_dmg > 0 else 0
                # Foliage absorbs damage once per bullet, not once per hex.
                # A bush beyond this body cannot protect it from the shot.
                if bush_hits and bush_hits[0] <= ray_body_distance(
                        loc, shooter.cell, aim, flight_offset, body.cell, geometry=geometry):
                    dmg = max(1, dmg * BUSH_DAMAGE_NUMERATOR // BUSH_DAMAGE_DENOMINATOR) if dmg > 0 else 0
                    st_dmg = max(1, st_dmg * BUSH_DAMAGE_NUMERATOR // BUSH_DAMAGE_DENOMINATOR) if st_dmg > 0 else 0
                h, s = self.bullet_damage(shooter, body, weapon, dmg, st_dmg, crit, rec[3])
                pvp_ranged = shooter.is_player and body.is_player
                h, s = ammunition_damage(weapon, h, s, rec[3], overflow_to_health=not crit,
                                         pvp_ranged=pvp_ranged)
                if body not in machinegun_limits:
                    machinegun_limits[body] = machinegun_burst_limit(shooter, body, weapon)
                limit = machinegun_limits[body]
                h, s = final_damage(h, s, critical=crit,
                                    hp_limit=None if limit is None else limit - rec[0],
                                    pvp_ranged=pvp_ranged)
                rec[0] += h
                rec[1] += s
                rec[2] += 1
                rec[3] -= s
                fates.append((body, h, s, crit))
            pairs.append((None, fates))
        return pairs, struck

    def apply_damage(self, attacker, target, hp_damage, sp_damage):
        # Record actual loss immediately, before equipment writes or client
        # notifications can fail. The XP ledger is not the switch-lock gate.
        tracked = boss_switch.tracks_damage(attacker, self.room, target)
        if tracked and boss_switch.damage_denied(attacker, self.room, target):
            return False
        before = (target.hp, target.sp_now()) if tracked else None
        arena = getattr(self.room, 'ny_fight', None)
        if arena and target is arena.mob and attacker.is_player:
            import ny27_bunker
            amount = min(target.hp, max(0, hp_damage)) + min(target.sp, max(0, sp_damage))
            if self.room.loc.id in ny27_bunker.BUNKER_IDS:
                ny27_bunker.record_contribution(arena, attacker, amount, now())
            else:
                arena.record(attacker, amount, now())
        killed = target.apply_damage(hp_damage, sp_damage)
        if before is not None:
            dealt = max(0, before[0] - target.hp) + max(0, before[1] - target.sp_now())
            boss_switch.damaged(attacker, target, dealt)
        if not killed and getattr(target, 'barmaley_phase', None) is False:
            import ny27_bunker
            ny27_bunker.enter_barmaley_phase(self, target)
        return killed

    def hit_landed(self, attacker, target, hp_damage=0, sp_damage=0):
        """A faHit or a caHit has just gone out: the exit timer restarts for
        each player at either end of it, as the client's countdown does
        (Location.faHit/caHit -> startExitTimer)."""
        if target is not None and not target.is_player and (hp_damage > 0 or sp_damage > 0):
            manager = getattr(self.room, 'caravans', None)
            if manager is not None:
                manager.damage_landed(self, target)
        if (attacker is not None and target is not None and attacker.is_player
                and not target.is_player and (hp_damage > 0 or sp_damage > 0)):
            import camel_spit
            camel_spit.provoke(self, target, attacker)
        if attacker is not None and target is not None and attacker.is_player and target.is_player:
            if Fighter.same_clan(attacker, target) or Fighter.allied(attacker, target):
                return
            # A stray round from clan target practice can still start real PvP.
            self.set_ws(True)
        t = now()
        for side in (attacker, target):
            if side is not None and side.is_player:
                side.hit_exchanged(t)

    # --- death, corpse, bag, respawn ----------------------------------------------------
    def retire_event_mob(self, mob):
        # Remove it from combat now. Only its witnesses keep the falling figure.
        show_mob_death(self.room, mob)
        asyncio.get_running_loop().call_later(
            pace.paced(CORPSE_DELAY), fade_mob, self.room, mob.eid, tuple(self.room.players))

    def kill(self, victim, killer, *, blueprint_killer_level=None, killing_weapon_type=None):
        if eden_harvest.native_kill(self, victim, killer):
            return
        if victim.is_player:
            if victim.dead:
                return
            victim.die(killer)
            if getattr(self.room, 'ny_fight', None):
                import ny27_bunker
                import ny27_mansion
                if isinstance(self.room.ny_fight, ny27_mansion.Mansion):
                    ny27_mansion.reset_attempt(self.store, victim.sess)
                    victim.sess.cmd_q_di({'q_id': self.room.ny_fight.qid})
                    victim.sess.answer('Подарки потеряны. Вернись к люку в жилом квартале Абри и войди снова.')
                ny27_bunker.note_death(self, victim.sess)
                ny27_bunker.finish_if_defeated(self)
            if killer is not None and killer.is_player and killer is not victim:
                killer.pvp_kill(victim)
            if getattr(victim.sess, "linger", None) is not None:
                victim.sess.expire_linger()
            # die() has let go every creature that was after the dead.
            self.calm()
            return
        mob = victim
        if not mob.alive:
            return
        arena = getattr(self.room, 'ny_fight', None)
        if arena:
            # A rejected or repeated arena victory must never roll a key.
            if not arena.victory(self, mob) or killer is None or not killer.is_player:
                return
            import ny27_quests
            sess = killer.sess
            if (not ny27_quests.YagaWindow.slot(None) or sess.char_id not in arena.levels
                    or getattr(sess, 'training_ground', None) is not None
                    or getattr(sess, 'training_effects', None) is not None):
                return
            level = arena.levels[sess.char_id] if blueprint_killer_level is None else blueprint_killer_level
            if mob.level < level - 2:
                return
            try:
                ny27_quests.drop_collection(self, sess, mob.cell, seasonal=True, keys_only=True)
            except Exception:
                log.exception("Seasonal quest collection failed for mob %s", mob.eid)
            return
        # Player attacks pass their level before any XP from this attack,
        # including collateral hits. The corpse materializes its loot later.
        mob.blueprint_killer_level = (
            (killer.level if blueprint_killer_level is None else blueprint_killer_level)
            if killer is not None and killer.is_player else None)
        # Save the lethal shot's type, not whichever gun is held when the
        # corpse fades. Melee kills intentionally keep a random A-OT calibre.
        mob.box_player_kill = bool(killer is not None and killer.is_player)
        mob.box_weapon_type = killing_weapon_type if mob.box_player_kill else None
        show_mob_death(self.room, mob)
        # Arm cleanup before any database callback. Quest counters are
        # secondary and must never prevent loot, capture or corpse cleanup.
        # Keep the original killer until quest-loot preparation succeeds.
        mob._loot_quest_killer = killer
        mob._loot_factors_ready = False
        witnesses = list(self.room.players)
        ticket = mob._death_ticket = object()
        mob._corpse_done = False
        mob._corpse_retry_delay = 1.0
        mob._corpse_timer = asyncio.get_running_loop().call_later(
            pace.paced(CORPSE_DELAY), self.corpse_gone, mob, witnesses, ticket)
        try:
            import event_access
            event_access.protect_rewards(self, mob, LOOT_LIFETIME + CORPSE_DELAY)
        except Exception:
            log.exception('Event reward protection could not be stored for mob %s', mob.eid)
        if killer is not None and killer.is_player:
            try:
                production.mined_by(killer, mob)
            except Exception:
                log.exception("Mining accounting failed for mob %s", mob.eid)
            try:
                # Personal last hit, using the level before kill XP. The corpse
                # and its loot multipliers are resolved independently below.
                if (new_year.enabled('quests') and mob.stats.role == 'mob'
                        and mob.level >= mob.blueprint_killer_level - 2
                        and getattr(killer.sess, 'training_ground', None) is None
                        and getattr(killer.sess, 'training_effects', None) is None):
                    killer.count_kill(mob.type_id, mandarin=True)
                    import ny27_quests
                    ny27_quests.drop_collection(self, killer.sess, mob.cell,
                                                seasonal=getattr(mob, 'camp_santa', None) is not None)
                else:
                    killer.count_kill(mob.type_id)
            except Exception:
                # Do not retry counters blindly: their commit may have
                # succeeded even if its acknowledgement was lost.
                log.exception("Quest kill accounting failed for mob %s", mob.eid)
        loot_ready = False
        try:
            RoomCombat.materialize_loot(self, mob)
            loot_ready = True
        except Exception:
            log.exception("Loot for dead mob %s in %s awaits corpse retry",
                          mob.eid, self.room.loc.title)
        # A warehouse's boss (holdings.py): who brought it down and for which
        # clan, as they stand now. A failed settlement keeps its snapshot
        # for corpse cleanup to retry; an unreadable snapshot never blocks death.
        mob.capture = None
        try:
            if mob.slot is not None and holdings.guard_site(self.room.loc.id, mob.type_id) is not None:
                # Reuse the site's boss checkpoint before the corpse timer:
                # a reconnect or restart must not resurrect cleared guards.
                with storage.atomic(self.store.db):
                    self.store.boss_killed(self.boss_spot(mob), mob.slot)
                    if holdings.soldier_respawns(self.store, self.room.loc.id, mob.type_id):
                        deadline = bosses.clock() + holdings.BASE_SOLDIER_RESPAWN
                        self.store.boss_killed(self.boss_spot(mob) + ':respawn', deadline)
                        mob.base_respawn_at = deadline
            mob.capture = holdings.snapshot(self, mob, killer)
            base = holdings.base_for(self.room.loc.id, mob.type_id)
            if mob.capture is not None:
                holdings.settle(self, mob)
            elif base is not None:
                holdings.base_capture_unavailable(self, base)
        except Exception:
            log.exception("  !!    mob %d (%s) killed in %s: capture not recorded",
                          mob.eid, mob.stats.name, self.room.loc.title)
        try:
            if loot_ready:
                self.settle_xp(mob)
            # Flush held rewards before the client closes its battle report.
            if killer is not None and killer.is_player:
                killer.release_stats()
        finally:
            # A reward failure must not skip removal or the peace notification.
            if loot_ready:
                try:
                    holdings.checkpoint_pending_death(self, mob)
                except Exception:
                    log.exception('Pending warehouse death checkpoint failed for mob %s', mob.eid)
            self.room.npcs.pop(mob.eid, None)
            log.info("  ..    mob %d (%s) killed by %s", mob.eid, mob.stats.name,
                     "nobody" if killer is None else killer.eid)
            self.calm()

    def _loot_contributor_level(self, mob, killer):
        """Strongest level at a hit or among current contributors.

        The damage ledger includes departed fighters. A low-level last hit
        cannot turn a senior player's kill into a difficult-mob bonus.
        """
        # Persistent contributors need no live Session. Combatants without
        # a character ID retain object keys; hit-time levels stay on the mob.
        fighters = [f for f, row in mob.xp_ledger.items()
                    if row[0] > 0 and getattr(f, 'is_player', False)]
        if self is not None:
            fighters += [s.combat for s in self.room.players
                         if mob.xp_ledger.get(getattr(s, 'char_id', None), [0])[0] > 0]
        recorded = any(row[0] > 0 and isinstance(key, int)
                       for key, row in mob.xp_ledger.items())
        if killer is not None and killer.is_player and killer not in fighters:
            fighters.append(killer)
        if mob.stats.role == 'object' or not (recorded or fighters):
            return None
        return max([getattr(mob, 'loot_level', 0)] + [f.level for f in fighters])

    def loot_multiplier(self, mob, killer, *, include_scanner=True, contributor_level=None):
        """Compute a drop factor without modifying the hit-time level."""
        level = contributor_level
        if level is None:
            level = RoomCombat._loot_contributor_level(self, mob, killer)
        if level is None:
            return 1
        gap = mob.stats.level - level
        if mob.stats.role == 'boss' and not include_scanner:
            # Boss ingots are guaranteed by their table, never by a bonus.
            return 1
        reward = mobs.loot_level_factor(gap)
        if reward <= 0:
            return 0
        scanner = (effects.multiplier(killer.sess, 'mob_drop')
                   if include_scanner and killer is not None and killer.is_player else 1)
        return reward * scanner

    def settle_xp(self, mob):
        """One death's reward by actual damage, including regenerated pools.

        Keep absent contributors in the denominator, without gifting their
        share to the finisher. A returning character receives its old and new
        contributions on the current live Fighter only; a closed Character
        copy must never be paid or later saved over the returning one.
        """
        ledger, mob.xp_ledger = mob.xp_ledger, {}
        total = sum(row[0] for row in ledger.values())
        if total <= 0:
            return
        present = [sess for sess in self.room.players if not getattr(sess, "closed", False)]
        by_char = {sess.char_id: sess.combat for sess in present
                   if getattr(sess, "char_id", None) is not None
                   and getattr(sess, "combat", None) is not None}
        payments = {}
        for contributor, row in ledger.items():
            if len(row) < 6:
                continue
            owner = row[5]
            recipient = by_char.get(owner) if owner is not None else None
            sess = getattr(contributor, "sess", None)
            if (recipient is None and sess in present
                    and getattr(sess, "char_id", None) == owner):
                recipient = contributor
            if recipient is None:
                continue
            for key, (harm, weighted) in row[4].items():
                if weighted <= 0:
                    continue
                due = payments.setdefault(recipient, {})
                bucket = due.setdefault(key, [0.0, 0.0])
                bucket[0] += harm
                bucket[1] += weighted
        for fighter, buckets in payments.items():
            for (skill, spec), (harm, weighted) in buckets.items():
                fighter.credit_xp(skill, spec, harm / total, mob, reward=weighted / total)
            ch = fighter.character()
            if ch.char_id is not None:
                ch.save(fighter.store)

    def quest_wants(self, mob, killer):
        """The things a quest still asks of those who brought the mob down
        -- everybody here who harmed it (its xp ledger; QUEST_LOOT_FOR_ALL_
        WHO_HARMED) and whoever struck the last blow -- for which it has a
        quest row of loot (mobs.
        QUEST_TIER): the courier's letter is in his bag for a player sent to
        intercept him, and for nobody else. Everybody's wants together, since
        the bag lies on the ground for whoever picks it up; each against his
        own bag (quests.wanted_things), so once one has enough it stops.
        Empty for a creature with no quest rows, and nothing is asked then."""
        if (not mobs.quest_table(mob.type_id)
                and not any(t == 6942 for t, _chance, _valuable in mobs.loot_table(mob.type_id))):
            return frozenset()
        fighters = []
        if QUEST_LOOT_FOR_ALL_WHO_HARMED:
            owners = {row[5] for row in mob.xp_ledger.values()
                      if len(row) >= 6 and row[5] is not None}
            fighters = [s.combat for s in self.room.players
                        if getattr(s, 'char_id', None) in owners]
            fighters += [f for f in mob.xp_ledger
                         if getattr(f, "sess", None) in self.room.players]
        if killer is not None and killer.is_player and killer not in fighters:
            fighters.append(killer)
        import natty_pages
        # Only a grey source of this page needs the all-storage recovery
        # check. Ordinary passive drops ignore the quest wish list.
        recovery_pages = (natty_pages.SOURCES.get(mob.type_id, ((), 0))[0]
                          if getattr(mob, "loot_multiplier", 1) <= 0 else ())
        out = set()
        for f in fighters:
            sess = f.sess
            if sess.char_id:
                out |= quests.wanted_things(self.store, sess.char_id,
                                            sess.inv.bag_pieces(),
                                            natty_recovery_pages=recovery_pages)
        return frozenset(out)

    def materialize_loot(self, mob):
        """Commit once; retry publication separately without re-rolling loot."""
        frozen = getattr(mob, '_warehouse_loot', None)
        if frozen is not None:
            mob.quest_wants = frozenset(frozen['quest_wants'])
            for key in holdings.WAREHOUSE_LOOT_FIELDS:
                setattr(mob, key, frozen[key])
            if hasattr(mob, '_loot_quest_killer'):
                del mob._loot_quest_killer
        if hasattr(mob, '_loot_quest_killer'):
            killer = mob._loot_quest_killer
            if getattr(mob, 'camp_santa', None) is not None:
                import ny27_camps
                mob.toy_owner = ny27_camps.toy_owner(mob, killer)
            if not mob._loot_factors_ready:
                # Freeze one level for both factors, cargo and corpse retries.
                level = RoomCombat._loot_contributor_level(self, mob, killer)
                mob.loot_multiplier = RoomCombat.loot_multiplier(
                    self, mob, killer, contributor_level=level)
                mob.gold_loot_multiplier = RoomCombat.loot_multiplier(
                    self, mob, killer, include_scanner=False, contributor_level=level)
                mob.scanner_multiplier = (effects.multiplier(killer.sess, 'mob_drop')
                                          if killer is not None and killer.is_player else 1)
                if level is not None:
                    mob.loot_level = level
                mob._loot_factors_ready = True
            # A failed wish-list read is retried before creating any loot;
            # never replace a failed query with an empty quest reward list.
            mob.quest_wants = self.quest_wants(mob, killer)
            del mob._loot_quest_killer
        warehouse = holdings.prepare_warehouse_loot(self, mob)
        manager = getattr(self.room, 'caravans', None)
        if getattr(mob, '_loot_guard_commit_uncertain', False):
            if transmutation.checkpoint_committed(self, mob):
                mob._loot_materialized = True
                mob._loot_publish_pending = True
            # A failed read leaves the uncertainty intact for the corpse retry.
            # No own marker means rollback or another actor: keep the normal CAS.
            mob._loot_guard_commit_uncertain = False
        if getattr(mob, '_loot_materialized', False):
            if not getattr(mob, '_loot_publish_pending', False):
                return
            loot = None
        elif getattr(mob, '_loot_commit_uncertain', False):
            # Ordinary mobs have no durable life checkpoint. Recover only what
            # actually reached the ground; never create a second random reward.
            self.recover_ground(mob.cell)
            mob._loot_materialized = True
            mob._loot_commit_uncertain = False
            return
        else:
            eligible = False
            try:
                with storage.atomic(self.store.db):
                    eligible = (manager is None or manager.checkpoint(self, mob))
                    eligible = eligible and transmutation.checkpoint(self, mob)
                    if eligible and getattr(mob, 'camp_santa', None) is not None:
                        import ny27_camps
                        eligible = ny27_camps.settle_kill(self, mob, time.time())
                    if warehouse is not None and eligible:
                        warehouse_state = holdings.warehouse_loot_state(self, mob)
                        eligible = not (warehouse_state is not None
                                        and warehouse_state.get('loot', {}).get('paid'))
                    if eligible:
                        import event_access
                        event_access.protect_rewards(self, mob, LOOT_LIFETIME + CORPSE_DELAY)
                    loot = self.drop_loot(mob) if eligible else []
                    until = {r['uniq']: time.time() + LOOT_LIFETIME for r in loot}
                    if loot and getattr(mob, 'camp_santa', None) is not None:
                        ny27_camps.lay_loot(self, mob, loot, until)
                    elif loot:
                        self.store.lay_down(until, self.place, mob.cell)
                    if eligible and getattr(mob, 'camp_santa', None) is not None:
                        import ny27_mansion
                        page = ny27_mansion.page_drop(self, mob, mob.toy_owner)
                        if page:
                            loot.append(page[0])
                            until.update(page[1])
                    if warehouse is not None and eligible:
                        holdings.checkpoint_warehouse_loot(self, mob, warehouse_state)
            except storage.CommitError:
                durable = (manager is not None and manager.is_actor(mob)
                           or transmutation.is_guard(self.room, mob) or warehouse is not None
                           or getattr(mob, 'camp_santa', None) is not None)
                if eligible and transmutation.is_guard(self.room, mob):
                    mob._loot_guard_commit_uncertain = True
                if not durable:
                    mob._loot_commit_uncertain = True
                raise
            if warehouse is not None:
                warehouse['paid'] = True
            mob._loot_materialized = True
            mob._loot_publish_pending = True
            if not eligible and transmutation.is_guard(self.room, mob):
                # Another actor already paid this character's daily death.
                mob.xp_ledger = {}
            if not eligible:
                loot = None
        if manager is not None:
            manager.after_checkpoint(self)
        if loot is None:
            self.recover_ground(mob.cell)
        else:
            self.add_to_bag(mob.cell, loot, until)
        mob._loot_publish_pending = False

    def recover_ground(self, cell):
        """Publish committed, still-unclaimed loot at this exact room and cell."""
        loc, gx, gy = self.place
        where = ['i.char_id=0', 'g.loc=?', 'g.cell=?', 'g.expires_at>?']
        args = [loc, cell, time.time()]
        for column, value in (('gx', gx), ('gy', gy)):
            if value is None:
                where.append('g.%s IS NULL' % column)
            else:
                where.append('g.%s=?' % column)
                args.append(value)
        rows = [dict(r) for r in self.store.db.execute(
            'SELECT i.*,g.expires_at,g.dropped_by '
            'FROM ground g JOIN items i ON i.uniq=g.uniq '
            'WHERE ' + ' AND '.join(where), args)]
        if rows:
            self.add_to_bag(cell, rows, {r['uniq']: r['expires_at'] for r in rows})

    def corpse_gone(self, mob, witnesses, ticket=None):
        """The figure fades (only for those who saw it: a lostUser about an
        id the client never met logs an event with no name), the bag drops
        where it fell, and the respawn clock starts -- for a boss, the clock
        on the wall: it is back at its next hour and not before
        (keep_hours)."""
        if (mob.alive or self.mobs.get(mob.eid) is not mob
                or getattr(mob, '_corpse_done', False)
                or ticket is not None and ticket is not getattr(mob, '_death_ticket', None)):
            return
        handle = getattr(mob, '_corpse_timer', None)
        if handle is not None:
            handle.cancel()
        mob._corpse_timer = None
        try:
            RoomCombat.materialize_loot(self, mob)
            if getattr(mob, 'capture', None) is not None:
                holdings.checkpoint_pending_death(self, mob)
                holdings.settle(self, mob)
        except Exception:
            delay = getattr(mob, '_corpse_retry_delay', 1.0)
            mob._corpse_retry_delay = min(30.0, delay * 2)
            mob._corpse_timer = asyncio.get_running_loop().call_later(
                delay, self.corpse_gone, mob, witnesses, ticket)
            log.exception("Death settlement retry for mob %s in %s in %.1f seconds",
                          mob.eid, self.room.loc.title, delay)
            return
        try:
            # settle_xp consumes its ledger before crediting; the normal
            # kill has already emptied it. Never replay kill/capture here.
            self.settle_xp(mob)
        except Exception:
            log.exception("XP settlement for mob %s in %s failed",
                          mob.eid, self.room.loc.title)
        self.room.npcs.pop(mob.eid, None)
        mob._corpse_done = True
        fade_mob(self.room, mob.eid, witnesses)
        if getattr(mob, 'camp_santa', None) is not None:
            import ny27_camps
            mob.away = True
            ny27_camps.restore(self, mob, killed=True)
        elif transmutation.is_guard(self.room, mob):
            # This character's native pack has no timer-based respawn.
            mob.away = True
        elif bosses.keeps_hours(mob.type_id, self.room.loc.id):
            mob.away = True
            self.boss_killed(mob)
        elif mob in self.escorts and self.bosses:
            # The boss's escort: back with the boss's next arrival
            # (keep_hours, escort_back), not on the respawn timer -- or now,
            # if the boss arrived while this corpse was still fading.
            if mob.recalled:
                mob.recalled = False
                self.respawn(mob)
            else:
                mob.away = True
        elif (getattr(self.room, 'caravans', None) is not None
              and self.room.caravans.is_actor(mob)):
            mob.away = True
        elif getattr(self.room, "ambush", None) is not None:
            # A pack met on the map (encounters.py) is met once: nothing of
            # it comes back.
            mob.away = True
        else:
            delay = OBJECT_RESPAWN_DELAY if mob.stats.role == "object" else RESPAWN_DELAY
            asyncio.get_running_loop().call_later(delay, self.respawn, mob)

    def add_to_bag(self, cell, rows, until=None, *, dropped_by=None,
                   drop_owner=None, drop_reason=None, retry_at=None):
        """Put item rows into the bag on a cell, opening one where there is
        none. ss_loot;s_status=1 is what draws it (Location.ss_loot). Shared
        by a mob's loot, what a player drops where they died, a thing thrown
        down and a trophy.

        Each thing lies LOOT_LIFETIME from now, on its own clock (LootBag.
        until): one added to a bag already lying there neither shortens nor
        stretches the time of what was in it before. Where it lies and until
        when is written down (Store.lay_down), so that a restart puts it
        back. until, {uniq: epoch second}, is for things written down
        already with their time running -- put back after a restart
        (restore_ground), handed over from a pack's room (hand_over) -- and
        then nothing is written."""
        if not rows:
            return
        if self.heir is not None:
            self.heir.add_to_bag(cell, rows, until, dropped_by=dropped_by,
                                 drop_owner=drop_owner, drop_reason=drop_reason, retry_at=retry_at)
            return
        if until is None:
            t = time.time() + LOOT_LIFETIME
            until = {r["uniq"]: t for r in rows}
            kwargs = {}
            if dropped_by is not None:
                kwargs["dropped_by"] = dropped_by
            if drop_owner is not None:
                kwargs.update(drop_owner=drop_owner, drop_reason=drop_reason)
            self.store.lay_down(until, self.place, cell, **kwargs)
        bag = self.loot.get(cell)
        created = bag is None
        if created:
            bag = self.loot[cell] = LootBag(cell, [])
            bag.killers.update(self.store.bag_killers(self.place, cell))
        # A full pack can join an existing pile. Preserve display order
        # without rescanning the entire pile for each incoming item.
        seen = set(bag.uniqs) if isinstance(rows, (list, tuple)) and len(rows) >= 32 else None
        for r in rows:
            if r["uniq"] not in (seen if seen is not None else bag.uniqs):
                bag.uniqs.append(r["uniq"])
                if seen is not None:
                    seen.add(r["uniq"])
            bag.until[r["uniq"]] = until[r["uniq"]]
            owner = dropped_by if dropped_by is not None else r.get('dropped_by')
            if owner:
                bag.dropped_by[r['uniq']] = owner
                bag.killers.add(owner)
        eden_ground.remember(self, bag, rows)
        prison_armbands.register_ground(self)
        if retry_at is None:
            self.arm_bag(bag)
        else:
            self._retry_bag_at(bag, retry_at)
        if created or not getattr(bag, 'published', True):
            self.room.broadcast(("ss_loot", dict(s_status=1, hex=[cell])))
            bag.published = True
        self.mark_bag(bag)

    def mark_bag(self, bag):
        """A PvP killer's personal mark lasts until the whole bag disappears."""
        if not bag.killers:
            return
        players = list(self.room.players)
        bag.marked_for.intersection_update(sess.char_id for sess in players)
        for sess in players:
            char_id = sess.char_id
            if bag.owns(char_id) and char_id not in bag.marked_for:
                bag.marked_for.add(char_id)
                # Empty native hex list: older clients safely ignore the
                # optional marks instead of creating duplicate bag sprites.
                rooms.send_to(sess, 'ss_loot', dict(s_status=1, hex=[],
                              own_hex=[bag.cell]))

    def _retry_bag_at(self, bag, deadline):
        # A merged pile must respect both rooms' outstanding retry delays.
        if bag.expiry is not None:
            if bag.expiry_failed and not bag.expiry.cancelled() and bag.expiry.when() >= deadline:
                return
            bag.expiry.cancel()
        bag.expiry_failed = True
        bag.expiry = asyncio.get_running_loop().call_at(deadline, self.expire_bag, bag.cell)

    def arm_bag(self, bag):
        """The bag's timer, set for the first of its things to run out.

        The deadlines are the wall clock's -- they outlive a restart (the
        ground table) -- and the loop's timer counts on its own clock, which
        never jumps. The two part whenever the wall clock is set: WSL steps
        it forward by most of a second every half minute or so, and a timer
        that slept the whole difference in one go came as late as all the
        steps it slept through, some twenty seconds on a quarter of an hour.
        So it never sleeps more than half of what is left, and expire_bag,
        finding nothing due yet, sets it again from the wall clock as it
        then reads; only the last second is slept in one piece. About ten
        wakes to a bag's fifteen minutes, and late by one step of the clock
        at most. Nothing goes early whatever the clock does: expire_bag
        takes only what the wall clock says is due."""
        if bag.expiry is not None:
            # Adding loot must not replace the scheduled DB retry with
            # an immediate timer for the already overdue items.
            if bag.expiry_failed and not bag.expiry.cancelled():
                return
            bag.expiry.cancel()
        first = min(bag.until.get(u, 0.0) for u in bag.uniqs)
        left = first - time.time()
        bag.expiry = asyncio.get_running_loop().call_later(
            max(0.0, min(left, max(left / 2.0, 1.0))), self.expire_bag, bag.cell)

    @property
    def place(self):
        """Where this room's ground is written down as lying (the ground
        table): its key (rooms.Room.key) as (loc, gx, gy) for a scene split
        by cell, and (loc, None, None) for a place that is one room -- a
        pack's room (encounters.py) too, whose ground is its location's own
        once the pack's room is gone (hand_over)."""
        key = getattr(self.room, "key", None)
        if isinstance(key, tuple) and len(key) == 3 and all(isinstance(k, int) for k in key):
            return key
        return (self.room.loc.id, None, None)

    def ground_cells(self):
        """The hexes a bag lies on here, for a newcomer (Fighter.entered)."""
        return sorted(self.loot)

    def hand_over(self, room):
        """Every bag of this room's ground onto the same cell of another
        room's, each thing with the time it has left. A pack's room goes
        with the last one out (encounters.Encounters.left), and what lay in
        it -- the pack's loot, a dead man's gear -- lies on in the room of
        its location, the cell's wasteland whoever walks in next enters;
        the ground table has had it there all along (place). Whatever this
        room still puts down -- a corpse that has not yet faded -- goes
        there too (heir)."""
        heir = room_combat(room, self.store)
        self.heir = heir
        for cell, bag in list(self.loot.items()):
            retry_at = bag.expiry.when() if bag.expiry_failed and bag.expiry is not None else None
            if bag.expiry is not None:
                bag.expiry.cancel()
            heir.add_to_bag(cell, [dict(uniq=u, dropped_by=bag.dropped_by.get(u))
                                   for u in bag.uniqs], dict(bag.until), retry_at=retry_at)
        self.loot = {}

    def drop_loot(self, mob):
        """Item rows on the ground, owned by nobody, made through the store
        so they carry real serials the client can keep after picking up.

        A gold ingot (items.GOLD_INGOTS) comes only off a boss that keeps
        the hours (bosses.keeps_hours): one kill a window, the window
        remembered over a restart (boss_killed). With the rule off
        (LAVA_BOSS_HOURS=off) a boss is back every respawn delay, and an
        ingot on each of those kills would be gold without a limit, so its
        bag holds the rest of its loot and no ingot."""
        loot_free = coasts.without_loot(self.room.loc.id, mob.type_id)
        if loot_free:
            import maghrib_tokens
            # Only the approved ordinary token crosses this XP-only rule.
            # Native loot_for still enforces the ordinary level-gap cutoff.
            if (mob.type_id != maghrib_tokens.SHARED_PATROL
                    or not maghrib_tokens.is_patrol(self.room.loc.id, mob.type_id)):
                return []
        rows = []
        thing = mob.stats.role == "object"
        import caravan_cargo
        killer_level = getattr(mob, 'blueprint_killer_level', None)
        level = max(getattr(mob, 'loot_level', 0), killer_level or 0)
        grey = not thing and level and mobs.loot_level_factor(mob.stats.level - level) <= 0
        restricted = not thing and (getattr(mob, 'loot_multiplier', 1) <= 0 or grey)
        grey_pack = caravan_cargo.CAMEL_CARGO.get(mob.type_id) if grey else None
        gold_ok = bosses.keeps_hours(mob.type_id)
        # What a timed event puts on top, by place (events.loot): a
        # prisoner's red armband in the uprising. An ore rock leaves its ore
        # beside the loot (production.yield_of).
        camp_santa = getattr(mob, 'camp_santa', None)
        if camp_santa is not None:
            from ny27_mansion import camp_santa_loot
            if restricted or killer_level is None:
                return []
            import ny27_camps
            native = ny27_camps.quest_loot(self, mob, camp_santa_loot(mob.level, RNG))
            extra = ()
        else:
            native = mobs.loot_for(mob.stats, RNG, mob.quest_wants,
                                  loc_id=self.room.loc.id,
                                  ambush_camp=getattr(self.room, 'ambush', None),
                                  killer_level=killer_level, contributor_level=level,
                                  multiplier=getattr(mob, "loot_multiplier", 1),
                                  gold_multiplier=getattr(mob, "gold_loot_multiplier", 1),
                                  scanner_multiplier=getattr(mob, "scanner_multiplier", 1),
                                  box_player_kill=getattr(mob, 'box_player_kill', False),
                                  box_weapon_type=getattr(mob, 'box_weapon_type', None))
            # The persistent private tomb pack alone can roll its G khopesh.
            if not restricted and not loot_free:
                native += transmutation.guard_loot(self.room, mob, RNG)
            # The single scheduled armband is independent of every random loot multiplier.
            native = [(t, n) for t, n in native if t != prison_armbands.TYPE]
            band_time = prison_armbands.clock()
            band_event = prison_armbands.event_for(self.room.loc.id, band_time)
            extra = ([] if loot_free else
                     events.loot(self.room.loc.id, mob.type_id, RNG, now=band_time) + production.yield_of(mob.type_id))
            extra = [(t, n) for t, n in extra if thing or not mob_equipment_loot.kind_of(t)
                     or (t in mob.quest_wants and mobs.personal_quest_item(t))]
        for type_id, count in native + extra:
            if (restricted and type_id != grey_pack and type_id != prison_armbands.TYPE
                    and not (mob.stats.role == 'boss' and type_id in items.GOLD_INGOTS)
                    and (type_id not in mob.quest_wants or not mobs.quest_drop_survives_cutoff(type_id))):
                continue
            if (items.premium(type_id) or items.out_of_game(type_id)
                    or items.acquisition_blocked(type_id)):
                continue            # Restored P rewards are never ordinary corpse loot.
            if (not (type_id in mob.quest_wants and mobs.personal_quest_item(type_id))
                    and not (mob.type_id == items.personal_loot.MVAMBA
                             and type_id in items.personal_loot.POUCHES)
                    and not mob_equipment_loot.random_drop_allowed(type_id)):
                continue            # Final guard for new ordinary loot/event tables too.
            if type_id in items.GOLD_INGOTS and not gold_ok:
                continue            # gold off the hours' bosses only, above
            limit = (items.params_of(type_id) or {}).get('max_count', 1) if items.heapable(type_id) else 1
            while count > 0:
                amount = min(count, limit)
                fields = inventory.new_fields(type_id, amount)
                if not thing and not (type_id in mob.quest_wants and mobs.personal_quest_item(type_id)):
                    fields.update(mob_equipment_loot.worn_fields(type_id, RNG))
                    fields.update(transmutation.khopesh_fields(type_id, RNG))
                    import caravan_loot
                    fields.update(caravan_loot.broken_fields(mob.type_id, type_id))
                root = fields.pop("root")
                if type_id == prison_armbands.TYPE:
                    with storage.atomic(self.store.db):
                        row = self.store.create_item(LOOT_OWNER, type_id, root, **fields)
                        prison_armbands.bind(self.store, row, band_event)
                else:
                    row = self.store.create_item(LOOT_OWNER, type_id, root, **fields)
                rows.append(row)
                count -= amount
        return rows

    def close_bag(self, cell):
        bag = self.loot.get(cell)
        if bag is None:
            return
        self.store.clear_bag_marks(self.place, cell)
        self.loot.pop(cell)
        if bag.expiry is not None:
            bag.expiry.cancel()
        for f in self.fighters():
            # Except for whoever stands on the cell: the client opens every
            # bag from on top of it (Gamer.gotoLoot), and its window stays
            # open when the bag goes (Location.ss_loot only takes the bag
            # off the ground). Something dragged into that window -- or
            # dropped from the equipment -- must still land somewhere, or
            # the generic ss_upd answer would say it did while it did not.
            if f.loot == cell and f.sess.pos != cell:
                f.loot = None
        self.room.broadcast(("ss_loot", dict(s_status=0, hex=[cell])))

    def expire_bag(self, cell):
        """The bag's timer: whatever in it has lain its LOOT_LIFETIME goes
        for good -- the items row, a trophy's words with it (trophies.py),
        the ground row (Store.sweep_ground) -- and the bag with the last of
        it; the rest waits for its own time.

        A loot window open on the bag goes on showing what went: the client
        has no frame that takes a thing out of one (Loot listens to nothing
        but its own answers). Each such viewer keeps it in Fighter.ran_out,
        and his take-all takes it back out of his bag (ss_upd 3)."""
        bag = self.loot.get(cell)
        if bag is None:
            return
        if bag.expiry is not None:
            bag.expiry.cancel()
        bag.expiry = None
        try:
            self._expire_bag_items(bag)
        except Exception:
            # An overdue item would make arm_bag spin. Keep one delayed retry
            # and prevent transfers from a stale window until it succeeds.
            log.exception('Could not expire loot on cell %s', cell)
            if self.loot.get(cell) is bag:
                self._retry_bag_at(bag, asyncio.get_running_loop().time() + 5.0)
            return False
        bag.expiry_failed = False

    def _expire_bag_items(self, bag):
        cell = bag.cell
        t = time.time()
        gone = [u for u in bag.uniqs if bag.until.get(u, 0.0) <= t]
        if gone:
            viewers = [f for f in self.fighters() if f.loot == cell]
            if viewers:
                missing = [u for u in gone if u not in bag.pending_removals]
                for row in _ground_items(self.store, missing):
                    if row is not None:
                        bag.remember_removal(row)
            self.store.sweep_ground(gone, LOOT_OWNER)
            # Only publish removals after persistence has succeeded.
            shown = [bag.pending_removals.pop(u) for u in gone if u in bag.pending_removals]
            for f in viewers:
                f.ran_out += shown
            # Keep the original display order and list identity for viewers.
            if len(gone) == len(bag.uniqs):
                bag.uniqs.clear()
            elif len(gone) == 1:
                bag.uniqs.remove(gone[0])
            else:
                expired = set(gone)
                bag.uniqs[:] = [u for u in bag.uniqs if u not in expired]
            for uniq in gone:
                bag.until.pop(uniq, None)
                bag.dropped_by.pop(uniq, None)
            log.info("  ..    %s on cell %d of %s lay out its time: gone",
                     ", ".join(str(u) for u in gone), cell, self.room.loc.title)
        # A separate Eden cleanup can fail after the ground transaction.
        # Retry it without publishing the committed removals a second time.
        if (gone or getattr(bag, 'expiry_failed', False)) and eden.inside(self.room.loc):
            eden_ground.sweep_metadata(self.store)
        if bag.uniqs:
            self.mark_bag(bag)
            self.arm_bag(bag)
        else:
            self.close_bag(cell)

    def respawn(self, mob):
        """Back on its spawn cell under the same id: the client dropped the
        entity on lostUser and builds it afresh from lch;newUser, then asks
        for its details itself; the details are pushed anyway, as on entry.
        One back already, or sent away meanwhile -- a window of events.py
        shut before its respawn came -- is not made again."""
        if prison_armbands.prison_of(getattr(self.room.loc, 'id', None)):
            window = events.table().owned.get((self.room.loc.id, mob.type_id))
            if (window is not None and window.name in prison_armbands.PRISONS
                    and window.slot(bosses.clock()) != mob.slot):
                mob.away = True
        if mob.alive or mob.away:
            return
        handle = getattr(mob, '_corpse_timer', None)
        if handle is not None:
            handle.cancel()
        mob._corpse_timer = None
        mob._death_ticket = None
        if hasattr(mob, '_loot_quest_killer'):
            del mob._loot_quest_killer
        mob._loot_factors_ready = False
        mob._warehouse_loot = None
        mob.reset()
        battle_balance.prepare_world_boss_defence(self, mob)
        mob._loot_materialized = False
        mob._loot_publish_pending = False
        mob._loot_commit_uncertain = False
        mob.cell = movement.get(self.room).free_cell(mob.home, exclude=mob)
        self.room.npcs[mob.eid] = rooms.NPC(mob.cell, mob.type_id, world.MOB)
        for sess in list(self.room.players):
            sess.send("lch", newUser=mob.eid, pos=mob.cell, rtype=world.MOB)
            sess.send_npc_info(mob.eid)

    # --- bosses and their hours ----------------------------------------------------------
    def boss_slots(self, t):
        """Weekly battle and ordinary occupation reuse distinct death checkpoints."""
        due = {m.eid: bosses.slot_of(m.type_id, t, self.room.loc.id) for m in self.bosses}
        base = holdings.base_for(self.room.loc.id)
        if base is not None and holdings.battle_slot(base, t) is None:
            # The battle's end identifies its occupation phase. Early rent
            # payment must not restore a cleared wave before capture closes.
            slot = holdings.occupation_slot(base, t)
            for mob in self.bosses:
                if mob.type_id in base.troops:
                    due[mob.eid] = slot
        return due

    def keep_hours(self):
        """The room's bosses in step with the clock (bosses.py).

        Asked on every tick and, through Session.enter_room, before anybody
        arriving is shown who is here: an empty room has no tick, and a boss
        whose hour came or went meanwhile must be neither met outside it nor
        missed inside it by whoever walks in next.

        Away, with a window open that it has not yet come for, a boss arrives
        the way a respawn does -- lch;newUser, its details and bars -- on its
        own cell, whole. Standing here with no window open, it leaves: the
        lostUser a corpse fades with, and out of the room's inhabitants. Not
        in the middle of a fight, though -- nobody should lose a boss worn
        down to its last hit points to the clock -- so one that is fighting
        stays until the fight is over and starts no new one meanwhile
        (Mob.leaving). A corpse is corpse_gone's to put away. The timed
        windows of events.py are kept the same way, first.

        A boss still standing here when a window it has not come for opens
        was not sent away when the last one shut: the room was empty then
        (an empty room has no tick), or a fight kept it, or the two windows
        overlap. Nobody here now and no fight on, it is taken to have left
        and come back -- whole, on its own cell, its escort with it -- as it
        would have with anybody watching. With somebody here it stays as it
        is, and only its escort comes.

        Each boss keeps its own hours (bosses.slot_of): a warehouse's
        «Хозяин склада» comes once a day, the rest at the bosses' hours.
        """
        if getattr(self.room, 'ny_fight', None):
            return
        holdings.reset_base(self)
        holdings.evict_capture_visitors(self)
        holdings.reset_warehouse(self)
        events.keep(self)
        if not self.bosses:
            return
        now = bosses.clock()
        due_slots = self.boss_slots(now)
        for mob in self.bosses:
            due = due_slots[mob.eid]
            try:
                holdings.recover_pending_warehouse_death(self, mob, now)
            except Exception:
                log.exception('Pending warehouse death recovery failed for mob %s', mob.eid)
            base = holdings.base_for(self.room.loc.id, mob.type_id)
            if mob.away and not mob.alive and due is not None and due == mob.slot:
                try:
                    holdings.restore_battle(self, mob, due)
                except Exception:
                    log.exception('Pending capture recovery failed for mob %s', mob.eid)
            if mob.away:
                deadline = getattr(mob, 'base_respawn_at', None)
                if due is not None and (due != mob.slot or deadline is not None and now >= deadline):
                    self.boss_arrives(mob, due)
            elif not mob.alive:
                continue
            elif due is not None:
                if due != mob.slot:
                    guard = holdings.guard_site(self.room.loc.id, mob.type_id)
                    site = holdings.site_for(self.room.loc.id, mob.type_id)
                    if mob.slot is not None and (site is not None or guard is not None and guard.kind == 'base'):
                        # A new battle must not inherit a previous-slot
                        # defender kept wounded/in combat across the reset.
                        if mob.aim is not None:
                            mob.aim.cancel()
                            mob.aim = None
                        movement.get(self.room).forget(mob)
                        self.room.broadcast(('actionCancel', dict(id=mob.eid, stop_aim=1)))
                        self.boss_leaves(mob)
                        self.boss_arrives(mob, due)
                    elif (mob.slot is not None and not self.room.players
                            and mob.target is None and mob.aim is None):
                        self.boss_leaves(mob)
                        self.boss_arrives(mob, due)
                    else:
                        self.escort_back()
                # Standing here in a window counts as having come for it,
                # whether it arrived just now or the room was made in it.
                mob.slot, mob.leaving = due, False
                holdings.restore_battle(self, mob, due)
            elif mob.target is None and mob.aim is None:
                self.boss_leaves(mob)
            else:
                mob.leaving = True

    def boss_arrives(self, mob, due):
        """Its window open: back on its own cell, whole, the way a respawn
        does it, and its escort with it (escort_back)."""
        mob.slot, mob.away = due, False
        mob.base_respawn_at = None
        self.respawn(mob)
        holdings.restore_battle(self, mob, due)
        log.info("  ..    boss %d (%s) arrives in %s",
                 mob.eid, mob.stats.name, self.room.loc.title)
        self.escort_back()

    def escort_back(self):
        """A boss's escort comes with it: whoever of them was killed since
        is back now, and only now -- one whose corpse is still fading, as
        soon as it is gone (Mob.recalled, corpse_gone). The living stay
        put."""
        for guard in self.escorts:
            if guard.away:
                guard.away = False
                self.respawn(guard)
            elif not guard.alive:
                guard.recalled = True

    def boss_leaves(self, mob):
        """Its stay is over: gone from every screen here (Location.lch ->
        removePlayer) and from the room, until the next window."""
        mob.alive = False
        mob.away = True
        mob.leaving = False
        mob.target = None
        self.room.npcs.pop(mob.eid, None)
        self.room.broadcast(("lch", dict(lostUser=mob.eid)))
        log.info("  ..    boss %d (%s) leaves %s", mob.eid, mob.stats.name,
                 self.room.loc.title)

    def boss_spot(self, mob):
        """What a boss is written down by over a restart (the boss_kills
        table): the room's place, the boss's spawn cell and its type, which
        stay the same whatever ids the next run's room hands out."""
        return ":".join("-" if v is None else str(int(v))
                        for v in tuple(self.place) + (mob.home, mob.type_id))

    def boss_killed(self, mob):
        """The window a boss keeping the hours was killed in, written down
        (Store.boss_killed): a restart before the window shuts -- a deploy,
        a crash -- must not stand it up again with its loot and its gold
        ingots (recall_kills). mob.slot is the window it came for
        (keep_hours); with none there is nothing to write. A database that
        will not take the row costs the record and a line in the log, never
        the kill."""
        write = getattr(self.store, "boss_killed", None)
        if write is None or mob.slot is None:
            return
        try:
            write(self.boss_spot(mob), mob.slot)
        except Exception:
            log.exception("  !!    boss %d (%s) killed in %s: not written down",
                          mob.eid, mob.stats.name, self.room.loc.title)

    def recall_kills(self):
        """The room's bosses as a restart finds them, before anybody is
        shown the room (Session.enter_room makes this object first): one
        written down as killed in the window open now (boss_killed) starts
        away, as corpse_gone left it, and comes at the next window
        (keep_hours). Unreadable, the record is skipped with a line in the
        log, and the bosses stand as they did before there was one."""
        read = getattr(self.store, "boss_kills", None)
        if not self.bosses or read is None:
            return
        now = bosses.clock()
        # Each boss's own window (bosses.slot_of): a warehouse master's is
        # his day's hour.
        due = self.boss_slots(now)
        if all(d is None for d in due.values()):
            return
        try:
            killed = read([key for m in self.bosses
                           for key in (self.boss_spot(m), self.boss_spot(m) + ':respawn')])
        except Exception:
            log.exception("  !!    the bosses killed in %s could not be read",
                          self.room.loc.title)
            return
        for mob in self.bosses:
            slot = due[mob.eid]
            if slot is not None and killed.get(self.boss_spot(mob)) == slot:
                if holdings.soldier_respawns(self.store, self.room.loc.id, mob.type_id, now):
                    deadline = killed.get(self.boss_spot(mob) + ':respawn')
                    if deadline is not None and deadline >= slot:
                        if now >= deadline:
                            continue
                        mob.base_respawn_at = deadline
                mob.alive, mob.away, mob.slot = False, True, slot
                self.room.npcs.pop(mob.eid, None)
                log.info("  ..    boss %d (%s) of %s was killed in this window before"
                         " the restart: away until the next", mob.eid, mob.stats.name,
                         self.room.loc.title)


def room_combat(room, store):
    """The RoomCombat of a room, made on first use."""
    if room.combat is None:
        room.combat = RoomCombat(room, store)
    return room.combat


def restore_ground(rooms_, store, now=None):
    """The game server's start, before its first socket: whatever the last
    run left on the ground with time still to lie goes back where it lay --
    its room built for it (rooms.Rooms.get, as a first entry would build
    it), each thing on its cell with the time it has left, running out
    there whoever comes (LOOT_LIFETIME). A deploy restarts the game, and a
    dead player's gear lost to it would be a loss like any other. The rest
    is cleared (Store.clear_ground), and so is a thing whose room cannot be
    built any more. Returns (cleared, put back)."""
    swept = store.clear_ground(LOOT_OWNER, now)
    eden_ground.sweep_metadata(store)
    by_place = {}
    # Private mansion floors cease to exist on restart. Never reattach
    # their personal quest loot to a public room with the same location ID.
    private = []
    for row in store.on_ground(LOOT_OWNER):
        if row.get('drop_reason') == 'ny_story' or (row.get('drop_reason') or '').startswith(('ny_gift:', 'ny_private:', 'ny_story:')):
            private.append(row['uniq'])
            continue
        by_place.setdefault((row["loc"], row["gx"], row["gy"]), []).append(row)
    if private:
        store.sweep_ground(private, LOOT_OWNER)
        swept += len(private)
    back = 0
    for (loc, gx, gy), rows in by_place.items():
        try:
            room = rooms_.get(loc if gx is None or gy is None else (loc, gx, gy))
        except Exception as exc:
            log.warning("  !!    no room at %s to put %d thing(s) back into (%s):"
                        " cleared", (loc, gx, gy), len(rows), exc)
            store.sweep_ground([r["uniq"] for r in rows], LOOT_OWNER)
            swept += len(rows)
            continue
        rc = room_combat(room, store)
        cells = {}
        for row in rows:
            cells.setdefault(row["cell"], []).append(row)
        for cell, lying in cells.items():
            rc.add_to_bag(cell, lying, {r["uniq"]: r["expires_at"] for r in lying})
        back += len(rows)
    return swept, back
