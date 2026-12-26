"""Emitter projectiles: native actions, resolver, magazine and reload snapshots.

Hits are centred and critical outcomes controlled to separate accounting from
random accuracy. Damage still passes through real prepare/burst/armour/SP APIs.
"""
import copy
import random
import unittest
from unittest.mock import patch

import combat
import inventory
import items
import mobs
import progression
from test_release_battle import BattleFixes
from testkit import run_cases


class MaximumRoll(random.Random):
    def randint(self, lo, hi):
        return hi


class EmitterAccounting(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture=BattleFixes();await self.fixture.asyncSetUp()
        self.s=self.fixture.players[0];self.f=self.s.combat
        self.store=self.fixture.store;self.rc=self.fixture.rc;self.frames=self.s.writer.frames
        ch=self.s.character()
        for skill in ch.skill:skill[0]=20
        ch.attrib[progression.INTELLECT]=0
        for spec in ch.spec:spec[0]=5
        ch.recalc()
        self.s.pos=0
        self.mob=mobs.Mob(990,1,3)
        self.mob.stats=copy.copy(self.mob.stats)
        self.mob.stats.level=ch.level
        self.mob.stats.armor=0
        self.mob.stats.hp_max=self.mob.stats.sp_max=100000
        self.rc.mobs[self.mob.eid]=self.mob
        self.enterContext(patch.object(combat,'RNG',MaximumRoll(37)))
        self.enterContext(patch.object(combat,'bullet_offset',return_value=0))
        self.enterContext(patch.object(self.rc,'ranged_critical',return_value=False))
        self.enterContext(patch.object(self.rc,'bodies',return_value={}))
        self.mob.hp=self.mob.sp=100000
        self.weapon=None

    async def asyncTearDown(self):
        await self.fixture.asyncTearDown()

    def gun(self, kind=1570, mode=0, ammo=10):
        if self.weapon is not None:self.store.delete_item(self.weapon['uniq'])
        row=self.s.inv.give_pieces(kind,1)[0]
        self.store.update_item(row['uniq'],slot=inventory.PRIMARY,ammo_type=6190,
                               ammo_count=ammo,cur_mode=mode,brk=10000)
        self.weapon=dict(self.store.item(row['uniq']))
        self.f.ap=200;self.f.recovery_until=0
        self.frames.clear()
        return self.weapon

    def start(self):
        self.f.use_fire(dict(obj=inventory.oid_of(self.weapon),target='1%08x'%self.mob.eid))
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
        self.assertIsNotNone(self.f.aim)
        handle=self.f.aim
        saved=handle._callback,handle._args
        handle.cancel()
        return saved

    def finish(self,saved):
        saved[0](*saved[1])

    def impacts(self):
        return [(p['dmg'],p['sdmg'],p['crit']) for c,p in self.frames
                if c=='faHit' and p['target']==self.mob.eid]

    async def test_native_modes_spend_one_battery_per_three_rays(self):
        for mode,cost in enumerate((1,2,3)):
            for ammo in range(1,11):
                with self.subTest(mode=mode,ammo=ammo):
                    row=self.gun(mode=mode,ammo=ammo)
                    self.mob.hp=self.mob.sp=100000
                    saved=self.start();self.finish(saved)
                    spent=min(cost,ammo)
                    shots=3*spent
                    self.assertEqual(next(p['num_shots'] for c,p in self.frames if c=='faAim'),shots)
                    self.assertEqual(len([1 for c,p in self.frames if c=='faShot']),2*shots)
                    self.assertEqual(len(self.impacts()),shots)
                    self.assertEqual(self.store.item(row['uniq'])['ammo_count'],ammo-spent)
                    own=[p['ammo_count'] for c,p in self.frames if c=='ss_di_firearm']
                    self.assertEqual(own[-1],ammo-spent)
                    self.assertEqual(self.f.ap,200-(11,20,30)[mode])
                    before=self.store.item(row['uniq'])['ammo_count']
                    self.finish(saved)
                    self.assertEqual(self.store.item(row['uniq'])['ammo_count'],before)

    async def test_m249_first_pair_resyncs_late_observer_even_with_short_magazine(self):
        target, observer = self.fixture.players[1:]
        target.pos = 8
        for mode, ammo, shots, cost in ((1, 100, 7, 32), (2, 100, 9, 39), (2, 7, 7, 39)):
            with self.subTest(mode=mode, ammo=ammo):
                row = self.gun(25022, mode, ammo)
                self.store.update_item(row['uniq'], ammo_type=items.params_of(25022)['comp_array'][0])
                target.writer.frames.clear()
                observer.writer.frames.clear()
                players = self.fixture.room.players
                players.pop(observer)
                req = dict(obj=inventory.oid_of(row), target='1%08x' % target.pid)
                for _ in range(100):
                    self.f.use_fire(req)
                players[observer] = True
                timer = self.f.aim
                callback, args = timer._callback, timer._args
                timer.cancel()
                with patch.object(self.rc, 'resolve', return_value=(
                        [(('faMiss', dict(x=1, y=1)), []) for _ in range(shots)], {})):
                    callback(*args)
                for seat in self.fixture.players:
                    frames = seat.writer.frames
                    aims = [p['num_shots'] for c, p in frames if c == 'faAim']
                    self.assertEqual(aims, [] if seat is observer else [shots])
                    packets = [p for c, p in frames if c == 'faShot']
                    self.assertEqual([p['status'] for p in packets], [1, 0] * shots)
                    self.assertEqual([p.get('num_shots') for p in packets],
                                     [shots] + [None] * (2 * shots - 1))
                self.assertEqual(self.f.ap, 200 - cost)
                self.assertEqual(self.store.item(row['uniq'])['ammo_count'], ammo - shots)

    async def test_repeated_attack_and_cancel_do_not_double_spend_or_pay_abandoned_aim(self):
        row=self.gun(mode=2)
        saved=self.start();timer=self.f.aim
        self.f.use_fire(dict(obj=inventory.oid_of(row),target='000000001'))
        self.assertIs(self.f.aim,timer)
        self.finish(saved);self.finish(saved)
        self.assertEqual(self.store.item(row['uniq'])['ammo_count'],7)
        row=self.gun(mode=2)
        saved=self.start()
        combat.Fighter.cancel_pending(self.f,notify=True)
        self.finish(saved)
        self.assertEqual(self.store.item(row['uniq'])['ammo_count'],10)
        self.assertEqual(self.impacts(),[])

    async def test_ammo_revalidated_after_aim_no_free_projectiles(self):
        row=self.gun(mode=2,ammo=10)
        saved=self.start()
        self.store.update_item(row['uniq'],ammo_count=2)
        self.finish(saved)
        self.assertEqual(len(self.impacts()),6)
        self.assertEqual(self.store.item(row['uniq'])['ammo_count'],0)
        self.assertEqual(len([1 for c,p in self.frames if c=='faShot']),18)

    async def test_reload_uses_actual_remaining_and_store_reopen_keeps_magazine(self):
        row=self.gun(mode=2)
        self.finish(self.start())
        stack=self.s.inv.give_pieces(6190,20)[0]
        self.f.recovery_until=0
        self.s.inv.use_load(dict(obj=inventory.oid_of(row),target=inventory.oid_of(stack)))
        timer=self.f.reloading;self.assertIsNotNone(timer)
        saved=timer._callback,timer._args;timer.cancel();self.finish(saved);self.finish(saved)
        self.assertEqual(self.store.item(row['uniq'])['ammo_count'],10)
        self.assertEqual(self.store.item(stack['uniq'])['count'],17)
        fresh=inventory.Inventory(self.s,self.store)
        self.assertEqual(next(r for r in fresh.rows() if r['uniq']==row['uniq'])['ammo_count'],10)
        self.assertEqual(next(r for r in fresh.rows() if r['uniq']==stack['uniq'])['count'],17)

    async def test_fixed_shotgun_damage_each_real_ray_and_both_resource_bars(self):
        for armor,stamina in ((0,0),(100000,100000)):
            self.mob.stats.armor=armor
            for mode,(damage,shots) in enumerate(((300,3),(250,6),(200,9))):
                row=self.gun(mode=mode)
                self.mob.hp,self.mob.sp=100000,stamina
                self.finish(self.start())
                self.assertEqual(self.impacts(),[(damage,0,0) if not armor else (0,damage,0)]*shots)
                self.assertEqual((100000-self.mob.hp,stamina-self.mob.sp),
                                 (damage*shots,0) if not armor else (0,damage*shots))

    async def test_pistol_native_bounds_optimal_floor_and_critical_is_not_double_hp(self):
        self.mob.cell=3
        for critical in (False,True):
            row=self.gun(kind=1569)
            self.mob.hp,self.mob.sp=100000,100000 if critical else 0
            with patch.object(self.rc,'ranged_critical',return_value=critical):
                self.finish(self.start())
            self.assertEqual(self.impacts(),[(600,600 if critical else 0,int(critical))])
            self.assertEqual(self.store.item(row['uniq'])['ammo_count'],9)
        # Same approved base range200..600: native optimal floor400, tail0.7
        # outside the optimal band. No second amplifier is introduced here.
        for distance,expected in ((1,200),(3,400),(7,140)):
            self.mob.cell=distance
            row=self.gun(kind=1569)
            self.mob.hp,self.mob.sp=100000,0
            with patch.object(combat.RNG,'randint',side_effect=lambda lo,hi:lo):
                self.finish(self.start())
            self.assertEqual(self.impacts(),[(expected,0,0)])

    def test_only_public_emitter_changes_ordinary_shotgun_and_private_template_keep_shell(self):
        emitter=items.params_of(1570)
        self.assertEqual(combat.pull(emitter,2,4),(9,3))
        private=dict(emitter,type=999999)
        self.assertEqual(combat.pull(private,2,4),(9,1))
        ordinary=items.params_of(25899)
        self.assertEqual(combat.pull(ordinary,0,4),(ordinary['fire_mods'][0],1))


if __name__=='__main__':
    run_cases(EmitterAccounting)
