"""Execute emitted Trophy UI AVM1 bytecode; this is not a Flash render test."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from testkit import run_cases
from trophy_client import patches
import widescreen as w


class Text(str):
    def toUpperCase(self):
        return Text(self.upper())


class Rows(Arr):
    def slice(self):
        return Rows(self)

    def sortOn(self, field):
        self.sort(key=lambda row: str(row.get(field)))


class Item:
    def __init__(self, number, name=None):
        self.id = number
        self.data = dict(name='Ухо', v_name=name or 'Victim' + str(number),
                         v_lvl=10 + number, v_clan='Clan', time=str(number))

    def getProp(self, key):
        value = self.data.get(key)
        return Text(value) if isinstance(value, str) else value


class TrophyClient(unittest.TestCase):
    def setUp(self):
        self.env = dict(_global={}, String=lambda value: Text('undefined' if value is None else str(value)))
        feature = patches(w.Asm, w.UNDEF)
        for name, args, body in feature['globals']:
            self.env['_global'][name] = Function(args, body.assemble(), self.env)
        self.wraps = {method: Function(args, body.assemble(), self.env)
                      for _path, method, _keep, args, body in feature['wraps']}

    def call(self, method, owner, *args):
        return self.wraps[method].invoke(owner, args)

    def panel(self, items):
        panel = dict(items=list(items), creates=0, builds=0, unselects=0, scroll_checks=0,
                     sortTrophyList_arr=None, search_txt=dict(text=Text('')),
                     cancelSearch_btn=dict(_visible=False), publicTrophyList_arr=Rows())
        def native(_obj=None):
            panel['builds'] += 1
            panel['sortTrophyList_arr'] = Rows()
            for i, item in enumerate(panel['items']):
                card = dict(item=item, _visible=True, _x=(i % 3) * 170, _y=(i // 3) * 85,
                            listeners=('doubleClick', 'startDragNDrop', 'selectTrophy'))
                panel['sortTrophyList_arr'].append(dict(trophy_mc=card))
                panel['creates'] += 1
        def scroll():
            panel['scroll_checks'] += 1
            visible = [r['trophy_mc'] for r in panel['sortTrophyList_arr'] if r['trophy_mc']['_visible']]
            panel['rendered_height'] = max((c['_y'] + 85 for c in visible), default=0)
        def unselect():
            panel['unselects'] += 1
        panel.update(__trListOrig=native, setTrophyList=self.wraps['setTrophyList'],
                     trophyListPan=dict(chekSize=scroll), unselect=unselect)
        self.call('setTrophyList', panel)
        return panel

    def search(self, panel, text):
        panel['search_txt']['text'] = Text(text)
        self.call('search', panel)

    def visible(self, panel):
        return [r['trophy_mc']['item'].id for r in panel['sortTrophyList_arr'] if r['trophy_mc']['_visible']]

    def test_search_clear_sort_delete_and_reopen_keep_all_remaining_entries(self):
        items = [Item(3), Item(1), Item(2)]
        panel = self.panel(items)
        original = {r['trophy_mc']['item'].id: r['trophy_mc'] for r in panel['sortTrophyList_arr']}
        self.search(panel, 'victim2')
        self.assertEqual(self.visible(panel), [2])
        self.search(panel, '')
        self.assertEqual(self.visible(panel), [3, 1, 2])
        self.call('sortBy', panel, dict(target=dict(data='v_name')), None)
        self.assertEqual(self.visible(panel), [1, 2, 3])
        self.assertTrue(all(original[r['trophy_mc']['item'].id] is r['trophy_mc'] for r in panel['sortTrophyList_arr']))
        self.assertEqual((panel['creates'], panel['builds']), (3, 1))
        panel['items'].remove(items[1])
        self.call('setTrophyList', panel)  # Native deleteTrophyAck mutation rebuild.
        self.search(panel, 'Victim1')
        self.assertEqual(self.visible(panel), [])
        self.search(panel, '')
        self.assertEqual(self.visible(panel), [3, 2])
        reopened = self.panel(panel['items'])
        self.search(reopened, '')
        self.assertEqual(self.visible(reopened), [3, 2])
        self.assertEqual((reopened['creates'], reopened['builds']), (2, 1))

    def test_empty_collection_and_repeated_empty_search_do_not_rebuild(self):
        panel = self.panel([])
        for text in ('', 'x', 'abc', ''):
            self.search(panel, text)
            self.call('sortBy', panel, None, 'v_name')
        self.assertEqual((panel['creates'], panel['builds']), (0, 1))
        self.assertEqual(self.visible(panel), [])

    def test_missing_dynamic_fields_and_late_info_refresh_the_same_cards(self):
        item = Item(1)
        item.data = {}
        panel = self.panel([item])
        card = panel['sortTrophyList_arr'][0]['trophy_mc']
        self.search(panel, 'later')
        self.assertEqual(self.visible(panel), [])
        item.data.update(name='Скальп', v_name='LaterName', v_lvl=12, v_clan='Clan', time='12')
        self.search(panel, 'LATER')
        self.assertEqual(self.visible(panel), [1])
        row = panel['sortTrophyList_arr'][0]
        self.assertEqual((row['type'], row['v_name'], row['v_lvl']), ('Скальп', 'LaterName', 12))
        self.assertIs(row['trophy_mc'], card)
        self.assertEqual(panel['creates'], 1)

    def test_four_sort_keys_keep_native_slot_identity_and_scroll_bounds(self):
        items = [Item(i) for i in range(8, 0, -1)]
        panel = self.panel(items)
        public = [dict(data=i, item='public' + str(i)) for i in range(12)]
        panel['publicTrophyList_arr'] = deepcopy(public)
        for field in ('type', 'v_name', 'v_lvl', 'time'):
            self.call('sortBy', panel, None, field)
            for i, row in enumerate(panel['sortTrophyList_arr']):
                card = row['trophy_mc']
                self.assertEqual((card['_x'], card['_y']), ((i % 3) * 170, (i // 3) * 85))
                self.assertIn(card['item'], items)
                self.assertEqual(card['listeners'], ('doubleClick', 'startDragNDrop', 'selectTrophy'))
            self.assertEqual(panel['rendered_height'], 255)
        self.search(panel, 'Victim1')
        self.assertEqual(panel['rendered_height'], 85)
        self.call('sortBy', panel, None, 'time')
        self.assertEqual(panel['rendered_height'], 255)
        self.assertEqual(panel['publicTrophyList_arr'], public)
        self.assertEqual(panel['creates'], 8)

    def test_search_keeps_native_order_after_sort_and_has_case_insensitive_cyrillic(self):
        panel = self.panel([Item(3, 'Игрок'), Item(1, 'Другой'), Item(2, 'Игрок')])
        self.call('sortBy', panel, None, 'v_name')
        self.search(panel, 'ИГРОК')
        self.assertEqual(self.visible(panel), [3, 2])
        self.search(panel, '')
        self.assertEqual(self.visible(panel), [3, 1, 2])
        self.assertEqual(panel['creates'], 3)

    def test_many_search_edits_and_sorts_create_no_additional_movieclips(self):
        panel = self.panel([Item(i) for i in range(120)])
        for text in ('v', 'vi', 'vic', 'vict', 'victi', 'victim', 'victim1', '', 'none', ''):
            self.search(panel, text)
        for field in ('type', 'v_name', 'v_lvl', 'time'):
            self.call('sortBy', panel, None, field)
        self.assertEqual((panel['creates'], panel['builds']), (120, 1))
        self.assertEqual(len(panel['items']), 120)

    def manager(self, registry, calls):
        manager = dict()
        def handler(frame):
            calls.append(('event', frame))
        def remove(event, obj, callback):
            registry[:] = [r for r in registry if not (r[0] == event and r[1] is obj and r[2] is callback)]
        def add(event, obj, callback):
            remove(event, obj, callback)
            registry.append((event, obj, callback))
        manager.update(ss_upd=handler, XMC=dict(addEventListener=add, removeEventListener=remove),
                       __trOpenOrig=lambda: calls.append('native-open'),
                       __trCloseOrig=lambda: calls.append('native-close'),
                       __trSessionAckOrig=lambda obj: calls.append(('session-ack', obj)),
                       __trRequestAckOrig=lambda obj: calls.append(('request-ack', obj)))
        add('ss_upd', manager, handler)  # Native constructor subscription.
        return manager

    def test_repeated_open_close_releases_global_listener_and_reopen_is_idempotent(self):
        registry, calls = [], []
        for _ in range(4):
            manager = self.manager(registry, calls)
            self.call('createSession', manager)
            self.assertEqual(len(registry), 1)
            self.call('closeSession', manager)
            self.assertEqual(registry, [])
        self.call('createSession', manager)
        self.assertEqual(len(registry), 1)
        self.call('closeSession', manager)
        self.assertEqual(registry, [])
        self.assertEqual(calls.count('native-open'), 5)
        self.assertEqual(calls.count('native-close'), 5)

    def test_closed_pending_replies_are_consumed_without_new_requests_or_card_creation(self):
        registry, calls = [], []
        old = self.manager(registry, calls)
        self.call('createSession', old)
        self.call('closeSession', old)
        frame = dict(param=dict(res=0, o_list=['old']))
        self.call('createSessionAck', old, frame)
        self.call('requestTrophyAck', old, frame)
        self.assertEqual(calls, ['native-open', 'native-close'])
        fresh = self.manager(registry, calls)
        self.call('createSession', fresh)
        self.call('createSessionAck', fresh, frame)
        self.call('requestTrophyAck', fresh, frame)
        self.assertEqual(calls[-2:], [('session-ack', frame), ('request-ack', frame)])
        self.assertEqual(len(registry), 1)
        registry[0][2]('public slot')
        self.assertEqual(calls[-1], ('event', 'public slot'))

    def test_shipped_wrappers_preserve_native_protocol_and_do_not_wrap_item_factory(self):
        feature = patches(w.Asm, w.UNDEF)
        for path, method, keep, _args, _body in feature['wraps']:
            source = Path(__file__).resolve().parents[1] / 'recon' / 'as-src' / 'lol' / Path(*path).with_suffix('.as')
            self.assertIn('function ' + method + '(', source.read_text(encoding='utf-8'))
            self.assertNotEqual(path, ('core', 'objects', 'ItemFactory'))
        payload = w.injected()
        for marker in ('__trIndex', '__trListOrig', '__trSortOrig', '__trSearchOrig',
                       '__trOpenOrig', '__trCloseOrig', '__trSessionAckOrig', '__trRequestAckOrig'):
            self.assertIn(marker.encode(), payload)
        own = b''.join(body.assemble() for *_args, body in feature['wraps'])
        self.assertNotIn(b'skipCall', own)
        self.assertNotIn(b'callCount', own)
        self.assertNotIn(b'ss_get_di', own)


if __name__ == '__main__':
    run_cases(TrophyClient)
