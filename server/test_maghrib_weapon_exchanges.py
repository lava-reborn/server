"""Original Joe exchanges: native patrol loot, personal-token separation and real guns.

Travel and victories are fixtures; the complete ordinary-token payment is
obtained through actual patrol death/loot/pickup. Source profiles remain the
original archived Wiki values, with the shared player accuracy preparation.
"""
import json
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

import barter
import boundary_world
import combat
import craft
import eden_shop
import encounters
import gold_trade
import inventory
import items
import maghrib_tokens
import mail
import mobs
import ufo_patrols
import quests
import restore_policy
import world
from test_source_chains import SourceChains
from testkit import run_cases


OFFERS=((225,50,26087,1,6,'12-й калибр'),
        (226,80,25556,5,10,'9мм НАТО'),
        (227,200,25145,4,16,'7.62х54R'),
        (228,120,25851,3,10,'7.62х54R'),
        (229,150,25335,2,14,'5.56х45мм НАТО'))


class MaghribWeaponExchanges(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=SourceChains.asyncSetUp
    asyncTearDown=SourceChains.asyncTearDown
    visit=SourceChains.visit
    level=SourceChains.level
    npc=SourceChains.npc
    walk_to=SourceChains.walk_to
    take=SourceChains.take
    finish=SourceChains.finish

    def begin(self):
        self.level(8);self.visit(37)
        qid=self.take(222,106);self.visit(62);self.finish(qid,103)
        qid=self.take(223,103);self.finish(qid,103)

    def patrol_tokens(self,count):
        loc,kind=ufo_patrols.SITE,98
        self.visit(loc);rc=self.s.room.combat
        actor=next(m for m in rc.mobs.values() if m.type_id==kind)
        for mob in list(rc.mobs.values()):
            if mob is not actor and mob.alive:
                mob.hp=0;rc.kill(mob,self.s.combat)
        before=self.s.inv.bag_pieces().get(286,0)
        for i in range(count):
            if not actor.alive:
                actor.away=False;rc.respawn(actor)
            actor.hp=0;rc.kill(actor,self.s.combat);rc.materialize_loot(actor)
            bag=rc.loot.get(actor.cell);self.assertIsNotNone(bag)
            rows=[dict(self.store.item(u)) for u in list(bag.uniqs)]
            tokens=[r for r in rows if r['type_id']==286]
            self.assertEqual(len(tokens),1)
            self.assertEqual(tokens[0]['count'],1)
            self.assertFalse(any(r['type_id']==60027 for r in rows))
            self.walk_to(actor.cell)
            self.s.combat.open_loot(dict(target=actor.cell));self.s.writer.frames.clear()
            self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(tokens[0])))
            self.assertEqual([p['res']for c,p in self.s.writer.frames if c=='cmdAck'],[0])
        self.assertEqual(self.s.inv.bag_pieces().get(286,0),before+count)

    async def test_native_patrol_tokens_pay_repeatable_exchanges_without_daily_limit_or_replay(self):
        self.begin()
        pending={t:self.take(t,103)for t,*_ in OFFERS}
        money=self.store.money(self.s.char_id)
        for qt,num,gun,*_ in OFFERS:
            # Hand in each paid batch before farming the next. The native
            # 150 g token and carry limit still apply; 600 at once is 90 kg.
            self.patrol_tokens(num);self.visit(62)
            xp=[tuple(s)for s in self.s.char.skill], [tuple(s)for s in self.s.char.spec]
            self.finish(pending[qt],103)
            self.assertEqual(self.s.inv.bag_pieces().get(286,0),0)
            self.assertEqual(self.s.inv.bag_pieces().get(gun,0),1)
            self.assertTrue(self.s.quest_available(quests.get(qt)))
            self.assertFalse(self.s.counts_daily(quests.get(qt)))
            self.s.writer.frames.clear()
            self.s.cmd_q_co(dict(mob=self.npc(103),q_id=pending[qt],obj_idx=0))
            self.assertNotEqual([p['res']for c,p in self.s.writer.frames if c=='cmdAck'],[0])
            self.assertEqual(self.s.inv.bag_pieces().get(gun,0),1)
            self.assertEqual(([tuple(s)for s in self.s.char.skill],[tuple(s)for s in self.s.char.spec]),xp)
            again=self.take(qt,103)
            self.s.writer.frames.clear()
            self.s.cmd_q_co(dict(mob=self.npc(103),q_id=again,obj_idx=0))
            self.assertNotEqual([p['res']for c,p in self.s.writer.frames if c=='cmdAck'],[0])
            self.s.inv.give_pieces(286,num)
            self.finish(again,103)
            self.assertEqual(self.s.inv.bag_pieces().get(286,0),0)
            self.assertEqual(self.s.inv.bag_pieces().get(gun,0),2)
            # Banking the paid rewards is fixture setup, keeping the real
            # carry limit meaningful while the next token batch is farmed.
            self.store.db.execute('UPDATE items SET slot=? WHERE char_id=? AND type_id=?',
                                  (inventory.BANK,self.s.char_id,gun))
            self.store.db.commit()
        self.assertEqual(self.store.money(self.s.char_id),money)
        self.s.char.save(self.store);self.s.load_character(self.s.char_id)
        self.assertTrue(all(self.s.quest_available(quests.get(t))for t,*_ in OFFERS))
        self.assertEqual(quests.given_by(103).count(224),1)
        self.assertNotIn(230,quests.given_by(103))

    async def test_four_actual_ufo_patrol_deaths_each_yield_one_ordinary_token_without_a_quest(self):
        self.level(17);self.visit(ufo_patrols.SITE)
        rc=self.s.room.combat
        guards=[m for m in rc.mobs.values() if m.type_id==98]
        self.assertEqual(len(guards),4)
        with patch.object(combat.effects,'multiplier',return_value=3):
            for mob in guards:
                mob.hp=0;rc.kill(mob,self.s.combat)
            for mob in guards:
                rc.materialize_loot(mob)
                bag=rc.loot.get(mob.cell);self.assertIsNotNone(bag)
                rows=[dict(self.store.item(u))for u in list(bag.uniqs)]
                tokens=[r for r in rows if r['type_id'] in (286,60027)]
                self.assertEqual([(r['type_id'],r['count'])for r in rows],[(286,1)])
                self.walk_to(mob.cell);self.s.combat.open_loot(dict(target=mob.cell))
                self.s.writer.frames.clear();self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(tokens[0])))
                self.assertEqual([p['res']for c,p in self.s.writer.frames if c=='cmdAck'],[0])
                rc.materialize_loot(mob)  # Durable death replay cannot create another token.
        self.assertEqual(self.s.inv.bag_pieces().get(286),4)
        self.assertNotIn(60027,self.s.inv.bag_pieces())

    async def test_personal_festival_tokens_cannot_pay_an_ordinary_exchange(self):
        self.begin()
        pending={qt:self.take(qt,103) for qt in (224,225,226,227,228,229)}
        for _ in range(2):
            self.store.create_item(self.s.char_id,60027,**inventory.new_fields(60027,100))
        before=self.store.money(self.s.char_id)
        for qt,qid in pending.items():
            self.s.writer.frames.clear();self.s.cmd_q_co(dict(mob=self.npc(103),q_id=qid,obj_idx=0))
            self.assertNotEqual([p['res']for c,p in self.s.writer.frames if c=='cmdAck'],[0])
            self.assertNotIn(quests.get(qt).rew_obj[0],self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(60027),200)
        self.assertEqual(self.store.money(self.s.char_id),before)
        self.assertEqual(quests.get(224).wants(),[(286,30)])
        for qt,num,*_ in OFFERS:
            self.assertEqual(quests.get(qt).wants(),[(286,num)])
            self.assertTrue(all(not slot[2]for slot in quests.get(qt).objs))

    async def test_original_profiles_all_active_calibre_qualities_and_real_reload(self):
        self.level(17);self.visit(world.pack(6040,1763))
        for qt,num,gun,cls,level,calibre in OFFERS:
            si=items.params_of(gun)
            self.assertEqual((si['weapon_type'],si['need_skills'],si['premium']), (cls,[level],0))
            self.assertEqual(si['reload_time'],1500);self.assertEqual(si['reload_cost'],4)
            self.assertGreater(si['g_cost'],0);self.assertEqual(si['cost'],0)
            expected=items._calibre(dict(ammo_calibre=[calibre]))
            expected+= [items.SHOCK_ROUNDS[t] for t in list(expected) if t in items.SHOCK_ROUNDS and items.SHOCK_ROUNDS[t] not in expected]
            self.assertEqual(set(si['comp_array']),{t for t in expected if not items.ammunition_use_error(t)})
            self.assertIsNone(items.weapon_use_error(gun))
            row=self.s.inv.give_pieces(gun,1)[0]
            for ammo in expected:
                if items.ammunition_use_error(ammo):
                    # No new SB is created; model a pre-pause owned stack to
                    # verify that even grandfathered rounds cannot be loaded.
                    with self.assertRaises(ValueError):
                        self.s.inv.give_pieces(ammo,si['clip_size'])
                    fields=inventory.new_fields(ammo);root=fields.pop('root')
                    fields['count']=si['clip_size']
                    stack=self.store.create_item(self.s.char_id,ammo,root,**fields)
                else:
                    stack=self.s.inv.give_pieces(ammo,si['clip_size'])[0]
                self.store.update_item(row['uniq'],ammo_count=0,ammo_type=0)
                self.s.combat.ap=200;self.s.combat.recovery_until=0
                self.s.writer.frames.clear();self.s.inv.use_load(dict(obj=inventory.oid_of(row),target=inventory.oid_of(stack)))
                ack=[p['res']for c,p in self.s.writer.frames if c=='cmdAck']
                if items.ammunition_use_error(ammo):
                    self.assertNotEqual(ack,[0]);self.assertEqual(self.store.item(row['uniq'])['ammo_count'],0)
                else:
                    self.assertEqual(ack,[0],(gun,ammo))
                    timer=self.s.combat.reloading
                    callback,args=timer._callback,timer._args;timer.cancel();callback(*args)
                    self.assertEqual((self.store.item(row['uniq'])['ammo_type'],self.store.item(row['uniq'])['ammo_count']), (ammo,si['clip_size']))
                for owned in list(self.s.inv.rows()):
                    if owned['root']==items.AMMO:self.store.delete_item(owned['uniq'])
            self.store.delete_item(row['uniq'])

    async def test_every_enabled_mode_uses_the_common_accuracy_preparation_without_stat_rewrite(self):
        self.level(17);self.visit(world.pack(6040,1763))
        for qt,num,gun,cls,level,calibre in OFFERS:
            si=items.params_of(gun);snapshot={k:list(v)if isinstance(v,list)else v for k,v in si.items()}
            row=self.s.inv.give_pieces(gun,1)[0]
            ammo=next(t for t in si['comp_array']if items.params_of(t).get('g_cost',0)==0 and not items.ammunition_use_error(t))
            for mode,shots in enumerate(si['fire_mods']):
                if not shots:continue
                self.store.update_item(row['uniq'],slot=inventory.PRIMARY,ammo_type=ammo,ammo_count=si['clip_size'],cur_mode=mode)
                self.s.inv.refresh_gear(push=False);self.s.combat.ap=200;self.s.combat.recovery_until=0
                prepared=[];native=self.s.combat.prepare_weapon
                def capture(weapon,rounds,held):
                    result=native(weapon,rounds,held);prepared.append(result);return result
                self.s.writer.frames.clear()
                with patch.object(self.s.combat,'prepare_weapon',side_effect=capture):
                    self.s.combat.use_fire(dict(obj=inventory.oid_of(row),target='%08x'%self.s.live_cell()))
                self.assertEqual([p['res']for c,p in self.s.writer.frames if c=='cmdAck'],[0],(gun,mode))
                self.assertEqual(len(prepared),1);self.assertIsNotNone(prepared[0].accuracy_curve)
                self.assertEqual(prepared[0].spec,combat.SPEC_OF_WEAPON[cls])
                self.assertEqual(prepared[0].num_shots,shots)
                combat.Fighter.cancel_pending(self.s.combat)
            self.assertEqual(items.params_of(gun),snapshot)
            self.store.delete_item(row['uniq']);self.s.inv.refresh_gear(push=False)


