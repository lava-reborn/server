"""Build-time AVM1 scene lifecycle, bounded scenery reuse and depth checks.

No persistent frame loops, extra timers or network requests. Status bursts
schedule one minimap repaint. Retired views release their own listeners.
"""
import ast
import struct

from avm_codegen import Compiler

SOURCE = '''
def __lcUserUpdate(event):
    # Master and PlayerRegister forward the same XMLConnection event.
    # sendNotification creates a new event per packet, even for equal values.
    if not event or event.type != "usrUp" or not this.XMC or event.target != this.XMC:
        return this.__lcUserUpdateOrig(event)
    if event.__lcUpdatedEntity == this:
        event.__lcUpdatedEntity = None
        return
    this.__lcUserUpdateOrig(event)
    event.__lcUpdatedEntity = this

def __lcEnqueue(cmd):
    this.__lcEnqueueOrig(cmd)
    # The server has already killed us. Remember the one-based position
    # without dispatching the event ahead of damage, movement or ACKs.
    # UniSCCommand.params is still empty until execute(). The server uses
    # dead=0 only for the local player. Do not parse the entire command twice.
    if cmd.messID == "lch" and cmd._source and cmd._source.indexOf(";dead=0;") >= 0:
        this.__lcDeathAt = len(this.sequence)
    # A cmdAck has no request id. Only the head of the native call stack
    # identifies the action. Never pull it out of the incoming FIFO.
    # Long bursts and room snapshots stay on the normal frame loop. A
    # partial extra pass there costs a splice without reaching the reply.
    if (cmd.messID == "cmdAck" and this.__lcSpent == None and not this.__lcDeathAt
            and len(this.sequence) <= 17):
        calls = lol.server.XMLCCallStack.callList.cmdAck.commandList
        master = lol.core.Master.sInstance
        if calls and len(calls) and master and master.currentState == "loc":
            call = calls[0]
            target = call.handler
            handler = call.handlerFunc
            player = master.gamer
            if (player and target and handler and (
                    (target == player.equipment and handler == target.transferAck)
                    or (target == player.itemActivator and handler == target.useAck)
                    or (target == master.currentLocation and handler == target.moveCmdAck))):
                _global.__lcDrain.apply(this, [True])

def __lcHintCreate(item, left, right, top):
    hints = lol.gpui.AnnotationManager
    hints.__lcHintCreateOrig(item, left, right, top)
    if item and not item.inited:
        # LEventDispatcher treats the static manager as a function. Give the
        # deferred callback a real receiver, unique to this hover request.
        pending = {"item":item}
        hints.__lcPendingHint = pending
        item.removeEventListener("itemUpdate", hints, hints.itemUpdate)
        item.addEventListener("itemUpdate", pending, _global.__lcHintReady)

def __lcHintClear():
    hints = lol.gpui.AnnotationManager
    pending = hints.__lcPendingHint
    if pending:
        hints.__lcPendingHint = None
        pending.item.removeEventListener("itemUpdate", pending, _global.__lcHintReady)
    return hints.__lcHintClearOrig()

def __lcHintReady(event):
    hints = lol.gpui.AnnotationManager
    if hints.__lcPendingHint == this and this.item.inited:
        hints.itemUpdate(event)
        if this.__lcLot:
            hints.annotation.__lcLot = this.__lcLot

def __lcAuctionShow():
    # The preview lives in linkWindow, outside the list. MovieClip references
    # can resolve to a replacement with the same name, even for the same item.
    old = lol.core.SceneShifter.linkWindow.itemCont
    if old and old.__lcLot and old.__lcLot.row:
        old.__lcLot.row.deleteAnnotation()
    this.__lcAuctionShowOrig()
    hints = lol.gpui.AnnotationManager
    token = {"row":this}
    this.__lcLot = token
    this.itemCont.__lcLot = token
    preview = hints.__lcPendingHint or hints.annotation
    if preview:
        preview.__lcLot = token

def __lcAuctionHide():
    token = this.__lcLot
    this.__lcLot = None
    icon = this.itemCont
    if not token or not icon or icon.__lcLot != token:
        return
    icon.__lcLot = None
    hints = lol.gpui.AnnotationManager
    preview = hints.__lcPendingHint or hints.annotation
    if preview and preview.__lcLot == token:
        if hints.PAUSE_TIMER:
            hints.PAUSE_TIMER.Clear()
        if this.item.inited:
            setID = this.item.getProp("setTypeID")
            if setID:
                outfit = lol.core.sets.SetManager.setList[setID]
                if outfit and not outfit.inited:
                    outfit.removeEventListener(lol.core.sets.SetObject.UPDATE_SET, hints, hints.setUpdate)
        this.__lcAuctionHideOrig()
    else:
        # ItemContainer.kill also clears the shared annotation. Only detach
        # this icon if a different window has already opened its own tooltip.
        if icon.item:
            icon.item.removeEventListener("itemUpdate", icon)
            icon.item.removeEventListener("itemUpdate", icon, icon.attachAmmoMode)
        icon._parent._parent._parent.removeEventListener("enabledContent", icon)
        icon.removeMovieClip()
    this.itemCont = None

def __lcAuctionKill():
    # Removing a row while hovered need not send ROLL_OUT.
    if this.__lcLot:
        this.deleteAnnotation()
    return this.__lcAuctionKillOrig()

def __lcButtonInit():
    # Native init only subscribes to EMouse. It linearly scans every existing
    # subscriber, even for the three buttons per chat row and one per nameplate
    # which never consume a double click. Keep custom dispatch and existing
    # handlers native. A later listener (e.g. a clan row) arms the button once.
    native = lol.events.LEventDispatcher.prototype
    button = lol.gpui.controls.GPUIButton
    if (not native.addEventListener or this.addEventListener != native.addEventListener
            or this.dispatchEvent != native.dispatchEvent or this.dispatchQueue != native.dispatchQueue
            or this.doubleClick != button.prototype.doubleClick or this.onDoubleClickHandler
            or this["__q_" + button.DOUBLE_CLICK]):
        return this.__lcButtonInitOrig()
    this.addEventListener = _global.__lcButtonListen

def __lcButtonListen(kind, owner, callback):
    native = lol.events.LEventDispatcher.prototype.addEventListener
    if kind == lol.gpui.controls.GPUIButton.DOUBLE_CLICK:
        this.__lcButtonInitOrig()
        this.addEventListener = native
    return native.apply(this, arguments)

def __lcChatInitUsers():
    users = this.userList
    if users and users.listItemLink == "chatItem" and users.doLater and users.doLater == lol.gpui.GPUIObject.prototype.doLater:
        users.__lcChatLaterOrig = users.doLater
        users.doLater = _global.__lcChatLater
        proto = lol.gpui.controls.GPUIList.prototype
        if users.addItem and users.addItem == proto.addItem and users.checkItem and users.checkItem == proto.checkItem:
            users.__lcChatCheckOrig = users.checkItem
            users.checkItem = _global.__lcChatCheck
            users.__lcChatAppendOrig = users.addItem
            users.addItem = _global.__lcChatAppend
    return this.__lcChatInitUsersOrig()

def __lcChatCheck(row, style):
    result = this.__lcChatCheckOrig.apply(this, arguments)
    # A new clip can grow after attachMovie. Once the last row becomes
    # visible, use its final metrics. A retired list must not be redrawn.
    rows = this.items_arr
    if row and row.__lcJoined and rows and row == rows[len(rows) - 1] and this == lol.core.SceneShifter.chat.userList:
        row.__lcJoined = None
        this.align()
        this.chekSize()
    return result

def __lcRosterDirty():
    _global.__lcDispatch.roster = this

def __lcChatAppend():
    # The native list hides each new row until checkItem. The row, its
    # listeners and its original timeout must still be created immediately.
    batch = _global.__lcDispatch
    proto = lol.gpui.controls.GPUIList.prototype
    if (not batch or not batch.joining or this != lol.core.SceneShifter.chat.userList
            or this.listItemLink != "chatItem" or (batch.roster and batch.roster != this)
            or not this.align or not this.chekSize or this.align != proto.align or this.chekSize != proto.chekSize):
        return this.__lcChatAppendOrig.apply(this, arguments)
    try:
        this.align = _global.__lcRosterDirty
        this.chekSize = _global.__lcRosterDirty
        item = this.__lcChatAppendOrig.apply(this, arguments)
        if item:
            item.__lcJoined = True
    finally:
        this.align = proto.align
        this.chekSize = proto.chekSize
    return item

def __lcFlushRoster(batch):
    users = batch.roster
    batch.roster = None
    users.align()
    users.chekSize()

def __lcChatLater():
    # ScrollPan.content schedules a size check on every read. One chat
    # row reads it four times. Merge adjacent checks only in the same
    # pending queue, leaving immediate layout and all other jobs intact.
    if len(arguments) == 1 and arguments[0] == "chekSize":
        jobs = this.methodTable
        if jobs and len(jobs) and this.onEnterFrame == this.doLaterDispatcher:
            last = jobs[len(jobs) - 1]
            if last.obj == this and last.func == "chekSize" and last.param == None:
                return
    return this.__lcChatLaterOrig.apply(this, arguments)

def __lcChatRemove(event):
    player = event.player
    result = this.__lcChatRemoveOrig(event)
    # addPlayer registers this exact callback. Keep it if the list still
    # contains the player, including a re-entry during removal.
    if player and player.removeEventListener and this.userInfoUpdate and this.userList:
        items = this.userList.getList()
        if items != None:
            i = 0
            while i < len(items):
                if items[i].data == player:
                    return result
                i = i + 1
            player.removeEventListener(lol.events.PlayerEvent.UPDATE_INFO, this, this.userInfoUpdate)
    return result

def __lcFlushChat(batch):
    panel = batch.panel
    event = batch.event
    batch.panel = None
    batch.event = None
    if panel:
        panel.__lcShowChannelOrig(event)

def __lcShowChannel(event):
    # Keep every chat event, bubble and history entry. Only combine paints
    # of the same visible local channel within one synchronous dispatch.
    batch = _global.__lcDispatch
    if batch:
        if batch.panel and (batch.panel != this or event.group != 0):
            _global.__lcFlushChat(batch)
        if event.group == 0 and not this.__pmCurrent:
            batch.panel = this
            batch.event = event
            return
    return this.__lcShowChannelOrig(event)

def __lcDrain(early):
    # Borrow at most one short slice from the next frame. The marker also
    # prevents recursive dispatch when executing a command enqueues another.
    start = this.currentTime
    budget = 40 - (this.__lcSpent or 0)
    pending = this.sequence
    queue = pending
    if early:
        # The arriving ACK is last. Never cross an earlier ACK, a room
        # change, inventory transfer or any unrecognised event.
        start = getTimer()
        i = 0
        while i < len(pending) - 1:
            kind = pending[i].messID
            if (kind != "usrUp" and kind != "c_ap" and kind != "faAim"
                    and kind != "faShot" and kind != "faHit" and kind != "caHit"):
                return
            i = i + 1
        # Commands enqueued by a handler belong to the normal frame.
        queue = pending.slice()
        budget = 8
    this.__lcSpent = 0
    previous = _global.__lcDispatch
    batch = None
    if len(queue) > 1:
        batch = {"panel":None, "event":None, "queue":queue}
    _global.__lcDispatch = batch
    i = 0
    active = budget > 0
    try:
        while active and i < len(queue):
            command = queue[i]
            # Room snapshots interleave newUser and usrUp. Finish layout
            # before any unrelated command, including an ACK, leave or death.
            if batch and command and (batch.roster or batch.joining or command.messID == "lch"):
                wire = command._source
                batch.joining = (command.messID == "lch" and wire and wire.indexOf(";newUser=") >= 0
                                 and wire.indexOf(";lostUser=") < 0 and wire.indexOf(";dead=") < 0)
                if batch.joining:
                    batch.index = i
                elif command.messID != "usrUp":
                    batch.dead = None
                if batch.roster and not batch.joining and command.messID != "usrUp":
                    _global.__lcFlushRoster(batch)
            i = i + 1
            if command:
                command.execute()
                active = getTimer() - start < budget
            else:
                active = False
    finally:
        if early:
            this.__lcSpent = getTimer() - start
        else:
            this.__lcSpent = None
        _global.__lcDispatch = previous
        if i > 0:
            pending.splice(0, i)
            if this.__lcDeathAt:
                if this.__lcDeathAt <= i:
                    this.__lcDeathAt = None
                else:
                    this.__lcDeathAt = this.__lcDeathAt - i

        if batch and batch.roster:
            _global.__lcFlushRoster(batch)
        if batch and batch.panel:
            _global.__lcFlushChat(batch)

def __lcTimeout(target, callback, delay):
    this.target = target
    this.callback = callback
    # AVM1 can resolve a removed MovieClip reference to a replacement at
    # the same path. A delayed corpse fade belongs to one clip only.
    if callback and target and callback == target.fadeDie:
        # DisplayLocScene creates a fresh SceneObject per actor.
        this.__lcFadeOwner = target.scObj
    this.args = []
    i = 3
    while i < len(arguments):
        this.args.push(arguments[i])
        i = i + 1
    this.id = setInterval(_global.__lcTimeoutFire, delay, this)

def __lcTimeoutClear():
    _global.__lcStopTimer(this, "id")
    this.target = None
    this.callback = None
    this.args = None
    this.__lcFadeOwner = None

def __lcTimeoutFire(timer):
    callback = timer.callback
    target = timer.target
    args = timer.args
    owner = timer.__lcFadeOwner
    _global.__lcTimeoutClear.apply(timer, [])
    if callback and (not owner or (target and target.scObj == owner)):
        callback.apply(target, args)

def __lcInstallTimeout():
    old = lol.utils.Timeout
    if not old or old.__lcPatched:
        return
    replacement = _global.__lcTimeout
    replacement.prototype.Clear = _global.__lcTimeoutClear
    # Bootstrap timers still reference their original registry until they fire.
    replacement._intervals = old._intervals
    replacement.__lcPatched = True
    lol.utils.Timeout = replacement

def __lcLeaveMembers():
    # Members and diplomacy reuse clanPan. A late roster event must not refill it.
    events = lol.core.clans.ClanEvent
    this.clanInspector.removeEventListener(events.NEW_CLAN_MEMBER_ADDED, this, this.buildClanList)
    this.clanInspector.removeEventListener(events.CLAN_LIST_UPDATE, this, this.updateMemberList)
    this.__lcLeaveMembersOrig()

def __lcLeaveStanding():
    events = lol.core.clans.ClanEvent
    this.clanInspector.removeEventListener(events.STANDING_COST, this, this.standingCost)
    this.__lcLeaveStandingOrig()

def __lcCloseClan():
    # Native kill closes the members page, but skips the diplomacy listeners.
    events = lol.core.clans.ClanEvent
    this.clanInspector.removeEventListener(events.CLAN_STANDING_UPDATE, this, this.buildStandingList)
    this.clanInspector.removeEventListener(events.STANDING_COST, this, this.standingCost)
    this.__lcCloseClanOrig()

def __lcEffectsInit():
    this.__lcEffectsSource = this.master.gamer.effects
    this.__lcEffectsDisposed = False
    this.__lcEffectsInitOrig()

def __lcEffectsKill():
    if this.__lcEffectsDisposed:
        return
    this.__lcEffectsDisposed = True
    _global.__lcStopTimer(this, "effectsTimer")
    source = this.__lcEffectsSource
    if source:
        source.removeEventListener(lol.events.PlayerEvent.UPDATE_EFFECTS, this, this.effectsUpdate)
        source.removeEventListener(lol.events.PlayerEvent.UPDATE_ONE_EFFECT, this, this.oneEffectUpdate)
    this.__lcEffectsSource = None
    this.__lcEffectsKillOrig()

def __lcSubscribeLabel(kind, owner, callback):
    # LEventDispatcher normally scans the entire queue for a duplicate.
    # setNick registers each fresh panel once per event. Preserve native
    # queue creation, event order and deduplication for repeat registrations.
    queue = this["__q_" + kind]
    if owner == this.__lcNewLabel and callback and not this.__lcSeen[kind]:
        this.__lcSeen[kind] = True
        if queue and len(queue) >= 1:
            queue.push([owner, callback])
            return
    this.__lcAddOrig(kind, owner, callback)

def __lcInitLabel(id, party, clan):
    native = lol.events.LEventDispatcher.prototype.addEventListener
    if this.id != None or not native or party.addEventListener != native or clan.addEventListener != native:
        this.__lcInfoNickOrig(id)
        return
    managers = [party, clan]
    i = 0
    try:
        while i < 2:
            manager = managers[i]
            manager.__lcNewLabel = this
            manager.__lcSeen = {}
            manager.__lcAddOrig = native
            manager.addEventListener = _global.__lcSubscribeLabel
            i = i + 1
        this.__lcInfoNickOrig(id)
    finally:
        while i > 0:
            i = i - 1
            manager = managers[i]
            manager.addEventListener = native
            manager.__lcNewLabel = None
            manager.__lcSeen = None
            manager.__lcAddOrig = None

def __lcSnapshotDeaths(queue, i):
    # rooms.snapshot_for sends consecutive newUser/health pairs, then the
    # local cooldown and effects before replaying existing deaths. A partial
    # snapshot, movement or any unexpected packet takes the normal path.
    dead = {}
    while (queue[i] and queue[i].messID == "lch" and queue[i]._source
           and queue[i]._source.indexOf("lch;newUser=") == 0
           and queue[i + 1] and queue[i + 1].messID == "usrUp"):
        i = i + 2
    if (queue[i] and queue[i].messID == "medCooldown"
            and queue[i + 1] and queue[i + 1].messID == "e_list"):
        i = i + 2
        while (queue[i] and queue[i].messID == "lch" and queue[i]._source
               and queue[i]._source.indexOf("lch;dead=") == 0):
            dead[queue[i]._source] = True
            i = i + 1
    return dead

def __lcAddNick(id):
    # Only skip a new, transient nameplate. The actor, collision, chat row
    # and death animation still follow the native events in FIFO order.
    batch = _global.__lcDispatch
    if batch and batch.joining and id and id != lol.core.player.Gamer.ID and not this.helperObjects[id]:
        join = batch.queue[batch.index]._source
        status = batch.queue[batch.index + 1]
        if (status and status.messID == "usrUp" and status._source
                and status._source.indexOf("usrUp;id=" + id + ";hcur=0;") == 0
                and join.indexOf("lch;newUser=" + id + ";") == 0 and join.indexOf(";rtype=-1;") >= 0):
            if not batch.dead:
                batch.dead = _global.__lcSnapshotDeaths(batch.queue, batch.index + 2)
            if batch.dead["lch;dead=" + id + ";"]:
                return
    return this.__lcAddNickOrig.apply(this, arguments)

def __lcInfoNick(id):
    this.__lcInfoDisposed = False
    if this._parent and this._parent._parent.helperObjects and this.id == None:
        _global.__lcInitLabel.apply(this, [id, lol.core.party.PartyManager.getInstance(), lol.core.clans.ClanInspector.getInstance()])
    else:
        this.__lcInfoNickOrig(id)
    this.__lcInfoPlayer = this.player
    this.__lcInfoParty = lol.core.party.PartyManager.getInstance()
    # DisplayLocScene.addNick publishes the panel by id before setNick.
    # Route per-player notifications once per scene instead of calling every
    # nameplate for every actor. Other clan subscriptions remain native.
    scene = this._parent._parent
    if scene and scene.helperObjects and scene.helperObjects[id] == this and not this.__lcLabelScene:
        inspector = lol.core.clans.ClanInspector.getInstance()
        kind = lol.core.clans.ClanEvent.OTHER_CLAN_MEMBER_ARRIVED
        if not scene.__lcLabels:
            scene.__lcLabels = []
            scene.__lcInspector = inspector
            inspector.addEventListener(kind, scene, _global.__lcLabelEvent)
        if scene.__lcInspector == inspector:
            inspector.removeEventListener(kind, this, this.clanNameUpdate)
            scene.__lcLabels.push(this)
            this.__lcLabelScene = scene

def __lcLabelEvent(event):
    if this.__lcDisposed:
        return
    changed = event.body.id
    if changed and changed != lol.core.player.Gamer.ID:
        panel = this.helperObjects[changed]
        if panel and panel.__lcLabelScene == this and not panel.__lcInfoDisposed:
            panel.clanNameUpdate(event)
        return
    # Our own clan can change every relation colour.
    i = len(this.__lcLabels)
    while i > 0:
        i = i - 1
        panel = this.__lcLabels[i]
        if panel and not panel.__lcInfoDisposed:
            panel.clanNameUpdate(event)

def __lcClanName(event):
    # ClanInspector broadcasts one entity for both userInfo and fellow.
    # Only its label changes. Our own clan and general membership events
    # can change every relation colour, so keep the full native refresh.
    if event and event.type == "OTHER_CLAN_MEMBER_ARRIVED" and event.body:
        changed = event.body.id
        if changed and changed != lol.core.player.Gamer.ID and this.id != None and changed != this.id:
            return
    this.__lcClanNameOrig()

def __lcInfoKill():
    if this.__lcInfoDisposed:
        return
    this.__lcInfoDisposed = True
    scene = this.__lcLabelScene
    if scene:
        this.__lcLabelScene = None
        if not scene.__lcDisposed:
            i = len(scene.__lcLabels)
            while i > 0:
                i = i - 1
                if scene.__lcLabels[i] == this:
                    scene.__lcLabels.splice(i, 1)
                    break
    inspector = lol.core.quests.QuestInspector.sInstance
    if inspector:
        inspector.removeEventListener("update", this, this.setNPCMark)
    _global.__lcStopTimer(this, "timer")
    _global.__lcStopTimer(this, "removePhraseInterval")
    party = this.__lcInfoParty
    events = lol.core.party.PartyEvent
    if party:
        # Native kill removes partyColorUpdate_pause, but setNick registered
        # partyColorUpdate. The dispatcher requires the same function object.
        types = [events.JOIN_TO_PARTY, events.DISBAND_PARTY, events.KICKED_FROM_PARTY, events.LEAVE_PARTY, events.PARTY_LIST_REFRESH]
        i = 0
        while i < len(types):
            party.removeEventListener(types[i], this, this.partyColorUpdate)
            i = i + 1
    player = this.__lcInfoPlayer
    if player:
        player.removeEventListener(lol.events.PlayerEvent.UPDATE_INFO, this, this.userInfoUpdate)
    this.__lcInfoKillOrig()
    this.__lcInfoParty = None
    this.__lcInfoPlayer = None

def __lcPrepareTimer(seconds):
    # A delayed Flash frame can skip the exact second native code waits for.
    # Retire the display timer once its deadline has passed as well.
    if getTimer() - this.startTimer >= seconds * 1000:
        this.timerFlag = False
        _global.__lcStopTimer(this, "timer")
        this.prepare_txt.text = ""
        return
    return this.__lcPrepareTimerOrig(seconds)

def __lcDisableTraderNotice():
    this.traderMessage_bool = False

def __lcFilter(name):
    if name == "persInfo":
        # The preceding window patch constructs this filter dynamically;
        # it has no persInfoArr field. Preserve that wrapper in the chain.
        return this.__lcFilterOrig(name)
    base = this[name + "Arr"]
    if not base:
        base = []
    return base.concat([lol.services.HotKeyEvent.CTRL, lol.services.HotKeyEvent.SHIFT])

def __lcStopTimer(owner, key):
    if owner[key] != None:
        clearInterval(owner[key])
        owner[key] = None

def __lcUnlisten(source, events, target):
    if not source:
        return
    i = 0
    while i < len(events):
        source.removeEventListener(events[i], target)
        i = i + 1

def __lcFormatEvent(template, data):
    # Only split the template. Substitutions can contain ampersands and
    # depend on current equipment, damage and player names.
    events = lol.services.GameEvents
    if kind(template) != "string":
        return events.__lcFormatOrig(template, data)
    parts = template.split("&")
    if len(parts) % 2 == 0:
        return events.__lcFormatOrig(template, data)
    result = parts[0]
    i = 1
    while i < len(parts):
        result = result + events.getProp(parts[i], data) + parts[i + 1]
        i = i + 2
    return result

def __lcSceneInit():
    events = lol.services.GameEvents
    if events and events.parseString and not events.__lcFormatOrig:
        events.__lcFormatOrig = events.parseString
        events.parseString = _global.__lcFormatEvent
    _global.__lcStopTimer(this, "areaInterval")
    this.__lcDisposed = False
    this.__lcState = lol.core.SceneShifter._ref
    this.__lcMaster = this.master
    this.__lcGamer = this.master.gamer
    this.__lcChat = this.master.chat
    this.__lcAttributes = this.master.gamer.attributes
    this.__lcEquipment = this.master.gamer.equipment
    this.__lcSceneInitOrig()
    # CursorManager subscribes in its constructor. The active walker can
    # already belong to a different character by the time kill runs.
    cursor = this.cursorManager
    if cursor:
        cursor.__lcKeys = lol.core.SceneShifter.hotKeyManager
        cursor.__lcWalker = this.__lcGamer.walker
        cursor.__lcMenu = lol.core.SceneShifter.contextMenuManager

def __lcCreateCells():
    # A previous scene may have prepared blank rows during regeneration.
    # Consume them once, never the active grid (it carries game state).
    previous = lol.core.SceneShifter.locationScreen.displayLoc.currentLocation.locationGrid
    fresh = previous.__lcFresh
    if fresh:
        previous.__lcFresh = None
    if fresh and fresh.gridW == this.gridW and fresh.gridH == this.gridH:
        this.CellsNum = fresh.CellsNum
        this.CellsGrid = fresh.CellsGrid
    else:
        this.CellsNum = []
        this.CellsGrid = []
    _global.__lcFillCells(this, False)

def __lcPrepareCells(source):
    width = source.gridW
    height = source.gridH
    # One blank grid at most, bounded to the size of Abu Hamed.
    if not (width > 0 and height > 0 and width <= 128 and width * height <= 8192):
        return
    fresh = source.__lcFresh
    if not fresh:
        fresh = {"gridW":width, "gridH":height, "CellsGrid":[], "CellsNum":[]}
        source.__lcFresh = fresh
    if len(fresh.CellsGrid) < height:
        _global.__lcFillCells(fresh, True)

def __lcFillCells(target, sliceRows):
    width = target.gridW
    height = target.gridH
    cells = target.CellsNum
    grid = target.CellsGrid
    cls = lol.core.location
    scale = Math.sqrt(3) / 2
    n = len(cells)
    y = len(grid)
    # Yield on a complete row. A coarse clock cannot bypass the cell cap.
    if sliceRows:
        deadline = getTimer() + 3
        stop = n + 512
    while y < height:
        row = []
        grid[y] = row
        shift = (y % 2) / 2
        ry = y * scale
        x = 0
        while x < width:
            cell = new(cls.HexCell, n, x, y, x + shift, ry)
            cells[n] = cell
            row[x] = cell
            n = n + 1
            x = x + 1
        y = y + 1
        if sliceRows and (n + width > stop or getTimer() >= deadline):
            return

def __lcHexCoord(text, offX, offY, stride):
    # Only the long, unshifted zone/obstacle strings. Keep the native
    # decoder authoritative and never return the private template.
    if kind(text) != "string" or offX or offY or (stride and stride != 5):
        return this.__lcHexOrig(text, offX, offY, stride)
    if len(text) < 256 or len(text) > 32768:
        return this.__lcHexOrig(text, offX, offY, stride)
    saved = this.__lcZones
    if stride:
        saved = this.__lcObstacles
    if not saved or saved.text != text:
        saved = {"text":text, "points":this.__lcHexOrig(text, offX, offY, stride)}
        if stride:
            this.__lcObstacles = saved
        else:
            this.__lcZones = saved
    points = saved.points
    result = []
    i = 0
    while i < len(points):
        p = points[i]
        result[i] = {"x":p.x, "y":p.y, "x16":p.x16, "y16":p.y16}
        i = i + 1
    return result

def __lcSearchWay(x1, y1, x2, y2, zx, zy, ww, hh):
    dx = Math.abs(x2 - x1)
    dy = Math.abs(y2 - y1)
    span = Math.max(dx, dy)
    # A hex step changes either coordinate by at most one. Leaving the
    # padded box and coming back takes at least dx + 2*(px+1) steps
    # (or dy + 2*(py+1)), strictly more than limit. Thus all shortest
    # paths, including native tie breaks, fit if the result passes below.
    if (span > 0 and span <= 12 and ww * hh >= 1200
            and x1 >= 0 and y1 >= 0 and x2 >= 0 and y2 >= 0
            and x1 < ww and x2 < ww and y1 < hh and y2 < hh):
        limit = span + 3
        px = Math.floor((limit - dx) / 2)
        py = Math.floor((limit - dy) / 2)
        left = Math.max(0, Math.min(x1, x2) - px)
        top = Math.max(0, Math.min(y1, y2) - py)
        width = Math.min(ww, Math.max(x1, x2) + px + 1) - left
        height = Math.min(hh, Math.max(y1, y2) + py + 1) - top
        path = this.__lcSearchWayOrig(x1 - left, y1 - top, x2 - left, y2 - top, zx + left, zy + top, width, height)
        if path and len(path) > 0 and len(path) <= limit:
            last = path[len(path) - 1]
            if last[0] == x2 + zx and last[1] == y2 + zy:
                return path
    # Detours, inaccessible cells and large moves keep the original search.
    return this.__lcSearchWayOrig(x1, y1, x2, y2, zx, zy, ww, hh)

def __lcFinishPart(obj):
    # LocWalker starts the next edge before finishPart. Native depth sorting
    # needs the completed cell, but moveSceneObject also snaps the sprite to
    # it. If the scene frame ran first, restore the position already emitted
    # by the walker without ticking it or replaying a movement event.
    this.__lcFinishPartOrig(obj)
    walker = obj.walker
    if not walker or walker.id != 0 or this.__lcDisposed or walker != this.__lcGamer.walker:
        return
    if not walker.__walkActive or walker.__bfStoppingMove or this.currentLocation != this.master.currentLocation:
        return
    if walker.finishTime != 200 or not (walker.moveTime > 0 and walker.moveTime <= 200) or not walker.path or not walker.path[0]:
        return
    figure = this.playerList[0]
    if figure and figure.behavior == "run" and figure.isActive and not figure.locked:
        this.placeWalker(figure, walker.x, walker.y)

def __lcPlaceWalker(figure, x, y):
    this.__lcPlaceOrig(figure, x, y)
    if figure and figure.id != None and this.playerList[figure.id] == figure and figure.__lcFootY != figure._y:
        figure.__lcFootY = figure._y
        this.__lcActorsDirty = True

def __lcOrderRun(rows, start, end):
    # Reuse occupied depths only. Removals can leave holes in native depths.
    order = []
    slots = []
    i = start
    while i < end:
        row = rows[i]
        item = {}
        item.row = row
        # MovieClip coordinates are in twips. Tie-break by original order.
        item.key = Math.round(row.sprite._y * 20) * (end - start) + i
        order.push(item)
        slot = {}
        slot.depth = row.sprite.getDepth()
        slots.push(slot)
        i = i + 1
    order.sortOn("key", 16)
    slots.sortOn("depth", 16)
    i = 0
    while i < end - start:
        row = order[i].row
        depth = slots[i].depth
        if row.sprite.getDepth() != depth:
            row.sprite.swapDepths(depth)
        rows[start + i] = row
        i = i + 1

def __lcActors(rows, players):
    # Never carry a character across scenery, a bag or a retired clip.
    start = 0
    i = 0
    size = len(rows)
    inverted = False
    while i <= size:
        row = rows[i]
        # A loot row is a depth barrier. Avoid its MovieClip getter every frame.
        sprite = row and not row.__lootRow and row.type == "dynamic" and row.sprite
        if sprite and sprite.id != None and players[sprite.id] == sprite and sprite._y != None:
            y = sprite._y
            depth = sprite.getDepth()
            if i > start and (y < lastY or depth < lastDepth):
                inverted = True
            lastY = y
            lastDepth = depth
            i = i + 1
        else:
            if inverted:
                _global.__lcOrderRun(rows, start, i)
                inverted = False
            # Consecutive loot rows form one barrier. Resume at the next
            # candidate without touching the clips or changing their order.
            i = i + 1
            while i < size and rows[i].__lootRow:
                i = i + 1
            start = i

def __lcSceneFrame():
    # Keep the native depth/camera event. Never advance LocWalker or dispatch
    # position/finishPart from a render callback.
    if this.__bagQueue:
        _global.__bagPaint(this)
    redraw = this.depthManager.redrawSceneFlag
    this.__lcSceneFrameOrig()
    _global.__lcProject.apply(this, [])
    if not this.__lcDisposed and (redraw or this.__lcActorsDirty) and this.depthManager.objectList and this.currentLocation == this.master.currentLocation:
        this.__lcActorsDirty = False
        _global.__lcActors(this.depthManager.objectList, this.playerList)
    if not this.__lcDisposed and this.master.currentState == "dead" and this.currentLocation == this.master.currentLocation:
        _global.__lcPrepareCells(this.currentLocation.locationGrid)

def __lcProject():
    walker = this.__lcGamer.walker
    if not walker or not walker.__walkActive or walker.__bfStoppingMove or this.__lcDisposed:
        return
    if this.currentLocation != this.master.currentLocation or walker.id != 0:
        return
    figure = this.playerList[0]
    if not figure or figure.behavior != "run" or figure.locked or not figure.isActive:
        return
    if not walker.path or not walker.path[0] or walker.finishTime != 200:
        return
    target = walker.path[0]
    if target.rx == None or target.ry == None or walker.moveTime == None or walker.startTime == None:
        return
    remaining = walker.finishTime - walker.moveTime
    delta = getTimer() - walker.startTime - walker.moveTime
    if remaining <= 0 or delta < 0:
        return
    # Limit the visual lead to one native tick and never look beyond the
    # active edge. At delta zero use exactly the walker's current position.
    if delta > 40:
        delta = 40
    if delta > remaining:
        delta = remaining
    fraction = delta / remaining
    x = walker.x + (target.rx - walker.x) * fraction
    y = walker.y + (target.ry - walker.y) * fraction
    this.placeWalker(figure, x, y)

def __lcDetachCharacter(actor):
    # Char.id registers its own callback in addition to the scene's.
    # Only detach this sprite, never the replacement sharing its driver.
    if actor and actor.driver:
        equipment = actor.driver.equipment
        if equipment and equipment.removeEventListener and actor.changeWeapon:
            equipment.removeEventListener("changePrimary", actor, actor.changeWeapon)
        item = actor.driver.primaryItem
        if item and item.removeEventListener and actor.primItemUpdate:
            item.removeEventListener("itemUpdate", actor, actor.primItemUpdate)

def __lcRemoveCharacter(event):
    if this.currentLocation and this.currentLocation.__lcReplacing:
        return
    key = event
    if event and event.player:
        key = event.player.id
    if this.playerList:
        retired = this.playerList[key]
        _global.__lcDetachCharacter(retired)
    result = this.__lcRemoveCharacterOrig(event)
    # The clip keeps fading after native removal. A returning player can
    # already need the same walker name, which aliases depth lookups in AVM1.
    # Leave the animation and its timeout on the original clip.
    if (retired and retired._parent and retired._parent == this.core_mc
            and retired._name == "walker" + key and this.playerList[key] == retired
            and this.helperObjects and not this.helperObjects[key]):
        this.__lcFadeID = (this.__lcFadeID or 0) + 1
        retired._name = "__lcFading" + this.__lcFadeID
    return result

def __lcDetachLabels(scene, manager, kinds):
    # Compact in place so live listeners retain both their order and the
    # queue object. Native per-panel kill still releases every other resource.
    k = 0
    while k < len(kinds):
        queue = manager["__q_" + kinds[k]]
        k = k + 1
        if queue and len(queue) >= 16:
            i = 0
            keep = 0
            while i < len(queue):
                entry = queue[i]
                if not entry or not entry[0] or entry[0].__lcLabelScene != scene:
                    if keep != i:
                        queue[keep] = entry
                    keep = keep + 1
                i = i + 1
            if keep < i:
                queue.splice(keep, i - keep)

def __lcSceneKill():
    if this.__lcDisposed:
        return
    this.__lcDisposed = True
    if this.currentLocation.locationGrid.__lcFresh:
        this.currentLocation.locationGrid.__lcFresh = None
    _global.__lcStopTimer(this, "areaInterval")
    _global.__lcStopTimer(this, "spt_int")
    if this.__lcInspector:
        this.__lcInspector.removeEventListener(lol.core.clans.ClanEvent.OTHER_CLAN_MEMBER_ARRIVED, this, _global.__lcLabelEvent)
        if len(this.__lcLabels) >= 16:
            c = lol.core.clans.ClanEvent
            p = lol.core.party.PartyEvent
            _global.__lcDetachLabels(this, this.__lcInspector, [c.CLAN_LIST_UPDATE, c.CLAN_LEAVE_SUCCES, c.KICKED_FROM_CLAN, c.CLAN_INVITE_ANSWER_SUCCES, c.NEW_CLAN_MEMBER_ADDED])
            _global.__lcDetachLabels(this, lol.core.party.PartyManager.getInstance(), [p.JOIN_TO_PARTY, p.DISBAND_PARTY, p.KICKED_FROM_PARTY, p.LEAVE_PARTY, p.PARTY_LIST_REFRESH])
        this.__lcInspector = None
        this.__lcLabels = None
    # Native scene kill never calls kill on the surviving name/health panels.
    _global.__lcDetachCharacters(this.playerList)
    _global.__lcKillHelpers(this.helperObjects)
    _global.__lcUnlisten(this.currentLocation, ["addPlayer", "removePlayer", "position", "finishPart", "finishMove", "aim", "fireAck", "dead", "enemy", "addBag", "removeBag"], this)
    state = this.__lcState
    if state:
        state.removeEventListener("sceneEnabled", this)
    master = this.__lcMaster
    if master:
        master.removeEventListener(lol.events.PlayerEvent.UPDATE_STATE, this, this.userStateUpdate)
    gamer = this.__lcGamer
    if gamer:
        gamer.removeEventListener(lol.events.PlayerEvent.UPDATE_STATE, this, this.gamerUpdate)
    if this.__lcAttributes:
        this.__lcAttributes.removeEventListener(lol.events.PlayerEvent.UPDATE_PARAMS, this, this.gamerUpdate)
    if this.__lcEquipment:
        this.__lcEquipment.removeEventListener("changePrimary", this)
    if this.__lcChat:
        this.__lcChat.removeEventListener("refresh", this, this.chatRefreshed)
    # LocBuilder.kill is empty. A transition can interrupt either overlay
    # before the corresponding key-up releases its private bitmap.
    builder = this.lBuilder
    if builder:
        builder.target.removeEventListener("enterFrame", builder)
        _global.__lcStopTimer(builder, "spt_int")
        if builder.frontBM:
            builder.clearFronts()
        if builder.obstBM:
            builder.clearObstacles()
    # Transfer at most one static bitmap to the next scene.
    if this.bg_mc and this.bg_mc.backgroundBM:
        cached = _global.__lcBackdropCache
        if cached and cached.image == this.bg_mc.backgroundBM:
            cached.retired = True
        else:
            this.bg_mc.backgroundBM.dispose()
        this.bg_mc.backgroundBM = None
    this.__lcSceneKillOrig()
    this.__lcState = None
    this.__lcMaster = None
    this.__lcGamer = None
    this.__lcChat = None
    this.__lcAttributes = None
    this.__lcEquipment = None

def __lcCursorKill():
    # moveHexCursor starts this clock over an exit. Native kill removes
    # mouse/key listeners but leaves the repeating timer and scene alive.
    _global.__lcStopTimer(this, "exitTimer")
    if this.__lcKeys:
        this.__lcKeys.removeEventListener(lol.services.HotKeyEvent.SPACE, this, this.spacePress)
        this.__lcKeys = None
    if this.__lcWalker:
        this.__lcWalker.removeEventListener("finishPart", this, this.calcDistance)
        this.__lcWalker = None
    if this.__lcMenu and this.sfManager:
        this.__lcMenu.removeEventListener("selectItem", this.sfManager, this.sfManager.clickContext)
    this.__lcMenu = None
    # TargetList subscribes independently, even when it has no current target.
    if this.targetList:
        Key.removeListener(this.targetList)
    return this.__lcCursorKillOrig()

def __lcLocationInit():
    if this.__lcLocationClosed:
        return
    this.__lcLocationInitOrig()
    this.__lcGenerator = this.master.locGen
    this.__lcEffects = this.master.gamer.effects
    this.__lcLocation = this.currentLocation

def __lcLocationKill():
    # The original init is deferred. Do not let a retired panel subscribe
    # after teardown, or dispatch exitEnabled while stopping its display.
    if this.__lcLocationClosed:
        return
    this.__lcLocationClosed = True
    if this.__lcGenerator:
        this.__lcGenerator.removeEventListener("locLoaded", this)
        this.__lcGenerator = None
    if this.__lcEffects:
        this.__lcEffects.removeEventListener(lol.events.PlayerEvent.NEED_OPEN_FXPAN, this, this.effectsUpdate)
        this.__lcEffects = None
    if this.__lcLocation:
        this.__lcLocation.removeEventListener("warState", this)
        this.__lcLocation.removeEventListener("startExitTimer", this, this.startExitTimer)
        this.__lcLocation.removeEventListener("addPlayer", this, this.addPlayer)
        this.__lcLocation = None
    if this.BG_Manager:
        this.BG_Manager.removeEventListener(lol.core.battlegrounds.BattleGroundManager.BG_EVENT_PREPARE_TIME, this, this.startBGPrepareTimer)
    if this.timer_mc:
        this.timer_mc.onEnterFrame = None
    return this.__lcLocationKillOrig()

def __lcSlideKill():
    # Native SlideWindowContainer kills only the contents. Calling each
    # SimpleWindow.kill as well would run the content destructor twice.
    i = 0
    while this.windowList and i < len(this.windowList):
        panel = this.windowList[i]
        if panel:
            lol.core.SceneShifter._ref.removeEventListener("resizeStage", panel)
        i = i + 1
    return this.__lcSlideKillOrig()

def __lcModalRemove():
    # Native closeWindow may reuse this clip's path before onUnload runs.
    _global.__lcModalUnload.apply(this, [])
    return this.__lcRemoveOrig()

def __lcModalUnload():
    lol.core.SceneShifter._ref.removeEventListener("resizeStage", this)
    lol.core.SceneShifter.chat.removeEventListener("chatRes", this)

def __lcMiniInit():
    if not this.__lcMiniDisposed:
        return this.__lcMiniInitOrig()

def __lcMiniDetach(panel):
    # MiniMapPan attaches locMM twice on initial display and replaces it
    # again after closing. Its DisplayMM has no native kill method.
    view = panel.content
    if not view or view.__lcRetired:
        return
    view.__lcRetired = True
    if view.onEnterFrame == _global.__lcMiniPaint:
        view.onEnterFrame = None
    inspector = lol.core.quests.QuestInspector.sInstance
    if inspector:
        inspector.removeEventListener("update", view, view.questUpdate)
    _global.__lcUnlisten(view.currentLocation, ["addPlayer", "removePlayer", "dead", "finishPart", "enemy"], view)

def __lcMiniPaint():
    this.onEnterFrame = None
    if not this.__lcRetired:
        this.__lcMiniUpdateOrig()

def __lcMiniUpdate(event):
    # A status burst rebuilds exactly the same set of minimap clips several
    # times before Flash can draw. Keep the last state for the next frame.
    if this.__lcRetired:
        return
    if event.target.__lcReading and (not this.onEnterFrame or this.onEnterFrame == _global.__lcMiniPaint):
        this.onEnterFrame = _global.__lcMiniPaint
        return
    if this.onEnterFrame == _global.__lcMiniPaint:
        this.onEnterFrame = None
    this.__lcMiniUpdateOrig()

def __lcDailyStatus(event):
    # Each location entry sends q_sys again. Native q_sys stores only
    # the latest interval ID, so retire the previous one before replacing it.
    _global.__lcStopTimer(this, "TimerForResetDailyes")
    this.__lcDailyStatusOrig(event)

def __lcQuestList(event):
    # A chest hand-in adds one task. Native q_list replaces the type-to-ID
    # map still needed by late static replies from the initial journal.
    pending = this.cqList
    this.__lcQuestListOrig(event)
    if event.param.q_append and pending:
        kind = event.param.q_types[0]
        pending[kind] = this.cqList[kind]
        this.cqList = pending

def __lcStatusDispatch(event):
    # Only the synchronous status handler carries this scope. Explicit
    # refreshes, hand-ins and asynchronous name updates still reach everyone.
    data = event.param
    this.__lcReading = data.type
    if data.q_refresh:
        # Keep the native quest model and marker events, without completing a pending read.
        quest = this.createQuest(data.type)
        quest.addEventListener("questUpdate", this, this.questNameUpdateHandler)
        quest.q_type = data.q_type
        quest.available = data.status
        if data.status:
            quest.setName(data.name)
        else:
            this.questUpdate()
    else:
        this.__lcStatusOrig(event)

def __lcKillProgress(event):
    this.__lcProgress = event.param
    this.__lcKillOrig(event)

def __lcBringProgress(event):
    this.__lcProgress = event.param
    this.__lcBringOrig(event)

def __lcDeliverProgress(event):
    this.__lcProgress = event.param
    this.__lcDeliverOrig(event)

def __lcQuestAck():
    # q_di_* also arrives unsolicited on acceptance, kills and inventory
    # changes. Always let the native handler update the journal, but only
    # spend a read slot on the requested instance.
    if lol.core.quests.QuestInspector.callCount <= 0:
        return
    if this.__lcProgress:
        if this.__lcWaitingID == None or this.__lcProgress.q_id != this.__lcWaitingID:
            return
        this.__lcWaitingID = None
    this.__lcUpdateOrig()

def __lcBossColor():
    info = this.player.playerInfo
    this.__lcBarmaley = this.player.isMob and info.persType == 4945 and info.name == "Бармалей"
    if this.__lcBarmaley:
        this.relation = "enemy"
    else:
        this.__lcColorOrig()

def __lcDamageNumber(clip, duration):
    if this.__lcBarmaley:
        clip._y = 0 - 18
    this.__lcDamageOrig(clip, duration)

def __lcTreeCaption(panel):
    if panel.player.playerInfo.persType == 6538:
        # placeWalker anchors CharInfo 100 px above the feet. The star is
        # 158 px up, the label centre 8 px below its origin. Leave 9 px.
        # The star is six pixels left of the walker origin.
        if not panel.__lcTreeAligned:
            panel.info_txt._x = panel.info_txt._x - 6
            panel.infoShadow_txt._x = panel.infoShadow_txt._x - 6
            panel.__lcTreeAligned = True
        panel.info_txt._y = 0 - 75
        panel.infoShadow_txt._y = panel.info_txt._y + 1
        if panel.npcMark:
            panel.npcMark._x = 0 - 6
            panel.npcMark._y = panel.info_txt._y

def __lcNPCMark(event):
    if this.__lcInfoDisposed:
        return
    # userInfoUpdate also calls setNPCMark() directly. On return the
    # minimap may have drawn before NPC info, with all statuses cached
    # and thus no later quest event to correct its markers.
    if not event:
        view = lol.core.SceneShifter.locationScreen.miniMapPan.content
        if view and view.__lcMiniUpdateOrig and not view.__lcRetired and not view.onEnterFrame:
            view.onEnterFrame = _global.__lcMiniPaint
    q = event.target.__lcReading
    npc = this.player
    if q and not event.quest and npc.hasQuest and not npc.hasQuest(q, "get") and not npc.hasQuest(q, "take"):
        return
    result = this.__lcNPCMarkOrig(event)
    _global.__lcTreeCaption(this)
    return result

def __lcMiniShow(show):
    # Both doLater and the slide queues can finish after a scene switch.
    if not this.__lcMiniDisposed:
        _global.__lcMiniDetach(this)
        return this.__lcMiniShowOrig(show)

def __lcMiniKill():
    if this.__lcMiniDisposed:
        return
    this.__lcMiniDisposed = True
    _global.__lcMiniDetach(this)
    this.onEnterFrame = None
    if this.openEQ.run:
        this.openEQ.Break()
    if this.closeEQ.run:
        this.closeEQ.Break()
    if this.locationMap:
        this.locationMap.removeEventListener("position", this)
    lol.core.SceneShifter._ref.removeEventListener("resizeStage", this)
    return this.__lcMiniKillOrig()

def __lcGlobalInit():
    # The constructor queues init via doLater. A fast return to a location
    # can retire this panel before its subscriptions have even been made.
    if this.__lcGlobalClosed:
        return
    this.__lcGlobalGamer = this.master.gamer
    this.__lcGlobalWalker = this.master.globalMap.gamer.walker
    return this.__lcGlobalInitOrig()

def __lcGlobalKill():
    if this.__lcGlobalClosed:
        return
    this.__lcGlobalClosed = True
    Key.removeListener(this)
    Mouse.removeListener(this)
    if this.globalMapFrame:
        Key.removeListener(this.globalMapFrame)
    if this.tStopMove:
        this.tStopMove.Clear()
    lol.core.SceneShifter._ref.removeEventListener("resizeStage", this)
    this.master.removeEventListener("changeWorld", this, this.chWAck)
    # Native kill omits gamerUiUpd, so LEventDispatcher looks for uiUpd
    # instead. The player and walker may already have been replaced.
    gamer = this.__lcGlobalGamer
    if gamer:
        gamer.removeEventListener("uiUpd", this, this.gamerUiUpd)
    this.__lcGlobalGamer = None
    walker = this.__lcGlobalWalker or this.globalMap.gamer.walker
    if walker:
        walker.removeEventListener("stopMove", this, this.stopMoveGamer)
        walker.removeEventListener("startMove", this, this.startMoveGamer)
    this.__lcGlobalWalker = None
    return this.__lcGlobalKillOrig()

def __lcMapInit():
    _global.__lcDropBackdrop()
    if this.__lcMapDisposed:
        return
    this.__lcMapMenu = lol.core.SceneShifter.contextMenuManager
    this.__lcMapModel = this.globalMap
    this.__lcMapWalker = this.globalMap.gamer.walker
    this.__lcMapInitOrig()

def __lcMapKill():
    if this.__lcMapDisposed:
        return
    this.__lcMapDisposed = True
    this.onEnterFrame = None
    _global.__lcStopTimer(this, "spt_int")
    if this.__lcMapMenu:
        this.__lcMapMenu.removeEventListener("selectItem", this, this.clickContext)
        this.__lcMapMenu = None
    if this.__lcMapModel:
        # DisplayGlobalMap.globalMap is a getter for master.globalMap.
        # Native kill can therefore see a different model after a switch.
        _global.__lcUnlisten(this.__lcMapModel, ["addPlayer", "faraway", "near", "lost", "position"], this)
    if this.__lcMapWalker:
        this.__lcMapWalker.removeEventListener("position", this, this.observePlayer)
    this.__lcMapWalker = None
    this.__lcMapModel = None
    this.__lcMapKillOrig()

def __lcDropBackdrop():
    last = _global.__lcBackdropCache
    _global.__lcBackdropCache = None
    if last and last.retired:
        last.image.dispose()

def __lcBackdrop(info):
    # Reattach only the finished static layer. Never retain a grid, a
    # location, a display clip, or any of the actors drawn above it.
    last = _global.__lcBackdropCache
    back = info.back
    if not back or back.fx or back.resType != "lib" or not back.id or back.id.substring(len(back.id) - 4) != ".jpg" or len(info.bgDecorations) > 0:
        _global.__lcDropBackdrop()
        return this.__lcBackdropOrig(info)
    src = lol.display.SourceLibrary._lib.store_arr[info.libraryID]
    grid = lol.core.Master.getInstance().currentLocation.locationGrid
    if not src or src.status != "loaded" or src.cont_mc._totalframes != 1 or not grid or not grid.zone_arr:
        _global.__lcDropBackdrop()
        return this.__lcBackdropOrig(info)
    w = grid.gridW * lol.core.location.LocationGrid.cellW
    h = grid.gridH * lol.core.location.LocationGrid.cellH
    if w <= 0 or h <= 0 or w * h > 5000000:
        _global.__lcDropBackdrop()
        return this.__lcBackdropOrig(info)
    # Zone overlays depend on their ordered grid coordinates.
    cells = []
    i = 0
    while i < len(grid.zone_arr):
        cells.push(grid.zone_arr[i].num)
        i = i + 1
    zones = cells.join(",")
    if last and last.retired and last.key == src.cont_mc.__lcBackdropKey and last.lib == info.libraryID and last.url == src.sourceURL and last.loc == info.locID and last.id == back.id and last.zones == zones and last.image.width == w and last.image.height == h:
        this.backgroundBM = last.image
        this.attachBitmap(last.image, 1)
        last.retired = False
        return
    _global.__lcDropBackdrop()
    # SpriteSource.getFromLib draws into a new BitmapData each time. Use
    # that private JPEG directly, never an image from the shared art cache.
    image = None
    if src.__lcFromLibOrig and this.drawZones:
        image = src.__lcFromLibOrig(back.id)
    if image and image.width > 0 and image.height > 0:
        if image.width != w or image.height != h:
            # Match fillBackground's tiling and edge clipping for other sizes.
            canvas = new(flash.display.BitmapData, w, h, True, 0)
            rect = image.rectangle
            x = 0
            while x < w:
                y = 0
                while y < h:
                    canvas.copyPixels(image, rect, new(flash.geom.Point, x, y))
                    y = y + image.height
                x = x + image.width
            image.dispose()
            image = canvas
        # Attaching first would invalidate the display on every zone draw.
        this.backgroundBM = image
        this.drawZones(info)
        this.attachBitmap(image, 1)
    else:
        this.__lcBackdropOrig(info)
    if this.backgroundBM and this.backgroundBM.width == w and this.backgroundBM.height == h:
        src.cont_mc.__lcBackdropKey = {}
        saved = {"key":src.cont_mc.__lcBackdropKey, "url":src.sourceURL, "lib":info.libraryID, "image":this.backgroundBM, "loc":info.locID, "id":back.id, "zones":zones}
        _global.__lcBackdropCache = saved

def __lcLocationSources(locInfo):
    # LocGen has just populated zone_arr in locInfo.zones order. Remove
    # the orphan east exit before drawing zoneHex or checking finishMove.
    if locInfo.locID == 192:
        zones = this.generatedLoc.locationGrid.zone_arr
        i = len(zones)
        while i > 0:
            i = i - 1
            if zones[i].num == 4991:
                zones[i].zone = False
                zones.splice(i, 1)
                locInfo.zones.splice(i, 1)
    return this.__lcLocationSourcesOrig(locInfo)

def __lcBuild():
    # The same exported PNG may be placed many times. Share its read-only
    # pixels, never its position, clip or depth. Reuse across builds only
    # for the same retired backdrop and the exact loaded library instance.
    info = this.currentLocation.locInfo
    name = info.libraryID
    src = lol.display.SourceLibrary._lib.store_arr[name]
    if not src or src.status != "loaded" or src.cont_mc._totalframes != 1:
        return this.__lcBuildOrig()
    last = _global.__lcBackdropCache
    if (last and last.retired and last.art and last.key == src.cont_mc.__lcBackdropKey
            and last.lib == name and last.loc == info.locID and last.url == src.sourceURL):
        src.__lcArt = last.art
        src.__lcArtBytes = last.artBytes
        last.art = None
    else:
        src.__lcArt = {}
        src.__lcArtBytes = 0
    _global.__lcBuildOnce(this, src, _global.__lcLastProp)

def __lcBuildOnce(builder, src, previous):
    # LDParser expands each sprite into consecutive placements. Hold only
    # the last attached image, and only during the synchronous build.
    _global.__lcLastProp = {}
    builder.__lcBuildOrig()
    saved = _global.__lcBackdropCache
    info = builder.currentLocation.locInfo
    if (saved and not saved.retired and saved.key == src.cont_mc.__lcBackdropKey
            and saved.lib == info.libraryID and saved.loc == info.locID):
        saved.art = src.__lcArt
        saved.artBytes = src.__lcArtBytes

def __lcFromLib(linkID):
    art = this.__lcArt
    if art == None or not linkID or linkID.substring(len(linkID) - 4) != ".png":
        return this.__lcFromLibOrig(linkID)
    cached = art[linkID]
    if cached and cached.width > 0 and cached.height > 0:
        return cached
    image = this.__lcFromLibOrig(linkID)
    if image and image.width > 0 and image.height > 0:
        size = image.width * image.height * 4
        # Up to 16 MiB of pixels already attached to this scene. The
        # backdrop owns at most one library, never the scene or its clips.
        if size <= 4194304 and this.__lcArtBytes + size <= 16777216:
            this.__lcArtBytes = this.__lcArtBytes + size
            art[linkID] = image
    return image

def __lcLoadLocation(locID):
    if _global.__lcBackdropCache and _global.__lcBackdropCache.loc != locID:
        _global.__lcDropBackdrop()
    # A second lcall can replace an in-flight Location before lenter.
    # Its constructor already subscribed to roster and combat events.
    pending = this.generatedLoc
    if pending and pending.master and pending.master.currentLocation != pending:
        pending.kill()
    return this.__lcLoadLocationOrig(locID)

def __lcLoaded(event):
    # Duplicate completion would enqueue a second lenterAck. Only one
    # lenter arrives, leaving the other callback to consume the next cmdAck.
    scene = this.generatedLoc
    if not scene or scene.__lcLoadedOnce:
        return
    scene.__lcLoadedOnce = True
    return this.__lcLoadedOrig(event)

def __lcWorldKill():
    # Master discards this Location on transition. Its only removeBag
    # listener is the retiring scene, which releases all focuses on kill.
    # Avoid walking and sorting that scene again for each discarded cell.
    if this.lootBagList and len(this.lootBagList) >= 64:
        this.lootBagList.length = 0
    master = this.master
    if not master or master.currentLocation != this or not master.lloaded or not master.lgetted:
        return this.__lcWorldKillOrig()
    # Master.lenter immediately replaces the entire display in this case.
    # Each native removeItem calls quickRemoveItem, chekSize and align.
    # Retire the rows and their listeners immediately, then lay out this
    # list once. A failed transition may still leave visible rows.
    chat = lol.core.SceneShifter.chat
    remove = None
    if chat and chat.location == this:
        users = chat.userList
        if users and users.listItemLink == "chatItem" and users.items_arr and len(users.items_arr) > 1:
            proto = lol.gpui.controls.GPUIList.prototype
            if (users.removeItem and users.removeItem == proto.removeItem
                and users.quickRemoveItem and users.quickRemoveItem == proto.quickRemoveItem
                and users.align == proto.align and users.chekSize == proto.chekSize):
                remove = users.removeItem
                users.removeItem = users.quickRemoveItem
    this.__lcReplacing = True
    try:
        result = this.__lcWorldKillOrig()
    finally:
        this.__lcReplacing = False
        if remove:
            users.removeItem = remove
            users.chekSize()
            users.align()
    return result

def __lcFocus(target):
    # Newly created characters and bags are appended just before setColor.
    entries = this.sf_arr
    # Actor highlights repeatedly query the same clip during combat.
    # An index can move on any removal. Never reuse it by player id.
    if target and target.__lcActorSlot != None and entries:
        entry = entries[target.__lcActorSlot]
        if entry and entry.target == target:
            return entry
    if entries and len(entries) > 0:
        tail = entries[len(entries) - 1]
        if tail and tail.target == target:
            return tail
    # addPlayer registers the fresh walker before publishing it in
    # playerList or assigning scObj. Remember only its append slot.
    if target and target.driver and not target.scObj and target.cont_mc and target.__lcActorSlot == None:
        scene = target._parent._parent
        if (scene and scene.core_mc == target._parent and scene.cursorManager.sfManager == this
                and target.id != None and target._name == "walker" + target.id
                and scene.playerList != None and scene.playerList[target.id] != target and entries != None):
            target.__lcActorSlot = len(entries)
            return
    # addBag attaches a new clip and installs its focus before assigning
    # scObj. Only its first registration can skip the linear lookup.
    if target and target.driver and not target.scObj and not target.__lcBagFocus:
        if target._name == "lootBag_" + target.pos:
            target.__lcBagFocus = True
            if entries != None:
                target.__lcFocusSlot = len(entries)
                this.__lcBagSerial = (this.__lcBagSerial or 0) + 1
                target.__lcBagSerial = this.__lcBagSerial
            return
    if target and target.__lcBagFocus and target.scObj and entries and this.getIndex:
        index = this.getIndex(target)
        if index != None:
            return entries[index]
        return
    if target and target.scObj and target.id != None and entries and this.getIndex:
        if target._name == "walker" + target.id:
            index = this.getIndex(target)
            target.__lcActorSlot = index
            if index != None:
                return entries[index]
            return
    return this.__lcFocusOrig(target)

def __lcFindBag(target):
    # Removing a focus preserves the order of the remaining bag serials.
    # Skip intervening players, but only accept the exact clip.
    entries = this.sf_arr
    if target.__lcBagSerial and len(entries) >= 96:
        lo = 0
        hi = len(entries)
        while lo < hi:
            mid = Math.floor((lo + hi) / 2)
            i = mid
            while i < hi and not entries[i].target.__lcBagSerial:
                i = i + 1
            if i == hi:
                hi = mid
                continue
            other = entries[i].target
            if other == target:
                return i
            if other.__lcBagSerial < target.__lcBagSerial:
                lo = i + 1
            else:
                hi = mid
    return this.__lcFocusIndexOrig(target)

def __lcFocusIndex(target):
    # removeFocus calls getIndex after the hover callbacks. A callback
    # can replace a player or shift the list, so check the clip again.
    if target and target.__lcActorSlot != None:
        index = target.__lcActorSlot
        entries = this.sf_arr
        entry = entries[index]
        if entry and entry.target == target:
            return index
        # Removing earlier entries shifts a live clip toward the front.
        # Probe only nearby slots in dense scenes, then use native lookup.
        if len(entries) >= 96:
            if index > len(entries):
                index = len(entries)
            limit = index - 8
            while index > 0 and index > limit:
                index = index - 1
                entry = entries[index]
                if entry and entry.target == target:
                    return index
    # Removing a bag looks up the same clip three times. Consecutive
    # removals often shift the next bag into that same slot. Store only
    # a numeric hint and recheck identity after every callback or splice.
    if target and target.__lcBagFocus:
        entries = this.sf_arr
        index = this.__lcBagSlot
        if index != None and entries[index] and entries[index].target == target:
            return index
        # The append slot stays valid until an earlier focus is removed.
        index = target.__lcFocusSlot
        if index == None or not entries[index] or entries[index].target != target:
            # Removing an earlier entry shifts the rest of the list.
            # Sequential lookups may still hit the next slot.
            index = (this.__lcBagSlot or 0) + 1
            if not entries[index] or entries[index].target != target:
                index = len(entries) - 1
                if index < 0 or entries[index].target != target:
                    index = _global.__lcFindBag.apply(this, [target])
            target.__lcFocusSlot = index
        this.__lcBagSlot = index
        return index
    return this.__lcFocusIndexOrig(target)

def __lcRedraw():
    rows = this.objectList
    base = this.reservedDepthsNum
    size = len(rows)
    if size < 160:
        return this.__lcRedrawOrig()
    # Match the native dirty suffix. A swap can change another clip's
    # depth, so read it at the time of use. For a stationary loot row
    # SceneObject.__get__sprite simply returns _sprite.
    i = this.fromDepth - 2
    if i < 0:
        i = 0
    while i < size:
        row = rows[i]
        depth = i + base
        if row.__lootRow and row._sprite:
            sprite = row._sprite
            if sprite.getDepth() != depth:
                sprite.swapDepths(depth)
        else:
            row.sprite.swapDepths(depth)
        i = i + 1
    this.fromDepth = size

def __lcDepthIndex(obj):
    # addBag and addPlayer append before sorting. The sprite depth may
    # still be from before the pending redraw, so verify object identity.
    rows = this.objectList
    last = len(rows) - 1
    if last >= 0 and rows[last] == obj:
        return last
    return this.__lcDepthIndexOrig(obj)

def __lcSearchBottom(obj):
    # Bottom-up insertion only accepts +1 from getSimpleCollision. Reject
    # non-intersecting fronts before invoking its point and front getters.
    rows = this.objectList
    x = obj.point.x
    i = len(rows)
    while i > 0:
        i = i - 1
        row = rows[i]
        # Single-cell bags stay put until their clip is removed. All other
        # fronts remain live, including moving actors and wide scenery.
        column = row.__lootColumn
        if column != None:
            if column != x:
                continue
        elif row.left and row.right and (row.left.x > x or row.right.x < x):
            continue
        if row != obj and this.getSimpleCollision(obj, row) == 1:
            return i + 1
    return 0

def __lcSearchTop(obj):
    # A sparse front can bracket x without a single cell at that x
    # (127, O_can.png spans 29..40 with just two endpoints). Native
    # getSimpleCollision treats the missing y as "behind" only when
    # searching from the top. Resume past that false hit in list order.
    i = this.__lcSearchTopOrig(obj)
    rows = this.objectList
    x = obj.point.x
    while i < len(rows):
        row = rows[i]
        if (row.type != "static" or not row.getFrontHex or row.left.x == x
                or row.right.x == x or row.getFrontHex("x", x)):
            return i
        i = i + 1
        while i < len(rows):
            row = rows[i]
            if row != obj and this.getSimpleCollision(obj, row) < 0:
                break
            i = i + 1
    return i

def __lcSortGrid():
    # SceneObject.front is an accessor. Read it once per entry. Keep
    # native first-hit semantics, including repeated x values and holes.
    columns = this.gridArr
    x = 0
    while x < len(columns):
        column = columns[x]
        i = 0
        while i < len(column):
            obj = column[i]
            front = obj.front
            size = len(front)
            j = 0
            while j < size:
                point = front[j]
                if point.x == x:
                    obj.currentFrontDepth = point.y
                    break
                j = j + 1
            i = i + 1
        column.sortOn("currentFrontDepth", Array.NUMERIC)
        x = x + 1

def __lcNativeSort():
    # A fallback must not add wrappers to every recursive collision check.
    find = this.findCollisions
    turned = this.turned
    this.findCollisions = this.__lcFindOrig
    this.turned = this.__lcTurnedOrig
    try:
        this.__lcSortOrig()
    finally:
        this.findCollisions = find
        this.turned = turned

def __lcScenerySort():
    # The backdrop lives only until the next different location or image.
    # A match still requires the complete, ordered geometry of this scene.
    rows = this.objectList
    back = _global.__lcBackdropCache
    if (not back or back.retired or back.loc != this.target.currentLocation.locInfo.locID
            or len(rows) < 32 or len(rows) > 1024):
        return _global.__lcSort.apply(this, [])
    saved = back.scenery
    if saved and len(saved.depths) == len(rows) and _global.__lcFronts(rows, saved.fronts):
        # Only the recursive collision result is reusable. Insert the new
        # objects in original order before the native numeric depth sort.
        i = 0
        while i < len(rows):
            row = rows[i]
            row.minD = saved.depths[i]
            this.addToGrid(row)
            i = i + 1
        rows.sortOn("minD", Array.NUMERIC)
        this.displayByDepths()
        this.sortGridArray()
        return
    back.scenery = None
    fronts = _global.__lcFronts(rows, None)
    if not fronts:
        return _global.__lcSort.apply(this, [])
    original = rows.slice()
    _global.__lcSort.apply(this, [])
    depths = []
    i = 0
    while i < len(original):
        depths.push(original[i].minD)
        i = i + 1
    back.scenery = {"depths":depths, "fronts":fronts}

def __lcFronts(rows, saved):
    # Store only numbers, never scene objects. Lengths delimit each front,
    # including holes and repeated x values used by native first-hit lookup.
    data = saved
    if not data:
        data = []
    k = 0
    i = 0
    while i < len(rows):
        row = rows[i]
        front = row.front_arr
        n = len(front)
        if (row.type != "static" or row.minD != 1 or not n or k + 1 + 2 * n > 8192
                or row.left != front[0] or row.right != front[n - 1]):
            return
        if saved:
            if data[k] != n:
                return
        else:
            data[k] = n
        k = k + 1
        j = 0
        while j < n:
            point = front[j]
            x = point.x
            y = point.y
            if kind(x) != "number" or kind(y) != "number":
                return
            if saved:
                if x != data[k] or y != data[k + 1]:
                    return
            else:
                data[k] = x
                data[k + 1] = y
            k = k + 2
            j = j + 1
        i = i + 1
    return data

def __lcSort():
    # Native zSort visits scenery in display-list order. A candidate whose
    # horizontal extent misses the current front cannot affect its depth.
    rows = this.objectList
    if len(rows) < 96:
        return _global.__lcNativeSort.apply(this, [])
    # A sorted dense scene usually has only one remaining depth root.
    # One native scan is cheaper than constructing a spatial index for it.
    size = len(rows)
    # Every narrow root already has minD == 1, so one counter suffices.
    narrow = 0
    common = True
    sharedLeft = None
    sharedRight = None
    i = 0
    while i < size and (narrow < 4 or common):
        obj = rows[i]
        if common:
            if not obj.left or not obj.right:
                common = False
            else:
                if sharedLeft == None or obj.left.x > sharedLeft:
                    sharedLeft = obj.left.x
                if sharedRight == None or obj.right.x < sharedRight:
                    sharedRight = obj.right.x
                if sharedLeft > sharedRight:
                    common = False
        if obj.minD == 1 and narrow < 4 and obj.left and obj.right:
            span = obj.right.x - obj.left.x
            if span <= 4 or (span < 8 and Math.floor(obj.right.x / 4) <= Math.floor(obj.left.x / 4) + 1):
                narrow = narrow + 1
        i = i + 1
    # If all horizontal extents intersect, bins cannot discard a candidate.
    # Stop checking as soon as both useful conditions are established.
    # Wider queries fall back to the full list in __lcFind. Without several
    # narrow roots an index would cost allocations but discard no work.
    if narrow < 4 or common:
        return _global.__lcNativeSort.apply(this, [])
    bins = {}
    # On dense maps most fronts fit one column. Keep their narrower
    # candidate lists in display order, scoped to this sort only.
    single = None
    if size >= 256:
        single = {}
    i = 0
    while i < size:
        obj = rows[i]
        i = i + 1
        if not obj.left or not obj.right:
            continue
        first = Math.floor(obj.left.x / 4)
        last = Math.floor(obj.right.x / 4)
        if not (first <= last and last - first <= 32):
            return _global.__lcNativeSort.apply(this, [])
        # Query objects may extend into the next bin. Include each candidate
        # once in the preceding bin too, preserving the original traversal.
        k = first - 1
        if not bins[k]:
            bins[k] = []
        bins[k].push(obj)
        # Most entries touch just one column. Do not iterate over the
        # preceding column a second time for the narrow index.
        k = first
        while k <= last:
            if not bins[k]:
                bins[k] = []
            bins[k].push(obj)
            if single != None:
                if not single[k]:
                    single[k] = []
                single[k].push(obj)
            k = k + 1
    this.__lcPass = {}
    this.__lcSingle = single
    this.__lcBins = bins
    this.__lcRows = rows
    try:
        this.__lcSortOrig()
    finally:
        this.__lcPass = None
        this.__lcSingle = None
        this.__lcBins = None
        this.__lcRows = None

def __lcFind(obj):
    if not this.__lcBins:
        return this.__lcFindOrig(obj)
    saved = this.objectList
    first = Math.floor(obj.left.x / 4)
    last = Math.floor(obj.right.x / 4)
    if last == first and this.__lcSingle and this.__lcSingle[first]:
        this.objectList = this.__lcSingle[first]
    elif last <= first + 1 and this.__lcBins[first]:
        this.objectList = this.__lcBins[first]
    else:
        this.objectList = this.__lcRows
    # findCollisions can recurse. Restore the caller's exact list on return.
    try:
        this.__lcFindOrig(obj)
    finally:
        this.objectList = saved

def __lcTurned(obj):
    if not this.__lcBins:
        return this.__lcTurnedOrig(obj)
    # Native findCollisions marks each visited object immediately after this
    # check. The per-sort marker avoids scanning that array on every call.
    if obj.__lcVisited == this.__lcPass:
        return True
    obj.__lcVisited = this.__lcPass
    return False

def __lcDisplay(name, url):
    src = lol.display.SourceLibrary._lib.store_arr[name]
    # Only reuse a fully preloaded, single-frame scenery image. Keep the
    # native MovieClipLoader for animations, missing assets and URL changes.
    if (src and src.status == "loaded" and src.sourceURL == url and src.cont_mc._totalframes == 1
            and url.indexOf("/locations/libs/sprite/") >= 0 and url.indexOf(".png.swf") >= 0):
        last = _global.__lcLastProp
        if last != None and last.source == src and last.url == url and last.clip == src.cont_mc:
            bitmap = last.image
            bounds = last.bounds
        else:
            bitmap = src.getBitmap(1)
            if bitmap and bitmap.width > 0 and bitmap.height > 0:
                bounds = src.cont_mc.getRect(src.cont_mc)
                if last != None:
                    last.source = src
                    last.url = url
                    last.clip = src.cont_mc
                    last.image = bitmap
                    last.bounds = bounds
        if bitmap and bitmap.width > 0 and bitmap.height > 0:
            this.display_mc = this.createEmptyMovieClip("display_mc", 0)
            this.display_mc.attachBitmap(bitmap, 0)
            this.display_mc._x = bounds.xMin
            this.display_mc._y = bounds.yMin
            this.onLoadSource(this.display_mc)
            return
    this.__lcDisplayOrig(name, url)

def __lcLoadError(event):
    # Retry a transient failure once per shared image, before any individual
    # scenery clips fall back to their own loaders. clearList detaches us.
    src = event.target
    url = src.sourceURL
    if (src and src.mcl and not src.__lcRetried and event.httpStatus != 404
            and url and url.indexOf("/locations/libs/sprite/") >= 0):
        src.__lcRetried = True
        src.mcl.removeListener(src.mcl_list)
        src.status = None
        src.loadSource(url)
        return
    this.__lcErrorOrig(event)

def __lcLoaderClear():
    sources = this.sourceList
    i = 0
    while sources and i < len(sources):
        if sources[i]:
            sources[i].removeEventListener("onLoadError", this)
        i = i + 1
    this.__lcLoaderClearOrig()

def __lcLoadSources(locInfo):
    # LDParser expands a sprite into one row per placement. The loader only
    # needs the first occurrence of each external sprite URL. Both groups
    # use getSpriteURL("sprite", id); the background has its own URL space.
    if (len(locInfo.sprites) < 96 and len(locInfo.bgDecorations) < 96) or this.libSrc.status == "loading":
        return this.__lcLoadSourcesOrig(locInfo)
    seen = {}
    unique = []
    groups = [locInfo.sprites, locInfo.bgDecorations]
    g = 0
    while g < 2:
        rows = groups[g]
        i = 0
        while i < len(rows):
            row = rows[i]
            i = i + 1
            if row.resType == "ext":
                key = "sprite:" + row.resID
                if not seen[key]:
                    seen[key] = True
                    unique.push(row)
        g = g + 1
    # Never edit the original arrays: locLoaded can synchronously start a
    # build that needs every placement, its front, offsets and drawing order.
    return this.__lcLoadSourcesOrig({"libraryID":locInfo.libraryID, "sprites":unique, "bgDecorations":[], "back":locInfo.back})

def __lcRequestSource(name, url):
    # SourceLibrary is keyed only by name. A return trip with a changed
    # base URL or a background reusing that name must take the native load.
    if this.__lcWarm[name]:
        src = this.loadedSourceList[name]
        if src and src.sourceURL != url:
            this.unloadSource(name)
            this.loadedSourceList[name] = None
            this.__lcWarm[name] = None
    return this.__lcRequestSourceOrig(name, url)

def __lcUnloadSources(locInfo):
    # Native exist() scans every scenery record for each retained name,
    # including the growing tail of null names from previous locations.
    keep = {}
    keep[locInfo.libraryID] = True
    # Remember names only. Shared sprites already belong to the next scene
    # and must not consume any of the return-trip budget.
    sprites = []
    if locInfo.back.resType == "ext":
        keep[locInfo.back.id] = True
    groups = [locInfo.sprites, locInfo.bgDecorations]
    g = 0
    while g < len(groups):
        rows = groups[g]
        i = 0
        while i < len(rows):
            row = rows[i]
            if row.resType == "ext":
                name = row.resID
                if not keep[name]:
                    sprites.push(name)
                    keep[name] = True
            i = i + 1
        g = g + 1
    previous = this.__lcSpriteNames
    # Reloading the same location does not spend the return trip. Recheck
    # only already retained names under the same budgets; never merge caches.
    if locInfo.locID != None and locInfo.locID == this.__lcLastLocID:
        previous = this.__lcWarmNames
    this.__lcLastLocID = locInfo.locID
    this.__lcSpriteNames = sprites
    warm = {}
    retained = []
    pixels = 0
    compressed = 0
    count = 0
    i = 0
    while previous and i < len(previous) and count < 40:
        name = previous[i]
        i = i + 1
        if keep[name]:
            continue
        src = this.loadedSourceList[name]
        if not src or src.status != "loaded" or src.cont_mc._totalframes != 1:
            continue
        url = src.sourceURL
        if (url and url.indexOf("/locations/libs/sprite/") >= 0
                and url.substring(len(url) - 8) == ".png.swf" and src.totalBytes and src.totalBytes > 0):
            area = src.cont_mc._width * src.cont_mc._height
            if area > 0 and pixels + area <= 1048576 and compressed + src.totalBytes <= 524288:
                pixels = pixels + area
                compressed = compressed + src.totalBytes
                count = count + 1
                keep[name] = True
                warm[name] = True
                retained.push(name)
    this.__lcWarm = warm
    this.__lcWarmNames = retained
    _global.__lcUnloadUnused(this, keep)
'''


