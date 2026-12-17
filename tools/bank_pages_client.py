"""Local paging of the storage pane. Only grouped heads on the page need clips."""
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
        this.reading = False
        owner.bagInfo()
        this.onEnterFrame = None
        return
    if not this.reading:
        this.reading = True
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

def __bpText(clip, name, x, width, text, align):
    clip.createTextField(name, clip.getNextHighestDepth(), x, 0, width, 19)
    field = clip[name]
    field.selectable = False
    fmt = new(TextFormat)
    fmt.font = "Tahoma"
    fmt.size = 11
    fmt.align = align
    fmt.color = 15130586
    field.setNewTextFormat(fmt)
    field.text = text
    return field

def __bpButton(bar, name, x, title, action):
    btn = bar.createEmptyMovieClip(name, bar.getNextHighestDepth())
    btn._x = x
    btn.action = action
    btn.lineStyle(1, 7367520)
    btn.beginFill(3354930)
    btn.moveTo(0, 0)
    btn.lineTo(24, 0)
    btn.lineTo(24, 18)
    btn.lineTo(0, 18)
    btn.lineTo(0, 0)
    btn.endFill()
    _global.__bpText(btn, "label", 0, 24, title, "center")
    btn.onRelease = _global.__bpClick

def __bpInit(owner):
    bar = owner.createEmptyMovieClip("__bkBar", owner.getNextHighestDepth())
    bar._y = 8
    reader = bar.createEmptyMovieClip("reader", bar.getNextHighestDepth())
    reader.onEnterFrame = _global.__bpRead
    caption = _global.__bpText(bar, "caption", 34, 45, "Поиск", "center")
    caption.background = True
    caption.backgroundColor = 2829094
    field = _global.__bpText(bar, "query", 79, 130, "", "left")
    field.type = "input"
    field.selectable = True
    field.maxChars = 48
    field.multiline = False
    field.background = True
    field.backgroundColor = 1973788
    field.border = True
    field.borderColor = 7367520
    field.onChanged = _global.__bpChanged
    _global.__bpButton(bar, "clearBtn", 213, "x", "clear")
    _global.__bpButton(bar, "firstBtn", 260, "<<", "first")
    _global.__bpButton(bar, "prevBtn", 288, "<", "prev")
    counter = _global.__bpText(bar, "counter", 315, 94, "0 / 0", "center")
    counter.background = True
    counter.backgroundColor = 2829094
    _global.__bpButton(bar, "nextBtn", 412, ">", "next")
    _global.__bpButton(bar, "lastBtn", 440, ">>", "last")
    owner.visavisBag_mc.__bp = {"rows":[], "hits":[], "page":0, "size":24, "query":"", "mask":owner.sortMask.join(",")}

def __bpMaskBag(obj):
    this.__bpMaskBagOrig(obj)
    state = this.visavisBag_mc.__bp
    # Native withdrawals can also enable a category on the shared mask.
    if state and state.mask != this.sortMask.join(","):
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
    return node.__bpHit > start and node.__bpHit <= start + state.size

def __bpDetach(bag, node):
    # A surviving stack keeps its position when its representative leaves.
    replacement = node.next
    if replacement:
        replacement.__bpRow = node.__bpRow
        replacement.__bpQuest = node.__bpQuest
        replacement.__bpHit = node.__bpHit
        replacement.snapshot = True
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
    if this.resetPage:
        state.page = 0
        this.resetPage = False
    state.mask = bag.sortMask.join(",")
    state.query = this.query.text.toLowerCase()
    state.hits = []
    rows = state.rows
    state.rows = []
    i = 0
    while i < len(rows):
        node = rows[i]
        if node:
            state.rows.push(node)
            node.__bpRow = len(state.rows)
            node.__bpHit = None
            if _global.__bpMatch(bag, node):
                state.hits.push(node)
                node.__bpHit = len(state.hits)
        i = i + 1
    if state.page * state.size >= len(state.hits):
        state.page = Math.max(0, Math.ceil(len(state.hits) / state.size) - 1)
    _global.__bpShow(bag)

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
    start = state.page * state.size
    i = Math.min(len(state.hits), start + state.size)
    while i > start:
        i = i - 1
        node = state.hits[i]
        if node.__bpRow and not node.__bpQueued:
            node.snapshot = True
            node.__bpQueued = True
            bag.__igQueueOrig(node.item)
            entry = bag.itemStack.pop()
            bag.itemStack.unshift(entry)
    bag.__bkOwner.bagInfo()

def __bpInfo():
    this.__bpInfoOrig()
    state = this.visavisBag_mc.__bp
    if state:
        count = len(state.hits)
        pages = Math.ceil(count / state.size)
        page = Math.min(pages, state.page + 1)
        bar = this.__bkBar
        label = String(page) + " / " + String(pages)
        if bar.reader.reading:
            label = label + " ..."
        bar.counter.text = label
        bar.firstBtn.enabled = page > 1
        bar.prevBtn.enabled = page > 1
        bar.nextBtn.enabled = page < pages
        bar.lastBtn.enabled = page < pages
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