class CurrentPatrolTokenSources(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc=json.loads((Path(__file__).resolve().parents[1]/'data/boundary_world.json').read_text(encoding='utf-8'))
        cls.patcher=patch.object(boundary_world,'manifest',return_value=cls.doc)
        cls.patcher.start();cls.clear()
    @staticmethod
    def clear():
        world._CACHE.clear()
        for f in (boundary_world.by_id,boundary_world.blocked_cells,boundary_world.regions):f.cache_clear()
    @classmethod
    def tearDownClass(cls):
        cls.patcher.stop();cls.clear()
    def test_all_five_reward_families_keep_no_npc_cashout_after_any_native_blueprint(self):
        families = {26087: ('shotgun_0_lvl_6', 13, 100),
                    25556: ('sub_machine_guns_0_lvl_10', 13, 800),
                    25851: ('rifle_0_lvl_10', 13, 1331),
                    25335: ('assault_rifle_0_lvl_14', 13, 2100),
                    25145: ('machine_gun_0_lvl_16', 14, 6500)}
        checked = set()
        for base, (stem, count, gold) in families.items():
            family = {t for t, (root, name) in items.catalogue().items()
                      if root == items.FIRE_ARM and (name == stem or name.startswith(stem + '_mod_'))}
            self.assertEqual(len(family), count)
            self.assertIn(base, family)
            for kind in sorted(family):
                with self.subTest(base=base, type_id=kind):
                    params = items.params_of(kind)
                    self.assertTrue(items.npc_buyback_forbidden(kind))
                    self.assertEqual((params['cost'], params['g_cost'], params['sell_mod'], params['exchang']),
                                     (0, gold, 0, 1))
                    self.assertEqual(gold_trade.afro_sale_unit(kind, params), 0)
                    for share in (gold_trade.NPC_SALE_SHARE, gold_trade.BASE_SALE_SHARE):
                        self.assertEqual(gold_trade.sale_unit(kind, params, share), 0)
                    self.assertEqual(eden_shop.unit_price(kind)[0], 0)
                    row = dict(uniq=kind, type_id=kind, root=items.FIRE_ARM, count=1,
                               brk=params['max_break_abs'], max_break_cur=params['max_break_abs'])
                    self.assertEqual(eden_shop.sale_price(row, 1)[0], 0)
                    self.assertTrue(barter.tradable(kind))
                    self.assertTrue(mail.postable(kind))
                    self.assertTrue(gold_trade.auctionable(kind))
                    self.assertGreater(inventory.repair_base_price(params), 0)
                    currency, price = restore_policy.quote(kind, params, params['max_break_abs'] // 2)
                    self.assertEqual(currency, 'gold')
                    self.assertGreater(price, 0)
                    self.assertFalse(combat.drops_on_death(kind))
                    if kind != base:
                        self.assertEqual(craft.mod_of(kind)[0], base)
                        self.assertTrue(craft.modified_weapon(kind))
            checked.update(family)
        self.assertEqual(len(checked), 66)

    def test_mauser_and_all_twelve_modifications_keep_their_separate_existing_policy(self):
        stem = 'pistols_0_lvl_2'
        family = {t for t, (root, name) in items.catalogue().items()
                  if root == items.FIRE_ARM and (name == stem or name.startswith(stem + '_mod_'))}
        self.assertEqual(len(family), 13)
        self.assertIn(25666, family)
        for kind in sorted(family):
            with self.subTest(type_id=kind):
                params = items.params_of(kind)
                self.assertFalse(items.npc_buyback_forbidden(kind))
                self.assertEqual((params['cost'], params['g_cost'], params['sell_mod'], params['exchang']),
                                 (0, 30, 1, 1))
                self.assertEqual(gold_trade.sale_unit(kind, params), 10500)
                self.assertEqual(eden_shop.unit_price(kind), (30, True))
                self.assertTrue(barter.tradable(kind))
                self.assertTrue(mail.postable(kind))
                self.assertTrue(gold_trade.auctionable(kind))
                self.assertFalse(combat.drops_on_death(kind))

    def test_all_current_authored_patrol_marks_and_ufo_radius_use_the_same_source_identity(self):
        checked=set()
        for key,row in self.doc['cells'].items():
            if not any(t==98 for cell,t in row['spawns']):continue
            cell=tuple(map(int,key.split(',')))
            record=encounters.patrol_at(*cell)
            if record is None:continue
            self.assertTrue(maghrib_tokens.is_patrol(record['id'],98),key)
            checked.add(record['id'])
        center=world.cell_of(ufo_patrols.SITE)
        for x in range(center[0]-10,center[0]+11):
            for y in range(center[1]-10,center[1]+11):
                if ufo_patrols.covers(x,y):
                    self.assertTrue(maghrib_tokens.is_patrol(world.location_at(x,y),98),(x,y))
        self.assertGreater(len(checked),3000)
        self.assertTrue(maghrib_tokens.is_patrol(ufo_patrols.SITE,98))
    def test_original_wiki_linker_and_extractor_regenerate_the_five_native_profiles(self):
        data=Path(__file__).resolve().parents[1]/'data'
        with patch.object(sys,'path',[str(data)]+sys.path):
            import wiki_common, wiki_links, wiki_extract
        objects=wiki_common.load_objects();catalogue=wiki_links.Catalogue(objects)
        pages=json.loads((data/'wiki/pages.json').read_text(encoding='utf-8'))
        links=json.loads((data/'wiki_links.json').read_text(encoding='utf-8'))
        classes={26087:'shotgun',25556:'sub_machine_guns',25145:'machine_gun',25851:'rifle',25335:'assault_rifle'}
        for qt,num,gun,cls,level,calibre in OFFERS:
            record=items.wiki()[gun];title=record['name_ru']
            manual=wiki_links.link_manual(catalogue,title)
            self.assertEqual(len(manual),1);self.assertEqual(manual[0]['type_ids'],[gun])
            self.assertIn(title,links['by_type'][str(gun)])
            self.assertIn(manual[0],links['pages'][title]['links'])
            text=pages[title]['wikitext']
            tables=[t for t in (wiki_extract.typed_table(x)for x in wiki_common.parse_tables(text))if t]
            wiki_extract.repair_cells(title,tables)
            facts,price=wiki_extract.bullets_of(text)
            choice=wiki_extract.pick_column(tables,'A')
            rebuilt,_=wiki_extract.build_si(objects[gun][0],tables,facts,price,choice,'A',classes[gun])
            if not rebuilt.get('ammo_calibre'):
                rebuilt['ammo_calibre']=wiki_extract.section_calibres(wiki_extract.lists_of(text))
            self.assertEqual(rebuilt['ammo_calibre'],[calibre])
            for key,value in rebuilt.items():
                self.assertEqual(record.get(key),value,(gun,title,key))

    def test_exact_one_without_scanner_or_quest_and_existing_grey_gate_is_not_bypassed(self):
        st=mobs.stats(98)
        for scanner in (1,3):
            drops=mobs.loot_for(st,random.Random(17),{286,60027},loc_id=ufo_patrols.SITE,
                               killer_level=st.level,multiplier=scanner,scanner_multiplier=scanner)
            self.assertEqual([(t,n)for t,n in drops if t in (286,60027)],[(286,1)])
        self.assertEqual(mobs.loot_for(st,random.Random(17),(),loc_id=ufo_patrols.SITE,
                                     killer_level=st.level+5),[])
        loc,kind=world.pack(5993,1720),305
        self.assertEqual(mobs.loot_for(mobs.stats(kind),random.Random(17),(),loc_id=loc,killer_level=20),[])
    def test_camp_interiors_unknown_source_and_other_boss_type_do_not_gain_ordinary_tokens(self):
        for loc,kind in ((85,98),(87,98),(615,98),(None,98),(-1,98),(ufo_patrols.SITE,301),
                         (ufo_patrols.SITE,99)):
            self.assertFalse(maghrib_tokens.is_patrol(loc,kind),(loc,kind))
        # The replacement is idempotent and removes any duplicate legacy roll.
        self.assertEqual(maghrib_tokens.patrol_loot([(286,3),(60027,2)],ufo_patrols.SITE,98),[(286,1)])


if __name__=='__main__':
    run_cases(MaghribWeaponExchanges,CurrentPatrolTokenSources)