def show_area(Asm, undef):
    """Match DisplayLocScene.showArea, including the native rectangle edges."""
    compiler = Compiler(Asm, undef)
    a = Asm()
    compiler.statements(a, ast.parse("""
if this.__lcDisposed:
    return
if not this.viewArea or not this._parent or not this.playerList:
    return this.__lcShowAreaOrig()
actors = this.playerList
labels = this.helperObjects
rect = new(flash.geom.Rectangle, 0 - this._parent._x, 0 - this._parent._y,
           this.viewArea.width + this.leftRightIndention,
           this.viewArea.height + this.topBottomIndention)
""").body)
    # Entity IDs are sparse. Use the same enumeration order as native AS2.
    a.var('actors').op('enumerate2').label('next')
    a.push('key').op('stackswap').op('definelocal')
    a.var('key').push(None).op('equals2').iftrue('done')
    a.push('actor').var('actors').var('key').op('getmember').op('definelocal')
    a.var('actor').op('not').iftrue('next')
    a.push('x').var('actor').member('_x').op('definelocal')
    a.var('x').push(undef).op('equals2').iftrue('detached')
    compiler.statements(a, ast.parse("""
visible = rect.contains(x, actor._y)
# Char.activate also re-arms the FIRE frame handler when already active.
if actor.isActive != visible or actor.__behavior == "fire" or actor.__behavior == None:
    actor.activate(visible)
panel = labels[key]
if panel and panel._visible != visible:
    panel._visible = visible
""").body)
    a.push(True).iftrue('next')
    # Enumerate2 already captured the keys. Only drop the stale display
    # reference, never a dying clip, a replacement, or a registered player.
    a.label('detached')
    compiler.expression(a, ast.parse(
        "key != 0 and not actor._parent and not actor.scObj and not actor.activate "
        "and not labels[key] and actors[key] == actor", mode="eval").body)
    a.op('not').iftrue('next')
    a.var('actors').var('key').op('delete').op('pop')
    a.push(True).iftrue('next')
    a.label('done').push(None).op('return')
    return a


