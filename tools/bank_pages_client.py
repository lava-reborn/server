"""Paged or continuous storage view over the same filtered group heads."""
SOURCE = """
def __bpParse(arr):
    # The native Bag.chekExist scans every preceding OID on each insert.
    # This index lives for one snapshot only, including any earlier deltas.
    bag = this.visavisBag
    rows = bag.getItems()
    seen = {}
    i = 0
    while i < len(rows):
        seen["i" + String(rows[i].id)] = True
        i = i + 1
    i = 0
    while i < len(arr):
        item = this.createItem(arr[i])
        if item:
            key = "i" + String(item.id)
            if not seen[key]:
                seen[key] = True
                rows.push(item)
                this.dispatchEvent({"type":"addItem", "item":item, "slot":bag})
        i = i + 1

def __bpRead():
    owner = this._parent._parent
    bag = owner.visavisBag_mc
    factory = lol.core.objects.ItemFactory
    queue = factory.callStack
    if not bag.__bp or owner.__icDead:
        this.onEnterFrame = None
        return
    if not len(queue) and not factory.callCount and not len(bag.itemStack):
        if bag.__bp.indexing:
            bag.__bp.indexing = False
            if bag.__bp.showAll:
                _global.__bpQueueAll(bag)
                if len(bag.itemStack):
                    return
        this.reading = False
        owner.bagInfo()
        this.onEnterFrame = None
        return
    if not this.reading:
        this.reading = True
        if len(queue) or factory.callCount:
            bag.__bp.indexing = True
        owner.bagInfo()
    if _global.__bpBusy(owner) or lol.core.Master.getInstance().currentState != lol.core.Master.LOCAL_STATE:
        return
    # Top up only existing, unsent reads for this bank. Never change the
    # global packageLength, message order, in-flight counters or replies.
    # Clamp work per frame even if the transport declines a request.
    remaining = 24 - factory.callCount
    while len(queue) and remaining > 0:
        remaining = remaining - 1
        request = queue[0]
        if request.name == "ss_get_di":
            if not bag.__igItems["i" + String(request.propList.obj).substring(1)]:
                return
        elif request.name == "ss_get_si":
            if bag.__igTypes["category" + String(request.propList.type)] == None:
                return
        else:
            return
        factory.sendCall()
        if factory.__itemBlocked:
            return

def __bpText(clip, name, x, y, width, text, align):
    clip.createTextField(name, clip.getNextHighestDepth(), x, y, width, 19)
    field = clip[name]
    field.selectable = False
    fmt = new(TextFormat)
    fmt.font = "Tahoma"
    fmt.size = 11
    fmt.align = align
    fmt.color = 0xC2BDB0
    field.setNewTextFormat(fmt)
    field.text = text
    return field

def __bpOver():
    this.mark._alpha = 100

def __bpOut():
    this.mark._alpha = 74

def __bpChevron(mark, x):
    mark.moveTo(x - 2, 0 - 4)
    mark.lineTo(x + 2, 0)
    mark.lineTo(x - 2, 4)

def __bpButton(bar, name, x, y, action):
    btn = bar.createEmptyMovieClip(name, bar.getNextHighestDepth())
    btn._x = x
    btn._y = y
    btn.action = action
    width = 24
    if action == "all":
        width = 38
    # Match the dark inset edge and top highlight of the native footer.
    matrix = new(flash.geom.Matrix)
    matrix.createGradientBox(width, 18, Math.PI / 2)
    btn.lineStyle(1, 0x0B0B09)
    btn.beginGradientFill("linear", [0x514F48, 0x34332F, 0x1B1A18], [100, 100, 100], [0, 115, 255], matrix)
    btn.moveTo(0, 0)
    btn.lineTo(width, 0)
    btn.lineTo(width, 18)
    btn.lineTo(0, 18)
    btn.lineTo(0, 0)
    btn.endFill()
    btn.lineStyle(1, 0x79756B)
    btn.moveTo(1, 17)
    btn.lineTo(1, 1)
    btn.lineTo(width - 1, 1)
    btn.onRelease = _global.__bpClick
    if action == "all":
        _global.__bpText(btn, "label", 0, 0, width, "Все", "center")
        return
    mark = btn.createEmptyMovieClip("mark", btn.getNextHighestDepth())
    mark._x = 12
    mark._y = 9
    mark._alpha = 74
    mark.lineStyle(3 / 2, 0xE0DACC)
    if action == "clear":
        mark.moveTo(0 - 3, 0 - 3)
        mark.lineTo(3, 3)
        mark.moveTo(0 - 3, 3)
        mark.lineTo(3, 0 - 3)
    else:
        if action == "prev" or action == "first":
            mark._xscale = 0 - 100
        if action == "first" or action == "last":
            _global.__bpChevron(mark, 0 - 3)
            _global.__bpChevron(mark, 3)
        else:
            _global.__bpChevron(mark, 0)
    btn.onRollOver = _global.__bpOver
    btn.onRollOut = _global.__bpOut
    btn.onReleaseOutside = _global.__bpOut

def __bpMaskKey(mask):
    # Native __addItem writes true even when the saved category is already 1.
    key = ""
    i = 0
    while i < len(mask):
        if mask[i]:
            key = key + "1"
        else:
            key = key + "0"
        i = i + 1
    return key

def __bpInit(owner):
    bar = owner.createEmptyMovieClip("__bkBar", owner.getNextHighestDepth())
    # Keep both rows clear of the lower-right rivet and below the weight.
    bar._x = owner.visavisBag_mc._x - 6
    bar._y = owner.increaseBank_btn._y - 26
    reader = bar.createEmptyMovieClip("reader", bar.getNextHighestDepth())
    reader.onEnterFrame = _global.__bpRead
    _global.__bpText(bar, "caption", 0, 0, 41, "Поиск", "left")
    field = _global.__bpText(bar, "query", 42, 0, 132, "", "left")
    field.type = "input"
    field.selectable = True
    field.maxChars = 48
    field.multiline = False
    field.background = True
    field.backgroundColor = 0x201F1D
    field.border = True
    field.borderColor = 0x656159
    field.onChanged = _global.__bpChanged
    _global.__bpButton(bar, "clearBtn", 179, 0, "clear")
    _global.__bpButton(bar, "firstBtn", 1, 23, "first")
    _global.__bpButton(bar, "prevBtn", 29, 23, "prev")
    _global.__bpText(bar, "counter", 54, 23, 54, "0/0", "center")
    _global.__bpButton(bar, "allBtn", 109, 23, "all")
    _global.__bpButton(bar, "nextBtn", 151, 23, "next")
    _global.__bpButton(bar, "lastBtn", 179, 23, "last")
    owner.visavisBag_mc.__bp = {"rows":[], "hits":[], "page":0, "size":24, "showAll":False, "query":"", "mask":_global.__bpMaskKey(owner.sortMask)}

def __bpMaskBag(obj):
    this.__bpMaskBagOrig(obj)
    state = this.visavisBag_mc.__bp
    # Native withdrawals can also enable a category on the shared mask.
    if state and state.mask != _global.__bpMaskKey(this.sortMask):
        this.__bkBar.onEnterFrame = _global.__bpRefresh

def __bpBusy(owner):
    bank = owner.bank
    return owner.ddFlag or owner.currDDOperation or len(owner.ddOperation_arr) > 0 or bank.__bkPending or bank.__bkAwaitingDelta or len(bank.transferStack) > 0

def __bpChanged():
    bar = this._parent
    bar.resetPage = True
    bar.onEnterFrame = _global.__bpRefresh

def __bpClick():
    bar = this._parent
    owner = bar._parent
    if _global.__bpBusy(owner):
        return
    if this.action == "clear":
        bar.query.text = ""
        bar.resetPage = True
        bar.onEnterFrame = _global.__bpRefresh
        return
    bag = owner.visavisBag_mc
    state = bag.__bp
    if this.action == "all":
        state.showAll = not state.showAll
        if state.showAll and state.page == 0:
            # Keep the first visible cards and their icons in place.
            _global.__bpQueueAll(bag)
            owner.bagInfo()
        else:
            _global.__bpShow(bag)
        return
    if state.showAll:
        return
    page = state.page
    if this.action == "first":
        page = 0
    elif this.action == "prev":
        page = page - 1
    elif this.action == "next":
        page = page + 1
    else:
        page = Math.ceil(len(state.hits) / state.size) - 1
    if page != state.page and page >= 0 and page * state.size < len(state.hits):
        state.page = page
        _global.__bpShow(bag)

def __bpMeets(needs, attrs):
    level = 0
    i = 0
    while i < len(needs):
        if needs[i] > level:
            level = needs[i]
            index = i
        i = i + 1
    return not (level > 0 and attrs[index].level < level)

def __bpMatch(bag, node):
    mask = bag.sortMask
    item = node.item
    if bag.__bp.query:
        name = node.__bpName
        if not name:
            raw = item.getProp("name")
            if raw and raw != "0":
                name = String(raw).toLowerCase()
                node.__bpName = name
        if item.rootID == 6 and lol.gpui.UserSettings.getSetting(lol.gpui.UserSettings.CRUEL_TROPHY):
            name = "трофей"
        if not name or name.indexOf(bag.__bp.query) < 0:
            return False
    if node.__bpQuest:
        return mask[7]
    if not mask[item.rootID]:
        return False
    # Match the two optional price and requirement filters in BagInterface.align.
    if mask[8] or mask[9]:
        attrs = lol.core.Master.getInstance().gamer.attributes
        if mask[8] and (item.getProp("cost") * bag.cost_mod > attrs.afro or item.getProp("g_cost") * bag.cost_mod > attrs.gold):
            return False
        if mask[9]:
            return _global.__bpMeets(item.getProp("need_attribs"), attrs.attribArray) and _global.__bpMeets(item.getProp("need_skills"), attrs.skillArray) and _global.__bpMeets(item.getProp("need_specs"), attrs.specArray)
    return True

def __bpAccept(bag, node):
    state = bag.__bp
    if not node.__bpRow:
        state.rows.push(node)
        node.__bpRow = len(state.rows)
        node.__bpQuest = node.item.getProp("quest")
        if not node.snapshot and not bag.firstAttaching and not bag.sortMask[node.item.rootID]:
            bag.sortMask[node.item.rootID] = True
            bag.dispatchEvent({"type":"changeMask", "sortMask":bag.sortMask})
        if _global.__bpMatch(bag, node):
            state.hits.push(node)
            node.__bpHit = len(state.hits)
            bag.__bkOwner.doLater("bagInfo")
    start = state.page * state.size
    if not node.__bpHit:
        return False
    if state.showAll:
        # Keep lookup fast even if All was clicked before the snapshot finished.
        return not state.indexing or node.__bpHit <= state.size
    return node.__bpHit > start and node.__bpHit <= start + state.size

def __bpDetach(bag, node):
    # A surviving stack keeps its position when its representative leaves.
    replacement = node.next
    if replacement:
        replacement.__bpRow = node.__bpRow
        replacement.__bpQuest = node.__bpQuest
        replacement.__bpHit = node.__bpHit
        replacement.snapshot = True
    elif node.__bpHit and node.__bpHit <= bag.__bp.page * bag.__bp.size:
        # A removal before this page changes both ends of its visible range.
        bag.__bp.shifted = True
    bag.__bp.rows[node.__bpRow - 1] = replacement
    node.__bpRow = None
    node.__bpHit = None
    bag.__bkOwner.__bkBar.onEnterFrame = _global.__bpRefresh

def __bpRefresh():
    owner = this._parent
    if owner.__icDead or not owner.visavisBag_mc.__bp:
        this.onEnterFrame = None
        return
    if _global.__bpBusy(owner):
        return
    this.onEnterFrame = None
    bag = owner.visavisBag_mc
    state = bag.__bp
    # A removal already detached its card and queued any replacement.
    # In the continuous view no page needs to be refilled after it.
    mask = _global.__bpMaskKey(bag.sortMask)
    query = this.query.text.toLowerCase()
    repaint = this.resetPage or state.mask != mask or state.query != query
    if state.showAll:
        repaint = repaint or state.indexing
    elif state.shifted:
        repaint = True
    state.shifted = False
    if this.resetPage:
        state.page = 0
        this.resetPage = False
    state.mask = mask
    state.query = query
    state.hits = []
    rows = state.rows
    # Searches keep row positions. Only close gaps left by withdrawals.
    write = 0
    i = 0
    while i < len(rows):
        node = rows[i]
        if node:
            if write != i:
                rows[write] = node
                node.__bpRow = write + 1
            write = write + 1
            node.__bpHit = None
            if _global.__bpMatch(bag, node):
                state.hits.push(node)
                node.__bpHit = len(state.hits)
        i = i + 1
    if write < len(rows):
        rows.splice(write, len(rows) - write)
    if state.page * state.size >= len(state.hits):
        if state.page > 0 and not state.showAll:
            repaint = True
        state.page = Math.max(0, Math.ceil(len(state.hits) / state.size) - 1)
    if repaint:
        _global.__bpShow(bag)
    else:
        # Removal already retired its own clip. Keep the remaining cards,
        # selection and scroll offset, filling only newly visible slots.
        if not state.showAll:
            _global.__bpFillPage(bag)
        owner.bagInfo()

def __bpQueueAll(bag):
    # Append only missing cards in display order. Never move or cancel a
    # native model read. The reader resumes this once the index is complete.
    state = bag.__bp
    end = len(state.hits)
    if state.indexing:
        end = Math.min(end, state.size)
    i = 0
    while i < end:
        node = state.hits[i]
        if node.__bpRow and not node.card and not node.__bpQueued:
            node.snapshot = True
            node.__bpQueued = True
            bag.__igQueueOrig(node.item)
        i = i + 1
    if len(bag.itemStack):
        bag.__bkOwner.__bkBar.reader.onEnterFrame = _global.__bpRead

def __bpShow(bag):
    state = bag.__bp
    bag.pressOut()
    bag.clearSelectList()
    bag.selectList = None
    bag.currSelectItem = None
    i = 0
    while i < len(bag.itemList):
        row = bag.itemList[i]
        row.item_mc.__igBag = None
        bag.__igItems["i" + String(row.item.id)].card = None
        i = i + 1
    # Bypass the group reset, but keep the native card teardown and listeners.
    bag.__igClearOrig()
    bag.bagPan.vBar.__position = 0
    bag.bagPan.setPosition(0, 0)
    if state.showAll:
        _global.__bpQueueAll(bag)
        bag.__bkOwner.bagInfo()
        return
    _global.__bpFillPage(bag)
    bag.__bkOwner.bagInfo()

def __bpFillPage(bag):
    state = bag.__bp
    start = state.page * state.size
    # Late names can shift both page boundaries even with the same query.
    # Retire only off-page clips, leaving the model and surviving selection intact.
    i = len(bag.itemList)
    while i > 0:
        i = i - 1
        row = bag.itemList[i]
        node = bag.__igItems["i" + String(row.item.id)]
        if node and (not node.__bpHit or node.__bpHit <= start or node.__bpHit > start + state.size):
            row.item_mc.__igBag = None
            node.card = None
            bag.__igRemoveOrig(row.item)
    i = Math.min(len(state.hits), start + state.size)
    while i > start:
        i = i - 1
        node = state.hits[i]
        if node.__bpRow and not node.card and not node.__bpQueued:
            node.snapshot = True
            node.__bpQueued = True
            bag.__igQueueOrig(node.item)
            entry = bag.itemStack.pop()
            bag.itemStack.unshift(entry)

def __bpEnable(btn, enabled):
    btn.enabled = enabled
    btn._alpha = 100
    if not enabled:
        btn._alpha = 48

def __bpInfo():
    this.__bpInfoOrig()
    state = this.visavisBag_mc.__bp
    if state:
        count = len(state.hits)
        pages = Math.ceil(count / state.size)
        page = Math.min(pages, state.page + 1)
        bar = this.__bkBar
        label = String(page) + "/" + String(pages)
        if state.showAll:
            label = String(count)
            bar.allBtn.label.text = "По " + String(state.size)
            page = 0
            pages = 0
        else:
            bar.allBtn.label.text = "Все"
        if bar.reader.reading:
            label = label + "..."
        bar.counter.text = label
        _global.__bpEnable(bar.firstBtn, page > 1)
        _global.__bpEnable(bar.prevBtn, page > 1)
        _global.__bpEnable(bar.nextBtn, page < pages)
        _global.__bpEnable(bar.lastBtn, page < pages)
        this.visavisBagInfo_txt.text = String(count)

def __bpView(obj):
    if not this.visavisBag_mc.__bp:
        return this.__bpViewOrig(obj)
    if _global.__bpBusy(this):
        this.listIconPan._typeOfList()
        return
    if obj.typeOfList == this.typeOfList:
        return
    lol.gpui.UserSettings.setSetting(lol.gpui.UserSettings.TYPE_OF_LIST_BANK, obj.typeOfList)
    this.bag_mc.pressOut()
    this.bag_mc.clearSelectList()
    this.bag_mc.selectList = None
    this.bag_mc.currSelectItem = None
    this.clearBag(this.bank.bag)
    this.typeOfList = obj.typeOfList
    this.bag_mc.typeOfList = obj.typeOfList
    this.visavisBag_mc.typeOfList = obj.typeOfList
    this.bag_mc.firstAttaching = True
    this.initBag(this.bank.bag)
    _global.__bpShow(this.visavisBag_mc)
"""
