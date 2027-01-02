"""Execute cleanup AVM1: repeated transitions retain no retired timers/listeners."""
import math
import sys
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from client_lifecycle import patches
from testkit import run_cases
import widescreen as w


class Publisher(dict):
    def __init__(self):
        super().__init__(publisher=True)
        self.listeners = []
        self.update(addEventListener=self.addEventListener,
                    removeEventListener=self.removeEventListener)

    def addEventListener(self, event, owner, handler=None):
        handler = handler if handler is not None else owner.get(event)
        self.removeEventListener(event, owner, handler)
        self.listeners.append((event, owner, handler))

    def removeEventListener(self, event, owner, handler=None):
        handler = handler if handler is not None else owner.get(event)
        self.listeners[:] = [(e, o, h) for e, o, h in self.listeners
                             if not (e == event and o is owner and h is handler)]

    def dispatch(self, event):
        for e, _owner, handler in list(self.listeners):
            if e == event and handler is not None:
                handler()


class Lifecycle(unittest.TestCase):
    def auction_row(self, ready=True):
        calls = []
        hints = dict(PAUSE_TIMER=dict(Clear=lambda: calls.append('timer')))
        self.env['lol']['gpui'] = dict(AnnotationManager=hints)
        layer = self.shifter['linkWindow'] = {}
        parent = dict(removeEventListener=lambda event, icon: calls.append(event))
        item = Publisher()
        item.update(inited=ready, getProp=lambda name: None)

        def clear():
            hints['annotation'] = None
            item.removeEventListener('itemUpdate', hints, hints['itemUpdate'])

        def create(obj, left, right, top):
            self.call('__lcHintClear', hints)
            if obj['inited']:
                hints['annotation'] = dict(item=obj)
            else:
                hints['_item'] = obj
                obj.addEventListener('itemUpdate', hints, hints['itemUpdate'])

        def update(event):
            self.call('__lcHintCreate', hints, hints['_item'], 0, 0, 0)

        hints.update(__lcHintClearOrig=clear, __lcHintCreateOrig=create, itemUpdate=update)

        def show():
            layer['itemCont'] = row['itemCont'] = dict(
                _parent=dict(_parent=dict(_parent=parent)), removeMovieClip=lambda: calls.append('icon'))
            self.call('__lcHintCreate', hints, item, 0, 0, 0)

        def hide():
            calls.append('hide')
            layer.clear()
            self.call('__lcHintClear', hints)

        row = dict(item=item, __lcAuctionShowOrig=show, __lcAuctionHideOrig=hide,
                   deleteAnnotation=self.functions['__lcAuctionHide'], __lcAuctionKillOrig=lambda: calls.append('kill'))
        self.call('__lcAuctionShow', row)
        return row, hints, calls

    def finish_auction_item(self, row):
        item = row['item']
        item['inited'] = True
        (event, owner, callback), = item.listeners
        self.assertEqual(event, 'itemUpdate')
        callback.invoke(owner, (dict(target=item),))
        self.assertEqual(item.listeners, [])

    def test_auction_close_disposes_preview_once_even_while_loading(self):
        for ready in (True, False):
            row, hints, calls = self.auction_row(ready)
            self.call('__lcAuctionKill', row)
            self.call('__lcAuctionHide', row)
            self.assertEqual(calls, ['timer', 'hide', 'kill'])
            self.assertEqual(row['item'].listeners, [])
            self.assertIsNone(row['itemCont'])
            self.assertIsNone(hints['annotation'])

    def test_auction_rollout_then_close_and_late_item_update(self):
        row, hints, calls = self.auction_row(False)
        self.finish_auction_item(row)
        self.assertIsNotNone(hints['annotation'])
        self.call('__lcAuctionHide', row)
        self.call('__lcAuctionKill', row)
        self.assertEqual(calls, ['timer', 'hide', 'kill'])

    def test_auction_close_preserves_same_item_reopened_after_delayed_load(self):
        row, hints, calls = self.auction_row(False)
        self.finish_auction_item(row)
        self.call('__lcHintCreate', hints, row['item'], 0, 0, 0)
        replacement = hints['annotation']
        self.assertIsNotNone(replacement)
        self.call('__lcAuctionKill', row)
        self.assertIs(hints['annotation'], replacement)
        self.assertEqual(calls, ['enabledContent', 'icon', 'kill'])

    def test_auction_replaced_while_loading_cancels_only_its_listener(self):
        row, hints, calls = self.auction_row(False)
        icon = row['itemCont']
        icon.update(item=row['item'], itemUpdate=lambda: None, attachAmmoMode=lambda: None)
        row['item'].addEventListener('itemUpdate', icon)
        row['item'].addEventListener('itemUpdate', icon, icon['attachAmmoMode'])
        first = hints['__lcPendingHint']
        self.call('__lcHintCreate', hints, row['item'], 0, 0, 0)
        self.assertIsNot(first, hints['__lcPendingHint'])
        self.call('__lcAuctionKill', row)
        self.assertEqual(len(row['item'].listeners), 1)
        self.assertIs(row['item'].listeners[0][1], hints['__lcPendingHint'])
        self.finish_auction_item(row)
        self.assertIs(hints['annotation']['item'], row['item'])
        self.assertEqual(calls, ['enabledContent', 'icon', 'kill'])

    def test_auction_close_preserves_replacement_annotation_or_reused_clip(self):
        row, hints, calls = self.auction_row()
        hints['annotation'] = dict(item=row['item'])
        self.call('__lcAuctionKill', row)
        self.assertEqual(calls, ['enabledContent', 'icon', 'kill'])
        row, hints, calls = self.auction_row()
        row['itemCont']['__lcLot'] = dict(row='next')
        self.call('__lcAuctionKill', row)
        self.assertEqual(calls, ['kill'])

    def button(self):
        calls = []
        def listen(*args):
            calls.append(args)
            return 17
        native = dict(addEventListener=listen, dispatchEvent=object(), dispatchQueue=object())
        click = object()
        self.env['lol']['events']['LEventDispatcher'] = dict(prototype=native)
        self.env['lol']['gpui'] = dict(controls=dict(GPUIButton=dict(
            DOUBLE_CLICK='onDoubleClick', prototype=dict(doubleClick=click))))
        button = dict(native, doubleClick=click, __lcButtonInitOrig=lambda: calls.append('mouse'))
        return button, calls, listen

    def test_idle_buttons_defer_only_global_double_click_registration(self):
        button, calls, native = self.button()
        owner, handler = object(), object()
        for _ in range(141):
            idle = button.copy()
            self.call('__lcButtonInit', idle)
            self.assertIs(idle['addEventListener'], self.functions['__lcButtonListen'])
        self.assertEqual(calls, [])
        self.call('__lcButtonInit', button)
        listen = button['addEventListener']
        for args in (['rollOver', owner], ['release', owner, handler]):
            self.assertEqual(listen.invoke(button, args), 17)
            self.assertIs(button['addEventListener'], listen)
        self.assertEqual(calls, [('rollOver', owner), ('release', owner, handler)])
        self.assertEqual(listen.invoke(button, ['onDoubleClick', owner, handler]), 17)
        self.assertIs(button['addEventListener'], native)
        button['addEventListener']('onDoubleClick', owner)
        self.assertEqual(calls[2:], ['mouse', ('onDoubleClick', owner, handler), ('onDoubleClick', owner)])

    def test_existing_double_click_and_nonstandard_buttons_keep_native_init(self):
        for key in ('__q_onDoubleClick', 'onDoubleClickHandler', 'doubleClick',
                    'dispatchEvent', 'dispatchQueue', 'addEventListener'):
            with self.subTest(key=key):
                button, calls, _ = self.button()
                button[key] = object()
                previous = button['addEventListener']
                self.call('__lcButtonInit', button)
                self.assertEqual(calls, ['mouse'])
                self.assertIs(button['addEventListener'], previous)

    def test_chat_roster_coalesces_only_adjacent_size_reads(self):
        calls = []
        def schedule(*args):
            calls.append(args)
            jobs.append(dict(obj=users, func=args[0], param=None))
            users['onEnterFrame'] = dispatch
        jobs = Arr()
        dispatch = object()
        users = dict(listItemLink='chatItem', doLater=schedule, methodTable=jobs,
                     doLaterDispatcher=dispatch)
        self.env['lol']['gpui'] = dict(GPUIObject=dict(prototype=dict(doLater=schedule)))
        panel = dict(userList=users, __lcChatInitUsersOrig=lambda: 17)
        for _ in range(2):
            self.assertEqual(self.call('__lcChatInitUsers', panel), 17)
        later = users['doLater']
        self.assertIs(later, self.functions['__lcChatLater'])
        self.assertIs(users['__lcChatLaterOrig'], schedule)
        for _ in range(140):
            later.invoke(users, ['chekSize'])
        self.assertEqual(calls, [('chekSize',)])
        later.invoke(users, ['resize'])
        later.invoke(users, ['chekSize'])
        later.invoke(users, ['chekSize', Arr([4])])
        self.assertEqual(calls[1:], [('resize',), ('chekSize',), ('chekSize', [4])])
        # A previous dispatch, a different owner or a replaced callback
        # must not suppress the next native request.
        jobs.clear()
        later.invoke(users, ['chekSize'])
        jobs[-1]['obj'] = {'other': True}
        later.invoke(users, ['chekSize'])
        jobs[-1]['param'] = Arr([5])
        later.invoke(users, ['chekSize'])
        users['onEnterFrame'] = object()
        later.invoke(users, ['chekSize'])
        self.assertEqual(calls[4:], [('chekSize',)] * 4)

    def test_chat_roster_leaves_custom_schedulers_and_other_lists_alone(self):
        native = lambda: None
        self.env['lol']['gpui'] = dict(GPUIObject=dict(prototype=dict(doLater=native)))
        for link, later in [('partyItem', native), ('chatItem', lambda: None)]:
            users = dict(listItemLink=link, doLater=later)
            self.call('__lcChatInitUsers', dict(userList=users, __lcChatInitUsersOrig=lambda: None))
            self.assertIs(users['doLater'], later)
            self.assertNotIn('__lcChatLaterOrig', users)

    def test_first_label_registration_keeps_order_and_native_fallbacks(self):
        calls = []
        def native(*args):
            calls.append(args)
        self.env['lol']['events']['LEventDispatcher'] = dict(prototype=dict(addEventListener=native))
        party, clan = [dict(addEventListener=native, __q_join=Arr([[i, i] for i in range(16)]))
                       for _ in range(2)]
        panel, other = {}, dict(id=19)
        callback = lambda: None
        def register(id):
            for manager in (party, clan):
                fn = manager['addEventListener']
                for owner in (panel, panel, other):
                    fn.invoke(manager, ['join', owner, callback])
                fn.invoke(manager, ['empty', panel, callback])
        panel['__lcInfoNickOrig'] = register
        self.call('__lcInitLabel', panel, 18, party, clan)
        for manager in (party, clan):
            self.assertIs(manager['addEventListener'], native)
            self.assertEqual(len(manager['__q_join']), 17)
            self.assertEqual(manager['__q_join'][-1], [panel, callback])
        self.assertEqual(calls, [('join', panel, callback), ('join', other, callback),
                                 ('empty', panel, callback)] * 2)
        def fail(id):
            raise ValueError('failed registration')
        panel['__lcInfoNickOrig'] = fail
        with self.assertRaises(ValueError):
            self.call('__lcInitLabel', panel, 18, party, clan)
        for manager in (party, clan):
            self.assertIs(manager['addEventListener'], native)
            self.assertIsNone(manager.get('__lcNewLabel'))

    def test_label_registration_preserves_existing_handlers_and_repeat_semantics(self):
        for size in (0, 1, 3, 7, 12, 15, 16, 35, 500):
            panel, other = dict(id=1), dict(id=2)
            callback = lambda: None
            initial = [[dict(id=100 + i), callback] for i in range(size)]
            queue = Arr(initial)
            def native(kind, owner, fn):
                self.assertEqual(kind, 'join')
                queue[:] = [pair for pair in queue
                            if pair[0] is not owner or pair[1] is not fn]
                queue.push([owner, fn])
            manager = dict(__q_join=queue, __lcNewLabel=panel, __lcSeen={}, __lcAddOrig=native)
            for owner in (panel, other, panel, other, panel):
                self.call('__lcSubscribeLabel', manager, 'join', owner, callback)
            self.assertIs(manager['__q_join'], queue)
            self.assertEqual(queue, initial + [[other, callback], [panel, callback]])

    def test_first_label_cleanup_is_stable_and_scene_local(self):
        old, live = dict(retiring=True), dict(retiring=False)
        for size in (0, 15, 16, 100, 500):
            for step in (1, 2, 7):
                listeners = Arr()
                for i in range(size):
                    owner = dict(__lcLabelScene=live if i % step else old)
                    listeners.append([owner, i])
                expected = [entry for entry in listeners if size < 16 or entry[0]['__lcLabelScene'] is live]
                untouched = Arr(listeners)
                manager = dict(__q_join=listeners, __q_other=untouched)
                for _ in range(2):
                    self.call('__lcDetachLabels', None, old, manager, Arr(['join', 'absent']))
                    self.assertIs(manager['__q_join'], listeners)
                    self.assertEqual(listeners, expected)
                    self.assertEqual(len(untouched), size)

    def test_location_completion_cannot_claim_next_weapon_ack(self):
        calls = []
        loader = dict(generatedLoc=None, __lcLoadedOrig=calls.append)
        self.call('__lcLoaded', loader, 'late')
        for tag in ('first', 'respawn'):
            loader['generatedLoc'] = dict(id=128)
            self.call('__lcLoaded', loader, tag)
            self.call('__lcLoaded', loader, 'duplicate')
            loader['generatedLoc'] = None
            self.call('__lcLoaded', loader, 'closed')
        self.assertEqual(calls, ['first', 'respawn'])

    def test_new_location_load_releases_only_superseded_pending_scene(self):
        calls = []
        master = dict(currentLocation=None)
        loader = dict(__lcLoadLocationOrig=lambda loc: calls.append(loc))
        self.call('__lcLoadLocation', loader, 128)
        scene = dict(master=master, kill=lambda: calls.append('kill'))
        loader['generatedLoc'] = scene
        self.call('__lcLoadLocation', loader, 128)
        master['currentLocation'] = scene
        self.call('__lcLoadLocation', loader, 129)
        self.assertEqual(calls, [128, 'kill', 128, 129])

    def test_only_retiring_large_location_skips_per_bag_removal(self):
        for size in (0, 1, 63, 64, 400):
            bags = dict(length=size)
            calls = []
            loc = dict(lootBagList=bags, __lcWorldKillOrig=lambda: calls.append(bags['length']))
            self.call('__lcWorldKill', loc)
            self.assertEqual(calls, [size if size < 64 else 0])

    def test_walker_focus_hint_tracks_first_registration_and_rechecks_after_splice(self):
        calls = []
        entries = Arr([dict(target=dict(id=i)) for i in range(160)])
        def lookup(target):
            calls.append(target)
            return next((i for i, f in enumerate(entries) if f['target'] is target), None)
        manager = dict(sf_arr=entries, __lcFocusIndexOrig=lookup,
                       __lcFocusOrig=lambda obj: calls.append(obj) or 'native')
        manager['getIndex'] = lambda obj: self.call('__lcFocusIndex', manager, obj)
        scene = dict(cursorManager=dict(sfManager=manager), playerList={})
        parent = scene['core_mc'] = dict(_parent=scene)
        actor = dict(id=0, _name='walker0', driver=True, cont_mc=True, _parent=parent)
        self.assertFalse(self.call('__lcFocus', manager, actor))
        focus = dict(target=actor)
        entries.extend([focus, dict(target=dict(id=42))])
        actor['scObj'] = True
        scene['playerList'][0] = actor
        self.assertIs(self.call('__lcFocus', manager, actor), focus)
        self.assertEqual(manager['getIndex'](actor), 160)
        self.assertFalse(calls)
        entries.pop(0)
        self.assertIs(self.call('__lcFocus', manager, actor), focus)
        self.assertEqual(manager['getIndex'](actor), 159)
        self.assertFalse(calls)
        # Refilling the tail keeps the array large enough that the
        # actor is no longer near either the old slot or the end.
        del entries[:20]
        entries.extend(dict(target=dict(id=i)) for i in range(20))
        self.assertIs(self.call('__lcFocus', manager, actor), focus)
        self.assertEqual(len(calls), 1)
        entries[139] = dict(target=dict(id=0, _name='walker0'))
        self.assertIsNone(manager['getIndex'](actor))
        self.assertEqual(len(calls), 2)

    def test_registration_hint_requires_the_owning_scene_and_a_new_clip(self):
        manager = dict(sf_arr=Arr(), __lcFocusOrig=lambda obj: 'native')
        scene = dict(cursorManager=dict(sfManager=manager), playerList={})
        parent = scene['core_mc'] = dict(_parent=scene)
        actor = dict(id=19, _name='walker19', driver=True, cont_mc=True, _parent=parent)
        other = dict(sf_arr=Arr(), __lcFocusOrig=lambda obj: 'other')
        self.assertEqual(self.call('__lcFocus', other, actor), 'other')
        scene['playerList'][19] = actor
        self.assertEqual(self.call('__lcFocus', manager, actor), 'native')
        self.assertNotIn('__lcActorSlot', actor)
        del scene['playerList']
        self.assertEqual(self.call('__lcFocus', manager, actor), 'native')
        scene['playerList'] = {}
        self.assertFalse(self.call('__lcFocus', manager, actor))
        self.assertEqual(actor['__lcActorSlot'], 0)
        self.assertEqual(self.call('__lcFocus', manager, actor), 'native')

    def test_actor_focus_survives_splices_replacements_and_new_scenes(self):
        def walker():
            return dict(id=0, _name='walker0', scObj=True)
        actor, other = walker(), dict(id=7)
        focus = dict(target=actor)
        entries = Arr([dict(target=other), focus, dict(target=other)])
        calls = []
        def lookup(target):
            calls.append(target)
            return next((i for i, f in enumerate(entries) if f['target'] is target), None)
        manager = dict(sf_arr=entries, getIndex=lookup, __lcFocusOrig=lambda obj: 'native')
        for _ in range(30):
            self.assertIs(self.call('__lcFocus', manager, actor), focus)
        self.assertEqual(len(calls), 1)
        entries.pop(0)
        self.assertIs(self.call('__lcFocus', manager, actor), focus)
        self.assertIs(self.call('__lcFocus', manager, actor), focus)
        self.assertEqual(len(calls), 2)
        replacement = walker()
        entries[0] = dict(target=replacement)
        self.assertFalse(self.call('__lcFocus', manager, actor))
        self.assertIs(self.call('__lcFocus', manager, replacement), entries[0])
        entries.clear()
        entries.extend([dict(target=other), dict(target=actor), dict(target=other)])
        self.assertIs(self.call('__lcFocus', manager, actor), entries[1])
        self.assertEqual(self.call('__lcFocus', manager, dict(id=0, _name='walker0')), 'native')
        self.assertEqual(self.call('__lcFocus', manager, dict(id=0, _name='panel', scObj=True)), 'native')

    def test_loot_focus_index_rechecks_identity_after_removal_and_replacement(self):
        calls = []
        entries = Arr()
        def native(target):
            calls.append(target)
            return next((i for i, f in enumerate(entries) if f['target'] is target), None)
        manager = dict(sf_arr=entries, __lcFocusIndexOrig=native)
        manager['getIndex'] = lambda target: self.call('__lcFocusIndex', manager, target)
        for pos in range(80):
            target = dict(_name='lootBag_' + str(pos), pos=pos, driver=True)
            self.call('__lcFocus', manager, target)
            entries.append(dict(target=target))
            target['scObj'] = True
        for i, entry in enumerate(entries):
            self.assertIs(self.call('__lcFocus', manager, entry['target']), entry)
            self.assertEqual(manager['getIndex'](entry['target']), i)
        self.assertEqual(calls, [])
        focus = entries[40]
        bag = focus['target']
        self.assertIs(self.call('__lcFocus', manager, bag), focus)
        self.assertEqual(manager['getIndex'](bag), 40)
        self.assertEqual(calls, [])
        calls.clear()
        entries.pop(0)
        self.assertIs(self.call('__lcFocus', manager, bag), focus)
        self.assertEqual(manager['getIndex'](bag), 39)
        self.assertEqual(len(calls), 1)
        # A new clip can have the same cell and name as the retired bag.
        entries[39] = dict(target=dict(_name='lootBag_40', pos=40, scObj=True, driver=True))
        self.assertFalse(self.call('__lcFocus', manager, bag))
        self.assertEqual(len(calls), 2)
        # Repeated removals shift the next bag into the same index.
        calls.clear()
        for _ in range(10):
            target = entries[5]['target']
            self.assertIs(self.call('__lcFocus', manager, target), entries[5])
            self.assertEqual(manager['getIndex'](target), 5)
            entries.pop(5)
        self.assertEqual(len(calls), 1)
        self.assertEqual(manager['getIndex'](entries[-1]['target']), len(entries) - 1)
        self.assertEqual(len(calls), 1)
        player = dict(id=1)
        entries.insert(0, dict(target=player))
        self.assertEqual(manager['getIndex'](player), 0)
        self.assertEqual(len(calls), 2)

    def test_sequential_focus_after_splice_rechecks_each_clip(self):
        calls = []
        targets = [dict(pos=i, __lcBagFocus=True, __lcFocusSlot=i) for i in range(50)]
        entries = Arr(dict(target=t) for t in targets[1:])
        def native(t):
            calls.append(t)
            return next((i for i, f in enumerate(entries) if f['target'] is t), None)
        manager = dict(sf_arr=entries, __lcFocusIndexOrig=native)
        for i, target in enumerate(targets[1:]):
            self.assertEqual(self.call('__lcFocusIndex', manager, target), i)
        self.assertEqual(len(calls), 1)
        entries[20] = dict(target=dict(pos=21))
        self.assertIsNone(self.call('__lcFocusIndex', manager, targets[21]))

    def test_scattered_bag_removals_recheck_identity_after_shifts(self):
        import math
        self.env['Math']['floor'] = math.floor
        entries, calls = Arr(), []
        def native(target):
            calls.append(target)
            return next((i for i, f in enumerate(entries) if f['target'] is target), None)
        manager = dict(sf_arr=entries, __lcFocusIndexOrig=native)
        for i in range(256):
            bag = dict(_name='lootBag_' + str(i), driver=True, pos=i)
            self.call('__lcFocus', manager, bag)
            entries.append(dict(target=bag))
            bag['scObj'] = True
        for i in (0, 130, 61, 190, 118, 43, 216):
            target = entries[i]['target']
            self.assertEqual(self.call('__lcFocusIndex', manager, target), i)
            entries.pop(i)
        self.assertFalse(calls)
        target = entries[130]['target']
        entries[130] = dict(target=dict(pos=target['pos'], __lcBagSerial=target['__lcBagSerial']))
        self.assertIsNone(self.call('__lcFocusIndex', manager, target))
        target = entries[170]['target']
        entries[len(entries)//2] = dict(target=dict(id=5))
        self.assertEqual(self.call('__lcFocusIndex', manager, target), 170)
        self.assertEqual(len(calls), 1)

    def test_mixed_focus_search_handles_player_runs_at_both_ends(self):
        import math
        self.env['Math']['floor'] = math.floor
        calls = []
        bags = [dict(__lcBagFocus=True, __lcBagSerial=i+1, pos=i) for i in range(120)]
        entries = Arr(dict(target=dict(id=i)) for i in range(40))
        entries.extend(dict(target=t) for t in bags[:60])
        entries.extend(dict(target=dict(id=i)) for i in range(40, 100))
        entries.extend(dict(target=t) for t in bags[60:])
        entries.extend(dict(target=dict(id=i)) for i in range(100, 160))
        manager = dict(sf_arr=entries, __lcFocusIndexOrig=calls.append)
        for i in (0, 60, 59, 119, 43, 61):
            index = self.call('__lcFocusIndex', manager, bags[i])
            self.assertIs(entries[index]['target'], bags[i])
            entries.pop(index)
        self.assertFalse(calls)
        self.assertIsNone(self.call('__lcFocusIndex', manager, bags[61]))
        self.assertIs(calls[0], bags[61])

    def test_new_bag_focus_shortcut_preserves_live_lookup_and_replacement(self):
        calls = []
        manager = dict(sf_arr=Arr(), __lcFocusOrig=lambda obj: calls.append(obj) or 'native')
        for index in range(400):
            target = dict(_name='lootBag_' + str(index), pos=index, driver=True)
            self.call('__lcFocus', manager, target)
            self.assertEqual(len(calls), index)
            self.assertEqual(self.call('__lcFocus', manager, target), 'native')
            focus = dict(target=target)
            manager['sf_arr'].append(focus)
            self.assertIs(self.call('__lcFocus', manager, target), focus)
            target['scObj'] = True
        existing = dict(_name='lootBag_3', pos=3, driver=True, scObj=True)
        self.assertEqual(self.call('__lcFocus', manager, existing), 'native')
        self.assertEqual(self.call('__lcFocus', manager, dict(_name='player', pos=3, driver=True)), 'native')

    def test_short_walk_preserves_absolute_cells_and_search_bounds(self):
        import math
        self.env['Math'].update(abs=abs, min=min, max=max, floor=math.floor)
        for start, end in (((0, 0), (2, 1)), ((15, 16), (12, 14)), ((28, 38), (29, 39))):
            calls = []
            def search(x, y, u, v, left, top, width, height):
                calls.append((left, top, width, height))
                self.assertEqual((left + x, top + y), (start[0] + 7, start[1] + 9))
                self.assertEqual((left + u, top + v), (end[0] + 7, end[1] + 9))
                self.assertGreaterEqual(min(left - 7, top - 9, x, y, u, v), 0)
                self.assertLessEqual(left + width, 37)
                self.assertLessEqual(top + height, 49)
                self.assertLess(max(x, u), width)
                self.assertLess(max(y, v), height)
                self.assertLess(width * height, 1200)
                return result
            result = [[end[0] + 7, end[1] + 9]]
            self.assertIs(self.call('__lcSearchWay', dict(__lcSearchWayOrig=search),
                                    *start, *end, 7, 9, 30, 40), result)
            self.assertEqual(len(calls), 1)

    def test_walk_retries_original_grid_for_detours_or_incomplete_routes(self):
        import math
        self.env['Math'].update(abs=abs, min=min, max=max, floor=math.floor)
        original = (5, 6, 8, 6, 0, 0, 64, 128)
        for candidate in ([], [[7, 6]], [[8, 6]] * 7, None):
            calls = []
            def search(*args):
                calls.append(args)
                return fallback if args == original else candidate
            fallback = [[6, 6], [7, 6], [8, 6]]
            self.assertIs(self.call('__lcSearchWay', dict(__lcSearchWayOrig=search), *original), fallback)
            self.assertEqual(len(calls), 2)
            self.assertEqual(calls[-1], original)
        for args in ((1, 1, 14, 1), (2, 2, 2, 2), (-1, 2, 2, 2), (63, 3, 64, 4)):
            calls = []
            self.call('__lcSearchWay', dict(__lcSearchWayOrig=lambda *a: calls.append(a)),
                      *args, 0, 0, 64, 128)
            self.assertEqual(calls, [args + (0, 0, 64, 128)])

    def test_clan_labels_share_one_listener_per_scene_and_release_it(self):
        inspector, party = Publisher(), Publisher()
        kind = 'OTHER_CLAN_MEMBER_ARRIVED'
        self.env['lol']['core'].update(
            clans=dict(ClanInspector=dict(getInstance=lambda: inspector),
                       ClanEvent=dict(OTHER_CLAN_MEMBER_ARRIVED=kind)),
            player=dict(Gamer=dict(ID=0)))
        scene = self.scene()
        scene['helperObjects'] = {}
        self.call('__lcSceneInit', scene)
        calls = []

        def add(i):
            panel = self.info_panel(party, Publisher())
            panel.update(id=i, _parent=dict(_parent=scene),
                         clanNameUpdate=lambda event: calls.append(i))
            scene['helperObjects'][i] = panel
            inspector.addEventListener(kind, panel, panel['clanNameUpdate'])
            self.call('__lcInfoNick', panel, i)
            return panel

        labels = [add(i) for i in range(100)]
        self.assertEqual(len(inspector.listeners), 1)
        event, target, fn = inspector.listeners[0]
        self.assertEqual(event, kind)
        self.assertIs(target, scene)

        def notify(i):
            fn.invoke(target, [dict(type=kind, body=dict(id=i))])

        for i in range(1, 100):
            notify(i)
        self.assertEqual(calls, list(range(1, 100)))
        calls.clear()
        labels[42]['kill']()
        notify(42)
        self.assertFalse(calls)
        add(42)
        notify(42)
        self.assertEqual(calls, [42])
        calls.clear()
        notify(0)
        self.assertEqual(sorted(calls), list(range(100)))
        self.call('__lcSceneKill', scene)
        self.assertFalse(inspector.listeners)
        self.assertIsNone(scene['__lcLabels'])
        notify(0)
        self.assertEqual(len(calls), 100)

    def test_bottom_search_matches_native_for_ties_gaps_and_moving_rows(self):
        import random
        rng = random.Random(117)
        actor = dict(point=dict(x=0, y=0))
        rows = Arr()
        for i in range(150):
            x = rng.randrange(30)
            rows.append(dict(left=dict(x=x), right=dict(x=x + rng.randrange(6)),
                             y=rng.randrange(20), serial=i))
        rows.insert(28, actor)
        rows.append(dict(serial=151))

        def collision(obj, row):
            x = obj['point']['x']
            if not row.get('left') or not row['left']['x'] <= x <= row['right']['x']:
                return 0
            return 1 if obj['point']['y'] > row['y'] else -1

        dm = dict(objectList=rows, getSimpleCollision=collision)
        for x in range(-1, 37):
            for y in (0, 5, 10, 20):
                actor['point'] = dict(x=x, y=y)
                expected = next((i + 1 for i in reversed(range(len(rows)))
                                 if rows[i] is not actor and collision(actor, rows[i]) == 1), 0)
                self.assertEqual(self.call('__lcSearchBottom', dm, actor), expected)

    def test_bottom_search_keeps_live_fronts_between_fixed_bags(self):
        actor = dict(point=dict(x=0, y=4))
        moving = dict(left=dict(x=2), right=dict(x=3))
        rows = Arr([dict(__lootColumn=0), moving, actor, dict(__lootColumn=4)])
        hits = []

        def collide(obj, row):
            hits.append(row)
            return 1

        dm = dict(objectList=rows, getSimpleCollision=collide)
        self.assertEqual(self.call('__lcSearchBottom', dm, actor), 1)
        self.assertEqual(hits, [rows[0]])
        moving['left']['x'] = 0
        self.assertEqual(self.call('__lcSearchBottom', dm, actor), 2)
        actor['point']['x'] = 4
        self.assertEqual(self.call('__lcSearchBottom', dm, actor), 4)
        self.assertEqual(hits, [rows[0], moving, rows[3]])

    def test_clan_appearance_refreshes_only_the_affected_label(self):
        self.env['lol']['core']['player'] = dict(Gamer=dict(ID=0))
        calls = []
        labels = [dict(id=i, __lcClanNameOrig=lambda i=i: calls.append(i))
                  for i in range(101000000, 101000050)]
        for label in labels:
            for other in labels:
                self.call('__lcClanName', label, dict(type='OTHER_CLAN_MEMBER_ARRIVED',
                                                      body=dict(id=other['id'])))
        self.assertEqual(calls, [label['id'] for label in labels])
        for event in (None, dict(type='OTHER_CLAN_MEMBER_ARRIVED', body=dict(id=0)),
                      dict(type='OTHER_CLAN_MEMBER_ARRIVED', body={}),
                      dict(type='CLAN_INVITE_ANSWER_SUCCES', body=dict(id=101000003)),
                      dict(type='NEW_CLAN_MEMBER_ADDED', body=dict(id=101000003))):
            calls.clear()
            for label in labels:
                self.call('__lcClanName', label, event)
            self.assertEqual(calls, [label['id'] for label in labels])

    def test_camera_only_writes_corrections_and_stops_the_affected_slide(self):
        import math
        from avm_test import execute

        class Clip(dict):
            def __setitem__(self, key, value):
                writes.append((key, value))
                super().__setitem__(key, value)

        for axis, lo, hi, prop in (('X', 'left', 'right', '_x'), ('Y', 'top', 'bottom', '_y')):
            body = w.fn_location_bound(axis).assemble()
            for low, high in ((-1280, 0), (0, 0), (652, 0), (-24.4, 1.2)):
                mid = (low + high) / 2
                for pos in (low, high, mid, low - 1, high + 1, math.nan):
                    writes, stops = [], []
                    clip = Clip({prop: pos})
                    frame = {lo: low, hi: high, 'setArea': True, 'cont_mc': clip,
                             'deleteEnterFrame': stops.append}
                    frame['_parent'] = dict(locationFrame=frame)
                    env = dict(this=frame, isNaN=math.isnan)
                    execute(body, env)
                    target = mid if low >= high else high if math.isnan(pos) else max(low, min(pos, high))
                    self.assertEqual(clip[prop], target)
                    # The next tick must leave the corrected position alone.
                    execute(body, env)
                    self.assertEqual(writes, [] if pos == target else [(prop, target)])
                    self.assertEqual(stops, [] if pos == target else ['slideCont' + axis])
            for own, ready in ((False, True), (True, False)):
                calls = []
                frame = {'setArea': ready, '__wideBound' + axis + 'Orig': lambda: calls.append(axis)}
                frame['_parent'] = dict(locationFrame=frame if own else None)
                execute(body, dict(this=frame))
                self.assertEqual(calls, [axis])

    def test_slide_retirement_ignores_other_groups_and_calls_native_once(self):
        windows = [dict(resizeStage=lambda: None) for _ in range(3)]
        for panel in windows:
            self.state.addEventListener('resizeStage', panel)
        calls = []
        group = dict(windowList=Arr(windows[:2]), __lcSlideKillOrig=lambda: calls.append(1))
        self.call('__lcSlideKill', group)
        self.assertEqual(calls, [1])
        self.assertEqual(len(self.state.listeners), 1)
        self.assertIs(self.state.listeners[0][1], windows[2])

    def test_map_and_modal_retirement(self):
        self.shifter['chat'] = self.chat
        location, walker = Publisher(), Publisher()
        survivor = dict(resizeStage=lambda: None)
        self.state.addEventListener('resizeStage', survivor)
        calls = []
        for _ in range(50):
            pan = dict(locationMap=location, onEnterFrame=True,
                       openEQ=dict(run=True, Break=lambda: calls.append('stop')),
                       closeEQ=dict(run=False, Break=lambda: self.fail('idle animation')),
                       __lcMiniKillOrig=lambda: calls.append('kill'),
                       __lcMiniInitOrig=lambda: self.fail('late init'),
                       __lcMiniShowOrig=lambda show: self.fail('late show'))
            modal = dict(chatRes=lambda: None, __lcRemoveOrig=lambda: calls.append('remove'))
            world = dict(master=self.master, globalMap=dict(gamer=dict(walker=walker)),
                         globalMapFrame=dict(active=True), tStopMove=dict(Clear=lambda: calls.append('timeout')),
                         __lcGlobalKillOrig=lambda: calls.append('world'),
                         chWAck=lambda: None, stopMoveGamer=lambda: None, startMoveGamer=lambda: None)
            for owner in (pan, modal, world):
                owner['resizeStage'] = lambda: None
                self.state.addEventListener('resizeStage', owner)
            location.addEventListener('position', pan)
            self.chat.addEventListener('chatRes', modal)
            self.master.addEventListener('changeWorld', world, world['chWAck'])
            for event in ('stopMove', 'startMove'):
                walker.addEventListener(event, world, world[event + 'Gamer'])
            self.call('__lcMiniKill', pan)
            self.call('__lcMiniKill', pan)
            self.call('__lcMiniInit', pan)
            self.call('__lcMiniShow', pan, True)
            self.call('__lcModalRemove', modal)
            self.assertFalse(self.chat.listeners)
            self.call('__lcModalUnload', modal)
            self.call('__lcGlobalKill', world)
            self.assertIs(self.keys[-2], world)
            self.assertIs(self.keys[-1], world['globalMapFrame'])
            self.assertIs(self.mouse[-1], world)
            self.assertIsNone(pan['onEnterFrame'])
            self.assertEqual(self.state.listeners, [('resizeStage', survivor, survivor['resizeStage'])])
            for source in (location, walker, self.master, self.chat):
                self.assertFalse(source.listeners)
        self.assertEqual(calls, ['stop', 'kill', 'remove', 'timeout', 'world'] * 50)

    def test_dense_load_deduplicates_only_external_sprite_requests(self):
        def row(name, kind='ext'):
            return dict(resType=kind, resID=name)
        sprites = Arr([row('a.png'), row('b.png', 'lib'), row('c.png')] * 50)
        decorations = Arr([row('a.png'), row('d.png'), row('c.png')])
        loc = dict(libraryID='town', back=dict(resType='ext', id='a.png'),
                   sprites=sprites, bgDecorations=decorations)
        calls = []
        def load(plan):
            # A synchronous locLoaded callback must still see the full scene.
            self.assertIs(loc['sprites'], sprites)
            self.assertIs(loc['bgDecorations'], decorations)
            self.assertEqual((len(sprites), len(decorations)), (150, 3))
            self.assertEqual(plan['libraryID'], 'town')
            self.assertIs(plan['back'], loc['back'])
            calls.append([r['resID'] for r in plan['sprites'] + plan['bgDecorations']])
        loader = dict(__lcLoadSourcesOrig=load)
        for _ in range(2):
            self.call('__lcLoadSources', loader, loc)
        self.assertEqual(calls, [['a.png', 'c.png', 'd.png']] * 2)

    def test_small_and_deferred_loads_use_original_description(self):
        loader = dict(__lcLoadSourcesOrig=lambda value: value)
        loc = dict(sprites=Arr(), bgDecorations=Arr())
        self.assertIs(self.call('__lcLoadSources', loader, loc), loc)
        loader['libSrc'] = dict(status='loading')
        loc['sprites'] = Arr([dict(resType='ext', resID='a.png')] * 100)
        self.assertIs(self.call('__lcLoadSources', loader, loc), loc)

    def test_same_location_reload_preserves_one_return_trip_only(self):
        def source(name):
            return dict(status='loaded', totalBytes=4096,
                        sourceURL='/res/locations/libs/sprite/' + name + '.swf',
                        cont_mc=dict(_totalframes=1, _width=96, _height=96))
        released, cache = [], {}
        loader = dict(loadedSourceList=cache, unloadSource=released.append)
        def enter(number, name):
            cache.setdefault(name, source(name))
            self.call('__lcUnloadSources', loader, dict(locID=number, libraryID='town',
                      back=dict(resType='lib'), bgDecorations=Arr(),
                      sprites=Arr([dict(resType='ext', resID=name)])))
        enter(1, 'a.png')
        original = cache['a.png']
        for _ in range(100):
            enter(2, 'b.png')
            self.assertEqual(loader['__lcWarmNames'], ['a.png'])
        enter(1, 'a.png')
        self.assertIs(cache['a.png'], original)
        self.assertFalse(released)
        enter(3, 'c.png')
        self.assertEqual(released, ['b.png'])
        cache['a.png']['cont_mc']['_totalframes'] = 2
        enter(3, 'c.png')
        self.assertEqual(released, ['b.png', 'a.png'])

    def test_asset_unload_keeps_current_scenery_and_prunes_old_null_names(self):
        released = []
        sources = {'lib': object(), 'background': object(), 'palm': object(),
                   'decoration': object(), 'old': object(), 'retired-null': None}
        loader = dict(loadedSourceList=sources, unloadSource=lambda name: released.append(name))
        loc = dict(libraryID='lib', back=dict(resType='ext', id='background'),
                   sprites=Arr([dict(resType='ext', resID='palm'), dict(resType='lib', resID='ignored')]),
                   bgDecorations=Arr([dict(resType='ext', resID='decoration')]))
        self.call('__lcUnloadSources', loader, loc)
        self.assertEqual(released, ['old'])
        self.assertEqual(set(sources), {'lib', 'background', 'palm', 'decoration'})
        for i in range(25):
            sources['unused-%d' % i] = object()
            self.call('__lcUnloadSources', loader, loc)
        self.assertEqual(len(released), 26)
        self.assertEqual(len(sources), 4)

    def test_return_trip_only_reuses_small_static_sprites_for_one_transition(self):
        def source(name, frames=1, width=100, size=8192):
            return dict(status='loaded', totalBytes=size,
                        sourceURL='/res/locations/libs/sprite/' + name + '.swf',
                        cont_mc=dict(_totalframes=frames, _width=width, _height=100))
        images = {'can.png': source('can.png'), 'big.png': source('big.png', width=12000),
                  'fx.png': source('fx.png', frames=4), 'huge.png': source('huge.png', size=524289),
                  'actor': source('actor'), 'pending.png': dict(status='loading')}
        released = []
        loader = dict(loadedSourceList=images, unloadSource=released.append)
        def enter(name, ids):
            loc = dict(libraryID=name, back=dict(resType='lib'),
                       sprites=Arr(dict(resType='ext', resID=i) for i in ids), bgDecorations=Arr())
            self.call('__lcUnloadSources', loader, loc)
        enter('town', list(images) + ['can.png'])
        self.assertEqual(loader['__lcSpriteNames'], list(images))
        self.assertFalse(released)
        enter('school', [])
        self.assertEqual(list(images), ['can.png'])
        enter('town', ['can.png'])
        self.assertNotIn('can.png', released)
        enter('school', [])
        enter('station', [])
        self.assertFalse(images)
        self.assertEqual(released.count('can.png'), 1)

    def test_return_trip_cache_limits_and_changed_url_reload(self):
        images = {}
        for i in range(54):
            name = 'prop%d.png' % i
            images[name] = dict(status='loaded', totalBytes=2048,
                                sourceURL='/res/locations/libs/sprite/' + name + '.swf',
                                cont_mc=dict(_totalframes=1, _width=40, _height=40))
        loc = dict(libraryID='town', back=dict(resType='lib'), bgDecorations=Arr(),
                   sprites=Arr(dict(resType='ext', resID=i) for i in images))
        calls = []
        loader = dict(loadedSourceList=images, unloadSource=calls.append,
                      __lcRequestSourceOrig=lambda *args: calls.append(args))
        self.call('__lcUnloadSources', loader, loc)
        self.assertEqual(len(loader['__lcSpriteNames']), 54)
        loc['sprites'] = Arr()
        self.call('__lcUnloadSources', loader, loc)
        self.assertEqual(len(images), 40)
        calls.clear()
        name = 'prop0.png'
        url = images[name]['sourceURL']
        self.call('__lcRequestSource', loader, name, url)
        self.call('__lcRequestSource', loader, name, url + '?new')
        self.assertEqual(calls, [(name, url), name, (name, url + '?new')])
        self.assertIsNone(images[name])

    def test_amazon_removes_only_the_orphan_exit_before_native_loading(self):
        for lid in (192, 193):
            cells = Arr(dict(num=n, zone=True, unreachable=False) for n in (8067, 4991, 8253))
            east = cells[1]
            info = dict(locID=lid, zones=Arr(['south1', 'east', 'south2']))
            calls = []
            owner = dict(generatedLoc=dict(locationGrid=dict(zone_arr=cells)),
                         __lcLocationSourcesOrig=lambda loc: calls.append(list(loc['zones'])))
            for _ in range(2):
                self.call('__lcLocationSources', owner, info)
            expected = ['south1', 'south2'] if lid == 192 else ['south1', 'east', 'south2']
            self.assertEqual(calls, [expected, expected])
            self.assertEqual([c['num'] for c in cells], [8067, 8253] if lid == 192 else [8067, 4991, 8253])
            self.assertEqual(east['zone'], lid != 192)
            self.assertFalse(east['unreachable'])
            self.assertTrue(all(c['zone'] for c in cells))

    def test_shared_scenery_does_not_spend_return_budget(self):
        def source(name):
            return dict(status='loaded', totalBytes=262144,
                        sourceURL='/res/locations/libs/sprite/' + name + '.swf',
                        cont_mc=dict(_totalframes=1, _width=64, _height=64))
        images = {name: source(name) for name in ('shared.png', 'one.png', 'two.png', 'three.png')}
        loader = dict(loadedSourceList=images, unloadSource=lambda name: None)
        def enter(ids):
            rows = Arr(dict(resType='ext', resID=i) for i in ids)
            self.call('__lcUnloadSources', loader, dict(libraryID='town', back=dict(resType='lib'),
                                                        sprites=rows, bgDecorations=rows))
        enter(list(images))
        enter(['shared.png'])
        self.assertEqual(set(images), {'shared.png', 'one.png', 'two.png'})
        self.assertEqual(loader['__lcWarm'], {'one.png': True, 'two.png': True})
        enter([])
        self.assertEqual(set(images), {'shared.png'})

    def test_return_to_same_backdrop_reuses_only_live_static_pixels(self):
        src = dict(status='loaded', cont_mc=dict(_totalframes=1))
        self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(city=src))))
        info = dict(locID=128, libraryID='city', back=dict(id='city.jpg', resType='lib', fx=''),
                    bgDecorations=Arr())
        location = dict(locInfo=info, locationGrid=dict(gridW=64, gridH=128, zone_arr=Arr([dict(num=7)])))
        self.master['currentLocation'] = location
        self.env['lol']['core'].update(Master=dict(getInstance=lambda: self.master),
                                        location=dict(LocationGrid=dict(cellW=40, cellH=15)))
        def native(name):
            return dict(width=1024, height=1024)
        src['__lcFromLibOrig'] = native
        view = dict(attachBitmap=lambda *args: None)
        def paint(_):
            view['backgroundBM'] = dict(width=2560, height=1920, dispose=lambda: None)
        view['__lcBackdropOrig'] = paint
        seen = []
        def build():
            seen.append([self.call('__lcFromLib', src, str(i) + '.png') for i in range(5)])
            self.call('__lcBackdrop', view, info)
        builder = dict(currentLocation=location, __lcBuildOrig=build)
        def visit():
            self.call('__lcBuild', builder)
            scene = self.scene()
            scene['bg_mc'] = view
            self.call('__lcSceneInit', scene)
            self.call('__lcSceneKill', scene)
            self.assertIsNone(src['__lcArt'])
            self.assertEqual(self.global_['__lcBackdropCache']['artBytes'], 16777216)
        visit()
        visit()
        for i in range(4):
            self.assertIs(seen[0][i], seen[1][i])
        self.assertIsNot(seen[0][4], seen[1][4])
        seen[1][1]['width'] = -1
        visit()
        self.assertIsNot(seen[1][1], seen[2][1])
        src['cont_mc'] = dict(_totalframes=1)
        visit()
        self.assertIsNot(seen[2][0], seen[3][0])
        info['locID'] = 129
        visit()
        self.assertIsNot(seen[3][0], seen[4][0])
        src['sourceURL'] = 'city.swf?v=2'
        visit()
        self.assertIsNot(seen[4][0], seen[5][0])
        self.call('__lcDropBackdrop')
        self.assertIsNone(self.global_['__lcBackdropCache'])
        visit()
        self.assertIsNot(seen[5][0], seen[6][0])

    def test_duplicate_static_art_shares_pixels_only_during_one_build(self):
        def draw(name):
            return dict(width=32 if name != 'big.png' else 50000, height=48)
        src = dict(status='loaded', cont_mc=dict(_totalframes=1), __lcFromLibOrig=draw)
        self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(town=src))))
        def art(name):
            return self.call('__lcFromLib', src, name)
        held = []
        def build():
            held.append(art('house.png'))
            self.assertIs(art('house.png'), held[-1])
            for name in ('big.png', 'movie', 'background.jpg'):
                self.assertIsNot(art(name), art(name))
        builder = dict(currentLocation=dict(locInfo=dict(libraryID='town')), __lcBuildOrig=build)
        for _ in range(2):
            self.call('__lcBuild', builder)
            self.assertIsNone(src['__lcArt'])
            self.assertEqual(src['__lcArtBytes'], 0)
        self.assertIsNot(held[0], held[1])
        def fail():
            art('house.png')
            raise ValueError('bad library')
        builder['__lcBuildOrig'] = fail
        with self.assertRaises(ValueError):
            self.call('__lcBuild', builder)
        self.assertIsNone(src['__lcArt'])
        self.assertEqual(held[0]['width'], 32)

    def test_walker_skips_missing_front_columns_but_keeps_real_edges_and_ties(self):
        # Residential quarter 127. O_can has a gap across the market.
        def prop(*points):
            pts = [dict(x=x, y=y) for x, y in points]
            return dict(type='static', left=pts[0], right=pts[-1],
                        getFrontHex=lambda key, x: next((p for p in pts if p[key] == x), None))
        def collision(actor, row):
            x = actor['point']['x']
            if x < row['left']['x'] or x > row['right']['x']:
                return 0
            front = row['getFrontHex']('x', x)
            return 1 if front and actor['point']['y'] > front['y'] else -1
        actor = dict(type='dynamic')
        rows = Arr([prop((29, 21), (40, 26)), actor, prop((35, 40), (39, 43)),
                    prop((37, 78), (38, 78), (39, 78)), prop((38, 99))])
        def native(obj):
            return next((i for i, row in enumerate(rows)
                         if row is not obj and collision(obj, row) < 0), len(rows))
        dm = dict(objectList=rows, __lcSearchTopOrig=native, getSimpleCollision=collision)
        for x, y, expected in [(38, 79, 4), (38, 78, 3), (38, 77, 3), (38, 100, 5),
                               (29, 21, 0), (40, 25, 0), (35, 38, 2), (45, 50, 5)]:
            actor['point'] = dict(x=x, y=y)
            self.assertEqual(self.call('__lcSearchTop', dm, actor), expected)

    def test_kills_pickups_and_deliveries_update_without_consuming_other_reads(self):
        cls = dict(callCount=4)
        self.env['lol']['core']['quests'] = dict(QuestInspector=cls)
        updates = []
        def ack():
            cls['callCount'] -= 1
        ins = dict(__lcUpdateOrig=ack)
        def native(event):
            updates.append(event['param']['q_id'])
            self.call('__lcQuestAck', ins)
        def fail(event):
            raise ValueError('bad progress')
        for action in ('Kill', 'Bring', 'Deliver'):
            fn = '__lc' + action + 'Progress'
            original = '__lc' + action + 'Orig'
            ins[original] = native
            cls['callCount'] = 4
            self.call(fn, ins, dict(param=dict(q_id=1)))
            self.assertEqual(cls['callCount'], 4)
            self.call('__lcQuestAck', ins)
            self.assertEqual(cls['callCount'], 3)
            cls['callCount'] = 1
            ins['__lcWaitingID'] = 2
            for qid, pending in ((1, 1), (2, 0), (2, 0)):
                self.call(fn, ins, dict(param=dict(q_id=qid)))
                self.assertEqual(cls['callCount'], pending)
            self.assertIsNone(ins['__lcWaitingID'])
            ins[original] = fail
            with self.assertRaises(ValueError):
                self.call(fn, ins, dict(param=dict(q_id=1)))
            self.assertIsNone(ins['__lcProgress'])
        self.assertEqual(updates, [1, 1, 2, 2] * 3)

    def test_retired_minimap_and_npc_markers_leave_the_quest_dispatcher(self):
        inspector, location = Publisher(), Publisher()
        self.env['lol']['core']['quests'] = dict(QuestInspector=dict(sInstance=inspector))
        view = dict(currentLocation=location, questUpdate='map', __lcMiniUpdateOrig=lambda: None)
        panel = dict(content=view, __lcMiniShowOrig=lambda _: None)
        info = dict(setNPCMark='mark', __lcInfoKillOrig=lambda: None)
        for event in ('addPlayer', 'removePlayer', 'dead', 'finishPart', 'enemy'):
            view[event] = event
            location.addEventListener(event, view)
        inspector.addEventListener('update', view, 'map')
        inspector.addEventListener('update', info, 'mark')
        inspector.addEventListener('update', self.chat, 'live')
        self.call('__lcMiniUpdate', view, dict(target=dict(__lcReading=97)))
        self.call('__lcMiniShow', panel, False)
        self.call('__lcInfoKill', info)
        self.call('__lcInfoKill', info)
        self.assertIsNone(view['onEnterFrame'])
        self.assertFalse(location.listeners)
        self.assertEqual(inspector.listeners, [('update', self.chat, 'live')])

    def test_barmaley_caption_and_damage_do_not_change_other_mobs(self):
        for kind, name, boss in ((4945, 'Бармалей', True), (4945, 'Вожак', False),
                                 (2429, 'Злобный Санта', False), (570, 'Салага', False)):
            calls = []
            panel = dict(player=dict(isMob=True, playerInfo=dict(persType=kind, name=name)),
                         __lcColorOrig=lambda: calls.append('native'),
                         __lcDamageOrig=lambda clip, duration: calls.append((clip['_y'], duration)))
            self.call('__lcBossColor', panel)
            self.call('__lcDamageNumber', panel, dict(_y=0), 35)
            self.assertEqual(panel.get('relation'), 'enemy' if boss else None)
            self.assertEqual(calls, [(-18, 35)] if boss else ['native', (0, 35)])

    def test_tree_marker_clears_star_without_moving_other_npcs(self):
        info = dict(player=dict(playerInfo=dict(persType=6538)), info_txt=dict(_y=-95, _x=-100),
                    infoShadow_txt=dict(_y=-94, _x=-99), npcMark=dict(_y=-95), __lcNPCMarkOrig=lambda event: None)
        for _ in range(3):
            self.call('__lcNPCMark', info, dict(target={}))
            self.assertEqual(info['npcMark']['_x'], -6)
            self.assertEqual(info['info_txt']['_x'], -106)
            self.assertEqual(info['infoShadow_txt']['_x'], -105)
            self.assertEqual(info['npcMark']['_y'], -75)
            self.assertEqual(info['info_txt']['_y'], -75)
            self.assertEqual(info['infoShadow_txt']['_y'], -74)
        for feet, star in ((201, 43), (310, 152)):
            anchor = feet - 100
            centre = anchor + info['info_txt']['_y'] + 8
            self.assertEqual(star - centre, 9)
            self.assertLess(anchor + info['npcMark']['_y'], centre - 4)
        mark = info.pop('npcMark')
        info['info_txt']['_y'] = -95
        self.call('__lcNPCMark', info)
        self.assertEqual(info['info_txt']['_y'], -75)
        self.assertNotIn('npcMark', info)
        info['npcMark'] = mark
        info['player']['playerInfo']['persType'] = 6540
        info['info_txt']['_y'] = -95
        info['npcMark']['_y'] = -95
        self.call('__lcNPCMark', info, dict(target={}))
        self.assertEqual(info['npcMark']['_y'], -95)
        self.assertEqual(info['info_txt']['_y'], -95)
        del info['npcMark']
        self.call('__lcNPCMark', info, dict(target={}))
        self.assertNotIn('npcMark', info)

    def test_chest_append_preserves_pending_static_reads_until_full_list(self):
        def native(event):
            data = event['param']
            inspector['cqList'] = dict(zip(data['q_types'], data['q_id']))
        inspector = dict(__lcQuestListOrig=native)
        def receive(kinds, ids, **flags):
            self.call('__lcQuestList', inspector, dict(param=dict(q_types=kinds, q_id=ids, **flags)))
        receive([667, 19501], [90, 91])
        receive([19567], [92], q_append=1)
        self.assertEqual(inspector['cqList'], {667: 90, 19501: 91, 19567: 92})
        receive([19567], [93], q_append=1)
        self.assertEqual(inspector['cqList'][19567], 93)
        receive([667], [94])
        self.assertEqual(inspector['cqList'], {667: 94})
        receive([], [])
        self.assertEqual(inspector['cqList'], {})

    def test_quest_refresh_does_not_consume_pending_reads(self):
        cls = dict(callCount=3)
        self.env['lol']['core']['quests'] = dict(QuestInspector=cls)
        updates = []
        quest = Publisher()
        quest['setName'] = lambda name: quest.dispatch('questUpdate')
        def ack():
            cls['callCount'] -= 1
        def native(event):
            inspector['statusCount'] += 1
            self.call('__lcQuestAck', inspector)
        inspector = dict(createQuest=lambda kind: quest, statusCount=1, lockUpdate=True,
                         questNameUpdateHandler=lambda: updates.append('name'),
                         questUpdate=lambda: updates.append('hidden'),
                         __lcUpdateOrig=ack, __lcStatusOrig=native)
        for status in (1, 0, 1):
            self.call('__lcStatusDispatch', inspector,
                      dict(param=dict(type=387, q_type=0, status=status, name=123, q_refresh=1)))
            self.assertEqual(quest['available'], status)
            self.assertTrue(inspector['lockUpdate'])
        self.assertEqual(updates, ['name', 'hidden', 'name'])
        self.assertEqual((cls['callCount'], inspector['statusCount']), (3, 1))
        self.call('__lcStatusDispatch', inspector, dict(param=dict(type=398)))
        self.assertEqual((cls['callCount'], inspector['statusCount']), (2, 2))

    def test_quest_status_scope_only_skips_unrelated_markers_and_coalesces_map_redraws(self):
        marks, paints = [], []
        inspector = {}
        npc = dict(hasQuest=lambda q, kind: (q, kind) in ((10, 'get'), (11, 'take')))
        info = dict(player=npc, __lcNPCMarkOrig=lambda event=None: marks.append(inspector.get('__lcReading')))
        view = dict(__lcMiniUpdateOrig=lambda: paints.append('map'))
        def status(event):
            self.call('__lcNPCMark', info, dict(target=inspector))
            self.call('__lcMiniUpdate', view, dict(target=inspector))
        inspector['__lcStatusOrig'] = status
        for q in (10, 11, 12, 13):
            self.call('__lcStatusDispatch', inspector, dict(param=dict(type=q)))
            self.assertIsNone(inspector['__lcReading'])
        self.assertFalse(paints)
        view['onEnterFrame'].invoke(view, [])
        self.assertIsNone(view['onEnterFrame'])
        self.assertEqual(paints, ['map'])
        self.call('__lcNPCMark', info, dict(target=inspector))
        self.shifter['locationScreen'] = dict(miniMapPan=dict(content=view))
        self.call('__lcNPCMark', info)
        self.assertIs(view['onEnterFrame'], self.functions['__lcMiniPaint'])
        self.assertEqual(marks, [10, 11, None, None])
        self.call('__lcMiniUpdate', view, dict(target=inspector))
        self.assertEqual(paints, ['map', 'map'])
        def fail(event):
            raise ValueError('bad status')
        inspector['__lcStatusOrig'] = fail
        with self.assertRaises(ValueError):
            self.call('__lcStatusDispatch', inspector, dict(param=dict(type=14)))
        self.assertIsNone(inspector['__lcReading'])

    def test_scene_area_prunes_only_detached_display_entries(self):
        def rectangle(*args):
            return dict(contains=lambda x, y: True)
        self.functions['__lcShowArea'].closure['flash'] = dict(geom=dict(Rectangle=rectangle))
        active = []
        actors = {0: dict(id=0), 1: dict(_parent=dict(name='scene')),
                  2: dict(scObj=dict(id=2)), 3: dict(activate=active.append),
                  4: dict(id=4), 5: dict(_x=0, _y=0, activate=active.append)}
        for i in range(1000, 1200):
            actors[i] = dict(id=i)
        scene = dict(_parent=dict(_x=0, _y=0), viewArea=dict(width=100, height=100),
                     leftRightIndention=0, topBottomIndention=0,
                     playerList=actors, helperObjects={4: dict(_visible=True)})
        self.call('__lcShowArea', scene)
        self.assertEqual(set(actors), set(range(6)))
        self.assertEqual(active, [True])
        actors[1000] = dict(_x=0, _y=0, activate=active.append)
        self.call('__lcShowArea', scene)
        self.assertIn(1000, actors)
        self.assertEqual(active, [True, True, True])

    def test_scene_area_skips_detached_clips_but_accepts_reused_id_at_zero(self):
        def rectangle(x, y, width, height):
            return dict(contains=lambda a, b: 0 <= a < width and 0 <= b < height)
        self.functions['__lcShowArea'].closure['flash'] = dict(geom=dict(Rectangle=rectangle))
        changes = []
        panel = dict(_visible=True)
        scene = dict(_parent=dict(_x=0, _y=0), viewArea=dict(width=100, height=100),
                     leftRightIndention=0, topBottomIndention=0,
                     playerList={42: dict(activate=changes.append), 7: None},
                     helperObjects={42: panel})
        self.call('__lcShowArea', scene)
        self.assertFalse(changes)
        self.assertTrue(panel['_visible'])
        scene['playerList'][42] = dict(_x=0, _y=0, isActive=False, activate=changes.append)
        self.call('__lcShowArea', scene)
        self.assertEqual(changes, [True])

    def test_scene_area_keeps_edge_rules_firing_and_labels_on_camera_return(self):
        def rectangle(x, y, width, height):
            return dict(contains=lambda a, b: x <= a < x + width and y <= b < y + height)
        self.functions['__lcShowArea'].closure['flash'] = dict(geom=dict(Rectangle=rectangle))
        scene = dict(_parent=dict(_x=-10, _y=-20), viewArea=dict(width=1000, height=700),
                     leftRightIndention=50, topBottomIndention=100, playerList={}, helperObjects={})
        changes = []
        def add(key, x, y, pose):
            actor = dict(_x=x, _y=y, isActive=True, __behavior=pose)
            def activate(on):
                changes.append((key, on))
                if pose != 'fire':
                    actor['isActive'] = on
            actor['activate'] = activate
            scene['playerList'][key] = actor
            scene['helperObjects'][key] = dict(_visible=True)
        add(0, 10, 20, 'fire_in')
        add(800000001, 1060, 819, 'run')
        add(2, 1059, 820, 'die')
        add(3, 1059, 819, 'fire')
        self.call('__lcShowArea', scene)
        self.assertCountEqual(changes, [(800000001, False), (2, False), (3, True)])
        changes.clear()
        self.call('__lcShowArea', scene)
        self.assertEqual(changes, [(3, True)])
        scene['_parent'].update(_x=-1060, _y=-819)
        self.call('__lcShowArea', scene)
        self.assertTrue(scene['helperObjects'][800000001]['_visible'])
        self.assertFalse(scene['helperObjects'][3]['_visible'])
        self.assertIn((3, False), changes)
        scene['_parent'].update(_x=-10, _y=-20)
        scene['viewArea'].update(width=1920, height=1080)
        self.call('__lcShowArea', scene)
        self.assertTrue(all(panel['_visible'] for panel in scene['helperObjects'].values()))
        self.assertTrue(all(actor['isActive'] for actor in scene['playerList'].values()))
        changes.clear()
        scene['__lcDisposed'] = True
        self.call('__lcShowArea', scene)
        self.assertFalse(changes)

    def test_focus_fast_path_follows_replacement_and_preserves_native_fallback(self):
        first, last = dict(id=0), dict(id=1)
        focus = dict(target=last)
        calls = []
        manager = dict(sf_arr=Arr([dict(target=first), focus]),
                       __lcFocusOrig=lambda obj: calls.append(obj) or 'native')
        self.assertIs(self.call('__lcFocus', manager, last), focus)
        self.assertFalse(calls)
        self.assertEqual(self.call('__lcFocus', manager, first), 'native')
        manager['sf_arr'].pop()
        self.assertEqual(self.call('__lcFocus', manager, last), 'native')
        manager['sf_arr'].clear()
        self.assertEqual(self.call('__lcFocus', manager, first), 'native')
        self.assertEqual(calls, [first, last, first])

    def test_depth_index_only_shortcuts_the_actual_last_object(self):
        rows = Arr([dict(i=i) for i in range(500)])
        fallback = []
        manager = dict(objectList=rows, __lcDepthIndexOrig=lambda obj: fallback.append(obj) or 42)
        last = rows[-1]
        self.assertEqual(self.call('__lcDepthIndex', manager, last), 499)
        self.assertEqual(fallback, [])
        rows.push(dict(i=500))
        self.assertEqual(self.call('__lcDepthIndex', manager, last), 42)
        rows.clear()
        self.assertEqual(self.call('__lcDepthIndex', manager, last), 42)
        self.assertEqual(fallback, [last, last])

    def test_depth_after_native_render_crossings_and_idle(self):
        for count in (2, 20, 30, 40, 50, 100):
            rows, players, swaps = Arr(), {}, []
            scene = dict(playerList=players, depthManager=dict(objectList=rows),
                         __lcSceneFrameOrig=lambda: None,
                         __lcPlaceOrig=lambda f, x, y: f.update(_x=x, _y=y))
            slots = {}
            def swap(f, d):
                old = f['d']
                other = slots[d]
                other['d'], f['d'] = old, d
                slots[old], slots[d] = other, f
                swaps.append(d)
            for i in range(count):
                d = 10 + 3*i
                f = slots[d] = players[i*997] = dict(id=i*997, d=d)
                f.update(getDepth=lambda f=f: f['d'], swapDepths=lambda d, f=f: swap(f, d))
                rows.append(dict(type='dynamic', sprite=f))
                self.call('__lcPlaceWalker', scene, f, 140, 180-i*50)
            for tick in range(10):
                if tick:
                    for j, f in enumerate(players.values()):
                        self.call('__lcPlaceWalker', scene, f, 140+j%2, ((j*tick)%7)*0.05)
                expected = sorted(rows, key=lambda r: r['sprite']['_y'])
                self.call('__lcSceneFrame', scene)
                for r, e, d in zip(rows, expected, sorted(slots)):
                    self.assertIs(r, e)
                    self.assertIs(r['sprite'], slots[d])
                swaps.clear()
                self.call('__lcSceneFrame', scene)
                self.assertFalse(swaps)
            a, b = rows[0]['sprite'], rows[-1]['sprite']
            swap(a, b['d'])
            scene['depthManager']['redrawSceneFlag'] = True
            self.call('__lcSceneFrame', scene)
            self.assertIs(slots[10], a)

    def test_loot_runs_separate_inverted_player_groups_at_both_ends(self):
        calls = []
        self.global_['__lcOrderRun'] = lambda rows, start, end: calls.append((start, end))
        players = {}
        rows = Arr()
        def bags(n):
            rows.extend(dict(type='dynamic', __lootRow=True) for _ in range(n))
        def pair():
            for y in (90, 30):
                ident = len(players)
                actor = dict(id=ident, _y=y, getDepth=lambda i=ident: i)
                players[ident] = actor
                rows.append(dict(type='dynamic', sprite=actor))
        bags(10)
        pair()
        bags(1040)
        pair()
        rows.append(dict(type='static'))
        pair()
        bags(3)
        pair()
        self.call('__lcActors', {}, rows, players)
        self.assertEqual(calls, [(10, 12), (1052, 1054), (1055, 1057), (1060, 1062)])

    def test_depth_preserves_scenery_bags_and_retired_players(self):
        for barrier in (dict(type='static'), dict(type='dynamic', sprite=dict(id=0)),
                        dict(type='dynamic', sprite=dict(bag=True))):
            a = dict(id=0, _y=190, getDepth=lambda: 10)
            b = dict(id=5, _y=120, getDepth=lambda: 12)
            rows = Arr([dict(type='dynamic', sprite=a), barrier, dict(type='dynamic', sprite=b)])
            self.call('__lcActors', {}, rows, {0:a, 5:b})
            self.assertIs(rows[1], barrier)
            self.assertIs(rows[0]['sprite'], a)

    def setUp(self):
        self.timers, self.cleared = {}, []
        self.next_timer = 0
        self.state, self.master, self.gamer = Publisher(), Publisher(), Publisher()
        self.attrs, self.equipment, self.chat = Publisher(), Publisher(), Publisher()
        self.gamer.update(attributes=self.attrs, equipment=self.equipment)
        self.master.update(gamer=self.gamer, chat=self.chat)
        self.shifter = dict(_ref=self.state)
        self.global_ = dict(untouched='chat, input and asset cache')
        self.keys, self.mouse = [], []
        self.env = dict(_global=self.global_, Math=dict(round=round), clearInterval=self.clear,
                        Key=dict(removeListener=self.keys.append), Mouse=dict(removeListener=self.mouse.append),
                        lol=dict(core=dict(SceneShifter=self.shifter),
                                 events=dict(PlayerEvent=dict(UPDATE_STATE='userUpdate', UPDATE_PARAMS='rp_info'))))
        self.functions = {}
        for name, args, body in patches(w.Asm, w.UNDEF)['globals']:
            fn = Function(args, body.assemble(), self.env)
            self.global_[name] = self.functions[name] = fn

    def test_respawn_consumes_only_private_rows_and_completes_partial_grid(self):
        def cell(n, x, y, rx, ry):
            return dict(num=n, gx=x, gy=y, rx=rx, ry=ry, emptyDepth=100 * n + 10,
                        zone=False, unreachable=False)
        self.env['Math']['sqrt'] = math.sqrt
        self.env['lol']['core']['location'] = dict(HexCell=cell)
        clock = [0]
        self.functions['__lcFillCells'].closure['getTimer'] = lambda: clock[0]
        source = dict(gridW=64, gridH=19)
        self.call('__lcCreateCells', source)
        scene = dict(currentLocation=dict(locationGrid=source))
        self.shifter['locationScreen'] = dict(displayLoc=scene)
        for live in source['CellsNum']:
            live.update(zone=True, unreachable=True, emptyDepth=-1)
        for slices in (1, 3):
            for _ in range(slices):
                self.call('__lcPrepareCells', None, source)
            rows = source['__lcFresh']['CellsGrid']
            self.assertEqual(len(rows), min(19, slices * 8))
            first = rows[0][0]
            target = dict(gridW=64, gridH=19)
            self.call('__lcCreateCells', target)
            self.assertIsNone(source['__lcFresh'])
            self.assertIs(first, target['CellsNum'][0])
            self.assertEqual(len(target['CellsNum']), 64 * 19)
            for n, obj in enumerate(target['CellsNum']):
                y, x = divmod(n, 64)
                self.assertIs(target['CellsGrid'][y][x], obj)
                self.assertIsNot(source['CellsNum'][n], obj)
                self.assertEqual(obj, cell(n, x, y, x + .5 * (y % 2), y * math.sqrt(3) / 2))
            self.call('__lcCreateCells', target)
            self.assertIsNot(first, target['CellsNum'][0])

    def test_respawn_rows_stop_at_deadline_and_reject_wrong_shapes(self):
        self.env['Math']['sqrt'] = math.sqrt
        self.env['lol']['core']['location'] = dict(HexCell=lambda *args: dict(args=args))
        self.functions['__lcFillCells'].closure['getTimer'] = iter(range(0, 100, 4)).__next__
        source = dict(gridW=8, gridH=12)
        scene = dict(currentLocation=dict(locationGrid=source))
        self.shifter['locationScreen'] = dict(displayLoc=scene)
        for w, h in ((4, 24), (8, 11)):
            self.call('__lcPrepareCells', None, source)
            rows = source['__lcFresh']['CellsGrid']
            self.assertEqual(len(rows), 1)
            target = dict(gridW=w, gridH=h)
            self.call('__lcCreateCells', target)
            self.assertIsNone(source['__lcFresh'])
            self.assertIsNot(rows[0], target['CellsGrid'][0])
            self.assertEqual(len(target['CellsNum']), w * h)
        for w, h in ((0, 1), (64, 129), (129, 1)):
            large = dict(gridW=w, gridH=h)
            self.call('__lcPrepareCells', None, large)
            self.assertNotIn('__lcFresh', large)

    def test_only_the_current_dead_scene_prepares_rows_and_kill_releases_them(self):
        self.env['Math']['sqrt'] = math.sqrt
        self.env['lol']['core']['location'] = dict(HexCell=lambda *args: dict(args=args))
        self.functions['__lcFillCells'].closure['getTimer'] = lambda: 0
        scene = self.scene()
        scene['__lcSceneFrameOrig'] = lambda: None
        grid = dict(gridW=64, gridH=16)
        scene['currentLocation']['locationGrid'] = grid
        self.master.update(currentState='loc', currentLocation=scene['currentLocation'])
        self.call('__lcSceneInit', scene)
        self.call('__lcSceneFrame', scene)
        self.assertNotIn('__lcFresh', grid)
        self.master.update(currentState='dead', currentLocation=Publisher())
        self.call('__lcSceneFrame', scene)
        self.assertNotIn('__lcFresh', grid)
        self.master['currentLocation'] = scene['currentLocation']
        self.call('__lcSceneFrame', scene)
        self.assertEqual(len(grid['__lcFresh']['CellsNum']), 512)
        self.call('__lcSceneKill', scene)
        self.assertIsNone(grid['__lcFresh'])
        self.call('__lcSceneFrame', scene)
        self.assertIsNone(grid['__lcFresh'])

    def test_cells_match_native_indices_and_are_fresh_after_respawn(self):
        def cell(n, x, y, rx, ry):
            return dict(args=(n, x, y, rx, ry), zone=False, unreachable=False)
        self.env['Math']['sqrt'] = math.sqrt
        self.env['lol']['core']['location'] = dict(HexCell=cell)
        for width, height in ((0, 0), (0, 3), (1, 1), (3, 5), (64, 8)):
            grid = dict(gridW=width, gridH=height)
            self.call('__lcCreateCells', grid)
            old = grid['CellsNum']
            for item in old:
                item.update(zone=True, unreachable=True)
            self.call('__lcCreateCells', grid)
            self.assertEqual(len(grid['CellsNum']), width * height)
            self.assertEqual(len(grid['CellsGrid']), height)
            for y, row in enumerate(grid['CellsGrid']):
                self.assertEqual(len(row), width)
                for x, item in enumerate(row):
                    n = y * width + x
                    self.assertIs(grid['CellsNum'][n], item)
                    self.assertIsNot(old[n], item)
                    self.assertEqual(item, cell(n, x, y, x + .5 * (y % 2), y * 0.8660254037844386))

    def test_map_points_are_private_and_keyed_by_full_data_and_stride(self):
        calls = []
        def decode(text, dx, dy, stride):
            calls.append((text, dx, dy, stride))
            return Arr([dict(x=12, y=15, x16='c', y16='f')])
        parser = dict(__lcHexOrig=decode)
        def read(text, stride=None):
            return self.call('__lcHexCoord', parser, text, None, None, stride)
        key = '0102' * 80
        for stride in (None, 5):
            first = read(key, stride)
            first[0]['x'] = 999
            first.append(None)
        for stride in (None, 5):
            self.assertEqual(read(key, stride), [dict(x=12, y=15, x16='c', y16='f')])
        self.assertEqual(len(calls), 2)
        read(key[:-1] + '3')
        read(key, 5)
        read(key)
        self.assertEqual([c[0] for c in calls[2:]], [key[:-1] + '3', key])
        for args in [(key, 1, 0, None), (key, 0, -1, 5), (key, None, None, 6),
                     ('0102', None, None, None), ('abcd' * 8193, None, None, 5),
                     (None, None, None, None)]:
            before = len(calls)
            for _ in range(2):
                self.call('__lcHexCoord', parser, *args)
            self.assertEqual(calls[before:], [args, args])
        read(key)
        self.assertEqual(len(calls), before + 2)

    def test_sort_grid_uses_first_front_hit_and_native_numeric_order(self):
        self.functions['__lcSortGrid'].closure['Array'] = dict(NUMERIC=16)
        a = dict(front=[dict(x=1, y=12), dict(x=1, y=1)])
        b = dict(front=[dict(x=0, y=9), dict(x=1, y=3)])
        c = dict(front=[], currentFrontDepth=7)
        columns = [Arr(), Arr([a, b, c])]
        self.call('__lcSortGrid', dict(gridArr=columns))
        self.assertEqual(columns[1], [b, c, a])
        self.assertEqual([o['currentFrontDepth'] for o in columns[1]], [3, 7, 12])

    def test_static_backdrop_paints_private_pixels_before_attaching(self):
        grid = dict(gridW=64, gridH=128, zone_arr=Arr([dict(num=7)]))
        self.master['currentLocation'] = dict(locationGrid=grid)
        self.env['lol']['core'].update(Master=dict(getInstance=lambda: self.master),
                                       location=dict(LocationGrid=dict(cellW=40, cellH=15)))
        source = dict(status='loaded', cont_mc=dict(_totalframes=1))
        self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(city=source))))
        info = dict(locID=128, libraryID='city', back=dict(id='city.jpg', resType='lib', fx=''),
                    bgDecorations=Arr())
        events = []
        def allocate(w, h, transparent, color):
            events.append(('allocate', w, h, transparent, color))
            def copy(src, rect, dest):
                self.assertIs(src, fresh)
                self.assertIs(rect, fresh['rectangle'])
                events.append(dest)
            return dict(width=w, height=h, copyPixels=copy)
        self.functions['__lcBackdrop'].closure['flash'] = dict(
            display=dict(BitmapData=allocate), geom=dict(Point=lambda x, y: (x, y)))
        def load(link):
            events.append(link)
            return fresh
        source['__lcFromLibOrig'] = load
        def draw(data):
            self.assertIs(data, info)
            events.append(('zones', view['backgroundBM']))
        def attach(image, depth):
            self.assertIs(view['backgroundBM'], image)
            events.append(('attach', depth))
        for w, h, tiles in (
            (2560, 1920, []), (2568, 1920, [(0, 0)]),
            (1300, 1000, [(0, 0), (0, 1000), (1300, 0), (1300, 1000)]),
        ):
            events.clear()
            fresh = dict(width=w, height=h, rectangle=object(), dispose=lambda: events.append('dispose'))
            view = dict(drawZones=draw, attachBitmap=attach)
            self.call('__lcBackdrop', view, info)
            image = view['backgroundBM']
            self.assertIs(self.global_['__lcBackdropCache']['image'], image)
            expected = ['city.jpg']
            if tiles:
                self.assertIsNot(image, fresh)
                expected += [('allocate', 2560, 1920, True, 0), *tiles, 'dispose']
            else:
                self.assertIs(image, fresh)
            self.assertEqual(events, expected + [('zones', image), ('attach', 1)])
            self.global_['__lcBackdropCache']['retired'] = True
            events.clear()
            self.call('__lcBackdrop', view, info)
            self.assertEqual(events, [('attach', 1)])
            self.assertIs(view['backgroundBM'], image)
        fresh = None
        events.clear()
        view = dict(drawZones=draw, __lcBackdropOrig=lambda _: events.append('native'))
        self.call('__lcBackdrop', view, info)
        self.assertEqual(events, ['city.jpg', 'native'])
        self.assertIsNone(self.global_['__lcBackdropCache'])

    def test_static_backdrop_reuses_only_pixels_and_invalidates_changed_inputs(self):
        zones = Arr([dict(num=7), dict(num=50)])
        grid = dict(gridW=64, gridH=128, zone_arr=zones)
        self.master['currentLocation'] = dict(locationGrid=grid)
        self.env['lol']['core'].update(Master=dict(getInstance=lambda: self.master),
                                        location=dict(LocationGrid=dict(cellW=40, cellH=15)))
        source = dict(status='loaded', cont_mc=dict(_totalframes=1))
        self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(city=source))))
        info = dict(locID=128, libraryID='city', back=dict(id='city.jpg', resType='lib', fx=''),
                    bgDecorations=Arr())
        draws, hits, disposed = [], [], []
        def render():
            def native(data):
                draws.append(data)
                view['backgroundBM'] = dict(width=grid['gridW']*40, height=grid['gridH']*15,
                                            dispose=lambda: disposed.append(True))
            view = dict(__lcBackdropOrig=native, attachBitmap=lambda b, d: hits.append((b, d)))
            self.call('__lcBackdrop', view, info)
            image = view['backgroundBM']
            scene = self.scene()
            scene['bg_mc'] = view
            self.call('__lcSceneInit', scene)
            self.call('__lcSceneKill', scene)
            self.assertIsNone(view['backgroundBM'])
            return image
        image = render()
        grid['zone_arr'] = Arr([dict(num=7, busy=True), dict(num=50)])
        self.assertIs(render(), image)
        self.assertEqual(hits, [(image, 1)])
        self.assertEqual(len(draws), 1)
        self.assertFalse(disposed)
        self.assertTrue(grid['zone_arr'][0]['busy'])
        for target, key, value in (
            (grid['zone_arr'][0], 'num', 9), (grid, 'gridH', 127),
            (info, 'locID', 129), (info['back'], 'id', 'other.jpg'),
            (source, 'cont_mc', dict(_totalframes=1))
        ):
            target[key] = value
            fresh = render()
            self.assertIsNot(fresh, image)
            self.assertIs(render(), fresh)
            image = fresh
        image['width'] = -1
        self.assertIsNot(render(), image)
        for target, key, value in (
            (info['back'], 'fx', 'water'), (info['back'], 'resType', 'ext'),
            (info['back'], 'id', 'other.png'), (info, 'bgDecorations', Arr([1])),
            (source, 'status', 'loading'), (source['cont_mc'], '_totalframes', 2),
            (grid, 'gridH', 256)
        ):
            previous = target[key]
            target[key] = value
            self.assertIsNot(render(), render())
            self.assertIsNone(self.global_.get('__lcBackdropCache'))
            target[key] = previous
            render()
        self.call('__lcDropBackdrop')
        self.call('__lcDropBackdrop')
        self.assertEqual(len(disposed), len(draws))

    def test_event_formatter_keeps_dynamic_values_and_adjacent_fields(self):
        calls = []
        def get_prop(key, data):
            calls.append(key)
            return data[key]
        events = dict(getProp=get_prop, __lcFormatOrig=lambda template, data: 'fallback')
        self.env['lol']['services'] = dict(GameEvents=events)
        data = dict(nickname='A&B', health_damage='7', stamina_damage='')
        template = '&nickname&: &health_damage&&stamina_damage&'
        def render(text):
            return self.call('__lcFormatEvent', events, text, data)
        self.assertEqual(render(template), 'A&B: 7')
        data.update(nickname='Другой', health_damage='', stamina_damage='3')
        self.assertEqual(render(template), 'Другой: 3')
        self.assertEqual(calls, ['nickname', 'health_damage', 'stamina_damage'] * 2)
        self.assertEqual(render('Бой завершён'), 'Бой завершён')
        self.assertEqual(render('&nickname'), 'fallback')
        self.assertEqual(render(None), 'fallback')

    def test_health_update_is_forwarded_once_per_xml_event(self):
        channel, calls = dict(active=True), []
        player = dict(XMC=channel, __lcUserUpdateOrig=lambda e: calls.append(e['param']['hcur']))
        def update(event):
            self.call('__lcUserUpdate', player, event)
        values = [120, 74, 74, 107, 0, 120]
        for health in values:
            event = dict(type='usrUp', target=channel, param=dict(hcur=health, scur=20))
            update(event)
            update(event)
            self.assertIsNone(event.get('__lcUpdatedEntity'))
        self.assertEqual(calls, values)
        # Direct updates and notifications on a different connection remain native.
        for event in (dict(param=dict(hcur=16)), dict(type='usrUp', target={}, param=dict(hcur=27))):
            update(event)
            update(event)
        self.assertEqual(calls[-4:], [16, 16, 27, 27])

    def test_health_update_does_not_hide_failures_or_skip_a_replacement_player(self):
        channel, calls = dict(active=True), []
        event = dict(type='usrUp', target=channel, param=dict(hcur=30))
        def fail(e):
            raise RuntimeError('interrupted')
        player = dict(XMC=channel, __lcUserUpdateOrig=fail)
        with self.assertRaises(RuntimeError):
            self.call('__lcUserUpdate', player, event)
        self.assertIsNone(event.get('__lcUpdatedEntity'))
        player['__lcUserUpdateOrig'] = lambda e: calls.append('first')
        other = dict(XMC=channel, __lcUserUpdateOrig=lambda e: calls.append('second'))
        self.call('__lcUserUpdate', player, event)
        self.call('__lcUserUpdate', other, event)
        self.assertEqual(calls, ['first', 'second'])

    def chat_list(self):
        rows, calls, items = [], [], []

        def layout(name):
            calls.append((name, tuple(rows)))

        def append(name, style):
            rows.append(name)
            self.call_list_method(users, 'align')
            self.call_list_method(users, 'chekSize')
            if name == 'fail':
                raise ValueError('failed append')
            item = dict(name=name, style=style)
            items.append(item)
            return item

        proto = dict(addItem=append, align=lambda: layout('align'), chekSize=lambda: layout('size'),
                     checkItem=lambda item, style: item.update(visible=True))
        users = dict(proto, items_arr=items, listItemLink='chatItem', doLater=lambda: None)
        self.env['lol']['gpui'] = dict(GPUIObject=dict(prototype=dict(doLater=users['doLater'])),
                                      controls=dict(GPUIList=dict(prototype=proto)))
        self.shifter['chat'] = dict(userList=users, __lcChatInitUsersOrig=lambda: None)
        self.call('__lcChatInitUsers', self.shifter['chat'])
        self.functions['__lcDrain'].closure['getTimer'] = lambda: 0

        def join(name, extra=''):
            def execute():
                item = users['addItem'].invoke(users, [name, True])
                self.assertIs(item, items[-1])
                self.assertEqual((item['name'], item['style']), (name, True))
            return dict(messID='lch', _source=f'lch;newUser={name};{extra}', execute=execute)

        return users, rows, calls, join

    @staticmethod
    def call_list_method(users, name):
        method = users[name]
        return method.invoke(users, []) if isinstance(method, Function) else method()

    def test_room_snapshot_keeps_all_rows_and_finishes_layout_before_ack_and_leave(self):
        users, rows, calls, join = self.chat_list()
        status = dict(messID='usrUp', execute=lambda: calls.append('status'))
        ack = dict(messID='cmdAck', execute=lambda: calls.append('ack'))
        leave = dict(messID='lch', _source='lch;lostUser=a;', execute=lambda: calls.append('leave'))
        queue = Arr([join('a'), status, join('b'), ack, join('c'), leave, join('d')])
        self.call('__lcDrain', dict(sequence=queue, currentTime=0))
        self.assertEqual(rows, list('abcd'))
        self.assertEqual(calls, ['status', ('align', ('a', 'b')), ('size', ('a', 'b')), 'ack',
                                 ('align', tuple('abc')), ('size', tuple('abc')), 'leave',
                                 ('align', tuple('abcd')), ('size', tuple('abcd'))])
        self.assertFalse(queue)

    def test_room_layout_flushes_at_budget_and_restores_native_methods_on_failure(self):
        users, rows, calls, join = self.chat_list()
        align, check = users['align'], users['chekSize']
        self.functions['__lcDrain'].closure['getTimer'] = lambda: 40
        owner = dict(sequence=Arr([join('a'), join('fail'), join('b')]), currentTime=0)
        self.call('__lcDrain', owner)
        self.assertEqual(calls, [('align', ('a',)), ('size', ('a',))])
        with self.assertRaises(ValueError):
            self.call('__lcDrain', owner)
        self.assertIs(users['align'], align)
        self.assertIs(users['chekSize'], check)
        self.assertEqual(calls[-2:], [('align', ('a', 'fail')), ('size', ('a', 'fail'))])
        self.call('__lcDrain', owner)
        self.assertEqual(rows, ['a', 'fail', 'b'])
        self.assertEqual(len(calls), 6)

    def test_room_layout_leaves_custom_methods_and_mixed_packets_immediate(self):
        users, rows, calls, join = self.chat_list()
        users['align'] = lambda: calls.append('custom')
        owner = dict(sequence=Arr([join('a'), join('b')]), currentTime=0)
        self.call('__lcDrain', owner)
        self.assertEqual(calls, ['custom', ('size', ('a',)), 'custom', ('size', ('a', 'b'))])
        users, rows, calls, join = self.chat_list()
        owner['sequence'] = Arr([join('a', 'dead=0;'), join('b', 'lostUser=x;')])
        self.call('__lcDrain', owner)
        self.assertEqual(calls, [('align', ('a',)), ('size', ('a',)),
                                 ('align', ('a', 'b')), ('size', ('a', 'b'))])

    def test_room_layout_updates_final_row_after_load_but_ignores_retired_lists(self):
        for retired in (False, True):
            users, _, calls, join = self.chat_list()
            self.call('__lcDrain', dict(sequence=Arr([join('a'), join('b')]), currentTime=0))
            first, last = users['items_arr']
            calls.clear()
            users['checkItem'].invoke(users, [first, True])
            self.assertTrue(first['visible'])
            self.assertFalse(calls)
            if retired:
                self.shifter['chat']['userList'] = None
            users['checkItem'].invoke(users, [last, True])
            self.assertTrue(last['visible'])
            self.assertEqual(calls, [] if retired else [('align', ('a', 'b')), ('size', ('a', 'b'))])

    def local_action(self, kind='transferAck'):
        queue, seen = Arr(), []
        timer = [0]
        self.functions['__lcDrain'].closure['getTimer'] = lambda: timer[0]
        dispatcher = dict(sequence=queue, currentTime=0, __lcEnqueueOrig=queue.append)
        target = {kind: object()}
        self.master.update(currentState='loc', currentLocation=target if kind == 'moveCmdAck' else {})
        self.gamer['equipment' if kind == 'transferAck' else 'itemActivator'] = target
        entry = dict(handler=target, handlerFunc=target[kind])
        self.env['lol']['core']['Master'] = dict(sInstance=self.master)
        self.env['lol']['server'] = dict(XMLCCallStack=dict(callList=dict(cmdAck=dict(commandList=Arr([entry])))))
        def add(kind, cost=0, action=None):
            def execute():
                seen.append(kind)
                timer[0] += cost
                if action:
                    action()
            command = dict(messID=kind, execute=execute)
            self.call('__lcEnqueue', dispatcher, command)
        return dispatcher, entry, seen, add

    def test_combat_reply_advances_fifo_once_without_reentering_or_passing_reply(self):
        for kind in ('transferAck', 'useAck', 'moveCmdAck'):
            dispatcher, entry, seen, add = self.local_action(kind)
            add('faAim')
            add('faShot', action=lambda: add('cmdAck'))
            add('faHit')
            add('c_ap')
            add('usrUp')
            add('cmdAck')
            self.assertEqual(seen, ['faAim', 'faShot', 'faHit', 'c_ap', 'usrUp', 'cmdAck'])
            add('cmdAck')
            self.assertEqual(len(dispatcher['sequence']), 2)
            self.call('__lcDrain', dispatcher)
            self.assertEqual(seen[-3:], ['cmdAck'] * 3)
            add('cmdAck')
            self.assertEqual(len(seen), 9)

    def test_combat_reply_respects_budget_and_keeps_each_update(self):
        dispatcher, entry, seen, add = self.local_action()
        for _ in range(16):
            add('usrUp', 1)
        add('cmdAck', 1)
        for _ in range(38):
            add('usrUp', 1)
        self.assertEqual(len(seen), 8)
        dispatcher['currentTime'] = 8
        self.call('__lcDrain', dispatcher)
        self.assertEqual(len(seen), 40)
        dispatcher['currentTime'] = 40
        self.call('__lcDrain', dispatcher)
        self.assertEqual(seen, ['usrUp'] * 16 + ['cmdAck'] + ['usrUp'] * 38)

    def test_long_combat_burst_keeps_normal_frame_processing(self):
        dispatcher, entry, seen, add = self.local_action()
        for _ in range(180):
            add('usrUp')
        add('cmdAck')
        self.assertFalse(seen)
        self.call('__lcDrain', dispatcher)
        self.assertEqual(seen, ['usrUp'] * 180 + ['cmdAck'])

    def test_combat_reply_does_not_skip_other_replies_or_world_changes(self):
        for barrier in ('lch', 'lenter', 'ss_loot', 'ss_obj_move', 'breakMv', 'cmdAck'):
            dispatcher, entry, seen, add = self.local_action()
            callback = entry['handlerFunc']
            entry['handlerFunc'] = object()
            add(barrier)
            entry['handlerFunc'] = callback
            add('cmdAck')
            self.assertEqual(seen, [])
            self.call('__lcDrain', dispatcher)
            self.assertEqual(seen, [barrier, 'cmdAck'])

    def test_foreign_transfer_dead_character_and_failed_dispatch_stay_safe(self):
        dispatcher, entry, seen, add = self.local_action()
        self.gamer['equipment'] = dict(other=True)
        add('cmdAck')
        self.assertFalse(seen)
        dispatcher, entry, seen, add = self.local_action()
        self.master['currentState'] = 'dead'
        add('cmdAck')
        self.assertFalse(seen)
        dispatcher, entry, seen, add = self.local_action()
        def fail():
            raise ValueError('failed shot')
        add('faShot', action=fail)
        with self.assertRaises(ValueError):
            add('cmdAck')
        self.call('__lcDrain', dispatcher)
        self.assertEqual(seen, ['faShot', 'cmdAck'])
        self.assertFalse(self.global_.get('__lcDispatch'))

    def test_death_position_follows_fifo_before_params_are_parsed(self):
        queue, seen = Arr(), []
        owner = dict(sequence=queue, currentTime=0, __lcEnqueueOrig=queue.append)
        self.functions['__lcDrain'].closure['getTimer'] = lambda: 40
        for wire, expected in [('lch;dead=10;', None), ('lch;newUser=1;', None),
                               ('lch;dead=0;', 3), ('cmdAck;res=0;', 3)]:
            cmd = dict(messID=wire.split(';')[0], _source=wire, params={},
                       execute=lambda wire=wire: seen.append(wire))
            self.call('__lcEnqueue', owner, cmd)
            self.assertEqual(owner.get('__lcDeathAt'), expected)
        for expected in [2, 1, None, None]:
            self.call('__lcDrain', owner)
            self.assertEqual(owner.get('__lcDeathAt'), expected)
        self.assertEqual(seen, ['lch;dead=10;', 'lch;newUser=1;', 'lch;dead=0;', 'cmdAck;res=0;'])

    def test_death_marker_clears_on_failed_dispatch(self):
        def fail():
            raise ValueError('failed command')
        queue = Arr()
        owner = dict(sequence=queue, currentTime=0, __lcEnqueueOrig=queue.append)
        self.call('__lcEnqueue', owner, dict(messID='lch', _source='lch;dead=0;', execute=fail))
        with self.assertRaises(ValueError):
            self.call('__lcDrain', owner)
        self.assertFalse(owner.get('__lcDeathAt'))
        self.assertFalse(queue)

    def test_retiring_chat_roster_removes_each_row_and_layouts_even_on_error(self):
        calls = []
        items = Arr(range(35))
        def quick(index):
            calls.append(items.pop(index))
        def remove(index):
            quick(index)
            calls.append('immediate')
        proto = dict(quickRemoveItem=quick, removeItem=remove,
                     chekSize=lambda: calls.append('size'), align=lambda: calls.append('align'))
        self.env['lol']['gpui'] = dict(controls=dict(GPUIList=dict(prototype=proto)))
        users = dict(proto, items_arr=items, listItemLink='chatItem')
        master = dict(lloaded=True, lgetted=True)
        loc = dict(master=master)
        self.shifter['chat'] = dict(location=loc, userList=users)
        master['currentLocation'] = loc

        def leave():
            while items:
                users['removeItem'](0)
            return 9
        loc['__lcWorldKillOrig'] = leave
        self.assertEqual(self.call('__lcWorldKill', loc), 9)
        self.assertEqual(calls, list(range(35)) + ['size', 'align'])
        self.assertIs(users['removeItem'], remove)

        def fail():
            users['removeItem'](0)
            raise ValueError('interrupted')
        items.extend([55, 56, 57])
        loc['__lcWorldKillOrig'] = fail
        with self.assertRaises(ValueError):
            self.call('__lcWorldKill', loc)
        self.assertIs(users['removeItem'], remove)
        self.assertEqual(calls[-3:], [55, 'size', 'align'])
        self.assertEqual(items, [56, 57])

        for key, custom in [('listItemLink', 'party'), ('quickRemoveItem', self.fail),
                            ('align', self.fail), ('chekSize', self.fail)]:
            items[:] = [1, 2]
            users[key], old = custom, users[key]
            loc['__lcWorldKillOrig'] = leave
            self.call('__lcWorldKill', loc)
            self.assertEqual(calls[-4:], [1, 'immediate', 2, 'immediate'])
            users[key] = old

    def test_dense_redraw_uses_live_depths_and_preserves_non_loot_calls(self):
        import random
        rng = random.Random(919)
        for size in (159, 160, 1040):
            for start in (0, 3, size // 2, size):
                first = max(0, start - 2)
                order = list(range(size))
                shuffled = order[first:]
                rng.shuffle(shuffled)
                order[first:] = shuffled
                depths = {tag: index + 10 for index, tag in enumerate(order)}
                depths[order[-1]] = size + 27  # a hole after a removal
                at = {depth: tag for tag, depth in depths.items()}
                calls = []
                def swap(tag, depth):
                    calls.append(tag)
                    old = depths[tag]
                    self.assertTrue(depth != old or tag % 3 == 0)
                    other = at.get(depth)
                    del at[old]
                    if other is not None:
                        at[old], depths[other] = other, old
                    at[depth], depths[tag] = tag, depth
                rows = Arr()
                for tag in range(size):
                    clip = dict(getDepth=lambda t=tag: depths[t],
                                swapDepths=lambda depth, t=tag: swap(t, depth))
                    rows.append(dict(sprite=clip, _sprite=clip, __lootRow=tag % 3 != 0))
                manager = dict(objectList=rows, reservedDepthsNum=10, fromDepth=start,
                               __lcRedrawOrig=lambda: calls.append('native'))
                self.call('__lcRedraw', manager)
                if size < 160:
                    self.assertEqual(calls, ['native'])
                    continue
                self.assertEqual(manager['fromDepth'], size)
                self.assertEqual([depths[i] for i in range(size)], list(range(10, size + 10)))
                self.assertEqual([i for i in calls if i % 3 == 0],
                                 [i for i in range(first, size) if i % 3 == 0])

    def test_bulk_retirement_only_during_immediate_replacement(self):
        calls = []
        master = dict(lloaded=False, lgetted=True)
        loc = dict(master=master)
        master['currentLocation'] = loc
        scene = dict(currentLocation=loc, __lcRemoveCharacterOrig=calls.append)
        def remove():
            self.call('__lcRemoveCharacter', scene, 7)
        loc['__lcWorldKillOrig'] = remove
        self.call('__lcWorldKill', loc)
        self.assertEqual(calls, [7])
        master['lloaded'] = True
        self.call('__lcWorldKill', loc)
        self.assertEqual(calls, [7])
        remove()
        self.assertEqual(calls, [7, 7])
        def fail():
            raise ValueError('failed transition')
        loc['__lcWorldKillOrig'] = fail
        with self.assertRaises(ValueError):
            self.call('__lcWorldKill', loc)
        self.assertFalse(loc['__lcReplacing'])

    def test_death_enqueued_during_failed_dispatch_keeps_its_fifo_position(self):
        queue, seen = Arr(), []
        owner = dict(sequence=queue, currentTime=0, __lcEnqueueOrig=queue.append)
        self.functions['__lcDrain'].closure['getTimer'] = lambda: 40

        def receive_then_fail():
            self.call('__lcEnqueue', owner, dict(messID='lch', _source='lch;dead=0;',
                                                  execute=lambda: seen.append('death')))
            raise ValueError('failed command')

        queue.extend([dict(execute=receive_then_fail), dict(execute=lambda: seen.append('ack'))])
        with self.assertRaises(ValueError):
            self.call('__lcDrain', owner)
        self.assertEqual(owner['__lcDeathAt'], 2)
        self.call('__lcDrain', owner)
        self.assertEqual(seen, ['ack'])
        self.assertEqual(owner['__lcDeathAt'], 1)
        self.call('__lcDrain', owner)
        self.assertEqual(seen, ['ack', 'death'])
        self.assertFalse(owner.get('__lcDeathAt'))
        self.assertFalse(queue)

    def test_chat_roster_releases_only_departed_player_callback(self):
        self.env['lol']['events']['PlayerEvent']['UPDATE_INFO'] = 'uiUpd'
        player = Publisher()
        other = Publisher()
        items = Arr([dict(data=other)])
        chat = dict(userList=dict(getList=lambda: items), userInfoUpdate=lambda: None)
        party = lambda: None
        panel = dict(id=45)
        def remove(event):
            self.assertIs(event['player'], player)
            items.pop()
            return 7
        chat['__lcChatRemoveOrig'] = remove
        player.addEventListener('uiUpd', chat, party)
        player.addEventListener('uiUpd', panel, chat['userInfoUpdate'])
        other.addEventListener('uiUpd', chat, chat['userInfoUpdate'])
        for _ in range(50):
            items.append(dict(data=player))
            player.addEventListener('uiUpd', chat, chat['userInfoUpdate'])
            self.assertEqual(self.call('__lcChatRemove', chat, dict(player=player)), 7)
            self.assertEqual(player.listeners, [('uiUpd', chat, party),
                                                ('uiUpd', panel, chat['userInfoUpdate'])])
            self.assertEqual(len(other.listeners), 1)

    def test_chat_roster_preserves_reentry_during_removal(self):
        self.env['lol']['events']['PlayerEvent']['UPDATE_INFO'] = 'uiUpd'
        player = Publisher()
        items = Arr()
        chat = dict(userList=dict(getList=lambda: items), userInfoUpdate=lambda: None)
        def reenter(event):
            items.append(dict(data=player))
            player.addEventListener('uiUpd', chat, chat['userInfoUpdate'])
        chat['__lcChatRemoveOrig'] = reenter
        self.call('__lcChatRemove', chat, dict(player=player))
        self.assertEqual(player.listeners, [('uiUpd', chat, chat['userInfoUpdate'])])

    def test_local_chat_burst_paints_latest_once_per_dispatch_slice(self):
        seen, paints = [], []
        panel = dict(__lcShowChannelOrig=lambda e: paints.append(e['index']))
        def deliver(index):
            seen.append(index)
            self.call('__lcShowChannel', panel, dict(group=0, index=index))
        queue = Arr([dict(execute=lambda i=i: deliver(i)) for i in range(300)])
        owner = dict(sequence=queue, currentTime=0)
        self.functions['__lcDrain'].closure['getTimer'] = lambda: len(seen) // 5
        self.call('__lcDrain', owner)
        self.assertEqual(paints, [199])
        owner['currentTime'] = 40
        self.call('__lcDrain', owner)
        self.assertEqual(seen, list(range(300)))
        self.assertEqual(paints, [199, 299])
        self.assertFalse(self.global_.get('__lcDispatch'))

    def test_chat_switch_and_exception_flush_without_leaking_into_next_frame(self):
        paints = []
        panel = dict(__lcShowChannelOrig=lambda e: paints.append(e['group']))
        def deliver(group):
            self.call('__lcShowChannel', panel, dict(group=group))
        def fail():
            deliver(0)
            deliver(-1)
            self.assertEqual(paints, [0, -1])
            deliver(0)
            raise RuntimeError('interrupted')
        queue = Arr([dict(execute=fail), dict(execute=lambda: deliver(1))])
        with self.assertRaises(RuntimeError):
            self.call('__lcDrain', dict(sequence=queue, currentTime=0))
        self.assertEqual(paints, [0, -1, 0])
        self.assertEqual(len(queue), 1)
        self.assertFalse(self.global_.get('__lcDispatch'))
        deliver(0)
        self.assertEqual(paints[-2:], [0, 0])

    def snapshot_labels(self, packets, existing=None, budget=0):
        self.env['lol']['core']['player'] = dict(Gamer=dict(ID=0))
        seen, labels = [], []
        scene = dict(helperObjects=existing or {}, __lcAddNickOrig=lambda *args: labels.append(args))
        queue = Arr()
        def execute(wire):
            seen.append(wire)
            if wire.startswith('lch;newUser='):
                pid = int(wire.split(';')[1].split('=')[1])
                self.call('__lcAddNick', scene, pid, 17)
        for wire in packets:
            queue.append(dict(messID=wire.split(';')[0], _source=wire,
                              execute=lambda s=wire: execute(s)))
        self.functions['__lcDrain'].closure['getTimer'] = lambda: len(seen) * budget
        while queue:
            self.call('__lcDrain', dict(sequence=queue, currentTime=len(seen) * budget))
        self.assertEqual(seen, packets)
        self.assertIsNone(self.global_.get('__lcDispatch'))
        return labels

    def test_only_confirmed_snapshot_deaths_skip_transient_nameplates(self):
        packets = ['lch;newUser=11;pos=17;rtype=-1;', 'usrUp;id=11;hcur=0;hmax=380;',
                   'lch;newUser=12;pos=19;rtype=-1;', 'usrUp;id=12;hcur=380;',
                   'lch;newUser=13;pos=20;rtype=-1;', 'usrUp;id=13;hcur=0;',
                   'medCooldown', 'e_list', 'lch;dead=13;', 'lch;dead=11;', 'ss_loot',
                   'lch;newUser=11;pos=17;rtype=-1;', 'usrUp;id=11;hcur=380;', 'cmdAck']
        for budget in (0, 15, 40):
            self.assertEqual(self.snapshot_labels(packets, budget=budget), [(12, 17), (11, 17)])

    def test_uncertain_or_live_joins_keep_native_nameplates(self):
        join, hp, death = 'lch;newUser=11;pos=17;rtype=-1;', 'usrUp;id=11;hcur=0;', 'lch;dead=11;'
        tail = ['medCooldown', 'e_list', death]
        for packets in ([join], [join, hp], [join, hp, death], [join, hp] + tail[:2],
                        [join, hp, 'medCooldown', 'e_list', 'lch;dead=111;'],
                        [join, hp.replace('11', '111')] + tail,
                        [join, hp.replace('0;', '1;')] + tail,
                        [join.replace('rtype=-1', 'rtype=0'), hp] + tail):
            with self.subTest(packets=packets):
                self.assertEqual(self.snapshot_labels(packets), [(11, 17)])
        for barrier in ('lch;lostUser=11;', 'lenter', 'cmdAck', 'userMove', 'faAim'):
            self.assertEqual(self.snapshot_labels([join, hp, barrier] + tail), [(11, 17)])
        self.assertEqual(self.snapshot_labels([join, hp] + tail, {11: object()}), [(11, 17)])
        self.assertEqual(self.snapshot_labels([s.replace('11', '0') for s in [join, hp] + tail]), [(0, 17)])

    def test_command_burst_keeps_fifo_budget_and_appends(self):
        seen = []
        queue = Arr()
        def run(i):
            seen.append(i)
            if i == 5:
                queue.append(dict(execute=lambda: run(6000)))
        queue.extend(dict(execute=lambda i=i: run(i)) for i in range(6000))
        owner = dict(sequence=queue, currentTime=0)
        self.functions['__lcDrain'].closure['getTimer'] = lambda: len(seen) // 10
        self.call('__lcDrain', owner)
        self.assertEqual(len(seen), 400)
        while queue:
            owner['currentTime'] = len(seen) // 10
            before = len(queue)
            self.call('__lcDrain', owner)
            self.assertLess(len(queue), before)
        self.assertEqual(seen, list(range(6001)))

    def test_command_failure_consumes_only_attempted_prefix(self):
        def fail():
            raise ValueError('failed command')
        last = dict(execute=lambda: None)
        queue = Arr([dict(execute=fail), last])
        with self.assertRaises(ValueError):
            self.call('__lcDrain', dict(sequence=queue, currentTime=0))
        self.assertEqual(queue, [last])

    def timer(self, owner):
        value = self.next_timer
        self.next_timer += 1
        self.timers[value] = owner
        return value

    def clear(self, handle):
        self.cleared.append(handle)
        self.timers.pop(handle, None)

    def call(self, name, owner=None, *args):
        return self.functions[name].invoke(owner, args)

    def scene(self):
        scene = dict(master=self.master, currentLocation=Publisher(), native_kills=0, updates=0)
        def update():
            scene['updates'] += 1
        for name in ('sceneEnabled', 'userStateUpdate', 'gamerUpdate', 'chatRefreshed',
                     'changePrimary', 'addPlayer', 'removePlayer', 'position', 'finishPart',
                     'finishMove', 'aim', 'fireAck', 'dead', 'enemy', 'addBag', 'removeBag'):
            scene[name] = update
        self.state.addEventListener('sceneEnabled', scene)
        def init():
            scene['areaInterval'] = self.timer(scene)
            self.master.addEventListener('userUpdate', scene, scene['userStateUpdate'])
            self.gamer.addEventListener('userUpdate', scene, scene['gamerUpdate'])
            self.attrs.addEventListener('rp_info', scene, scene['gamerUpdate'])
            self.equipment.addEventListener('changePrimary', scene)
            self.chat.addEventListener('refresh', scene, scene['chatRefreshed'])
            for event in ('addPlayer', 'removePlayer', 'position', 'finishPart', 'finishMove',
                          'aim', 'fireAck', 'dead', 'enemy', 'addBag', 'removeBag'):
                scene['currentLocation'].addEventListener(event, scene)
        def kill():
            # Original DisplayLocScene.kill removes chat, but not the interval
            # or subscriptions above. Manager disposal has no fixture effect.
            self.chat.removeEventListener('refresh', scene, scene['chatRefreshed'])
            scene['native_kills'] += 1
        scene.update(__lcSceneInitOrig=init, __lcSceneKillOrig=kill)
        return scene

    def buses(self):
        return (self.state, self.master, self.gamer, self.attrs, self.equipment, self.chat)

    def running_scene(self):
        walker = dict(id=0, __walkActive=True, x=10.2, y=5, moveTime=40, finishTime=200,
                      startTime=1000, path=Arr([dict(rx=11, ry=5), dict(rx=12, ry=5)]))
        figure = dict(behavior='run', currentFrameNumber=7, isActive=True)
        self.gamer['walker'] = walker
        scene = self.scene()
        self.master['currentLocation'] = scene['currentLocation']
        self.call('__lcSceneInit', scene)
        frames, points = [], []
        scene.update(playerList={0: figure}, __lcSceneFrameOrig=lambda: frames.append(True),
                     placeWalker=lambda who, x, y: points.append((who, x, y)))
        clock = [1060]
        self.functions['__lcProject'].closure['getTimer'] = lambda: clock[0]
        return scene, walker, figure, clock, frames, points

    def test_running_frame_only_places_owner_without_changing_walk_or_animation(self):
        from copy import deepcopy
        scene, walker, figure, clock, frames, points = self.running_scene()
        original = deepcopy((walker, figure))
        for tick in (1040, 1060, 1080, 1200, 1500):
            clock[0] = tick
            self.call('__lcSceneFrame', scene)
        self.assertEqual(len(frames), 5)
        self.assertEqual(len(points), 5)
        for (who, x, y), expected in zip(points, (10.2, 10.3, 10.4, 10.4, 10.4)):
            self.assertIs(who, figure)
            self.assertAlmostEqual(x, expected)
            self.assertEqual(y, 5)
        self.assertEqual((walker, figure), original)
        self.assertEqual(len(self.timers), 1)
        self.assertEqual(walker['path'][0]['rx'], 11)

    def test_running_frame_replays_steady_and_delayed_movement_ticks(self):
        import random
        from avm_test import execute
        increment = w.fn_walk_increment().assemble()
        start = w.fn_walk_start().assemble()
        for jitter in (0, 20):
            rng = random.Random(83)
            scene, walker, figure, clock, frames, points = self.running_scene()
            walker.update(x=0, y=0, vx=0.005, vy=0, startTime=0, moveTime=0,
                          path=Arr([dict(rx=1, ry=0)]), __walkNextAt=200)
            def place(x, y):
                walker.update(x=x, y=y)
                points.append((figure, x, y))
            def advance():
                execute(increment, dict(this=walker, getTimer=lambda: clock[0]))
            def begin():
                walker.update(startTime=clock[0], moveTime=0)
            walker.update(setPosition=place, moveDirectionInc=advance, __walkStartOrig=begin)
            native, rendered = [0], [0]
            for i in range(1, 5001):
                now = i * 40
                clock[0] = now - rng.randrange(jitter + 1)
                if jitter and i % 17 == 0:
                    native.append(native[-1])
                else:
                    advance()
                    if walker['moveTime'] >= 200:
                        # LocWalker starts the next edge before DisplayLocScene
                        # places the sprite at the cell reached by finishPart.
                        cell = walker['path'][0]['rx']
                        place(cell, 0)
                        walker['path'] = Arr([dict(rx=cell + 1, ry=0)])
                        execute(start, dict(this=walker))
                        points.append((figure, cell, 0))
                    native.append(points[-1][1])
                clock[0] = now
                self.call('__lcSceneFrame', scene)
                rendered.append(points[-1][1])
                self.assertLessEqual(rendered[-1], walker['path'][0]['rx'] + 1e-8)
            def steps(track):
                return [round(40 * (b - a), 4) for a, b in zip(track, track[1:])]
            before, after = steps(native), steps(rendered)
            if jitter:
                self.assertLess(after.count(0), before.count(0))
                self.assertLess(max(after), max(before))
                self.assertGreaterEqual(min(after), 0)
            else:
                self.assertEqual(before, after)
                self.assertEqual(set(after), {8})
            self.assertEqual(len(frames), 5000)

    def test_boundary_after_scene_frame_keeps_next_step_phase_even_on_turns(self):
        from avm_test import execute
        from copy import deepcopy
        start = w.fn_walk_start().assemble()
        increment = w.fn_walk_increment().assemble()
        scene, walker, figure, clock, frames, points = self.running_scene()
        def place(x, y):
            walker.update(x=x, y=y)
            scene['placeWalker'](figure, x, y)
        def begin():
            walker.update(startTime=clock[0], moveTime=0)
        def advance():
            execute(increment, dict(this=walker, getTimer=lambda: clock[0]))
        def finish(event):
            self.assertIs(event['walker'], walker)
            scene['placeWalker'](figure, 11, 5)
        walker.update(setPosition=place, moveDirectionInc=advance, __walkStartOrig=begin)
        scene['__lcFinishPartOrig'] = finish
        for dx, dy in ((1, 0), (-1, 0), (.5, .8660254), (-.5, -.8660254)):
            for delay in (0, 1, 20, 39, 80, 200):
                clock[0] = 1200 + delay
                walker.update(x=10.8, y=5, moveTime=160, startTime=1000,
                              path=Arr([dict(rx=11, ry=5)]), __walkNextAt=1200)
                self.call('__lcSceneFrame', scene)
                place(11, 5)
                walker.update(vx=dx/200, vy=dy/200, path=Arr([dict(rx=11+dx, ry=5+dy)]))
                execute(start, dict(this=walker))
                before = deepcopy((walker, figure))
                points.clear()
                self.call('__lcFinishPart', scene, dict(walker=walker))
                self.assertEqual(points[0][1:], (11, 5))
                self.assertEqual(len(points), 2 if delay else 1)
                self.assertAlmostEqual(points[-1][1], 11 + dx * delay/200)
                self.assertAlmostEqual(points[-1][2], 5 + dy * delay/200)
                self.assertEqual((walker, figure), before)

    def test_finish_part_never_overrides_native_stops_or_combat_poses(self):
        scene, walker, figure, clock, frames, points = self.running_scene()
        calls = []
        scene['__lcFinishPartOrig'] = calls.append
        for pose in ('stand', 'fire_in', 'fire', 'fire_out', 'arm_in', 'arm_out', 'die'):
            figure['behavior'] = pose
            self.call('__lcFinishPart', scene, dict(walker=walker))
        figure['behavior'] = 'run'
        for owner, key, value in ((figure, 'locked', True), (figure, 'isActive', False),
                                  (walker, '__bfStoppingMove', True), (walker, '__walkActive', False),
                                  (walker, 'path', Arr()), (walker, 'id', 7),
                                  (scene, '__lcDisposed', True), (scene, 'currentLocation', None)):
            old = owner.get(key)
            owner[key] = value
            self.call('__lcFinishPart', scene, dict(walker=walker))
            owner[key] = old
        self.call('__lcFinishPart', scene, dict(walker=dict(walker, startTime=500)))
        self.assertEqual(len(calls), 16)
        self.assertFalse(points)

    def test_running_frame_corrects_late_boundary_and_stops_at_diagonal_destination(self):
        scene, walker, figure, clock, frames, points = self.running_scene()
        # The next edge has already advanced when finishPart places the
        # sprite at the previous endpoint. A render must restore that phase.
        walker.update(startTime=1200, moveTime=20, x=10.95, y=5.0866,
                      path=Arr([dict(rx=10.5, ry=5.866)]))
        clock[0] = 1220
        self.call('__lcSceneFrame', scene)
        self.assertEqual(points[-1][1:], (10.95, 5.0866))
        clock[0] = 1240
        self.call('__lcSceneFrame', scene)
        self.assertAlmostEqual(points[-1][1], 10.9)
        self.assertAlmostEqual(points[-1][2], 5.1732)
        walker.update(moveTime=180, x=10.55, y=5.7794)
        clock[0] = 1800
        self.call('__lcSceneFrame', scene)
        self.assertEqual(points[-1][1:], (10.5, 5.866))

    def test_render_ignores_interruptions_other_players_and_replaced_scenes(self):
        scene, walker, figure, clock, frames, points = self.running_scene()
        for pose in ('stand', 'fire_in', 'fire', 'fire_out', 'arm_in', 'arm_out', 'die'):
            figure['behavior'] = pose
            self.call('__lcSceneFrame', scene)
        figure['behavior'] = 'run'
        for owner, key, value in ((figure,'locked',True), (figure,'isActive',False),
                                  (walker,'__walkActive',False), (walker,'__bfStoppingMove',True),
                                  (walker,'id',7), (walker,'path',Arr()), (walker,'moveTime',200),
                                  (walker,'startTime',1200), (scene,'__lcDisposed',True),
                                  (scene,'currentLocation',dict(replaced=True))):
            before = owner.get(key)
            owner[key] = value
            self.call('__lcSceneFrame', scene)
            owner[key] = before
        # A stop during native frame dispatch takes precedence, too.
        scene['__lcSceneFrameOrig'] = lambda: walker.update(__walkActive=False)
        self.call('__lcSceneFrame', scene)
        self.assertEqual(len(frames), 17)
        self.assertFalse(points)

    def test_retired_cursor_releases_original_space_step_and_menu_handlers(self):
        keys, walker, menu = Publisher(), Publisher(), Publisher()
        self.shifter.update(hotKeyManager=keys, contextMenuManager=menu)
        self.gamer['walker'] = walker
        self.env['lol']['services'] = dict(HotKeyEvent=dict(SPACE='SPACE'))
        calls = []
        def cursor(name):
            focus = dict(clickContext=lambda: calls.append(name))
            obj = dict(spacePress=lambda: calls.append(name), calcDistance=lambda: calls.append(name),
                       sfManager=focus, __lcCursorKillOrig=lambda: None)
            keys.addEventListener('SPACE', obj, obj['spacePress'])
            walker.addEventListener('finishPart', obj, obj['calcDistance'])
            menu.addEventListener('selectItem', focus, focus['clickContext'])
            return obj
        old = self.scene()
        old['cursorManager'] = cursor('old')
        self.call('__lcSceneInit', old)
        cursor('live')
        self.gamer['walker'] = Publisher()
        self.shifter.update(hotKeyManager=Publisher(), contextMenuManager=Publisher())
        self.call('__lcCursorKill', old['cursorManager'])
        self.call('__lcSceneKill', old)
        for bus, event in ((keys, 'SPACE'), (walker, 'finishPart'), (menu, 'selectItem')):
            bus.dispatch(event)
        self.assertEqual(calls, ['live'] * 3)

    def test_location_panel_releases_original_sources_and_ignores_late_init(self):
        generator, effects, location, bg = [Publisher() for _ in range(4)]
        self.master['locGen'] = generator
        self.gamer['effects'] = effects
        self.env['lol']['events']['PlayerEvent']['NEED_OPEN_FXPAN'] = 'fx'
        self.env['lol']['core']['battlegrounds'] = dict(BattleGroundManager=dict(BG_EVENT_PREPARE_TIME='bg'))
        calls = []
        panel = dict(master=self.master, currentLocation=location, BG_Manager=bg,
                     timer_mc=dict(onEnterFrame=lambda: None), __lcLocationKillOrig=lambda: calls.append('kill'))
        events = [(generator, 'locLoaded', 'locLoaded'), (effects, 'fx', 'effectsUpdate'),
                  (location, 'warState', 'warState'), (location, 'startExitTimer', 'startExitTimer'),
                  (location, 'addPlayer', 'addPlayer'), (bg, 'bg', 'startBGPrepareTimer')]
        def init():
            calls.append('init')
            for source, event, handler in events:
                panel[handler] = lambda: self.fail('retired callback')
                source.addEventListener(event, panel, panel[handler])
        panel['__lcLocationInitOrig'] = init
        self.call('__lcLocationInit', panel)
        self.master['locGen'], self.gamer['effects'], panel['currentLocation'] = [Publisher() for _ in range(3)]
        self.call('__lcLocationKill', panel)
        self.call('__lcLocationKill', panel)
        self.call('__lcLocationInit', panel)
        self.assertEqual(calls, ['init', 'kill'])
        self.assertIsNone(panel['timer_mc']['onEnterFrame'])
        for source, event, handler in events:
            self.assertFalse(source.listeners)

    def test_repeated_daily_status_keeps_one_reset_and_the_latest_server_count(self):
        inspector = {}
        inspector['TimerForResetDailyes'] = self.timer(inspector)
        unrelated = self.timer(dict(active=True))

        def update(event):
            self.assertIsNone(inspector['TimerForResetDailyes'])
            inspector['daily_quest_count_available'] = event['param']['daily_available']
            inspector['TimerForResetDailyes'] = self.timer(inspector)

        inspector['__lcDailyStatusOrig'] = update
        for count in (5, 5, 3, 0, 4) * 20:
            self.call('__lcDailyStatus', inspector, dict(param=dict(daily_available=count)))
            self.assertEqual(inspector['daily_quest_count_available'], count)
            self.assertEqual(set(self.timers), {unrelated, inspector['TimerForResetDailyes']})
        self.assertEqual(self.cleared, [0] + list(range(2, 101)))

    def test_cursor_kill_clears_its_exit_timer_including_handle_zero(self):
        native_calls = []
        cursor = dict(targetList=dict(active=True), __lcCursorKillOrig=lambda: native_calls.append('kill'))
        cursor['exitTimer'] = self.timer(cursor)
        live_timer = self.timer(dict(active=True))
        self.call('__lcCursorKill', cursor)
        self.assertIs(self.keys[0], cursor['targetList'])
        self.assertIsNone(cursor['exitTimer'])
        self.assertEqual(self.cleared, [0])
        self.assertEqual(set(self.timers), {live_timer})
        self.assertEqual(native_calls, ['kill'])

    def test_scene_kill_disposes_its_background_bitmap_only_once(self):
        disposed = []
        scene = self.scene()
        target = Publisher()
        builder = dict(target=target, frontBM=True, obstBM=True,
                       clearFronts=lambda: disposed.append('front'),
                       clearObstacles=lambda: disposed.append('obstacles'))
        target.addEventListener('enterFrame', builder)
        scene['lBuilder'] = builder
        scene['bg_mc'] = dict(backgroundBM=dict(dispose=lambda: disposed.append('old')))
        self.call('__lcSceneInit', scene)
        self.call('__lcSceneKill', scene)
        self.call('__lcSceneKill', scene)
        self.assertEqual(disposed, ['front', 'obstacles', 'old'])
        self.assertFalse(target.listeners)
        self.assertIsNone(scene['bg_mc']['backgroundBM'])
        self.assertEqual(scene['native_kills'], 1)

    def test_original_cleanup_leaves_retired_timer_and_long_lived_subscriptions(self):
        scene = self.scene()
        scene['__lcSceneInitOrig']()
        scene['__lcSceneKillOrig']()
        self.assertEqual(len(self.timers), 1)
        self.assertTrue(all(bus.listeners for bus in self.buses()[:-1]))

    def test_hundred_transitions_keep_only_the_live_scene(self):
        active = self.scene()
        self.call('__lcSceneInit', active)
        for _ in range(100):
            retired = self.scene()
            self.call('__lcSceneInit', retired)
            self.call('__lcSceneKill', retired)
            self.assertEqual(retired['native_kills'], 1)
            self.assertEqual(retired['currentLocation'].listeners, [])
        self.assertEqual(list(self.timers.values()), [active])
        for bus in self.buses():
            self.assertEqual(len(bus.listeners), 1)
            self.assertIs(bus.listeners[0][1], active)
        self.master.dispatch('userUpdate')
        self.assertEqual(active['updates'], 1)
        self.call('__lcSceneKill', active)
        self.assertEqual(self.timers, {})
        self.assertTrue(all(not bus.listeners for bus in self.buses()))
        self.assertEqual(self.global_['untouched'], 'chat, input and asset cache')

    def test_reinitialization_does_not_orphan_an_interval_including_handle_zero(self):
        scene = self.scene()
        self.call('__lcSceneInit', scene)
        self.assertEqual(scene['areaInterval'], 0)
        self.call('__lcSceneInit', scene)
        self.assertEqual(self.cleared, [0])
        self.assertEqual(len(self.timers), 1)
        self.call('__lcSceneKill', scene)
        self.assertEqual(self.timers, {})

    def test_disposal_twice_calls_native_kill_once(self):
        scene = self.scene()
        self.call('__lcSceneInit', scene)
        scene['spt_int'] = self.timer(scene)
        self.call('__lcSceneKill', scene)
        self.call('__lcSceneKill', scene)
        self.assertEqual(scene['native_kills'], 1)
        self.assertEqual(len(self.cleared), 2)

    def test_old_scene_cleanup_uses_its_original_publishers(self):
        scene = self.scene()
        self.call('__lcSceneInit', scene)
        new_state, new_gamer = Publisher(), Publisher()
        new_state.addEventListener('sceneEnabled', scene)
        new_gamer.addEventListener('userUpdate', scene, scene['gamerUpdate'])
        self.shifter['_ref'] = new_state
        self.master['gamer'] = new_gamer
        self.call('__lcSceneKill', scene)
        self.assertTrue(all(not bus.listeners for bus in self.buses()))
        self.assertEqual(len(new_state.listeners), 1)
        self.assertEqual(len(new_gamer.listeners), 1)

    def test_equipment_and_attributes_replacement_keeps_new_subscribers(self):
        scene = self.scene()
        self.call('__lcSceneInit', scene)
        attrs, equipment = Publisher(), Publisher()
        attrs.addEventListener('rp_info', scene, scene['gamerUpdate'])
        equipment.addEventListener('changePrimary', scene)
        self.gamer.update(attributes=attrs, equipment=equipment)
        self.call('__lcSceneKill', scene)
        self.assertEqual(self.attrs.listeners, [])
        self.assertEqual(self.equipment.listeners, [])
        self.assertEqual(len(attrs.listeners), 1)
        self.assertEqual(len(equipment.listeners), 1)

    def test_global_panel_drops_old_money_and_movement_callbacks_on_switch(self):
        gamer, walker = self.gamer, Publisher()
        gamer['walker'] = walker
        model = self.master['globalMap'] = dict(gamer=gamer)
        calls = []
        live = dict(gamerUiUpd=lambda: calls.append('live'))
        gamer.addEventListener('uiUpd', live, live['gamerUiUpd'])
        for i in range(1000):
            panel = dict(master=self.master, globalMap=model, gamerUiUpd=lambda: calls.append('old'),
                         stopMoveGamer=lambda: None, startMoveGamer=lambda: None)
            def init():
                gamer.addEventListener('uiUpd', panel, panel['gamerUiUpd'])
                for event in ('stopMove', 'startMove'):
                    walker.addEventListener(event, panel, panel[event + 'Gamer'])
            # Native kill omits the explicit function passed to addEventListener.
            def kill():
                self.master['gamer'].removeEventListener('uiUpd', panel)
                calls.append('kill')
            panel.update(__lcGlobalInitOrig=init, __lcGlobalKillOrig=kill)
            self.call('__lcGlobalInit', panel)
            self.master['gamer'] = model['gamer'] = Publisher()
            self.call('__lcGlobalKill', panel)
            self.call('__lcGlobalKill', panel)
            self.call('__lcGlobalInit', panel)
            self.master['gamer'] = model['gamer'] = gamer
            self.assertFalse(walker.listeners)
            self.assertEqual(len(gamer.listeners), 1)
        gamer.dispatch('uiUpd')
        self.assertEqual(calls, ['kill'] * 1000 + ['live'])

    def test_map_killed_before_first_frame_ignores_queued_init(self):
        view = dict(onEnterFrame=True, __lcMapKillOrig=lambda: None,
                    __lcMapInitOrig=lambda: self.fail('retired map init'))
        self.call('__lcMapKill', view)
        self.call('__lcMapInit', view)
        self.assertIsNone(view['onEnterFrame'])
        panel = dict(master=self.master, __lcGlobalKillOrig=lambda: None,
                     __lcGlobalInitOrig=lambda: self.fail('retired interface init'))
        self.call('__lcGlobalKill', panel)
        self.call('__lcGlobalInit', panel)

    def test_global_map_removes_add_player_from_original_model_only(self):
        model, replacement = Publisher(), Publisher()
        menu = Publisher()
        self.shifter['contextMenuManager'] = menu
        scene = dict(globalMap=model, addPlayer=lambda: None, killed=0, clickContext=lambda: None)
        menu.addEventListener('selectItem', scene, scene['clickContext'])
        walker = Publisher()
        model['gamer'] = dict(walker=walker)
        scene['observePlayer'] = lambda: None
        def init():
            for event in ('addPlayer', 'near', 'faraway', 'lost', 'position'):
                model.addEventListener(event, scene)
            walker.addEventListener('position', scene, scene['observePlayer'])
        scene['__lcMapInitOrig'] = init
        def kill():
            scene['killed'] += 1
        scene['__lcMapKillOrig'] = kill
        self.call('__lcMapInit', scene)
        scene['globalMap'] = replacement
        replacement.addEventListener('addPlayer', scene)
        self.call('__lcMapKill', scene)
        self.call('__lcMapKill', scene)
        self.assertEqual(model.listeners, [])
        self.assertFalse(walker.listeners)
        self.assertFalse(menu.listeners)
        self.assertEqual(len(replacement.listeners), 1)
        self.assertEqual(scene['killed'], 1)

    def test_cancelled_loader_detaches_its_error_callback_without_unloading_shared_asset(self):
        resource = Publisher()
        resource.update(status='loading', sourceURL='unchanged', frame_arr=Arr([1, 2]))
        loader = dict(sourceList=Arr([resource, None]), onLoadSource=lambda: None,
                      onLoadProgress=lambda: None, onLoadError=lambda: None)
        other = dict(onLoadError=lambda: None)
        for event in ('onLoadSource', 'onLoadProgress', 'onLoadError'):
            resource.addEventListener(event, loader)
        resource.addEventListener('onLoadError', other)
        def clear():
            for event in ('onLoadSource', 'onLoadProgress'):
                resource.removeEventListener(event, loader)
            loader['sourceList'] = Arr()
        loader['__lcLoaderClearOrig'] = clear
        self.call('__lcLoaderClear', loader)
        self.assertEqual(len(resource.listeners), 1)
        self.assertIs(resource.listeners[0][1], other)
        self.assertEqual((resource['status'], resource['sourceURL'], resource['frame_arr']),
                         ('loading', 'unchanged', [1, 2]))
        self.call('__lcLoaderClear', loader)
        self.assertEqual(len(resource.listeners), 1)

    def test_trader_ad_disabled_without_service_message_or_subscription(self):
        calls = []
        interface = dict(traderMessage_bool=True,
                         __lcTraderOrig=lambda: calls.append('subscribe'),
                         __lcTraderLoadedOrig=lambda: calls.append('advertise'),
                         newServiceMessage='existing quest notice')
        self.call('__lcDisableTraderNotice', interface)
        self.call('__lcDisableTraderNotice', interface)
        self.assertFalse(interface['traderMessage_bool'])
        self.assertEqual(calls, [])
        self.assertEqual(interface['newServiceMessage'], 'existing quest notice')
        wrapped = {(p, m) for p, m, *_ in patches(w.Asm, w.UNDEF)['wraps']}
        path = ('gpui', 'LocationInterface')
        self.assertIn((path, 'checkTrader'), wrapped)
        self.assertIn((path, 'checkPlayerAfterLoading'), wrapped)
        self.assertNotIn((path, 'showGoldMessage'), wrapped)
        self.assertNotIn((path, 'checkBagOverload'), wrapped)

    def test_loader_before_any_requests_still_runs_native_clear(self):
        calls = []
        loader = dict(__lcLoaderClearOrig=lambda: calls.append('cleared'))
        self.call('__lcLoaderClear', loader)
        self.assertEqual(calls, ['cleared'])

    def test_timeout_constructor_preserves_bootstrap_registry(self):
        old = dict(_intervals=Arr([17]))
        self.env['lol']['utils'] = dict(Timeout=old)
        replacement = self.functions['__lcTimeout']
        replacement.prototype = {}
        self.call('__lcInstallTimeout')
        self.assertIs(self.env['lol']['utils']['Timeout'], replacement)
        self.assertIs(replacement._intervals, old['_intervals'])
        self.assertIs(replacement.prototype['Clear'], self.functions['__lcTimeoutClear'])
        self.call('__lcInstallTimeout')
        self.assertIs(self.env['lol']['utils']['Timeout'], replacement)

    def test_clan_diplomacy_ignores_late_roster_updates(self):
        inspector = Publisher()
        self.env['lol']['core']['clans'] = dict(ClanEvent=dict(
            NEW_CLAN_MEMBER_ADDED='add', CLAN_LIST_UPDATE='update',
            CLAN_STANDING_UPDATE='standing', STANDING_COST='cost'))
        calls = []
        panel = dict(clanInspector=inspector, buildClanList=lambda: calls.append('members'),
                     updateMemberList=lambda: calls.append('members'),
                     buildStandingList=lambda: calls.append('clans'),
                     standingCost=lambda: calls.append('cost'),
                     __lcLeaveMembersOrig=lambda: calls.append('leave'),
                     __lcCloseClanOrig=lambda: calls.append('close'))
        for event, method in (('add', 'buildClanList'), ('update', 'updateMemberList'),
                              ('standing', 'buildStandingList'), ('cost', 'standingCost')):
            inspector.addEventListener(event, panel, panel[method])
        self.call('__lcLeaveMembers', panel)
        for event in ('standing', 'update', 'add', 'cost'):
            inspector.dispatch(event)
        panel['__lcLeaveStandingOrig'] = lambda: calls.append('back')
        self.call('__lcLeaveStanding', panel)
        inspector.dispatch('cost')
        self.call('__lcCloseClan', panel)
        self.assertEqual(calls, ['leave', 'clans', 'cost', 'back', 'close'])
        self.assertFalse(inspector.listeners)

    def test_effect_panel_releases_original_source_and_timer(self):
        source, replacement = Publisher(), Publisher()
        self.gamer['effects'] = source
        self.env['lol']['events']['PlayerEvent'].update(UPDATE_EFFECTS='effects', UPDATE_ONE_EFFECT='oneEffect')
        calls = []
        panel = dict(master=self.master, effectsUpdate=lambda: None, oneEffectUpdate=lambda: None,
                     __lcEffectsKillOrig=lambda: calls.append('killed'))
        def init():
            panel['effectsTimer'] = self.timer(panel)
            source.addEventListener('effects', panel, panel['effectsUpdate'])
            source.addEventListener('oneEffect', panel, panel['oneEffectUpdate'])
        panel['__lcEffectsInitOrig'] = init
        self.call('__lcEffectsInit', panel)
        self.gamer['effects'] = replacement
        replacement.addEventListener('effects', panel, panel['effectsUpdate'])
        self.call('__lcEffectsKill', panel)
        self.call('__lcEffectsKill', panel)
        self.assertFalse(self.timers)
        self.assertFalse(source.listeners)
        self.assertEqual(len(replacement.listeners), 1)
        self.assertEqual(calls, ['killed'])

    def info_panel(self, party, player):
        events = dict(JOIN_TO_PARTY='join', DISBAND_PARTY='disband',
                      KICKED_FROM_PARTY='kick', LEAVE_PARTY='leave',
                      PARTY_LIST_REFRESH='refresh')
        self.env['lol']['core']['party'] = dict(
            PartyManager=dict(getInstance=lambda: party), PartyEvent=events)
        self.env['lol']['events']['PlayerEvent']['UPDATE_INFO'] = 'info'
        panel = dict(player=player, native_kills=0,
                     partyColorUpdate=lambda: None, partyColorUpdate_pause=lambda: None,
                     userInfoUpdate=lambda: None)

        def init(entity_id):
            panel['entity_id'] = entity_id
            for event in events.values():
                party.addEventListener(event, panel, panel['partyColorUpdate'])
            player.addEventListener('info', panel, panel['userInfoUpdate'])
            panel['timer'] = self.timer(panel)
            panel['removePhraseInterval'] = self.timer(panel)

        def native_kill():
            # Exact native mismatch: these are not the subscribed functions.
            for event in events.values():
                party.removeEventListener(event, panel, panel['partyColorUpdate_pause'])
            panel['native_kills'] += 1

        panel.update(__lcInfoNickOrig=init, __lcInfoKillOrig=native_kill)
        panel['kill'] = lambda: self.call('__lcInfoKill', panel)
        return panel

    def test_native_name_panel_retains_party_info_and_timers_after_kill(self):
        party, player = Publisher(), Publisher()
        panel = self.info_panel(party, player)
        panel['__lcInfoNickOrig'](800001)
        panel['__lcInfoKillOrig']()
        self.assertEqual(len(party.listeners), 5)
        self.assertEqual(len(player.listeners), 1)
        self.assertEqual(len(self.timers), 2)

    def test_name_panel_cleanup_keeps_other_live_panel_and_original_publishers(self):
        party, player = Publisher(), Publisher()
        retired = self.info_panel(party, player)
        live = self.info_panel(party, player)
        self.call('__lcInfoNick', retired, 800001)
        self.call('__lcInfoNick', live, 0)
        replacement = Publisher()
        retired['player'] = replacement
        replacement.addEventListener('info', retired, retired['userInfoUpdate'])
        self.call('__lcInfoKill', retired)
        self.call('__lcInfoKill', retired)
        self.assertEqual(retired['native_kills'], 1)
        self.assertEqual(len(self.timers), 2)
        self.assertEqual(len(party.listeners), 5)
        self.assertTrue(all(owner is live for _event, owner, _handler in party.listeners))
        self.assertEqual(len(player.listeners), 1)
        self.assertIs(player.listeners[0][1], live)
        self.assertEqual(len(replacement.listeners), 1)
        self.assertIsNone(retired['__lcInfoParty'])
        self.assertIsNone(retired['__lcInfoPlayer'])

    def test_retired_characters_release_weapon_callbacks_without_touching_live_scene(self):
        equipment, item = Publisher(), Publisher()
        def subscribe():
            actor = dict(driver=dict(equipment=equipment, primaryItem=item),
                         changeWeapon=lambda: None, primItemUpdate=lambda: None)
            equipment.addEventListener('changePrimary', actor, actor['changeWeapon'])
            item.addEventListener('itemUpdate', actor, actor['primItemUpdate'])
            return actor
        live = subscribe()
        for i in range(100):
            scene = self.scene()
            self.call('__lcSceneInit', scene)
            scene['playerList'] = {0: subscribe(), 800000001: subscribe()}
            self.call('__lcSceneKill', scene)
            self.call('__lcSceneKill', scene)
            for publisher in (equipment, item):
                self.assertEqual(len(publisher.listeners), 1)
                self.assertIs(publisher.listeners[0][1], live)

    def test_returning_player_does_not_share_a_name_with_fading_clips(self):
        core = dict(live=True)
        helper = object()
        players, panels = {}, {}
        def leave(event):
            self.assertEqual(players[7]['_name'], 'walker7')
            panels[7] = None
            return 42
        scene = dict(core_mc=core, playerList=players, helperObjects=panels,
                     __lcRemoveCharacterOrig=leave)
        names = set()
        for arg in (7, dict(player=dict(id=7))) * 12:
            actor = players[7] = dict(_parent=core, _name='walker7', id=7)
            panels[7] = helper
            self.assertEqual(self.call('__lcRemoveCharacter', scene, arg), 42)
            self.assertIs(players[7], actor)
            self.assertNotEqual(actor['_name'], 'walker7')
            self.assertNotIn(actor['_name'], names)
            names.add(actor['_name'])

        # Never rename an active actor, a custom clip or a reentrant replacement.
        actor = players[7] = dict(_parent=core, _name='walker7', id=7)
        panels[7] = helper
        scene['__lcRemoveCharacterOrig'] = lambda _: None
        self.call('__lcRemoveCharacter', scene, 7)
        self.assertEqual(actor['_name'], 'walker7')
        panels[7] = None
        actor['_name'] = 'custom'
        self.call('__lcRemoveCharacter', scene, 7)
        self.assertEqual(actor['_name'], 'custom')
        actor['_name'] = 'walker7'
        scene['__lcRemoveCharacterOrig'] = lambda _: players.update({7: dict(actor, driver=object())})
        self.call('__lcRemoveCharacter', scene, 7)
        self.assertEqual((actor['_name'], players[7]['_name']), ('walker7', 'walker7'))

    def test_removal_detaches_equipment_before_native_fade_for_id_and_event(self):
        for arg in (0, dict(player=dict(id=0))):
            equipment = Publisher()
            actor = dict(driver=dict(equipment=equipment), changeWeapon=lambda: None)
            equipment.addEventListener('changePrimary', actor, actor['changeWeapon'])
            calls = []
            def fade(event):
                self.assertFalse(equipment.listeners)
                calls.append(event)
            scene = dict(playerList={0: actor}, __lcRemoveCharacterOrig=fade)
            self.call('__lcRemoveCharacter', scene, arg)
            self.assertEqual(calls, [arg])

    def test_hundred_ten_player_scenes_release_sparse_name_panels(self):
        party, player = Publisher(), Publisher()
        for _ in range(100):
            scene = self.scene()
            self.call('__lcSceneInit', scene)
            panels = [self.info_panel(party, player) for _ in range(10)]
            for index, panel in enumerate(panels):
                self.call('__lcInfoNick', panel, 800001 + index)
            # Native helperObjects is sparse, keyed by possibly huge entity IDs.
            scene['helperObjects'] = {str(800000001 + i): panel for i, panel in enumerate(panels)}
            scene['helperObjects']['0'] = None
            self.call('__lcSceneKill', scene)
            self.call('__lcSceneKill', scene)
            self.assertEqual([p['native_kills'] for p in panels], [1] * 10)
            self.assertFalse(party.listeners)
            self.assertFalse(player.listeners)
            self.assertFalse(self.timers)

    def test_preparation_display_expires_after_delayed_frame_without_early_release(self):
        clock, calls = [1000], []
        self.functions['__lcPrepareTimer'].closure['getTimer'] = lambda: clock[0]
        panel = dict(startTimer=1000, timerFlag=True, prepare_txt=dict(text='15'),
                     __lcPrepareTimerOrig=lambda seconds: calls.append(seconds))
        panel['timer'] = self.timer(panel)
        clock[0] = 15999
        self.call('__lcPrepareTimer', panel, 15)
        self.assertEqual(calls, [15])
        self.assertTrue(panel['timerFlag'])
        self.assertEqual(len(self.timers), 1)
        # Native count == seconds misses this second after a pause/slow frame.
        clock[0] = 18000
        self.call('__lcPrepareTimer', panel, 15)
        self.assertEqual(calls, [15])
        self.assertFalse(panel['timerFlag'])
        self.assertIsNone(panel['timer'])
        self.assertFalse(self.timers)
        self.assertEqual(panel['prepare_txt']['text'], '')
        panel['timerFlag'] = True
        panel['timer'] = self.timer(panel)
        clock[0] = 16000
        self.call('__lcPrepareTimer', panel, 15)
        self.assertFalse(self.timers)
        self.assertFalse(panel['timerFlag'])

    def test_ten_shooters_thirty_thousand_timeouts_release_every_reference(self):
        pending, delivered = {}, []
        counter = 0
        def schedule(callback, delay, owner):
            nonlocal counter
            counter += 1
            pending[counter] = (callback, owner)
            return counter
        self.functions['__lcTimeout'].closure['setInterval'] = schedule
        self.functions['__lcStopTimer'].closure['clearInterval'] = lambda key: pending.pop(key, None)
        peak = 0
        for volley in range(500):
            batch = []
            for player in range(10):
                for pellet in range(6):
                    timer = {}
                    self.call('__lcTimeout', timer, dict(player=player),
                              lambda value: delivered.append(value), 50, (volley, player, pellet))
                    batch.append(timer)
            peak = max(peak, len(pending))
            for timer in batch:
                self.call('__lcTimeoutFire', None, timer)
                self.assertIsNone(timer['id'])
                self.assertIsNone(timer['target'])
                self.assertIsNone(timer['callback'])
                self.assertIsNone(timer['args'])
            self.assertEqual(len(pending), 0)
        self.assertEqual(peak, 60)
        self.assertEqual(len(delivered), 30000)
        self.assertEqual(len(set(delivered)), 30000)

    def test_corpse_timeout_cannot_fade_a_replacement_at_the_same_path(self):
        fired = []
        def fade():
            fired.append('fade')
        def schedule(callback, delay, owner):
            self.assertEqual(delay, 2000)
            return self.timer(owner)
        self.functions['__lcTimeout'].closure['setInterval'] = schedule
        old = dict(_name='walker11', fadeDie=fade, scObj=object())
        new = dict(_name='walker11', fadeDie=fade, scObj=object())
        stale, current, other = {}, {}, {}
        self.call('__lcTimeout', stale, old, fade, 2000)
        self.call('__lcTimeout', current, new, fade, 2000)
        self.call('__lcTimeout', other, new, fired.append, 2000, 'unrelated')
        # After unloading a scene Flash can resolve a MovieClip by path.
        stale['target'] = new
        self.call('__lcTimeoutFire', None, stale)
        self.assertEqual(fired, [])
        self.call('__lcTimeoutFire', None, current)
        self.call('__lcTimeoutFire', None, other)
        self.assertEqual(fired, ['fade', 'unrelated'])
        self.assertFalse(self.timers)
        for timer in (stale, current, other):
            self.assertIsNone(timer.get('__lcFadeOwner'))
            self.assertIsNone(timer['target'])

    def test_timeout_clears_before_callback_and_clear_is_idempotent(self):
        pending = {}
        def schedule(callback, delay, owner):
            pending[0] = owner
            return 0
        self.functions['__lcTimeout'].closure['setInterval'] = schedule
        self.functions['__lcStopTimer'].closure['clearInterval'] = lambda key: pending.pop(key, None)
        def failure():
            self.assertFalse(pending)
            raise ValueError('callback failed')
        timer = {}
        self.call('__lcTimeout', timer, {}, failure, 50)
        with self.assertRaisesRegex(ValueError, 'callback failed'):
            self.call('__lcTimeoutFire', None, timer)
        self.call('__lcTimeoutClear', timer)
        self.assertFalse(pending)
        self.call('__lcTimeoutFire', None, timer)

    def test_scenery_retry_is_shared_and_bounded(self):
        calls = []
        url = '/res/locations/libs/sprite/plant.png.swf'
        src = dict(sourceURL=url, mcl=dict(removeListener=lambda _: None), loadSource=calls.append)
        loader = dict(__lcErrorOrig=lambda event: calls.append(event['httpStatus']))
        for status in (503, 503):
            self.call('__lcLoadError', loader, dict(target=src, httpStatus=status))
        self.assertEqual(calls, [url, 503])

    @staticmethod
    def scenery():
        rows = Arr()
        for i in range(32):
            front = [dict(x=i + x, y=y) for x, y in ((0, 3), (0, 6), (2, 4))]
            rows.append(dict(type='static', minD=1, front_arr=front, left=front[0],
                             right=front[-1], sprite=object()))
        return rows

    def test_repeat_scenery_uses_only_numeric_depths_and_rebuilds_grid_before_sort(self):
        self.functions['__lcScenerySort'].closure['Array'] = dict(NUMERIC=16)
        back = self.global_['__lcBackdropCache'] = dict(loc=128)
        owner = dict(target=dict(currentLocation=dict(locInfo=dict(locID=128))))
        events = []

        def native():
            for i, row in enumerate(owner['objectList']):
                row['minD'] = 12 if i % 2 else 2
            owner['objectList'].sortOn('minD', 16)
        owner.update(objectList=self.scenery(), __lcSortOrig=native)
        self.call('__lcScenerySort', owner)
        for field in ('fronts', 'depths'):
            self.assertTrue(all(isinstance(v, int) for v in back['scenery'][field]))

        fresh = self.scenery()
        owner.update(objectList=fresh.slice(), __lcSortOrig=lambda: self.fail('unexpected rescan'),
                     addToGrid=events.append, displayByDepths=lambda: events.append('draw'),
                     sortGridArray=lambda: events.append('grid'))
        self.call('__lcScenerySort', owner)
        self.assertEqual(events, list(fresh) + ['draw', 'grid'])
        self.assertEqual(owner['objectList'], fresh[::2] + fresh[1::2])
        self.assertEqual([o['minD'] for o in fresh], [2, 12] * 16)

    def test_scenery_cache_rejects_changed_front_order_partial_scenes_and_failed_builds(self):
        back = self.global_['__lcBackdropCache'] = dict(loc=128)
        owner = dict(target=dict(currentLocation=dict(locInfo=dict(locID=128))))
        calls = []
        owner.update(objectList=self.scenery(), __lcSortOrig=lambda: calls.append('scan'))
        self.call('__lcScenerySort', owner)
        saved = back['scenery']
        for reason in ('middle', 'order', 'actor', 'depth', 'retired', 'location', 'oversize'):
            with self.subTest(reason=reason):
                back.update(loc=41 if reason == 'location' else 128, retired=reason == 'retired', scenery=saved)
                rows = owner['objectList'] = self.scenery()
                if reason == 'middle':
                    rows[-1]['front_arr'][1]['y'] += 1
                elif reason == 'order':
                    rows.reverse()
                elif reason == 'actor':
                    rows[-1]['type'] = 'dynamic'
                elif reason == 'depth':
                    rows[-1]['minD'] = 7
                elif reason == 'oversize':
                    rows[-1]['front_arr'] *= 1500
                calls.clear()
                self.call('__lcScenerySort', owner)
                self.assertEqual(calls, ['scan'])
        back['scenery'] = None
        owner.update(objectList=self.scenery(), __lcSortOrig=lambda: self.fail('sort interrupted'))
        with self.assertRaisesRegex(AssertionError, 'sort interrupted'):
            self.call('__lcScenerySort', owner)
        self.assertIsNone(back['scenery'])

    def test_depth_candidates_preserve_order_and_restore_recursive_lists(self):
        import math
        for name in ('__lcSort', '__lcFind'):
            self.functions[name].closure['Math'] = math
        rows = Arr(dict(left=dict(x=i - 2), right=dict(x=i + 1), minD=1) for i in range(96))
        manager = dict(objectList=rows)

        def visit(obj):
            current = manager['objectList']

            def overlaps(row):
                return row['right']['x'] >= obj['left']['x'] and row['left']['x'] <= obj['right']['x']

            self.assertEqual(list(filter(overlaps, current)), list(filter(overlaps, rows)))
            self.assertLess(len(current), len(rows))
            if obj is rows[0]:
                self.call('__lcFind', manager, rows[-1])
                self.assertIs(manager['objectList'], current)

        manager['__lcFindOrig'] = visit
        manager['__lcSortOrig'] = lambda: self.call('__lcFind', manager, rows[0])
        self.call('__lcSort', manager)
        self.assertIs(manager['objectList'], rows)
        self.assertIsNone(manager['__lcBins'])

    def test_dense_depth_queries_keep_overlaps_and_order_across_column_boundaries(self):
        import math
        for name in ('__lcSort', '__lcFind'):
            self.functions[name].closure['Math'] = math
        rows = Arr(dict(left=dict(x=i-8), right=dict(x=i-8), minD=1) for i in range(256))
        rows[9]['right']['x'] = 5
        rows[10]['right']['x'] = 14
        owner = dict(objectList=rows)
        def visit(obj):
            def overlap(row):
                return row['right']['x'] >= obj['left']['x'] and row['left']['x'] <= obj['right']['x']
            candidates = owner['objectList']
            self.assertEqual(list(filter(overlap, rows)), list(filter(overlap, candidates)))
            if obj is rows[8]:
                self.assertEqual(len(candidates), 4)
            if obj is rows[10]:
                self.assertIs(candidates, rows)
        def sort():
            for row in rows:
                self.call('__lcFind', owner, row)
        owner.update(__lcSortOrig=sort, __lcFindOrig=visit)
        self.call('__lcSort', owner)
        self.assertIs(owner['objectList'], rows)
        self.assertIsNone(owner['__lcSingle'])

    def test_build_reuses_last_static_image_only_with_same_clip_and_url(self):
        images, clips = [], []
        url = '/res/locations/libs/sprite/palm.png.swf'
        def draw(frame):
            image = dict(width=16, height=32, serial=len(images))
            images.append(image)
            return image
        def content(offset):
            return dict(_totalframes=1, getRect=lambda _: dict(xMin=offset, yMin=-2))
        src = dict(status='loaded', cont_mc=content(1), sourceURL=url, getBitmap=draw)
        lib = dict(status='loaded', cont_mc=dict(_totalframes=1))
        self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(lib=lib, palm=src))))
        def create(name, depth):
            clip = {}
            clip['attachBitmap'] = lambda bitmap, d: clip.update(bitmap=bitmap)
            return clip
        owner = dict(createEmptyMovieClip=create, onLoadSource=clips.append)
        def display():
            self.call('__lcDisplay', owner, 'palm', src['sourceURL'])
        def build():
            display()
            display()
            src['cont_mc'] = content(9)
            display()
            src['sourceURL'] = url + '?new'
            display()
        builder = dict(currentLocation=dict(locInfo=dict(libraryID='lib')), __lcBuildOrig=build)
        self.call('__lcBuild', builder)
        self.assertEqual(len(images), 3)
        self.assertIsNot(clips[0], clips[1])
        self.assertIs(clips[0]['bitmap'], clips[1]['bitmap'])
        self.assertEqual([c['_x'] for c in clips], [1, 1, 9, 9])
        self.assertIsNone(self.global_['__lcLastProp'])
        def fail():
            display()
            raise ValueError('scene aborted')
        builder['__lcBuildOrig'] = fail
        with self.assertRaises(ValueError):
            self.call('__lcBuild', builder)
        self.assertIsNone(self.global_['__lcLastProp'])
        display()
        self.assertEqual(len(images), 5)

    def test_scenery_fast_path_reuses_only_the_ready_single_frame_bitmap(self):
        calls = []
        bitmap = dict(width=32, height=64)
        clip = dict(attachBitmap=lambda image, depth: calls.append((image, depth)))
        url = '/res/locations/libs/sprite/palm.png.swf'
        source = dict(status='loaded', sourceURL=url,
                      cont_mc=dict(_totalframes=1, getRect=lambda _: dict(xMin=-5, yMin=-8)),
                      getBitmap=lambda _: bitmap)
        self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(palm=source))))
        owner = dict(createEmptyMovieClip=lambda *args: clip,
                     onLoadSource=lambda value: calls.append(value),
                     __lcDisplayOrig=lambda *args: self.fail('unexpected duplicate loader'))
        self.call('__lcDisplay', owner, 'palm', url)
        self.assertEqual(calls, [(bitmap, 0), clip])
        self.assertEqual((clip['_x'], clip['_y']), (-5, -8))

    def test_scenery_fast_path_preserves_native_animation_and_missing_asset_loading(self):
        url = '/res/locations/libs/sprite/palm.png.swf'
        for changes, requested in ((dict(cont_mc=dict(_totalframes=2)), url),
                                   (dict(status='loading'), url),
                                   (dict(sourceURL=url + '?changed'), url),
                                   ({}, '/res/personages/1/fist_run.swf')):
            calls = []
            source = dict(status='loaded', sourceURL=url, cont_mc=dict(_totalframes=1))
            source.update(changes)
            self.env['lol']['display'] = dict(SourceLibrary=dict(_lib=dict(store_arr=dict(palm=source))))
            owner = dict(__lcDisplayOrig=lambda *args: calls.append(args))
            self.call('__lcDisplay', owner, 'palm', requested)
            self.assertEqual(calls, [('palm', requested)])
        self.call('__lcDisplay', owner, 'missing', url)
        self.assertEqual(calls[-1], ('missing', url))

    def test_small_scene_uses_native_sort_without_allocating_an_index(self):
        calls = []
        owner = dict(objectList=Arr({} for _ in range(95)),
                     __lcSortOrig=lambda: calls.append('native'))
        self.call('__lcSort', owner)
        self.assertEqual(calls, ['native'])
        self.assertNotIn('__lcBins', owner)

    def test_sorted_dense_scene_uses_native_scan_without_building_an_index(self):
        for pending in (0, 1, 3):
            calls = []
            rows = Arr(dict(minD=2) for _ in range(200))
            for i in range(pending):
                rows[199-i]['minD'] = 1
            owner = dict(objectList=rows, __lcSortOrig=lambda: calls.append('native'))
            self.call('__lcSort', owner)
            self.assertEqual(calls, ['native'])
            self.assertIs(owner['objectList'], rows)
            self.assertNotIn('__lcBins', owner)

    def test_four_narrow_roots_still_need_a_disjoint_extent(self):
        import math
        self.functions['__lcSort'].closure['Math'] = math
        rows = Arr(dict(minD=2, left=dict(x=0), right=dict(x=1)) for _ in range(96))
        for row in rows[:4]:
            row['minD'] = 1
        calls = []
        owner = dict(objectList=rows)
        owner['__lcSortOrig'] = lambda: calls.append(bool(owner.get('__lcBins')))
        self.call('__lcSort', owner)
        rows[-1] = dict(minD=2, left=dict(x=8), right=dict(x=9))
        self.call('__lcSort', owner)
        rows[3]['minD'] = 2
        self.call('__lcSort', owner)
        self.assertEqual(calls, [False, True, False])

    def test_fully_overlapping_extents_keep_native_sort_without_a_useless_index(self):
        calls = []
        rows = Arr(dict(minD=1, left=dict(x=i), right=dict(x=200+i)) for i in range(100))
        owner = dict(objectList=rows, __lcSortOrig=lambda: calls.append('native'))
        self.call('__lcSort', owner)
        self.assertEqual(calls, ['native'])
        self.assertNotIn('__lcBins', owner)

    def test_wide_roots_keep_native_sort_even_when_extents_do_not_all_intersect(self):
        for narrow in (0, 1, 3):
            calls = []
            rows = Arr(dict(minD=1, left=dict(x=i*8), right=dict(x=i*8+8)) for i in range(100))
            for i in range(narrow):
                rows[i]['right']['x'] = rows[i]['left']['x'] + 1
            owner = dict(objectList=rows, __lcSortOrig=lambda: calls.append('native'))
            self.call('__lcSort', owner)
            self.assertEqual(calls, ['native'])
            self.assertNotIn('__lcBins', owner)

    def test_failed_nested_depth_query_restores_parent_and_allows_retry(self):
        import math
        for name in ('__lcSort', '__lcFind'):
            self.functions[name].closure['Math'] = math
        for count in (96, 300):
            rows = Arr(dict(left=dict(x=i), right=dict(x=i+1), minD=1) for i in range(count))
            owner = dict(objectList=rows)
            def visit(obj):
                if obj is rows[-1]:
                    raise RuntimeError('nested collision')
                parent = owner['objectList']
                self.assertLess(len(parent), count)
                try:
                    self.call('__lcFind', owner, rows[-1])
                finally:
                    self.assertIs(owner['objectList'], parent)
            owner.update(__lcFindOrig=visit, __lcSortOrig=lambda: self.call('__lcFind', owner, rows[0]))
            with self.assertRaisesRegex(RuntimeError, 'nested collision'):
                self.call('__lcSort', owner)
            self.assertIs(owner['objectList'], rows)
            for key in ('__lcPass', '__lcSingle', '__lcBins', '__lcRows'):
                self.assertIsNone(owner[key])
            visited = []
            owner['__lcFindOrig'] = visited.append
            self.call('__lcSort', owner)
            self.assertEqual(visited, [rows[0]])
            self.assertIs(owner['objectList'], rows)

    def test_native_sort_error_restores_both_wrappers(self):
        find, turned = object(), object()
        owner = dict(objectList=Arr(), findCollisions=find, turned=turned,
                     __lcFindOrig=object(), __lcTurnedOrig=object())
        def fail():
            raise RuntimeError('native sort')
        owner['__lcSortOrig'] = fail
        with self.assertRaisesRegex(RuntimeError, 'native sort'):
            self.call('__lcSort', owner)
        self.assertIs(owner['findCollisions'], find)
        self.assertIs(owner['turned'], turned)

    def test_native_fallback_bypasses_recursive_wrappers_and_restores_them(self):
        native_find, native_turned = object(), object()
        wrapped_find, wrapped_turned = object(), object()
        owner = dict(findCollisions=wrapped_find, turned=wrapped_turned,
                     __lcFindOrig=native_find, __lcTurnedOrig=native_turned)
        def sort():
            self.assertIs(owner['findCollisions'], native_find)
            self.assertIs(owner['turned'], native_turned)
        owner['__lcSortOrig'] = sort
        self.call('__lcNativeSort', owner)
        self.assertIs(owner['findCollisions'], wrapped_find)
        self.assertIs(owner['turned'], wrapped_turned)


if __name__ == '__main__':
    run_cases(Lifecycle)
