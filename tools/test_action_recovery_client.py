"""Execute committed-animation input guards and cleanup as emitted AVM1."""
import unittest

import test_combat_client as fixture
from avm_test import Arr
from testkit import run_cases


class ActionRecoveryClient(unittest.TestCase):
    def setUp(self):
        self.fx=fixture.CombatClient()
        self.fx.setUp()
        self.fx.env['lol']['core']['objects']['Item'].update(FIRE=4,LOAD=0)
        self.now=100
        self.timers=[]
        self.cleared=[]
        self.executed=[]
        self.location={}
        self.master=dict(currentLocation=self.location,gamer=dict(acManager=dict(
            autoFireTargetDead=lambda: self.executed.append('stop-auto'))))
        self.fx.env['getTimer']=lambda:self.now
        self.fx.env['setInterval']=lambda callback,delay:self.timers.append((callback,delay)) or len(self.timers)
        self.fx.env['clearInterval']=self.cleared.append
        self.fx.env['lol']['core']['Master']=dict(getInstance=lambda:self.master)
        self.global_=self.fx.env['_global']
        for function in self.fx.functions.values():
            function.closure.update(self.fx.env)

    def call(self,name,target,*args):
        return self.fx.call(name,target,*args)

    def confirm(self, owner, event='fire', res=0, actor=0, status=1):
        # Native ItemActivator releases successful FIRE only on its own
        # opening faShot or melee result, never on the initial cmdAck.
        owner['__bfBreakActionOrig'] = lambda: owner.update(coolDownBlock=False, useFireArm=False)
        owner.setdefault('useFireArm', True)
        def release(obj):
            self.call('__bfBreakAction', owner)
        if event == 'timeout':
            release(None)
            return
        if event == 'item':
            owner['__bfUseAckOrig'] = lambda obj: release(obj) if res or owner['useType'] != 4 else None
            self.call('__bfUseAck', owner, dict(param=dict(res=res)))
        elif event == 'melee':
            owner['__bfMeleeAckOrig'] = lambda obj: None if actor else release(obj)
            self.call('__bfMeleeAck', owner, dict(param=dict(id=actor)))
        else:
            owner['__bfFireAckOrig'] = lambda obj: release(obj) if not actor and status and owner['useFireArm'] else None
            self.call('__bfFireAck', owner, dict(param=dict(id=actor, status=status)))

    def test_installed_cmd_ack_releases_reload_after_acceptance_without_waiting_for_shot(self):
        from avm_test import execute
        self.call('__bfClearInput', None)
        import widescreen as w
        block = dict(coolDownBlock=True, useType=4, useFireArm=True)
        self.master['gamer']['itemActivator'] = block
        block['__actionAckOrig'] = lambda obj: self.executed.append('ack')
        block['__bfUseAckOrig'] = lambda obj: execute(w.fn_action_use_ack().assemble(), dict(this=block, obj=obj))
        gun = dict(oID=8)
        equip = self.master['gamer']['equipment'] = dict(primaryItem=gun, gamer=self.master['gamer'],
            loadPrimary=lambda: self.executed.append('reload'))
        self.call('__bfHoldReload', None, equip, gun, None)
        self.call('__bfUseAck', block, dict(param=dict(res=0)))
        self.assertEqual(self.executed, ['ack'])
        self.assertEqual(len(self.timers), 1)
        self.call('__bfDrainInput', None)
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed, ['ack', 'reload'])

    def test_busy_item_cannot_be_overwritten_by_other_controls(self):
        gamer = self.master['gamer']
        block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=3, gamer=gamer)
        equip = gamer['equipment'] = dict(gamer=gamer)
        from action_recovery_client import REQUESTS
        for index in (1,2,3,4,5,6,7,10,11,12,13):
            _, _, method, args = REQUESTS[index]
            owner = block if index < 8 else equip
            owner[method] = lambda *a: self.fail(method)
            self.call('__bfRequest' + str(index), owner, *([1] * len(args)))
        self.assertEqual(block['useType'], 3)
        self.assertFalse(self.timers)

    def test_control_waits_for_matching_ack_and_runs_once(self):
        from action_recovery_client import REQUESTS
        import widescreen as w
        from avm_test import execute
        for index in (1, 10, 11, 12, 13):
            with self.subTest(index=index):
                self.call('__bfClearInput', None)
                gamer = self.master['gamer']
                gun = dict(__className='FireArm', ammo_count=4, cur_mode=1)
                block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=3 if index == 1 else 4, gamer=gamer)
                block['__actionAckOrig'] = lambda obj: None
                block['__bfUseAckOrig'] = lambda obj: execute(w.fn_action_use_ack().assemble(), dict(this=block, obj=obj))
                equip = gamer['equipment'] = dict(gamer=gamer, primaryItem=gun)
                sent = []
                owner = block if index == 1 else equip
                method = REQUESTS[index][2]
                args = {1:(1, 42), 10:(gun,), 11:(2,)}.get(index, ())
                def send(*values):
                    sent.append(values)
                    block['coolDownBlock'] = True
                owner[method] = send
                self.call('__bfRequest'+str(index), owner, *args)
                self.call('__bfDrainInput', None)
                self.assertFalse(sent)
                self.call('__bfUseAck', block, dict(param=dict(res=0)))
                self.call('__bfDrainInput', None)
                self.call('__bfDrainInput', None)
                self.assertEqual(sent, [args])

    def test_pending_control_is_replaced_and_cannot_follow_a_swapped_weapon(self):
        self.call('__bfClearInput', None)
        gamer = self.master['gamer']
        block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=4)
        equip = gamer['equipment'] = dict(gamer=gamer, primaryItem=dict(oID=1), bag=dict(getItem=lambda oid: None),
            __bfEquipHealOrig=lambda: self.fail('superseded heal'),
            __bfEquipModeOrig=lambda mode: self.fail('wrong weapon'))
        self.call('__bfRequest12', equip)
        self.call('__bfRequest11', equip, 2)
        self.assertEqual(self.global_['__bfPendingInput']['method'], '__bfEquipModeOrig')
        equip['primaryItem'] = dict(oID=2)
        self.confirm(block)
        self.call('__bfDrainInput', None)
        self.assertIsNone(self.global_['__bfPendingInput'])

    def test_fire_after_move_during_prior_ack_is_one_new_input(self):
        self.call('__bfClearInput', None)
        gamer = self.master['gamer']
        block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=4, gamer=gamer)
        gamer['equipment'] = dict(primaryItem=dict(__className='FireArm', ammo_count=5))
        sent = []
        block['__bfRequestFireOrig'] = lambda *args: sent.append(args)
        self.call('__bfRequest0', dict(__bfRequestMoveOrig=lambda *args: None), 10, False)
        for _ in range(10):
            self.call('__bfRequest1', block, 1, 42)
        self.assertFalse(sent)
        self.confirm(block)
        self.call('__bfDrainInput', None)
        self.call('__bfDrainInput', None)
        self.assertEqual(sent, [(1, 42)])

    def test_unload_and_mode_remove_only_unsent_listener(self):
        for index, method, handler in ((10,'__bfEquipUnloadOrig','firearmUnLoaded'),
                                       (11,'__bfEquipModeOrig','applyChangeFireMode')):
            for delayed in (False, True):
                for sent in (False, True):
                    self.call('__bfClearInput', None)
                    self.now = 100
                    gamer = self.master['gamer']
                    block = gamer['itemActivator'] = dict(coolDownBlock=False)
                    removed = []
                    gamer['removeEventListener'] = lambda event, obj, fn: removed.append((event,fn))
                    equip = gamer['equipment'] = dict(gamer=gamer, primaryItem=dict(cur_mode=0))
                    equip[handler] = handler
                    equip[method] = lambda arg: block.update(coolDownBlock=sent)
                    if delayed:
                        self.global_['__bfRecoveryUntil'] = 200
                    self.call('__bfRequest' + str(index), equip, 1)
                    self.now = 200
                    self.call('__bfDrainInput', None)
                    self.assertEqual(removed, [] if sent else [('useAck', handler)])

    def test_timeout_cannot_release_reload_even_when_pressed_later(self):
        for delay in (0, 500, 2000, 2999):
            with self.subTest(delay=delay):
                self.call('__bfClearInput', None)
                self.now = 100 + delay
                owner = dict(coolDownBlock=True, useType=4)
                self.call('__bfQueueAfterAck', None, dict(location=self.location, owner={}, method='invalid'), owner)
                self.now = 3100
                self.confirm(owner, 'timeout')
                self.assertIsNone(self.global_['__bfPendingInput'])
                self.confirm(owner)
                self.call('__bfDrainInput', None)
                self.assertFalse(self.timers)

    def test_reload_only_after_own_completed_ack(self):
        for event in ('fire', 'item', 'melee', 'refused'):
            with self.subTest(event=event):
                self.call('__bfClearInput', None)
                self.timers.clear()
                block = dict(coolDownBlock=True, useType=3 if event == 'item' else 4)
                self.master['gamer']['itemActivator'] = block
                sent = []
                gun = dict(oID=8)
                equip = self.master['gamer']['equipment'] = dict(primaryItem=gun, gamer=self.master['gamer'],
                        loadPrimary=lambda: sent.append(1))
                self.call('__bfHoldReload', None, equip, gun, None)
                self.confirm(block, actor=9)
                self.confirm(block, status=0)
                if event != 'item':
                    self.confirm(block, 'item')
                self.call('__bfDrainInput', None)
                self.assertFalse(sent)
                self.assertFalse(self.timers)
                if event == 'refused':
                    self.confirm(block, 'item', res=11)
                    self.assertIsNone(self.global_['__bfPendingInput'])
                    self.assertFalse(self.timers)
                    continue
                self.confirm(block, event)
                self.assertEqual(len(self.timers), 1)
                self.call('__bfDrainInput', None)
                self.call('__bfDrainInput', None)
                self.assertEqual(sent, [1])

    def test_reload_waits_before_native_listener_and_reselects_live_stack(self):
        self.call("__bfClearInput", None)
        gamer = self.master['gamer']
        block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=4)
        gun = dict(ammo_count=1, ammo_type=7, compare=lambda ammo: True)
        bag = Arr([dict(__className='Ammo', typeID=7, size=6, getProp=lambda k: 0)])
        equip = gamer['equipment'] = dict(primaryItem=gun, gamer=gamer, bag=dict(getItems=lambda: bag),
            loadFireArm=lambda g,a: self.executed.append(a['size']))
        equip['loadPrimary'] = lambda: self.call('__bfReload', equip, gun)
        for _ in range(10):
            equip['loadPrimary']()
        self.assertEqual(self.executed, [])
        self.assertEqual(len(self.timers), 0)
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed, [])
        bag[0] = dict(bag[0], size=20)
        self.confirm(block)
        self.call('__bfDrainInput', None)
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed, [20])
        self.assertIsNone(self.global_['__bfPendingInput'])

    def test_context_reload_waits_only_for_the_selected_live_stack(self):
        for removed in (True, False):
            self.call('__bfClearInput', None)
            gamer = self.master['gamer']
            block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=4)
            gun = dict(compare=lambda ammo: True)
            ammo = dict(oID=7, size=6)
            sent = []
            equip = gamer['equipment'] = dict(primaryItem=gun, gamer=gamer,
                bag=dict(getItem=lambda oid: None if removed else ammo),
                __bfEquipLoadOrig=lambda g, a: sent.append(a))
            self.call('__bfRequest9', equip, gun, ammo)
            self.assertEqual(sent, [])
            self.assertEqual(block['useType'], 4)
            self.confirm(block)
            self.call('__bfDrainInput', None)
            self.call('__bfDrainInput', None)
            self.assertEqual(sent, [] if removed else [ammo])

    def test_context_reload_rechecks_secondary_and_bag_guns_before_sending(self):
        for slot in ('secondary', 'bag'):
            for change in ('none', 'switch', 'removed', 'ammo', 'timeout'):
                with self.subTest(slot=slot, change=change):
                    self.call('__bfClearInput', None)
                    gamer = self.master['gamer']
                    block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=4)
                    gun = dict(oID=8, compare=lambda ammo: True)
                    ammo = dict(oID=7, size=6)
                    bag = {7: ammo}
                    sent = []
                    equip = gamer['equipment'] = dict(primaryItem=dict(oID=1), gamer=gamer,
                        bag=dict(getItem=bag.get), __bfEquipLoadOrig=lambda g, a: sent.append((g, a)))
                    if slot == 'secondary':
                        equip['secondaryItem'] = gun
                    else:
                        bag[8] = gun
                    for _ in range(3):
                        self.call('__bfRequest9', equip, gun, ammo)
                    self.assertEqual(sent, [])
                    if change in ('switch', 'removed'):
                        equip['secondaryItem'] = None
                        bag.pop(8, None)
                        if change == 'switch':
                            equip['primaryItem'] = gun
                    if change == 'ammo':
                        bag[7] = dict(oID=7, size=8)
                    if change == 'timeout':
                        self.now += 3001
                    self.confirm(block)
                    self.call('__bfDrainInput', None)
                    self.call('__bfDrainInput', None)
                    self.assertEqual(sent, [(gun, ammo)] if change == 'none' else [])
                    self.assertIsNone(self.global_['__bfPendingInput'])

    def test_secondary_reload_during_recovery_stops_repeat_and_skips_moved_gun(self):
        gamer = self.master['gamer']
        gamer['itemActivator'] = dict(coolDownBlock=False)
        gun = dict(oID=8, compare=lambda ammo: True)
        ammo = dict(oID=7, size=6)
        equip = gamer['equipment'] = dict(primaryItem=dict(oID=1), secondaryItem=gun, gamer=gamer,
            bag=dict(getItem=lambda oid: ammo), __bfEquipLoadOrig=lambda *args: self.fail('stale reload'))
        self.global_['__bfRecoveryUntil'] = 200
        self.call('__bfRequest9', equip, gun, ammo)
        self.assertEqual(self.executed, ['stop-auto'])
        equip['secondaryItem'] = None
        self.now = 200
        self.call('__bfDrainInput', None)
        self.assertIsNone(self.global_['__bfPendingInput'])

    def test_failed_reload_send_does_not_consume_unrelated_ack(self):
        for delayed in (False, True):
            for accepted in (False, True):
                self.call('__bfClearInput', None)
                gamer = self.master['gamer']
                block = gamer['itemActivator'] = dict(coolDownBlock=delayed, useType=4)
                gun = dict(compare=lambda ammo: True)
                ammo = dict(oID=7, size=6)
                listeners = []
                loaded = []
                def native(g, a):
                    equip['tryLoading'] = dict(fireArm=g, ammo=a)
                    listeners.append(equip['firearmLoaded'])
                    block.update(coolDownBlock=accepted, useType=0)
                def remove(event, owner, callback):
                    self.assertEqual(event, 'useAck')
                    self.assertIs(owner, equip)
                    listeners.remove(callback)
                gamer['removeEventListener'] = remove
                equip = gamer['equipment'] = dict(primaryItem=gun, gamer=gamer,
                    bag=dict(getItem=lambda oid: ammo), __bfEquipLoadOrig=native,
                    firearmLoaded=lambda: loaded.append('reload'))
                self.call('__bfRequest9', equip, gun, ammo)
                if delayed:
                    self.assertFalse(listeners)
                    self.confirm(block)
                    self.call('__bfDrainInput', None)
                for callback in listeners:
                    callback()
                self.assertEqual(loaded, ['reload'] if accepted else [])
                self.assertEqual(bool(equip.get('tryLoading')), accepted)

    def test_reload_never_replays_after_switch_exit_timeout_or_duplicate_load(self):
        for case in ('switch','exit','timeout','duplicate','move','death'):
            with self.subTest(case=case):
                self.call('__bfClearInput',None)
                gamer = self.master['gamer']
                block = gamer['itemActivator'] = dict(coolDownBlock=True, useType=0 if case=='duplicate' else 4)
                gun = dict(ammo_count=0, compare=lambda a: True)
                ammo = dict(__className='Ammo', typeID=7, size=6, getProp=lambda k:0)
                equip = gamer['equipment'] = dict(primaryItem=gun, gamer=gamer, bag=dict(getItems=lambda:Arr([ammo])),
                    loadFireArm=lambda *a:self.fail('unexpected load'),loadPrimary=lambda:self.fail('stale input'))
                self.call('__bfReload',equip,gun)
                if case!='duplicate':self.assertIsNotNone(self.global_['__bfPendingInput'])
                if case=='switch':equip['primaryItem']=dict(id=2)
                if case=='exit':self.master['currentLocation']=dict(id=42)
                if case=='timeout':self.now+=3001
                if case=='move':self.call('__bfRequest0',dict(__bfRequestMoveOrig=lambda *a:None),1,False)
                if case=='death':self.call('__bfDead',self.fx.scene()[0],dict(dead=0))
                self.confirm(block)
                self.call('__bfDrainInput',None)
                self.assertIsNone(self.global_['__bfPendingInput'])

    def test_incoming_hit_does_not_hide_aim_before_killing_shot(self):
        for actor in (0, 17):
            scene, figure, _ = self.fx.facing_scene(actor)
            scene['__bfHitTargetOrig'] = lambda e: figure.update(behavior='damage')
            self.call('__bfAim', scene, dict(aim=actor, num_shots=3, seq=1, ang=4))
            point = self.call('__bfHitTarget', scene, dict(targetID=actor))
            self.assertEqual(point, dict(x=100, y=150))
            self.assertEqual(figure['behavior'], 'fire_in')
            self.call('__bfCancelVisualAim', None, figure)
            self.call('__bfHitTarget', scene, dict(targetID=actor))
            self.assertEqual(figure['behavior'], 'damage')

    def test_lethal_and_nonlethal_volley_do_not_hold_owners_next_move(self):
        for count in (3,6,9):
            for lethal in (False,True):
                self.call('__bfClearInput',None)
                scene, owner = self.fx.scene()
                victim = dict(id=17)
                scene['getWalker']=lambda i: owner if i==0 else victim
                self.call('__bfAim',scene,dict(aim=0,num_shots=count,seq=1))
                for i in range(count):
                    self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=i))
                owner.update(behavior='fire',next='fire',onEnterFrame=lambda:None)
                if lethal:self.call('__bfDead',scene,dict(dead=17))
                moves=[]
                self.call('__bfRequest0',dict(__bfRequestMoveOrig=lambda p,s:moves.append(p)),42,False)
                self.assertEqual(moves,[42])
                scene['currentLocation'] = self.location
                wire = dict(__bfRecoveryNotifyOrig=lambda cmd: None)
                for actor, path in ((17, [1, 2]), (0, [1])):
                    self.call('__bfRecoveryNotify', wire, dict(messID='userMove', params=dict(id=actor, path=Arr(path))))
                    self.assertEqual(owner['behavior'], 'fire')
                self.call('__bfRecoveryNotify', wire, dict(messID='userMove', params=dict(id=0, path=Arr([1, 2]))))
                self.assertEqual(owner['behavior'], 'run')
                self.assertFalse(owner['burstArr'])
                scene['__bfPositionOrig']=lambda e:owner.update(behavior='run')
                self.call('__bfPosition',scene,dict(walker=dict(id=0,x=40,y=50)))
                self.assertEqual(owner['behavior'],'run')
                self.assertEqual(owner['burstArr'],[])
                self.assertEqual(owner['__bfBursts'],[])
                self.assertEqual(self.fx.reported,list(range(count)))
                self.fx.reported.clear()

    def test_reload_resolves_live_stacks_per_weapon_and_never_mixes(self):
        def stack(t, size):
            return dict(__className='Ammo', typeID=t, size=size, getProp=lambda k:0)
        cheap, small, gold = stack(1,80), stack(2,1), stack(2,20)
        bag = Arr([stack(3,100), cheap, small, gold])
        equip = dict(bag=dict(getItems=lambda:bag), gamer=dict(premium=0),
                     loadFireArm=lambda gun,ammo:self.executed.append(ammo))
        gun = dict(ammo_type=2, ammo_count=0, __lastAmmoType=1,
                   compare=lambda ammo:ammo['typeID'] in (1,2))
        self.call('__bfReload',equip,gun)
        self.call('__bfReload',equip,dict(gun,ammo_type=1))
        bag.remove(gold)
        self.call('__bfReload',equip,dict(gun,ammo_type=0,__lastAmmoType=2))
        small['size']=0
        self.call('__bfReload',equip,dict(gun,ammo_count=1))
        self.call('__bfReload',equip,gun)
        bag.clear()
        self.call('__bfReload',equip,gun)
        self.assertEqual(self.executed,[gold,cheap,small,cheap])

    def test_reload_respects_premium_and_pending_load(self):
        self.fx.env['lol']['utils']=dict(ErrorReport=dict(
            callReport=lambda kind,code:self.executed.append(code)))
        bag = Arr([dict(__className='Ammo',typeID=t,size=5,getProp=lambda k,t=t:t-1)
                   for t in (1,2)])
        equip = dict(bag=dict(getItems=lambda:bag), gamer=dict(premium=0),
                     loadFireArm=lambda *args:self.fail('unexpected load'))
        self.call('__bfReload',equip,dict(ammo_type=2,ammo_count=0,compare=lambda a:True))
        self.call('__bfRequest1',dict(coolDownBlock=True,useType=0,
                  __bfRequestFireOrig=lambda *args:self.fail('duplicate')),1,42)
        self.assertEqual(self.executed,[1002])

    def test_empty_attack_waits_for_last_shot_and_cannot_fire_after_reload(self):
        self.call('__bfClearInput',None)
        settings=dict(AUTO_RELOAD='reload',getSetting=lambda key:True)
        self.fx.env['lol']['gpui']=dict(UserSettings=settings)
        gamer=self.master['gamer']
        gun=dict(__className='FireArm',ammo_count=0)
        gamer['equipment']=dict(primaryItem=gun)
        owner=dict(gamer=gamer,useType=4,coolDownBlock=True,
                   __bfRequestFireOrig=lambda *args:self.executed.append(args))
        for target in (4,5):
            self.call('__bfRequest1',owner,1,target)
        self.assertEqual(len(self.timers),0)
        self.call('__bfDrainInput',None)
        self.assertFalse(self.executed)
        self.confirm(owner)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed,[(1,5)])
        owner['coolDownBlock']=True
        self.call('__bfRequest1',owner,1,6)
        owner['useFireArm']=True
        gun['ammo_count']=10
        self.confirm(owner)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed,[(1,5)])
        gun['ammo_count']=0
        owner['coolDownBlock']=True
        settings['getSetting']=lambda key:False
        self.call('__bfRequest1',owner,1,7)
        self.assertIsNone(self.global_['__bfPendingInput'])

    def test_bren_fire_uses_native_setting_and_manual_reload_keeps_type(self):
        self.call('__bfClearInput',None)
        self.location['locInfo']=dict(battle=True)
        self.fx.env['lol']['gpui']=dict(UserSettings=dict(AUTO_RELOAD='autoReload',getSetting=lambda key:False))
        gamer=self.master['gamer']
        gun=dict(__className='FireArm',typeID=25039,ammo_count=0,ammo_type=6119,
                 compare=lambda a:a['typeID'] in (6095,6119,60013))
        stacks=Arr([dict(__className='Ammo',typeID=t,size=90,getProp=lambda k:0) for t in (6095,6119,60013)])
        equip=dict(primaryItem=gun,bag=dict(getItems=lambda:stacks),gamer=gamer,
                   loadFireArm=lambda g,a:self.executed.append((g['typeID'],a['typeID'])))
        gamer['equipment']=equip
        equip['loadPrimary']=lambda:self.call('__bfReload',equip,gun)
        # Stand in for the native ItemActivator.fire empty-magazine branch.
        settings=self.fx.env['lol']['gpui']['UserSettings']
        def native_fire(*args):
            if settings['getSetting'](settings['AUTO_RELOAD']):
                equip['loadPrimary']()
        owner=dict(gamer=gamer,coolDownBlock=False,__bfRequestFireOrig=native_fire)
        self.call('__bfRequest1',owner,1,42)
        self.assertFalse(self.executed)
        equip['loadPrimary']()
        self.assertEqual(self.executed,[(25039,6119)])
        settings['getSetting']=lambda key:True
        gun['ammo_type']=60013
        self.call('__bfRequest1',owner,0,3886)
        self.assertEqual(self.executed,[(25039,6119),(25039,60013)])
        owner.update(coolDownBlock=True,useType=4)
        self.call('__bfRequest1',owner,1,42)
        settings['getSetting']=lambda key:False
        self.confirm(owner)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed,[(25039,6119),(25039,60013)])

    def test_empty_auto_attack_accepts_exact_reload_cost(self):
        self.fx.env['lol']['core']['objects']=dict(Item=dict(LOAD=0))
        gun = dict(__className='FireArm',ammo_count=0,getAP=lambda action:{0:7}[action])
        gamer = self.master['gamer']
        gamer.update(equipment=dict(primaryItem=gun),apManager=dict(ap=6))
        owner = dict(__bfCanFireOrig=lambda:'native')
        self.assertFalse(self.call('__bfCanFire',owner))
        gamer['apManager']['ap']=7
        self.assertTrue(self.call('__bfCanFire',owner))
        gun['ammo_count']=1
        self.assertEqual(self.call('__bfCanFire',owner),'native')

    def stalled_shot(self):
        scene,figure=self.fx.scene()
        figure.update(id=0,behavior='fire',currentFrameNumber=0,
                      animationEnabled=True,isActive=True,onEnterFrame=True,
                      __bfScene=scene)
        self.call('__bfAim',scene,dict(aim=0,num_shots=1,seq=1))
        self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=1))
        self.assertFalse(figure['__bfBursts'][0]['melee'])
        self.call('__bfRecovery',None,dict(param=dict(id=0,recovery_ms=120)))
        return scene,figure

    def test_authoritative_wait_schedules_one_wakeup_at_the_deadline(self):
        self.global_['__bfRecoveryUntil'] = 10100
        owner = dict(__bfRequestFireOrig=lambda *args:self.executed.append(args))
        for target in range(100):
            self.call('__bfRequest1', owner, 1, target)
        self.assertEqual(len(self.timers), 1)
        callback, delay = self.timers[0]
        self.assertEqual(delay, 10000)
        self.assertEqual(self.global_['__bfInputTimerAt'], 10100)
        self.now = 10100
        callback.invoke(None, [])
        callback.invoke(None, [])  # A late duplicate callback cannot replay the command.
        self.assertEqual(self.executed, [(1, 99)])
        self.assertIsNone(self.global_['__bfInputTimer'])

    def test_new_recovery_replaces_the_timer_without_losing_the_pending_command(self):
        self.global_['__bfRecoveryUntil'] = 500
        self.call('__bfRequest1', dict(__bfRequestFireOrig=lambda *args:self.executed.append('fire')), 1, 42)
        old_timer = self.global_['__bfInputTimer']
        self.now = 200
        self.call('__bfRecovery', None, dict(param=dict(id=0, recovery_ms=600)))
        self.assertIn(old_timer, self.cleared)
        self.assertEqual(self.timers[-1][1], 600)
        self.assertEqual(self.global_['__bfInputTimerAt'], 800)
        self.now = 500
        self.timers[0][0].invoke(None, [])  # A callback dispatched before clear is safe.
        self.assertFalse(self.executed)
        self.assertEqual(self.timers[-1][1], 300)
        self.now = 800
        self.timers[-1][0].invoke(None, [])
        self.assertEqual(self.executed, ['fire'])

    def test_visual_progress_only_needs_sampling_after_server_deadline(self):
        self.stalled_shot()
        self.call('__bfRequest1', dict(__bfRequestFireOrig=lambda *args:None), 1, 42)
        self.assertEqual(self.timers[-1][1], 120)
        old_timer = self.global_['__bfInputTimer']
        self.call('__bfRequest4', dict(__bfRequestHealOrig=lambda *args:None), 'med')
        self.assertNotIn(old_timer, self.cleared)
        self.assertEqual(len(self.timers), 1)
        self.now = 220
        self.call('__bfDrainInput', None)
        self.assertEqual(self.timers[-1][1], 40)
        self.assertIsNotNone(self.global_['__bfObservedFigure'])

    def test_stalled_firing_releases_last_deferred_input_once_after_server_floor(self):
        _,figure=self.stalled_shot()
        owner=dict(__bfRequestHealOrig=lambda cell:self.executed.append(cell))
        self.call('__bfRequest4',owner,'old')
        self.now=800
        self.call('__bfRequest4',owner,'last')
        self.now=1099
        self.call('__bfDrainInput',None)
        self.assertNotIn('last',self.executed)
        self.now=1100
        self.call('__bfDrainInput',None)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('last'),1)
        self.assertNotIn('old',self.executed)
        self.assertEqual(figure['__bfBursts'],[])
        self.assertEqual(self.fx.reported,[1])
        self.assertIsNone(self.global_['__bfInputTimer'])

    def test_watchdog_does_not_cut_slow_but_progressing_firing(self):
        _,figure=self.stalled_shot()
        owner=dict(__bfRequestHealOrig=lambda *args:self.executed.append('move'))
        self.call('__bfRequest4',owner,'cell')
        for now,frame in ((900,1),(1700,2),(2500,0),(3300,1)):
            self.now=now
            figure['currentFrameNumber']=frame
            self.call('__bfDrainInput',None)
            self.assertNotIn('move',self.executed)
        figure['__bfNextSequenceOrig']=lambda:figure.update(behavior='stand')
        self.call('__bfNextSequence',figure)
        self.assertEqual(self.executed.count('move'),1)

    def test_stall_timeout_never_bypasses_authoritative_recovery(self):
        self.stalled_shot()
        self.call('__bfRecovery',None,dict(param=dict(id=0,recovery_ms=3000)))
        owner=dict(__bfRequestHealOrig=lambda med:self.executed.append('heal'))
        self.call('__bfRequest4',owner,'med')
        for now in (1100,3099):
            self.now=now
            self.call('__bfDrainInput',None)
            self.assertNotIn('heal',self.executed)
        self.now=3100
        self.call('__bfDrainInput',None)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('heal'),1)

    def test_received_bullets_restart_stall_observation(self):
        scene,figure=self.stalled_shot()
        self.call('__bfRequest4',dict(__bfRequestHealOrig=lambda med:self.executed.append('heal')),'med')
        self.now=900
        self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=2))
        self.call('__bfDrainInput',None)
        self.now=1100
        self.call('__bfDrainInput',None)
        self.assertNotIn('heal',self.executed)
        self.now=1900
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('heal'),1)

    def test_death_and_location_change_discard_stalled_command(self):
        for cleanup in ('death','location'):
            with self.subTest(cleanup=cleanup):
                self.call('__bfClearInput',None)
                self.now=100
                scene,_=self.stalled_shot()
                before=len(self.executed)
                self.call('__bfRequest4',dict(__bfRequestHealOrig=lambda med:self.executed.append('heal')),'med')
                if cleanup=='death':
                    self.call('__bfDead',scene,dict(dead=0))
                else:
                    self.master['currentLocation']={'other':True}
                self.now=5000
                self.call('__bfDrainInput',None)
                self.assertNotIn('heal',self.executed[before:])
                self.assertIsNone(self.global_['__bfPendingInput'])
                self.assertIsNone(self.global_['__bfObservedFigure'])

    def test_new_firing_bundle_gets_its_own_progress_deadline(self):
        scene,figure=self.stalled_shot()
        owner=dict(__bfRequestHealOrig=lambda *args:self.executed.append('move'))
        self.call('__bfRequest4',owner,'cell')
        self.now=1000
        self.call('__bfVisualFlush',None,scene,figure,False)
        self.call('__bfAim',scene,dict(aim=0,num_shots=1,seq=2))
        self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=2))
        self.call('__bfDrainInput',None)
        self.now=1100
        self.call('__bfDrainInput',None)
        self.assertNotIn('move',self.executed)
        self.now=2000
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('move'),1)
        self.assertIsNone(self.global_['__bfObservedFigure'])

    def test_stall_recovery_keeps_weapon_panel_inflight_guard(self):
        self.stalled_shot()
        panel,equip=self.panel()
        self.call('__bfPanelSwap',panel)
        self.now=1100
        self.call('__bfDrainInput',None)
        self.call('__bfDrainInput',None)
        self.call('__bfPanelSwap',panel)
        self.assertEqual(self.executed.count('swap-sent'),1)
        self.assertEqual(equip['transferStack'],['pending'])
        equip['transferStack'].shift()
        panel['changeFlag']=True
        self.call('__bfPanelSwap',panel)
        self.assertEqual(self.executed.count('swap-sent'),2)

    def test_stall_recovery_does_not_replay_nine_bullets_at_once(self):
        _,figure,sounds,traces,_=self.fx.confirmed_volley(count=9)
        figure.update(id=0,behavior='fire',currentFrameNumber=0,onEnterFrame=True)
        self.global_['__bfOwnerFigure']=figure
        owner=dict(__bfRequestHealOrig=lambda *args:self.executed.append('move'))
        self.call('__bfRequest4',owner,'cell')
        self.now=1100
        self.call('__bfDrainInput',None)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('move'),1)
        self.assertEqual(len(traces),1)
        self.assertEqual(len(sounds),1)
        self.assertEqual(len(self.fx.reported),9)
        self.assertEqual(figure['__bfBursts'],[])

    def test_stale_burst_in_standing_animation_does_not_block_weapon_switch(self):
        scene,figure=self.fx.scene()
        figure.update(id=0,animationEnabled=True,isActive=True,onEnterFrame=True,
                      behavior='stand',currentFrameNumber=0,
                      __bfBursts=Arr([dict(got=1,events=Arr())]),__bfScene=scene)
        self.global_['__bfOwnerFigure']=figure
        self.global_['__bfRecoveryUntil']=99
        owner=dict(__bfRequestSwapOrig=lambda:self.executed.append('swap'))
        self.call('__bfRequest8',owner)
        self.assertEqual(self.executed,['stop-auto','swap'])
        self.assertEqual(self.timers,[])
        self.assertEqual(figure['__bfBursts'],[])
        # Next attack must start its own visual, rather than queue behind a ghost.
        self.call('__bfAim',scene,dict(aim=0,num_shots=1,seq=2))
        self.assertEqual(self.fx.calls[-1],('aim',2))

    def test_gameplay_receiver_arms_recovery_before_auto_fire_even_without_outer_hook(self):
        owner=dict(__bfRequestSwapOrig=lambda:self.executed.append('swap'))
        location=dict(__bfLocationShotOrig=lambda event:self.call('__bfRequest8',owner))
        self.call('__bfLocationShot',location,dict(param=dict(id=0,status=0,recovery_ms=360)))
        self.assertNotIn('swap',self.executed)
        self.assertEqual(self.global_['__bfRecoveryUntil'],460)
        self.now=460
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('swap'),1)

    def test_weapon_switch_stops_repeat_fire_before_native_swap(self):
        owner=dict(__bfRequestSwapOrig=lambda:self.executed.append('swap'))
        self.call('__bfRequest8',owner)
        self.assertEqual(self.executed,['stop-auto','swap'])
        self.assertEqual(self.timers,[])

    def test_weapon_switch_replaces_only_the_queued_next_shot(self):
        self.global_['__bfRecoveryUntil']=500
        fire=dict(__bfRequestFireOrig=lambda a,b:self.executed.append('fire'))
        swap=dict(__bfRequestSwapOrig=lambda:self.executed.append('swap'))
        self.call('__bfRequest1',fire,1,42)
        self.call('__bfRequest8',swap)
        self.assertNotIn('swap',self.executed)
        self.now=500
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('fire'), 0)
        self.assertEqual(self.executed.count('swap'),1)

    def test_explicit_zero_recovery_releases_medicine_without_waiting_for_visuals(self):
        scene, figure = self.fx.scene()
        figure.update(id=0, behavior='fire', animationEnabled=True, isActive=True,
                      onEnterFrame=True, __bfScene=scene)
        self.call('__bfAim', scene, dict(aim=0, num_shots=1, seq=1))
        self.call('__bfFire', scene, dict(gunnerID=0, access=True, shot=True, seq=1))
        self.call('__bfRecovery', None, dict(param=dict(id=0, recovery_ms=0)))
        owner = dict(__bfRequestHealOrig=lambda *_args: self.executed.append('heal'))
        self.call('__bfRequest4', owner)
        self.assertEqual(self.executed.count('heal'), 1)
        self.assertEqual(self.timers, [])
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed.count('heal'), 1)

    def test_deferred_medicine_runs_after_the_complete_attack_sequence(self):
        scene,figure=self.fx.scene()
        figure.update(id=0,behavior='fire',animationEnabled=True,isActive=True,
                      onEnterFrame=True,__bfScene=scene)
        self.call('__bfAim',scene,dict(aim=0,num_shots=1,seq=1))
        self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=1))
        self.call('__bfRecovery',None,dict(param=dict(id=0,recovery_ms=120)))
        owner=dict(__bfRequestHealOrig=lambda c:self.executed.append(c))
        self.call('__bfRequest4',owner,'first')
        self.call('__bfRequest4',owner,'last')
        self.assertEqual(len(self.timers),1)
        self.now=219
        self.call('__bfDrainInput',None)
        self.assertNotIn('last',self.executed)
        self.now=220
        self.call('__bfDrainInput',None)
        self.assertNotIn('last',self.executed)
        # Actual rendering can be slower than the server floor. Finish both
        # firing and lowering before releasing a queued action.
        self.now=240
        figure['__bfNextSequenceOrig']=lambda:figure.update(behavior='stand')
        self.call('__bfNextSequence',figure)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('last'),1)
        self.assertNotIn('first',self.executed)
        self.assertEqual(self.fx.applied,[])
        self.assertEqual(self.fx.reported,[1])
        self.assertEqual(figure['__bfBursts'],[])
        self.assertIsNone(self.global_['__bfInputTimer'])

    def test_foreign_combat_events_reach_native_handlers_without_local_recovery(self):
        calls = []
        recovery = []
        self.global_['__bfRecovery'] = lambda event: recovery.append(event['param'])
        wire = dict(__bfRecoveryNotifyOrig=lambda cmd: calls.append(cmd))
        location = dict(__bfLocationShotOrig=lambda event: calls.append(event))
        for actor in (1000002, 42, 0):
            for name in ('faShot', 'caHit', 'caMiss', 'breakMv'):
                for delay in (0, 360):
                    params = dict(id=actor, recovery_ms=delay, status=int(delay > 0))
                    packet = dict(messID=name, params=params)
                    self.call('__bfRecoveryNotify', wire, packet)
                    self.assertEqual(calls, [packet])
                    self.assertEqual(recovery, [] if actor else [params])
                    calls.clear()
                    recovery.clear()
                    if name == 'faShot':
                        event = dict(param=params)
                        self.call('__bfLocationShot', location, event)
                        self.assertEqual(calls, [event])
                        self.assertEqual(recovery, [] if actor else [params])
                        calls.clear()
                        recovery.clear()

    def test_move_sent_before_shot_notice_is_retried_once_after_native_refusal(self):
        owner=self.location
        owner['__bfRequestMoveOrig']=lambda cell,splice:self.executed.append(('request',cell))
        owner['__bfRetryMoveOrig']=lambda event:self.executed.append('consume-old-callback')
        self.call('__bfRequest0',owner,10,None)
        self.call('__bfRequest0',owner,20,None)
        conn=dict(__bfRecoveryNotifyOrig=lambda cmd:
                  self.call('__bfRetryMove',owner,dict(param=cmd['params'])))
        packet=dict(messID='breakMv',params=dict(id=0,pos=5,recovery_ms=120))
        self.call('__bfRecoveryNotify',conn,packet)
        self.call('__bfRecoveryNotify',conn,packet)
        self.assertEqual(len(self.timers),1)
        self.now=219
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count(('request',20)),1)
        self.now=220
        self.call('__bfDrainInput',None)
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count(('request',10)),1)
        self.assertEqual(self.executed.count(('request',20)),2)
        self.assertLess(self.executed.index('consume-old-callback'),
                        len(self.executed)-1)

    def test_refused_early_move_retries_at_server_deadline_without_waiting_for_native_fire(self):
        _scene, figure = self.stalled_shot()
        owner = self.location
        owner['__bfRequestMoveOrig'] = lambda cell, splice:self.executed.append(('move', cell))
        owner['__bfRetryMoveOrig'] = lambda event:None
        self.call('__bfRequest0', owner, 20, None)
        self.call('__bfRetryMove', owner, dict(param=dict(id=0, recovery_ms=250)))
        self.now = 349
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed.count(('move', 20)), 1)
        self.now = 350
        self.call('__bfDrainInput', None)
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed.count(('move', 20)), 2)
        self.assertEqual(figure['__bfBursts'], [])
        self.assertEqual(self.fx.reported, [1])

    def test_shot_boundary_retry_does_not_restore_a_move_replaced_by_heal(self):
        owner=self.location
        owner['__bfRequestMoveOrig']=lambda cell,splice:self.executed.append('move')
        owner['__bfRetryMoveOrig']=lambda event:None
        self.call('__bfRequest0',owner,10,None)
        self.global_['__bfRecoveryUntil']=220
        heal=dict(__bfRequestHealOrig=lambda med:self.executed.append('heal'))
        self.call('__bfRequest4',heal,'med')
        self.call('__bfRetryMove',owner,dict(param=dict(id=0,recovery_ms=120)))
        self.now=220
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('move'),1)
        self.assertEqual(self.executed.count('heal'),1)

    def test_wall_refusal_never_retries_and_location_cleanup_discards_intent(self):
        owner=self.location
        owner['__bfRequestMoveOrig']=lambda cell,splice:self.executed.append('move')
        owner['__bfRetryMoveOrig']=lambda event:None
        self.call('__bfRequest0',owner,10,None)
        self.call('__bfRetryMove',owner,dict(param=dict(id=0,pos=5)))
        self.assertEqual(self.timers,[])
        self.call('__bfClearInput',None)
        self.assertIsNone(self.global_['__bfMoveIntent'])

    def test_move_after_shot_is_sent_once_immediately_without_timer_or_replay(self):
        state=dict(cell=10)
        owner=dict(__bfRequestMoveOrig=lambda cell,splice:
                   self.executed.append((state['cell'],cell,splice)))
        self.global_['__bfRecoveryUntil']=500
        self.call('__bfRequest0',owner,20,False)
        self.assertEqual([x for x in self.executed if isinstance(x,tuple)], [(10,20,False)])
        self.assertFalse(self.timers)
        state['cell']=11
        self.now=500
        self.call('__bfDrainInput',None)
        self.call('__bfDrainInput',None)
        moves=[x for x in self.executed if isinstance(x,tuple)]
        self.assertEqual(moves,[(10,20,False)])
        self.assertIsNone(self.global_['__bfInputTimer'])
        self.call('__bfRequest0',owner,50,True)
        self.assertEqual(self.executed[-1],(11,50,True))
        self.assertFalse(self.timers)

    def test_auto_fire_waits_for_the_authoritative_recovery_deadline(self):
        activator=dict(__bfRequestFireOrig=lambda a,b:self.executed.append('fire'))
        connection=dict(__bfRecoveryNotifyOrig=lambda cmd:self.call('__bfRequest1',activator,1,42))
        self.call('__bfRecoveryNotify',connection,dict(messID='faShot',params=dict(id=0,status=0,recovery_ms=440)))
        self.assertEqual(self.executed, [])
        self.assertEqual(self.global_['__bfRecoveryUntil'],540)
        self.now=540
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed,['fire'])

    def test_repeated_attack_keeps_native_ack_latch_during_aim_and_recovery(self):
        for index, method in ((1, '__bfRequestFireOrig'), (2, '__bfRequestStrikeOrig')):
            for recovering in (False, True):
                with self.subTest(index=index, recovering=recovering):
                    self.call('__bfClearInput', None)
                    self.executed.clear()
                    self.timers.clear()
                    self.now = 100
                    self.global_['__bfRecoveryUntil'] = 500 if recovering else 0
                    activator = dict(coolDownBlock=True, useType=4)
                    activator[method] = lambda *args: self.executed.append(args)
                    for target in range(1000):
                        self.call('__bfRequest' + str(index), activator, 1, target)
                    # No native aim/swing bar restart, retarget, queue or timer.
                    self.assertFalse(self.executed)
                    self.assertFalse(self.timers)
                    self.assertIsNone(self.global_.get('__bfPendingInput'))
                    activator['coolDownBlock'] = False
                    self.call('__bfRequest' + str(index), activator, 1, 42)
                    if recovering:
                        self.assertFalse(self.executed)
                        self.assertIsNotNone(self.global_['__bfPendingInput'])
                        self.assertEqual(len(self.timers), 1)
                        self.now = 500
                        self.call('__bfDrainInput', None)
                        self.call('__bfDrainInput', None)
                    self.assertEqual(self.executed, [(1, 42)])

    def test_repeat_fire_waits_for_recovery_then_queues_native_visual_without_restarting_it(self):
        scene, figure = self.stalled_shot()
        old = figure['__bfBursts'][0]
        owner = dict(__bfRequestFireOrig=lambda *args: self.executed.append(args))
        for target in range(100):
            self.call('__bfRequest1', owner, 1, target)
        self.assertEqual(len(self.timers), 1)
        self.now = 219
        self.call('__bfDrainInput', None)
        self.assertFalse(self.executed)
        self.now = 220
        self.call('__bfDrainInput', None)
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed, [(1, 99)])
        self.assertIs(figure['__bfBursts'][0], old)
        scene['__bfAimOrig'] = lambda event: figure.update(behavior='fire_in')
        self.call('__bfAim', scene, dict(aim=0, num_shots=1, seq=2))
        self.assertIs(figure['__bfBursts'][0], old)
        self.assertEqual(figure['behavior'], 'fire')
        self.assertEqual(len(figure['__bfBursts']), 2)
        figure['burstArr'].shift()
        self.call('__bfVisualFinal', scene, dict(target=figure, data='fire_out'))
        figure['__bfNextSequenceOrig'] = lambda:figure.update(behavior='stand')
        self.call('__bfNextSequence', figure)
        self.assertEqual(figure['behavior'], 'fire_in')
        self.assertEqual(figure['__bfBursts'][0]['aim']['seq'], 2)
        self.assertEqual(self.fx.reported, [1])
        self.assertIsNone(self.global_['__bfInputTimer'])

    def test_melee_lowering_allows_one_next_strike_only_after_the_committed_swing(self):
        for command in ('caHit', 'caMiss'):
            with self.subTest(command=command):
                self.call('__bfClearInput', None)
                self.executed.clear()
                self.now = 100
                scene, figure = self.fx.scene()
                figure.update(id=0, behavior='fire', currentFrameNumber=0,
                              animationEnabled=True, isActive=True, onEnterFrame=True)
                self.call('__bfAim', scene, dict(aim=0, num_shots=1, seq=1))
                self.call('__bfRecoveryNotify', dict(__bfRecoveryNotifyOrig=lambda cmd:None),
                          dict(messID=command, params=dict(id=0, recovery_ms=240)))
                self.call('__bfFire', scene, dict(gunnerID=0, access=True, shot=False, seq=1))
                self.assertTrue(figure['__bfBursts'][0]['melee'])
                owner = dict(__bfRequestStrikeOrig=lambda *args:self.executed.append(args))
                self.call('__bfRequest2', owner, 1, 41)
                self.call('__bfRequest2', owner, 1, 42)
                figure['behavior'] = 'fire_out'
                self.now = 339
                self.call('__bfDrainInput', None)
                self.assertFalse(self.executed)
                self.now = 340
                self.call('__bfDrainInput', None)
                self.call('__bfDrainInput', None)
                self.assertEqual(self.executed, [(1, 42)])
                self.assertIsNone(self.global_['__bfInputTimer'])
                self.assertEqual(figure['__bfBursts'], [])

    def test_first_shot_packet_arms_guard_before_native_ack_releases_repeat_attack(self):
        activator = dict(coolDownBlock=False,
                         __bfRequestFireOrig=lambda *args:self.executed.append('fire'))
        connection = dict(__bfRecoveryNotifyOrig=lambda cmd:
                          self.call('__bfRequest1', activator, 1, 42))
        self.call('__bfRecoveryNotify', connection,
                  dict(messID='faShot', params=dict(id=0, status=1, recovery_ms=250)))
        self.assertFalse(self.executed)
        self.assertEqual(len(self.timers), 1)
        self.now = 349
        self.call('__bfDrainInput', None)
        self.assertFalse(self.executed)
        self.now = 350
        self.call('__bfDrainInput', None)
        self.call('__bfDrainInput', None)
        self.assertEqual(self.executed, ['fire'])

    def test_native_animation_method_has_no_accelerated_playback_wrapper(self):
        from action_recovery_client import patches
        spec = patches(fixture.w.Asm, fixture.w.UNDEF)
        self.assertNotIn('__bfPlayAnimation', self.fx.functions)
        self.assertFalse(any(path == ('core', 'location', 'Char') and method == 'playAnimation'
                             for path, method, *_ in spec['wraps']))

    def test_old_frame_metadata_is_ignored_while_native_shot_and_recovery_are_preserved(self):
        scene, figure = self.fx.scene()
        self.call('__bfAim', scene, dict(aim=0, num_shots=1, seq=1))
        received = []
        def native_shot(event):
            received.append(event)
            self.call('__bfFire', scene, dict(gunnerID=0, access=True, shot=True, seq=1))
        location = dict(__bfLocationShotOrig=native_shot)
        event = dict(param=dict(id=0, status=0, recovery_ms=150, animation_frames=9))
        self.call('__bfLocationShot', location, event)
        self.assertEqual(received, [event])
        self.assertEqual(self.global_['__bfRecoveryUntil'], 250)
        self.assertNotIn('__bfPlayback', figure)
        self.assertNotIn('__bfShotTiming', self.global_)
        self.assertEqual(self.fx.reported, [1])

    def test_refused_repeat_fire_does_not_discard_the_previous_native_visual(self):
        _scene, figure = self.stalled_shot()
        previous = figure['__bfBursts'][0]
        self.now = 220
        owner = dict(__bfRequestFireOrig=lambda *args:self.executed.append('refused'))
        self.call('__bfRequest1', owner, 1, 42)
        self.assertEqual(self.executed, ['refused'])
        self.assertIs(figure['__bfBursts'][0], previous)
        self.assertEqual(figure['behavior'], 'fire')
        self.assertEqual([event['seq'] for event in figure['burstArr']], [1])
        self.assertEqual(self.fx.reported, [1])
        self.assertFalse(self.timers)

    def test_enemy_recovery_does_not_block_own_commands(self):
        connection=dict(__bfRecoveryNotifyOrig=lambda cmd:None)
        self.call('__bfRecoveryNotify',connection,dict(messID='caHit',params=dict(id=123,recovery_ms=440)))
        owner=dict(__bfRequestMoveOrig=lambda a,b:self.executed.append('move'))
        self.call('__bfRequest0',owner,'cell',None)
        self.assertEqual(self.executed,['stop-auto','move'])
        self.assertEqual(self.timers,[])

    def test_clan_hit_keeps_native_damage_but_does_not_start_or_refresh_exit_timer(self):
        panel=dict(__bfExitTimerOrig=lambda:self.executed.append('timer'))
        def hit(cmd):
            self.executed.append('native-hit')
            self.call('__bfExitTimer',panel)
        connection=dict(__bfRecoveryNotifyOrig=hit)
        for kind in ('faHit','caHit'):
            self.call('__bfRecoveryNotify',connection,dict(messID=kind,params=dict(no_war=1)))
        self.assertEqual(self.executed,['native-hit','native-hit'])
        self.call('__bfRecoveryNotify',connection,dict(messID='faHit',params={}))
        self.assertEqual(self.executed[-2:],['native-hit','timer'])
        self.call('__bfExitTimer',panel)
        self.assertEqual(self.executed[-1],'timer')

    def test_location_change_discards_pending_input_and_timer(self):
        self.global_['__bfRecoveryUntil']=500
        owner=dict(__bfRequestHealOrig=lambda a:self.executed.append('move'))
        self.call('__bfRequest4',owner,'cell')
        self.master['currentLocation']={"new":True}
        self.now=600
        self.call('__bfDrainInput',None)
        self.assertNotIn('move',self.executed)
        self.assertIsNone(self.global_['__bfPendingInput'])
        self.assertIsNone(self.global_['__bfInputTimer'])

    def test_native_transition_cannot_remove_next_attack_animation(self):
        scene,figure=self.fx.scene()
        def native_aim(obj):
            figure.update(next=None,onEnterFrame='play',behavior='fire_in')
        scene['__bfAimOrig']=native_aim
        figure['__bfNextSequenceOrig']=lambda:figure.update(onEnterFrame=None,behavior='stand')
        for i in (1,2):
            self.call('__bfAim',scene,dict(aim=0,num_shots=1,seq=i))
            self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=i))
        figure['burstArr'].shift()
        figure['next']='stand'
        self.call('__bfVisualFinal',scene,dict(target=figure,data='fire_out'))
        self.assertTrue(figure['__bfAdvanceReady'])
        self.call('__bfNextSequence',figure)
        self.assertEqual(figure['onEnterFrame'],'play')
        self.assertEqual(figure['behavior'],'fire_in')
        self.assertFalse(figure['__bfAdvanceReady'])

    def test_disabled_model_animation_does_not_wait_for_missing_final_frame(self):
        scene,figure=self.fx.scene()
        figure.update(animationEnabled=False,isActive=True)
        self.call('__bfAim',scene,dict(aim=0,num_shots=1,seq=1))
        self.call('__bfFire',scene,dict(gunnerID=0,access=True,shot=True,seq=1))
        self.assertEqual(self.fx.applied,[1])
        self.assertFalse(figure.get('__bfBursts'))
        self.assertFalse(self.call('__bfWaiting',None))

    def test_native_visual_still_guards_other_actions_but_not_a_ready_firearm_request(self):
        _,figure=self.fx.scene()
        figure.update(animationEnabled=True,isActive=True,onEnterFrame=True,
                      behavior='fire',__bfBursts=Arr([dict(got=1, melee=False)]))
        self.global_['__bfOwnerFigure']=figure
        self.global_['__bfRecoveryUntil']=100
        self.assertTrue(self.call('__bfWaiting',None))
        self.assertFalse(self.call('__bfWaiting', None, True))
        figure['behavior'] = 'fire_out'
        self.assertTrue(self.call('__bfWaiting', None))
        self.assertFalse(self.call('__bfWaiting', None, True))
        for behavior in ('stand','run'):
            figure['behavior']=behavior
            self.assertFalse(self.call('__bfWaiting',None))
        figure['behavior']='fire'
        figure['animationEnabled']=False
        self.assertFalse(self.call('__bfWaiting',None))

    def test_heal_and_swap_run_once_on_firing_completion_without_reclick(self):
        for wrapper,method,args,label in (
            ('__bfRequest4','__bfRequestHealOrig',('med',),'heal'),
            ('__bfRequest8','__bfRequestSwapOrig',(),'swap')):
            with self.subTest(action=label):
                self.call('__bfClearInput',None)
                scene,figure=self.fx.scene()
                figure.update(id=0,behavior='fire',animationEnabled=True,isActive=True,
                              onEnterFrame=True,__bfScene=scene,
                              __bfBursts=Arr([dict(got=1,events=Arr())]))
                self.global_['__bfOwnerFigure']=figure
                self.global_['__bfRecoveryUntil']=200
                owner={method:lambda *a:self.executed.append(label)}
                self.now=100
                self.call(wrapper,owner,*args)
                self.now=200
                self.call('__bfDrainInput',None)
                self.assertNotIn(label,self.executed)
                figure['__bfNextSequenceOrig']=lambda:figure.update(behavior='stand')
                self.call('__bfNextSequence',figure)
                self.call('__bfDrainInput',None)
                self.assertEqual(self.executed.count(label),1)
                self.assertIsNone(self.global_['__bfPendingInput'])
                self.assertIsNone(self.global_['__bfInputTimer'])

    def test_authoritative_stop_keeps_actual_position_without_cutting_shot(self):
        scene,figure=self.fx.scene()
        figure.update(__bfBursts=Arr([dict(got=1)]),behavior='fire')
        scene['__bfFinishMoveOrig']=lambda e:figure.update(behavior='stand')
        scene['__bfPositionOrig']=lambda e:figure.update(behavior='run')
        scene['placeWalker']=lambda f,x,y:f.update(_x=x,_y=y)
        event=dict(walker=dict(id=0,x=40,y=50,__bfStoppingMove=True))
        self.call('__bfPosition',scene,event)
        self.call('__bfFinishMove',scene,event)
        self.assertEqual(figure['behavior'],'fire')
        self.assertEqual((figure['_x'],figure['_y']),(40,50))
        figure['__bfBursts']=Arr()
        self.call('__bfPosition',scene,event)
        self.assertEqual(figure['behavior'],'run')
        self.call('__bfFinishMove',scene,event)
        self.assertEqual(figure['behavior'],'stand')

    def test_authoritative_new_movement_drops_stale_observer_firing_pose(self):
        scene,figure=self.fx.scene()
        self.call('__bfAim',scene,dict(aim=17,num_shots=1,seq=1))
        self.call('__bfFire',scene,dict(gunnerID=17,access=True,seq=1))
        figure['behavior']='fire'
        scene['__bfPositionOrig']=lambda e:figure.update(behavior='run')
        self.call('__bfPosition',scene,dict(walker=dict(id=17,x=40,y=50)))
        self.assertEqual(figure['behavior'],'run')
        self.assertEqual(figure['__bfBursts'],[])
        self.assertEqual(self.fx.reported,[1])
        self.assertEqual(self.fx.applied,[])

    def test_stop_after_swap_preserves_holster_and_draw_without_blocking_new_walk(self):
        for phase in ('arm_out','arm_in'):
            with self.subTest(phase=phase):
                scene,figure=self.fx.scene()
                figure.update(behavior=phase)
                scene['__bfFinishMoveOrig']=lambda e:figure.update(behavior='stand')
                scene['__bfPositionOrig']=lambda e:figure.update(behavior='run')
                scene['placeWalker']=lambda f,x,y:f.update(_x=x,_y=y)
                walker=dict(id=0,x=40,y=50)
                event=dict(walker=walker)
                def stop(pos):
                    walker.update(x=pos,y=50)
                    self.call('__bfPosition',scene,event)
                    self.call('__bfFinishMove',scene,event)
                walker['__bfStopMoveOrig']=stop
                self.call('__bfBreakMove',walker,60)
                self.assertEqual(figure['behavior'],phase)
                self.assertEqual((figure['_x'],figure['_y']),(60,50))
                self.assertFalse(walker['__bfStoppingMove'])
                # A real new step is allowed to replace the weapon animation.
                self.call('__bfPosition',scene,event)
                self.assertEqual(figure['behavior'],'run')
                self.call('__bfFinishMove',scene,event)
                self.assertEqual(figure['behavior'],'stand')

    def panel(self):
        equip=dict(transferStack=Arr())
        panel=dict(equipment=equip,changeFlag=True)
        def native():
            if panel['changeFlag']:
                panel['changeFlag']=False
                equip['transferStack'].push('pending')
                self.executed.append('swap-sent')
        panel['__bfPanelSwapOrig']=native
        panel['changeWeapon']=lambda:self.call('__bfPanelSwap',panel)
        return panel,equip

    def transfer_fixture(self, allowed):
        sent, callbacks, restored = [], [], []
        self.fx.env['lol']['data'] = dict(BigUINT=lambda oid: oid, BigUINTCluster=lambda oid: oid)
        self.fx.env['lol']['server'] = dict(
            mess=dict(CSM_SSMove=lambda source, dest, oid: (source, dest, oid)),
            XMLCCallStack=dict(addCall=lambda *args: callbacks.append(args)))
        self.fx.env['lol']['gpui'] = dict(DDEvents=dict(TRANSFER_ERROR='transferError'))
        for fn in self.fx.functions.values():
            fn.closure.update(self.fx.env)
        equip=dict(transferStack=Arr(), checkTransfer=lambda transfer: True,
                   XMC=dict(Send=lambda message: sent.append(message) or allowed[0]),
                   transferAck='nativeAck',
                   __applyTransfer=lambda success, transfer: restored.append((success, transfer)),
                   dispatchEvent=lambda event: self.executed.append(event['type']))
        transfer=dict(item=dict(id='weapon'), **{'from':dict(maskIndex=2,index=1)},
                      to=dict(maskIndex=2,index=0))
        return equip,transfer,sent,callbacks,restored

    def swap_hands(self, primary='A', secondary='B'):
        equip,_,sent,callbacks,_=self.transfer_fixture([True])
        self.master['gamer']['equipment']=equip
        panel=dict(equipment=equip,changeFlag=True)
        hands=[dict(maskIndex=2,index=i,item=dict(id=oid) if oid else None)
               for i,oid in enumerate((primary,secondary))]
        def change_primary():
            # PersEquip.changePrimary always prefers the occupied secondary.
            source,dest=hands[::-1] if hands[1]['item'] else hands
            transfer={'from':source,'to':dest,'item':source['item']}
            equip['transferStack'].push(transfer)
            self.call('__bfTransferRequest',equip,transfer)
        def change_weapon():
            if panel['changeFlag']:
                panel['changeFlag']=False
                self.call('__bfRequest8',equip)
        def apply(success):
            transfer=equip['transferStack'].shift()
            if success:
                a,b=transfer['from'],transfer['to']
                a['item'],b['item']=b['item'],a['item']
                panel['changeFlag']=True
        def ack(success=True):
            self.assertEqual(len(callbacks),1)
            self.assertEqual(callbacks.pop(0),('cmdAck',equip,'nativeAck'))
            self.call('__bfApplyTransfer',equip,success)
        equip.update(__bfRequestSwapOrig=change_primary,__bfApplyTransferOrig=apply)
        panel.update(__bfPanelSwapOrig=change_weapon,
                     changeWeapon=lambda:self.call('__bfPanelSwap',panel))
        return panel['changeWeapon'],ack,hands,sent,callbacks

    def test_death_blocks_new_swaps_but_applies_outstanding_ack(self):
        press,ack,hands,sent,callbacks=self.swap_hands()
        dispatcher={}
        self.fx.env['lol']['server']['SCMCommands']=dict(instance=dispatcher)
        press()
        press()
        dispatcher['__lcDeathAt']=2
        self.global_['__bfMoveIntent']=dict(waitingSwap=True,location=self.master['currentLocation'])
        ack()
        self.assertIsNone(self.global_['__bfMoveIntent'])
        self.assertEqual([h['item']['id'] for h in hands],['B','A'])
        press()
        self.call('__bfRequest8',self.master['gamer']['equipment'])
        dispatcher.clear()
        self.master['currentState']='dead'
        press()
        self.assertEqual(len(sent),1)
        self.assertFalse(callbacks)
        self.master['currentState']='loc'
        press()
        ack()
        self.assertEqual([h['item']['id'] for h in hands],['A','B'])

    def test_double_swap_returns_to_original_hands_using_confirmed_slots(self):
        for before,expected in (
                (('A','B'),[(513,512,'B'),(513,512,'A')]),
                (('A',None),[(512,513,'A'),(513,512,'A')]),
                ((None,'B'),[(513,512,'B'),(512,513,'B')])):
            with self.subTest(before=before):
                press,ack,hands,sent,callbacks=self.swap_hands(*before)
                self.global_['__bfMoveIntent']=dict(retried=False)
                press()
                press()
                self.assertIsNone(self.global_['__bfMoveIntent'])
                self.assertIn('stop-auto',self.executed)
                self.assertEqual(sent,expected[:1])
                ack()
                self.assertEqual(sent,expected)
                ack()
                self.assertEqual(tuple(h['item'] and h['item']['id'] for h in hands),before)
                self.assertEqual((callbacks,self.timers),([],[]))
                self.assertIsNone(self.global_['__bfSwap'])

    def test_rapid_swap_keeps_only_the_requested_final_hand(self):
        for count in (1,3,4,10):
            with self.subTest(count=count):
                press,ack,hands,sent,callbacks=self.swap_hands()
                for _ in range(count):
                    press()
                self.assertEqual(len(sent),1)
                ack()
                if count % 2 == 0:
                    ack()
                self.assertEqual(hands[0]['item']['id'],'B' if count % 2 else 'A')
                self.assertEqual(callbacks,[])

    def test_refused_first_swap_discards_repeat_and_next_press_still_works(self):
        press,ack,hands,sent,callbacks=self.swap_hands()
        press()
        press()
        ack(False)
        self.assertEqual((len(sent),callbacks,hands[0]['item']['id']),(1,[],'A'))
        press()
        ack()
        self.assertEqual((len(sent),callbacks,hands[0]['item']['id']),(2,[],'B'))

    def test_move_after_double_swap_follows_return_and_only_keeps_last_click(self):
        for accepted in (True,False):
            with self.subTest(accepted=accepted):
                press,ack,_,sent,callbacks=self.swap_hands()
                moves=[]
                owner=dict(__bfRequestMoveOrig=lambda cell,n:moves.append((cell,n,len(sent))))
                owner['movePlayer']=lambda cell,n:self.call('__bfRequest0',owner,cell,n)
                owner['movePlayer']('before',0)
                press()
                press()
                owner['movePlayer']('first',1)
                owner['movePlayer']('last',2)
                self.call('__bfRetryMove',dict(__bfRetryMoveOrig=lambda obj:None),
                          dict(param=dict(id=0,recovery_ms=80)))
                self.assertEqual(moves,[('before',0,0)])
                self.assertEqual(self.timers,[])
                ack(accepted)
                self.assertEqual(moves,[('before',0,0),('last',2,2 if accepted else 1)])
                self.assertFalse(self.global_['__bfMoveIntent'].get('waitingSwap'))
                if accepted:
                    ack()
                self.assertEqual((len(moves),callbacks),(2,[]))

    def test_inventory_drag_cannot_claim_a_weapon_repeat(self):
        press,ack,hands,sent,callbacks=self.swap_hands()
        equip=self.master['gamer']['equipment']
        transfer={'from':hands[1],'to':hands[0],'item':hands[1]['item']}
        equip['transferStack'].push(transfer)
        self.call('__bfTransferRequest',equip,transfer)
        press()
        ack()
        self.assertEqual((len(sent),callbacks),(1,[]))

    def test_swap_repeat_does_not_cross_scene_reset_or_other_inventory_transfer(self):
        for event in ('leave','clear','other','new-owner'):
            with self.subTest(event=event):
                self.call('__bfClearInput',None)
                press,ack,_,sent,callbacks=self.swap_hands()
                press()
                press()
                if event == 'leave':
                    self.master['currentLocation']=dict(name='elsewhere')
                elif event == 'clear':
                    self.call('__bfClearInput',None)
                elif event == 'other':
                    self.master['gamer']['equipment']['transferStack'].push(dict(item='other'))
                else:
                    self.master['gamer']['equipment']=dict(other=True)
                ack()
                self.assertEqual((len(sent),callbacks),(1,[]))

    def test_death_cancels_swap_waiting_for_shot_recovery(self):
        press,ack,_,sent,callbacks=self.swap_hands()
        self.global_['__bfRecoveryUntil']=200
        press()
        self.assertTrue(self.global_['__bfPendingInput'])
        self.fx.env['lol']['server']['SCMCommands']=dict(instance=dict(__lcDeathAt=1))
        self.now=200
        self.call('__bfDrainInput',None)
        self.assertIsNone(self.global_['__bfPendingInput'])
        self.assertEqual((sent,callbacks),([],[]))

    def test_double_swap_during_committed_recovery_cancels_only_unsent_toggle(self):
        press,ack,_,sent,callbacks=self.swap_hands()
        self.global_['__bfRecoveryUntil']=200
        press()
        press()
        self.assertEqual(self.cleared,[1])
        self.assertIsNone(self.global_['__bfPendingInput'])
        self.assertEqual(self.global_['__bfRecoveryUntil'],200)
        press()
        self.assertEqual((sent,callbacks),([],[]))
        self.now=200
        self.call('__bfDrainInput',None)
        self.assertEqual(len(sent),1)
        ack()
        self.assertEqual(callbacks,[])

    def test_locally_filtered_weapon_swap_does_not_leave_a_permanent_queue_lock(self):
        allowed=[False]
        equip,transfer,sent,callbacks,restored=self.transfer_fixture(allowed)
        equip['transferStack'].push(transfer)
        self.call('__bfTransferRequest',equip,transfer)
        self.assertEqual(equip['transferStack'],[])
        self.assertEqual(callbacks,[])
        self.assertEqual(restored,[(False,transfer)])
        self.assertEqual(sent,[(513,512,'weapon')])
        self.assertIn('transferError',self.executed)
        # Loading ends: the next click sends one ordinary request and ACK.
        allowed[0]=True
        equip['transferStack'].push(transfer)
        self.call('__bfTransferRequest',equip,transfer)
        self.assertEqual(len(equip['transferStack']),1)
        self.assertEqual(callbacks,[('cmdAck',equip,'nativeAck')])
        self.assertEqual(len(restored),1)

    def test_unsent_second_transfer_preserves_first_inflight_request_and_fifo(self):
        equip,transfer,_,callbacks,restored=self.transfer_fixture([False])
        first=dict(item=dict(id='already-sent'))
        equip['transferStack'].push(first)
        equip['transferStack'].push(transfer)
        self.call('__bfTransferRequest',equip,transfer)
        self.assertEqual(equip['transferStack'],[first])
        self.assertIs(equip['transferStack'][0],first)
        self.assertEqual(callbacks,[])
        self.assertEqual(restored,[(False,transfer)])

    def test_invalid_transfer_is_cancelled_without_sending_or_removing_other_entries(self):
        equip,transfer,sent,callbacks,restored=self.transfer_fixture([True])
        equip['checkTransfer']=lambda obj: False
        equip['transferStack'].push(transfer)
        self.call('__bfTransferRequest',equip,transfer)
        self.call('__bfCancelUnsentTransfer',equip,transfer)
        self.assertEqual((equip['transferStack'],sent,callbacks),([],[],[]))
        self.assertEqual(restored,[(False,transfer)])

    def test_accepted_transfer_remains_locked_until_native_ack(self):
        equip,transfer,_,callbacks,restored=self.transfer_fixture([True])
        equip['transferStack'].push(transfer)
        self.call('__bfTransferRequest',equip,transfer)
        self.assertEqual(equip['transferStack'],[transfer])
        self.assertEqual(len(callbacks),1)
        self.assertEqual(restored,[])
        self.assertNotIn('transferError',self.executed)

    def test_panel_swap_queues_before_lock_then_allows_later_swaps_and_refusal_retry(self):
        panel,equip=self.panel()
        self.global_['__bfRecoveryUntil']=200
        self.call('__bfPanelSwap',panel)
        self.assertTrue(panel['changeFlag'])
        self.assertEqual(equip['transferStack'],[])
        self.now=200
        self.call('__bfDrainInput',None)
        self.assertEqual(self.executed.count('swap-sent'),1)
        self.call('__bfPanelSwap',panel)
        self.assertEqual(self.executed.count('swap-sent'),1) # in-flight guard
        for success in (True,False,True):
            equip['transferStack'].shift()
            if success:
                panel['changeFlag']=True # native changePrimary event
            self.call('__bfPanelSwap',panel)
        self.assertEqual(self.executed.count('swap-sent'),4)

    def test_replaced_swap_never_leaves_native_panel_locked(self):
        panel,equip=self.panel()
        self.global_['__bfRecoveryUntil']=200
        self.call('__bfPanelSwap',panel)
        owner=dict(__bfRequestMoveOrig=lambda *args:self.executed.append('move'))
        self.call('__bfRequest0',owner,'hex',None)
        self.now=200
        self.call('__bfDrainInput',None)
        self.assertNotIn('swap-sent',self.executed)
        self.assertTrue(panel['changeFlag'])
        self.call('__bfPanelSwap',panel)
        self.assertEqual(self.executed.count('swap-sent'),1)

    def test_equipment_actions_defer_before_registering_ack_or_ui_side_effects(self):
        for index,method,args in (
                (9,'__bfEquipLoadOrig',('gun','ammo')),
                (10,'__bfEquipUnloadOrig',('gun',)),
                (11,'__bfEquipModeOrig',(1,)),
                (12,'__bfEquipHealOrig',()),
                (13,'__bfEquipEatOrig',())):
            with self.subTest(action=method):
                self.call('__bfClearInput',None)
                self.now=100
                self.global_['__bfRecoveryUntil']=200
                effects=[]
                owner={method:lambda *a:effects.append(('ack/UI',a))}
                if index in (10, 11):
                    owner['gamer'] = dict(itemActivator=dict(coolDownBlock=False), removeEventListener=lambda *a:None)
                self.call('__bfRequest'+str(index),owner,*args)
                self.assertEqual(effects,[])
                self.now=200
                self.call('__bfDrainInput',None)
                self.call('__bfDrainInput',None)
                self.assertEqual(effects,[('ack/UI',args)])
                self.call('__bfRequest'+str(index),owner,*args)
                self.assertEqual(len(effects),2)

    def test_replaced_reload_unload_or_mode_cannot_consume_healing_ack(self):
        for index,method,args in (
                (9,'__bfEquipLoadOrig',('gun','ammo')),
                (10,'__bfEquipUnloadOrig',('gun',)),
                (11,'__bfEquipModeOrig',(1,))):
            self.call('__bfClearInput',None)
            self.now=100
            self.global_['__bfRecoveryUntil']=200
            listeners=[]
            owner={method:lambda *a:listeners.append(method)}
            self.call('__bfRequest'+str(index),owner,*args)
            healer=dict(__bfEquipHealOrig=lambda:listeners.append('heal'))
            self.call('__bfRequest12',healer)
            self.now=200
            self.call('__bfDrainInput',None)
            self.assertEqual(listeners,['heal'])
            self.assertIsNone(self.global_['__bfPendingInput'])
            self.assertIsNone(self.global_['__bfInputTimer'])

    def test_taking_damage_preserves_committed_shot_but_not_death(self):
        scene,figure=self.fx.scene()
        figure.update(__bfBursts=Arr([dict(got=1)]),behavior='fire',_x=20,_y=100)
        scene['__bfHitTargetOrig']=lambda event:self.executed.append('damage-animation')
        result=self.call('__bfHitTarget',scene,dict(targetID=0))
        self.assertEqual(result,dict(x=20,y=50))
        self.assertNotIn('damage-animation',self.executed)
        self.global_['__bfRecoveryUntil']=500
        self.global_['__bfPendingInput']=dict(owner={},method='unused')
        figure['__bfBursts']=Arr()
        self.call('__bfDead',scene,dict(dead=0))
        self.assertEqual(self.global_['__bfRecoveryUntil'],0)
        self.assertIsNone(self.global_['__bfPendingInput'])


if __name__=='__main__':
    run_cases(ActionRecoveryClient)
