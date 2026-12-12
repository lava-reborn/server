"""One card per equal state in personal bags; item models and OIDs stay native.

Groups own lightweight linked members, not extra MovieClips. Actions still use
one real representative. No quantity, durability or ownership is written here.
"""
from avm_codegen import Compiler


SOURCE = '''
def __igKey(item, bag):
    unique = "i" + String(item.id)
    root = item.rootID
    if not item.inited:
        return "w" + String(item.id)
    if root == 6 or root < 0:
        return unique
    typeKey = "t" + String(item.typeID)
    meta = bag.__igTypes[typeKey]
    if not meta:
        quest = item.getProp("quest")
        maximum = item.getProp("max_use_count")
        if quest == None or (root == 2 and maximum == None):
            return "w" + String(item.id)
        meta = {"quest":quest, "uses":maximum}
        bag.__igTypes[typeKey] = meta
    if item.quest or meta.quest:
        return unique
    key = "g" + String(root) + ":" + String(item.typeID)
    if root == 2:
        if item.use_count == None:
            return "w" + String(item.id)
        return key + ":" + String(item.use_count) + ":" + String(item.max_use_count or meta.uses) + ":" + String(item.size or 1)
    if root == 0 or root == 1 or root == 5:
        if item.__break == None or item.max_break_cur == None:
            return "w" + String(item.id)
        key = key + ":" + String(item.__break) + ":" + String(item.max_break_cur)
        if root == 0:
            if item.ammo_count == None or item.cur_mode == None:
                return "w" + String(item.id)
            key = key + ":" + String(item.ammo_count) + ":" + String(item.ammo_type) + ":" + String(item.cur_mode)
        return key
    # Existing physical heaps keep their own quantity/split UI. Special
    # objects and trophies may carry hidden identities; keep their cards.
    return unique

def __igPaint(bag, group):
    card = group.head.card
    if not card:
        return
    count = group.count
    if group.head.item.rootID == 2:
        count = count * (group.head.item.getProp("size") or 1)
    if group.count > 1:
        if not card.__igCountLabel:
            card.createTextField("__igCountLabel", card.getNextHighestDepth(), 105, 2, 55, 17)
            label = card.__igCountLabel
            label.selectable = False
            label.embedFonts = False
            label.background = True
            label.backgroundColor = 3355443
            label.textColor = 16777215
            style = new(TextFormat)
            style.font = "_sans"
            style.size = 11
            style.bold = True
            style.align = "right"
            label.setNewTextFormat(style)
        card.__igCountLabel.text = "×" + String(count)
        card.__igCountLabel._visible = True
    elif card.__igCountLabel:
        card.__igCountLabel._visible = False

def __igJoin(bag, node, queued):
    group = bag.__igGroups[node.key]
    if not group:
        group = {"head":None, "tail":None, "count":0}
        bag.__igGroups[node.key] = group
    node.group = group
    node.prev = group.tail
    node.next = None
    if group.tail:
        group.tail.next = node
    else:
        group.head = node
    group.tail = node
    group.count = group.count + 1
    if not queued and group.head == node and node.key.substring(0, 1) != "w":
        bag.__igQueueOrig(node.item, node.pos)
    _global.__igPaint(bag, group)

def __igDetach(bag, node):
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
    if node.card:
        node.card.__igBag = None
        bag.__igRemoveOrig(node.item)
        node.card = None
    if group.count == 0:
        _global.__igDelete(bag.__igGroups, node.key)
    else:
        if leader and group.head.key.substring(0, 1) != "w":
            bag.__igQueueOrig(group.head.item, node.pos)
        _global.__igPaint(bag, group)

def __igAdd(item, pos, n):
    if not this.__igEnabled:
        return this.__igQueueOrig(item, pos, n)
    if not this.__igItems:
        this.__igItems = {}
        this.__igGroups = {}
        this.__igTypes = {}
        _global.__igViews = _global.__igViews or []
        _global.__igViews.push(this)
    ident = "i" + String(item.id)
    if this.__igItems[ident]:
        return
    node = {"item":item, "pos":pos, "allNext":this.__igFirst}
    if this.__igFirst:
        this.__igFirst.allPrev = node
    this.__igFirst = node
    this.__igItems[ident] = node
    this.__igQueueOrig(item, pos, n)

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
    if node.group.head != node or node.key.substring(0, 1) == "w":
        return
    this.__igDrawOrig(item, pos)
    node.card = this.bagPan.content["item" + String(item.id)]
    node.card.__igBag = this
    this.__igCreated = True
    _global.__igPaint(this, node.group)

def __igPump():
    if not this.__igEnabled:
        return this.__igPumpOrig()
    # Native creation stays limited to one card per frame. Obsolete queued
    # entries need no artwork, and can drain in a bounded batch.
    i = 0
    began = getTimer()
    while i < 64:
        this.__igCreated = False
        this.__igPumpOrig()
        i = i + 1
        if this.__igCreated or len(this.itemStack) == 0 or getTimer() - began >= 8:
            return

def __igChanged(event):
    item = event.target
    node = this.__igItems["i" + String(item.id)]
    if not node or node.item != item:
        return
    if node.key == None:
        return
    key = _global.__igKey(item, this)
    if key == node.key:
        return
    _global.__igDetach(this, node)
    node.key = key
    _global.__igJoin(this, node)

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
    if this.__igEnabled:
        this.removeAllItems()
    return this.__igKillOrig()

def __igClearBag(target):
    bag = this.slots[target.id]
    if bag.__igEnabled:
        return bag.removeAllItems()
    return this.__igClearBagOrig(target)

def __igEquipInit():
    this.bag_mc.__igEnabled = True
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
        if not this.__igWeightInitTimer:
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
    if panel.__igWeightInitTimer:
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
    if panel.__igWeightInitTimer:
        clearInterval(panel.__igWeightInitTimer)
    panel.__igWeightInitTimer = None
    if panel.equipment:
        panel.equipment.removeEventListener("addItem", panel, panel.count)
        panel.equipment.removeEventListener("removeItem", panel, panel.count)
    if panel.__igWeightAttrs:
        panel.__igWeightAttrs.removeEventListener(lol.events.PlayerEvent.UPDATE_PARAMS, panel, panel.updateParam)
    panel.equipment = None
    panel.__igWeightAttrs = None

def __igCardKill():
    # Native kill detaches its window listener, but leaves item listeners.
    # Regrouping/repair must not retain retired cards on long-lived models.
    item = this.item
    if item:
        item.removeEventListener("itemUpdate", this)
        item.removeEventListener("itemUpdate", this, this.attachAmmoMode)
    this.__igBag = None
    return this.__igCardKillOrig()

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
    if not this.__igHealSortTimer:
        this.__igHealSortTimer = setInterval(_global.__igFlushHealSort, 40, this)

def __igParseBag(arr):
    # Native parseBag calls addItem with check_set enabled for every bag
    # item. Bag contents do not change worn sets: recount once at the end.
    known = {}
    previous = this.bag.getItems()
    i = 0
    while i < len(previous):
        known["i" + String(previous[i].id)] = True
        i = i + 1
    i = 0
    while i < len(arr):
        item = this.createItem(arr[i], not this.isGamer)
        if item and not known["i" + String(item.id)]:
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
    if owner.__igHealSortTimer:
        clearInterval(owner.__igHealSortTimer)
    owner.__igHealSortTimer = None
    owner.healArr.sortOn("max_h_rest", 16)
    owner.eatArr.sortOn("max_st_rest")
    # WeaponPan schedules an ammunition recount on either notification.
    # Emitting these for every loaded kit turns a load into repeated bag scans.
    owner.dispatchEvent({"type":"updateHealItem"})
    owner.dispatchEvent({"type":"updateEatItem"})

def __igEquipKill():
    if this.__igHealSortTimer:
        clearInterval(this.__igHealSortTimer)
    this.__igHealSortTimer = None
    return this.__igEquipKillOrig()

def __igScheduleWeight():
    if not _global.__igWeightTimer:
        _global.__igWeightTimer = setInterval(_global.__igFlushWeights, 40)

def __igFlushWeights():
    if _global.__igWeightTimer:
        clearInterval(_global.__igWeightTimer)
    _global.__igWeightTimer = None
    panels = lol.core.SceneShifter._ref.UIPanels
    names = ["equip", "trade", "bank", "barter", "mail"]
    i = 0
    while i < len(names):
        panel = panels[names[i]].instance.content.weightPan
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
    bodies = {name: (args, body) for name, args, body in functions}
    delete = Asm().var('mapping').var('key').op('delete').op('pop')
    functions.append(('__igDelete', ('mapping', 'key'), delete))
    specs = (
        ('gpui', 'BagInterface', 'addItem', '__igQueueOrig', '__igAdd'),
        ('gpui', 'BagInterface', '__addItem', '__igDrawOrig', '__igDraw'),
        ('gpui', 'BagInterface', '_addItem', '__igPumpOrig', '__igPump'),
        ('gpui', 'BagInterface', 'removeItem', '__igRemoveOrig', '__igRemove'),
        ('gpui', 'BagInterface', 'removeAllItems', '__igClearOrig', '__igClear'),
        ('gpui', 'BagInterface', 'kill', '__igKillOrig', '__igKill'),
        ('gpui', 'BagInterface', 'getTotalItemWeight', '__igWeightOrig', '__igWeight'),
        ('gpui', 'WeightPan', 'count', '__igCountWeightOrig', '__igCountWeight'),
        ('gpui', 'StaffInterface', 'clearBag', '__igClearBagOrig', '__igClearBag'),
        ('gpui', 'EquipInterface', 'init', '__igEquipInitOrig', '__igEquipInit'),
        ('gpui', 'BankInterface', 'init', '__igBankInitOrig', '__igBankInit'),
        ('gpui', 'ItemContainer', 'kill', '__igCardKillOrig', '__igCardKill'),
        ('core.objects', 'Item', 'itemUpdate', '__igItemUpdateOrig', '__igItemUpdate'),
        ('core.player', 'PersEquip', 'addHealItem', '__igAddHealOrig', '__igAddHeal'),
        ('core.player', 'PersEquip', 'parseBag', '__igParseBagOrig', '__igParseBag'),
        ('core.player', 'PersEquip', 'ss_ack', '__igEquipmentAckOrig', '__igEquipmentAck'),
        ('core.player', 'PersEquip', 'kill', '__igEquipKillOrig', '__igEquipKill'),
    ) + tuple(('gpui', cls, 'kill', '__ig%sKillOrig' % cls, '__ig%sKill' % cls)
              for cls in windows)
    return dict(globals=functions, wraps=tuple(
        (tuple(space.split('.')) + (cls,), method, keep, *bodies[helper])
        for space, cls, method, keep, helper in specs))
