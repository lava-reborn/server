"""Loot window controls and bounded drawing of the ground items."""
from avm_codegen import Compiler

SOURCE = '''
def __lootDefaults():
    this.__lootDefaultsOrig()
    this.hotKeyArr["LOOT_TAKE_ALL"] = {"keyCode":[69], "keyCode1":[69], "focus":True, "title":"Добыча", "about":"Взять всё из мешка"}

def __lootFilters():
    this.__lootFiltersOrig()
    this.lootArr.push("LOOT_TAKE_ALL")

def __lootInit():
    # Native addItem copies _addItem to onEnterFrame. Capture the complete
    # handler (including grouping, if installed) before init queues items.
    bag = this.lootBag_mc
    if bag and bag._addItem and not bag.__lootStep:
        bag.__lootStep = bag._addItem
        bag._addItem = _global.__lootFrame
    this.__lootInitOrig()
    lol.core.SceneShifter.hotKeyManager.addEventListener("LOOT_TAKE_ALL", this, _global.__lootTakeKey)

def __lootFrame():
    queue = this.itemStack
    started = getTimer()
    steps = 0
    # One native step normally starts one icon. Allow a small burst, leaving
    # slow frames, retries, deduplication and completion to the native handler.
    while steps < 6 and this.__lootStep:
        before = len(queue)
        this.__lootStep()
        steps = steps + 1
        if this.onEnterFrame != _global.__lootFrame or this.itemStack != queue:
            return
        # A step that already drained a full metadata batch has done enough.
        if len(queue) == 0 or len(queue) >= before or before - len(queue) >= 64 or getTimer() - started >= 4:
            return

def __lootTakeKey():
    keys = lol.core.SceneShifter.hotKeyManager
    if keys.enabled and keys.checkFilter("loot") and this.loot and this.loot.status:
        this.transferAll()

def __lootKill():
    bag = this.lootBag_mc
    if bag and bag.__lootStep:
        if bag.onEnterFrame == _global.__lootFrame:
            bag.onEnterFrame = None
        if bag._addItem == _global.__lootFrame:
            bag._addItem = bag.__lootStep
        bag.__lootStep = None
    lol.core.SceneShifter.hotKeyManager.removeEventListener("LOOT_TAKE_ALL", this, _global.__lootTakeKey)
    if this.loot:
        this.loot.removeEventListener("transferAll", this, this.transferAllOk)
    this.__lootKillOrig()

def __lootTransferAll():
    if this.__lootTakePending or not this.status:
        return
    message = new(lol.server.mess.CSM_SSUpdate, lol.core.player.Loot.UPD_GET_ALL, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, 0)))
    message.addProp("partial", 1)
    message.addProp("confirm_loot", 1)
    if this.XMC.Send(message):
        this.__lootTakePending = True
        # Loot.kill skips allTranferAck, shifting every following reply if
        # the player closes early. Keep this request in its own FIFO slot.
        lol.server.XMLCCallStack.addCall("cmdAck", this, _global.__lootReceipt)

def __lootReceipt(obj):
    if this.bag and this.bag == lol.core.Master.getInstance().gamer.equipment.bag:
        this.allTranferAck(obj)

def __lootTransferAck(obj):
    this.__lootTakePending = False
    if obj.param.res == 0 and obj.param.loot_partial != None:
        # A full confirmed pickup can differ from the displayed snapshot.
        # Missing marker = old server, retain its native full-transfer path.
        ids = obj.param.loot_removed
        i = 0
        while ids and i < ids.length:
            item = this.lootBag.getItem(ids[i])
            if item:
                this.removeItem(this.lootBag, item)
            i = i + 1
        ids = obj.param.loot_taken
        if ids and len(ids):
            # One snapshot per receipt, never keep inventory references across calls.
            owned = _global.__lootIndex(this.bag)
            ground = _global.__lootIndex(this.lootBag)
            equipment = lol.core.Master.getInstance().gamer.equipment
            i = 0
            while i < len(ids):
                key = "i" + String(ids[i])
                item = ground[key]
                if item:
                    this.removeItem(this.lootBag, item)
                    ground[key] = None
                if not owned[key]:
                    if not item:
                        item = this.createItem(ids[i])
                    if item:
                        owned[key] = item
                        if lol.core.objects.Heapable.prototype.isPrototypeOf(item):
                            this.heapStack.push(item)
                        _global.__lootEquip(this, equipment, this.bag, item, None)
                i = i + 1
        if obj.param.loot_partial == 1 and obj.param.loot_remaining != None and this.status:
            _global.__lootSyncRemaining(this, obj.param.loot_remaining)
        if obj.param.loot_partial == 0 and this.status:
            this.dispatchEvent({"type":"transferAll"})
        this.joinHeapStack()
        return
    this.__lootTransferAckOrig(obj)

def __lootIndex(bag):
    rows = bag.getItems()
    index = {}
    i = 0
    while i < len(rows):
        index["i" + String(rows[i].oID)] = rows[i]
        i = i + 1
    return index

def __lootSyncRemaining(owner, ids):
    keep = {}
    i = 0
    while i < len(ids):
        keep["i" + String(ids[i])] = True
        i = i + 1
    rows = owner.lootBag.getItems()
    i = len(rows)
    while i > 0:
        i = i - 1
        item = rows[i]
        key = "i" + String(item.oID)
        if keep[key]:
            keep[key] = False
        else:
            owner.removeItem(owner.lootBag, item)
    i = 0
    while i < len(ids):
        key = "i" + String(ids[i])
        if keep[key]:
            keep[key] = False
            item = owner.createItem(ids[i])
            if item:
                owner.addItem(owner.lootBag, item)
        i = i + 1

def __lootEquip(owner, equipment, dest, item, pos):
    equipment.addItem(dest, item, pos)
    owner.dispatchEvent({"type":"addItem", "item":item, "slot":dest, "i":pos})

def __lootAddItem(slot, item, pos):
    dest = this.getSlot(slot)
    equipment = lol.core.Master.getInstance().gamer.equipment
    if equipment and dest == equipment.bag and item:
        # Loot shares the bag, but its inherited mutator bypasses PersEquip's
        # healing index and the weapon panel's inventory notifications.
        if not dest.getItem(item.oID):
            _global.__lootEquip(this, equipment, dest, item, pos)
        return
    return this.__lootAddItemOrig(slot, item, pos)

def __lootRemoveItem(slot, item):
    dest = this.getSlot(slot)
    equipment = lol.core.Master.getInstance().gamer.equipment
    if equipment and dest == equipment.bag and item:
        if dest.getItem(item.oID):
            equipment.removeItem(dest, item)
            this.dispatchEvent({"type":"removeItem", "item":item, "slot":dest})
        return
    return this.__lootRemoveItemOrig(slot, item)

def __lootHealReady(obj):
    item = obj.target
    # A picked-up stack can be merged, dropped or consumed before its SI
    # arrives. Its deferred callback must not reinsert a departed medicine.
    owned = this.findItem(item.oID)
    if owned and owned.item == item:
        return this.__lootHealReadyOrig(obj)
    item.removeEventListener("itemUpdate", this, this.hItemUpdate)

def __ownLoot(obj):
    p = obj.param
    if not this.__ownBags:
        this.__ownBags = {}
    i = 0
    while p.own_hex and i < p.own_hex.length:
        pos = p.own_hex[i]
        this.__ownBags[pos] = True
        this.dispatchEvent({"type":"markBag", "pos":pos})
        i = i + 1
    i = 0
    while p.unown_hex and i < p.unown_hex.length:
        pos = p.unown_hex[i]
        this.__ownBags[pos] = False
        this.dispatchEvent({"type":"markBag", "pos":pos})
        i = i + 1
    if p.s_status == 0:
        i = 0
        while p.hex and i < p.hex.length:
            this.__ownBags[p.hex[i]] = False
            i = i + 1
    this.__ownLootOrig(obj)

def __ownBagsInit():
    if not this.currentLocation.__ownBags:
        this.currentLocation.__ownBags = {}
    this.currentLocation.addEventListener("markBag", this, _global.__ownBagMark)
    this.__ownBagsInitOrig()

def __ownBagAdded(obj):
    this.__ownBagAddedOrig(obj)
    # DisplayLocScene.addBag appends the clip before registering its focus.
    # Do not keep references beyond this call: cells and sprites are reused.
    bags = this.lootBagList
    if bags and bags.length > 0:
        bag = bags[bags.length - 1]
        if bag and bag.pos == obj.pos:
            _global.__ownBagApply(this, bag)
            return
    _global.__ownBagMark.apply(this, [obj])

def __ownBagMark(obj):
    i = 0
    while this.lootBagList and i < this.lootBagList.length:
        bag = this.lootBagList[i]
        if bag.pos == obj.pos:
            _global.__ownBagApply(this, bag)
            return
        i = i + 1

def __ownBagApply(scene, bag):
    own = scene.currentLocation.__ownBags[bag.pos] == True
    if bag.__ownMark != own:
        bag.__ownMark = own
        manager = scene.cursorManager.sfManager
        entries = manager.sf_arr
        focus = None
        if entries and entries.length > 0:
            focus = entries[entries.length - 1]
        if not focus or focus.target != bag:
            focus = manager.getFocus(bag)
        if focus:
            focus.flare(own or manager.flared == focus)

def __bagFocusActivate(active):
    this.__bagFocusActivateOrig(active)
    # DisplayLocScene supplies runtime=false for stationary loot only.
    if this.runtime == False and this.target and this.target.pos != None:
        if not active:
            # Native deactivate disposes the mask. A truthy disposed bitmap
            # prevents chekOver from rebuilding it on the next hover.
            this.bitmap = None
            this.__bagBounds = None
        else:
            if this.onMouseDown == this.__onMouseDown:
                this.onMouseDown = _global.__bagFocusDown
            clip = this.flareTarget
            if clip and clip._totalframes == 1 and clip.getBounds and this.onMouseMove == this.__onMouseMove:
                box = clip.getBounds(clip)
                if box and box.xMin < box.xMax and box.yMin < box.yMax:
                    box.xMin = box.xMin - 2
                    box.xMax = box.xMax + 2
                    box.yMin = box.yMin - 2
                    box.yMax = box.yMax + 2
                    this.__bagBounds = box
                    this.onMouseMove = _global.__bagFocusMove

def __bagFocusMove():
    # Keep coordinates local to the same static clip across camera pans.
    # Always deliver the native exit event, even on a large cursor jump.
    box = this.__bagBounds
    if box and not this.mouseOvered:
        clip = this.flareTarget
        x = clip._xmouse
        if x < box.xMin or x > box.xMax:
            return
        y = clip._ymouse
        if y < box.yMin or y > box.yMax:
            return
    this.__onMouseMove()

def __bagFocusDown():
    # The manager accepts a click only on its flared member of overArr.
    # Preserve the native pixel check on all hovered clips, including ties.
    if this.mouseOvered:
        this.__onMouseDown()

def __ownBagFlare(show):
    own = this.target.__ownMark == True
    if own and this.__ownBagFlared == True:
        return
    visible = show or own
    this.__ownBagFlared = visible
    return this.__ownBagFlareOrig(visible)

def __ownBagsKill():
    this.currentLocation.removeEventListener("markBag", this, _global.__ownBagMark)
    this.__ownBagsKillOrig()
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('services', 'HotKeyManager'), 'createDefaultArr', '__lootDefaultsOrig', '__lootDefaults'),
        (('services', 'HotKeyFilter'), 'createFilterArr', '__lootFiltersOrig', '__lootFilters'),
        (('gpui', 'LootInterface'), 'init', '__lootInitOrig', '__lootInit'),
        (('gpui', 'LootInterface'), 'kill', '__lootKillOrig', '__lootKill'),
        (('core', 'player', 'Loot'), 'transferAll', '__lootTransferAllOrig', '__lootTransferAll'),
        (('core', 'player', 'Loot'), 'allTranferAck', '__lootTransferAckOrig', '__lootTransferAck'),
        (('core', 'player', 'Loot'), 'addItem', '__lootAddItemOrig', '__lootAddItem'),
        (('core', 'player', 'Loot'), 'removeItem', '__lootRemoveItemOrig', '__lootRemoveItem'),
        (('core', 'player', 'PersEquip'), 'hItemUpdate', '__lootHealReadyOrig', '__lootHealReady'),
        (('core', 'location', 'Location'), 'ss_loot', '__ownLootOrig', '__ownLoot'),
        (('core', 'location', 'DisplayLocScene'), 'initBags', '__ownBagsInitOrig', '__ownBagsInit'),
        (('core', 'location', 'DisplayLocScene'), 'addBag', '__ownBagAddedOrig', '__ownBagAdded'),
        (('core', 'location', 'DisplayLocScene'), 'kill', '__ownBagsKillOrig', '__ownBagsKill'),
        (('display', 'SpriteFocus'), 'activate', '__bagFocusActivateOrig', '__bagFocusActivate'),
        (('display', 'SpriteFocus'), 'flare', '__ownBagFlareOrig', '__ownBagFlare'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=functions, wraps=tuple(wraps))
