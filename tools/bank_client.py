"""Bank quantities, modal select-all and authoritative compact stack updates."""
from avm_codegen import Compiler
from bank_pages_client import SOURCE as PAGES

SOURCE = '''
def __bkSetHeap(item, count):
    if item and (item.rootID == 2 or item.rootID == 3 or item.rootID == 4) and item.heapSize != count:
        item.updateProperties({"size":count})

def __bkLateDelta(obj):
    # The window may close before the transfer delta. ItemFactory reuses
    # cached stacks by OID without requesting their sizes again on reopen.
    if obj.param.s_status != 7 or not obj.param.bank_delta:
        return
    this.removeEventListener("ss_upd", this, _global.__bkLateDelta)
    entries = String(obj.param.bank_delta).split(",")
    i = 0
    while i < len(entries):
        parts = entries[i].split(":")
        if len(parts) == 2 and Number(parts[1]) > 0:
            _global.__bkSetHeap(lol.core.objects.ItemFactory.getItem(parts[0]), Number(parts[1]))
        i = i + 1

def __bkCreateSession():
    # Never carry a watch across a fresh snapshot after a disconnect.
    this.XMC.removeEventListener("ss_upd", this.XMC, _global.__bkLateDelta)
    # ss_propose borrows the NPC's bag, which outlives this window. A
    # withdrawal may commit after close, so its removal delta never reached
    # that bag. Begin each accepted session with a private empty container
    # before the interface attaches. The snapshot can be empty, too.
    this.visavisBag = new(lol.core.player.Bag, "visavisBag")
    return this.__bkCreateSessionOrig()

def __bkClosedAck(obj):
    # Only a successful transfer is followed by a bank delta.
    if obj.param.res == 0:
        this.addEventListener("ss_upd", this, _global.__bkLateDelta)

def __bkDiscardReply(obj):
    return

def __bkRetireReply(owner, channel, callback):
    # Native kill removes an outstanding request. Both the bank and NPC
    # shop still get its reply, which would then reach the next window.
    # Keep exactly that FIFO position, without retaining its owner or data.
    queue = lol.server.XMLCCallStack.callList[channel].commandList
    i = 0
    while queue and i < len(queue):
        entry = queue[i]
        if entry.handler == owner and entry.handlerFunc == callback:
            if channel == "cmdAck" and owner.__bkPending:
                queue[i] = {"handler":owner.XMC, "handlerFunc":_global.__bkClosedAck}
            else:
                queue[i] = {"handler":{}, "handlerFunc":_global.__bkDiscardReply}
        i = i + 1

def __bkSessionKill():
    # Barter has a different close protocol: the server can suppress the
    # corresponding replies. It must keep its native skipCall behavior.
    _global.__bkRetireReply(this, "ss_ack", this.ss_ack)
    _global.__bkRetireReply(this, "cmdAck", this.transferAck)
    if this.__bkAwaitingDelta:
        # Keep only the connection, never the old panel, bag or NPC.
        this.XMC.addEventListener("ss_upd", this.XMC, _global.__bkLateDelta)
    if this.onClose:
        this.XMC.removeEventListener("onClose", this, this.onClose)
    return this.__bkSessionKillOrig()

def __bkPersReady(obj):
    obj.target.removeEventListener("itemUpdate", this)
    this.__bkPersReadyOrig(obj)

def __bkPersStatus(obj):
    if obj.param.status == 0:
        item = lol.core.objects.ItemFactory.getItem(obj.param.obj)
        if item:
            item.removeEventListener("itemUpdate", this)
    this.__bkPersStatusOrig(obj)

def __bkAck(obj):
    selfQuests = {}
    if obj.param.bank_quests:
        ids = String(obj.param.bank_quests).split(",")
        i = 0
        while i < len(ids):
            selfQuests["t" + ids[i]] = True
            i = i + 1
    this.__bkQuests = selfQuests
    this.__bkAckOrig(obj)
    # The window may already be open when its first snapshot arrives.
    views = _global.__igViews
    i = 0
    while views and i < len(views):
        owner = views[i].__bkOwner
        if owner and owner.bank == this:
            _global.__bkFocus(owner)
            owner.__bkBar.reader.onEnterFrame = _global.__bpRead
            return
        i = i + 1

def __bkFocusBag(bag, mask):
    # In-place stable partition. Keep withdrawals ahead of snapshot rows.
    pending = bag.itemStack
    selected = []
    rest = []
    i = 0
    write = 0
    while i < len(pending):
        entry = pending[i]
        node = bag.__igItems["i" + String(entry.item.id)]
        if node.received:
            pending[write] = entry
            write = write + 1
        elif mask[node.category]:
            selected.push(entry)
        else:
            rest.push(entry)
        i = i + 1
    i = 0
    while i < len(selected):
        pending[write] = selected[i]
        write = write + 1
        i = i + 1
    i = 0
    while i < len(rest):
        pending[write] = rest[i]
        write = write + 1
        i = i + 1

def __bkFocus(owner):
    mask = owner.sortMask
    queue = lol.core.objects.ItemFactory.callStack
    if not mask:
        return
    i = 0
    while i < 8 and mask[i]:
        i = i + 1
    owner.__bkFiltered = i < 8
    if not owner.__bkFiltered:
        return
    bag = owner.bag_mc
    bank = owner.visavisBag_mc
    _global.__bkFocusBag(bag, mask)
    _global.__bkFocusBag(bank, mask)
    if not len(queue):
        return
    # Only unsent property reads belonging to this snapshot may switch
    # places. Preserve every unrelated queue slot and all reads in flight.
    slots = []
    later = []
    i = 0
    write = 0
    while i < len(queue):
        request = queue[i]
        category = None
        if request.name == "ss_get_di":
            # BigUINT adds an x prefix to the native hexadecimal OID.
            key = "i" + String(request.propList.obj).substring(1)
            node = bank.__igItems[key] or bag.__igItems[key]
            if node:
                category = node.category
        elif request.name == "ss_get_si":
            key = "category" + String(request.propList.type)
            category = bank.__igTypes[key]
            if category == None:
                category = bag.__igTypes[key]
        if category != None:
            slots.push(i)
            if mask[category]:
                queue[slots[write]] = request
                write = write + 1
            else:
                later.push(request)
        i = i + 1
    if write == 0:
        return
    i = 0
    while i < len(later):
        queue[slots[write]] = later[i]
        write = write + 1
        i = i + 1

def __bkMask(obj):
    this.__bkMaskOrig(obj)
    if this.visavisBag_mc.__bp:
        this.__bkBar.resetPage = True
        this.__bkBar.onEnterFrame = _global.__bpRefresh
    _global.__bkFocus(this)

def __bkInit():
    this.bag_mc.__bkOwner = this
    this.visavisBag_mc.__bkOwner = this
    this.__bkInitOrig()
    _global.__bpInit(this)
    _global.__bkFocus(this)

def __bkShift(obj):
    if this.__bkOwner:
        obj.target.clickFlag = False
        this.__bkOwner.doubleClick({"target":this, "item_mc":obj.target})
        return
    this.__bkShiftOrig(obj)

def __bkQuantityFor(op):
    card = op.fromItemMc
    item = op.fromItem
    node = op.fromSlot.__igItems["i" + String(item.id)]
    if node and node.card == card and node.group.count > 1:
        op.__bkExpected = node.group.units
        return op.__bkExpected
    return item.heapSize or 1

def __bkDouble(obj):
    if this.currDDOperation or len(this.ddOperation_arr) > 0 or this.bank.__bkPending:
        return
    if not this.ddOperation_arr:
        this.ddOperation_arr = []
    mc = obj.item_mc
    if not mc or not mc.item:
        return
    op = new(lol.gpui.DDOperation)
    op.setFrom(mc.item, obj.target, mc)
    if obj.target == this.bag_mc:
        op.setTo(0, this.visavisBag_mc)
    else:
        op.setTo(0, this.bag_mc)
    this.currDDOperation = op
    if _global.__bkQuantityFor(op) > 1:
        title = "Сколько штук взять?"
        if obj.target == this.bag_mc:
            title = "Сколько штук положить?"
        pan = this.createExchangePan(mc.item, title)
        pan.addEventListener("exchange", this, this.exchangeDropAck)
        pan.addEventListener("close", this, this.exchangeCancel)
    else:
        this.sendTransferToServer()

def __bkExchange(item, title):
    pan = this.__bkExchangeOrig(item, title)
    if this.currDDOperation.__bkExpected:
        pan.maxValue = this.currDDOperation.__bkExpected
    pan.__bkQuantity = True
    return pan

def __bkExchangeAck(obj):
    obj.target.removeEventListener("close", this, this.exchangeCancel)
    obj.target.removeEventListener("exchange", this, this.exchangeDropAck)
    count = Number(obj.right)
    if not this.currDDOperation or not (count >= 1 and count <= obj.target.maxValue):
        return this.exchangeCancel(obj)
    this.currDDOperation.__bkCount = count
    lol.core.SceneShifter.closeWindow("exchange")
    this.sendTransferToServer()

def __bkCancel(obj):
    obj.target.removeEventListener("close", this, this.exchangeCancel)
    obj.target.removeEventListener("exchange", this, this.exchangeDropAck)
    lol.core.SceneShifter.closeWindow("exchange")
    if this.currDDOperation:
        this.currDDOperation.failedOperation()
    this.currDDOperation = None
    this.dropEnabled = True

def __bkSendTransfer():
    op = this.currDDOperation
    if not op:
        return
    group = op.fromItemMc_arr
    if len(group) > 1:
        i = 0
        while i < len(group):
            part = new(lol.gpui.DDOperation)
            part.setFrom(group[i].item, op.fromSlot, group[i])
            part.setTo(0, op.toSlot)
            this.ddOperation_arr.push(part)
            count = _global.__bkQuantityFor(part)
            if part.__bkExpected:
                count = {"units":count, "expected":part.__bkExpected}
            this.bank.transferItem(part.fromItem, part.fromSlot.id, part.toSlot.id, None, count)
            i = i + 1
    else:
        count = op.__bkCount
        if not count:
            count = op.fromItem.heapSize
        if not count:
            count = 1
        if op.__bkExpected:
            count = {"units":count, "expected":op.__bkExpected}
        this.ddOperation_arr.push(op)
        this.bank.transferItem(op.fromItem, op.fromSlot.id, op.toSlot.id, op.toItem, count)
    this.currDDOperation = None
    this.dropEnabled = True

def __bkMouseUp():
    if not this.ddFlag:
        return
    this.ddFlag = False
    this.dragItemMc.kill()
    this.dragItemMc.removeMovieClip()
    op = this.currDDOperation
    if not op.toSlot or op.toSlot == op.fromSlot:
        op.failedOperation()
        this.currDDOperation = None
    else:
        if not op.group and _global.__bkQuantityFor(op) > 1:
            title = "Сколько штук взять?"
            if op.fromSlot == this.bag_mc:
                title = "Сколько штук положить?"
            pan = this.createExchangePan(op.fromItem, title)
            pan.addEventListener("exchange", this, this.exchangeDropAck)
            pan.addEventListener("close", this, this.exchangeCancel)
        else:
            this.sendTransferToServer()
    this.onMouseMove = None

def __bkTransfer(item, source, dest, hit, count):
    # The bank only applies authoritative deltas. Native fromPos/pos scans
    # serve optimistic local edits and are never read by __bkApply.
    if not item:
        return
    op = {"item":item, "from":this.getSlot(source), "to":this.getSlot(dest), "heapNum":count}
    this.transferStack.push(op)
    if len(this.transferStack) == 1:
        this.requestTranfer(op)

def __bkRequest(op):
    if this.__bkPending:
        return
    if op["from"] == op.to or not op.to:
        this.applyTransfer(False)
        return
    code = 1
    if op.to == this.bag:
        code = 2
    count = op.heapNum
    expected = op.item.heapSize
    if not expected:
        expected = 1
    if not count:
        count = expected
    if not _global.__bkRequestID:
        _global.__bkRequestID = 0
    _global.__bkRequestID = _global.__bkRequestID + 1
    message = new(lol.server.mess.CSM_SSUpdate, code, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, op.item.id)))
    if count.expected:
        expected = count.expected
        count = count.units
        message.addProp("bank_group", 1)
    message.addProp("bank_count", count)
    message.addProp("bank_expected", expected)
    message.addProp("bank_request", _global.__bkRequestID)
    if this.XMC.Send(message):
        this.__bkPending = True
        lol.server.XMLCCallStack.addCall("cmdAck", this, this.transferAck)
    else:
        this.applyTransfer(False)

def __bkApply(success):
    this.__bkPending = False
    this.transferStack.shift()
    event = lol.gpui.DDEvents.TRANSFER_ERROR
    if success:
        this.__bkAwaitingDelta = True
        event = lol.gpui.DDEvents.TRANSFER_SUCCESS
    this.dispatchEvent({"type":event})
    if len(this.transferStack) > 0:
        this.requestTranfer(this.transferStack[0])

def __bkReceived(bank, delta):
    views = _global.__igViews
    i = 0
    while views and i < len(views):
        bag = views[i]
        owner = bag.__bkOwner
        if owner and owner.bank == bank and owner.bag_mc == bag:
            entries = String(delta).split(",")
            j = 0
            while j < len(entries):
                parts = entries[j].split(":")
                node = bag.__igItems["i" + parts[0]]
                if node and (len(parts) == 2 or (len(parts) == 4 and node.item.rootID == 2)):
                    node.received = True
                    item = node.item
                    # Keep the native DI queue intact. A newly split medicine
                    # can render now, without guessing its remaining charges.
                    if len(parts) == 4:
                        item.updateProperties({"size":Number(parts[1]), "use_count":Number(parts[2]), "weight":Number(parts[3])})
                    elif (item.rootID == 3 or item.rootID == 4) and item.heapSize != Number(parts[1]):
                        item.updateProperties({"size":Number(parts[1])})
                j = j + 1
            # Stable partition once per transfer, retaining native frame limits.
            pending = bag.itemStack
            later = []
            j = 0
            write = 0
            while j < len(pending):
                entry = pending[j]
                node = bag.__igItems["i" + String(entry.item.id)]
                if node and node.received:
                    pending[write] = entry
                    write = write + 1
                else:
                    later.push(entry)
                j = j + 1
            j = 0
            while j < len(later):
                pending[write + j] = later[j]
                j = j + 1
            return
        i = i + 1

def __bkDelta(obj):
    if obj.param.s_status != 7:
        this.__bkDeltaOrig(obj)
        return
    this.__bkAwaitingDelta = False
    if obj.param.bag_delta:
        _global.__bkReceived(this, obj.param.bag_delta)
    entries = String(obj.param.bank_delta).split(",")
    bag = this.visavisBag
    # One transient index per multi-row delta. Never cache across a fresh
    # snapshot. Preserve the native array and the order of surviving OIDs.
    bulk = len(entries) > 1
    if bulk:
        rows = bag.getItems()
        index = {}
        removed = []
        added = []
        i = 0
        while i < len(rows):
            index["i" + String(rows[i].id)] = rows[i]
            i = i + 1
    i = 0
    while i < len(entries):
        parts = entries[i].split(":")
        if len(parts) == 2:
            key = "i" + parts[0]
            if bulk:
                item = index[key]
            else:
                item = bag.getItem(parts[0])
            if Number(parts[1]) == 0:
                if item:
                    if bulk:
                        index[key] = None
                        removed.push(item)
                    else:
                        this.removeItem(bag, item)
            else:
                if not item:
                    item = this.createItem(parts[0])
                    if item:
                        if bulk:
                            index[key] = item
                            added.push(item)
                        else:
                            this.addItem(bag, item)
                _global.__bkSetHeap(item, Number(parts[1]))
        i = i + 1
    if not bulk:
        return
    # Server deltas contain at most one final state per OID. Compact once
    # instead of calling Bag.getIndex/splice for each removed instance.
    if len(removed):
        write = 0
        i = 0
        while i < len(rows):
            item = rows[i]
            if index["i" + String(item.id)] == item:
                rows[write] = item
                write = write + 1
            i = i + 1
        rows.splice(write, len(rows) - write)
    i = 0
    while i < len(removed):
        this.dispatchEvent({"type":"removeItem", "item":removed[i], "slot":bag})
        i = i + 1
    i = 0
    while i < len(added):
        item = added[i]
        rows.push(item)
        this.dispatchEvent({"type":"addItem", "item":item, "slot":bag})
        i = i + 1

def __bkQuantityInit():
    this.__bkQuantityInitOrig()
    if not this.__bkQuantity:
        return
    this.__bkSubmitted = False
    lol.core.SceneShifter.hotKeyManager.addEventListener(lol.services.HotKeyEvent.KEY_PRESS, this, _global.__bkSelectAll)
    # Use native text rendering, like the heading: rasterizing the caption
    # through BitmapData loses its text anti-aliasing and looks pixelated.
    width = Math.ceil(this.label_txt._width)
    height = Math.ceil(this.label_txt._height)
    hint = this.createEmptyMovieClip("__bkHint", this.getNextHighestDepth())
    hint._x = this.label_txt._x
    hint._y = this.apply_btn._y - 23
    hint.createTextField("caption", 0, 0, 0, width, height)
    field = hint.caption
    field.selectable = False
    field.autoSize = "none"
    field.multiline = False
    field.wordWrap = False
    field.embedFonts = this.label_txt.embedFonts
    field.antiAliasType = this.label_txt.antiAliasType
    field.gridFitType = this.label_txt.gridFitType
    field.sharpness = this.label_txt.sharpness
    field.thickness = this.label_txt.thickness
    field.filters = this.label_txt.filters
    format = this.label_txt.getTextFormat()
    format.align = "center"
    field.setNewTextFormat(format)
    field.text = "Выбрать всё [F]"
    field.setTextFormat(format)
    field.textColor = this.label_txt.textColor

def __bkSelectAll(obj):
    if not this.__bkQuantity or this.__bkSubmitted or not lol.core.SceneShifter.hotKeyManager.checkFilter("dialogue"):
        return
    if obj.code == 70:
        if Number(this.right_txt.text) != this.maxValue:
            this.right_txt.text = this.maxValue
            this.changedRight()
    elif obj.code == 69:
        this.__bkSubmitted = True
        this.sendObj()

def __bkQuantityKill():
    if this.__bkQuantity:
        lol.core.SceneShifter.hotKeyManager.removeEventListener(lol.services.HotKeyEvent.KEY_PRESS, this, _global.__bkSelectAll)
        if this.__bkHint:
            this.__bkHint.removeMovieClip()
        this.__bkQuantity = False
    this.__bkQuantityKillOrig()
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE + PAGES)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('core', 'player', 'PersEquip'), 'itemUpdate', '__bkPersReadyOrig', '__bkPersReady'),
        (('core', 'player', 'PersEquip'), 'ss_obj_status', '__bkPersStatusOrig', '__bkPersStatus'),
        (('core', 'player', 'Bank'), 'ss_ack', '__bkAckOrig', '__bkAck'),
        (('core', 'player', 'Bank'), 'parseSession', '__bpParseOrig', '__bpParse'),
        (('gpui', 'BankInterface'), 'changeMaskBag', '__bpMaskBagOrig', '__bpMaskBag'),
        (('gpui', 'BankInterface'), 'bagInfo', '__bpInfoOrig', '__bpInfo'),
        (('gpui', 'BankInterface'), 'changeView', '__bpViewOrig', '__bpView'),
        (('gpui', 'BankInterface'), 'changeMask', '__bkMaskOrig', '__bkMask'),
        (('gpui', 'BankInterface'), 'init', '__bkInitOrig', '__bkInit'),
        (('gpui', 'BagInterface'), 'shiftSelect', '__bkShiftOrig', '__bkShift'),
        (('gpui', 'BankInterface'), 'onMouseUp', '__bkMouseUpOrig', '__bkMouseUp'),
        (('gpui', 'BankInterface'), 'doubleClick', '__bkDoubleOrig', '__bkDouble'),
        (('gpui', 'BankInterface'), 'createExchangePan', '__bkExchangeOrig', '__bkExchange'),
        (('gpui', 'BankInterface'), 'exchangeDropAck', '__bkExchangeAckOrig', '__bkExchangeAck'),
        (('gpui', 'BankInterface'), 'exchangeCancel', '__bkCancelOrig', '__bkCancel'),
        (('gpui', 'BankInterface'), 'sendTransferToServer', '__bkSendTransferOrig', '__bkSendTransfer'),
        (('core', 'player', 'Bank'), 'createSession', '__bkCreateSessionOrig', '__bkCreateSession'),
        (('core', 'player', 'Bank'), 'kill', '__bkSessionKillOrig', '__bkSessionKill'),
        (('core', 'player', 'Trade'), 'kill', '__bkSessionKillOrig', '__bkSessionKill'),
        (('core', 'player', 'Bank'), 'transferItem', '__bkTransferOrig', '__bkTransfer'),
        (('core', 'player', 'Bank'), 'requestTranfer', '__bkRequestOrig', '__bkRequest'),
        (('core', 'player', 'Bank'), 'checkUse', '__bkCheckUseOrig', '__bkNoMerge'),
        (('core', 'player', 'Bank'), 'applyTransfer', '__bkApplyOrig', '__bkApply'),
        (('core', 'player', 'Bank'), 'ss_upd', '__bkDeltaOrig', '__bkDelta'),
        (('gpui', 'ExchangePan'), 'init', '__bkQuantityInitOrig', '__bkQuantityInit'),
        (('gpui', 'ExchangePan'), 'kill', '__bkQuantityKillOrig', '__bkQuantityKill'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=functions, wraps=tuple(wraps))


# Merging happens only on the server, never by drag-and-drop prediction.
SOURCE += '''
def __bkNoMerge(op):
    return False
'''
