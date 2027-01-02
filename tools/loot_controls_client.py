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
    # A full snapshot can arrive after initBags, while the scene is live.
    # Only batch additions to the matching scene. Keep removals synchronous.
    if p.s_status == 1 and p.hex and len(p.hex) > 0:
        # A burst of single-cell additions has the same depth costs as a
        # snapshot. Count only real additions in this synchronous dispatch.
        batch = _global.__lcDispatch
        burst = False
        if batch:
            if batch.bagLocation != this:
                batch.bagLocation = this
                batch.bagPackets = 0
            batch.bagPackets = batch.bagPackets + 1
            burst = batch.bagPackets >= 8
        if burst or len(p.hex) >= 24:
            scene = lol.core.SceneShifter.locationScreen.displayLoc
            if scene and scene.currentLocation == this and not scene.__lcDisposed and not scene.__bagQueue:
                return _global.__bagBatch(scene, this, obj, burst)
    this.__ownLootOrig(obj)

def __ownBagsInit():
    if not this.currentLocation.__ownBags:
        this.currentLocation.__ownBags = {}
    this.currentLocation.addEventListener("markBag", this, _global.__ownBagMark)
    if not this.currentLocation.lootBagList or len(this.currentLocation.lootBagList) < 64:
        return this.__ownBagsInitOrig()
    return _global.__bagBatch(this, this.currentLocation, None, False)

def __bagBatch(scene, location, packet, burst):
    # Keep native handling until the scene has a usable depth list.
    depth = scene.depthManager
    rows = depth.objectList
    sort = depth.sortDisplayList
    if not rows or len(rows) == 0 or not sort or sort == _global.__bagDefer:
        if packet:
            return location.__ownLootOrig(packet)
        return scene.__ownBagsInitOrig()
    # Let the native location consume the packet immediately. Only creation
    # of display clips can span frames, and only on a live, patched scene.
    cells = location.lootBagList
    if packet:
        cells = packet.param.hex
    if scene.__lcSceneFrameOrig and not scene.__lcDisposed and (burst or scene.__bagQueue or len(cells) >= 160):
        if not scene.__bagQueue:
            scene.__bagQueue = {"location":location, "cells":[], "next":0, "slots":{}, "burst":burst}
        if packet:
            return location.__ownLootOrig(packet)
        return scene.__ownBagsInitOrig()
    start = len(rows)
    depth.sortDisplayList = _global.__bagDefer
    try:
        if packet:
            location.__ownLootOrig(packet)
        else:
            scene.__ownBagsInitOrig()
    finally:
        depth.sortDisplayList = sort
        if len(rows) > start:
            _global.__bagOrder(depth, start)

def __bagDefer(obj):
    return

def __bagRemoveObject(clip):
    # Walkers and bags are added after the static grid is built. Only
    # their display row needs removal. Check the live walker on ID reuse.
    item = clip.scObj
    rows = this.objectList
    if item and rows and len(rows) >= 64 and clip.getDepth and (
            item.__lootRow or (item.type == "dynamic" and this.target.playerList[clip.id] == clip)):
        key = clip.getDepth()
        # As in getIndex, try the current depth first. Gaps after splices
        # and a pending redraw can invalidate it. Never trust depth alone.
        if this.reservedDepthsNum:
            index = key - this.reservedDepthsNum
            if rows[index] == item and item.sprite == clip:
                rows.splice(index, 1)
                return
        lo = 0
        hi = len(rows)
        while lo < hi:
            mid = Math.floor((lo + hi) / 2)
            row = rows[mid]
            if row == item and row.sprite == clip:
                rows.splice(mid, 1)
                return
            # SceneObject.sprite returns _sprite. Use the backing clip for
            # probes only, never as proof that the removal target matches.
            sprite = row._sprite or row.sprite
            if not sprite or not sprite.getDepth:
                break
            if sprite.getDepth() < key:
                lo = mid + 1
            else:
                hi = mid
    return this.__bagRemoveObjectOrig(clip)

