"""Compiled AVM1 blacklist replies and sender-only private delivery notices."""
import unittest

import widescreen as w
from avm_test import Arr, Function
from blacklist_client import patches, artwork


class BlacklistClient(unittest.TestCase):
    def test_artwork_leaves_non_settings_swf_container_unchanged(self):
        tags = [(56, b'\x01\x00\x02\x00fixtureIcon\x00', False), (0, b'', False)]
        before = list(tags)
        self.assertIs(artwork(tags), tags)
        self.assertEqual(tags, before)

    def setUp(self):
        self.env = dict(_global={}, String=str)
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

    def test_own_restriction_has_its_own_sender_only_notice(self):
        calls, events, native = [], [], []
        chat = dict(sendWithName='Wrong mutable peer', newMessage=lambda *args:calls.append(args),
                    dispatchEvent=lambda obj:events.append(obj),
                    findTerminators=lambda text:dict(index=0),
                    __blDeliveryOrig=lambda obj:native.append(obj))
        self.methods['delivery'].invoke(chat, [dict(param=dict(res=9, blocked=1, own=1),
            data=dict(to='Recipient', mess='Do not echo'))])
        self.assertEqual(calls, [(-1, 'events', 'Recipient',
            '<b>Сервер:</b> Вы ограничили личные сообщения персонажу, которому хотите написать.')])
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


    def test_checkbox_controller_sends_independent_public_and_private_flags(self):
        for public in (False, True):
            for private in (False, True):
                with self.subTest(public=public, private=private):
                    calls = []
                    row = dict(nick='Peer', publicBox=dict(toggled=public),
                               privateBox=dict(toggled=private))
                    panel = dict(__blSend=lambda *args:calls.append(args))
                    self.methods['__blToggle'].invoke(panel, [dict(target=dict(__blRow=row))])
                    self.assertEqual(calls, [('set', 'Peer', int(public), int(private))])

    def test_compiled_rows_attach_the_same_native_checkbox_as_other_settings(self):
        attached = []
        def attach(linkage, name, depth):
            attached.append((linkage, name))
            return dict(addEventListener=lambda *args:None)
        host = dict(attachMovie=attach, getNextHighestDepth=lambda:1,
                    lineStyle=lambda *args:None, moveTo=lambda *args:None,
                    lineTo=lambda *args:None)
        self.env['_global'].update(__blText=lambda *args:None, __blButton=lambda *args:dict())
        row = dict(nick='Peer', public=1, private=0)
        panel = dict(__blPageActive=True, __blRows=Arr([row]), __blPending=False,
                     __blBusy=lambda *args:None, __blStatus='',
                     scrollPan=dict(fillContent=lambda:None, content=host,
                                    setPosition=lambda *args:None, chekSize=lambda:None))
        self.methods['__blDraw'].invoke(panel, [])
        self.assertEqual(attached, [('checkBox', 'public0'), ('checkBox', 'private0')])
        self.assertTrue(row['publicBox']['toggled'])
        self.assertFalse(row['privateBox']['toggled'])


    def test_native_window_contains_four_tabs_without_rescaling_the_old_three(self):
        created, resized = {}, []
        def attach(linkage, name, depth):
            created[name] = dict(_width=56 if linkage=='__blBookmark' else 135,
                                 _height=40 if linkage=='__blBookmark' else 17,
                                 addEventListener=lambda *args:None)
            panel[name] = created[name]
            return created[name]
        window = dict(closeBtn_mc=dict(_width=15), resize=lambda:resized.append(True))
        panel = dict(__blInitOrig=lambda:None, attachMovie=attach, getNextHighestDepth=lambda:100,
                     _x=0, _parent=dict(_parent=window),
                     bg=dict(_x=8, _width=480.0013, getDepth=lambda:60),
                     default_btn=dict(_x=131), close_btn=dict(_x=281),
                     scrollPan=dict(setSize=lambda *args:None))
        original = {}
        for i,x in ((0,43),(1,317),(2,180)):
            panel['bookmark%d_mc'%i] = dict(_x=x,_y=0,_width=146,_height=40,
                                           _xscale=100,_yscale=100,getDepth=lambda:27)
            panel['bookmark%d_btn'%i] = dict(_x=x,_y=1,_width=135,_height=17,
                                            _xscale=100,_yscale=100)
            for suffix in ('mc','btn'):
                key='bookmark%d_%s'%(i,suffix)
                original[key]=panel[key].copy()
        flag=dict(setFlag=lambda *args:None)
        filters={key:flag for key in ('defaultFilter','locFilter','gmapFilter','cwFilter','deadFilter')}
        lol=dict(gpui=dict(controls=dict(ToggleButton=object,GPUIButton=object)),
                 server=dict(XMLConnection=dict(getInstance=lambda:dict(addEventListener=lambda *args:None)),
                             filters=dict(FilterManager=dict(getInstance=lambda:filters))))
        init=self.methods['init']
        init.closure.update(lol=lol,Math=dict(round=round),Object=dict(registerClass=lambda *args:None))
        self.env['_global']['__blWideSkin']=lambda *args:dict(dispose=lambda:None)
        init.invoke(panel,[])
        for key,value in original.items():
            self.assertEqual(panel[key],value,key)
        tab,hit=created['bookmark3_mc'],created['bookmark3_btn']
        self.assertEqual(tab['_x'],hit['_x'])
        self.assertEqual(tab['_width'],hit['_width'])
        self.assertLess(tab['_x']+tab['_width'],window['closeBtn_mc']['_x'])
        self.assertLess(window['closeBtn_mc']['_x']+15,panel['bg']['_x']+panel['bg']['_width']+1)
        self.assertEqual(resized,[True])


if __name__ == '__main__':
    unittest.main()
