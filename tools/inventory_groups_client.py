"""Group equal consumables/resources in personal bags; OIDs stay native.

Groups own lightweight linked members, not extra MovieClips. Actions still use
one real representative. No quantity, durability or ownership is written here.
"""
import struct

from avm_codegen import Compiler


SOURCE = '''
def __igKey(item, bag):
    unique = "i" + String(item.id)
    root = item.rootID
    if not item.inited:
        return "w" + String(item.id)
    # Weapons, clothing (including pouches) and personal identities stay
    # individually selectable. Only consumables/ammunition/resources group.
    if root == 0 or root == 1 or root == 5 or root == 6 or root < 0:
        return unique
    typeKey = "t" + String(item.typeID)
    meta = bag.__igTypes[typeKey]
    if not meta:
        quest = item.getProp("quest")
        maximum = item.getProp("max_use_count")
        if quest == None or (root == 2 and maximum == None):
            # Item.initialize can publish the name before it sets quest.
            # Remember only IDs, never a removed card or its model.
            if root == 2:
                node = bag.__igItems[unique]
                if node and not node.waitStatic:
                    pending = "pending" + typeKey
                    if not bag.__igTypes[pending]:
                        bag.__igTypes[pending] = []
                    bag.__igTypes[pending].push(unique)
                    node.waitStatic = True
            return "w" + String(item.id)
        meta = {"quest":quest, "uses":maximum}
        bag.__igTypes[typeKey] = meta
    if item.quest or meta.quest:
        return unique
    key = "g" + String(root) + ":" + String(item.typeID)
    if root == 2:
        if item.use_count == None:
            return "w" + String(item.id)
        return key + ":" + String(item.use_count) + ":" + String(item.max_use_count or meta.uses)
    if root == 3 or root == 4:
        if item.size == None:
            return "w" + String(item.id)
        return key
    # Special objects and trophies may carry hidden identities; keep their cards.
    return unique

def __igUnits(item):
    root = item.rootID
    if root == 2 or root == 3 or root == 4:
        return item.getProp("size") or 1
    return 1

def __igQuantityOnly(item):
    root = item.rootID
    return root == 3 or root == 4 or (root == 2 and item.getProp("max_use_count") == 1)

def __igPaint(bag, group):
    if not group.head:
        return
    card = group.head.card
    if not card:
        return
    if bag.__igPumping:
        if not group.paintQueued:
            group.paintQueued = True
            bag.__igPaintQueue.push(group)
        return
    count = group.units
    if _global.__igQuantityOnly(group.head.item):
        # Single-dose buffs/medicine use the same counter as native A medicine.
        # Only charged kits need a second row to keep their uses fraction.
        card.showAmount(String(count))
        return
    if count > 1:
        if not card.__igCountLabel:
            card.attachMovie("textCharCreate", "__igCountLabel", card.getNextHighestDepth())
            label = card.__igCountLabel
            label.attachText = "numChar"
            label.alignText = "right"
            label.letterSpace = 0 - 3
        label = card.__igCountLabel
        # Reuse the game's bitmap digits, one row above the native uses/ammo
        # counter. Artwork and late item updates must not cover the quantity.
        label._x = card.amount_mc._x
        if bag.__bkOwner and bag.typeOfList == "list" and card.amount_mc._y < 12:
            # Compact bank cards put uses at y=6. Keep both 7px glyphs
            # inside the 35px row instead of changing its height on load.
            if card.__igUsesY == None:
                card.__igUsesY = card.amount_mc._y
            label._y = 2
            card.amount_mc._y = 10
        else:
            label._y = card.amount_mc._y - 12
        label.swapDepths(card.getNextHighestDepth())
        if label.value != String(count):
            label.showValue(String(count))
        label._visible = True
    elif card.__igCountLabel:
        card.__igCountLabel._visible = False
        if card.__igUsesY != None:
            card.amount_mc._y = card.__igUsesY
            card.__igUsesY = None

def __igJoin(bag, node, queued):
    group = bag.__igGroups[node.key]
    if not group:
        group = {"head":None, "tail":None, "count":0, "units":0}
        bag.__igGroups[node.key] = group
    node.retry = None
    node.group = group
    node.prev = group.tail
    node.next = None
    if group.tail:
        group.tail.next = node
    else:
        group.head = node
    group.tail = node
    group.count = group.count + 1
    node.units = _global.__igUnits(node.item)
    group.units = group.units + node.units
    if not queued and group.head == node and node.key.substring(0, 1) != "w":
        bag.__igQueueOrig(node.item, node.pos)
        owner = bag.__bkOwner
        if len(bag.itemStack) > 1 and (node.received or (owner.__bkFiltered and owner.sortMask[node.category])):
            # Requeue a late selected card without jumping ahead of a withdrawal.
            pending = bag.itemStack
            entry = pending.pop()
            index = 0
            if not node.received:
                while index < len(pending):
                    front = bag.__igItems["i" + String(pending[index].item.id)]
                    if not front.received:
                        break
                    index = index + 1
            pending.splice(index, 0, entry)
    _global.__igPaint(bag, group)

def __igDetach(bag, node):
    if node.__bpRow:
        _global.__bpDetach(bag, node)
    group = node.group
    leader = group.head == node
    if node.prev:
        node.prev.next = node.next
    else:
        group.head = node.next
    if node.next:
        node.next.prev = node.prev
    else:
        group.tail = node.prev
    group.count = group.count - 1
    group.units = group.units - node.units
    if node.card:
        node.card.__igBag = None
        bag.__igRemoveOrig(node.item)
        node.card = None
    if group.count == 0:
        _global.__igDelete(bag.__igGroups, node.key)
    else:
        if leader and group.head.key.substring(0, 1) != "w":
            if group.head.__bpRow:
                group.head.__bpQueued = True
            bag.__igQueueOrig(group.head.item, node.pos)
        _global.__igPaint(bag, group)

def __igHidden(bag, item):
    # Match the category part of BagInterface.align. Price and skill
    # filters still belong to the native layout and can change at any time.
    mask = bag.sortMask
    if not mask or not bag.alignEnabled or bag.handAlign:
        return False
    if mask[item.rootID] and mask[7]:
        return False
    if item.getProp("quest"):
        return not mask[7]
    return not mask[item.rootID]

def __igReveal(bag):
    if not bag.__igDeferred or not bag.__igModel:
        return
    bag.__igDeferred = False
    queue = bag.itemStack
    pending = len(queue)
    items = bag.__igModel.getItems()
    i = 0
    while i < len(items):
        item = items[i]
        node = bag.__igItems["i" + String(item.id)]
        if node and node.deferred and node.item == item:
            if _global.__igHidden(bag, item):
                bag.__igDeferred = True
            else:
                node.deferred = False
                bag.__igQueueOrig(item, node.pos)
        i = i + 1
    # A newly selected category may already have a fully indexed row.
    # Let that row paint first when the pane is still empty. Keep the
    # native FIFO if any queued item is a transfer or has been replaced.
    if pending and len(queue) > pending and not len(bag.itemList) and not bag.__igPumping:
        i = 0
        while i < pending:
            item = queue[i].item
            node = bag.__igItems["i" + String(item.id)]
            if not node or node.item != item or not node.snapshot or node.received:
                return
            i = i + 1
        queue.unshift(queue.splice(pending, 1)[0])

def __igMask(obj):
    result = this.__igMaskOrig(obj)
    _global.__igReveal(this.bag_mc)
    return result

def __igMaskBag(obj):
    result = this.__igMaskBagOrig(obj)
    _global.__igReveal(this.bag_mc)
    return result

def __igPosition(bag, node):
    # The model can insert an item at an explicit position. Reindex once
    # after such edits. Appends and removals preserve relative ranks.
    if bag.__igReindex:
        items = bag.__igModel.getItems()
        i = 0
        while i < len(items):
            other = bag.__igItems["i" + String(items[i].id)]
            if other:
                other.rank = i
            i = i + 1
        bag.__igRank = i
        bag.__igReindex = False
    rows = bag.itemList
    lo = 0
    hi = len(rows)
    if not hi or bag.__igItems["i" + String(rows[hi - 1].item.id)].rank < node.rank:
        return hi
    while lo < hi:
        mid = Math.floor((lo + hi) / 2)
        if bag.__igItems["i" + String(rows[mid].item.id)].rank < node.rank:
            lo = mid + 1
        else:
            hi = mid
    return lo

def __igAdd(item, pos, n):
    if not this.__igEnabled:
        return this.__igQueueOrig(item, pos, n)
    # An empty index still belongs to this view until teardown.
    if this.__igItems == None:
        this.__igItems = {}
        this.__igGroups = {}
        this.__igTypes = {}
        _global.__igViews = _global.__igViews or []
        _global.__igViews.push(this)
    ident = "i" + String(item.id)
    if this.__igItems[ident]:
        return
    node = {"item":item, "pos":pos, "allNext":this.__igFirst}
    if this.__bkOwner:
        # Index a type once in the existing view. No new model references.
        key = "category" + String(item.typeID)
        node.category = item.rootID
        if item.quest or this.__bkOwner.bank.__bkQuests["t" + String(item.typeID)]:
            node.category = 7
        this.__igTypes[key] = node.category
    if this.__igSnapshot or (this.__bkOwner and not item.inited):
        node.snapshot = True
    if this.__igFirst:
        this.__igFirst.allPrev = node
    this.__igFirst = node
    this.__igItems[ident] = node
    if this.__igModel:
        node.rank = this.__igRank
        this.__igRank = this.__igRank + 1
        if pos != None:
            this.__igReindex = True
    if this.__bp and not item.inited:
        node.key = "w" + String(item.id)
        _global.__igJoin(this, node, True)
        return
    this.__igQueueOrig(item, pos, n)
    # During the initial fill only, let the first draw batch skip filtered
    # rows. Native addItem just appended this entry. Move the entry alone,
    # leaving model ranks and the order inside each category unchanged.
    preview = this.__igPreview
    if preview and preview.mask[item.rootID]:
        queue = this.itemStack
        if len(queue) <= 64 or not item.inited or item.getProp("quest"):
            this.__igPreview = None
        else:
            entry = queue.pop()
            queue.splice(preview.count, 0, entry)
            preview.count = preview.count + 1
            if preview.count == 2:
                this.__igPreview = None

def __igDraw(item, pos):
    if not this.__igEnabled:
        return this.__igDrawOrig(item, pos)
    node = this.__igItems["i" + String(item.id)]
    # Ignore obsolete native queue entries after removal/regrouping.
    if not node or node.item != item or node.card:
        return
    if node.key == None:
        node.key = _global.__igKey(item, this)
        _global.__igJoin(this, node, True)
    if node.key.substring(0, 1) == "w":
        if this.__bkOwner:
            node.snapshot = True
        return
    if node.group.head != node:
        return
    if this.__igModel:
        # Keep every real item in the group and weight model. Only skip
        # creating a hidden snapshot MovieClip, never a new transfer.
        if node.snapshot and _global.__igHidden(this, item):
            node.deferred = True
            this.__igDeferred = True
            return
        node.deferred = False
        pos = _global.__igPosition(this, node)
    if this.__bp:
        node.__bpQueued = False
        if not _global.__bpAccept(this, node):
            return
        # A new stack representative must occupy the old row, not the tail.
        if not this.__bp.showAll:
            pos = node.__bpHit - 1 - this.__bp.page * this.__bp.size
    # Native _addItem already shifted the entry. Keep it until the card
    # exists so the pump's finally can recover from a failed attachIcon.
    this.__igDrawing = node
    # Delayed snapshot rows are not transfers. Native __addItem otherwise
    # re-enables their category on both sides of the bank.
    if node.snapshot and not node.received and not this.firstAttaching:
        this.__igRestoreAttach = True
        this.firstAttaching = True
    this.__igDrawOrig(item, pos)
    if this.__igRestoreAttach:
        this.firstAttaching = False
        this.__igRestoreAttach = False
    node.card = this.bagPan.content["item" + String(item.id)]
    if not node.card:
        return
    this.__igPriority = node.received or (this.__igModel and not node.snapshot)
    node.received = False
    this.__igDrawing = None
    node.retry = None
    node.card.__igBag = this
    this.__igCreated = True
    _global.__igPaint(this, node.group)

def __igAlign():
    # Only share layouts inside one pump. Transfers and filter changes
    # outside the batch continue to use the native synchronous layout.
    if this.__igPumping and not this.__ilClearing and (this.__bkOwner or (this.__igModel and this.__igDrawing.snapshot)):
        this.__igLayoutPending = True
        return
    return this.__igAlignOrig()

def __igPump():
    if not this.__igEnabled:
        return this.__igPumpOrig()
    # Both panes run on the same frame. Keep the native FIFO, progress
    # events and teardown. Yield early on expensive cards or a withdrawal.
    limit = 1
    budget = 8
    if this.__bkOwner:
        limit = 4
        budget = 3
    elif this.__igModel:
        # Index hidden rows under the usual budget. Only attach a second
        # card if the first one was cheap, leaving time for combat.
        limit = 2
    queue = this.itemStack
    made = 0
    i = 0
    began = getTimer()
    this.__igPumping = True
    this.__igPaintQueue = []
    while i < 64:
        this.__igCreated = False
        if (this.__bp or this.__igModel) and i > 0 and len(queue) > 1:
            # Avoid a native progress event per hidden row while indexing.
            # Always let the native pump run the last entry and its cleanup.
            entry = queue.shift()
            this.__addItem(entry.item, entry.pos)
        else:
            # Native _addItem resets the scroll when a batch finishes.
            # Page changes already reset it explicitly in __bpShow.
            if this.__bp and not this.__bp.showAll and len(queue) == 1 and this.attaching:
                this.attaching = False
            this.__igPumpOrig()
        i = i + 1
        if this.__igCreated:
            made = made + 1
            if this.__igPriority or made >= limit or (this.__igModel and getTimer() - began >= 3):
                break
        if this.__igDrawing or this.itemStack != queue or len(queue) == 0 or getTimer() - began >= budget:
            break

def __igEndPump(bag):
    if not bag.__igPumping:
        return
    if bag.__igRestoreAttach:
        bag.firstAttaching = False
        bag.__igRestoreAttach = False
    bag.__igPumping = False
    pending = bag.__igPaintQueue
    bag.__igPaintQueue = None
    i = 0
    while i < len(pending):
        # Clear every marker before painting: one failed glyph must not keep
        # the remaining groups out of all later batches.
        pending[i].paintQueued = False
        i = i + 1
    node = bag.__igDrawing
    bag.__igDrawing = None
    if node and bag.__igItems["i" + String(node.item.id)] == node and node.group.head == node:
        # A failed draw may have attached a clip before registering it in itemList.
        bag.__igRemoveOrig(node.item)
        partial = bag.bagPan.content["item" + String(node.item.id)]
        if partial:
            partial.kill()
            partial.removeMovieClip()
        if not node.retry:
            node.retry = "queued"
            bag.__igQueueOrig(node.item, node.pos)
        else:
            node.retry = "waiting"
    if bag.__igLayoutPending:
        bag.__igLayoutPending = False
        bag.__igAlignOrig()
    i = 0
    while i < len(pending):
        _global.__igPaint(bag, pending[i])
        i = i + 1

def __igChanged(event):
    item = event.target
    node = this.__igItems["i" + String(item.id)]
    if not node or node.item != item:
        return
    if node.key == None:
        return
    key = _global.__igKey(item, this)
    if key == node.key:
        head = node.group.head
        if node.deferred and not _global.__igHidden(this, item):
            node.deferred = False
            this.__igQueueOrig(item, node.pos)
        elif head.retry == "waiting":
            head.retry = "queued"
            this.__igQueueOrig(head.item, head.pos)
        units = _global.__igUnits(item)
        if units != node.units:
            node.group.units = node.group.units + units - node.units
            node.units = units
            _global.__igPaint(this, node.group)
        return
    node.deferred = False
    _global.__igDetach(this, node)
    node.key = key
    _global.__igJoin(this, node)

def __igStatic(obj, rootID):
    result = this.__igStaticOrig(obj, rootID)
    if rootID == 2 and _global.__igViews:
        pending = "pendingt" + String(obj.param.type)
        views = _global.__igViews.slice()
        i = 0
        while i < len(views):
            bag = views[i]
            ids = bag.__igTypes[pending]
            if ids:
                _global.__igDelete(bag.__igTypes, pending)
                j = 0
                while j < len(ids):
                    node = bag.__igItems[ids[j]]
                    if node and node.waitStatic and node.item.typeID == obj.param.type:
                        node.waitStatic = False
                        _global.__igChanged.apply(bag, [{"target":node.item}])
                    j = j + 1
            i = i + 1
    return result

def __igItemUpdate(param):
    result = this.__igItemUpdateOrig(param)
    # One bridge for open views, instead of a listener on every stored item.
    # Native card listeners still receive their ordinary update first.
    if this.id and _global.__igViews:
        views = _global.__igViews.slice()
        i = 0
        while i < len(views):
            _global.__igChanged.apply(views[i], [{"target":this}])
            i = i + 1
    return result

def __igRemove(item):
    if not this.__igEnabled:
        return this.__igRemoveOrig(item)
    ident = "i" + String(item.id)
    node = this.__igItems[ident]
    if not node or node.item != item:
        return
    if node.group:
        _global.__igDetach(this, node)
    if node.allPrev:
        node.allPrev.allNext = node.allNext
    else:
        this.__igFirst = node.allNext
    if node.allNext:
        node.allNext.allPrev = node.allPrev
    _global.__igDelete(this.__igItems, ident)

def __igReset(bag):
    views = _global.__igViews or []
    i = 0
    while i < len(views):
        if views[i] == bag:
            views.splice(i, 1)
            break
        i = i + 1
    if len(views) == 0:
        _global.__igViews = None
    node = bag.__igFirst
    while node:
        if node.card:
            node.card.__igBag = None
        node = node.allNext
    bag.__igDrawing = None
    bag.__igModel = None
    bag.__igReindex = False
    bag.__igDeferred = False
    bag.__igLayoutPending = False
    bag.__bp = None
    bag.__igFirst = None
    bag.__igItems = None
    bag.__igGroups = None
    bag.__igTypes = None
    bag.itemStack = []
    bag.totalStackLength = 0

def __igClear():
    if this.__igEnabled:
        _global.__igReset(this)
    return this.__igClearOrig()

def __igKill():
    _global.__igDetachPan(this.bagPan)
    if this.__igEnabled:
        this.removeAllItems()
    return this.__igKillOrig()

def __igClearBag(target):
    bag = this.slots[target.id]
    if bag.__igEnabled:
        return bag.removeAllItems()
    return this.__igClearBagOrig(target)

def __igInitBag(target):
    # Enable before the native loop, even for an initially empty bag.
    # Merchant stock, trade offers and attachments have independent identities.
    bag = this.slots[target.id]
    if bag and (target.id == "bag" or target.id == "lootBag"):
        bag.__igEnabled = True
    if bag and bag.__igPersonal and not bag.__igModel and target.id == "bag":
        bag.__igModel = target
        bag.__igRank = 0
        # A filter can hide every row. In that case no native addItem
        # event will populate the counter on first open.
        if not len(bag.itemList):
            bag.sortList = []
            this.bagInfo()
    if bag and (bag.__igModel or (this.bank and (bag == this.bag_mc or bag == this.visavisBag_mc))):
        mask = bag.sortMask
        if bag.__igModel and mask and not mask[7] and bag.alignEnabled and not bag.handAlign and not len(bag.itemStack) and not len(bag.itemList):
            bag.__igPreview = {"mask":mask, "count":0}
        bag.__igSnapshot = True
        try:
            result = this.__igInitBagOrig(target)
        finally:
            bag.__igSnapshot = False
            bag.__igPreview = None
        return result
    return this.__igInitBagOrig(target)

def __igDetachPan(pan):
    # Both the scroll pane and its nested ViewFrame subscribe to Key.
    if pan:
        Key.removeListener(pan)
        if pan.frame:
            Key.removeListener(pan.frame)
        if pan.mouseListener:
            Mouse.removeListener(pan.mouseListener)

def __igReleaseBag(bag):
    if bag:
        _global.__igDetachPan(bag.bagPan)
    if bag and bag.__igEnabled and (bag.__igItems != None or bag.__igModel):
        bag.removeAllItems()

def __igStaffKill():
    # Loot and bank close via StaffInterface without calling BagInterface.kill.
    _global.__igReleaseBag(this.bag_mc)
    _global.__igReleaseBag(this.lootBag_mc)
    _global.__igReleaseBag(this.visavisBag_mc)
    return this.__igStaffKillOrig()

def __igTrophyKill():
    # Registration skips both the staff and bag destructors.
    _global.__igReleaseBag(this.bag_mc)
    return this.__igTrophyKillOrig()

def __igMailPageKill():
    _global.__igReleaseBag(this.bag_mc)
    return this.__igMailPageKillOrig()

def __igEquipInit():
    this.bag_mc.__igEnabled = True
    this.bag_mc.__igPersonal = True
    return this.__igEquipInitOrig()

def __igBankInit():
    this.bag_mc.__igEnabled = True
    this.visavisBag_mc.__igEnabled = True
    return this.__igBankInitOrig()

def __igWeight():
    if not this.__igEnabled:
        return this.__igWeightOrig()
    weight = 0
    node = this.__igFirst
    while node:
        weight = weight + (node.item.getProp("weight") or 0)
        node = node.allNext
    return weight

def __igWeightUnits(item, units):
    if not item:
        return 0
    unit = item._weight
    if unit == None:
        key = "w" + String(item.typeID) + ":" + String(item.rootID)
        unit = units[key]
        if unit == None:
            unit = item.getProp("_weight") or 0
            units[key] = unit
    return unit * (item.size or 1)

def __igCountWeight():
    if this.__igWeightDead:
        return
    # Native parent initialization calls count before its child glyph widgets
    # have completed construction. Defer the first paint to the next tick.
    if not this.__igWeightReady:
        if this.__igWeightInitTimer == None:
            this.__igWeightInitTimer = setInterval(_global.__igReadyWeight, 40, this)
        return
    attrs = lol.core.Master.getInstance().gamer.attributes
    this.__igWeightAttrs = attrs
    if attrs.max_weight:
        this.calcMaxWeight()
    else:
        attrs.addEventListener(lol.events.PlayerEvent.UPDATE_PARAMS, this, this.updateParam)
    units = {}
    rows = this.equipment.bag.getItems()
    grams = 0
    i = 0
    while i < len(rows):
        grams = grams + _global.__igWeightUnits(rows[i], units)
        i = i + 1
    worn = [this.equipment.primaryItem, this.equipment.secondary.item, this.equipment.head.item, this.equipment.armor.item, this.equipment.camouflage.item, this.equipment.legs.item, this.equipment.boots.item, this.equipment.belt.item]
    i = 0
    while i < len(worn):
        grams = grams + _global.__igWeightUnits(worn[i], units)
        i = i + 1
    this.curWeight = grams
    this.kilo.showValue(String(Math.floor(grams / 1000)), 2)
    this.gramm.showValue(String(grams % 1000), None, 3)

def __igReadyWeight(panel):
    if panel.__igWeightInitTimer != None:
        clearInterval(panel.__igWeightInitTimer)
    panel.__igWeightInitTimer = None
    if panel.__igWeightDead:
        return
    panel.__igWeightReady = True
    panel.count()

def __igDisposeWeight(panel):
    if not panel or panel.__igWeightDead:
        return
    panel.__igWeightDead = True
    if panel.__igWeightInitTimer != None:
        clearInterval(panel.__igWeightInitTimer)
    panel.__igWeightInitTimer = None
    if panel.equipment:
        panel.equipment.removeEventListener("addItem", panel, panel.count)
        panel.equipment.removeEventListener("removeItem", panel, panel.count)
    if panel.__igWeightAttrs:
        panel.__igWeightAttrs.removeEventListener(lol.events.PlayerEvent.UPDATE_PARAMS, panel, panel.updateParam)
    panel.equipment = None
    panel.__igWeightAttrs = None

def __igMarksInit():
    if this.transport_mc:
        this.transport_mc.__igMapTransport = True
    return this.__igMarksInitOrig()

def __igMarksKill():
    # The map panel does not call the card destructor. The transport model
    # lives in a shared factory and can finish loading after the map closes.
    card = this.transport_mc
    if card:
        card.__igMapTransport = False
        card.__igWaitingIcon = None
        if card.item:
            card.item.removeEventListener("itemUpdate", card)
    return this.__igMarksKillOrig()

def __igAttachIcon(item):
    if this.__igMapTransport:
        this.__igWaitingIcon = None
        # The map assigns card.item before attachIcon. Vehicle type and
        # artwork ID differ. Never cache transport/undefined.swf on relog.
        if item and item.rootID == 7 and item.getProp("res") == None:
            this.__igWaitingIcon = item
            this.name_txt.text = "ЗАГРУЖАЕТСЯ..."
            item.addEventListener("itemUpdate", this)
            return
    return this.__igAttachIconOrig(item)

def __igCardKill():
    # Native kill detaches its window listener, but leaves item listeners.
    # Regrouping/repair must not retain retired cards on long-lived models.
    item = this.item
    if item:
        item.removeEventListener("itemUpdate", this)
        item.removeEventListener("itemUpdate", this, this.attachAmmoMode)
    this.__igBag = None
    this.__igWaitingIcon = None
    return this.__igCardKillOrig()

def __igCardUpdate(event):
    result = this.__igCardUpdateOrig(event)
    waiting = this.__igWaitingIcon
    if waiting and waiting == this.item and waiting.getProp("res") != None:
        this.__igWaitingIcon = None
        this.__igAttachIconOrig(waiting)
    bag = this.__igBag
    if bag and this.item:
        node = bag.__igItems["i" + String(this.item.id)]
        if node and node.card == this:
            _global.__igPaint(bag, node.group)
    return result

def __igShowAmount(value):
    bag = this.__igBag
    if bag and this.item:
        if _global.__igQuantityOnly(this.item):
            node = bag.__igItems["i" + String(this.item.id)]
            if node and node.card == this:
                value = String(node.group.units)
    # Deferred native paints must not overwrite the aggregate with the leader's size.
    return this.__igShowAmountOrig(value)

def __igAddHeal(item):
    if not item.inited:
        return this.__igAddHealOrig(item)
    health = item.getProp("max_h_rest")
    stamina = item.getProp("max_st_rest")
    if health:
        this.healArr.push({"item":item, "max_h_rest":Number(health)})
    if stamina:
        this.eatArr.push({"item":item, "max_st_rest":Number(stamina)})
    # Quick medicine already compares amounts numerically, rather than
    # relying on list order. Keep the lists live immediately; sort once.
    if this.__igHealSortTimer == None:
        this.__igHealSortTimer = setInterval(_global.__igFlushHealSort, 40, this)

def __igExists(item):
    # parseBag already checked this exact item against the snapshot index.
    # Consume the hint before any addItem listener can run.
    if item and this.__igChecked == item:
        this.__igChecked = None
        return False
    return this.__igExistsOrig(item)

def __igParseBag(arr):
    # Native parseBag calls addItem with check_set enabled for every bag
    # item. Bag contents do not change worn sets: recount once at the end.
    known = {}
    bag = this.bag
    previous = bag.getItems()
    expected = len(previous)
    indexed = len(arr) >= 64
    i = 0
    while i < len(previous):
        known["i" + String(previous[i].id)] = True
        i = i + 1
    i = 0
    while i < len(arr):
        item = this.createItem(arr[i], not this.isGamer)
        if item and not known["i" + String(item.id)]:
            if indexed and bag == this.bag and bag.itemList == previous and len(previous) == expected:
                bag.__igChecked = item
                try:
                    this.addItem(bag, item, None, False)
                finally:
                    bag.__igChecked = None
                expected = expected + 1
            else:
                indexed = False
                this.addItem(this.bag, item, None, False)
            known["i" + String(item.id)] = True
        i = i + 1
    this.checkFullSet()

def __igEquipmentAck(obj):
    mask = Number(obj.data) % 16
    result = this.__igEquipmentAckOrig(obj)
    # A complete owned snapshot already contains worn slots, hands and bag.
    # firstRequest must not fetch the same full inventory again on opening.
    if this.isGamer and (mask == 11 or mask == 15):
        this.first = True
    return result

def __igFlushHealSort(owner):
    if owner.__igHealSortTimer != None:
        clearInterval(owner.__igHealSortTimer)
    owner.__igHealSortTimer = None
    owner.healArr.sortOn("max_h_rest", 16)
    owner.eatArr.sortOn("max_st_rest")
    # WeaponPan schedules an ammunition recount on either notification.
    # Emitting these for every loaded kit turns a load into repeated bag scans.
    owner.dispatchEvent({"type":"updateHealItem"})
    owner.dispatchEvent({"type":"updateEatItem"})

def __igEquipKill():
    if this.__igHealSortTimer != None:
        clearInterval(this.__igHealSortTimer)
    this.__igHealSortTimer = None
    return this.__igEquipKillOrig()

def __igScheduleWeight():
    if _global.__igWeightTimer == None:
        _global.__igWeightTimer = setInterval(_global.__igFlushWeights, 40)

def __igFlushWeights():
    if _global.__igWeightTimer != None:
        clearInterval(_global.__igWeightTimer)
    _global.__igWeightTimer = None
    panels = lol.core.SceneShifter._ref.UIPanels
    names = ["equip", "trade", "bank", "barter", "mail"]
    i = 0
    while i < len(names):
        # SimpleWindow.content schedules a resize. During rollBottom that
        # replaces the slide callback and can leave the window off screen.
        panel = panels[names[i]].instance._content.weightPan
        if panel:
            panel.count()
        i = i + 1
'''


