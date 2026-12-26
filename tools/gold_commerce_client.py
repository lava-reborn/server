"""G commerce confirmation; purchase and repair prices stay native."""
from avm_codegen import Compiler

SOURCE = '''
def __esActive():
    panel = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    return not not (panel and panel.trader and panel.trader.eden_shop)

def __esNominal(item):
    return _global.__esActive() and item and (item.rootID == 0 or item.rootID == 1 or item.rootID == 5)

def __esTraderInfo(obj):
    this.__esTraderInfoOrig(obj)
    this.eden_shop = obj.param.eden_shop == 1
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if pan and pan.trader == this:
        _global.__gcRefreshTradeRates(pan)

def __gcRefreshBagPrices(bag, modifier, selling):
    if not bag:
        return
    bag.cost_mod = modifier
    bag.showItemSellMod = selling
    rows = bag.itemList
    if not rows:
        return
    i = 0
    while i < len(rows):
        card = rows[i].item_mc
        if card:
            card.cost_mod = modifier
            card.showItemSellMod = selling
            if card.item and card.priceEnabled and card.price_mc:
                align = "left"
                if card.attachIconEnabled:
                    align = "center"
                card.showCost(card.item, align)
        i = i + 1

def __gcRefreshTradeRates(pan):
    if not pan or not pan.trader:
        return
    pan.cost_mod = pan.trader.smod
    _global.__gcRefreshBagPrices(pan.bag_mc, pan.trader.smod, True)
    _global.__gcRefreshBagPrices(pan.visavisBag_mc, pan.trader.pmod, False)

def __gcTradeInit():
    this.__gcTradeInitOrig()
    _global.__gcRefreshTradeRates(this)

def __gcInitialize(obj):
    this.__gcInitializeOrig(obj)
    this.g_restore_base = obj.g_restore_base
    this.a_restore_base = obj.a_restore_base
    this.a_sale_unit = obj.a_sale_unit
    this.g_sale_unit = obj.g_sale_unit
    this.a_base_sale_unit = obj.a_base_sale_unit
    this.g_base_sale_unit = obj.g_base_sale_unit
    this.mortimer_only = obj.mortimer_only
    this.bp_sell = obj.bp_sell
    this.a_sale_cap = obj.a_sale_cap
    this.g_transfer = obj.g_transfer
    this.g_auction = obj.g_auction
    this.g_auction_base = obj.g_auction_base
    this.eden_sale_unit = obj.eden_sale_unit
    this.eden_sale_gold = obj.eden_sale_gold

def __gcGetProp(prop):
    value = this.__gcGetPropOrig(prop)
    if prop == "exchang":
        transfer = this.__gcGetPropOrig("g_transfer")
        if transfer != None:
            return transfer
    return value

def __gcQuality(item):
    top = item.getProp("max_break_cur")
    if top > 0:
        return Math.min(1, item.getProp("__break") / top)
    top = item.getProp("max_use_count")
    if item.rootID == 2 and top > 0:
        return Math.min(1, item.getProp("use_count") / top)
    return 1

def __gcSaleQuality(item):
    if item.rootID == 0 or item.rootID == 1 or item.rootID == 5:
        factory = item.getProp("max_break_abs")
        ceiling = item.getProp("max_break_cur")
        if not factory or factory <= 0 or not ceiling or ceiling <= 0:
            return 0
        return Math.max(0, Math.min(1, Math.min(item.getProp("__break"), ceiling) / factory))
    return _global.__gcQuality(item)

def __gcSaleUnit(item):
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if pan and pan.trader and pan.trader.smod == 85 / 100:
        unit = item.getProp("g_base_sale_unit")
        if not unit:
            unit = item.getProp("a_base_sale_unit")
    else:
        unit = item.getProp("g_sale_unit")
        if not unit:
            unit = item.getProp("a_sale_unit")
    cap = item.getProp("a_sale_cap")
    if cap and unit:
        return Math.min(cap, unit)
    if not unit:
        unit = cap
    return unit

def __gcBuyTotal(price, count, modifier, root, gold):
    if modifier > 0 and modifier < 1 and (root == 2 or root == 3):
        unit = Math.max(1, Math.min(Math.ceil(price * modifier), Math.ceil(price) - 1))
        return unit * count
    return Math.ceil(price * count * modifier)

def __gcBaseBuyPrice(item, count):
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if lol.gpui.StaffInterface.ssType != "trade" or not pan or not pan.trader:
        return
    if not item or item.tradeID == None or pan.trader.type_list[item.tradeID] != item.typeID:
        return
    if not (item.rootID == 2 or item.rootID == 3) or item.getProp("bg_p_cost"):
        return
    modifier = pan.trader.pmod
    if not (modifier > 0 and modifier < 1):
        return
    gold = item.getProp("g_cost") > 0
    price = item.getProp("cost")
    if gold:
        price = item.getProp("g_cost")
    if not (price > 0 and count > 0):
        return
    total = _global.__gcBuyTotal(price, count, modifier, item.rootID, gold)
    if gold:
        return String(total / 100) + " G"
    return String(total) + " Афро"

def __gcAddCost(rows):
    this.__gcAddCostOrig(rows)
    price = _global.__gcBaseBuyPrice(this.item, 1)
    if price != None:
        rows.push(["Цена на клан базе:", price])
        return
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    item = this.item
    if not pan or not pan.trader or pan.trader.smod != 85 / 100 or not item or item.tradeID != None:
        return
    if item.getProp("mortimer_only"):
        return
    unit = _global.__gcSaleUnit(item)
    if not (unit > 0):
        return
    value = Math.max(1, Math.floor(unit * _global.__gcSaleQuality(item)))
    rows.push(["Выкуп на базе, за 1 шт.:", String(value) + " Афро"])
    if item.rootID == 0 or item.rootID == 1 or item.rootID == 5:
        rows.push(["Ставка выкупа:", "Обычная: 70%, с учётом износа и лимитов"])
    else:
        rows.push(["Ставка выкупа:", "85% вместо 70%, с учётом лимитов"])


def __gcShowCost(item, align):
    # Cards can outlive the rate/side copied when the bag created them.
    # Resolve their current role before either native or custom pricing.
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if lol.gpui.StaffInterface.ssType == "trade" and pan and pan.trader and item:
        this.showItemSellMod = item.tradeID == None
        this.cost_mod = pan.trader.pmod
        if this.showItemSellMod:
            this.cost_mod = pan.trader.smod
    this.__gcShowCostOrig(item, align)
    if lol.gpui.StaffInterface.ssType != "trade":
        return
    if this.showItemSellMod and item.getProp("mortimer_only") and not _global.__moActive():
        this.price_mc._visible = False
        return
    # Native gold cards ignore pmod, while A cards floor a purchase that
    # the server ceils. Quote the same whole purchase in both currencies.
    if not this.showItemSellMod and (item.rootID == 2 or item.rootID == 3) and this.cost_mod > 0 and this.cost_mod < 1:
        gold = this.showPriseInGold and item.getProp("g_cost") > 0
        price = item.getProp("cost")
        if gold:
            price = item.getProp("g_cost")
        if price > 0:
            n = 1
            if this.showHeapCount and item.getProp("size"):
                n = item.getProp("size")
            value = _global.__gcBuyTotal(price, n, this.cost_mod, item.rootID, gold)
            frame = 1
            prefix = "a"
            this.costType = "Афро"
            if gold:
                value = value / 100
                frame = 2
                prefix = "g"
                this.costType = "Золото"
            this.price_mc._visible = value > 0
            this.price_mc.gotoAndStop(frame)
            this.mainCost = value
            if not this.attachIconEnabled:
                value = prefix + String(value)
            this.price_mc.fontContainer.showValue(value)
            return
    if _global.__esNominal(item) and this.showItemSellMod:
        n = 1
        if this.showHeapCount and item.getProp("size"):
            n = item.getProp("size")
        value = Math.floor(item.getProp("eden_sale_unit") * n * _global.__gcSaleQuality(item))
        this.price_mc._visible = value > 0
        if value <= 0:
            return
        gold = item.getProp("eden_sale_gold")
        frame = 1
        this.costType = "Афро"
        prefix = "a"
        if gold:
            frame = 2
            value = value / 100
            this.costType = "Золото"
            prefix = "g"
        this.price_mc.gotoAndStop(frame)
        this.mainCost = value
        if not this.attachIconEnabled:
            value = prefix + String(value)
        this.price_mc.fontContainer.showValue(value)
        return
    base = _global.__gcSaleUnit(item)
    if not base or not this.showItemSellMod or _global.__moActive():
        return
    n = 1
    if this.showHeapCount and item.getProp("size"):
        n = item.getProp("size")
    value = Math.max(1, Math.floor(base * n * _global.__gcSaleQuality(item)))
    this.price_mc._visible = True
    this.price_mc.gotoAndStop(1)
    this.mainCost = value
    this.costType = "Афро"
    if not this.attachIconEnabled:
        value = "a" + String(value)
    this.price_mc.fontContainer.showValue(value)

def __gcAddSell(annotationArr):
    if this.item.getProp("bp_sell") or this.item.getProp("g_sale_unit") > 0:
        annotationArr.push(["Допустимость продажи", "Да"])
        return
    this.__gcAddSellOrig(annotationArr)

def __gcCheckSell(item):
    if item.getProp("mortimer_only") and not _global.__moActive():
        return "Ценности принимает только Мортимер"
    if _global.__esNominal(item):
        if not item.getProp("eden_sale_unit") or _global.__gcSaleQuality(item) <= 0:
            return "Скупщик не принимает этот предмет"
        return
    if not _global.__moActive() and item.getProp("bp_sell"):
        return
    if not _global.__moActive() and item.getProp("g_sale_unit") > 0:
        if (item.rootID == 0 or item.rootID == 1 or item.rootID == 5) and item.getProp("__break") == 0:
            return "Вы не можете продать полностью сломанный предмет"
        if item.rootID == 6:
            return "Вы не можете продать трофеи"
        return
    return this.__gcCheckSellOrig(item)

def __gcExchange(item, title, mode, showGold, selling):
    pan = this.__gcExchangeOrig(item, title, mode, showGold, selling)
    if not selling and (item.rootID == 2 or item.rootID == 3) and mode > 0 and mode < 1:
        pan.__gcBuyRoot = item.rootID
        pan.__gcBuyGold = showGold and item.getProp("g_cost") > 0
        pan.countMoney()
        return pan
    if selling and _global.__esNominal(item):
        pan.cost_num = item.getProp("eden_sale_unit")
        pan.cost_mod = _global.__gcSaleQuality(item)
        pan.showCostInGold = not not item.getProp("eden_sale_gold")
        return pan
    unit = _global.__gcSaleUnit(item)
    if selling and not _global.__moActive() and unit > 0:
        pan.cost_num = unit
        pan.cost_mod = _global.__gcSaleQuality(item)
        pan.showCostInGold = False
    return pan

def __gcCountMoney():
    this.__gcCountMoneyOrig()
    if this.__gcBuyRoot == None or this.sell_bool:
        return
    n = this[this.mainSize]
    if not (n > 0):
        return
    total = _global.__gcBuyTotal(this.cost_num, n, this.cost_mod, this.__gcBuyRoot, this.__gcBuyGold)
    if this.showCostInGold:
        total = total / 100
    this.money_mc.info_txt.text = String(total)

def __gcAuctionCheck():
    item = this.currDDOperation.fromItem
    transfer = item.getProp("g_auction")
    if transfer == None:
        transfer = item.getProp("g_transfer")
    if transfer == None:
        return this.__gcAuctionCheckOrig()
    if not transfer:
        this.createAlert("Этот предмет нельзя передавать")
        return False
    if item.getProp("max_break_cur") > 0 and _global.__gcQuality(item) < 15 / 100:
        this.createAlert("Нельзя выложить предмет поломанный более чем на 85%")
        return False
    if not item.getProp("g_auction_base"):
        this.createAlert("У предмета нет цены для комиссии аукциона")
        return False
    return True

def __gcCommission():
    item = this.lotSlot.item
    if not item:
        return this.__gcCommissionOrig()
    # Ordinary ammo also needs the server's per-round valuation. Native
    # checkComission multiplies the full box price by the number of rounds.
    if not item.getProp("g_auction_base"):
        return this.__gcCommissionOrig()
    if item.rootID != 3 and not item.getProp("g_sale_unit") and item.getProp("cost"):
        return this.__gcCommissionOrig()
    if not (this.rateA_txt.text or this.buyoutA_txt.text):
        return this.__gcCommissionOrig()
    n = item.getProp("size")
    if not n:
        n = 1
    percent = 5
    if this.curTime_btn == this.time24_btn:
        percent = 7
    if this.curTime_btn == this.time48_btn:
        percent = 9
    base = item.getProp("g_auction_base")
    if item.rootID == 3:
        fee = Math.ceil(base * n * percent / 100)
    else:
        fee = Math.ceil(base * (percent / 100) * n)
    this.info_txt.htmlText = "\\rКомиссия: " + String(fee) + " А"
    this.info_txt.setTextFormat(this.tf)

def __gcAskSale():
    operation = this.currDDOperation
    if not operation or _global.__moActive() or operation.fromSlot != this.bag_mc or operation.toSlot != this.visavisBag_mc:
        return this.__gcAskSaleOrig()
    group = operation.fromItemMc_arr
    if not group or len(group) == 0:
        group = [{"item":operation.fromItem}]
    quoted = False
    i = 0
    while i < len(group):
        item = group[i].item
        if not item:
            return this.__gcAskSaleOrig()
        if _global.__esNominal(item) or item.getProp("g_sale_unit"):
            quoted = True
        elif item.getProp("g_cost") > 0:
            # Retain the native protection for sales outside the quote flow.
            return this.__gcAskSaleOrig()
        i = i + 1
    if quoted:
        # Validation and the transfer queue still run; each G sale asks once
        # after its authoritative price quote arrives from the server.
        return this.tryToSendTransferToServer()
    return this.__gcAskSaleOrig()

def __gcSell(item, quantity):
    if (not item.getProp("g_sale_unit") and not _global.__esNominal(item)) or _global.__moActive():
        return this.__gcSellOrig(item, quantity)
    if this.__gcPending:
        this.applyTransfer(False)
        return
    n = quantity
    if not n:
        n = item.getProp("size")
    if not n:
        n = 1
    this.__gcPending = {"item": item, "n": n}
    message = new(lol.server.mess.CSM_SSUpdate, 2, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, item.id)), n)
    message.addProp("sale_stage", "@quote@")
    if this.XMC.Send(message):
        lol.server.XMLCCallStack.addCall("cmdAck", this, this.__gcQuote)
    else:
        this.__gcPending = None
        this.applyTransfer(False)

def __gcQuote(obj):
    pending = this.__gcPending
    if not pending:
        return
    if obj.param.res != 0 or lol.core.SceneShifter._ref.UIPanels.query.instance:
        this.__gcPending = None
        this.applyTransfer(False)
        return
    pending.token = obj.param.token
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if not pan or pan.trade != this:
        this.__gcPending = None
        this.applyTransfer(False)
        return
    dialog = lol.core.SceneShifter.openNewWindow("query").content
    this.__gcDialog = dialog
    price = obj.param.price
    currency = " афро"
    if obj.param.currency == 1:
        price = price / 100
        currency = " G"
    pending.edenAfro = obj.param.eden_sale == 1 and obj.param.currency == 0
    dialog.label = "Продать «" + pending.item.getProp("name") + "» за " + String(price) + currency + "? Количество: " + String(obj.param.count) + "."
    if not pending.edenAfro:
        dialog.label = dialog.label + " Введите ПРОДАТЬ для подтверждения."
        _global.__gcConfirmInput(dialog, 7)
    dialog.addEventListener("click", this, this.__gcAnswer)

def __gcAnswer(event):
    pending = this.__gcPending
    dialog = this.__gcDialog
    if not dialog or event.target != dialog:
        return
    dialog.removeEventListener("click", this, this.__gcAnswer)
    text = "ПРОДАТЬ"
    if not pending.edenAfro:
        text = dialog.__gcInput.text
    this.__gcDialog = None
    this.__gcPending = None
    lol.core.SceneShifter.closeWindow("query")
    if not pending:
        return
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if not event.success or text != "ПРОДАТЬ" or not pan or pan.trade != this:
        this.applyTransfer(False)
        return
    message = new(lol.server.mess.CSM_SSUpdate, 2, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, pending.item.id)), pending.n)
    message.addProp("sale_token", "@" + pending.token + "@")
    message.addProp("confirmation", "@ПРОДАТЬ@")
    if this.XMC.Send(message):
        lol.server.XMLCCallStack.addCall("cmdAck", this, this.transferAck)
    else:
        this.applyTransfer(False)


def __gcConfirmInput(dialog, length):
    # HTML whitespace is not reliable padding. Reserve real layout space
    # below the rendered text, then let the native frame tile itself again.
    contentHeight = Math.max(dialog.alert_txt._height, Math.ceil(dialog.alert_txt.textHeight) + 4)
    dialog.alert_txt.autoSize = False
    dialog.alert_txt._height = contentHeight + 44
    dialog.resize()
    y = dialog.alert_txt._y + contentHeight + 8
    dialog.createTextField("__gcInput", dialog.getNextHighestDepth(), dialog.alert_txt._x, y, dialog.alert_txt._width, 22)
    field = dialog.__gcInput
    field.type = "input"
    field.border = True
    field.borderColor = 7368298
    field.background = True
    field.backgroundColor = 2236962
    field.textColor = 13616814
    field.maxChars = length
    field.embedFonts = False
    format = new(TextFormat, "Tahoma", 12)
    field.setNewTextFormat(format)
    field.text = ""
    # Native query frames reserve a large empty footer. Keep the original
    # bottom artwork, but bring its buttons to 12px below the input.
    buttonsY = y + 22 + 12
    back = dialog.back_mc
    bottomY = back.bottom_mc._y + buttonsY - dialog.apply_btn._y
    bottomY = Math.max(bottomY, back.middle_mc._y + back.middle_mc._height)
    shift = bottomY - back.bottom_mc._y
    back.bottom_mc._y = bottomY
    dialog.apply_btn._y = dialog.apply_btn._y + shift
    dialog.cancel_btn._y = dialog.apply_btn._y
    i = 0
    while back["m" + String(i)]:
        tile = back["m" + String(i)]
        if tile._y >= bottomY:
            tile.removeMovieClip()
        elif tile._y + tile._height > bottomY:
            tile._height = bottomY - tile._y
        i = i + 1
    Selection.setFocus(field)

def __gcBuy(item, count):
    price = item.getProp("g_cost")
    points = item.getProp("bg_p_cost")
    if not price or price <= 0 or isNaN(price) or (points != None and not isNaN(points)):
        return this.__gcBuyOrig(item, count)
    if this.__gcBuyDialog or this.__gcBuyPending:
        return
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if this.__gcDead or not pan or pan.trade != this or lol.core.SceneShifter._ref.UIPanels.query.instance:
        this.applyTransfer(False)
        return
    if pan.trader.type_list[item.tradeID] != item.typeID or not item.getProp("name"):
        this.applyTransfer(False)
        return
    n = 1
    if item.rootID == 3:
        n = count
        if n == None:
            n = item.getProp("size")
    elif (item.rootID == 2 or (item.typeID >= 60140 and item.typeID <= 60144)) and count != None:
        n = count
    if not n or n <= 0 or isNaN(n) or n != Math.floor(n) or ((item.rootID == 2 or (item.typeID >= 60140 and item.typeID <= 60144)) and n > 10):
        this.applyTransfer(False)
        return
    total = _global.__gcBuyTotal(price, n, pan.trader.pmod, item.rootID, True)
    if not total or total <= 0 or isNaN(total):
        this.applyTransfer(False)
        return
    # Ammo.g_cost is already rounded to the native price of one cartridge.
    # Freeze the exact item, quantity and shown price, not the selection.
    this.__gcBuyPending = {"item":item, "type":item.typeID, "index":item.tradeID, "price":price, "npc":this.visavisID, "n":n, "pmod":pan.trader.pmod}
    dialog = lol.core.SceneShifter.openNewWindow("query").content
    this.__gcBuyDialog = dialog
    dialog.label = "Купить «" + item.getProp("name") + "» за " + String(total / 100) + " G? Количество: " + String(n) + ". Введите КУПИТЬ для подтверждения."
    _global.__gcConfirmInput(dialog, 6)
    dialog.addEventListener("click", this, this.__gcBuyAnswer)

def __gcBuyAnswer(event):
    dialog = this.__gcBuyDialog
    if not dialog or event.target != dialog:
        return
    pending = this.__gcBuyPending
    dialog.removeEventListener("click", this, this.__gcBuyAnswer)
    text = dialog.__gcInput.text
    this.__gcBuyDialog = None
    this.__gcBuyPending = None
    lol.core.SceneShifter.closeWindow("query")
    if not pending or this.__gcDead:
        return
    pan = lol.core.SceneShifter._ref.UIPanels.trade.instance.content
    if not event.success or text != "КУПИТЬ" or not pan or pan.trade != this or this.visavisID != pending.npc or pan.trader.pmod != pending.pmod:
        this.applyTransfer(False)
        return
    item = pending.item
    if item.typeID != pending.type or item.tradeID != pending.index or item.getProp("g_cost") != pending.price or pan.trader.type_list[pending.index] != pending.type:
        this.applyTransfer(False)
        return
    if pending.type >= 60140 and pending.type <= 60144:
        index = pending.index.toString(16)
        message = new(lol.server.mess.CSM_SSUpdate, lol.core.player.Trade.UPD_BUY_GOLD, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, index)), pending.n)
        message.addProp("confirmation", "@КУПИТЬ@")
        message.addProp("gift_type", pending.type)
        message.addProp("gift_total", _global.__gcBuyTotal(pending.price, pending.n, pending.pmod, item.rootID, True))
        if this.XMC.Send(message):
            lol.server.XMLCCallStack.addCall("cmdAck", this, this.transferAck)
        else:
            this.applyTransfer(False)
        return
    # Native purchase preserves money, weight and stock rules and the ACK queue.
    return this.__gcBuyOrig(item, pending.n)

def __gcSendTransfer():
    # The shop is a catalogue. A drop anywhere but the player's bag is
    # local cancellation, not a transfer between two inventory slots.
    op = this.currDDOperation
    if not op:
        return
    if op.fromSlot == this.visavisBag_mc and op.toSlot != this.bag_mc:
        this.currDDOperation = None
        op.failedOperation()
        return
    return this.__gcSendOrig()

def __gcRequestTransfer(transfer):
    if this.__gcBusy:
        return
    this.__gcBusy = True
    return this.__gcRequestOrig(transfer)

def __gcApplyTransfer(success):
    # A rejected buy never removed the stock item. Native rollback removes
    # and reinserts it at the *destination* index, changing catalogue order.
    head = this.transferStack[0]
    if not success and head and this.visavisBag and head["from"] == this.visavisBag:
        this.transferStack.shift()
        this.dispatchEvent({"type":lol.gpui.DDEvents.TRANSFER_ERROR})
    else:
        this.__gcApplyOrig(success)
    this.__gcBusy = False
    if not this.__gcDead and len(this.transferStack) > 0:
        this.requestTranfer(this.transferStack[0])

def __gcKill():
    this.__gcDead = True
    if this.__gcBuyDialog:
        this.__gcBuyDialog.removeEventListener("click", this, this.__gcBuyAnswer)
        lol.core.SceneShifter.closeWindow("query")
    this.__gcBuyDialog = None
    this.__gcBuyPending = None
    if this.__gcDialog:
        this.__gcDialog.removeEventListener("click", this, this.__gcAnswer)
        lol.core.SceneShifter.closeWindow("query")
    this.__gcDialog = None
    this.__gcPending = None
    return this.__gcKillOrig()

def __gcMoveError(event):
    # exchangeCancel calls directly, before enqueueing. A transfer event
    # instead belongs to the queue head, even during a new drag.
    if not event:
        operation = this.currDDOperation
        this.currDDOperation = None
    else:
        operation = this.ddOperation_arr.shift()
        if this.trade.__nyReason:
            alert = lol.core.SceneShifter.openNewWindow("alert")
            alert.content.label = this.trade.__nyReason
    if operation:
        operation.failedOperation()
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('core', 'player', 'Trader'), 'userInfo', '__esTraderInfoOrig', '__esTraderInfo'),
        (('gpui', 'TradeInterface'), 'init', '__gcTradeInitOrig', '__gcTradeInit'),
        (('core', 'objects', 'Item'), 'initialize', '__gcInitializeOrig', '__gcInitialize'),
        (('core', 'objects', 'Item'), 'getProp', '__gcGetPropOrig', '__gcGetProp'),
        (('gpui', 'Annotation'), 'addSell', '__gcAddSellOrig', '__gcAddSell'),
        (('gpui', 'Annotation'), 'addCost', '__gcAddCostOrig', '__gcAddCost'),
        (('gpui', 'ItemContainer'), 'showCost', '__gcShowCostOrig', '__gcShowCost'),
        (('gpui', 'TradeInterface'), 'askTradeItem', '__gcAskSaleOrig', '__gcAskSale'),
        (('gpui', 'TradeInterface'), 'checkSellItem', '__gcCheckSellOrig', '__gcCheckSell'),
        (('gpui', 'TradeInterface'), 'createExchangePan', '__gcExchangeOrig', '__gcExchange'),
        (('gpui', 'ExchangePan'), 'countMoney', '__gcCountMoneyOrig', '__gcCountMoney'),
        (('gpui', 'AuctionMyLotsInterface'), 'checkDragItem', '__gcAuctionCheckOrig', '__gcAuctionCheck'),
        (('gpui', 'AuctionMyLotsInterface'), 'checkComission', '__gcCommissionOrig', '__gcCommission'),
        (('core', 'player', 'Trade'), 'buy', '__gcBuyOrig', '__gcBuy'),
        (('core', 'player', 'Trade'), 'sell', '__gcSellOrig', '__gcSell'),
        (('core', 'player', 'Trade'), 'requestTranfer', '__gcRequestOrig', '__gcRequestTransfer'),
        (('core', 'player', 'Trade'), 'applyTransfer', '__gcApplyOrig', '__gcApplyTransfer'),
        (('core', 'player', 'Trade'), 'kill', '__gcKillOrig', '__gcKill'),
        (('gpui', 'TradeInterface'), 'sendTransferToServer', '__gcSendOrig', '__gcSendTransfer'),
        (('gpui', 'TradeInterface'), 'moveItemError', '__gcMoveErrorOrig', '__gcMoveError'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    # Quote and dialog callbacks are new prototype methods, installed via
    # the normal wrapper mechanism (their original methods are unused).
    for name in ('__gcQuote', '__gcAnswer', '__gcBuyAnswer'):
        params, body = bodies[name]
        wraps.append((('core', 'player', 'Trade'), name, name + 'Orig', params, body))
    return dict(globals=[(name, params, body) for name, params, body in functions
                         if name in ('__gcQuality', '__gcSaleQuality', '__gcSaleUnit', '__gcConfirmInput',
                                     '__esActive', '__esNominal', '__gcBuyTotal',
                                     '__gcBaseBuyPrice', '__gcRefreshBagPrices',
                                     '__gcRefreshTradeRates')], wraps=tuple(wraps))
