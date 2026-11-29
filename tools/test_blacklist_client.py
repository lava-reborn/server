"""Compiled AVM1 blacklist replies and sender-only private delivery notices."""
import unittest

import widescreen as w
from avm_test import Arr, Function
from blacklist_client import patches


class BlacklistClient(unittest.TestCase):
    def setUp(self):
        self.env = dict(_global={})
        spec = patches(w.Asm, w.UNDEF)
        self.methods = {name: Function(params, body.assemble(), self.env)
                        for name, params, body in spec['methods']}
        self.methods.update({name: Function(params, body.assemble(), self.env)
                             for _, name, _, params, body in spec['wraps']})

    def test_blocked_delivery_uses_immutable_peer_and_does_not_echo_outgoing_text(self):
        calls, events, native = [], [], []
        chat = dict(sendWithName='Wrong mutable peer', newMessage=lambda *args: calls.append(args),
                    dispatchEvent=lambda obj: events.append(obj),
                    findTerminators=lambda text: dict(index=None),
                    __blDeliveryOrig=lambda obj: native.append(obj))
        self.methods['delivery'].invoke(chat, [dict(param=dict(res=9, blocked=1),
            data=dict(to='Recipient', mess='Must not appear in chat'))])
        self.assertEqual(calls, [(-1, 'events', 'Recipient',
            '<b>Сервер:</b> Персонаж ограничил список людей, которые могут ему писать.')])
        self.assertEqual(events, [dict(type='deliver')])
        self.assertEqual(native, [])

    def test_later_fragments_do_not_repeat_denial_notice(self):
        calls, events = [], []
        chat = dict(newMessage=lambda *args: calls.append(args),
                    dispatchEvent=lambda obj: events.append(obj),
                    findTerminators=lambda text: dict(index=1))
        self.methods['delivery'].invoke(chat, [dict(param=dict(res=9, blocked=1),
            data=dict(to='Recipient', mess='^1L^later'))])
        self.assertEqual(calls, [])
        self.assertEqual(len(events), 1)

    def test_unblocked_delivery_keeps_native_ack_chain(self):
        seen = []
        obj = dict(param=dict(res=0), data=dict(to='Peer', mess='Allowed'))
        self.methods['delivery'].invoke(dict(__blDeliveryOrig=lambda value: seen.append(value)), [obj])
        self.assertEqual(seen, [obj])

    def test_snapshot_is_applied_only_when_complete_and_stale_requests_are_ignored(self):
        draws = []
        panel = dict(__blRequest=3, __blPending=True, __blRows=Arr(),
                     __blDraw=lambda: draws.append(True))
        receive = self.methods['__blReply']
        receive.invoke(panel, [dict(param=dict(req=2, phase=0, text='Stale'))])
        self.assertNotIn('__blIncoming', panel)
        receive.invoke(panel, [dict(param=dict(req=3, phase=0, text=''))])
        receive.invoke(panel, [dict(param=dict(req=3, phase=1, nick='Peer', public=1, private=0))])
        self.assertEqual(draws, [])
        receive.invoke(panel, [dict(param=dict(req=3, phase=2))])
        self.assertFalse(panel['__blPending'])
        self.assertEqual(panel['__blRows'], [dict(nick='Peer', public=1, private=0)])
        self.assertEqual(draws, [True])


if __name__ == '__main__':
    unittest.main()