def kill_helpers(Asm, *, characters=False):
    """Enumerate native sparse entity IDs, never scan an array's length."""
    a = Asm()
    a.var('helpers').op('not').iftrue('done')
    a.var('helpers').op('enumerate2').label('next')
    a.push('key').op('stackswap').op('definelocal')
    a.var('key').push(None).op('equals2').iftrue('done')
    a.push('panel').var('helpers').var('key').op('getmember').op('definelocal')
    a.var('panel').op('not').iftrue('skip')
    if characters:
        a.var('panel').push(1).var('_global').push('__lcDetachCharacter').op('callmethod').op('pop')
    else:
        a.var('panel').member('kill').op('not').iftrue('skip')
        a.push(0).var('panel').push('kill').op('callmethod').op('pop')
    a.label('skip').push(True).iftrue('next')
    a.label('done').push(None).op('return')
    return a


def unload_unused(Asm):
    """Keep the native unload set; erase only its obsolete index entries."""
    a = Asm()
    a.push('sources').var('loader').member('loadedSourceList').op('definelocal')
    a.var('sources').op('enumerate2').label('next')
    a.push('key').op('stackswap').op('definelocal')
    a.var('key').push(None).op('equals2').iftrue('done')
    a.push('source').var('sources').var('key').op('getmember').op('definelocal')
    a.var('source').op('not').iftrue('erase')
    a.var('keep').var('key').op('getmember').iftrue('next')
    a.var('key').push(1).var('loader').push('unloadSource').op('callmethod').op('pop')
    a.label('erase').var('sources').var('key').op('delete').op('pop')
    a.push(True).iftrue('next')
    a.label('done').push(None).op('return')
    return a


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE, register_locals=(
        '__lcScenerySort', '__lcFronts', '__lcRedraw', '__lcSortGrid', '__lcFillCells', '__lcHexCoord',
        '__lcFindBag', '__lcFocusIndex', '__lcSearchBottom', '__lcActors', '__lcOrderRun',
    ))
    functions.append(('__lcShowArea', (), show_area(Asm, undef)))
    functions.append(('__lcKillHelpers', ('helpers',), kill_helpers(Asm)))
    functions.append(('__lcDetachCharacters', ('helpers',), kill_helpers(Asm, characters=True)))
    # Limit temporary art and status context to the native call, even on errors.
    for i, (name, args, body) in enumerate(functions):
        if name == '__lcBuildOnce':
            final = (Asm().var('_global').push('__lcLastProp').var('previous').op('setmember')
                     .var('src').push('__lcArt', undef).op('setmember')
                     .var('src').push('__lcArtBytes', 0).op('setmember').assemble())
        elif name in ('__lcKillProgress', '__lcBringProgress', '__lcDeliverProgress'):
            final = Asm().var('this').push('__lcProgress', undef).op('setmember').assemble()
        elif name == '__lcStatusDispatch':
            final = Asm().var('this').push('__lcReading', undef).op('setmember').assemble()
        else:
            continue
        native = body.assemble()
        header = bytes((2,)) + struct.pack('<HHH', len(native), 0, len(final)) + b'unused\0'
        guarded = Asm()
        guarded.parts.append(b'\x8f' + struct.pack('<H', len(header)) + header + native + final)
        functions[i] = (name, args, guarded)
    functions.append(('__lcUnloadUnused', ('loader', 'keep'), unload_unused(Asm)))
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('gpui', 'ClanInterface'), 'killClanMembersPage', '__lcLeaveMembersOrig', '__lcLeaveMembers'),
        (('gpui', 'ClanInterface'), 'killStandingPage', '__lcLeaveStandingOrig', '__lcLeaveStanding'),
        (('gpui', 'ClanInterface'), 'kill', '__lcCloseClanOrig', '__lcCloseClan'),
        (('gpui', 'LocationInterface'), 'init', '__lcLocationInitOrig', '__lcLocationInit'),
        (('gpui', 'LocationInterface'), 'kill', '__lcLocationKillOrig', '__lcLocationKill'),
        # Disable only the obsolete top-up advertisement. Do not suppress
        # generic service messages, quest notices or inventory warnings.
        (('gpui', 'LocationInterface'), 'checkTrader', '__lcTraderOrig', '__lcDisableTraderNotice'),
        (('gpui', 'LocationInterface'), 'checkPlayerAfterLoading', '__lcTraderLoadedOrig', '__lcDisableTraderNotice'),
        (('services', 'HotKeyFilter'), 'getFilter', '__lcFilterOrig', '__lcFilter'),
        (('core', 'location', 'DisplayLocScene'), 'init', '__lcSceneInitOrig', '__lcSceneInit'),
        (('core', 'location', 'DisplayLocScene'), 'showArea', '__lcShowAreaOrig', '__lcShowArea'),
        (('core', 'location', 'DisplayLocBackground'), 'createBack', '__lcBackdropOrig', '__lcBackdrop'),
        (('core', 'location', 'LocGen'), 'locLoaded', '__lcLoadedOrig', '__lcLoaded'),
        (('core', 'location', 'LocGen'), 'loadLocDescription', '__lcLoadLocationOrig', '__lcLoadLocation'),
        (('core', 'location', 'Location'), 'kill', '__lcWorldKillOrig', '__lcWorldKill'),
        (('display', 'SpriteFocusManager'), 'getIndex', '__lcFocusIndexOrig', '__lcFocusIndex'),
        (('display', 'SpriteFocusManager'), 'getFocus', '__lcFocusOrig', '__lcFocus'),
        (('core', 'location', 'DisplayLocScene'), 'finishPart', '__lcFinishPartOrig', '__lcFinishPart'),
        (('core', 'location', 'DisplayLocScene'), 'placeWalker', '__lcPlaceOrig', '__lcPlaceWalker'),
        (('core', 'location', 'DisplayLocScene'), 'onEnterFrame', '__lcSceneFrameOrig', '__lcSceneFrame'),
        (('core', 'location', 'DisplayLocScene'), 'removePlayer', '__lcRemoveCharacterOrig', '__lcRemoveCharacter'),
        (('core', 'location', 'DisplayLocScene'), 'kill', '__lcSceneKillOrig', '__lcSceneKill'),
        (('core', 'location', 'DisplayLocScene'), 'addNick', '__lcAddNickOrig', '__lcAddNick'),
        (('gpui', 'AuctionItem'), 'createAnnotation', '__lcAuctionShowOrig', '__lcAuctionShow'),
        (('gpui', 'AuctionItem'), 'deleteAnnotation', '__lcAuctionHideOrig', '__lcAuctionHide'),
        (('gpui', 'AuctionItem'), 'kill', '__lcAuctionKillOrig', '__lcAuctionKill'),
        (('gpui', 'controls', 'GPUIButton'), 'init', '__lcButtonInitOrig', '__lcButtonInit'),
        (('services', 'ChatPan'), 'initUsers', '__lcChatInitUsersOrig', '__lcChatInitUsers'),
        (('services', 'ChatPan'), 'removePlayer', '__lcChatRemoveOrig', '__lcChatRemove'),
        (('services', 'ChatPan'), 'showChannel', '__lcShowChannelOrig', '__lcShowChannel'),
        (('core', 'player', 'Entity'), 'userUpdate', '__lcUserUpdateOrig', '__lcUserUpdate'),
        (('server', 'SCMCommands'), 'add', '__lcEnqueueOrig', '__lcEnqueue'),
        (('server', 'SCMCommands'), 'executeNextCommand', '__lcDrainOrig', '__lcDrain'),
        (('core', 'location', 'CursorManager'), 'kill', '__lcCursorKillOrig', '__lcCursorKill'),
        (('gpui', 'view', 'SlideWindowContainer'), 'kill', '__lcSlideKillOrig', '__lcSlideKill'),
        (('core', 'quests', 'QuestInspector'), 'q_di_kill_mobs', '__lcKillOrig', '__lcKillProgress'),
        (('core', 'quests', 'QuestInspector'), 'q_di_bring_l_obj', '__lcBringOrig', '__lcBringProgress'),
        (('core', 'quests', 'QuestInspector'), 'q_di_del_obj', '__lcDeliverOrig', '__lcDeliverProgress'),
        (('core', 'quests', 'QuestInspector'), 'updateCall', '__lcUpdateOrig', '__lcQuestAck'),
        (('core', 'quests', 'QuestInspector'), 'q_sys', '__lcDailyStatusOrig', '__lcDailyStatus'),
        (('core', 'quests', 'QuestInspector'), 'q_list', '__lcQuestListOrig', '__lcQuestList'),
        (('core', 'quests', 'QuestInspector'), 'questStatus', '__lcStatusOrig', '__lcStatusDispatch'),
        (('core', 'location', 'CharInfo'), 'checkColor', '__lcColorOrig', '__lcBossColor'),
        (('core', 'location', 'CharInfo'), 'animationNum', '__lcDamageOrig', '__lcDamageNumber'),
        (('core', 'location', 'CharInfo'), 'setNPCMark', '__lcNPCMarkOrig', '__lcNPCMark'),
        (('core', 'location', 'DisplayMM'), 'questUpdate', '__lcMiniUpdateOrig', '__lcMiniUpdate'),
        (('gpui', 'MiniMapPan'), 'init', '__lcMiniInitOrig', '__lcMiniInit'),
        (('gpui', 'MiniMapPan'), 'showMM', '__lcMiniShowOrig', '__lcMiniShow'),
        (('gpui', 'MiniMapPan'), 'kill', '__lcMiniKillOrig', '__lcMiniKill'),
        (('gpui', 'GlobalMapInterface'), 'init', '__lcGlobalInitOrig', '__lcGlobalInit'),
        (('gpui', 'GlobalMapInterface'), 'kill', '__lcGlobalKillOrig', '__lcGlobalKill'),
        (('core', 'globmap', 'DisplayGlobalMap'), 'init', '__lcMapInitOrig', '__lcMapInit'),
        (('core', 'globmap', 'DisplayGlobalMap'), 'kill', '__lcMapKillOrig', '__lcMapKill'),
        (('core', 'location', 'LocGen'), 'loadSources', '__lcLocationSourcesOrig', '__lcLocationSources'),
        (('core', 'location', 'LocBuilder'), 'buildScene', '__lcBuildOrig', '__lcBuild'),
        (('display', 'SpriteSource'), 'getFromLib', '__lcFromLibOrig', '__lcFromLib'),
        (('core', 'location', 'LDepthManager'), 'displayByDepths', '__lcRedrawOrig', '__lcRedraw'),
        (('core', 'location', 'LDepthManager'), 'getIndex', '__lcDepthIndexOrig', '__lcDepthIndex'),
        (('core', 'location', 'LDepthManager'), 'searchFromBottom', '__lcSearchBottomOrig', '__lcSearchBottom'),
        (('core', 'location', 'LDepthManager'), 'searchFromTop', '__lcSearchTopOrig', '__lcSearchTop'),
        (('core', 'location', 'LDepthManager'), 'sortGridArray', '__lcSortGridOrig', '__lcSortGrid'),
        (('core', 'location', 'LDepthManager'), 'zSort', '__lcSortOrig', '__lcScenerySort'),
        (('core', 'location', 'LDepthManager'), 'findCollisions', '__lcFindOrig', '__lcFind'),
        (('core', 'location', 'LDepthManager'), 'turned', '__lcTurnedOrig', '__lcTurned'),
        (('display', 'AnimationSprite'), 'display', '__lcDisplayOrig', '__lcDisplay'),
        (('core', 'location', 'LocSourceLoader'), 'loadSources', '__lcLoadSourcesOrig', '__lcLoadSources'),
        (('core', 'location', 'LocSourceLoader'), 'loadSource', '__lcRequestSourceOrig', '__lcRequestSource'),
        (('core', 'location', 'LocSourceLoader'), 'onLoadError', '__lcErrorOrig', '__lcLoadError'),
        (('core', 'location', 'LocSourceLoader'), 'clearList', '__lcLoaderClearOrig', '__lcLoaderClear'),
        (('core', 'location', 'LocSourceLoader'), 'unloadAllSources', '__lcUnloadOrig', '__lcUnloadSources'),
        (('core', 'effects', 'DisplayFX'), 'init', '__lcEffectsInitOrig', '__lcEffectsInit'),
        (('core', 'effects', 'DisplayFX'), 'kill', '__lcEffectsKillOrig', '__lcEffectsKill'),
        (('core', 'location', 'CharInfo'), 'setNick', '__lcInfoNickOrig', '__lcInfoNick'),
        (('core', 'location', 'CharInfo'), 'clanNameUpdate', '__lcClanNameOrig', '__lcClanName'),
        (('core', 'location', 'LocationGrid'), 'createCells', '__lcCreateCellsOrig', '__lcCreateCells'),
        (('core', 'location', 'LocationGrid'), 'searchWay', '__lcSearchWayOrig', '__lcSearchWay'),
        (('core', 'location', 'CharInfo'), 'kill', '__lcInfoKillOrig', '__lcInfoKill'),
        (('core', 'location', 'CharInfo'), 'prepareTimer', '__lcPrepareTimerOrig', '__lcPrepareTimer'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=functions, wraps=tuple(wraps))
