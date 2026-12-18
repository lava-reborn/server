"""Authoritative gram limits: actual purchases/loot, gear refresh and quest guard."""
import os
import logging
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
os.environ.pop("LAVA_DB_URL", None)
os.environ["LAVA_DB"] = ":memory:"
import accounts
import combat
import inventory
import items
import progression
import sets
logging.disable(logging.CRITICAL)
import server
from testkit import run_cases


class SetCapacity(unittest.TestCase):
    def test_capacity_matches_cards_and_stacks_with_strength_and_residence(self):
        ladder = {8: (2, 3, 4), 10: (5, 7, 9), 12: (10, 13, 16), 13: (13, 17, 21),
                  14: (17, 22, 27), 16: (27, 34, 41), 17: (33, 42, 51), 18: (40, 50, 60)}
        for sid, record in sets.SETS.items():
            with self.subTest(sid=sid):
                expected = dict(zip("APG", ladder.get(record["level"], ()))).get(record["variant"], 0)
                if sid == 11111:
                    expected = 9  # Zuberi mirrors the full level 10 G set.
                self.assertEqual(sets.frame(sid).get("bonus_5_carry_kg", 0), expected)
                rows = [dict(type_id=record["members"][name], root=items.WEAR, slot=slot, brk=1)
                        for name, slot in zip(sets.SLOTS, inventory.SET_SLOTS)]
                ch = progression.Character()
                ch.premium = 1
                for outfit, kg in ((rows, expected), (rows, expected), (rows[:4], 0),
                                   (rows[:4] + [dict(rows[4], brk=0)], 0), ([], 0)):
                    ch.set_gear(inventory.gear_bonus(outfit))
                    base = (30 + 2 * ch.attr(progression.STRENGTH)) * 1000 + 25000
                    self.assertEqual(ch.rp_info()["max_weight"], base + kg * 1000)

    def test_mixed_variants_do_not_grant_capacity(self):
        parts = list(sets.SETS[11185]["members"].values())
        parts[-1] = sets.SETS[11187]["members"]["boots"]
        self.assertEqual(sets.outfit_capacity(parts), 0)
        self.assertEqual(sets.outfit_capacity([parts[0]] * 5), 0)
        self.assertEqual(sets.outfit_capacity(list(sets.SETS[11111]["members"].values())), 9000)
        quest = list(sets.SETS[11111]["members"].values())
        quest[-1] = sets.SETS[11184]["members"]["boots"]
        self.assertEqual(sets.outfit_capacity(quest), 0)


class Fighter(combat.Fighter):
    rc = None


