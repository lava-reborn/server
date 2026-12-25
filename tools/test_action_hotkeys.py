"""Execute emitted AVM: recover missing key-up and cancel UI without FIFO edits.

HotKeyManager, LocationInterface.keyRelease_func and ViewFrame.setHandScroll
are the client contracts. The shared AVM executor runs the assembled patch;
physical Windows layout/focus and actual Flash rendering are manual checks.
"""
import os
import sys
import unittest
from types import SimpleNamespace as NS
sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'server'))
import widescreen as w  # noqa: E402
from avm_test import Arr, execute, get  # noqa: E402
from testkit import run_cases  # noqa: E402

class ClientActions(unittest.TestCase):

    def test_closed_panel_cannot_run_deferred_init_on_its_slide_out_frame(self):
        for original in ('__statsKillOrig', '__equipKillOrig'):
            pending = [NS(func='init')]
            panel = NS(methodTable=pending, __methodTable=pending[:],
                       onEnterFrame=lambda: None)
            calls = []
            def kill():
                calls.append((panel.methodTable[:], getattr(panel, '__methodTable')[:], panel.onEnterFrame))
            setattr(panel, original, kill)
            execute(w.fn_panel_kill_pending(original).assemble(), dict(this=panel))
            self.assertEqual(calls, [([], [], None)])

    def test_global_map_releases_its_own_filter(self):
        filters = ['global']
        hk = NS(removeFilter=lambda name: filters.remove(name) if name in filters else None)
        ui = NS()
        setattr(ui, '__globalKeysKillOrig', lambda: hk.removeFilter('location'))
        execute(w.fn_global_hotkey_cleanup().assemble(), dict(
            this=ui, lol=NS(core=NS(SceneShifter=NS(hotKeyManager=hk)))))
        self.assertEqual(filters, [])

    def test_character_panel_allows_toggle_cancel_and_tabs(self):
        calls = []
        events = {name: name for name in (
            'FILTER0', 'FILTER1', 'FILTER2', 'FILTER3', 'FILTER4',
            'PERS_INFO', 'CANCEL', 'CHAT_IN_FOCUS', 'COPY_LOG', 'CTRL', 'SHIFT')}
        filters = NS()
        setattr(filters, '__panelFilterOrig', lambda name: calls.append(name))
        env = dict(this=filters, str='persInfo',
                   lol=NS(services=NS(HotKeyEvent=events)))
        allowed = execute(w.fn_panel_hotkey_filter().assemble(), env)
        self.assertEqual(set(allowed), set(events))
        self.assertEqual(calls, [])
        self.assertNotIn('HEAL', allowed)
        self.assertNotIn('RELOAD', allowed)
        # Fresh arrays: Ctrl/Shift additions in the original implementation
        # must not accumulate in this formerly missing filter.
        allowed.push('unexpected')
        self.assertNotIn('unexpected', execute(w.fn_panel_hotkey_filter().assemble(), env))

    def test_other_panel_and_text_filters_keep_original_rules(self):
        for name in ('location', 'equipment', 'chat', 'dialogue', 'settings'):
            calls = []
            original = ['original', name]
            filters = NS()
            setattr(filters, '__panelFilterOrig', lambda value: calls.append(value) or original)
            actual = execute(w.fn_panel_hotkey_filter().assemble(), dict(this=filters, str=name))
            self.assertIs(actual, original)
            self.assertEqual(calls, [name])

    def test_transition_with_inventory_does_not_leave_a_camera_blocking_filter(self):
        # HotKeyManager.removeFilter removes the first matching entry.
        # An equipment filter orphaned by destruction of its MovieClip
        # otherwise survives opening and closing the next inventory.
        filters = ['location', 'equipment']
        ui = NS(alive=True)
        events = []

        def close_windows():
            events.append('close panels')
            if ui.alive and 'equipment' in filters:
                filters.remove('equipment')

        def destroy_ui():
            events.append('destroy location')
            filters.remove('location')
            ui.alive = False

        setattr(ui, '__panelTeardownOrig', destroy_ui)
        execute(w.fn_location_ui_teardown().assemble(), dict(
            this=ui, lol=NS(core=NS(SceneShifter=NS(removeAllWindow=close_windows)))))
        self.assertEqual(events, ['close panels', 'destroy location'])
        self.assertEqual(filters, [])
        filters.extend(['location', 'equipment'])
        filters.remove('equipment')
        self.assertEqual(filters, ['location'])

    def reconcile(self, old, held, releasing=False, current=None, on_release=None):
        calls = []
        events = []
        obj = NS(keyStack=Arr(old), keyPressStack=Arr(), enabled=False, hotKeyFilter_arr=['chat'])

        def dispatch(event):
            events.append(event)
            if on_release:
                on_release(event, obj)
        obj.dispatchEvent = dispatch
        obj.releases = events
        obj.original = lambda: calls.append(1)
        execute(w.fn_hotkey_reconcile('original', releasing=releasing).assemble(), dict(this=obj, Key=NS(isDown=lambda code: code in held, getCode=lambda: current)))
        self.assertEqual(calls, [1])
        self.assertFalse(obj.enabled)
        self.assertEqual(obj.hotKeyFilter_arr, ['chat'])
        return obj

    def test_lost_modifier_keyup(self):
        for stale in ([16, 18], [17, 16], [91, 18]):
            obj = self.reconcile(stale, set())
            self.assertEqual(obj.keyStack, [])

    def test_held_modifiers_preserved(self):
        obj = self.reconcile([16, 17], {16})
        self.assertEqual(obj.keyStack, [16])
        self.assertEqual(get(obj.keyPressStack, 'code16'), 16)

    def test_duplicate_entries_removed(self):
        obj = self.reconcile([16, 16, 82], {16, 82})
        self.assertEqual(obj.keyStack, [16, 82])

    def test_physical_letter_codes_unchanged(self):
        for code in (70, 82, 32):
            self.assertEqual(self.reconcile([16, code], {code}).keyStack, [code])

    def test_lost_shift_release_exits_hand_scroll_before_next_hotkey(self):
        frame = NS(handDrag=True, clicks='camera')

        def release(event, obj):
            self.assertEqual(obj.keyStack, [81])
            if event == {'type': 'KEY_RELEASE', 'code': 16}:
                frame.handDrag = False
                frame.clicks = 'movement'
        obj = self.reconcile([16, 81], {81}, on_release=release)
        self.assertFalse(frame.handDrag)
        self.assertEqual(frame.clicks, 'movement')
        self.assertEqual(obj.releases, [{'type': 'KEY_RELEASE', 'code': 16}])

    def test_duplicate_stale_key_notifies_once(self):
        obj = self.reconcile([16, 16], set())
        self.assertEqual(obj.releases, [{'type': 'KEY_RELEASE', 'code': 16}])

    def test_held_shift_does_not_exit_hand_scroll(self):
        obj = self.reconcile([16, 81], {16, 81})
        self.assertEqual(obj.releases, [])
        self.assertEqual(obj.keyStack, [16, 81])

    def test_current_keyup_is_left_to_original_other_lost_keys_notified(self):
        obj = self.reconcile([16, 18], set(), releasing=True, current=18)
        self.assertEqual(obj.releases, [{'type': 'KEY_RELEASE', 'code': 16}])

    def test_cancel_bar_does_not_use_shot_or_ack(self):
        events = []
        loc = NS(dispatchEvent=events.append)
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={})))
        self.assertEqual(events, [dict(type='moveWalker', id=0)])

    def test_stop_walk_uses_no_fifo_skip(self):
        events = []
        cells = {1: NS(busy=True), 2: NS(busy=False)}
        walker = NS(prevNumPos=1, numPos=1, finishPos=8)

        def stop(pos):
            events.append(('stop', pos))
            walker.numPos = pos
        walker.breakMove = stop
        loc = NS(getWalker=lambda _: walker, getCellFromNumber=cells.get, dispatchEvent=events.append)
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={'pos': 2})))
        self.assertFalse(cells[1].busy)
        self.assertTrue(cells[2].busy)
        self.assertEqual(events[0], ('stop', 2))
        self.assertEqual(walker.finishPos, 2)

    def test_stopped_route_can_be_requested_again_without_cursor_motion(self):
        sent = []
        cells = {1: NS(busy=True), 2: NS(busy=False)}
        walker = NS(prevNumPos=1, numPos=1, finishPos=8)
        walker.breakMove = lambda pos: setattr(walker, 'numPos', pos)
        loc = NS(getWalker=lambda _: walker, getCellFromNumber=cells.get,
                 dispatchEvent=lambda _: None)
        # An accepted reload stops the route at the server cell. The same
        # destination must pass Location.movePlayer's duplicate guard again.
        execute(w.fn_action_cancel().assemble(), dict(this=loc,
                obj=NS(param={'pos': 2})))
        for target in (8, 8):
            if target != walker.numPos and target != walker.finishPos:
                sent.append(target)
                walker.finishPos = target
        self.assertEqual(sent, [8])
        self.assertEqual(walker.numPos, 2)

    def test_bar_only_cancel_does_not_forget_pending_route(self):
        walker = NS(numPos=1, finishPos=8)
        loc = NS(getWalker=lambda _: walker, dispatchEvent=lambda _: None)
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={})))
        self.assertEqual(walker.finishPos, 8)

    def test_medicine_ap_check_uses_selected_item_and_preserves_other_actions(self):
        state = NS(warStatus=True)
        constants = NS(HEAL_ITEM=2, USE_IDLE=1, USE_TARGET=2)
        glob = NS(lol=NS(core=NS(objects=NS(Item=constants),
                               Master=NS(getInstance=lambda: NS(currentLocation=state)))))
        for kind in (1, 2):
            for ap, cost, want in ((5, 4, True), (4, 4, True), (3, 4, False)):
                calls = []
                medicine = NS(rootID=2, getAP=lambda: cost)
                activator = NS(__usedItem=medicine, useType=kind,
                               coolDownBlock=True, gamer=NS(apManager=NS(ap=ap)))
                setattr(activator, '__medicineCanUseOrig', lambda: calls.append('weapon') or False)
                got = execute(w.fn_medicine_can_use().assemble(), dict(this=activator, _global=glob))
                self.assertEqual(got, want)
                self.assertEqual(calls, [])
                self.assertEqual(activator.gamer.apManager.ap, ap)
                self.assertTrue(activator.coolDownBlock)
        state.warStatus = False
        activator.gamer.apManager.ap = 0
        self.assertTrue(execute(w.fn_medicine_can_use().assemble(), dict(this=activator, _global=glob)))
        state.warStatus = True
        for item, kind in ((None, 1), (NS(rootID=0), 4), (medicine, 0)):
            for original_result in (False, True):
                calls = []
                setattr(activator, '__usedItem', item)
                activator.useType = kind
                setattr(activator, '__medicineCanUseOrig', lambda: calls.append('original') or original_result)
                self.assertEqual(execute(w.fn_medicine_can_use().assemble(), dict(this=activator, _global=glob)), original_result)
                self.assertEqual(calls, ['original'])

    def test_hooks_in_injection(self):
        blob = w.injected()
        for name in ('__keysDownOrig', '__keysUpOrig', '__actionInitOrig', '__actionKillOrig', '__actionCancel', '__medicineCanUseOrig'):
            self.assertIn(name.encode(), blob)

    def test_remote_stop_does_not_clear_own_bar(self):
        events = []
        cells = {1: NS(busy=True), 2: NS(busy=False)}
        walker = NS(prevNumPos=1, numPos=1)
        walker.breakMove = lambda pos: setattr(walker, 'numPos', pos)
        loc = NS(getWalker=lambda ident: walker if ident == 42 else None, getCellFromNumber=cells.get, dispatchEvent=events.append)
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={'id': 42, 'pos': 2})))
        self.assertEqual(events, [])
        self.assertEqual(walker.numPos, 2)

    def test_movement_cancel_releases_old_item_latch(self):
        calls = []
        loc = NS(master=NS(gamer=NS(itemActivator=NS(breakAction=lambda: calls.append('release')))), dispatchEvent=lambda event: calls.append(event))
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={'release': 1})))
        self.assertEqual(calls, ['release', dict(type='moveWalker', id=0)])

    def test_started_movement_only_releases_item_without_another_move_event(self):
        # ItemActivator.breakAction clears its interval, useFireArm and
        # coolDownBlock; it does not call releaseAPCost or touch the walker.
        state = NS(ap=25, path=[1, 2, 3], coolDownBlock=True, useFireArm=True)
        events = []
        def release():
            state.coolDownBlock = state.useFireArm = False
        loc = NS(master=NS(gamer=NS(itemActivator=NS(breakAction=release))),
                 dispatchEvent=events.append)
        for _ in range(2):
            execute(w.fn_action_cancel().assemble(), dict(this=loc,
                    obj=NS(param={'moving': 1, 'release': 1})))
        self.assertEqual((state.ap, state.path, events), (25, [1, 2, 3], []))
        self.assertFalse(state.coolDownBlock or state.useFireArm)

    def test_replacement_ack_keeps_original_handler_and_opens_next_request(self):
        obj = NS(coolDownBlock=True)
        calls = []
        setattr(obj, '__actionAckOrig', lambda response: calls.append(response))
        response = NS(param={'res': 0})
        execute(w.fn_action_use_ack().assemble(), dict(this=obj, obj=response))
        self.assertEqual(calls, [response])
        self.assertFalse(obj.coolDownBlock)

    def test_cancel_listener_lifecycle(self):
        calls = []
        handler = lambda obj: None
        loc = NS(XMC=NS(addEventListener=lambda *args: calls.append(('add', args)), removeEventListener=lambda *args: calls.append(('remove', args))))
        loc.orig = lambda: calls.append(('original', ()))
        env = dict(this=loc, _global=NS(__actionCancel=handler, __actionStart=handler))
        execute(w.fn_action_listener('orig').assemble(), env)
        execute(w.fn_action_listener('orig', remove=True).assemble(), env)
        self.assertEqual([c[0] for c in calls], ['original', 'add', 'add', 'remove', 'remove', 'original'])
        self.assertEqual(calls[1][1], calls[3][1])
        self.assertEqual(calls[2][1], calls[4][1])

    def test_confirmed_heal_restores_bar_after_replacement_cancel(self):
        old = NS(name='old medicine')
        accepted = NS(name='accepted medicine')
        state = NS(active=True, item=old)

        def dispatch(event):
            if event['type'] == 'HEAL':
                state.active = True
                state.item = event['param']
        loc = NS(dispatchEvent=lambda event: setattr(state, 'active', False), master=NS(gamer=NS(dispatchEvent=dispatch)))
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={'release': 0})))
        self.assertFalse(state.active)
        factory = NS(getItem=lambda oid: accepted if oid == 'accepted-id' else None)
        glob = NS(lol=NS(core=NS(objects=NS(ItemFactory=factory))))
        execute(w.fn_action_start().assemble(), dict(this=loc, obj=NS(param={'heal_obj': 'accepted-id'}), _global=glob))
        self.assertTrue(state.active)
        self.assertIs(state.item, accepted)

    def test_unknown_heal_item_does_not_start_a_bar(self):
        events = []
        loc = NS(master=NS(gamer=NS(dispatchEvent=events.append)))
        glob = NS(lol=NS(core=NS(objects=NS(ItemFactory=NS(getItem=lambda _: None)))))
        execute(w.fn_action_start().assemble(), dict(this=loc, obj=NS(param={'heal_obj': 'gone'}), _global=glob))
        self.assertEqual(events, [])

    def test_local_heal_attempt_does_not_replace_confirmed_bar(self):
        calls = []
        bar = NS(startTimeBar=lambda value: calls.append(('duration', value)))
        setattr(bar, '__confirmedHealOrig', lambda obj: calls.append(('start', obj.param)))
        execute(w.fn_confirmed_heal_bar().assemble(), dict(this=bar, obj=NS(param='rejected medicine')))
        self.assertEqual(calls, [])
        execute(w.fn_confirmed_heal_bar().assemble(), dict(this=bar, obj=NS(param='accepted medicine', confirmed=True, duration=700)))
        self.assertEqual(calls, [('start', 'accepted medicine'), ('duration', 700)])

    def test_cancelled_aim_lowers_remote_gun_without_touching_own_bar(self):
        walker = NS(behavior='fire_in', burstArr=Arr(['stale']), fireCount=3, __fireCount=3)
        scene = NS(getWalker=lambda ident: walker if ident == 42 else None)
        own_bar = []

        def dispatch(event):
            if event['type'] == 'cancelAim':
                execute(w.fn_scene_cancel_aim().assemble(), dict(this=scene, obj=NS(**event)))
            else:
                own_bar.append(event)
        loc = NS(dispatchEvent=dispatch)
        execute(w.fn_action_cancel().assemble(), dict(this=loc, obj=NS(param={'id': 42, 'stop_aim': 1})))
        self.assertEqual(walker.behavior, 'fire_out')
        self.assertEqual(walker.burstArr, [])
        self.assertEqual(walker.fireCount, 0)
        self.assertEqual(own_bar, [])

    def test_cancelled_aim_does_not_override_running_or_dead_characters(self):
        for behavior in ('run', 'die', 'damage'):
            walker = NS(behavior=behavior)
            execute(w.fn_scene_cancel_aim().assemble(), dict(this=NS(getWalker=lambda _: walker), obj=NS(id=42)))
            self.assertEqual(walker.behavior, behavior)

    def test_ny_hats_use_native_frames_at_name_height(self):
        styles = ("zayac_hat", "sneg_hat", "idea_hat", "moroz_hat", "siski_blyza",
                  "nimb_hat", "crazy_hat", "olen_hat", "chert_hat", "cherep_hat",
                  "krok_hat", None, "plusadin_hat", "yroven_hat", "inlove_hat",
                  "stlamantin_hat", "male_hat", "female_hat")
        actions = w.fn_ny_visual().assemble()
        for frame, style in enumerate(styles, 1):
            events = []
            hat = NS(gotoAndStop=events.append, _xscale=100, _yscale=100)
            def attach(symbol, name, depth):
                events.append((symbol, name, depth))
                return hat
            info = NS(getNextHighestDepth=lambda: 7, attachMovie=attach, info_txt=NS(_y=-30-frame),
                      **{'__nyIcon': NS(removeMovieClip=lambda: events.append('clear'))})
            execute(actions, dict(this=NS(helperObjects={1: info}),
                                  obj=NS(ny=NS(ny_actor=1, ny_style=style or '-'))))
            if style:
                self.assertEqual(events, ['clear', ('NY_mc', '__nyIcon', 7), frame], style)
                self.assertEqual((hat._y, hat._xscale, hat._yscale), (info.info_txt._y, 100, 100))
            else:
                self.assertEqual(events, ['clear'])

    def test_ny_quest_mask_keeps_external_art(self):
        style, centre, bottom = 'helm_Maska_NY_M_LVL_10_Q_mod10Q', 102.5, 66
        loaded = []
        child = NS(loadMovie=loaded.append)
        parent = NS(createEmptyMovieClip=lambda name, depth: child)
        info = NS(getNextHighestDepth=lambda: 7, createEmptyMovieClip=lambda name, depth: parent,
                  **{'__nyIcon': NS(removeMovieClip=lambda: None)})
        emulator = NS(localPath='res/', PATHTYPE=0, WEB=1)
        execute(w.fn_ny_visual().assemble(), dict(
            this=NS(helperObjects={1: info}), obj=NS(ny=NS(ny_actor=1, ny_style=style)),
            lol=NS(services=NS(SSEmulator=emulator))))
        self.assertEqual(loaded, ['res/classes/WearItem/' + style + '/ico.swf'])
        self.assertEqual(parent._xscale, parent._yscale)
        self.assertAlmostEqual(parent._x + centre * parent._xscale / 100, 0, delta=.5)
        self.assertAlmostEqual(parent._y + bottom * parent._yscale / 100, -44, delta=.5)

    def test_boss_phrase_restores_native_format_and_clears_damage(self):
        line = 'Волки! Покажите им, кто здесь хозяин!'
        fmt = NS(color=0xff0000, align='center')
        applied = []
        field = NS(getTextFormat=lambda: fmt, setTextFormat=applied.append, _height=32)
        info = NS(phraseTextField=field, showPhrase=lambda msg, color: self.assertEqual((msg, color), (line, fmt.color)),
                  removePhraseInterval=1)
        execute(w.fn_ny_visual().assemble(), dict(
            this=NS(helperObjects={1: info}), obj=NS(ny=NS(ny_actor=1, ny_line=line, ny_color=fmt.color)),
            _global=NS(clearInterval=lambda i: None, setInterval=lambda *args: 2)))
        self.assertEqual((field.text, applied, field._y, info.removePhraseInterval), (line, [fmt], -94, 2))

    def test_scene_aim_listener_lifecycle(self):
        calls = []
        handler = lambda obj: None
        scene = NS(currentLocation=NS(addEventListener=lambda *a: calls.append(('add', a)), removeEventListener=lambda *a: calls.append(('remove', a))))
        scene.orig = lambda: calls.append(('original', ()))
        visual = lambda obj: None
        env = dict(this=scene, _global=NS(**{'__sceneCancelAim': handler, '__nyVisual': visual}))
        execute(w.fn_scene_action_listener('orig').assemble(), env)
        execute(w.fn_scene_action_listener('orig', remove=True).assemble(), env)
        self.assertEqual([c[0] for c in calls],
                         ['original', 'add', 'add', 'remove', 'remove', 'original'])
        expected = [('nyVisual', scene, visual), ('cancelAim', scene, handler)]
        self.assertEqual([args for _, args in calls[1:3]], expected)
        self.assertEqual([args for _, args in calls[3:5]], expected)


if __name__ == '__main__':
    run_cases(ClientActions)
