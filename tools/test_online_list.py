"""Retired global roster: execute the count-only HUD bytecode without Flash."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from avm_test import execute
import widescreen as w


class CounterOnly(unittest.TestCase):
    def test_hello_advertises_trade_alerts_and_preserves_original_result(self):
        for name in ('hello', 'login'):
            for result in (True, False):
                sent, props = [], {}
                message = dict(name=name, addProp=lambda key, value: props.update({key: value}))
                globals_ = dict(__onlineCount=99)
                def original(value):
                    sent.append(value)
                    return result
                actual = execute(w.fn_online_send().assemble(),
                    dict(mess=message, _global=globals_, this=dict(__onlineSendOrig=original)))
                self.assertEqual(actual, result)
                self.assertEqual(sent, [message])
                self.assertEqual(props, dict(online=1, ny_trade=1) if name == 'hello' else {})
                self.assertEqual(globals_.get('__onlineCount'), None if name == 'hello' else 99)

    def test_push_caches_only_count_and_preserves_notification_dispatch(self):
        for scene in (None, {}, {'name': 'location'}, {'name': 'map'}):
            for kind in ('online', 'other'):
                refreshes, delivered = [], []
                globals_ = dict(__onlineCount=1)
                command = dict(messID=kind, params=dict(count=12, names=['HiddenPlayer']))
                execute(w.fn_online_notification().assemble(), dict(
                    cmd=command, _global=globals_, __onlineRefresh=lambda ui: refreshes.append(ui),
                    lol=dict(core=dict(SceneShifter=dict(_ref=dict(currentScene=scene)))),
                    this=dict(__onlineNotifyOrig=lambda cmd: delivered.append(cmd))))
                self.assertEqual(delivered, [command])
                self.assertEqual(globals_, dict(__onlineCount=12 if kind == 'online' else 1))
                self.assertEqual(refreshes, [scene] if kind == 'online' else [])

    def test_panel_keeps_count_geometry_tooltip_and_no_click_or_arrow(self):
        def clip():
            obj = {}
            def child(name, depth):
                obj[name] = clip()
                return obj[name]
            def field(name, *args):
                obj[name] = dict(setNewTextFormat=lambda fmt: None)
            obj.update(createEmptyMovieClip=child, createTextField=field,
                       getNextHighestDepth=lambda: 1, attachBitmap=lambda *args: None)
            return obj

        for width in (960, 1440, 2560):
            for count in (0, 9, 10, 999, 1000):
                ui, fills, hints = clip(), [], []
                env = dict(ui=ui, w=width, _global=dict(__onlineCount=count, __onlineBitmap='original',
                    TextFormat=lambda: {}), String=str, Math=dict(round=round),
                    lol=dict(gpui=dict(HintManager=dict(showHint=lambda *args: hints.append('show'),
                                                       closeHint=lambda: hints.append('close')))),
                    __onlineArt=lambda host: {}, __wideFill=lambda *args: fills.append(args))
                env['__onlineRefresh'] = lambda ui: execute(w.fn_online_refresh().assemble(), dict(env, ui=ui))
                execute(w.fn_online_panel().assemble(), env)
                panel = ui['__onlinePanel']
                self.assertEqual(panel['label']['text'], count)
                self.assertEqual(panel['hintTitle_str'], 'Игроков в сети: ' + str(count))
                self.assertFalse(panel['useHandCursor'])
                self.assertFalse({'onPress', 'onRelease', 'arrow'} & panel.keys())
                self.assertEqual(panel['_y'], 0 if width < w.ONLINE_INLINE_MIN else 21)
                self.assertEqual(panel['_x'] + panel['__w'], width - w.ONLINE_RIGHT)
                self.assertTrue(fills)
                self.assertIn('onRollOver', panel)
                panel['_ymouse'] = 5
                panel['onRollOver'].invoke(panel, [])
                panel['onUnload'].invoke(panel, [])
                self.assertEqual(hints, ['show', 'close'])
                self.assertFalse(panel['__hover'])

    def test_no_roster_handlers_are_emitted(self):
        code = w.injected()
        for name in ('__onlineNames', '__onlineToggle', '__onlineShow', '__onlinePick',
                     '__onlineWatch', '__onlineOpen'):
            self.assertNotIn(name.encode(), code)
        self.assertIn(b'__onlinePanel', code)
        self.assertIn(b'__onlineCount', code)


if __name__ == '__main__':
    unittest.main()