class CarryWeight(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(":memory:")
        self.addCleanup(self.store.close)
        account, _ = self.store.register("weight", "test-only")
        cid, _ = self.store.create_character(account, "Weight", 0, "1")
        self.ch = progression.Character.load(self.store, cid)
        self.ch.afro = 100000
        self.frames = []
        self.s = NS(char_id=cid, pid=1, room=None, pos=0, character=lambda: self.ch,
                    send=lambda cmd, **p: self.frames.append((cmd, p)),
                    send_player_info=lambda: None, push_vitals=lambda: None,
                    push_stats=lambda **kw: self.frames.append(("rp_info", self.ch.rp_info())),
                    answer=lambda _: None)
        self.inv = self.s.inv = inventory.Inventory(self.s, self.store)
        self.inv.push_look = lambda *_: None
        self.f = self.s.combat = Fighter(self.s)
        self.inv.trade = inventory.TradeSession(1, 1200, 102)

    def make(self, type_id, count=1, slot=inventory.BAG, owner=None):
        fields = inventory.new_fields(type_id, count)
        root = fields.pop("root")
        fields["slot"] = slot
        return self.store.create_item(self.s.char_id if owner is None else owner,
                                      type_id, root, **fields)

    def fill_to(self, grams):
        rest = grams - self.inv.total_weight()
        # Real 75 g medicine plus 4 g ammunition represents any large gram count.
        meds = next(n for n in range(4) if (rest-75*n) % 4 == 0)
        for _ in range(meds):
            self.make(6043)
        rounds = (rest-75*meds)//4
        while rounds:
            n = min(5000, rounds)
            self.make(6106, n)
            rounds -= n
        self.assertEqual(self.inv.total_weight(), grams)

    def buy(self):
        self.frames.clear()
        with patch.object(items, "stock_for", return_value=[6106]):
            self.inv.buy(dict(obj="0", param="1"), inventory.UPD_BUY)
        return [p["res"] for cmd,p in self.frames if cmd == "cmdAck"]

    def test_purchase_matches_advertised_40_54_and_premium_grams(self):
        for strength, premium, expired in ((5,0,False),(12,0,False),
                                           (12,1,False),(12,2,False),(12,1,True)):
            with self.subTest(strength=strength,premium=premium,expired=expired):
                for row in self.inv.rows():
                    self.store.delete_item(row["uniq"])
                self.ch.attrib[progression.STRENGTH] = strength
                self.ch.premium = premium
                self.ch.premium_until = time.time() + (-60 if expired else 3600)
                limit = self.ch.rp_info()["max_weight"]
                self.assertEqual(self.inv.carry_limit(),limit)
                self.fill_to(limit-3)  # one 4 g round exceeds by exactly 1 g
                snapshot = self.inv.rows(), self.inv.money()
                self.assertEqual(self.buy(),[inventory.RES_OVERLOAD])
                self.assertEqual((self.inv.rows(),self.inv.money()),snapshot)
                # Move one gram from the boundary using actual 75/4 g items.
                for row in self.inv.rows():
                    self.store.delete_item(row["uniq"])
                self.fill_to(limit-4)
                self.assertEqual(self.buy(),[inventory.RES_OK])
                self.assertEqual(self.inv.total_weight(),limit)
                self.assertEqual(self.buy(),[inventory.RES_OVERLOAD])

    def test_research_kit_needs_exactly_two_and_half_kilograms_and_never_charges_overload(self):
        for free, result in ((2499, inventory.RES_OVERLOAD), (2500, inventory.RES_OK)):
            with self.subTest(free=free):
                for row in self.inv.rows():
                    self.store.delete_item(row['uniq'])
                self.ch.afro = 500000
                self.store.set_money(self.s.char_id, 500000, 0)
                self.fill_to(self.inv.carry_limit() - free)
                before = self.inv.total_weight()
                self.frames.clear()
                with patch.object(items, 'stock_for', return_value=[1573]):
                    self.inv.buy(dict(obj='0', param=1), inventory.UPD_BUY)
                self.assertEqual([p['res'] for name, p in self.frames if name == 'cmdAck'], [result])
                bought = result == inventory.RES_OK
                self.assertEqual(self.inv.total_weight(), before + (2500 if bought else 0))
                self.assertEqual(self.store.money(self.s.char_id)[0], 250000 if bought else 500000)

    def test_pouch_and_strength_stack_refresh_and_removal_preserves_items(self):
        self.ch.attrib[progression.STRENGTH] = 12
        self.ch.spec[6][0] = 0
        pouch = self.make(3602,slot=inventory.BELT)  # +1 strength and +1 learned spec -> +2 strength, 700 g
        self.inv.refresh_gear()
        self.assertEqual(self.inv.carry_limit(),58000)
        self.assertEqual(self.frames[-1][1]["max_weight"],58000)
        self.fill_to(58000-4)
        self.assertEqual(self.buy(),[0])
        self.store.update_item(pouch["uniq"],slot=inventory.BAG)
        before = self.inv.rows()
        self.inv.refresh_gear()
        self.assertEqual(self.inv.carry_limit(),54000)
        self.assertEqual(self.frames[-1][1]["max_weight"],54000)
        self.assertEqual(self.inv.rows(),before)
        self.assertEqual(self.inv.total_weight(),58000)
        self.assertEqual(self.buy(),[inventory.RES_OVERLOAD])
        # Re-equipping restores the same limit; an unworn bank pouch adds neither weight nor strength.
        self.store.update_item(pouch["uniq"],slot=inventory.BANK)
        self.inv.refresh_gear()
        self.assertEqual((self.inv.carry_limit(),self.inv.total_weight()),(54000,57300))
        self.store.update_item(pouch["uniq"],slot=inventory.BELT)
        self.inv.refresh_gear()
        self.assertEqual((self.inv.carry_limit(),self.inv.total_weight()),(58000,58000))

    def test_all_pouches_add_linked_attributes_without_changing_base_stats(self):
        base = list(self.ch.attrib)
        for spec in self.ch.spec:
            spec[0] = 2
        for type_id in sorted(set(items.GOLD_POUCHES) | set(items.GOLD_POUCHES.values())):
            with self.subTest(type_id=type_id):
                pouch = self.make(type_id, slot=inventory.BELT)
                declared = inventory.item_bonus(items.params_of(type_id))
                expected = list(declared["attribs"])
                for spec, value in enumerate(declared["specs"]):
                    attr = progression.SPEC_ATTRIB[spec]
                    if attr is not None:
                        expected[attr] += value
                for _ in range(3):
                    self.inv.refresh_gear()
                    self.assertEqual(self.ch.bonus_attribs, expected)
                    self.assertEqual(self.ch.attrib, base)
                    self.assertEqual([self.ch.spec_level(i) for i in range(progression.SPECS)],
                                     [2 + n for n in declared["specs"]])
                self.ch.save(self.store)
                restored = progression.Character.load(self.store, self.s.char_id)
                self.assertEqual(restored.attrib, base)
                self.assertEqual(restored.bonus_attribs, [0] * progression.ATTRIBS)
                restored.set_gear(inventory.gear_bonus(self.inv.rows(), restored))
                self.assertEqual(restored.bonus_attribs, expected)
                self.store.update_item(pouch["uniq"], slot=inventory.BAG)
                self.inv.refresh_gear()
                self.assertEqual(self.ch.bonus_attribs, [0] * progression.ATTRIBS)
                self.assertEqual(self.ch.bonus_specs, [0] * progression.SPECS)
                self.assertEqual(self.ch.attrib, base)

    def test_admin_spec_changes_recount_worn_pouch_without_re_equipping(self):
        self.make(3602, slot=inventory.BELT)
        self.s.nick = "Weight"
        self.ch.set_spec(6, 0)
        self.inv.refresh_gear()
        self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 2)
        with patch.object(server, "STORE", self.store):
            server.Session.admin_spec(self.s, 6, -1)
            self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 1)
            server.Session.admin_spec(self.s, 6, 0)
            self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 2)
            server.Session.admin_progress(self.s, "stat", dict(spec=6, level=-1))
            self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 1)
            server.Session.admin_progress(self.s, "stat", dict(spec=6, level=0))
            self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 2)

    def test_unlearned_spec_does_not_grant_a_linked_attribute(self):
        self.make(3602, slot=inventory.BELT)
        self.ch.spec[6][0] = -1
        self.inv.refresh_gear()
        self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 1)
        self.assertEqual(self.ch.spec_level(6), -1)
        self.ch.spec[6][0] = 0
        self.inv.refresh_gear()
        self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 2)
        self.assertEqual(self.ch.spec_level(6), 1)
        self.ch.spec[6][0] = -1
        self.inv.refresh_gear()
        self.assertEqual(self.ch.bonus_attribs[progression.STRENGTH], 1)

    def loot(self, rows, code):
        bag = combat.LootBag(0,[r["uniq"] for r in rows])
        self.s.loc = NS(width=20, height=20)
        self.s.pos = 0
        self.f.loot = 0
        self.f.rc = NS(loot={0:bag}, close_bag=lambda _: None)
        self.frames.clear()
        self.assertTrue(self.f.ss_upd(dict(s_status=str(code),obj=inventory.oid_of(rows[0]))))
        return [p["res"] for cmd,p in self.frames if cmd == "cmdAck"], bag

    def test_single_and_all_loot_above_old_50kg_limit_and_exact_boundary(self):
        self.ch.attrib[progression.STRENGTH] = 12
        for code in (1,3):
            with self.subTest(code=code):
                for row in self.inv.rows():
                    self.store.delete_item(row["uniq"])
                self.fill_to(54000-3)
                row = self.make(6106,owner=combat.LOOT_OWNER)
                result,bag = self.loot([row],code)
                self.assertEqual(result,[inventory.RES_OVERLOAD])
                self.assertEqual(bag.uniqs,[row["uniq"]])
                self.assertEqual(self.store.item(row["uniq"])["char_id"],combat.LOOT_OWNER)
                for carried in self.inv.rows():
                    self.store.delete_item(carried["uniq"])
                self.fill_to(54000-4)
                result,bag = self.loot([row],code)
                self.assertEqual(result,[0])
                self.assertEqual(bag.uniqs,[])
                self.assertEqual(self.inv.total_weight(),54000)

    def test_take_all_is_atomic_for_combined_weight(self):
        self.fill_to(40000-4)
        rows = [self.make(6106,owner=combat.LOOT_OWNER) for _ in range(2)]
        result,bag = self.loot(rows,3)
        self.assertEqual(result,[inventory.RES_OVERLOAD])
        self.assertEqual(len(bag.uniqs),2)
        self.assertEqual(self.inv.total_weight(),39996)
        self.assertTrue(all(self.store.item(r["uniq"])["char_id"] == combat.LOOT_OWNER for r in rows))

    def test_quest_guard_uses_same_limit_and_subtracts_hand_in(self):
        self.ch.attrib[progression.STRENGTH] = 12
        self.fill_to(54000)
        self.assertTrue(server.Session.over_weight(self.s,[(6106,1)]))
        self.assertFalse(server.Session.over_weight(self.s,[(6106,1)],[(6106,1)]))
        self.assertFalse(server.Session.over_weight(self.s,[]))
        self.assertTrue(server.QUEST_ITEMS_PAST_WEIGHT)  # deliberate quest exception retained


if __name__ == "__main__":
    try:
        run_cases(SetCapacity, CarryWeight)
    finally:
        server.STORE.close()
