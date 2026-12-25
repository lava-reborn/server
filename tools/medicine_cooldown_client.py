"""A short medicine debuff rendered with the native FX shortcut and timer."""
from avm_codegen import Compiler

SOURCE = '''

def __bfMedItemInit(obj):
    # Keep HealItem's own healing API and reuse the native heap UI/weight.
    lol.core.objects.HealItem.prototype.__proto__ = lol.core.objects.Heapable.prototype
    this.max_count = obj.max_count or 1
    this.size = this.size or 1
    return this.__bfMedItemInitOrig(obj)

def __bfMedQuantity():
    op = this.currDDOperation
    if not op:
        return this.__bfMedQuantityOrig()
    item = op.fromItem
    if item.typeID == 60121 and op.fromSlot == this.visavisBag_mc and op.toSlot == this.bag_mc:
        op.heapNum = 1
        dialog = lol.core.SceneShifter.openNewWindow("query").content
        dialog.label = "Купить сертификат на специализацию за 30 G? Один раз на аккаунт. Передать нельзя."
        dialog.addEventListener("click", this, this.checkAnswer)
        return
    gift = item.typeID != None and item.typeID >= 60140 and item.typeID <= 60144
    if op.fromSlot == this.visavisBag_mc and op.toSlot == this.bag_mc and (item.rootID == lol.core.objects.Item.HEAL_ITEM or gift) and not op.heapNum:
        this.separateItem = item
        pan = this.createExchangePan(item, "Сколько штук купить?", this.trader.pmod, True, False)
        pan.maxValue = 10
        pan.addEventListener("exchange", this, this.exchangeAck)
        pan.addEventListener("close", this, this.exchangeCancel)
        return
    return this.__bfMedQuantityOrig()

def __bfTradeBought(obj):
    this.__bfTradeBoughtOrig(obj)
    # Native Trade.applyTransfer restocks every purchase before emitting buy.
    if obj.item.typeID == 60121:
        this.trade.removeItem(this.trade.visavisBag, obj.item)

def __bfMedBuy(item, count):
    points = item.getProp("bg_p_cost")
    if item.rootID != lol.core.objects.Item.HEAL_ITEM or (points != None and not isNaN(points)):
        return this.__bfMedBuyOrig(item, count)
    n = 1
    if count != None:
        n = count
    if n < 1 or n > 10 or n != Math.floor(n):
        return this.applyTransfer(False)
    code = lol.core.player.Trade.UPD_BUY
    if item.getProp("g_cost") > 0:
        code = lol.core.player.Trade.UPD_BUY_GOLD
    index = item.tradeID.toString(16)
    message = new(lol.server.mess.CSM_SSUpdate, code, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, index)), n)
    if this.XMC.Send(message):
        lol.server.XMLCCallStack.addCall("cmdAck", this, this.transferAck)

def __bfMedAmount(text):
    item = this.item
    if item and not this.__igBag and item.rootID == lol.core.objects.Item.HEAL_ITEM and (item.getProp("max_count") > 1 or item.getProp("size") > 1):
        # showAmount uses numChar bitmap glyphs, not a text field. Spaces
        # and Cyrillic letters have no frame and appear as extra zeroes.
        text = String(item.getProp("size") or 1)
    return this.__bfMedAmountOrig(text)
def __bfMedHover():
    _global.__bfMedHintIcon = this
    lol.gpui.HintManager.showHint(this.__bfBuffHint or _global.__bfMedDescription, 0, this._width)

def __bfMedOut():
    if _global.__bfMedHintIcon == this:
        _global.__bfMedHintIcon = None
        lol.gpui.HintManager.closeHint()

def __bfMedRemove(view):
    icon = view.__bfMedIcon
    if icon:
        if _global.__bfMedHintIcon == icon:
            _global.__bfMedHintIcon = None
            lol.gpui.HintManager.closeHint()
        icon.removeMovieClip()
        view.__bfMedIcon = None

def __bfMedDraw(icon):
    # Draw above the native shortcut chrome, not inside its placeholder.
    # The placeholder can contain its own mask/display object lifecycle.
    drawing = icon.createEmptyMovieClip("__bfBrokenCross", icon.getNextHighestDepth())
    drawing._x = 4
    drawing._y = 3
    drawing.lineStyle(1, 5196098, 100)
    drawing.beginFill(10691121, 100)
    points = [[8,1],[16,1],[16,8],[23,8],[23,16],[16,16],[16,23],[8,23],[8,16],[1,16],[1,8],[8,8],[8,1]]
    drawing.moveTo(8, 1)
    i = 1
    while i < len(points):
        drawing.lineTo(points[i][0], points[i][1])
        i = i + 1
    drawing.endFill()
    drawing.lineStyle(2, 1907480, 100)
    drawing.moveTo(2, 18)
    drawing.lineTo(10, 13)
    drawing.lineTo(8, 10)
    drawing.lineTo(15, 12)
    drawing.lineTo(22, 6)

def __bfMedFindView():
    shifter = lol.core.SceneShifter
    if shifter and shifter._ref and shifter._ref.currentScene:
        panel = shifter._ref.currentScene.effectsPan
        if panel:
            content = panel.content
            if content and content.core_mc:
                return content
            return None
    return _global.__bfMedView

def __bfBuffRemove(entry):
    icon = entry.icon
    if icon:
        _global.__bfMedOut.apply(icon, [])
        icon.removeMovieClip()
        entry.icon = None
    entry.view = None

def __bfBuffTick(view, row):
    entries = _global.__bfBuffEntries
    if not entries:
        return False
    i = 0
    while i < len(entries):
        entry = entries[i]
        left = entry.until - getTimer()
        if entry.view != view or not (left > 0):
            _global.__bfBuffRemove(entry)
        if not (left > 0):
            entries.splice(i, 1)
            continue
        if view:
            if not entry.icon:
                entry.view = view
                entry.icon = view.core_mc.attachMovie("FX_Shortcut", "__bfBuff" + String(entry.source), view.core_mc.getNextHighestDepth())
                entry.icon._visible = False
            icon = entry.icon
            if icon and icon.EstimateTime and icon._height > 0:
                if not icon.__bfBuffNamed:
                    name = lol.utils.StringCollector.getInstance().getString(1000000 + entry.source)
                    if name and name.string:
                        icon.__bfBuffHint = "Перезарядка: " + name.string
                        icon.__bfBuffNamed = True
                    else:
                        icon.__bfBuffHint = "Перезарядка эффекта"
                if not icon.__bfBuffReady:
                    icon.__bfBuffReady = True
                    icon.onRollOver = _global.__bfMedHover
                    icon.onRollOut = _global.__bfMedOut
                    icon.EffectIcon._visible = False
                    glass = icon.createEmptyMovieClip("__bfGlass", icon.getNextHighestDepth())
                    glass.lineStyle(2, 16766464, 100)
                    glass.beginFill(9325592, 100)
                    glass.moveTo(8, 5)
                    glass.lineTo(24, 5)
                    glass.lineTo(8, 23)
                    glass.lineTo(24, 23)
                    glass.lineTo(8, 5)
                    glass.endFill()
                    icon.EstimateTime.autoSize = False
                    icon.EstimateTime._x = 0
                    icon.EstimateTime._width = 32
                icon._x = 35
                icon._y = icon._height * (row + i)
                icon._visible = True
                seconds = Math.ceil(left / 1000)
                if icon.__bfSeconds != seconds:
                    icon.__bfSeconds = seconds
                    icon.EstimateTime.text = "00:0" + String(seconds)
        i = i + 1
    return len(entries) > 0

def __bfBuffNotify(params):
    source = params.source * 1
    if not (source > 0 and params.time_ms > 0):
        return
    entries = _global.__bfBuffEntries or []
    _global.__bfBuffEntries = entries
    i = 0
    while i < len(entries) and entries[i].source != source:
        i = i + 1
    if i == len(entries):
        entries.push({"source":source})
    entries[i].until = getTimer() + Math.min(2000, params.time_ms * 1)
    _global.__bfMedTick()

def __bfMedTick():
    view = _global.__bfMedFindView()
    old = _global.__bfMedView
    if old and old != view:
        _global.__bfMedRemove(old)
    _global.__bfMedView = view
    left = (_global.__bfMedUntil or 0) - getTimer()
    row = view.debuff_length or 0
    if left > 0:
        row = row + 1
    buffs = _global.__bfBuffTick(view, row)
    if not (left > 0):
        if view:
            _global.__bfMedRemove(view)
            _global.__bfFxLayout(view, 0, 0)
        if buffs:
            if not _global.__bfMedTimer:
                _global.__bfMedTimer = setInterval(_global.__bfMedTick, 100)
            return
        if _global.__bfMedTimer:
            clearInterval(_global.__bfMedTimer)
        _global.__bfMedTimer = None
        return
    # Stay alive only for the server's remaining cooldown, including a collapsed panel.
    # This also handles a canvas whose native constructor predates our hooks.
    if not _global.__bfMedTimer:
        _global.__bfMedTimer = setInterval(_global.__bfMedTick, 100)
    if not view:
        return
    icon = view.__bfMedIcon
    if not icon:
        icon = view.core_mc.attachMovie("FX_Shortcut", "__bfMedicineCooldown", view.core_mc.getNextHighestDepth())
        if not icon:
            return
        view.__bfMedIcon = icon
        icon._visible = False
    # Timeline children may not exist until the next Flash frame. Never scale
    # an empty clip or mark its initial caption as painted before it is ready.
    if not icon.EstimateTime or not (icon._height > 0):
        return
    if not icon.__bfMedReady:
        _global.__bfMedDraw(icon)
        if icon.EffectIcon:
            icon.EffectIcon._visible = False
        icon.EstimateTime.autoSize = False
        icon.EstimateTime._x = 0
        icon.EstimateTime._width = 32
        icon.onRollOver = _global.__bfMedHover
        icon.onRollOut = _global.__bfMedOut
        icon.__bfMedReady = True
    icon._x = 35
    icon._y = icon._height * (view.debuff_length or 0)
    icon._alpha = 100
    icon._visible = True
    _global.__bfFxLayout(view, 0, 0)
    seconds = Math.ceil(left / 1000)
    if icon.__bfSeconds != seconds:
        icon.__bfSeconds = seconds
        icon.EstimateTime.text = "00:0" + String(seconds)

def __bfNoticeClose():
    # A later hotkey or another panel may have replaced our notice.
    if this.content and this.content.__bfMedicineNotice:
        this.close()
    this.__bfNoticeTimer = None

def __bfNotice(message):
    shifter = lol.core.SceneShifter
    top = shifter._ref.currentScene.topWindow
    if not top or not message:
        return
    if top.__bfNoticeTimer:
        top.__bfNoticeTimer.Clear()
    alert = top.content
    if not alert or not alert.__bfMedicineNotice:
        alert = shifter.openNewAlert("topSimple")
        alert.__bfMedicineNotice = True
    alert.label = message
    top.__bfNoticeTimer = new(lol.utils.Timeout, top, _global.__bfNoticeClose, 2000)

def __bfMedNotify(cmd):
    this.__bfMedNotifyOrig(cmd)
    if cmd.messID == "medicineNotice":
        _global.__bfNotice(cmd.params.message)
    elif cmd.messID == "buffCooldown":
        _global.__bfBuffNotify(cmd.params)
    elif cmd.messID == "medCooldown":
        _global.__bfMedUntil = getTimer() + Math.min(6000, Math.max(0, cmd.params.time_ms * 1))
        _global.__bfMedDescription = cmd.params.description
        _global.__bfMedTick()

def __bfFxColumn(view, icons, name, delta):
    # The native FX mask is above the avatar. Keep only complete rows.
    step = 40
    i = 0
    while i < len(icons):
        step = Math.max(step, icons[i]._height or 0)
        i = i + 1
    rows = Math.max(1, Math.floor(view.__bfFxHeight / step))
    start = Math.max(0, Math.min(len(icons) - rows, (view[name] or 0) + delta))
    view[name] = start
    i = 0
    while i < len(icons):
        icon = icons[i]
        icon._y = (i - start) * step
        icon._visible = i >= start and i < start + rows
        i = i + 1
    return len(icons) > rows

def __bfFxLayout(view, dx, dy):
    if not view or not view.master.gamer.effects:
        return
    manager = view.master.gamer.effects
    positive = []
    negative = []
    i = 0
    while i < manager.getFXArrayLength():
        fx = manager.getEffect(i)
        if fx:
            if view.buff_MCs[fx.typeID]:
                positive.push(view.buff_MCs[fx.typeID])
            if view.debuff_MCs[fx.typeID]:
                negative.push(view.debuff_MCs[fx.typeID])
        i = i + 1
    if view.__bfMedIcon and view.__bfMedIcon.__bfMedReady:
        negative.push(view.__bfMedIcon)
    entries = _global.__bfBuffEntries
    i = 0
    while entries and i < len(entries):
        entry = entries[i]
        if entry.view == view and entry.icon.__bfBuffReady:
            negative.push(entry.icon)
        i = i + 1
    # Both the rows and the wheel use the mask bottom in canvas coordinates.
    mask = view._parent._parent.fxPanMask
    view.__bfFxHeight = (mask or view._parent.back_btn).getBounds(view).yMax
    view.__bfBuffOverflow = _global.__bfFxColumn(view, positive, "__bfBuffTop", dx)
    view.__bfDebuffOverflow = _global.__bfFxColumn(view, negative, "__bfDebuffTop", dy)

def __bfFxWheel(delta):
    view = this.view
    if not delta or not view or view._xmouse < 0 or view._xmouse >= 79:
        return
    if view._ymouse < 0 or not view.__bfFxHeight or view._ymouse >= view.__bfFxHeight:
        return
    # Flash sends wheel deltas of varying magnitude. One event moves one row.
    direction = 1
    if delta > 0:
        direction = 0 - 1
    if view.__bfDebuffOverflow and (view._xmouse >= 35 or not view.__bfBuffOverflow):
        _global.__bfFxLayout(view, 0, direction)
    elif view.__bfBuffOverflow:
        _global.__bfFxLayout(view, direction, 0)

def __bfFxUnlisten(view):
    if view.__bfWheel:
        Mouse.removeListener(view.__bfWheel)
        view.__bfWheel.view = None
        view.__bfWheel = None

def __bfShowFX(opened):
    # showFX can replace fxCanvas at the same depth and path. Bind only
    # after attachMovie returns and the native panel positions its content.
    _global.__bfFxUnlisten(this.content)
    this.__bfShowFXOrig(opened)
    view = this.content
    if opened and view:
        view.__bfWheel = {"view":view, "onMouseWheel":_global.__bfFxWheel}
        Mouse.addListener(view.__bfWheel)
        _global.__bfFxLayout(view, 0, 0)

def __bfFxSingle(obj):
    this.__bfFxSingleOrig(obj)
    _global.__bfFxLayout(this, 0, 0)

def __bfMedInit():
    this.__bfMedInitOrig()
    _global.__bfFxLayout(this, 0, 0)
    _global.__bfMedView = this
    this.onUnload = _global.__bfMedDetach
    _global.__bfMedTick()

def __bfMedEffects(obj):
    this.__bfMedEffectsOrig(obj)
    if _global.__bfMedView == this:
        _global.__bfMedTick()
    else:
        _global.__bfFxLayout(this, 0, 0)

def __bfMedDetach():
    _global.__bfFxUnlisten(this)
    _global.__bfMedRemove(this)
    if _global.__bfMedView == this:
        _global.__bfMedView = None
        if not _global.__bfBuffTick(None, 0) and not ((_global.__bfMedUntil or 0) > getTimer()):
            if _global.__bfMedTimer:
                clearInterval(_global.__bfMedTimer)
            _global.__bfMedTimer = None

def __bfMedKill():
    _global.__bfMedDetach.apply(this, [])
    this.__bfMedKillOrig()
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name:(params,body) for name,params,body in functions}
    wraps=[]
    for path,method,keep,helper in (
        (('core','objects','HealItem'),'initialize','__bfMedItemInitOrig','__bfMedItemInit'),
        (('gpui','TradeInterface'),'tryToSendTransferToServer','__bfMedQuantityOrig','__bfMedQuantity'),
        (('gpui','TradeInterface'),'buy','__bfTradeBoughtOrig','__bfTradeBought'),
        (('core','player','Trade'),'buy','__bfMedBuyOrig','__bfMedBuy'),
        (('gpui','ItemContainer'),'showAmount','__bfMedAmountOrig','__bfMedAmount'),
        (('server','XMLConnection'),'sendNotification','__bfMedNotifyOrig','__bfMedNotify'),
        (('gpui','EffectsPan'),'showFX','__bfShowFXOrig','__bfShowFX'),
        (('core','effects','DisplayFX'),'init','__bfMedInitOrig','__bfMedInit'),
        (('core','effects','DisplayFX'),'effectsUpdate','__bfMedEffectsOrig','__bfMedEffects'),
        (('core','effects','DisplayFX'),'oneEffectUpdate','__bfFxSingleOrig','__bfFxSingle'),
        (('core','effects','DisplayFX'),'kill','__bfMedKillOrig','__bfMedKill'),
    ):
        params,body=bodies[helper]
        wraps.append((path,method,keep,params,body))
    return dict(globals=functions,wraps=tuple(wraps))
