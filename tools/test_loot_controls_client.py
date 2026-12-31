"""Execute loot shortcut AVM1, including modal and in-flight request guards."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from testkit import run_cases
import widescreen as w
from loot_controls_client import patches
from client_lifecycle import patches as lifecycle_patches


class LootControls(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.now = 0
        def message(code,obj):
            result=dict(code=code,obj=obj)
            result['addProp']=lambda key,value: result.update({key:value})
            return result
        self.keys = dict(enabled=True, checkFilter=lambda name: name == 'loot',
                         addEventListener=lambda *a: self.calls.append(('add', a)),
                         removeEventListener=lambda *a: self.calls.append(('remove', a)))
        self.env = dict(String=str, _global={}, lol=dict(
            core=dict(SceneShifter=dict(hotKeyManager=self.keys), player=dict(Loot=dict(UPD_GET_ALL=3))),
            data=dict(BigUINT=lambda v: v, BigUINTCluster=lambda v: v),
            server=dict(mess=dict(CSM_SSUpdate=message),
                        XMLCCallStack=dict(addCall=lambda *a: self.calls.append(('ack', a))))))
        self.env['flash'] = dict(filters=dict(GlowFilter=lambda *args: args))
        self.env['getTimer'] = lambda: self.now
        self.functions = {}
        for name, params, body in patches(w.Asm, w.UNDEF)['globals']:
            fn = Function(params, body.assemble(), self.env)
            self.functions[name] = self.env['_global'][name] = fn

    def call(self, name, owner, *args):
        return self.functions[name].invoke(owner, args)

    def loot_panel(self, count, cost=0):
        drawn = []
        ground = dict(itemStack=Arr(range(count)))
        def step():
            drawn.append(ground['itemStack'].shift())
            self.now += cost
            if not ground['itemStack']:
                ground['onEnterFrame'] = None
        ground['_addItem'] = step
        def init():
            ground['onEnterFrame'] = ground['_addItem']
        panel = dict(lootBag_mc=ground, bag_mc=dict(_addItem=step),
                     __lootInitOrig=init, __lootKillOrig=lambda: None)
        self.call('__lootInit', panel)
        self.assertIs(panel['bag_mc']['_addItem'], step)
        self.assertIs(ground['onEnterFrame'], self.functions['__lootFrame'])
        return panel, ground, drawn

    def test_loot_starts_several_cards_in_order_and_keeps_native_completion(self):
        panel, ground, drawn = self.loot_panel(14)
        for expected in (6, 12, 14):
            ground['onEnterFrame'].invoke(ground, [])
            self.assertEqual(drawn, list(range(expected)))
        self.assertIsNone(ground['onEnterFrame'])
        self.assertEqual(ground['itemStack'], [])

    def test_slow_frames_and_metadata_batches_yield_without_dropping_rows(self):
        for cost, count in ((2, 2), (7, 1)):
            _, ground, drawn = self.loot_panel(10, cost)
            ground['onEnterFrame'].invoke(ground, [])
            self.assertEqual(drawn, list(range(count)))
            self.assertEqual(ground['itemStack'], list(range(count, 10)))
        _, ground, _ = self.loot_panel(90)
        ground['__lootStep'] = lambda: ground['itemStack'].splice(0, 64)
        ground['onEnterFrame'].invoke(ground, [])
        self.assertEqual(ground['itemStack'], list(range(64, 90)))

    def test_loot_does_not_spin_on_retry_or_process_replacement_queue(self):
        _, ground, _ = self.loot_panel(4)
        def retry():
            ground['itemStack'].push(ground['itemStack'].shift())
        ground['__lootStep'] = retry
        ground['onEnterFrame'].invoke(ground, [])
        self.assertEqual(ground['itemStack'], [1, 2, 3, 0])
        def replace():
            self.calls.append('replace')
            ground['itemStack'] = Arr([7, 8])
        ground['__lootStep'] = replace
        ground['onEnterFrame'].invoke(ground, [])
        self.assertEqual(self.calls.count('replace'), 1)

    def test_loot_close_stops_batch_and_preserves_unrelated_handlers(self):
        panel, ground, drawn = self.loot_panel(8)
        native = ground['__lootStep']
        self.call('__lootInit', panel)
        self.assertIs(ground['__lootStep'], native)
        frame = ground['onEnterFrame']
        self.call('__lootKill', panel)
        frame.invoke(ground, [])
        self.assertEqual(drawn, [])
        self.assertIs(ground['_addItem'], native)
        self.assertIsNone(ground['onEnterFrame'])
        self.call('__lootInit', panel)
        other = lambda: None
        ground['onEnterFrame'] = other
        self.call('__lootKill', panel)
        self.assertIs(ground['onEnterFrame'], other)

    def test_default_is_a_native_configurable_setting(self):
        owner = dict(hotKeyArr={}, __lootDefaultsOrig=lambda: self.calls.append('native'))
        self.call('__lootDefaults', owner)
        self.assertEqual(owner['hotKeyArr']['LOOT_TAKE_ALL']['keyCode'], [69])
        self.assertEqual(owner['hotKeyArr']['LOOT_TAKE_ALL']['about'], 'Взять всё из мешка')
        self.assertEqual(self.calls, ['native'])

    def test_only_loot_filter_gets_the_new_action(self):
        owner = dict(lootArr=Arr(), locationArr=Arr(), __lootFiltersOrig=lambda: None)
        self.call('__lootFilters', owner)
        self.assertEqual(owner['lootArr'], ['LOOT_TAKE_ALL'])
        self.assertEqual(owner['locationArr'], [])

    def test_input_and_other_modal_windows_block_take_all(self):
        panel = dict(loot=dict(status=True), transferAll=lambda: self.calls.append('take'))
        self.call('__lootTakeKey', panel)
        self.keys['enabled'] = False
        self.call('__lootTakeKey', panel)
        self.keys.update(enabled=True, checkFilter=lambda name: False)
        self.call('__lootTakeKey', panel)
        self.keys['checkFilter'] = lambda name: True
        panel['loot']['status'] = False
        self.call('__lootTakeKey', panel)
        self.assertEqual(self.calls, ['take'])

    def test_repeat_request_waits_for_ack_and_failure_allows_retry(self):
        owner = dict(status=True, XMC=dict(Send=lambda msg: self.calls.append(msg) or True),
                     allTranferAck=lambda obj: None, __lootTransferAckOrig=lambda obj: None)
        self.call('__lootTransferAll', owner)
        self.call('__lootTransferAll', owner)
        self.assertEqual(len(self.calls), 2)  # one message, one registered ack
        self.assertEqual(self.calls[0]['partial'],1)
        self.assertEqual(self.calls[0]['confirm_loot'],1)
        self.call('__lootTransferAck', owner, dict(param=dict(res=1)))
        self.call('__lootTransferAll', owner)
        self.assertEqual(len(self.calls), 4)

    def test_failed_send_does_not_leave_pending_command(self):
        owner = dict(status=True, XMC=dict(Send=lambda msg: False))
        self.call('__lootTransferAll', owner)
        self.assertFalse(owner.get('__lootTakePending'))
        self.assertEqual(self.calls, [])

    def test_confirmed_pickup_handles_changed_bag_early_close_and_new_character(self):
        for state in ('open', 'closed', 'relogin'):
            owner, bag, rows, healing = self.inventory()
            old = dict(oID='gone')
            med = dict(oID='med', medicine=True)
            ammo = dict(oID='ammo', heapable=True)
            ground = [old, med]
            self.env['lol']['core']['objects'] = dict(Heapable=dict(prototype=dict(
                isPrototypeOf=lambda item: item.get('heapable', False))))
            owner.update(status=True, bag=bag, heapStack=Arr(),
                         lootBag=dict(getItems=lambda: ground, getItem=lambda oid: next((i for i in ground if i['oID']==oid), None)),
                         createItem=lambda oid: {'ammo': ammo}[oid],
                         removeItem=lambda slot,item: ground.remove(item),
                         addItem=lambda slot,item: self.call('__lootAddItem',owner,slot,item,None),
                         joinHeapStack=lambda: None, XMC=dict(Send=lambda msg: True),
                         allTranferAck=self.functions['__lootTransferAck'],
                         __lootTransferAckOrig=lambda obj: self.fail('stale full bag'))
            self.calls.clear()
            self.call('__lootTransferAll', owner)
            channel, target, callback = self.calls.pop()[1]
            self.assertEqual(channel, 'cmdAck')
            self.assertIsNot(callback, owner['allTranferAck'])
            owner['status'] = state == 'open'
            if state == 'relogin':
                self.env['lol']['core']['Master'] = dict(getInstance=lambda: dict(
                    gamer=dict(equipment=dict(bag=dict(other=True)))))
            callback.invoke(target, [dict(param=dict(res=0, loot_partial=0,
                                                     loot_taken=Arr(['med','ammo'])))])
            self.assertEqual(rows, [] if state == 'relogin' else [med, ammo])
            self.assertEqual(healing, [] if state == 'relogin' else [med])
            self.assertEqual(('loot-event','transferAll') in self.calls, state == 'open')
            self.assertIn(old, ground)

    def test_late_partial_receipt_after_reconnect_cannot_repopulate_either_bag(self):
        old, bag, old_rows, old_heals = self.inventory()
        old.update(status=True, bag=bag, XMC=dict(Send=lambda msg: True),
                   allTranferAck=lambda obj: self.fail('receipt belongs to retired equipment'))
        self.call('__lootTransferAll', old)
        channel, target, callback = self.calls.pop()[1]
        self.assertEqual(channel, 'cmdAck')
        _, _, rows, heals = self.inventory()
        callback.invoke(target, [dict(param=dict(res=0, loot_partial=1,
            loot_taken=Arr(['med']), loot_remaining=Arr(['trophy'])))])
        self.assertFalse(old_rows or old_heals or rows or heals)

    def test_refused_bulk_request_releases_pending_and_leaves_bag_unchanged(self):
        owner, bag, rows, heals = self.inventory()
        failures = []
        owner.update(bag=bag, __lootTakePending=True, __lootTransferAckOrig=failures.append)
        refusal = dict(param=dict(res=1))
        self.call('__lootTransferAck', owner, refusal)
        self.assertFalse(owner['__lootTakePending'])
        self.assertEqual(failures, [refusal])
        self.assertFalse(rows or heals)

    def test_success_without_receipt_uses_legacy_handler(self):
        owner = dict(__lootTransferAckOrig=self.calls.append)
        event = dict(param=dict(res=0))
        self.call('__lootTransferAck', owner, event)
        self.assertEqual(self.calls, [event])

    def test_partial_ack_moves_only_confirmed_items_and_keeps_window_open(self):
        owner,bag,rows,healing=self.inventory()
        med=dict(oID='med',medicine=True)
        ammo=dict(oID='ammo',heapable=True)
        trophy=dict(oID='trophy')
        expired=dict(oID='expired',medicine=True)
        ground=[med,ammo,trophy,expired]
        loot=dict(getItems=lambda: ground, getItem=lambda oid: next((r for r in ground if r['oID']==oid),None))
        self.env['lol']['core']['objects']=dict(Heapable=dict(prototype=dict(
            isPrototypeOf=lambda item: item.get('heapable',False))))
        heap=Arr()
        owner.update(lootBag=loot,bag=bag,heapStack=heap,__lootTakePending=True,
                     joinHeapStack=lambda: self.calls.append(('merge',list(heap))),
                     __lootTransferAckOrig=lambda obj: self.fail('must not move full bag or close window'))
        def remove(slot,item):
            self.assertIs(slot,loot)
            ground.remove(item)
        owner['removeItem']=remove
        owner['addItem']=lambda slot,item: self.call('__lootAddItem',owner,slot,item,None)
        ack=dict(param=dict(res=0,loot_partial=1,loot_taken=Arr(['med','ammo']),
                            loot_removed=Arr(['expired','missing'])))
        self.call('__lootTransferAck',owner,ack)
        self.assertEqual(ground,[trophy]);self.assertEqual(rows,[med,ammo])
        self.assertEqual(healing,[med]);self.assertEqual(heap,[ammo])
        self.assertFalse(owner['__lootTakePending'])
        # Duplicate/empty confirmations must not duplicate inventory entries.
        self.call('__lootTransferAck',owner,ack)
        self.call('__lootTransferAck',owner,dict(param=dict(res=0,loot_partial=1,loot_taken=Arr())))
        self.assertEqual(rows,[med,ammo]);self.assertEqual(ground,[trophy])

    def test_partial_receipt_reconciles_old_and_new_trophies_without_moving_them(self):
        owner, bag, rows, healing = self.inventory()
        ground = [dict(oID='gone'), dict(oID='kept'), dict(oID='gone2')]
        loot = dict(getItems=lambda: ground)
        owner.update(status=True, lootBag=loot, bag=bag, joinHeapStack=lambda: None,
                     removeItem=lambda slot, item: ground.remove(item),
                     addItem=lambda slot, item: ground.append(item),
                     createItem=lambda oid: dict(oID=oid))
        ack = dict(param=dict(res=0, loot_partial=1, loot_taken=Arr(),
                              loot_remaining=Arr(['kept', 'new'])))
        for _ in range(2):
            self.call('__lootTransferAck', owner, ack)
            self.assertEqual([r['oID'] for r in ground], ['kept', 'new'])
            self.assertFalse(rows)
        self.call('__lootTransferAck', owner, dict(param=dict(res=0, loot_partial=1)))
        self.assertEqual(len(ground), 2)

    def test_bulk_receipt_indexes_each_bag_once_and_ignores_duplicate_ids(self):
        owner, bag, rows, healing = self.inventory()
        rows.extend(dict(oID=str(i)) for i in range(500))
        ground = [dict(oID=str(i)) for i in range(500, 600)]
        reads = []
        bag.update(getItems=lambda: reads.append('bag') or rows,
                   getItem=lambda oid: self.fail('per-item inventory scan'))
        self.env['lol']['core']['objects'] = dict(Heapable=dict(prototype=dict(
            isPrototypeOf=lambda item: False)))
        owner.update(status=True, bag=bag, joinHeapStack=lambda: None,
                     lootBag=dict(getItems=lambda: reads.append('ground') or ground),
                     removeItem=lambda slot, item: ground.remove(item),
                     createItem=lambda oid: dict(oID=oid, medicine=True))
        ids = Arr([str(i) for i in range(499, 601)] + ['500', '600'])
        self.call('__lootTransferAck', owner, dict(param=dict(res=0, loot_partial=0, loot_taken=ids)))
        self.assertEqual(reads, ['bag', 'ground'])
        self.assertEqual(len(rows), 601)
        self.assertEqual(healing, [dict(oID='600', medicine=True)])
        self.assertFalse(ground)

    def test_close_removes_keyboard_and_transfer_listeners(self):
        panel = dict(loot=dict(removeEventListener=lambda *a: self.calls.append(('loot', a))),
                     transferAllOk=lambda: None, __lootKillOrig=lambda: self.calls.append('kill'))
        self.call('__lootKill', panel)
        self.assertEqual([c[0] if isinstance(c, tuple) else c for c in self.calls],
                         ['remove', 'loot', 'kill'])

    def test_batch_depth_matches_native_insertion_with_wide_and_sparse_fronts(self):
        import random
        rng = random.Random(117)
        for size in (64, 128, 40, 63, 24, 28, 32, 36, 39):
            rows = Arr()
            for i in range(40):
                left = rng.randrange(48)
                right = left + rng.randrange(18)
                # SceneObject.front is ordered by x. A sparse front can
                # skip a column, and the first match wins for repeated x.
                front = Arr([dict(x=left, y=i), dict(x=right, y=40-i)])
                rows.append(dict(left=front[0], right=front[-1], front=front, serial=i))

            def collision(obj, other):
                x = obj['point']['x']
                y = next((p['y'] for p in other['front'] if p['x'] == x), None)
                return 1 if y is not None and obj['point']['y'] > y else -1

            expected = list(rows)
            for i in range(size):
                x, y = rng.randrange(64), rng.randrange(50)
                point = dict(x=x, y=y)
                obj = dict(point=point, left=point, right=point, front=Arr([point]), serial=i+40)
                j = len(expected)
                while j and collision(obj, expected[j-1]) != 1:
                    j -= 1
                expected.insert(j, obj)
                rows.append(obj)
            depth = dict(objectList=rows, getSimpleCollision=collision)
            self.call('__bagOrder', {}, depth, 40)
            self.assertIs(depth['objectList'], rows)
            self.assertEqual(rows, expected)
            self.assertTrue(depth['redrawSceneFlag'])

    def test_batch_depth_uses_first_front_cell_and_inserts_ties_before_it(self):
        front = Arr([dict(x=0, y=8), dict(x=0, y=1), dict(x=3, y=4)])
        obstacle = dict(left=front[0], right=front[-1], front=front)
        def bag(x, y, label):
            point = dict(x=x, y=y)
            return dict(point=point, left=point, right=point, front=Arr([point]), label=label)
        low, tie, high = bag(0, 3, 'low'), bag(0, 8, 'tie'), bag(0, 9, 'high')
        gap, same = bag(1, 15, 'gap'), bag(0, 3, 'same')
        rows = Arr([obstacle, low, tie, high, gap, same])
        self.call('__bagOrder', {}, dict(objectList=rows), 1)
        self.assertEqual(rows, [same, gap, low, tie, obstacle, high])

    def test_loot_depth_handles_wide_front_and_single_cell_ties(self):
        def row(x, y, *other):
            p = dict(x=x, y=y)
            front = Arr([p, *other])
            return dict(point=p, left=p, right=front[-1], front=front, __lootRow=True)
        a = row(0, 3, dict(x=1, y=8))
        b = row(1, 10)
        c = row(1, 9)
        d = row(1, 10)
        rows = Arr([a, b, c, d])
        self.call('__bagOrder', {}, dict(objectList=rows), 2)
        for actual, expected in zip(rows, [a, c, d, b]):
            self.assertIs(actual, expected)
        self.assertEqual(len(rows), 4)

    def test_removal_index_handles_appends_reuse_duplicates_and_missing_cells(self):
        import math
        self.functions['__bagRemoveCell'].closure.update(Math=dict(floor=math.floor))
        cells = Arr(range(160))
        expected = list(cells)
        events = []
        def native(pos):
            if pos in cells:
                cells.remove(pos)
                events.append(pos)
        loc = dict(lootBagList=cells, __bagRemoveCellOrig=native,
                   dispatchEvent=lambda e: events.append(e['pos']))
        def remove(pos):
            events.clear()
            present = pos in expected
            if present:
                expected.remove(pos)
            self.call('__bagRemoveCell', loc, pos)
            self.assertEqual(events, [pos] if present else [])
            self.assertEqual(cells, expected)
        for pos in (157, 5, 0, 68):
            remove(pos)
        for pos in (0, 5, 202):
            cells.append(pos)
            expected.append(pos)
        for pos in (0, 202, 5, 155):
            remove(pos)
        ranks = loc['__bagRanks']
        remove(155)
        remove(203)
        self.assertIs(loc['__bagRanks'], ranks)
        cells.append(42)
        expected.append(42)
        remove(42)
        remove(42)
        for pos in list(reversed(expected)):
            remove(pos)

    def test_removal_during_dispatch_rechecks_slot_after_nested_splice(self):
        import math
        self.functions['__bagRemoveCell'].closure.update(Math=dict(floor=math.floor))
        cells = Arr(range(180))
        clips = Arr(dict(pos=i) for i in cells)
        def fallback(event):
            self.calls.append(event['pos'])
            clips.remove(next(b for b in clips if b['pos'] == event['pos']))
        scene = dict(lootBagList=clips, __bagRemovedOrig=fallback)
        def emit(event):
            if event['pos'] == 92:
                self.call('__bagRemoveCell', loc, 24)
            self.call('__bagRemoved', scene, event)
        loc = dict(lootBagList=cells, dispatchEvent=emit, __bagRemoveCellOrig=self.fail)
        scene['cursorManager'] = scene['depthManager'] = dict(
            removeObject=lambda _: None, removeFocus=lambda _: None)
        clips[24]['removeMovieClip'] = lambda: None
        self.call('__bagRemoveCell', loc, 92)
        self.assertEqual(self.calls, [92])
        self.assertEqual([b['pos'] for b in clips], cells)

    def test_large_bag_removal_preserves_order_and_rechecks_cell_before_cleanup(self):
        import math
        self.functions['__bagRemoveCell'].closure.update(Math=dict(floor=math.floor))
        cells = Arr(range(200))
        clips = Arr(dict(pos=i, removeMovieClip=lambda i=i: self.calls.append(('clip', i)))
                    for i in cells)
        def native(event):
            self.calls.append(('fallback', event['pos']))
        scene = dict(lootBagList=clips, __bagRemovedOrig=native,
                     depthManager=dict(removeObject=lambda b: self.calls.append(('depth', b['pos']))),
                     cursorManager=dict(removeFocus=lambda b: self.calls.append(('focus', b['pos']))))
        def emit(event):
            self.assertEqual(event['type'], 'removeBag')
            self.assertNotIn(event['pos'], cells)
            self.call('__bagRemoved', scene, event)
        loc = dict(lootBagList=cells, dispatchEvent=emit, __bagRemoveCellOrig=self.fail)
        for pos in (190, 25, 150, 2, 160, 45):
            self.calls.clear()
            self.call('__bagRemoveCell', loc, pos)
            self.assertEqual(self.calls, [('depth', pos), ('focus', pos), ('clip', pos)])
            self.assertEqual([b['pos'] for b in clips], cells)
        self.calls.clear()
        self.call('__bagRemoved', scene, dict(pos=44, __bagSlot=12))
        self.assertEqual(self.calls, [('fallback', 44)])
        self.assertEqual([b['pos'] for b in clips], cells)

    def test_depth_probe_cannot_remove_a_different_sprite_at_the_same_depth(self):
        import math
        self.functions['__bagRemoveObject'].closure.update(Math=dict(floor=math.floor))
        def row(i):
            sprite = dict(getDepth=lambda: i)
            return dict(sprite=sprite, _sprite=sprite, __lootRow=True)

        rows = Arr(row(i) for i in range(128))
        depth = dict(objectList=rows, __bagRemoveObjectOrig=self.calls.append)
        target = rows[64]
        stale = target['_sprite']
        stale['scObj'] = target
        target['sprite'] = dict(getDepth=lambda: 64)
        self.call('__bagRemoveObject', depth, stale)
        self.assertEqual(len(rows), 128)
        self.assertIs(rows[64], target)
        self.assertEqual(self.calls, [stale])

    def test_bag_removal_checks_identity_with_gaps_and_stale_depths(self):
        import math
        self.functions['__bagRemoveObject'].closure.update(Math=dict(floor=math.floor))
        def make(i):
            clip = dict(getDepth=lambda: i * 3)
            row = dict(sprite=clip, __lootRow=True)
            clip['scObj'] = row
            return row
        rows = Arr(make(i) for i in range(160))
        original = list(rows)
        expected = list(rows)
        calls = []
        depth = dict(objectList=rows, __bagRemoveObjectOrig=calls.append)
        for i in (0, 100, 159, 32, 57, 91):
            clip = original[i]['sprite']
            expected.remove(original[i])
            self.call('__bagRemoveObject', depth, clip)
            self.assertEqual(rows, expected)
        self.assertFalse(calls)
        stale = rows[0]['sprite']
        stale['getDepth'] = lambda: 9999
        for clip in (stale, make(10)['sprite'], dict(scObj=dict(__lootRow=False))):
            self.call('__bagRemoveObject', depth, clip)
            self.assertIs(calls[-1], clip)
            self.assertEqual(rows, expected)

    def test_walker_removal_requires_current_clip_and_exact_display_row(self):
        import math
        self.functions['__bagRemoveObject'].closure.update(Math=dict(floor=math.floor))
        players = {}
        probes = []
        rows = Arr()
        for i in range(160):
            def get_depth(i=i):
                probes.append(i)
                return i + 10
            clip = dict(id=i, getDepth=get_depth)
            row = dict(type='dynamic', sprite=clip)
            clip['scObj'] = row
            players[i] = clip
            rows.append(row)
        calls = []
        depth = dict(objectList=rows, reservedDepthsNum=10, target=dict(playerList=players),
                     __bagRemoveObjectOrig=calls.append)
        expected = list(rows)
        for i in (38, 122, 159):
            self.call('__bagRemoveObject', depth, players[i])
            expected.remove(players[i]['scObj'])
            self.assertEqual(rows, expected)
            self.assertFalse(calls)
            self.assertLessEqual(len(probes), 1 if i == 38 else 10)
            probes.clear()
        stale = players[17]
        players[17] = dict(id=17)
        players[25]['scObj'] = players[26]['scObj']
        players[52]['scObj']['type'] = 'static'
        for clip in (stale, players[25], players[52]):
            self.call('__bagRemoveObject', depth, clip)
            self.assertIs(calls[-1], clip)
            self.assertEqual(rows, expected)

    def test_live_snapshot_batches_only_active_scene_additions_and_marks_ownership(self):
        origin = dict(x=1, y=0)
        rows = Arr([dict(left=origin, right=origin, point=origin, front=Arr([origin]))])
        def sort(row):
            self.fail('unexpected incremental sort')
        depth = dict(objectList=rows, sortDisplayList=sort,
                     getSimpleCollision=lambda a, b: 1 if a['point']['y'] > b['point']['y'] else -1)
        marked = []
        location = dict(dispatchEvent=lambda e: marked.append(e['pos']))
        scene = dict(currentLocation=location, depthManager=depth)
        self.env['lol']['core']['SceneShifter']['locationScreen'] = dict(displayLoc=scene)
        def receive(packet):
            for pos in packet['param']['hex']:
                point = dict(x=1, y=pos)
                row = dict(left=point, right=point, point=point)
                rows.append(row)
                depth['sortDisplayList'].invoke(depth, [row])
        location['__ownLootOrig'] = receive
        data = dict(s_status=1, hex=Arr(range(64, 0, -1)), own_hex=Arr([2, 4]))
        self.call('__ownLoot', location, dict(param=data))
        self.assertEqual(marked, [2, 4])
        self.assertEqual([row['point']['y'] for row in rows], list(range(65)))
        self.assertIs(depth['sortDisplayList'], sort)
        calls = []
        location['__ownLootOrig'] = lambda p: calls.append(depth['sortDisplayList'])
        self.call('__ownLoot', location, dict(param=dict(s_status=0, hex=data['hex'])))
        self.assertFalse(location['__ownBags'][2])
        self.call('__ownLoot', location, dict(param=dict(s_status=1, hex=Arr(range(23)))))
        for size in (24, 39, 40, 63):
            self.call('__ownLoot', location, dict(param=dict(s_status=1, hex=Arr(range(size)))))
            self.assertIs(calls.pop(), self.functions['__bagDefer'])
            self.assertIs(depth['sortDisplayList'], sort)
        scene['__lcDisposed'] = True
        self.call('__ownLoot', location, dict(param=data))
        scene.update(currentLocation={}, __lcDisposed=False)
        self.call('__ownLoot', location, dict(param=data))
        self.assertEqual(calls, [sort] * 4)

    def deferred_scene(self, cost=10, commands=None):
        if commands is None:
            commands = Arr()
        self.env['lol']['server']['SCMCommands'] = dict(getInstance=lambda: dict(sequence=commands))
        point = dict(x=0, y=0)
        anchor = dict(left=point, right=point, front=Arr([point]))
        depth = dict(objectList=Arr([anchor]), sortDisplayList=lambda row: self.fail('per-cell sort'))
        cells = Arr()
        loc = dict(lootBagList=cells, addEventListener=lambda *a: None)
        scene = dict(currentLocation=loc, depthManager=depth, lootBagList=Arr(),
                     cursorManager=dict(sfManager=dict(getFocus=lambda bag: None)),
                     __lcSceneFrameOrig=lambda: None)
        self.env['lol']['core']['SceneShifter']['locationScreen'] = dict(displayLoc=scene)
        loc['dispatchEvent'] = lambda e: self.call('__ownBagMark', scene, e)
        def receive(msg):
            p = msg['param']
            for pos in p['hex']:
                if p['s_status'] == 1:
                    cells.append(pos)
                    self.call('__ownBagAdded', scene, dict(pos=pos))
                elif pos in cells:
                    cells.remove(pos)
                    self.call('__bagRemoved', scene, dict(pos=pos))
        def draw(event):
            pos = event['pos']
            pt = dict(x=0, y=pos)
            clip = dict(pos=pos)
            row = dict(point=pt, left=pt, right=pt, front=Arr([pt]))
            clip['scObj'] = row
            depth['objectList'].append(row)
            scene['lootBagList'].append(clip)
            self.now += cost
        def remove(event):
            clip = next(b for b in scene['lootBagList'] if b['pos'] == event['pos'])
            scene['lootBagList'].remove(clip)
            depth['objectList'].remove(clip['scObj'])
        scene.update(__ownBagAddedOrig=draw, __bagRemovedOrig=remove)
        loc['__ownLootOrig'] = receive
        return scene, loc

    def test_bag_column_only_marks_single_cell_clips(self):
        scene, loc = self.deferred_scene()
        self.call('__ownLoot', loc, dict(param=dict(s_status=1, hex=Arr([9]))))
        first = scene['lootBagList'][0]['scObj']
        self.assertEqual(first['__lootColumn'], 0)
        self.call('__ownLoot', loc, dict(param=dict(s_status=0, hex=Arr([9]))))
        draw = scene['__ownBagAddedOrig']

        def wide(event):
            draw(event)
            scene['lootBagList'][-1]['scObj']['right'] = dict(x=2, y=9)

        scene['__ownBagAddedOrig'] = wide
        self.call('__ownLoot', loc, dict(param=dict(s_status=1, hex=Arr([9]))))
        replacement = scene['lootBagList'][0]['scObj']
        self.assertIsNot(first, replacement)
        self.assertTrue(replacement['__lootRow'])
        self.assertNotIn('__lootColumn', replacement)

    def test_large_snapshot_keeps_model_current_while_clips_span_frames(self):
        scene, loc = self.deferred_scene()
        def send(status, cells, **kw):
            self.call('__ownLoot', loc, dict(param=dict(s_status=status, hex=Arr(cells), **kw)))
        send(1, range(180), own_hex=Arr([0, 170]))
        self.assertEqual(loc['lootBagList'], list(range(180)))
        self.assertEqual(scene['lootBagList'], [])
        send(0, [0, 179])
        self.call('__bagPaint', {}, scene)
        self.assertTrue(0 < len(scene['lootBagList']) < 178)
        send(0, [1, 150])
        send(1, [150, 0], own_hex=Arr([0, 151]), unown_hex=Arr([170]))
        for _ in range(60):
            if not scene.get('__bagQueue'):
                break
            self.call('__bagPaint', {}, scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual([b['pos'] for b in scene['lootBagList']], loc['lootBagList'])
        self.assertEqual([b['pos'] for b in scene['lootBagList'] if b['__ownMark']], [151, 0])
        self.assertEqual(len(scene['depthManager']['objectList']), len(loc['lootBagList']) + 1)

    def test_loot_burst_keeps_command_order_and_expires_with_the_dispatch(self):
        scene, loc = self.deferred_scene(cost=0)
        params, body = next((params, body) for name, params, body in
                            lifecycle_patches(w.Asm, w.UNDEF)['globals'] if name == '__lcDrain')
        drain = Function(params, body.assemble(), self.env)
        def send(pos, status=1):
            self.call('__ownLoot', loc, dict(param=dict(s_status=status, hex=Arr([pos]))))
        def snapshot():
            self.assertEqual(loc['lootBagList'], list(range(32)))
            self.assertLess(len(scene['lootBagList']), 32)
            send(31, 0)
            send(31)
        commands = Arr(dict(execute=lambda i=i: send(i)) for i in range(32))
        commands.append(dict(execute=snapshot))
        drain.invoke(dict(sequence=commands, currentTime=0), [])
        self.assertFalse(commands)
        self.assertFalse(self.env['_global'].get('__lcDispatch'))
        self.call('__bagPaint', {}, scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual([b['pos'] for b in scene['lootBagList']], list(range(32)))
        for i in range(32, 52, 2):
            pair = Arr([dict(execute=lambda: send(i)), dict(execute=lambda: send(i + 1))])
            drain.invoke(dict(sequence=pair, currentTime=0), [])
            self.assertFalse(scene.get('__bagQueue'))
        self.assertEqual([b['pos'] for b in scene['lootBagList']], list(range(52)))

    def test_paint_yields_only_while_busy_and_still_makes_progress(self):
        commands = Arr(range(64))
        scene, loc = self.deferred_scene(cost=0, commands=commands)
        self.call('__bagBatch', {}, scene, loc, dict(param=dict(s_status=1, hex=Arr(range(250)))), True)
        self.call('__bagPaint', {}, scene)
        self.assertEqual(len(scene['lootBagList']), 96)
        self.now = 399
        self.call('__bagPaint', {}, scene)
        self.assertEqual(len(scene['lootBagList']), 96)
        self.call('__ownLoot', loc, dict(param=dict(s_status=0, hex=Arr([192]))))
        self.now = 400
        self.call('__bagPaint', {}, scene)
        self.assertEqual(len(scene['lootBagList']), 192)
        commands.pop()
        self.call('__bagPaint', {}, scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual([b['pos'] for b in scene['lootBagList']], loc['lootBagList'])
        self.assertNotIn(192, loc['lootBagList'])

    def test_large_snapshot_yields_in_one_window_without_extending_it(self):
        commands = Arr(range(64))
        scene, loc = self.deferred_scene(cost=0, commands=commands)
        self.call('__ownLoot', loc, dict(param=dict(s_status=1, hex=Arr(range(400)))))
        for now, expected in ((0, 96), (399, 96), (400, 192), (401, 288)):
            self.now = now
            self.call('__bagPaint', {}, scene)
            self.assertEqual(len(scene['lootBagList']), expected)
        self.call('__ownLoot', loc, dict(param=dict(s_status=0, hex=Arr([322]))))
        self.call('__bagPaint', {}, scene)
        self.call('__bagPaint', {}, scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual([b['pos'] for b in scene['lootBagList']], loc['lootBagList'])

    def test_snapshot_resumes_as_soon_as_queue_clears_and_finishes_while_busy(self):
        commands = Arr(range(64))
        scene, loc = self.deferred_scene(cost=0, commands=commands)
        self.call('__ownLoot', loc, dict(param=dict(s_status=1, hex=Arr(range(288)))))
        self.call('__bagPaint', {}, scene)
        self.call('__bagPaint', {}, scene)
        self.assertEqual(len(scene['lootBagList']), 96)
        commands.pop()
        self.call('__bagPaint', {}, scene)
        self.assertEqual(len(scene['lootBagList']), 192)
        commands.append(63)
        self.call('__bagPaint', {}, scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual([b['pos'] for b in scene['lootBagList']], list(range(288)))

    def test_small_snapshot_never_waits_for_the_command_queue(self):
        scene, loc = self.deferred_scene(cost=0, commands=Arr(range(300)))
        self.call('__ownLoot', loc, dict(param=dict(s_status=1, hex=Arr(range(165)))))
        self.call('__bagPaint', {}, scene)
        self.call('__bagPaint', {}, scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual([b['pos'] for b in scene['lootBagList']], list(range(165)))

    def test_fast_frame_still_caps_work_and_kill_clears_the_remaining_queue(self):
        scene, loc = self.deferred_scene(cost=0)
        events = []
        loc['removeEventListener'] = lambda event, *args: events.append(event)
        scene['__ownBagsKillOrig'] = lambda: events.append('kill')
        self.call('__ownLoot', loc, dict(param=dict(s_status=1, hex=Arr(range(160)))))
        self.call('__bagPaint', {}, scene)
        self.assertEqual(len(scene['lootBagList']), 96)
        self.assertEqual(scene['__bagQueue']['next'], 96)
        self.call('__ownBagsKill', scene)
        self.assertIsNone(scene['__bagQueue'])
        self.assertEqual(events, ['markBag', 'kill'])
        self.assertEqual(loc['lootBagList'], list(range(160)))

    def test_initial_snapshot_cannot_leak_into_replaced_or_retired_scene(self):
        for retired in (False, True):
            scene, loc = self.deferred_scene()
            loc['lootBagList'].extend(range(180))
            def init():
                for pos in loc['lootBagList']:
                    self.call('__ownBagAdded', scene, dict(pos=pos))
            scene['__ownBagsInitOrig'] = init
            self.call('__ownBagsInit', scene)
            self.assertTrue(scene.get('__bagQueue'))
            if retired:
                scene['__lcDisposed'] = True
            else:
                scene['currentLocation'] = dict(lootBagList=Arr())
            self.call('__bagPaint', {}, scene)
            self.assertIsNone(scene['__bagQueue'])
            self.assertEqual(scene['lootBagList'], [])
            self.assertEqual(loc['lootBagList'], list(range(180)))

    def test_batch_depth_fallback_replays_only_appended_rows_and_restores_sort(self):
        existing = dict(left=dict(x=1), right=dict(x=200))
        rows = Arr([existing])
        added = [dict(serial=i) for i in range(64)]
        seen = []

        def sort(obj):
            seen.append((obj['serial'], len(rows)))

        depth = dict(objectList=rows, sortDisplayList=sort)
        location = dict(lootBagList=added, addEventListener=lambda *args: None)

        def init():
            for obj in added:
                rows.append(obj)
                depth['sortDisplayList'].invoke(depth, [obj])
            raise ValueError('interrupted')

        scene = dict(currentLocation=location, depthManager=depth, __ownBagsInitOrig=init)
        with self.assertRaises(ValueError):
            self.call('__ownBagsInit', scene)
        self.assertIs(depth['sortDisplayList'], sort)
        self.assertEqual(seen, [(i, i + 2) for i in range(64)])
        self.assertEqual(rows, [existing] + added)

    def test_dense_scene_keeps_every_hover_click_exit_and_removal(self):
        import math
        registered, clicks = [], []
        mouse = dict(addListener=registered.append, removeListener=lambda f: None)
        for fn in self.functions.values():
            fn.closure.update(Math=dict(floor=math.floor), Mouse=mouse)
        core = dict(_xmouse=0)
        scene = dict(core_mc=core)
        focuses = []

        def add(i):
            x = i * 48 - 192
            clip = dict(_totalframes=1, _ymouse=0,
                        getBounds=lambda c: dict(xMin=x-10, xMax=x+10, yMin=-8, yMax=8))
            focus = dict(runtime=False, flareTarget=clip, activated=True, tag=i,
                         __bagFocusKillOrig=lambda: None, onMouseDown=lambda: clicks.append(i))

            def move():
                focus['mouseOvered'] = abs(core['_xmouse'] - x) <= 10

            focus['onMouseMove'] = focus['__onMouseMove'] = move
            self.call('__bagIndex', {}, scene, focus)
            focuses.append(focus)

        for i in range(312):
            add(i)
        grid = scene['__bagGrid']
        self.assertEqual(len(registered), 1)
        for i in range(312):
            core['_xmouse'] = i * 48 - 192
            self.call('__bagSweep', grid)
            self.assertEqual([f['tag'] for f in grid['over']], [i])
            self.call('__bagPress', grid)
            if i:
                self.assertFalse(focuses[i-1]['mouseOvered'])
        self.assertEqual(clicks, list(range(312)))
        self.call('__bagFocusKill', focuses[-1])
        self.call('__bagPress', grid)
        self.assertEqual(len(clicks), 312)
        self.assertFalse(grid['over'])
        add(311)
        self.call('__bagSweep', grid)
        self.assertIs(grid['over'][0], focuses[-1])

    def test_retiring_bags_clear_hover_once_and_keep_native_cleanup(self):
        for lit, own, expected in ((False, False, []), (True, False, [False]), (True, True, [])):
            filters = []
            grid = dict(bins=None, over=Arr())
            focus = dict(target=dict(__ownMark=own), __bagFirst=0, __bagLast=0,
                         __bagGrid=grid, __ownBagFlared=lit, __ownBagFlareOrig=filters.append)

            def kill():
                self.assertIsNone(focus['__bagGrid'])
                self.call('__ownBagFlare', focus, False)
                self.call('__ownBagFlare', focus, False)
                filters.append('cleared')

            focus['__bagFocusKillOrig'] = kill
            self.call('__bagFocusKill', focus)
            self.assertEqual(filters, expected + ['cleared'])

    def test_indexed_bag_reactivation_restores_handlers_and_keeps_native_deactivation(self):
        clip = dict(_totalframes=1, _xmouse=0, _ymouse=0,
                    getBounds=lambda c: dict(xMin=-5, xMax=5, yMin=-5, yMax=5))
        def native(active):
            self.calls.append(active)
            focus.update(activated=active, mouseOvered=False)
            focus.pop('onMouseDown', None)
            focus.pop('onMouseMove', None)
        focus = dict(target=dict(pos=0, __lcBagFocus=True), runtime=False, flareTarget=clip,
                     __bagGrid=dict(bins={}), activated=False, __bagFocusActivateOrig=native,
                     __onMouseMove=lambda: focus.update(mouseOvered=True),
                     __onMouseDown=lambda: self.calls.append('click'))
        for _ in range(3):
            self.call('__bagFocusActivate', focus, True)
            self.assertTrue(focus['activated'])
            focus['onMouseDown'].invoke(focus, [])
            focus['onMouseMove'].invoke(focus, [])
            focus['onMouseDown'].invoke(focus, [])
            self.call('__bagFocusActivate', focus, False)
            self.assertFalse(focus['activated'])
            self.assertIsNone(focus['__bagBounds'])
            self.assertNotIn('onMouseMove', focus)
            self.assertNotIn('onMouseDown', focus)
        self.assertEqual(self.calls, ['click', False] * 3)
        clip['_totalframes'] = 2
        self.call('__bagFocusActivate', focus, True)
        self.assertIs(self.calls[-1], True)

    def test_stationary_bag_move_keeps_edges_and_exit_after_camera_jump(self):
        clip = dict(_totalframes=1, getBounds=lambda c: dict(xMin=-10, xMax=10, yMin=-5, yMax=5))
        def move():
            self.calls.append((clip['_xmouse'], clip['_ymouse']))
            focus['mouseOvered'] = abs(clip['_xmouse']) <= 10 and abs(clip['_ymouse']) <= 5
        focus = dict(target=dict(pos=0), runtime=False, flareTarget=clip,
                     __onMouseMove=move, onMouseMove=move,
                     __bagFocusActivateOrig=lambda active: None)
        self.call('__bagFocusActivate', focus, True)
        for x, y in ((-100, 0), (0, 100), (-12, -7), (10, 5), (600, 400), (601, 400)):
            clip.update(_xmouse=x, _ymouse=y)
            focus['onMouseMove'].invoke(focus, [])
        self.assertEqual(self.calls, [(-12, -7), (10, 5), (600, 400)])
        self.assertFalse(focus['mouseOvered'])
        self.call('__bagFocusActivate', focus, False)
        self.assertIsNone(focus['__bagBounds'])

    def test_indexed_bag_measures_on_first_move_and_rechecks_after_deactivation(self):
        boxes = [dict(xMin=-5, xMax=5, yMin=-5, yMax=5), {}]
        clip = dict(_totalframes=1, getBounds=lambda c: boxes.pop(0), _xmouse=50, _ymouse=0)
        move = lambda: self.calls.append('native')
        focus = dict(target=dict(pos=0, __lcBagFocus=True), runtime=False, flareTarget=clip,
                     __onMouseMove=move, __bagFocusActivateOrig=lambda a: focus.update(onMouseMove=move if a else None))
        self.call('__bagFocusActivate', focus, True)
        self.assertEqual(len(boxes), 2)
        focus['onMouseMove'].invoke(focus, [])
        self.assertFalse(self.calls)
        clip['_xmouse'] = 0
        focus['onMouseMove'].invoke(focus, [])
        self.assertEqual(self.calls, ['native'])
        self.assertEqual(len(boxes), 1)
        self.call('__bagFocusActivate', focus, False)
        self.assertIsNone(focus['__bagBounds'])
        self.call('__bagFocusActivate', focus, True)
        focus['onMouseMove'].invoke(focus, [])
        self.assertIs(focus['onMouseMove'], move)
        self.assertEqual(self.calls, ['native', 'native'])
        self.assertFalse(boxes)

    def test_move_filter_skips_players_custom_handlers_and_unready_clips(self):
        move = lambda: None
        custom = lambda: None
        box = dict(xMin=0, xMax=40, yMin=0, yMax=30)
        for runtime, handler, frames, bounds in ((True, move, 1, box), (False, custom, 1, box),
                                                 (False, move, 2, box), (False, move, 1, {})):
            clip = dict(_totalframes=frames, getBounds=lambda c: bounds)
            focus = dict(target=dict(pos=5), runtime=runtime, flareTarget=clip,
                         __onMouseMove=move, onMouseMove=handler,
                         __bagFocusActivateOrig=lambda active: None)
            self.call('__bagFocusActivate', focus, True)
            self.assertIs(focus['onMouseMove'], handler)

    def test_static_bag_reactivation_releases_disposed_mask_and_preserves_hover(self):
        def down():
            self.calls.append('pixel test')
        mask = dict(disposed=False)
        focus = dict(target=dict(pos=0), runtime=False, bitmap=mask, __onMouseDown=down)
        def activate(active):
            if active:
                focus['onMouseDown'] = down
            else:
                focus['bitmap']['disposed'] = True
                focus.pop('onMouseDown', None)
        focus['__bagFocusActivateOrig'] = activate
        self.call('__bagFocusActivate', focus, False)
        self.assertTrue(mask['disposed'])
        self.assertIsNone(focus['bitmap'])
        self.assertNotIn('onMouseDown', focus)
        self.call('__bagFocusActivate', focus, True)
        for hovered in (False, True, True, False):
            focus['mouseOvered'] = hovered
            focus['onMouseDown'].invoke(focus, [])
        self.assertEqual(self.calls, ['pixel test', 'pixel test'])

    def test_focus_activation_preserves_players_and_custom_click_handlers(self):
        native = lambda: None
        custom = lambda: None
        for runtime, handler in ((True, native), (False, custom)):
            focus = dict(target=dict(pos=12), runtime=runtime, __onMouseDown=native,
                         onMouseDown=handler, __bagFocusActivateOrig=lambda active: None)
            self.call('__bagFocusActivate', focus, True)
            self.assertIs(focus['onMouseDown'], handler)

    def test_bulk_add_marks_only_the_new_clip_without_rescanning(self):
        class Counted(Arr):
            reads = 0

            def __getitem__(self, index):
                self.reads += 1
                return super().__getitem__(index)

        bags, focuses = Counted(), Counted()
        marks = []
        def add(event):
            pos = event['pos']
            bag = dict(pos=pos)
            bags.push(bag)
            focuses.push(dict(target=bag, flare=lambda show: marks.append((pos, show))))

        params, body = next((args, code) for name, args, code in
                            lifecycle_patches(w.Asm, w.UNDEF)['globals'] if name == '__lcFocus')
        manager = dict(sf_arr=focuses, getFocus=Function(params, body.assemble(), self.env),
                       __lcFocusOrig=lambda b: self.fail('unexpected scan'))
        scene = dict(currentLocation=dict(__ownBags={0: True, 499: True}),
                     lootBagList=bags, cursorManager=dict(sfManager=manager),
                     __ownBagAddedOrig=add)
        for pos in range(500):
            self.call('__ownBagAdded', scene, dict(pos=pos))
        self.assertEqual(marks, [(i, i in (0, 499)) for i in range(500)])
        self.assertEqual((bags.reads, focuses.reads), (500, 500))
        bags.pop()
        focuses.pop()
        scene['currentLocation']['__ownBags'][499] = False
        self.call('__ownBagAdded', scene, dict(pos=499))
        self.assertEqual(marks[-1], (499, False))

    def test_bag_added_falls_back_when_clip_or_focus_was_reordered(self):
        bag, other = dict(pos=3), dict(pos=4)
        focus = dict(target=bag, flare=self.calls.append)
        unrelated = dict(target=other, flare=lambda show: self.fail('wrong focus'))
        manager = dict(sf_arr=Arr([focus, unrelated]),
                       getFocus=lambda target: focus if target is bag else None)
        scene = dict(currentLocation=dict(__ownBags={3: True}),
                     lootBagList=Arr([bag, other]), cursorManager=dict(sfManager=manager),
                     __ownBagAddedOrig=lambda event: None)
        self.call('__ownBagAdded', scene, dict(pos=3))
        self.call('__ownBagAdded', scene, dict(pos=99))
        self.assertEqual(self.calls, [True])
        self.assertNotIn('__ownMark', other)
        manager['flared'] = focus
        scene['currentLocation']['__ownBags'][3] = False
        self.call('__ownBagMark', scene, dict(pos=3))
        self.assertEqual(self.calls, [True, True])

    def test_own_marks_are_retained_before_scene_build_and_cleared_on_removal(self):
        location = dict(dispatchEvent=lambda event: self.calls.append(event),
                        __ownLootOrig=lambda obj: self.calls.append('native'))
        self.call('__ownLoot', location, dict(param=dict(s_status=1, hex=Arr([9]), own_hex=Arr([9]))))
        self.assertTrue(location['__ownBags'][9])
        contour = {}
        bag = dict(pos=9, cont_mc=contour)
        focus = dict(target=bag, __ownBagFlareOrig=lambda show: contour.update(filters=['white'] if show else []))
        focus['flare'] = lambda show: self.call('__ownBagFlare', focus, show)
        scene = dict(currentLocation=location, lootBagList=Arr([bag]),
                     cursorManager=dict(sfManager=dict(getFocus=lambda target: focus)))
        self.call('__ownBagMark', scene, dict(pos=9))
        self.assertEqual(contour['filters'], ['white'])
        self.assertNotIn('filters', bag)  # contour belongs to the inner graphic
        filters = contour['filters']
        self.call('__ownBagMark', scene, dict(pos=9))
        focus['flare'](False)  # mouse leaves; the persistent contour remains
        self.assertIs(contour['filters'], filters)  # no repeated filter allocation
        self.call('__ownLoot', location, dict(param=dict(s_status=1, hex=Arr(), unown_hex=Arr([9]))))
        self.call('__ownBagMark', scene, dict(pos=9))
        self.assertEqual(contour['filters'], [])
        self.call('__ownLoot', location, dict(param=dict(s_status=0, hex=Arr([9]))))
        self.assertFalse(location['__ownBags'][9])

    def test_native_hover_is_preserved_when_ownership_mark_is_removed(self):
        bag = dict(__ownMark=True)
        focus = dict(target=bag, __ownBagFlareOrig=lambda show: self.calls.append(show))
        self.call('__ownBagFlare', focus, False)
        self.call('__ownBagFlare', focus, True)
        self.assertEqual(self.calls, [True])
        bag['__ownMark'] = False
        self.call('__ownBagFlare', focus, True)  # real pointer still over bag
        self.call('__ownBagFlare', focus, False)
        self.assertEqual(self.calls, [True, True, False])

    def test_other_scene_objects_keep_native_rollover_without_ownership(self):
        focus = dict(target={}, __ownBagFlareOrig=lambda show: self.calls.append(show))
        self.call('__ownBagFlare', focus, True)
        self.call('__ownBagFlare', focus, False)
        self.assertEqual(self.calls, [True, False])

    def test_bag_scene_has_one_listener_and_releases_it(self):
        location = dict(addEventListener=lambda *a: self.calls.append(('add', a)),
                        removeEventListener=lambda *a: self.calls.append(('remove', a)))
        scene = dict(currentLocation=location, __ownBagsInitOrig=lambda: None,
                     __ownBagsKillOrig=lambda: self.calls.append('kill'))
        self.call('__ownBagsInit', scene)
        self.call('__ownBagsKill', scene)
        self.assertEqual([x[0] if isinstance(x, tuple) else x for x in self.calls], ['add', 'remove', 'kill'])
        self.assertEqual(self.calls[0][1], self.calls[1][1])

    def inventory(self):
        rows, healing = [], []
        bag = dict(getItems=lambda: rows, getItem=lambda oid: next((r for r in rows if r['oID'] == oid), None))

        def add(slot, item, pos):
            self.assertIs(slot, bag)
            rows.append(item)
            if item.get('medicine'):
                healing.append(item)
            self.calls.append(('equipment-add', item['oID']))

        def remove(slot, item):
            self.assertIs(slot, bag)
            rows.remove(item)
            if item in healing:
                healing.remove(item)
            self.calls.append(('equipment-remove', item['oID']))

        equipment = dict(bag=bag, addItem=add, removeItem=remove)
        self.env['lol']['core']['Master'] = dict(getInstance=lambda: dict(gamer=dict(equipment=equipment)))
        owner = dict(getSlot=lambda slot: bag if slot == 'bag' else slot,
                     dispatchEvent=lambda event: self.calls.append(('loot-event', event['type'])),
                     __lootAddItemOrig=lambda *args: self.calls.append(('native-add', args)),
                     __lootRemoveItemOrig=lambda *args: self.calls.append(('native-remove', args)))
        return owner, bag, rows, healing

    def test_picked_up_medicine_and_ammo_notify_equipment_once(self):
        owner, bag, rows, healing = self.inventory()
        medicine = dict(oID='med', medicine=True)
        ammo = dict(oID='ammo')
        # Both parseBag and the successful single/bulk transfer use addItem.
        for item in (medicine, ammo):
            self.call('__lootAddItem', owner, 'bag', item, None)
            self.call('__lootAddItem', owner, bag, item, None)
        self.assertEqual(rows, [medicine, ammo])
        self.assertEqual(healing, [medicine])
        self.assertEqual(self.calls, [('equipment-add', 'med'), ('loot-event', 'addItem'),
                                     ('equipment-add', 'ammo'), ('loot-event', 'addItem')])

    def test_merge_or_drop_removes_healing_reference_without_duplicate_events(self):
        owner, bag, rows, healing = self.inventory()
        item = dict(oID='med', medicine=True)
        self.call('__lootAddItem', owner, bag, item, None)
        self.calls.clear()
        self.call('__lootRemoveItem', owner, 'bag', item)
        self.call('__lootRemoveItem', owner, bag, item)
        self.assertEqual((rows, healing), ([], []))
        self.assertEqual(self.calls, [('equipment-remove', 'med'), ('loot-event', 'removeItem')])

    def test_ground_list_still_uses_native_mutators(self):
        owner, _, rows, healing = self.inventory()
        ground = dict(id='ground')
        item = dict(oID='ground-med', medicine=True)
        self.call('__lootAddItem', owner, ground, item, 0)
        self.call('__lootRemoveItem', owner, ground, item)
        self.assertEqual((rows, healing), ([], []))
        self.assertEqual([x[0] for x in self.calls], ['native-add', 'native-remove'])

    def test_late_medicine_metadata_is_ignored_after_item_leaves_equipment(self):
        item = dict(oID='med', removeEventListener=lambda *args: self.calls.append(('unlisten', args)))
        owner = dict(findItem=lambda oid: None, hItemUpdate='ready',
                     __lootHealReadyOrig=lambda obj: self.calls.append(('ready', obj)))
        self.call('__lootHealReady', owner, dict(target=item))
        self.assertEqual([x[0] for x in self.calls], ['unlisten'])
        owner['findItem'] = lambda oid: dict(item=item)
        self.call('__lootHealReady', owner, dict(target=item))
        self.assertEqual([x[0] for x in self.calls], ['unlisten', 'ready'])


if __name__ == '__main__':
    run_cases(LootControls)