def __bagOrder(depth, start):
    rows = depth.objectList
    # Reproduce getSimpleCollision using the first front cell at each x.
    # Per-column links share one display node for each wide obstacle.
    head = {}
    tail = head
    columns = {}
    i = 0
    while i < len(rows):
        obj = rows[i]
        node = {"row":obj}
        if i < start:
            tail.after = node
            tail = node
            # SceneObject.front sets left and right to its first and last
            # cells. A single-cell bag shares the very same point.
            cell = obj.left
            if obj.__lootRow and cell and cell == obj.right:
                x = cell.x
                columns[x] = {"node":node, "y":cell.y, "prev":columns[x]}
            elif obj.left and obj.right:
                front = obj.front
                if not front or len(front) == 0 or obj.left.x > obj.right.x or obj.right.x - obj.left.x > 128:
                    break
                j = 0
                while j < len(front):
                    cell = front[j]
                    x = cell.x
                    prev = columns[x]
                    if not prev or prev.node != node:
                        columns[x] = {"node":node, "y":cell.y, "prev":prev}
                    j = j + 1
            elif obj.left or obj.right:
                break
        else:
            point = obj.point
            if not point or obj.left.x != point.x or obj.right.x != point.x:
                break
            x = point.x
            y = point.y
            below = columns[x]
            above = None
            # Keep equal heights in native reverse insertion order.
            while below and not (y > below.y):
                above = below
                below = below.prev
            prev = head
            if below:
                prev = below.node
            node.after = prev.after
            prev.after = node
            entry = {"node":node, "y":obj.left.y, "prev":below}
            if above:
                above.prev = entry
            else:
                columns[x] = entry
        i = i + 1
    if i < len(rows):
        # Unexpected geometry: the input list has not been modified yet.
        pending = rows.splice(start, len(rows) - start)
        i = 0
        while i < len(pending):
            rows.push(pending[i])
            depth.sortDisplayList(pending[i])
            i = i + 1
        return
    node = head.after
    i = 0
    while node:
        rows[i] = node.row
        node = node.after
        i = i + 1
    depth.fromDepth = 0
    depth.redrawSceneFlag = True

def __ownBagAdded(obj):
    queue = this.__bagQueue
    if queue and queue.location == this.currentLocation:
        if queue.slots[obj.pos] != None:
            return
        queue.slots[obj.pos] = len(queue.cells)
        queue.cells.push(obj.pos)
        return
    _global.__bagDraw.apply(this, [obj])

def __bagRemoveCell(pos):
    # The model only appends and splices. Preserve insertion order across
    # removals with numeric ranks, never references to clips or players.
    cells = this.lootBagList
    size = len(cells)
    ranks = this.__bagRanks
    if size < 96 or (not ranks and cells[0] == pos):
        this.__bagRanks = None
        return this.__bagRemoveCellOrig(pos)
    if not ranks:
        ranks = {"ids":{}, "last":0, "count":0}
        this.__bagRanks = ranks
    # Only the suffix appended since the previous removal is unindexed.
    # A duplicate needs the native first-match rule.
    ids = ranks.ids
    i = ranks.count
    while i < size:
        cell = cells[i]
        if ids[cell]:
            this.__bagRanks = None
            return this.__bagRemoveCellOrig(pos)
        ranks.last = ranks.last + 1
        ids[cell] = ranks.last
        i = i + 1
    ranks.count = size
    rank = ids[pos]
    if not rank:
        # A second notification for a vanished cell must not rebuild the
        # whole index. Keep native handling for unrecognised keys.
        return this.__bagRemoveCellOrig(pos)
    lo = 0
    hi = size
    while lo < hi:
        mid = Math.floor((lo + hi) / 2)
        cell = cells[mid]
        if cell == pos:
            ids[pos] = None
            ranks.count = size - 1
            cells.splice(mid, 1)
            this.dispatchEvent({"type":"removeBag", "pos":pos, "__bagSlot":mid})
            return
        if ids[cell] < rank:
            lo = mid + 1
        else:
            hi = mid
    this.__bagRanks = None
    return this.__bagRemoveCellOrig(pos)

def __bagRemoved(obj):
    # A cell can expire and be reused before it has ever been visible.
    queue = this.__bagQueue
    if queue:
        slot = queue.slots[obj.pos]
        if slot != None and slot >= queue.next and queue.cells[slot] == obj.pos:
            queue.cells[slot] = None
            queue.slots[obj.pos] = None
            return
    # Keep native cleanup order. Only reuse the model slot if the clip
    # is already drawn and still represents this exact cell.
    index = obj.__bagSlot
    if index != None:
        bag = this.lootBagList[index]
        if bag and bag.pos == obj.pos:
            this.depthManager.removeObject(bag)
            this.cursorManager.removeFocus(bag)
            bag.removeMovieClip()
            this.lootBagList.splice(index, 1)
            return
    this.__bagRemovedOrig(obj)

