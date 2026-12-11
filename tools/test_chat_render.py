"""Execute emitted chat rendering bytecode; no Flash process."""
from pathlib import Path
from html.parser import HTMLParser
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from testkit import run_cases
from chat_render import patches
import widescreen as w


class Message(str):
    def substr(self, start, count=None):
        return self[start:] if count is None else self[start:start+count]


class Output(dict):
    def __init__(self):
        super().__init__(scroll=0, maxscroll=2501)
        self.writes = 0

    def __setitem__(self, key, value):
        if key == 'htmlText':
            self.writes += 1
        return super().__setitem__(key, value)


class StyledText(HTMLParser):
    """Strict tag nesting and the emphasis active for each text fragment."""
    def __init__(self):
        super().__init__()
        self.stack, self.fragments = [], []

    def handle_starttag(self, tag, attrs):
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            raise AssertionError('Crossed HTML tags: %r closes %s' % (self.stack, tag))
        self.stack.pop()

    def handle_data(self, text):
        self.fragments.append((text, 'b' in self.stack, 'i' in self.stack))


class ChatRender(unittest.TestCase):
    def test_plain_string_messages_keep_emitted_escape_split_and_join(self):
        rows = Arr([dict(mess='<font><!-- &', name='Other', fromID=1,
                         group=2, time='12:00')])
        output = self.render(rows)
        parsed = StyledText()
        parsed.feed(output['htmlText'])
        self.assertEqual(parsed.stack, [])
        self.assertIn('<font><!-- &', ''.join(text for text, _, _ in parsed.fragments))
        self.assertNotIn('<font>', output['htmlText'])
        self.assertEqual(output.writes, 1)

    def render(self, rows, limit=100):
        settings = dict(NUMBER_OF_MESSAGE=1, SHOW_TIME_IN_CHAT=2,
                        getSetting=lambda key: limit if key == 1 else True)
        env = dict(Number=float, lol=dict(gpui=dict(UserSettings=settings), core=dict(Chat=dict(
            CHAT_TRADE_CHANNEL=4, CHAT_HELP_CHANNEL=5, CHAT_WORLD_CHANNEL=6, CHAT_PRIVATE_CHANNEL=-1))))
        _path, _method, _keep, args, body = patches(w.Asm, w.UNDEF)['wraps'][0]
        output = Output()
        ui = dict(chatOutput=output, master=dict(playerRegister=dict(gamer=dict(playerInfo=dict(name='Me'))),
                                                gamer=dict(playerInfo=dict(name='Me'))), getName=lambda peer: 'Peer')
        Function(args, body.assemble(), env).invoke(ui, [rows, 0])
        return output

    def test_one_layout_for_many_messages_and_native_history_limit(self):
        rows = Arr(dict(mess=Message('hello'), name='Other', fromID=1, group=0, time='12:00') for _ in range(100))
        output = self.render(rows, 30)
        self.assertEqual(len(rows), 30)
        self.assertEqual(output.writes, 1)
        self.assertEqual(output['htmlText'].count('hello'), 30)
        self.assertEqual(output['htmlText'].count('\r'), 30)
        self.assertEqual(output['scroll'], output['maxscroll'])

    def test_player_markup_cannot_hide_following_clan_messages(self):
        rows = Arr([
            dict(mess=Message('<font color="#ffffff"><!-- &lt;b&gt;'), name='Other', fromID=1, group=2, time='12:00'),
            dict(mess=Message('new clan message'), name='Other', fromID=1, group=2, time='12:01'),
        ])
        output = self.render(rows)
        parsed = StyledText()
        parsed.feed(output['htmlText'])
        self.assertEqual(parsed.stack, [])
        plain = ''.join(text for text, _, _ in parsed.fragments)
        self.assertIn(rows[0]['mess'], plain)
        self.assertIn('new clan message', plain)
        self.assertNotIn('<font color="#ffffff">', output['htmlText'])
        self.assertEqual(output.writes, 1)

    def test_saved_string_limit_and_corrupt_settings_stay_bounded(self):
        for limit, expected in (('5', 5), (float('nan'), 50), (None, 50), (0, 50), (100000, 50)):
            with self.subTest(limit=limit):
                rows = Arr(dict(mess=Message('hello'), name='Other', fromID=1, group=2, time='12:00') for _ in range(60))
                output = self.render(rows, limit)
                self.assertEqual(len(rows), expected)
                self.assertEqual(output['scroll'], output['maxscroll'])

    def test_private_events_and_offline_links_keep_native_routing(self):
        rows = Arr([dict(mess=Message('secret'), name='Other', fromID=1, group=-1, withID=2, time='12:00'),
                    dict(mess=Message('movement blocked'), fromID='events', time='12:01'),
                    dict(mess=Message('offline'), fromID='server', time='12:02')])
        output = self.render(rows)
        self.assertEqual(output.writes, 1)
        self.assertIn('asfunction:selectPrivateUserNick,Peer', output['htmlText'])
        self.assertIn('asfunction:goToMailInterface', output['htmlText'])
        self.assertIn('12:01 movement blocked', output['htmlText'])
        self.assertNotIn('[events]', output['htmlText'])
        parsed = StyledText()
        parsed.feed(output['htmlText'])
        self.assertEqual(parsed.stack, [])
        self.assertTrue(any('secret' in text and not bold and not italic
                            for text, bold, italic in parsed.fragments))
        plain = ''.join(text for text, bold, italic in parsed.fragments if not bold and not italic)
        self.assertIn('movement blocked', plain)
        self.assertIn('Персонаж находится в офлайне.', plain)

    def test_private_headers_do_not_style_bodies_timestamps_or_following_rows(self):
        rows = Arr([
            dict(mess=Message('incoming-body'), name='Other', fromID=1, group=-1, time='21:17'),
            dict(mess=Message('outgoing-body'), name='Me', fromID=2, group=-1, to_name='Other', time='21:18'),
            dict(mess=Message('public-body'), name='Other', fromID=1, group=0, time='21:19'),
            dict(mess=Message('to Me: addressed-body'), name='Other', fromID=1, group=0, time='21:20'),
            dict(mess=Message('clan-body'), name='Other', fromID=1, group=2, time='21:21'),
            dict(mess=Message('trade-body'), fromID='server', group=4, time='21:22'),
            dict(mess=Message('help-body'), fromID='server', group=5, time='21:23'),
            dict(mess=Message('world-body'), fromID='server', group=6, time='21:24'),
            dict(mess=Message('event-body'), fromID='events', time='21:25'),
            dict(mess=Message('<b>native-event-body</b>'), fromID='events', time='21:26'),
            dict(mess=Message('last-body'), name='Other', fromID=1, group=-1, withID=2, time='21:27'),
        ])
        output = self.render(rows)
        parsed = StyledText()
        parsed.feed(output['htmlText'])
        self.assertEqual(parsed.stack, [])
        self.assertEqual(output.writes, 1)
        self.assertEqual(output['htmlText'].count('\r'), len(rows))
        plain = ''.join(text for text, bold, italic in parsed.fragments if not bold and not italic)
        body = ''.join(text for text, bold, italic in parsed.fragments if bold and not italic)
        for token in ('incoming-body', 'outgoing-body', 'last-body'):
            self.assertIn(token, plain)
            self.assertNotIn(token, body)
        for token in ('public-body', 'addressed-body', 'clan-body', 'trade-body', 'help-body', 'world-body'):
            self.assertIn(token, plain)
            self.assertNotIn(token, body)
        for row in rows:
            self.assertIn(row['time'], plain)
        self.assertIn('event-body', plain)
        self.assertIn(('native-event-body', True, False), parsed.fragments)
        self.assertIn(('to Me:', True, True), parsed.fragments)
        self.assertEqual([text for text, bold, italic in parsed.fragments if italic], ['to Me:'])
        headers = [text for text, bold, italic in parsed.fragments if bold and not italic]
        self.assertIn('[Other] private [Me]:', headers)
        self.assertIn('[Me] private [Other]', headers)
        self.assertIn('[Other]:', headers)


if __name__ == '__main__':
    run_cases(ChatRender)
