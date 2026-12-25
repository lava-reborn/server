"""Bound quest refreshes by live NPCs and keep retired windows inactive."""
from avm_codegen import Compiler

SOURCE = '''
def __qwRewards(objects, counts, mode):
    kind = this.currentQuest.typeID
    if kind < 19500 or kind > 19569 or len(objects) < 2:
        return this.__qwRewardsOrig(objects, counts, mode)
    # AS2 Quest.createRewardItems reverses prototypes only. Keep the matching
    # quantity with each icon and preserve native layout and hover annotations.
    quantities = counts.slice()
    quantities.reverse()
    pane = this.questPan.content
    depth = pane.getNextHighestDepth()
    this.__qwRewardsOrig(objects, quantities, mode)
    title = pane["questdescriptionText" + depth]
    title.description_txt.htmlText = "<b>Вы получите:</b> "
    i = 0
    while i < len(objects):
        icon = this.cont["item" + i]
        icon.removeEventListener(lol.gpui.ItemContainer.SELECT, this, this.selectRewItem)
        i = i + 1
    this.currentItem = {"id": 0}

def __qwRequestSI(kind):
    # The journal and the NPC window can open the same quest in one frame.
    # Both listen to questLoaded. Only enqueue one request per pending type.
    if kind >= 19500 and kind <= 19569:
        quest = this.questCollection[kind]
        if quest:
            if quest.__qwPending or quest.initialized:
                return
            quest.__qwPending = True
    return this.__qwRequestSIOrig(kind)

def __qwInitQuest(obj, mission):
    # A revised reward preview is not a response to a new queued request.
    kind = obj.param.type
    if kind >= 19500 and kind <= 19569:
        quest = this.questCollection[kind]
        # The native window draws immediately on questLoaded. Supply the
        # catalogue root before the asynchronous item details arrive so the
        # prototype already exposes typeID to ItemContainer.attachIcon.
        rewards = obj.param.rew_obj
        i = 0
        while i < len(rewards):
            tid = rewards[i]
            row = lol.local.SBase.getInstance().getItem(tid)
            if row:
                factory = lol.core.objects.ItemFactory
                proto = factory.createPrototype(tid, row.rootID)
                # A mission may already have requested this type without a
                # root. Keep its listeners and the in-flight request.
                if proto and not proto.item:
                    itemClass = factory.getClass(row.rootID)
                    proto.item = new(itemClass, 0, tid, row.rootID)
            i = i + 1
        if quest and quest.initialized:
            if kind == 19530:
                quest.initGDSLStringData(obj)
            quest.rew_obj = obj.param.rew_obj
            quest.num_rew_obj = obj.param.num_rew_obj
            quest.rew_gold = obj.param.rew_gold
            quest.rew_afro = obj.param.rew_afro
            quest.createRewardItems(quest.rew_obj)
            return quest
        # initialize synchronously notifies listeners before setting initialized.
        result = this.__qwInitQuestOrig(obj, mission)
        if quest:
            quest.__qwPending = False
        return result
    return this.__qwInitQuestOrig(obj, mission)

def __qwGlobalError(obj):
    # ErrorReport's cmdAck listener is registered before XMLCCallStack. Its
    # shared 1..5 codes are login errors, not quest refusal meanings. Read
    # the pending head without consuming/reordering the native FIFO.
    if this.event == "cmdAck":
        if obj.param.attack_retry == 1 and (obj.param.res == 12 or obj.param.res == 17):
            return
        stacks = lol.server.XMLCCallStack.callList
        stack = stacks and stacks["cmdAck"]
        head = stack and stack.commandList[0]
        # TradeInterface owns the alert and rollback for a pending purchase.
        if obj.param.ny_reason and head and head.handler and head.handler.transferAck and head.handlerFunc == head.handler.transferAck:
            return
        inspector = lol.core.quests.QuestInspector.sInstance
        if head and inspector and head.handler == inspector:
            if head.handlerFunc == inspector.takeAck:
                return
            if head.handlerFunc == inspector.getAck and obj.param.res >= 1 and obj.param.res <= 5:
                return
        # XMLConnection tags real replies. Local ErrorReport.callReport
        # (including timeouts) only supplies param. Keep login codes native.
        if obj.param.res == 3:
            text = obj.param.loot_error
            if obj.param.ny_reason:
                text = obj.param.ny_reason
            if not text and obj.type == "cmdAck":
                master = lol.core.Master.getInstance()
                if master.currentState == lol.core.Master.LOCAL_STATE or master.currentState == lol.core.Master.GLOBAL_STATE:
                    text = "Сейчас это действие недоступно."
            if text:
                reports = {}
                reports[3] = {"text":text, "viewType":"up"}
                return this.__qwGlobalErrorOrig.apply({"paramName":"res", "reportList":reports}, [obj])
    return this.__qwGlobalErrorOrig(obj)

def __qwHandInAck(obj):
    if obj.param.res == 0:
        return this.__qwHandInAckOrig(obj)
    # Native takeAck reports 44 for EVERY refusal, including missing items,
    # a closed archive route, distance and an unavailable reward.
    gamer = lol.core.Master.getInstance().gamer
    gamer.equipment.removeEventListener("addItem", this, this.getRewardItem)
    this.closedQuest = None
    code = obj.param.res
    text = "Задание не сдано. Проверьте сообщения сервера и повторите попытку."
    if obj.param.loot_error:
        text = obj.param.loot_error
    elif code == 1:
        text = "Задание не найдено. Обновите список заданий."
    elif code == 2:
        text = "Сдать задание можно только его получателю."
    elif code == 3:
        text = "Задание не готово к сдаче: проверьте предметы в рюкзаке."
    elif code == 4:
        text = "Задание сейчас недоступно. Причина указана в сообщениях сервера."
    elif code == 8:
        text = "Подойдите ближе к получателю задания."
    elif code == 21:
        text = "Недостаточно денег для завершения задания."
    elif code == 27:
        text = "Освободите место в рюкзаке для награды."
    elif code == 44:
        text = "Вы сдали максимальное количество ежедневных заданий за день."
    lol.core.SceneShifter.newServiceMessage(text, lol.gpui.ServiceMessage.QUEST_MESSAGE)
    this.rewardItemArr = []
    this.dispatchEvent({"type":lol.core.quests.QuestEvent.UPDATE, "handInFailed":True})

def __qwAcceptAck(obj):
    if obj.param.res == 0:
        return this.__qwAcceptAckOrig(obj)
    # Native getAck only sends UPDATE on success. A stale getAck listener
    # would announce the rejected quest on the next unrelated update.
    code = obj.param.res
    if code >= 1 and code <= 5:
        text = "Задание сейчас недоступно."
        if obj.param.loot_error:
            text = obj.param.loot_error
        elif code == 1:
            text = "Задание не найдено. Обнови список заданий."
        elif code == 2:
            text = "Обратись к тому, кто выдаёт задание."
        elif code == 5:
            text = "Журнал заданий заполнен. Заверши или отмени одно из заданий."
        lol.core.SceneShifter.newServiceMessage(text, lol.gpui.ServiceMessage.QUEST_MESSAGE)
    this.gived_quest = None
    this.dispatchEvent({"type":lol.core.quests.QuestEvent.UPDATE, "acceptFailed":True})

def __qwInit():
    if this.__qwDisposed:
        return
    this.__qwAlive = True
    this.__qwInitial = True
    this.__qwInitOrig()
    if this.currentStatus == "description":
        this.__qwInitial = False

def __qwKill():
    if this.__qwDisposed:
        return
    this.__qwDisposed = True
    this.__qwAlive = False
    this.__qwInitial = False
    this.questInspector.removeEventListener(lol.core.quests.QuestEvent.UPDATE, this, this.getAck)
    this.questInspector.removeEventListener(lol.core.quests.QuestEvent.UPDATE, this, this.takeAck)
    if this.currentQuest:
        this.currentQuest.removeEventListener("questLoaded", this, this.ReopenDescription)
    this.__qwKillOrig()

def __qwStatus(obj):
    if not this.__qwAlive:
        return
    if this.__qwInitial:
        this.__qwInitial = False
        return this.__qwStatusOrig(obj)
    if len(obj.quests) == 0:
        return this.__qwStatusOrig(obj)
    # The native singleton branch opens a fresh acceptance form after a
    # repeatable hand-in. Availability is a list update, not a user action.
    this.rebuildQuestList()

def __qwEdenNPC(obj):
    # Native checkedQuests survives location changes and even relogin.
    # A new NPC ID refreshes only its first cached quest. Revalidate all
    # offers for Eden/lifts, base flags and warehouse boxes. Flags may share
    # multiple rent quests; boxes put the retired personal reward before the
    # timed clan-gold service. Keep the native read FIFO, pending actions and
    # quest indices intact.
    res = obj.param.res
    if res and ((res >= 1784 and res <= 1789) or res == 689
                or res == 4427 or res == 4428 or (res >= 6824 and res <= 6830)):
        inspector = lol.core.quests.QuestInspector.getInstance()
        i = 0
        while i < len(obj.param.give_quests):
            inspector.checkedQuests[obj.param.give_quests[i]] = None
            i = i + 1
        i = 0
        while i < len(obj.param.take_quests):
            inspector.checkedQuests[obj.param.take_quests[i]] = None
            i = i + 1
    return this.__qwEdenNPCOrig(obj)

def __qwRefreshNPCs():
    # Keep one native status scan across overlapping repeatable hand-ins.
    # The request/ack FIFO is deliberately untouched.
    clearInterval(this.updateTimerID)
    this.updateTimerID = None
    return this.__qwRefreshNPCsOrig()

def __qwLocationKill():
    inspector = lol.core.quests.QuestInspector.getInstance()
    clearInterval(inspector.updateTimerID)
    inspector.updateTimerID = None
    inspector.updateNPCList = []
    inspector.quester = None
    return this.__qwLocationKillOrig()

def __qwStatusChanged():
    # Replies already in flight still retire normally; their old NPC/window
    # no longer belongs to a live location and must not be dereferenced.
    if not this.quester:
        return
    return this.__qwStatusChangedOrig()

def __qwNPCRemoved(id):
    # Timed NPC refreshes also happen without leaving the location (rent,
    # warehouse rewards, the lab). Drop the open contact before native
    # removal destroys its playerInfo/walker. Pending replies still retire
    # through the existing queues; another NPC's window is left alone.
    inspector = lol.core.quests.QuestInspector.getInstance()
    if inspector.quester and inspector.quester.id == id:
        inspector.quester = None
        inspector.questStatusList = []
        lol.core.SceneShifter.closeWindow("quests", "all")
    return this.__qwNPCRemovedOrig(id)
'''


