"""Bounded native camel spit: same-group targets, actual movement and action gates.

Scene placement, money and victories are not benchmarked here. We create a real
persisted caravan and use actual Fighters/SQLite, with a clear 20x20 geometry and
controlled hit/interval endpoints to check safety rather than farm difficulty.
"""
import asyncio
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import camel_spit
import caravans
import combat
import effects
import names
import inventory
import items
import mobs
import movement
import rooms
import world
from test_caravans import Session, CountRandom, CELL, MARKS
from test_release_battle import BattleFixes
from testkit import run_cases, attack_fixture, healing_fixture


class FixedRandom:
    def __init__(self, interval=5., duration=3., hit=True):
        self.interval, self.duration, self.hit = interval, duration, hit
    def uniform(self, low, high):
        return self.interval if (low, high) == camel_spit.INTERVAL else self.duration
    def random(self):
        return 0. if self.hit else .999999


class CamelSpit(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = BattleFixes()
        await self.fixture.asyncSetUp()
        self.store = self.fixture.store
        self.s = self.fixture.players[0]
        self.s.effects = effects.Effects(self.s)
        self.s.room.leave(self.s)
        self.catalogue = rooms.Rooms(world.mob_types())
        self.manager = caravans.Caravans(self.catalogue, self.store, marks=MARKS,
            placement_rng=CountRandom(2), clock=lambda: 1700000000.)
        self.room = self.manager.start(Session(self.manager), CELL)
        self.assertIsNotNone(self.room)
        self.rc = combat.room_combat(self.room, self.store)
        self.room.loc = NS(id=self.room.loc.id, title='Clear fixture', width=20, height=20, obstacles=set(),
                           pvp=True, war=True, ours=False)
        self.s.loc, self.s.room, self.s.pos = self.room.loc, self.room, 101
        self.room.players[self.s] = True
        self.s.on_map = False
        self.rc._arm = lambda: None
        self.rc.keep_hours = lambda: None
        self.clock = movement.get(self.room)
        self.clock.schedule = lambda: None
        self.camels = sorted((m for m in self.rc.mobs.values() if m.caravan_camel), key=lambda m:m.eid)
        self.assertEqual(len(self.camels), 2)
        for index, camel in enumerate(self.camels):
            camel.cell = camel.home = 100 + 2 * index
            camel.spit_target = self.s.combat
        self.t = 100.
        self.loop = asyncio.get_running_loop()
        self.enterContext(patch.object(self.loop, 'time', side_effect=lambda:self.t))
        self.rng = FixedRandom()
        self.enterContext(patch.object(combat, 'RNG', self.rng))
        self.s.writer.frames.clear()

    async def asyncTearDown(self):
        self.s.effects.close()
        for room in self.catalogue.rooms.values():
            if room.combat is not None and room.combat.timer:
                room.combat.timer.cancel()
            if room.combat is not None:
                for mob in room.combat.mobs.values():
                    timer = getattr(mob, '_corpse_timer', None)
                    if timer is not None:
                        timer.cancel()
            motion = getattr(room, 'motion', None)
            if motion is not None and motion.timer:
                motion.timer.cancel()
        await self.fixture.asyncTearDown()

    def hits(self):
        return [p for c,p in self.s.writer.frames if c=='caHit']

    def replenish(self):
        ch = self.s.character()
        ch.hp, ch.sp = ch.hp_max, ch.sp_max

    def spit(self, camel=None):
        camel = camel or self.camels[0]
        self.replenish()
        camel.spit_next_at = self.t
        camel.think(self.rc, self.t)

    async def test_native_damage_before_armour_and_animal_frames_no_firearm(self):
        camel, target = self.camels[0], self.s.combat
        self.replenish()
        expected = combat.battle_balance.split(camel,target,30,1,False,target.sp_now(),ordinary=False)
        camel.think(self.rc, self.t)
        self.assertEqual(self.hits(), [])
        self.assertEqual(camel.spit_next_at,105.)
        self.t=105.;self.spit(camel)
        hit=self.hits()[-1]
        self.assertEqual((hit['dmg'],hit['sdmg'],hit['crit']),(*expected,0))
        self.assertEqual(target.immobile_until,108.)
        self.assertTrue(target.immobilized())
        self.assertEqual([c for c,p in self.s.writer.frames if c.startswith('fa')],[])
        self.assertIsNone(camel.weapon_oid())
        messages = [p for c, p in self.s.writer.frames if c == 'userMsg']
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]['group'], 3)  # Native «Протокол», never location/world chat.

    async def test_debuff_metadata_countdown_expiry_and_buff_refresh(self):
        target, manager = self.s.combat, self.s.effects
        manager.add(3112)
        buff = effects.FIRST + 3112
        baseline = (self.s.character().hp_max, self.s.character().sp_max, manager.bonus.copy())
        self.assertTrue(camel_spit.immobilize(target, 3., self.t))
        def shown():
            return [p['effects'] for c, p in self.s.writer.frames if c == 'e_list'][-1]
        self.assertEqual(shown(), [buff, effects.CAMEL_SPIT_EFFECT])
        target.e_get_si(dict(type=effects.CAMEL_SPIT_EFFECT))
        static = [p for c, p in self.s.writer.frames if c == 'e_si'][-1]
        self.assertEqual((static['work_time'], static['immob'], static['stun']), (5000, 1, 0))
        self.assertTrue(names.known(static['name']))
        self.assertEqual(names.text(static['name']), 'Плевок верблюда')
        target.e_get_di(dict(type=effects.CAMEL_SPIT_EFFECT, mobi_id=0))
        dynamic = [p for c, p in self.s.writer.frames if c == 'e_di'][-1]
        self.assertEqual((dynamic['time'], dynamic['immob'], dynamic['stun']), (2000, 1, 0))
        original_timer = manager.status_timer
        self.t = 101.25
        manager.refresh()
        self.assertTrue(original_timer.cancelled())
        self.assertEqual(shown(), [buff, effects.CAMEL_SPIT_EFFECT])
        target.e_get_di(dict(type=effects.CAMEL_SPIT_EFFECT, mobi_id=0))
        self.assertEqual([p['time'] for c, p in self.s.writer.frames if c == 'e_di'][-1], 3250)
        # Execute the real scheduled expiry callback under the controlled clock.
        expiry = manager.status_timer
        self.t = 103.
        expiry._callback(*expiry._args)
        self.assertEqual(shown(), [buff])
        self.assertIsNone(manager.status_timer)
        target.e_get_di(dict(type=effects.CAMEL_SPIT_EFFECT, mobi_id=0))
        dynamic = [p for c, p in self.s.writer.frames if c == 'e_di'][-1]
        self.assertEqual((dynamic['time'], dynamic['immob'], dynamic['stun']), (5000, 0, 0))
        self.assertEqual((self.s.character().hp_max, self.s.character().sp_max, manager.bonus), baseline)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])

    async def test_debuff_timer_pause_and_resume_use_original_combat_deadline(self):
        target, manager = self.s.combat, self.s.effects
        camel_spit.immobilize(target, 5., self.t)
        timer = manager.status_timer
        manager.pause()
        self.assertTrue(timer.cancelled())
        self.assertIsNone(manager.status_timer)
        manager.send_list()  # A retained offline body may still be hit.
        self.assertIsNone(manager.status_timer)
        self.t = 102.
        manager.resume()
        target.resend_room(resumed=True)
        self.assertEqual(manager.status_deadlines(), {effects.CAMEL_SPIT_EFFECT: 105.})
        self.assertIsNotNone(manager.status_timer)
        self.t = 106.
        manager.send_list()
        self.assertEqual([p['effects'] for c, p in self.s.writer.frames if c == 'e_list'][-1], [])
        self.assertIsNone(manager.status_timer)

    async def test_two_camels_200_bounded_cycles_never_permanent_or_extended(self):
        target=self.s.combat
        for interval,duration in ((5.,3.),(5.,5.),(10.,3.),(10.,5.)):
            self.rng.interval,self.rng.duration=interval,duration
            target.immobile_until=target.camel_spit_next_at=0.
            previous=None
            for cycle in range(50):
                self.t+=11.
                for camel in self.camels:camel.spit_next_at=self.t
                before=len(self.hits())
                self.spit(self.camels[0])
                until=target.immobile_until
                self.assertEqual(until,self.t+duration)
                self.spit(self.camels[1])
                self.assertEqual(len(self.hits()),before+1)
                self.assertEqual(target.immobile_until,until)
                due=target.camel_spit_next_at
                self.assertGreaterEqual(due,until+1.)
                # The shared clock retains a whole second of allowed walking,
                # even if both camels are ready at the earliest tick.
                self.t=until+.5
                self.assertFalse(target.immobilized())
                self.spit(self.camels[1])
                self.assertEqual(len(self.hits()),before+1)
                self.t=due-1e-5
                self.spit(self.camels[1])
                self.assertEqual(len(self.hits()),before+1)
                self.t=due
                self.spit(self.camels[1])
                self.assertEqual(len(self.hits()),before+2)
                self.assertEqual(target.immobile_until,self.t+duration)
                self.assertGreaterEqual(self.t-until,1.)
                previous=self.t

    async def test_active_effect_cannot_be_extended_or_cancel_pending_actions(self):
        target=self.s.combat
        pending=self.loop.call_later(50,lambda:None)
        target.aim=target.healing=target.reloading=pending
        target.healing_peace=False
        target.action_revision=71
        self.assertTrue(camel_spit.immobilize(target,5.,self.t))
        self.assertFalse(camel_spit.immobilize(target,5.,self.t+4.))
        self.assertEqual(target.immobile_until,105.)
        self.assertFalse(pending.cancelled())
        self.assertIs(target.healing,pending)
        self.assertEqual(target.action_revision,71)
        self.assertEqual(target.recovery_until,0.)
        self.spit()
        self.assertEqual(self.hits(),[])

    async def test_outside_range_wall_dead_departed_and_foreign_generation_refused(self):
        camel=self.camels[0]
        for seat_cell,obstacles in ((106,set()),(104,{102})):
            camel.spit_target=self.s.combat
            self.s.pos=seat_cell;self.room.loc.obstacles=obstacles
            self.spit(camel)
            self.assertEqual(self.hits(),[])
        self.room.loc.obstacles=set();self.s.pos=101
        camel.spit_target=self.s.combat
        self.s.combat.dead=True;self.spit(camel);self.assertEqual(self.hits(),[])
        camel.spit_target=self.s.combat
        self.s.combat.dead=False
        self.room.players.pop(self.s);self.spit(camel);self.assertEqual(self.hits(),[])
        self.room.players[self.s]=True
        camel.spit_target=self.s.combat
        original=camel.caravan_generation;camel.caravan_generation='stale'
        self.spit(camel);self.assertEqual(self.hits(),[])
        camel.caravan_generation=original;camel.spit_target=self.s.combat
        self.spit(camel);self.assertEqual(len(self.hits()),1)

    async def test_guard_targets_do_not_provoke_a_camel_but_one_hex_proximity_does(self):
        camel,other=self.camels
        self.s.pos=104  # In spit range, outside proximity aggro for both camels.
        for member in self.rc.mobs.values():member.target=None
        camel.spit_target=None
        other.spit_target=self.s.combat
        foreign_guard=next(m for m in self.manager.group_members(self.rc,other) if not m.caravan_camel)
        foreign_guard.target=self.s.combat
        self.assertIsNone(camel_spit.target_for(self.rc,camel))
        own_guard=next(m for m in self.manager.group_members(self.rc,camel) if not m.caravan_camel)
        own_guard.target=self.s.combat
        self.assertIsNone(camel_spit.target_for(self.rc,camel))
        self.s.pos=101
        self.assertIs(camel_spit.target_for(self.rc,camel),self.s.combat)

    async def test_hit_freezes_completed_prefix_and_preserves_heal_fifo(self):
        self.s.pos=101
        self.s.move_in_location(dict(path=[101,121,141,161]))
        self.t+=.25
        pending=self.loop.call_later(50,lambda:None)
        self.s.combat.healing=pending;self.s.combat.healing_peace=False
        self.s.combat.action_revision=17
        self.s.writer.frames.clear()
        before=self.s.combat.ap
        self.spit()
        self.assertEqual(self.s.pos,121)
        self.assertIsNone(self.s.walk)
        self.assertNotIn(id(self.s),self.clock.walks)
        self.assertFalse(pending.cancelled())
        self.assertIs(self.s.combat.healing,pending)
        self.assertEqual(self.s.combat.action_revision,17)
        owner_stops=[p for c,p in self.s.writer.frames if c=='actionCancel' and p.get('pos')==121]
        self.assertEqual(owner_stops,[dict(pos=121,moving=1)])
        self.assertFalse(any(c in ('cmdAck','breakMv') for c,p in self.s.writer.frames))
        self.assertLessEqual(before-self.s.combat.ap,1)
        self.t+=.5
        self.assertEqual(self.s.live_cell(),121)
        self.s.writer.frames.clear()
        self.s.move_in_location(dict(path=[121,141]))
        self.assertEqual([(c,p) for c,p in self.s.writer.frames if c in ('cmdAck','breakMv')],
                         [('breakMv',dict(id=0,pos=121))])
        self.assertIs(self.s.combat.healing,pending)

    async def test_movement_resumes_at_deadline_while_no_global_action_recovery(self):
        target=self.s.combat
        camel_spit.immobilize(target,3,self.t)
        self.t=103.-1e-5
        self.s.move_in_location(dict(path=[101,121]))
        self.assertIsNone(self.s.walk)
        self.assertEqual(target.recovery_until,0.)
        self.t=103.
        self.s.move_in_location(dict(path=[101,121]))
        self.assertIsNotNone(self.s.walk)
        self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0])

    async def test_attacks_and_heal_still_accepted_under_immobilisation(self):
        for type_id,kind in ((25566,'aim'),(6241,'strike')):
            f,ch,room,used,events,row=attack_fixture(type_id)
            f.immobile_until=self.t+5
            combat.Fighter.use_fire(f,dict(obj='weapon',target='000000001'))
            self.assertIsNotNone(getattr(f,kind))
            combat.Fighter.cancel_pending(f)
        f,ch,room,used=healing_fixture(6055)
        f.immobile_until=self.t+5
        combat.Fighter.use_heal(f,dict(obj='1'),inventory.USE_IDLE)
        self.assertIsNotNone(f.healing)
        combat.Fighter.cancel_pending(f)

    async def test_all_kukri_variants_keep_swing_time_at_zero_ap_under_spit_and_spam(self):
        fighter = self.s.combat
        self.s.char.set_skill(combat.progression.MELEE, 18)
        self.s.char.set_spec(combat.SPEC_BLADE, 5)
        camel = self.camels[0]
        self.room.ws = True
        # Large HP keeps one target alive through a sustained timing test.
        # Damage, inventory wear, action revision and AP paths remain native.
        camel.hp = camel.sp = 1_000_000
        request = dict(target='1%08x' % camel.eid)
        impacts = []
        original = fighter.strike_now

        def landed(*args):
            impacts.append(self.t)
            return original(*args)

        with patch.object(combat, 'RNG', random.Random(713)), \
                patch.object(fighter, 'award_xp'), \
                patch.object(fighter, 'strike_now', side_effect=landed):
            for type_id in range(6270, 6275):
                with self.subTest(type_id=type_id):
                    blade = self.s.inv.create(type_id, slot=inventory.PRIMARY)
                    request['obj'] = inventory.oid_of(blade)
                    fighter.ap = 0
                    delay = items.params_of(type_id)['strike_time'] / 1000
                    self.assertEqual(delay, .6)
                    for turn in range(30):
                        started = self.t
                        fighter.use_fire(request)
                        timer = fighter.strike
                        self.assertIsNotNone(timer)
                        self.assertAlmostEqual(timer.when() - started, delay)
                        callback, args, due = timer._callback, timer._args, timer.when()
                        before = len(impacts)
                        wear = self.store.item(blade['uniq'])['brk']
                        # A spit between acceptance and impact must not reset
                        # the swing, even when the network delivers a burst.
                        self.t += .2
                        camel_spit.immobilize(fighter, 3., self.t)
                        for _ in range(20):
                            fighter.use_fire(request)
                            self.assertIs(fighter.strike, timer)
                        self.assertEqual(len(impacts), before)
                        self.assertEqual(self.store.item(blade['uniq'])['brk'], wear)
                        self.t = due + (.4 if turn % 7 == 0 else 0)
                        timer.cancel()
                        callback(*args)
                        self.assertEqual(len(impacts), before + 1)
                        callback(*args)  # A stale callback must not hit twice.
                        self.assertEqual(len(impacts), before + 1)
                        self.assertEqual(fighter.ap, 0)
                        self.assertEqual(self.store.item(blade['uniq'])['brk'], blade['brk'] - turn - 1)
                        self.assertGreaterEqual(impacts[-1] - started + 1e-8, delay)
                    self.store.update_item(blade['uniq'], slot=inventory.BAG)
        self.assertEqual(len(impacts), 150)
        self.assertTrue(all(b - a >= .6 - 1e-8 for a, b in zip(impacts, impacts[1:])))

    async def test_immobilisation_does_not_change_native_melee_range_or_bullet_reach(self):
        # An attempted out-of-range swing/shot is normally accepted and misses
        # at resolution. Paralysis does not increase either native reach.
        from combat import Weapon
        target=self.camels[0]
        shooter=self.s.combat
        shooter.immobile_until=self.t+5
        target.cell=110
        before=(target.hp,target.sp)
        shooter.strike_now(target,None,(1,1),None,0)
        self.assertEqual((target.hp,target.sp),before)
        weapon=Weapon(num_shots=1,dmin=100,dmax=100,opt_lo=1,opt_hi=2,
                      max_range=3,piercing=1,cone=.001,crit=0,skill=None,spec=None)
        with patch.object(combat,'RNG',random.Random(27)),patch.object(self.rc,'bodies',return_value={}):
            h,s,hits,killed=self.rc.burst(shooter,target,target.cell,weapon,1)
        self.assertEqual((h,s,hits,killed),(0,0,0,False))
        self.assertEqual((target.hp,target.sp),before)

    async def test_live_effect_survives_native_leave_reentry_and_death_clears(self):
        target=self.s.combat
        camel_spit.immobilize(target,5,self.t)
        with patch.object(target,'cancel_timers'),patch.object(target,'end_duels'):
            target.left()
        self.assertEqual(target.immobile_until,105.)
        self.t=102.
        target.entered()
        self.assertTrue(target.immobilized())
        self.assertEqual(target.immobile_until,105.)
        target.die(None)
        self.assertEqual([p['effects'] for c, p in self.s.writer.frames if c == 'e_list'][-1], [])
        self.assertIsNone(self.s.effects.status_timer)
        self.assertFalse(target.immobilized())
        self.assertEqual(target.immobile_until,0.)

    async def test_miss_has_native_animal_frame_no_damage_no_immobilisation(self):
        self.rng.hit=False
        before=self.s.combat.vitals()
        self.spit()
        self.assertEqual(self.hits(),[])
        self.assertEqual(self.s.combat.vitals(),before)
        self.assertFalse(self.s.combat.immobilized())
        self.assertTrue(any(c=='caMiss' for c,p in self.s.writer.frames))
        self.assertEqual(self.s.combat.camel_spit_next_at,self.t+5.)

    async def test_proximity_releases_outside_range_but_damage_retains_attacker_until_departure(self):
        camel = self.camels[0]
        self.s.pos = 104
        for other in self.rc.mobs.values():
            if other is not camel:
                other.alive = False
                other.hp = 0
                other.target = None
        camel.spit_target = None
        self.assertFalse(camel_spit.engaged(self.rc, camel))
        self.s.pos = 101
        camel.think(self.rc, self.t)
        self.assertIsNone(camel.target)  # Proximity is not damage retaliation.
        self.assertTrue(camel_spit.engaged(self.rc, camel))
        self.rc.set_ws(True)
        self.s.pos = 399
        self.assertFalse(camel_spit.in_reach(self.rc, camel, self.s.combat))
        self.assertFalse(self.rc.hostilities(self.t + 1000))
        anchor = camel.cell
        camel.hp -= 100
        camel.sp -= 100
        camel.regen_at = 0
        hp, sp = camel.hp, camel.sp
        for _ in range(10):
            self.t += 10
            camel.think(self.rc, self.t)
            self.rc.regen_mob(camel, self.t)
            self.rc.calm(self.t)
            self.assertFalse(self.room.ws)
            self.assertEqual(camel.cell, anchor)
            self.assertGreaterEqual(camel.hp, hp)
            self.assertGreaterEqual(camel.sp, sp)
            self.assertIsNone(camel.spit_target)
            self.assertFalse(self.s.combat.medicine_blocked(True))
            self.assertIsNone(self.s.fight_hold())
        # Actual damage retains an attacker even outside spit range/LOS.
        self.rc.hit_landed(self.s.combat, camel, 1, 0)
        self.assertIs(camel.target, self.s.combat)
        damaged = camel.cell, camel.hp, camel.sp
        for _ in range(10):
            self.t += 10
            camel.think(self.rc, self.t)
            self.rc.regen_mob(camel, self.t)
            self.rc.calm(self.t)
            self.assertTrue(self.room.ws)
            self.assertIs(camel.target, self.s.combat)
            self.assertEqual((camel.cell, camel.hp, camel.sp), damaged)
            self.assertTrue(self.s.combat.medicine_blocked(True))
        self.assertEqual(self.hits(), [])  # Retaliation cannot extend spit range.
        # Use the actual departure hook: a later arrival must not revive aggro.
        self.s.combat.left()
        self.assertIsNone(camel.spit_target)
        self.assertIsNone(camel.spit_next_at)
        self.rc.calm(self.t)
        self.assertFalse(self.room.ws)

        self.s.combat.entered()
        self.rc.calm(self.t)
        self.assertFalse(camel_spit.engaged(self.rc, camel))
        self.assertFalse(self.room.ws)
        # Death and direct removal of either participant cannot retain the war.
        self.rc.hit_landed(self.s.combat, camel, 1, 0)
        self.rc.set_ws(True)
        self.s.character().hp = 0
        self.s.combat.dead = True
        self.assertFalse(camel_spit.engaged(self.rc, camel))
        self.rc.calm(self.t)
        self.assertFalse(self.room.ws)
        self.replenish()
        self.s.combat.dead = False
        self.rc.hit_landed(self.s.combat, camel, 1, 0)
        self.rc.set_ws(True)
        self.s.room = None
        self.assertFalse(camel_spit.engaged(self.rc, camel))
        self.rc.calm(self.t)
        self.assertFalse(self.room.ws)
        self.s.room = self.room
        self.rc.hit_landed(self.s.combat, camel, 1, 0)
        self.rc.set_ws(True)
        self.rc.mobs.pop(camel.eid)
        self.assertFalse(camel_spit.engaged(self.rc, camel))
        self.rc.calm(self.t)
        self.assertFalse(self.room.ws)
        self.rc.mobs[camel.eid] = camel
        self.rc.hit_landed(self.s.combat, camel, 1, 0)
        self.rc.set_ws(True)
        camel.alive = False
        camel.hp = 0
        self.assertFalse(camel_spit.engaged(self.rc, camel))
        self.rc.calm(self.t)
        self.assertFalse(self.room.ws)

    async def test_dead_escort_and_live_camels_allow_peace_out_of_reach_but_not_in_spit_range(self):
        for camel in self.camels:
            self.rc.after_hostile(self.s.combat, camel)
        self.rc.set_ws(True)
        self.s.combat.hit_exchanged(self.t)
        with patch.object(self.rc, 'drop_loot', return_value=[]):
            for mob in list(self.rc.mobs.values()):
                if not mob.caravan_camel:
                    mob.hp = 0
                    self.rc.kill(mob, self.s.combat)
        self.rc.calm(self.t)
        self.assertTrue(self.room.ws)
        self.assertTrue(self.s.combat.medicine_blocked(True))
        self.s.pos = 399
        self.s.writer.frames.clear()
        self.rc._step()
        self.assertTrue(all(camel.alive for camel in self.camels))
        self.assertFalse(self.room.ws)
        self.assertFalse(self.s.combat.medicine_blocked(True))
        self.assertIsNone(self.s.fight_hold())
        self.assertTrue(any(c == 'lch' and p.get('ws') == 0 for c, p in self.s.writer.frames))

    async def test_camel_never_uses_ordinary_melee_or_chase_and_other_npc_unchanged(self):
        camel=self.camels[0]
        anchor=camel.cell
        camel.target=self.s.combat
        camel.spit_target=None
        with patch.object(self.rc,'mob_attack',side_effect=AssertionError('ordinary camel attack')), \
             patch.object(self.rc,'mob_walk',side_effect=AssertionError('camel chase')):
            camel.think(self.rc,self.t)
        self.assertEqual(camel.cell,anchor)
        plain=mobs.Mob(980,1,100)
        self.rc.mobs[plain.eid]=plain
        plain.target=self.s.combat
        with patch.object(self.rc,'mob_attack') as attack:
            plain.think(self.rc,self.t)
        attack.assert_called_once()

    async def test_killing_escort_does_not_leave_untouched_camels_aggroed_within_spit_range(self):
        self.s.pos = 104  # 4 and 2 hexes: both can spit, neither is adjacent.
        for camel in self.camels:
            camel.spit_target = None
        guards = [m for m in self.rc.mobs.values() if not m.caravan_camel]
        self.rc.after_hostile(self.s.combat, guards[0])
        self.assertTrue(self.room.ws)
        self.assertTrue(all(camel.spit_target is None for camel in self.camels))
        with patch.object(self.rc, 'drop_loot', return_value=[]):
            for guard in guards:
                guard.hp = 0
                self.rc.kill(guard, self.s.combat)
        self.rc._step()
        self.assertTrue(all(camel.alive for camel in self.camels))
        self.assertFalse(self.room.ws)
        self.assertFalse(self.s.combat.medicine_blocked(True))
        self.assertIsNone(self.s.fight_hold())
        self.assertEqual(self.hits(), [])

    async def test_camel_needs_actual_hp_or_sp_damage_or_one_hex_approach(self):
        camel = self.camels[0]
        self.s.pos = 104
        for other in self.camels:
            other.spit_target = None
        self.rc.after_hostile(self.s.combat, camel)  # A miss wakes its escort only.
        self.assertIsNone(camel.spit_target)
        self.assertIsNone(camel_spit.target_for(self.rc, camel))
        self.rc.hit_landed(self.s.combat, camel, 0, 0)
        self.assertIsNone(camel.spit_target)
        for hp, sp in ((1, 0), (0, 1)):
            camel.target = camel.spit_target = None
            self.rc.hit_landed(self.s.combat, camel, hp, sp)
            self.assertIs(camel.target, self.s.combat)
            self.assertIs(camel.spit_target, self.s.combat)
            self.assertTrue(camel_spit.engaged(self.rc, camel))
        camel.target = camel.spit_target = None
        self.s.pos = 101
        camel.think(self.rc, self.t)
        self.assertIs(camel.spit_target, self.s.combat)
        self.assertTrue(camel_spit.engaged(self.rc, camel))

    async def test_real_firearm_hit_starts_camel_combat_beyond_spit_range(self):
        camel = self.camels[0]
        for other in self.rc.mobs.values():
            if other is not camel:
                other.alive, other.hp = False, 0
                other.target = other.spit_target = None
        gun = self.fixture.loaded_gun(self.s)
        for cell, stamina, hp, sp in ((104, 0, 20, 0), (106, 0, 20, 0),
                                     (106, camel.sp_max, 0, 20)):
            with self.subTest(cell=cell, stamina=stamina, hp=hp, sp=sp):
                weapon = combat.Weapon(num_shots=1, dmin=hp, dmax=hp, sdmin=sp, sdmax=sp,
                                       opt_lo=1, opt_hi=10, max_range=10, piercing=1,
                                       cone=.001, crit=0, skill=combat.progression.SHOOTING,
                                       spec=None)
                self.s.pos = cell
                camel.hp, camel.sp = camel.hp_max, stamina
                camel.target = camel.spit_target = None
                self.rc.set_ws(False)
                self.s.writer.frames.clear()
                before = camel.hp, camel.sp
                ammo = self.store.item(gun['uniq'])['ammo_count']
                with patch.object(combat, 'RNG', random.Random(7)):
                    self.s.combat.fire_now(gun['uniq'], camel, None, weapon, 0, rounds=1)
                self.assertGreater(sum(before) - camel.hp - camel.sp, 0)
                if hp == 0:
                    self.assertEqual(camel.hp, before[0])
                    self.assertLess(camel.sp, before[1])
                self.assertIs(camel.target, self.s.combat)
                self.assertTrue(self.room.ws)  # No wait for the next AI tick.
                self.rc._step()
                self.assertTrue(self.room.ws)
                self.assertTrue(self.s.combat.medicine_blocked(True))
                self.assertTrue(self.rc.hostilities(self.t))
                self.assertTrue(any(c == 'lch' and p.get('enemy') == camel.eid
                                    for c, p in self.s.writer.frames))
                self.assertEqual(self.store.item(gun['uniq'])['ammo_count'], ammo - 1)

    async def test_damage_retaliation_respects_spit_wall_and_range_and_resumes_when_reachable(self):
        camel = self.camels[0]
        self.s.pos = 104
        camel.target = camel.spit_target = None
        self.rc.hit_landed(self.s.combat, camel, 0, 1)
        for cell, obstacles in ((106, set()), (104, {102})):
            self.s.pos, self.room.loc.obstacles = cell, obstacles
            self.spit(camel)
            self.assertEqual(self.hits(), [])
            self.assertIs(camel.target, self.s.combat)
            self.assertTrue(self.room.ws)
        self.room.loc.obstacles = set()
        self.spit(camel)
        self.assertEqual(len(self.hits()), 1)
        self.s.combat.resend_room(resumed=True)
        self.assertTrue(any(c == 'lch' and p.get('enemy') == camel.eid
                            for c, p in self.s.writer.frames))

    async def test_real_firearm_misses_walls_and_zero_damage_do_not_provoke_camel(self):
        camel = self.camels[0]
        for other in self.rc.mobs.values():
            if other is not camel:
                other.alive, other.hp = False, 0
                other.target = other.spit_target = None
        self.s.pos = 106
        gun = self.fixture.loaded_gun(self.s)
        for reach, damage, obstacles in ((3, 20, set()), (10, 20, {103}), (10, 0, set())):
            with self.subTest(reach=reach, damage=damage, obstacles=obstacles):
                camel.target = camel.spit_target = None
                self.rc.set_ws(False)
                self.room.loc.obstacles = obstacles
                self.s.writer.frames.clear()
                before = camel.hp, camel.sp
                weapon = combat.Weapon(num_shots=1, dmin=damage, dmax=damage,
                                       opt_lo=1, opt_hi=reach, max_range=reach, piercing=1,
                                       cone=.001, crit=0, skill=combat.progression.SHOOTING,
                                       spec=None)
                with patch.object(combat, 'RNG', random.Random(7)):
                    self.s.combat.fire_now(gun['uniq'], camel, None, weapon, 0, rounds=1)
                self.assertEqual((camel.hp, camel.sp), before)
                self.assertIsNone(camel.target)
                self.assertIsNone(camel.spit_target)
                self.rc._step()
                self.assertFalse(self.room.ws)
                self.assertFalse(any(c == 'lch' and p.get('enemy') == camel.eid
                                     for c, p in self.s.writer.frames))

    def last_actor(self, actor=None):
        actor = self.camels[0] if actor is None else actor
        for mob in self.rc.mobs.values():
            if mob is not actor:
                mob.alive, mob.hp = False, 0
                mob.target = mob.spit_target = None
                self.room.npcs.pop(mob.eid, None)
        actor.hp, actor.sp = 1, 0
        self.rc.set_ws(True)
        self.s.combat.hit_exchanged(self.t)
        self.s.writer.frames.clear()
        return actor

    def assert_peace_after_death(self, camel):
        self.assertFalse(camel.alive)
        self.assertNotIn(camel.eid, self.room.npcs)
        self.assertFalse(self.room.ws)
        self.assertFalse(self.rc.hostilities(self.t))
        self.assertEqual(self.s.combat.exit_timer_left(), 0)
        self.assertIsNone(self.s.fight_hold())
        frames = self.s.writer.frames
        death = next(i for i, (n, p) in enumerate(frames)
                     if n == 'lch' and p.get('dead') == camel.eid)
        peace = next(i for i, (n, p) in enumerate(frames)
                     if n == 'lch' and p.get('ws') == 0)
        self.assertLess(death, peace)

    async def test_full_caravan_clear_ends_war_on_last_camel_without_waiting_for_corpse(self):
        for camel in self.camels:
            self.rc.after_hostile(self.s.combat, camel)
        self.assertTrue(self.room.ws)
        actors = sorted(self.rc.mobs.values(), key=lambda mob: mob.caravan_camel)
        with patch.object(self.rc, 'drop_loot', return_value=[]):
            for mob in actors:
                mob.hp = 0
                self.rc.kill(mob, self.s.combat)
        self.assert_peace_after_death(actors[-1])
        self.assertTrue(all(not mob.alive for mob in actors))
        row = self.manager._read(self.room.caravan_cell)
        self.assertEqual(row['ready_at'], 1700000000. + caravans.COOLDOWN)

    async def test_melee_xp_failure_still_finishes_last_guard_death(self):
        guard = next(mob for mob in self.rc.mobs.values() if not mob.caravan_camel)
        guard.cell = 100
        guard.target = self.s.combat
        self.last_actor(guard)
        with patch.object(combat, 'RNG', random.Random(7)), \
             patch.object(combat, 'roll', return_value=True), \
             patch.object(self.rc, 'melee_damage', return_value=(1, 0)), \
             patch.object(self.rc, 'drop_loot', return_value=[]), \
             patch.object(self.s.combat, 'award_xp', side_effect=RuntimeError('XP unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'XP unavailable'):
                self.s.combat.strike_now(guard, None, (1, 1), None, 0)
        self.assert_peace_after_death(guard)

    async def test_ranged_xp_failures_finish_primary_and_collateral_deaths_and_spend_round(self):
        camel = self.last_actor()
        other = self.camels[1]
        other.alive, other.hp, other.sp = True, 1, 0
        other.spit_target = self.s.combat
        self.room.npcs[other.eid] = rooms.NPC(other.cell, other.type_id, world.MOB)
        gun = self.fixture.loaded_gun(self.s)
        weapon = combat.Weapon(num_shots=1, dmin=1, dmax=1, opt_lo=1, opt_hi=2,
                               max_range=5, piercing=1, cone=.001, crit=0,
                               skill=combat.progression.SHOOTING, spec=None)
        def lethal_burst(shooter, target, hexcell, weapon, live, others, **kwargs):
            self.assertTrue(camel.apply_damage(1, 0))
            self.assertTrue(other.apply_damage(1, 0))
            others.append((other, 1, 0, True, 1))
            self.rc.hit_landed(self.s.combat, camel)
            return 1, 0, 1, True
        with patch.object(self.rc, 'burst', side_effect=lethal_burst), \
             patch.object(self.rc, 'drop_loot', return_value=[]), \
             patch.object(self.rc, 'settle_xp', side_effect=RuntimeError('reward unavailable')), \
             patch.object(self.s.combat, 'award_xp', side_effect=RuntimeError('XP unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'reward unavailable'):
                self.s.combat.fire_now(gun['uniq'], camel, None, weapon, 0, rounds=1)
        self.assert_peace_after_death(camel)
        self.assertFalse(other.alive)
        self.assertNotIn(other.eid, self.room.npcs)
        self.assertEqual(self.store.item(gun['uniq'])['ammo_count'], 7)

    async def test_death_reward_failure_still_notifies_peace_immediately(self):
        camel = self.last_actor()
        camel.hp = 0
        with patch.object(self.rc, 'drop_loot', return_value=[]), \
             patch.object(self.rc, 'settle_xp', side_effect=RuntimeError('reward unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'reward unavailable'):
                self.rc.kill(camel, self.s.combat)
        self.assert_peace_after_death(camel)

    async def test_saved_stamina_is_capped_without_healing_a_damaged_camel(self):
        camel = self.camels[0]
        slot = self.room.caravan_state['slots'][camel.caravan_slot]
        for saved, expected in ((1500, 350), (125, 125), (0, 0)):
            slot.update(hp=123, sp=saved)
            self.rc.mobs[camel.eid] = mobs.Mob(camel.eid, camel.type_id, camel.cell)
            self.manager.bind_combat(self.rc)
            restored = self.rc.mobs[camel.eid]
            self.assertEqual((restored.hp, restored.sp, restored.sp_max), (123, expected, 350))

if __name__=='__main__':
    run_cases(CamelSpit)
