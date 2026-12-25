"""Execute the compiled quest-window lifecycle without replacing its queue."""
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import widescreen as w
from avm_test import Arr, Function
from quest_window_client import patches
from testkit import run_cases


class QuestWindow(unittest.TestCase):
    def test_hand_in_refusals_use_quest_messages_and_keep_quest_and_queue(self):
        reports, removed, events, shown, native = [], [], [], [], []
        equipment = dict(removeEventListener=lambda *args: removed.append(args))
        env = dict(lol=dict(core=dict(Master=dict(getInstance=lambda: dict(gamer=dict(equipment=equipment))),
                                     quests=dict(QuestEvent=dict(UPDATE='update')),
                                     SceneShifter=dict(newServiceMessage=lambda text, kind: reports.append(text))),
                            gpui=dict(ServiceMessage=dict(QUEST_MESSAGE='quest'))))
        spec = next(row for row in patches(w.Asm, w.UNDEF)['wraps']
                    if row[0] == ('core','quests','QuestInspector') and row[1] == 'takeAck')
        callback = Function(spec[3], spec[4].assemble(), env)
        queue, active = Arr([dict(q_type=888)]), {17: dict(typeID=888)}
        inspector = dict(currentQuests=active, callStack=queue, closedQuest=887,
                         getRewardItem='reward-listener', showRewardMessage=lambda: shown.append(1),
                         dispatchEvent=events.append, __qwHandInAckOrig=lambda obj: native.append(obj))
        for code in (1, 2, 3, 4, 21, 27, 38, 44):
            callback.invoke(inspector, [dict(param=dict(res=code), data=17)])
            self.assertEqual('ежедневных' in reports[-1], code == 44)
            self.assertNotIn('Аккаунт', reports[-1])
            self.assertIs(inspector['currentQuests'], active)
            self.assertIn(17, active)
            self.assertIs(inspector['callStack'], queue)
            self.assertEqual(events[-1], dict(type='update', handInFailed=True))
        self.assertEqual(native, [])
        self.assertEqual(len(removed), 8)
        self.assertFalse(shown)
        success = dict(param=dict(res=0), data=17)
        callback.invoke(inspector, [success])
        self.assertEqual(native, [success])
        self.assertEqual(len(reports), 8)
        detail = 'В бункер могут войти не больше 5 бойцов.'
        callback.invoke(inspector, [dict(param=dict(res=3, loot_error=detail), data=17)])
        self.assertEqual(reports[-1], detail)

    def test_global_login_error_report_is_suppressed_only_for_pending_quest_writes(self):
        native = []
        handler = object()
        inspector = dict(takeAck=handler)
        head = dict(handler=inspector, handlerFunc=handler)
        queue = Arr([head])
        stacks = dict(cmdAck=dict(commandList=queue))
        env = dict(lol=dict(server=dict(XMLCCallStack=dict(callList=stacks)),
                            core=dict(quests=dict(QuestInspector=dict(sInstance=inspector)))))
        spec = next(row for row in patches(w.Asm, w.UNDEF)['wraps']
                    if row[0] == ('utils','ErrorReport'))
        callback = Function(spec[3], spec[4].assemble(), env)
        reporter = dict(event='cmdAck', __qwGlobalErrorOrig=native.append)
        failed = dict(param=dict(res=4))
        callback.invoke(reporter, [failed])
        self.assertEqual(native, [])
        self.assertEqual(list(queue), [head])
        inspector['getAck'] = object()
        queue[0] = dict(handler=inspector, handlerFunc=inspector['getAck'])
        for code in range(1, 6):
            callback.invoke(reporter, [dict(param=dict(res=code))])
        self.assertFalse(native)
        callback.invoke(reporter, [dict(param=dict(res=21))])
        self.assertEqual(native.pop()['param']['res'], 21)
        for change in (dict(handler=object()), dict(handlerFunc=object())):
            queue[0] = dict(head, **change)
            callback.invoke(reporter, [failed])
        queue.clear()
        callback.invoke(reporter, [failed])
        self.assertEqual(native, [failed] * 3)
        transfer = object()
        queue.append(dict(handler=dict(transferAck=transfer), handlerFunc=transfer))
        for code in (3, 17):
            callback.invoke(reporter, [dict(param=dict(res=code, ny_reason='Подтвердите покупку.'))])
        self.assertEqual(native, [failed] * 3)
        self.assertEqual(len(queue), 1)
        queue.clear()
        native.clear()
        for code in (12, 17, 4):
            callback.invoke(reporter, [dict(param=dict(res=code, attack_retry=1))])
            callback.invoke(reporter, [dict(param=dict(res=code))])
        self.assertEqual([x['param']['res'] for x in native], [12, 17, 4, 4])
        self.assertFalse(queue)

    def test_game_refusals_do_not_replace_login_or_local_timeouts(self):
        native, reports = [], []
        master = dict(currentState='login')
        states = dict(getInstance=lambda: master, LOCAL_STATE='loc', GLOBAL_STATE='map')
        env = dict(lol=dict(server=dict(XMLCCallStack=dict(callList={})),
                            core=dict(Master=states, quests=dict(QuestInspector={}))))
        spec = next(row for row in patches(w.Asm, w.UNDEF)['wraps']
                    if row[0] == ('utils','ErrorReport'))
        callback = Function(spec[3], spec[4].assemble(), env)
        reporter = dict(event='cmdAck', __qwGlobalErrorOrig=native.append)
        timeout = dict(param=dict(res=3))
        reply = dict(type='cmdAck', param=dict(res=3))
        callback.invoke(reporter, [reply])
        master['currentState'] = 'loc'
        callback.invoke(reporter, [timeout])
        reporter['__qwGlobalErrorOrig'] = dict(apply=lambda view, args: reports.append(view))
        callback.invoke(reporter, [dict(param=dict(res=3, loot_error='Предмет недоступен.'))])
        callback.invoke(reporter, [reply])
        callback.invoke(reporter, [dict(param=dict(res=3, ny_reason='Подтвердите использование.'))])
        self.assertEqual(reports[2]['reportList'][3]['text'], 'Подтвердите использование.')
        self.assertEqual(native, [reply, timeout])
        self.assertEqual(reports[1]['reportList'][3]['text'], 'Сейчас это действие недоступно.')
        self.assertEqual(reports[0]['reportList'][3], dict(text='Предмет недоступен.', viewType='up'))

    def test_failed_hand_in_restores_panel_listener_without_a_success_message(self):
        self.panel.update(__qwAlive=True, takeQuestName='Письмо Президента Крюгера',
                          questsUpdate='status-listener',
                          __qwTakeAckOrig=lambda obj: self.events.append('false-success'))
        self.panel['questInspector']['addEventListener'] = lambda *args: self.events.append(('add', args))
        self.call('takeAck', dict(handInFailed=True))
        self.assertNotIn('false-success', self.events)
        self.assertEqual([e[0] if isinstance(e, tuple) else e for e in self.events], ['remove','add','list'])
        self.assertIsNone(self.panel['takeQuestName'])

    def test_npc_refresh_enumerates_sparse_ids_without_reading_array_length(self):
        class SparsePlayers(dict):
            def get(self, key, default=None):
                if key == 'length':
                    raise AssertionError('quest refresh must not scan 101 million array holes')
                return super().get(key, default)

        lab, flag, box = [dict(id=i, isNPC=True) for i in (800001, 73, 6830)]
        players = SparsePlayers({800001: lab, 73: flag, 6830: box,
                                 101000008: dict(id=101000008, isNPC=False),
                                 11: dict(id=11), 101000007: None})
        master = dict(currentLocation=dict(playerList=players))
        env = dict(lol=dict(core=dict(Master=dict(getInstance=lambda: master))))
        row = next(r for r in patches(w.Asm, w.UNDEF)['wraps']
                   if r[0] == ('core', 'quests', 'QuestInspector') and r[1] == 'getNPCList')
        callback = Function(row[3], row[4].assemble(), env)
        # Repeated post-hand-in refreshes must leave native entities intact.
        for _ in range(10):
            result = callback.invoke({}, [])
            self.assertEqual({v['id'] for v in result}, {800001, 73, 6830})
            self.assertTrue(all(any(v is npc for v in result) for npc in (lab, flag, box)))
            self.assertEqual(len(players), 6)
        for location in (None, {}, dict(playerList=None), dict(playerList=Arr())):
            master['currentLocation'] = location
            self.assertEqual(list(callback.invoke({}, [])), [])

    def test_repeated_handins_keep_one_native_scan_and_preserve_the_queue(self):
        timers, cleared = set(), []
        queue = Arr([dict(q_type=7)])
        env = dict(clearInterval=lambda timer: (timers.discard(timer), cleared.append(timer)))
        spec = next(row for row in patches(w.Asm, w.UNDEF)['wraps']
                    if row[1] == 'requestAllNPC')
        callback = Function(spec[3], spec[4].assemble(), env)
        inspector = dict(updateTimerID=None, callStack=queue, callCount=1)
        def native():
            timer = len(cleared)
            timers.add(timer)
            inspector['updateTimerID'] = timer
        inspector['__qwRefreshNPCsOrig'] = native
        for _ in range(100):
            callback.invoke(inspector, [])
            self.assertEqual(timers, {inspector['updateTimerID']})
            self.assertIs(inspector['callStack'], queue)
            self.assertEqual(inspector['callCount'], 1)

    def test_location_departure_stops_only_its_scan_and_late_status_is_safe(self):
        inspector = dict(updateTimerID=42, updateNPCList=Arr([1, 2]), quester=dict(id=1),
                         callStack=Arr([dict(q_type=18201)]), callCount=1, currentQuests={3: 18202})
        queue = inspector['callStack']
        cleared, native = [], []
        env = dict(clearInterval=cleared.append, lol=dict(core=dict(quests=dict(QuestInspector=dict(
            getInstance=lambda: inspector)))))
        callbacks = {keep: Function(params, body.assemble(), env)
                     for path, method, keep, params, body in patches(w.Asm, w.UNDEF)['wraps']}
        callbacks['__qwLocationKillOrig'].invoke(dict(__qwLocationKillOrig=lambda: native.append('kill')), [])
        inspector['__qwStatusChangedOrig'] = lambda: native.append('status')
        callbacks['__qwStatusChangedOrig'].invoke(inspector, [])
        inspector['quester'] = dict(id=2)
        callbacks['__qwStatusChangedOrig'].invoke(inspector, [])
        self.assertEqual(cleared, [42])
        self.assertEqual(native, ['kill', 'status'])
        self.assertIs(inspector['callStack'], queue)
        self.assertEqual(inspector['callCount'], 1)
        self.assertEqual(inspector['currentQuests'], {3: 18202})
        self.assertEqual(list(inspector['updateNPCList']), [])

    def test_removing_contact_closes_quest_window_before_native_npc_destruction(self):
        for npc_id in (800001, 73, 1407):
            with self.subTest(npc=npc_id):
                contact = dict(id=npc_id, playerInfo=dict(ally=True))
                queue = Arr([dict(q_type=18211)])
                current = {142: dict(typeID=18211)}
                inspector = dict(quester=contact, questStatusList=Arr([18211]),
                                 callStack=queue, callCount=1, currentQuests=current)
                events = []
                env = dict(lol=dict(core=dict(quests=dict(QuestInspector=dict(
                    getInstance=lambda: inspector)), SceneShifter=dict(
                        closeWindow=lambda *args: events.append(('close', args))))))
                row = next(r for r in patches(w.Asm, w.UNDEF)['wraps'] if r[1] == 'removePlayer')
                def remove(entity_id):
                    self.assertIsNone(inspector['quester'])
                    self.assertEqual(list(inspector['questStatusList']), [])
                    events.append(('remove', entity_id))
                    contact.clear()
                    return 'native-result'
                callback = Function(row[3], row[4].assemble(), env)
                self.assertEqual(callback.invoke(dict(__qwNPCRemovedOrig=remove), [npc_id]),
                                 'native-result')
                self.assertEqual(events, [('close', ('quests', 'all')), ('remove', npc_id)])
                self.assertIs(inspector['callStack'], queue)
                self.assertEqual(inspector['callCount'], 1)
                self.assertIs(inspector['currentQuests'], current)

    def test_other_entity_removal_keeps_live_contact_and_pending_quest_replies(self):
        for contact in (None, dict(id=74)):
            with self.subTest(contact=contact):
                inspector = dict(quester=contact, questStatusList=Arr([18211]))
                events = []
                env = dict(lol=dict(core=dict(quests=dict(QuestInspector=dict(
                    getInstance=lambda: inspector)), SceneShifter=dict(
                        closeWindow=lambda *args: events.append('close')))))
                row = next(r for r in patches(w.Asm, w.UNDEF)['wraps'] if r[1] == 'removePlayer')
                callback = Function(row[3], row[4].assemble(), env)
                callback.invoke(dict(__qwNPCRemovedOrig=lambda eid: events.append(eid)), [73])
                self.assertEqual(events, [73])
                self.assertIs(inspector['quester'], contact)
                self.assertEqual(list(inspector['questStatusList']), [18211])

    def setUp(self):
        self.events = []
        self.env = dict(lol=dict(core=dict(quests=dict(QuestEvent=dict(UPDATE='update')))))
        self.functions = {method: Function(params, body.assemble(), self.env)
                          for path, method, keep, params, body in patches(w.Asm, w.UNDEF)['wraps']
                          if path == ('gpui', 'QuestInterface') or method in ('requestSI', 'initQuest')}
        self.panel = dict(currentStatus='list',
                          questInspector=dict(removeEventListener=lambda *a:self.events.append(('remove', a))),
                          getAck='get-listener', takeAck='take-listener',
                          __qwInitOrig=lambda:self.events.append('init'),
                          __qwKillOrig=lambda:self.events.append('kill'),
                          __qwStatusOrig=lambda e:self.events.append(('native-status', len(e['quests']))),
                          rebuildQuestList=lambda:self.events.append('list'))

    def call(self, method, *args):
        return self.functions[method].invoke(self.panel, args)

    def test_season_book_then_maiden_single_flight_and_early_icon(self):
        seen = []
        proto = dict(createPrototype=lambda tid, root: seen.append((tid, root)))
        self.env['lol']['local'] = dict(SBase=dict(getInstance=lambda: dict(
            getItem=lambda tid: dict(rootID=4))))
        self.env['lol']['core']['objects'] = dict(ItemFactory=proto)
        rows = {kind: dict(initialized=False, initGDSLStringData=lambda obj: seen.append('description'),
                           createRewardItems=lambda ids: seen.append('refresh'))
                for kind in range(19500, 19570)}
        def init(obj, mission):
            kind = obj['param']['type']
            self.functions['requestSI'].invoke(inspector, [kind])
            rows[kind]['initialized'] = True
            seen.append(('loaded', kind))
        inspector = dict(questCollection=rows, __qwInitQuestOrig=init,
                         __qwRequestSIOrig=lambda kind: seen.append(kind))
        for kind in [19547, 19545, 19520] + sorted(set(rows) - {19547, 19545, 19520}):
            seen.clear()
            for _ in range(2):
                self.functions['requestSI'].invoke(inspector, [kind])
            self.assertEqual(seen, [kind])
            msg = dict(param=dict(type=kind, rew_obj=Arr([60151] if kind == 19545 else [])))
            self.functions['initQuest'].invoke(inspector, [msg, {}])
            self.assertEqual(seen, [kind] + ([(60151, 4)] if kind == 19545 else []) + [('loaded', kind)])
            self.functions['initQuest'].invoke(inspector, [msg, {}])
            self.assertEqual(seen[-1], 'refresh')
            self.assertEqual(seen.count('description'), int(kind == 19530))
            self.assertEqual(seen.count(('loaded', kind)), 1)

    def test_pending_reward_keeps_prototype_and_uses_catalogue_root(self):
        for tid, root in ((60151, 4), (60152, 2)):
            cached = dict(listener='mission')
            created = []
            def construct(oid, kind, category):
                created.append((oid, kind, category))
                return dict(typeID=kind, rootID=category)
            factory = dict(createPrototype=lambda kind, category: cached, getClass=lambda category: construct)
            self.env['lol']['local'] = dict(SBase=dict(getInstance=lambda: dict(
                getItem=lambda kind: dict(rootID=root))))
            self.env['lol']['core']['objects'] = dict(ItemFactory=factory)
            quest = dict(initialized=True, createRewardItems=lambda ids: self.assertEqual(
                cached['item'], dict(typeID=tid, rootID=root)))
            inspector = dict(questCollection={19545: quest})
            for _ in range(2):
                self.functions['initQuest'].invoke(inspector, [dict(param=dict(
                    type=19545, rew_obj=Arr([tid]))), {}])
            self.assertEqual(created, [(0, tid, root)])
            self.assertEqual(cached['listener'], 'mission')

    def test_bundle_uses_native_cards_without_selecting_one(self):
        seen = []
        self.env['lol']['gpui'] = dict(ItemContainer=dict(SELECT='select'))
        heading = {}
        pane = dict(getNextHighestDepth=lambda: 3, questdescriptionText3=dict(description_txt=heading))
        self.panel.update(currentQuest=dict(typeID=19550), questPan=dict(content=pane),
                          cont={'item' + str(i): dict(removeEventListener=lambda *a:seen.append(a[0]))
                                for i in range(3)},
                          __qwRewardsOrig=lambda obj, counts, mode:seen.append(list(counts)))
        self.call('buildRewardItems', Arr([3, 2, 1]), Arr([4, 2, 5]), 'take')
        self.assertEqual(seen, [[5, 2, 4], 'select', 'select', 'select'])
        self.assertEqual(self.panel['currentItem']['id'], 0)
        self.assertIn('Вы получите', heading['htmlText'])
        self.panel['currentQuest']['typeID'] = 1
        self.call('buildRewardItems', Arr([2, 1]), Arr([4, 2]), 'take')
        self.assertEqual(seen[-1], [4, 2])

    def test_initial_singleton_may_open_but_later_status_only_refreshes_list(self):
        self.call('init')
        for _ in range(3):
            self.call('questsStatusUpdate', dict(quests=Arr([dict(quest=1,type='get')])))
        self.assertEqual(self.events, ['init', ('native-status', 1), 'list', 'list'])

    def test_explicit_initial_description_is_not_opened_again_by_status(self):
        self.panel['__qwInitOrig']=lambda:self.panel.update(currentStatus='description')
        self.call('init')
        self.call('questsStatusUpdate', dict(quests=Arr([dict(quest=1)])))
        self.assertEqual(self.events, ['list'])

    def test_accept_and_hand_in_share_one_pending_write_and_retry_after_refusal(self):
        queue = Arr([])
        self.env['lol']['server'] = dict(XMLCCallStack=dict(callList=dict(cmdAck=dict(commandList=queue))))
        inspector = self.panel['questInspector']
        reports = []
        self.env['lol']['core']['SceneShifter'] = dict(newServiceMessage=lambda text, kind: reports.append(text))
        self.env['lol']['gpui'] = dict(ServiceMessage=dict(QUEST_MESSAGE='quest'))
        task = dict(qID=7)
        inspector.update(currentQuests={7: task}, getAck='accept', takeAck='hand-in',
                         addEventListener=lambda *args: self.events.append('restored'),
                         dispatchEvent=lambda obj: self.call('getAck', obj),
                         __qwAcceptAckOrig=lambda obj: self.events.append('accepted'))
        self.panel.update(__qwAlive=True, currentQuest=dict(typeID=161), currentQuestTask=task,
                          getQuestName='pending', questsUpdate='list',
                          __qwGetQuestOrig=lambda obj: queue.append(dict(handler=inspector, handlerFunc='accept')),
                          __qwTakeQuestOrig=lambda obj: self.fail('unexpected hand-in'),
                          __qwGetAckOrig=lambda obj: self.fail('false success'))
        self.call('getQuest', {})
        self.call('getQuest', {})
        self.call('takeQuest', {})
        self.assertEqual(len(queue), 1)
        spec = next(row for row in patches(w.Asm, w.UNDEF)['wraps']
                    if row[0] == ('core', 'quests', 'QuestInspector') and row[1] == 'getAck')
        ack = Function(spec[3], spec[4].assemble(), self.env)
        queue.pop()
        ack.invoke(inspector, [dict(param=dict(res=3, loot_error='Задание уже есть в журнале.'))])
        self.assertEqual(reports, ['Задание уже есть в журнале.'])
        self.assertIsNone(self.panel['getQuestName'])
        self.assertEqual(self.events[-2:], ['restored', 'list'])
        self.call('getQuest', {})
        self.assertEqual(len(queue), 1)
        queue.pop()
        ack.invoke(inspector, [dict(param=dict(res=0))])
        self.assertEqual(self.events[-1], 'accepted')

    def test_hand_in_waits_for_native_ack_across_reopens(self):
        queue = Arr([dict(handler='trade', handlerFunc='transferAck')])
        self.env['lol']['server'] = dict(XMLCCallStack=dict(callList=dict(cmdAck=dict(commandList=queue))))
        task = dict(qID=17)
        inspector = self.panel['questInspector']
        inspector.update(currentQuests={17: task}, takeAck='hand-in')
        def send(obj):
            queue.append(dict(handler=inspector, handlerFunc=inspector['takeAck'], data=17))
        self.panel.update(__qwAlive=True, currentQuestTask=task, __qwTakeQuestOrig=send)
        for _ in range(3):
            self.call('takeQuest', {})
            self.panel = self.panel.copy()
        self.assertEqual(len(queue), 2)
        queue.pop()  # A refusal allows retry.
        self.call('takeQuest', {})
        self.assertEqual(len(queue), 2)
        queue.pop()
        inspector['currentQuests'].clear()
        self.call('takeQuest', {})
        self.assertEqual(len(queue), 1)

    def test_actions_and_acks_do_not_reenable_passive_auto_open(self):
        for method in ('getQuest','takeQuest','back','selectQuest','getAck','takeAck','questsUpdate'):
            self.events.clear()
            self.call('init')
            keep='__qw' + method[0].upper() + method[1:] + 'Orig'
            self.panel[keep]=lambda obj:self.events.append('native-action')
            self.call(method, {})
            self.call('questsStatusUpdate', dict(quests=Arr([dict(quest=1)])))
            self.assertEqual(self.events,['init','native-action','list'])

    def test_kill_removes_write_listeners_and_late_updates_cannot_revive_window(self):
        self.call('init')
        self.call('kill')
        self.call('kill')
        self.call('init')  # delayed doLater must not resurrect the clip
        self.call('getAck', {})
        self.call('takeAck', {})
        self.call('questsStatusUpdate', dict(quests=Arr([dict(quest=1)])))
        self.assertEqual(self.events[0], 'init')
        self.assertEqual([item[0] for item in self.events if isinstance(item,tuple)], ['remove','remove'])
        self.assertEqual(self.events[-1], 'kill')
        self.assertEqual(self.events.count('kill'), 1)

    def test_late_quest_description_cannot_reopen_a_closed_npc_window(self):
        detached = []
        reopen = object()
        self.panel.update(currentQuest=dict(removeEventListener=lambda *args: detached.append(args)),
                          ReopenDescription=reopen,
                          __qwReopenDescriptionOrig=lambda obj: self.events.append('description'))
        self.call('init')
        self.call('ReopenDescription', dict(quest=1))
        self.assertIn('description', self.events)
        self.call('kill')
        self.assertEqual(detached, [('questLoaded', self.panel, reopen)])
        before = list(self.events)
        self.call('ReopenDescription', dict(quest=1))
        self.assertEqual(self.events, before)

    def test_empty_status_keeps_native_close_or_service_window_behavior(self):
        self.call('init')
        self.panel['__qwInitial']=False
        self.call('questsStatusUpdate', dict(quests=Arr()))
        self.assertEqual(self.events,['init',('native-status',0)])


if __name__ == '__main__':
    run_cases(QuestWindow)