def __bagPaint(scene):
    queue = scene.__bagQueue
    if scene.__lcDisposed or scene.currentLocation != queue.location:
        scene.__bagQueue = None
        return
    # Show the first batch immediately. A large snapshot can yield to
    # pending commands for a single window, never on its final batch.
    # A live burst retains its existing per-batch limit.
    if queue.next and (queue.burst or len(queue.cells) - queue.next > 96):
        commands = lol.server.SCMCommands.getInstance().sequence
        elapsed = getTimer() - queue.painted
        if commands and len(commands) >= 64 and elapsed >= 0 and elapsed < 400:
            return
    depth = scene.depthManager
    rows = depth.objectList
    sort = depth.sortDisplayList
    if not rows or not sort or sort == _global.__bagDefer:
        return
    start = len(rows)
    depth.sortDisplayList = _global.__bagDefer
    try:
        # Bound clip creation by time and count. The depth pass follows once.
        started = getTimer()
        end = queue.next + 96
        active = True
        while active and queue.next < len(queue.cells) and queue.next < end:
            pos = queue.cells[queue.next]
            queue.next = queue.next + 1
            if pos != None:
                queue.slots[pos] = None
                _global.__bagDraw.apply(scene, [{"pos":pos}])
            active = scene.__bagQueue == queue and getTimer() - started < 60
    finally:
        depth.sortDisplayList = sort
        if not scene.__lcDisposed and len(rows) > start:
            _global.__bagOrder(depth, start)
        if queue.burst or queue.painted == None:
            queue.painted = getTimer()
    if queue.next == len(queue.cells) and scene.__bagQueue == queue:
        scene.__bagQueue = None

def __bagDraw(obj):
    this.__ownBagAddedOrig(obj)
    # DisplayLocScene.addBag appends the clip before registering its focus.
    bags = this.lootBagList
    if bags and bags.length > 0:
        bag = bags[bags.length - 1]
        if bag and bag.pos == obj.pos:
            if bag.scObj:
                row = bag.scObj
                row.__lootRow = True
                if row.left and row.left == row.right:
                    row.__lootColumn = row.left.x
            focus = _global.__ownBagApply(this, bag)
            if focus:
                _global.__bagIndex(this, focus)
            return
    _global.__ownBagMark.apply(this, [obj])

def __ownBagMark(obj):
    # Pending clips read the latest ownership when they are drawn.
    if this.__bagQueue and this.__bagQueue.slots[obj.pos] != None:
        return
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
        focus = manager.getFocus(bag)
        if focus:
            focus.flare(own or manager.flared == focus)
            return focus

def __bagIndex(scene, focus):
    # Only stationary, single-frame loot uses this path. All coordinates
    # are in core_mc space so scrolling and zoom need no reindexing.
    core = scene.core_mc
    clip = focus.flareTarget
    if not core or focus.runtime != False or not clip or clip._totalframes != 1 or not clip.getBounds or focus.__bagGrid:
        return
    box = clip.getBounds(core)
    if not box or not (box.xMin < box.xMax and box.yMin < box.yMax) or box.xMax - box.xMin > 256:
        return
    grid = scene.__bagGrid
    if not grid:
        grid = {"core":core, "bins":{}, "over":[], "onMouseMove":_global.__bagSweep, "onMouseDown":_global.__bagPress}
        scene.__bagGrid = grid
        Mouse.addListener(grid)
    focus.__bagGrid = grid
    focus.__bagFirst = Math.floor((box.xMin - 2) / 96)
    focus.__bagLast = Math.floor((box.xMax + 2) / 96)
    i = focus.__bagFirst
    while i <= focus.__bagLast:
        if not grid.bins[i]:
            grid.bins[i] = []
        grid.bins[i].push(focus)
        i = i + 1
    Mouse.removeListener(focus)

def __bagPress():
    # Keep the native manager's flared/depth check, including overlapping bags.
    over = this.over
    i = 0
    while i < len(over):
        f = over[i]
        i = i + 1
        if f.__bagGrid == this and f.activated and f.mouseOvered and f.onMouseDown:
            f.onMouseDown()

def __bagSweep():
    col = Math.floor(this.core._xmouse / 96)
    # A jump across columns must send the native exit event first.
    prev = this.over
    over = []
    this.over = over
    i = 0
    while i < len(prev):
        f = prev[i]
        i = i + 1
        if f.__bagGrid == this and f.mouseOvered and (col < f.__bagFirst or col > f.__bagLast):
            f.__onMouseMove()
    rows = this.bins[col]
    i = 0
    while rows and i < len(rows):
        f = rows[i]
        i = i + 1
        if f.activated and f.__bagGrid == this and f.onMouseMove:
            f.onMouseMove()
            if f.mouseOvered:
                over.push(f)