def npc_list(Asm):
    """Enumerate occupied entity IDs; local allies make playerList sparse."""
    a = Asm()
    a.push('result', 0).op('initarray').op('definelocal')
    a.push('players', 0).var('lol').member('core', 'Master')
    a.push('getInstance').op('callmethod').member('currentLocation', 'playerList').op('definelocal')
    a.var('players').op('not').iftrue('done')
    a.var('players').op('enumerate2').label('next')
    a.push('key').op('stackswap').op('definelocal')
    a.var('key').push(None).op('equals2').iftrue('done')
    a.push('npc').var('players').var('key').op('getmember').op('definelocal')
    # NPC's constructor sets isNPC for every quest-giver/service subclass.
    # Deleted entries and ordinary players (including allies) do not qualify.
    a.var('npc').member('isNPC').op('not').iftrue('skip')
    a.var('npc').push(1).var('result').push('push').op('callmethod').op('pop')
    a.label('skip').push(True).iftrue('next')
    a.label('done').var('result').op('return')
    return a


def patches(Asm, undef):
    source = SOURCE
    specs = [('buildRewardItems', '__qwRewards'), ('init', '__qwInit'), ('kill', '__qwKill'),
             ('questsStatusUpdate', '__qwStatus')]
    # Both buttons replace the same UPDATE listener and wait on the inspector's
    # cmdAck queue. Leave other handlers (including purchases) untouched.
    for action, failed in (('get', 'acceptFailed'), ('take', 'handInFailed')):
        helper = '__qw' + action.capitalize()
        specs.extend([(action + 'Quest', helper + 'Quest'), (action + 'Ack', helper + 'Ack')])
        selection = 'this.currentQuest' if action == 'get' else 'this.currentQuestTask'
        check = '' if action == 'get' else '''
        if not inspector.currentQuests[this.currentQuestTask.qID]:
            return'''
        source += f'''
def {helper}Quest(obj):
    if not this.__qwAlive:
        return
    inspector = this.questInspector
    if {selection} and inspector:{check}
        stacks = lol.server.XMLCCallStack.callList
        pending = stacks and stacks["cmdAck"]
        if pending:
            queue = pending.commandList
            i = 0
            while i < len(queue):
                call = queue[i]
                if call.handler == inspector and (call.handlerFunc == inspector.takeAck or call.handlerFunc == inspector.getAck):
                    return
                i = i + 1
    this.__qwInitial = False
    return this.{helper}QuestOrig(obj)

def {helper}Ack(obj):
    if not this.__qwAlive:
        return
    this.__qwInitial = False
    if obj.{failed}:
        inspector = this.questInspector
        inspector.removeEventListener(lol.core.quests.QuestEvent.UPDATE, this, this.{action}Ack)
        inspector.addEventListener(lol.core.quests.QuestEvent.UPDATE, this, this.questsUpdate)
        this.{action}QuestName = None
        this.rebuildQuestList()
        return
    return this.{helper}AckOrig(obj)
'''
    for method in ('back', 'selectQuest', 'questsUpdate', 'ReopenDescription'):
        helper = '__qw' + method[0].upper() + method[1:]
        source += f'''
def {helper}(obj):
    if not this.__qwAlive:
        return
    this.__qwInitial = False
    return this.{helper}Orig(obj)
'''
        specs.append((method, helper))
    functions = Compiler(Asm, undef).functions(source)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = tuple(
        (('gpui', 'QuestInterface'), method, helper + 'Orig', *bodies[helper])
        for method, helper in specs)
    wraps += ((('core', 'quests', 'QuestInspector'), 'requestSI', '__qwRequestSIOrig',
               *bodies['__qwRequestSI']),)
    wraps += ((('core', 'quests', 'QuestInspector'), 'initQuest', '__qwInitQuestOrig',
               *bodies['__qwInitQuest']),)
    wraps += ((('core', 'player', 'NPC'), 'userInfo', '__qwEdenNPCOrig',
               *bodies['__qwEdenNPC']),)
    wraps += ((('core', 'quests', 'QuestInspector'), 'requestAllNPC', '__qwRefreshNPCsOrig',
               *bodies['__qwRefreshNPCs']),)
    wraps += ((('core', 'quests', 'QuestInspector'), 'getAck', '__qwAcceptAckOrig',
               *bodies['__qwAcceptAck']),)
    wraps += ((('core', 'quests', 'QuestInspector'), 'takeAck', '__qwHandInAckOrig',
               *bodies['__qwHandInAck']),)
    wraps += ((('utils', 'ErrorReport'), 'reportError', '__qwGlobalErrorOrig',
               *bodies['__qwGlobalError']),)
    wraps += ((('core', 'quests', 'QuestInspector'), 'checkStatusChanged', '__qwStatusChangedOrig',
               *bodies['__qwStatusChanged']),)
    wraps += ((('core', 'location', 'Location'), 'kill', '__qwLocationKillOrig',
               *bodies['__qwLocationKill']),)
    wraps += ((('core', 'location', 'Location'), 'removePlayer', '__qwNPCRemovedOrig',
               *bodies['__qwNPCRemoved']),)
    wraps += ((('core', 'quests', 'QuestInspector'), 'getNPCList', '__qwNPCListOrig',
               (), npc_list(Asm)),)
    return dict(globals=[], wraps=wraps)