def patches(Asm, undef):
    windows = ('EquipInterface', 'BankInterface', 'TradeInterface',
               'BarterInterface', 'MailInterface')
    source = SOURCE
    for cls in windows:
        # A child window may call its parent's kill. Each prototype needs
        # its own saved method, or dynamic lookup can call the child again.
        source += ('\ndef __ig%sKill():\n'
                   '    _global.__igDisposeWeight(this.weightPan)\n'
                   '    return this.__ig%sKillOrig()\n' % (cls, cls))
    functions = Compiler(Asm, undef).functions(source)
    for i, (name, args, body) in enumerate(functions):
        if name == '__igPump':
            # Native artwork creation can throw. Release the paint batch even
            # then, so subsequent item updates never remain permanently paused.
            final = (Asm().var('this').push(1).var('_global')
                     .push('__igEndPump').op('callmethod').op('pop').assemble())
            native = body.assemble()
            header = bytes((2,)) + struct.pack('<HHH', len(native), 0, len(final)) + b'unused\0'
            guarded = Asm()
            guarded.parts.append(b'\x8f' + struct.pack('<H', len(header)) + header + native + final)
            functions[i] = (name, args, guarded)
    bodies = {name: (args, body) for name, args, body in functions}
    delete = Asm().var('mapping').var('key').op('delete').op('pop')
    functions.append(('__igDelete', ('mapping', 'key'), delete))
    specs = (
        ('gpui', 'BagInterface', 'addItem', '__igQueueOrig', '__igAdd'),
        ('gpui', 'BagInterface', '__addItem', '__igDrawOrig', '__igDraw'),
        ('gpui', 'BagInterface', '_addItem', '__igPumpOrig', '__igPump'),
        ('gpui', 'BagInterface', 'align', '__igAlignOrig', '__igAlign'),
        ('gpui', 'BagInterface', 'removeItem', '__igRemoveOrig', '__igRemove'),
        ('gpui', 'BagInterface', 'removeAllItems', '__igClearOrig', '__igClear'),
        ('gpui', 'BagInterface', 'kill', '__igKillOrig', '__igKill'),
        ('gpui', 'BagInterface', 'getTotalItemWeight', '__igWeightOrig', '__igWeight'),
        ('gpui', 'WeightPan', 'count', '__igCountWeightOrig', '__igCountWeight'),
        ('gpui', 'StaffInterface', 'initBag', '__igInitBagOrig', '__igInitBag'),
        ('gpui', 'StaffInterface', 'kill', '__igStaffKillOrig', '__igStaffKill'),
        ('gpui', 'RegTrophyInterface', 'kill', '__igTrophyKillOrig', '__igTrophyKill'),
        ('gpui', 'MailInterface', 'killNewLetterPage', '__igMailPageKillOrig', '__igMailPageKill'),
        ('gpui', 'StaffInterface', 'clearBag', '__igClearBagOrig', '__igClearBag'),
        ('gpui', 'EquipInterface', 'init', '__igEquipInitOrig', '__igEquipInit'),
        ('gpui', 'EquipInterface', 'changeMask', '__igMaskOrig', '__igMask'),
        ('gpui', 'EquipInterface', 'changeMaskBag', '__igMaskBagOrig', '__igMaskBag'),
        ('gpui', 'BankInterface', 'init', '__igBankInitOrig', '__igBankInit'),
        ('gpui', 'MarksAndPlayersPan', 'init', '__igMarksInitOrig', '__igMarksInit'),
        ('gpui', 'MarksAndPlayersPan', 'kill', '__igMarksKillOrig', '__igMarksKill'),
        ('gpui', 'ItemContainer', 'attachIcon', '__igAttachIconOrig', '__igAttachIcon'),
        ('gpui', 'ItemContainer', 'kill', '__igCardKillOrig', '__igCardKill'),
        ('gpui', 'ItemContainer', 'itemUpdate', '__igCardUpdateOrig', '__igCardUpdate'),
        ('gpui', 'ItemContainer', 'showAmount', '__igShowAmountOrig', '__igShowAmount'),
        ('core.objects', 'ItemFactory', 'initializeItem', '__igStaticOrig', '__igStatic'),
        ('core.objects', 'Item', 'itemUpdate', '__igItemUpdateOrig', '__igItemUpdate'),
        ('core.player', 'PersEquip', 'addHealItem', '__igAddHealOrig', '__igAddHeal'),
        ('core.player', 'Bag', 'chekExist', '__igExistsOrig', '__igExists'),
        ('core.player', 'PersEquip', 'parseBag', '__igParseBagOrig', '__igParseBag'),
        ('core.player', 'PersEquip', 'ss_ack', '__igEquipmentAckOrig', '__igEquipmentAck'),
        ('core.player', 'PersEquip', 'kill', '__igEquipKillOrig', '__igEquipKill'),
    ) + tuple(('gpui', cls, 'kill', '__ig%sKillOrig' % cls, '__ig%sKill' % cls)
              for cls in windows)
    return dict(globals=functions, wraps=tuple(
        (tuple(space.split('.')) + (cls,), method, keep, *bodies[helper])
        for space, cls, method, keep, helper in specs))