def __bagFocusKill():
    grid = this.__bagGrid
    if grid:
        this.__bagGrid = None
    if grid and grid.bins:
        i = 0
        while i < len(grid.over):
            if grid.over[i] == this:
                grid.over.splice(i, 1)
                break
            i = i + 1
        i = this.__bagFirst
        while grid.bins and i <= this.__bagLast:
            rows = grid.bins[i]
            j = 0
            while rows and j < len(rows):
                if rows[j] == this:
                    rows.splice(j, 1)
                    break
                j = j + 1
            i = i + 1
    this.__bagFocusKillOrig()

def __bagFocusActivate(active):
    # Re-enabling a registered static bag would install the two native
    # mouse handlers only to replace both immediately. Its first move
    # still measures the clip, and deactivation still disposes its mask.
    if active and this.__bagGrid and this.activated == False and this.target.__lcBagFocus:
        clip = this.flareTarget
        if clip and clip._totalframes == 1 and clip.getBounds:
            this.activated = active
            this.onMouseDown = _global.__bagFocusDown
            this.onMouseMove = _global.__bagFocusMove
            return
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
                # A registered loot clip can be activated many times without
                # ever seeing the cursor. Measure only in the first sweep
                # that reaches it. Keep native handlers on unready fallbacks.
                if this.target.__lcBagFocus or _global.__bagMeasure(this, clip):
                    this.onMouseMove = _global.__bagFocusMove

def __bagMeasure(focus, clip):
    box = clip.getBounds(clip)
    if box and box.xMin < box.xMax and box.yMin < box.yMax:
        box.xMin = box.xMin - 2
        box.xMax = box.xMax + 2
        box.yMin = box.yMin - 2
        box.yMax = box.yMax + 2
        focus.__bagBounds = box
        return box

def __bagFocusMove():
    # Keep coordinates local to the same static clip across camera pans.
    # Always deliver the native exit event, even on a large cursor jump.
    box = this.__bagBounds
    if not box:
        box = _global.__bagMeasure(this, this.flareTarget)
        if not box:
            this.onMouseMove = this.__onMouseMove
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
    # Only indexed loot has a first column (zero is valid). The grid is
    # already detached when native kill calls flare(false) twice, then
    # clears the clip filters unconditionally.
    if this.__bagFirst != None and not show and not own and this.__ownBagFlared == False:
        return
    if own and this.__ownBagFlared == True:
        return
    visible = show or own
    this.__ownBagFlared = visible
    return this.__ownBagFlareOrig(visible)

def __ownBagsKill():
    this.__bagQueue = None
    this.currentLocation.removeEventListener("markBag", this, _global.__ownBagMark)
    if this.__bagGrid:
        Mouse.removeListener(this.__bagGrid)
        this.__bagGrid.bins = None
        this.__bagGrid.over = []
        this.__bagGrid = None
    this.__ownBagsKillOrig()
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE, register_locals=(
        '__bagOrder', '__bagRemoveCell', '__bagRemoved', '__bagRemoveObject',
        '__bagFocusKill', '__bagIndex', '__bagDraw', '__bagSweep',
        '__bagFocusMove', '__bagMeasure',
    ))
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
        (('core', 'location', 'LDepthManager'), 'removeObject', '__bagRemoveObjectOrig', '__bagRemoveObject'),
        (('core', 'location', 'Location'), 'removeLootBag', '__bagRemoveCellOrig', '__bagRemoveCell'),
        (('core', 'location', 'Location'), 'ss_loot', '__ownLootOrig', '__ownLoot'),
        (('core', 'location', 'DisplayLocScene'), 'initBags', '__ownBagsInitOrig', '__ownBagsInit'),
        (('core', 'location', 'DisplayLocScene'), 'removeBag', '__bagRemovedOrig', '__bagRemoved'),
        (('core', 'location', 'DisplayLocScene'), 'addBag', '__ownBagAddedOrig', '__ownBagAdded'),
        (('core', 'location', 'DisplayLocScene'), 'kill', '__ownBagsKillOrig', '__ownBagsKill'),
        (('display', 'SpriteFocus'), 'kill', '__bagFocusKillOrig', '__bagFocusKill'),
        (('display', 'SpriteFocus'), 'activate', '__bagFocusActivateOrig', '__bagFocusActivate'),
        (('display', 'SpriteFocus'), 'flare', '__ownBagFlareOrig', '__ownBagFlare'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=functions, wraps=tuple(wraps))
