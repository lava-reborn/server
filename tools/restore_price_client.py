"""Update the existing restore button after each native repair-slot path."""
from avm_codegen import Compiler


SOURCE = '''
def __restorePrice(panel):
    item = panel.repair_slot.item_mc.item
    panel.restoreGold_btn.enabled = False
    panel.restoreGoldCost_txt.text = ""
    panel.__restoreGoldIcon._visible = True
    panel.__restoreAfroIcon._visible = False
    if not item:
        panel.restoreGoldCost_txt.text = "0"
        return
    base = item.getProp("g_restore_base")
    afro = item.getProp("a_restore_base")
    divisor = 100
    modifier = lol.core.GConstatns.gold_restore_price_mod
    if afro:
        base = afro
        divisor = 1
        modifier = 1
        panel.__restoreGoldIcon._visible = False
        panel.__restoreAfroIcon._visible = True
    factory = item.getProp("max_break_abs")
    ceiling = item.getProp("max_break_cur")
    if not _global.__restoreReady(item):
        return
    price = Math.max(1, Math.round(base * modifier * (factory - ceiling) / factory))
    panel.restoreGoldCost_txt.text = String(price / divisor)
    panel.restoreGold_btn.enabled = True
    panel.repairByAfro_btn.enabled = False
    panel.repairByGold_btn.enabled = False
    panel.repairAfroCost_txt.text = ""
    panel.repairGoldCost_txt.text = ""

def __restoreReady(item):
    if not item:
        return False
    factory = item.getProp("max_break_abs")
    ceiling = item.getProp("max_break_cur")
    current = item.getProp("__break")
    base = item.getProp("g_restore_base") or item.getProp("a_restore_base")
    return base and factory and ceiling >= 0 and ceiling < factory and current >= 0 and current <= ceiling and (current == ceiling or (current == 0 and ceiling == 1))

def __restoreObjects():
    this.__restoreObjectsOrig()
    # A refused repair leaves the selected item damaged. Native initObjects
    # queues it again, even though its card is already in the repair slot.
    selected = this.repair_slot.item_mc.item
    queue = this.bag_mc.itemStack
    if selected and queue:
        i = len(queue)
        while i > 0:
            i = i - 1
            if queue[i].item == selected:
                queue.splice(i, 1)
        this.bag_mc.totalStackLength = len(queue)
    equipment = this.master.gamer.equipment
    groups = [equipment.slots_arr, equipment.action_arr, equipment.bag.itemList]
    group = 0
    while group < len(groups):
        entries = groups[group]
        i = 0
        while i < len(entries):
            item = entries[i]
            if group < 2:
                item = item.item
            # Native getBreakedItems already supplied damaged things. Add only
            # repaired items with a lost ceiling, without changing bulk repair.
            if item != this.repair_slot.item_mc.item and _global.__restoreReady(item) and item.getProp("__break") == item.getProp("max_break_cur"):
                this.bag_mc.addItem(item)
            i = i + 1
        group = group + 1

def __restoreItemOut():
    # Native repair plays an animation then removes the selected item. Keep
    # the repaired item selected so restoration is the next explicit action.
    if _global.__restoreReady(this.repair_slot.item_mc.item):
        this.repair_slot._alpha = 100
        this.repairCostCount()
        return
    this.__restoreItemOutOrig()

def __restoreBulkItems(panel):
    items = panel.master.gamer.equipment.getBreakedItems()
    result = []
    i = 0
    while i < len(items):
        item = items[i]
        i = i + 1
        if item.getProp("__break") == 0 and item.getProp("max_break_cur") == 1:
            continue
        result.push(item)
    return result

def __restoreTotal(panel, gold):
    # Same per-item rounding as RepairInterface, on the actual repair list.
    items = _global.__restoreBulkItems(panel)
    total = 0
    i = 0
    while i < len(items):
        item = items[i]
        i = i + 1
        cost = item.getProp("cost")
        if cost:
            rate = panel.cost_mod
            modifier = item.getProp("repair_mod")
            if modifier != None:
                rate = rate * modifier
            price = Math.floor(cost * rate * (1 - item.getCurQuality()))
            if gold:
                price = panel.calcGoldCostFromAfroCost(price)
            total = total + price
    return total

def __restoreTotalAfro():
    return _global.__restoreTotal(this, False)

def __restoreTotalGold():
    return _global.__restoreTotal(this, True)

def __restoreBulkAfro(event):
    event.target.removeEventListener("click", this, this._repairAllItemByAfro)
    lol.core.SceneShifter.closeWindow("query")
    if event.success:
        _global.__restoreSendBulk(this, lol.core.player.Trade.UPD_REPAIR)

def __restoreBulkGold(event):
    event.target.removeEventListener("click", this, this._repairAllItemByGold)
    lol.core.SceneShifter.closeWindow("query")
    if event.success:
        _global.__restoreSendBulk(this, lol.core.player.Trade.UPD_REPAIR_GOLD)

def __restoreSendBulk(panel, code):
    if panel.__restoreBatch:
        return
    items = _global.__restoreBulkItems(panel)
    if not len(items):
        return
    batch = {"left":0, "failed":False}
    panel.__restoreBatch = batch
    # Match Trade.repairItem's request order. Bind each accepted command to
    # its own callback instead of consuming unrelated Trade.repAck events.
    i = len(items)
    while i > 0:
        i = i - 1
        oid = items[i].oID
        if oid:
            serial = new(lol.data.BigUINT, new(lol.data.BigUINTCluster, oid))
            message = new(lol.server.mess.CSM_SSUpdate, code, serial)
            if panel.dropTarget.XMC.Send(message):
                batch.left = batch.left + 1
                lol.server.XMLCCallStack.addCall("cmdAck", panel, panel.repAllAck, batch)
                continue
        batch.failed = True
    if batch.left == 0:
        _global.__restoreFinish(panel, batch)

def __restoreBulkAck(event):
    batch = event.data
    if not batch or batch != this.__restoreBatch:
        return
    if event.param.res != "0":
        batch.failed = True
    batch.left = batch.left - 1
    if batch.left == 0:
        _global.__restoreFinish(this, batch)

def __restoreFinish(panel, batch):
    panel.__restoreBatch = None
    if batch.failed:
        alert = lol.core.SceneShifter.openNewWindow("alert")
        alert.content.label = "Некоторые предметы не удалось отремонтировать"
    # The server sends dynamic item info immediately after its ACK.
    panel.bag_mc.itemStack = []
    panel.clearObjects()
    panel.doLater("initObjects")
    if panel.repair_slot.item_mc.item:
        panel.doLater("repairCostCount")

def __restoreKill():
    this.__restoreBatch = None
    return this.__restoreKillOrig()

def __restoreInit():
    this.__restoreInitOrig()
    _global.__restorePrice(this)

def __restoreCount():
    this.__restoreCountOrig()
    _global.__restorePrice(this)

def __restoreDoubleClick():
    this.__restoreDoubleClickOrig()
    _global.__restorePrice(this)

def __restoreDrop():
    this.__restoreDropOrig()
    _global.__restorePrice(this)
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for method, keep, helper in (
        ('init', '__restoreInitOrig', '__restoreInit'),
        ('repairCostCount', '__restoreCountOrig', '__restoreCount'),
        ('onDoubleClick', '__restoreDoubleClickOrig', '__restoreDoubleClick'),
        ('drop', '__restoreDropOrig', '__restoreDrop'),
        ('initObjects', '__restoreObjectsOrig', '__restoreObjects'),
        ('itemOut', '__restoreItemOutOrig', '__restoreItemOut'),
        ('_repairAllItemByAfro', '__restoreBulkAfroOrig', '__restoreBulkAfro'),
        ('_repairAllItemByGold', '__restoreBulkGoldOrig', '__restoreBulkGold'),
        ('kill', '__restoreKillOrig', '__restoreKill'),
        ('countAllRepairAfroCost', '__restoreTotalAfroOrig', '__restoreTotalAfro'),
        ('countAllRepairGoldCost', '__restoreTotalGoldOrig', '__restoreTotalGold'),
        ('repAllAck', '__restoreBulkAckOrig', '__restoreBulkAck'),
    ):
        params, body = bodies[helper]
        wraps.append((('gpui', 'RepairInterface'), method, keep, params, body))
    return dict(globals=[(name, params, body) for name, params, body in functions
                         if name in ('__restorePrice', '__restoreReady', '__restoreBulkItems',
                                     '__restoreTotal', '__restoreSendBulk', '__restoreFinish')], wraps=tuple(wraps))


def artwork(tags):
    """Switch between the repair window's native A/G icons, without redrawing art."""
    import struct
    import widescreen as w

    # Verified native repairInterface (653): Afro sprite 99, gold sprite 102.
    # The gold restoration icon is depth 135, beside restoreGoldCost_txt.
    out = []
    for code, payload, long_header in tags:
        if code != 39 or struct.unpack_from('<H', payload)[0] != 653:
            out.append((code, payload, long_header))
            continue
        if b'restoreGoldCost_txt\0' not in payload:
            raise ValueError('Unexpected native repair interface')
        children = w.split_tags(b'\x08\0\0\0\0\0' + payload[4:])
        icons = [p for c, p, _ in children if c == 26 and
                 struct.unpack_from('<H', p, 1)[0] == 135]
        if len(icons) != 1 or icons[0][0] not in (6, 38) or struct.unpack_from('<H', icons[0], 3)[0] != 102:
            raise ValueError('Unexpected restoration currency icon')
        gold = icons[0]
        if gold[0] == 38:
            if not gold.endswith(b'__restoreGoldIcon\0'):
                raise ValueError('Unexpected named restoration icon')
            gold = gold[:-len(b'__restoreGoldIcon\0')]
        gold = bytes([38]) + gold[1:] + b'__restoreGoldIcon\0'
        afro = bytes([38]) + struct.pack('<HH', 136, 99) + icons[0][5:]
        if icons[0][0] == 38:
            afro = afro[:-len(b'__restoreGoldIcon\0')]
        afro += b'__restoreAfroIcon\0'
        if any(c == 26 and struct.unpack_from('<H', p, 1)[0] == 136
               and not p.endswith(b'__restoreAfroIcon\0') for c, p, _ in children):
            raise ValueError('Restoration icon depth already occupied')
        patched = []
        for c, p, h in children:
            depth = struct.unpack_from('<H', p, 1)[0] if c == 26 else None
            if depth == 136:
                continue
            if depth == 135:
                patched.extend(((26, gold, False), (26, afro, False)))
            else:
                patched.append((c, p, h))
        out.append((code, payload[:4] + w.join_tags(b'', patched), long_header))
    return out
