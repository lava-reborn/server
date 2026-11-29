"""Native settings tab and character-owned server blacklist; no chat commands."""
from avm_codegen import Compiler


SOURCE = '''
def __blText(host, name, text, x, y, width, height, align):
    host.createTextField(name, host.getNextHighestDepth(), x, y, width, height)
    field = host[name]
    field.selectable = False
    field.embedFonts = False
    field.textColor = 2236962
    format = new(TextFormat, "Tahoma", 12)
    format.align = align
    field.setNewTextFormat(format)
    field.text = text
    return field

def __blButton(host, name, label, x, y, width, owner, method):
    button = host.attachMovie("__blButton", name, host.getNextHighestDepth())
    button._width = width
    button._height = 21
    button._x = x
    button._y = y
    # A sibling caption keeps the native button's skin scaling off the text.
    field = _global.__blText(host, name + "Label", label, x, y + 1, width, 19, "center")
    field.textColor = 13616814
    button.addEventListener("release", owner, method)
    return button

def __blInit():
    this.__blInitOrig()
    Object.registerClass("__blBookmark", lol.gpui.controls.ToggleButton)
    Object.registerClass("__blBookmarkHit", lol.gpui.controls.GPUIButton)
    Object.registerClass("__blButton", lol.gpui.controls.GPUIButton)
    ratio = 88 / 100
    start = this.bookmark0_mc._x
    # Native visual order is 0, 2, 1; the sound tab is not the last tab.
    end = start
    i = 0
    while i < 3:
        mc = this["bookmark" + String(i) + "_mc"]
        end = Math.max(end, mc._x + mc._width)
        i = i + 1
    i = 0
    while i < 3:
        mc = this["bookmark" + String(i) + "_mc"]
        hit = this["bookmark" + String(i) + "_btn"]
        mc._x = start + (mc._x - start) * ratio
        hit._x = start + (hit._x - start) * ratio
        mc._xscale = mc._xscale * ratio
        hit._xscale = hit._xscale * ratio
        i = i + 1
    x = start + (end - start) * ratio
    # Like the three native tabs, place the skin behind the panel background
    # and keep its shallow, separate clickable header above the background.
    tab = this.attachMovie("__blBookmark", "bookmark3_mc", this.bg.getDepth() - 1)
    tab._width = end - x
    tab._height = this.bookmark1_mc._height
    tab._x = x
    tab._y = this.bookmark1_mc._y
    tab.toggled = False
    hit = this.attachMovie("__blBookmarkHit", "bookmark3_btn", this.getNextHighestDepth())
    hit._width = end - x
    hit._height = this.bookmark1_btn._height
    hit._x = x
    hit._y = this.bookmark1_btn._y
    hit.data = 3
    hit.addEventListener("release", this, this.selectBookMark)
    this.initPage3 = "__blPage"
    # Reuse the shipped label control and its embedded font, without scaling text.
    this.__blTabTitle = this.attachMovie("gpuiLabel", "__blTitle", this.getNextHighestDepth())
    this.__blTabTitle.label = "ЧС"
    this.__blTabTitle.textColor = 13616814
    this.__blTabTitle._x = x + (end - x - this.__blTabTitle._width) / 2
    this.__blTabTitle._y = tab._y + 3
    this.__blRequest = 0
    this.__blRows = []
    this.__blStatus = ""
    this.__blXMC = lol.server.XMLConnection.getInstance()
    this.__blXMC.addEventListener("bl", this, this.__blReply)
    filters = lol.server.filters.FilterManager.getInstance()
    filters.defaultFilter.setFlag("bl", True)
    filters.locFilter.setFlag("bl", True)
    filters.gmapFilter.setFlag("bl", True)
    filters.cwFilter.setFlag("bl", True)
    filters.deadFilter.setFlag("bl", True)

def __blPage():
    this.difCont = None
    this.soundCont = None
    this.scrollPan.fillContent()
    this.cont = this.scrollPan.content
    this.__blPageActive = True
    this.default_btn.enabled = False
    this.__blDraw()
    this.__blSend("list", "", 0, 0)

def __blSelect(obj):
    if obj.target.data != 3:
        this.__blPageActive = False
        this.default_btn.enabled = True
    this.__blSelectOrig(obj)

def __blDraw():
    if not this.__blPageActive:
        return
    this.scrollPan.fillContent()
    this.cont = this.scrollPan.content
    host = this.cont
    _global.__blText(host, "title", "Чёрный список", 72, 1, 255, 22, "center")
    this.__blAddButton = _global.__blButton(host, "add", "Добавить", 3, 0, 65, this, this.__blAdd)
    this.__blRemoveButton = _global.__blButton(host, "remove", "Убрать", 343, 0, 65, this, this.__blRemove)
    _global.__blText(host, "nickHeader", "Никнейм", 8, 32, 242, 21, "left")
    _global.__blText(host, "publicHeader", "Общие чаты", 251, 32, 101, 21, "center")
    _global.__blText(host, "privateHeader", "ЛС", 360, 32, 41, 21, "center")
    host.lineStyle(1, 5328970, 100)
    host.moveTo(4, 54)
    host.lineTo(407, 54)
    i = 0
    while i < len(this.__blRows):
        row = this.__blRows[i]
        y = 59 + i * 28
        field = _global.__blText(host, "nick" + String(i), row.nick, 8, y, 240, 25, "left")
        row.publicBox = host.attachMovie("checkBox0", "public" + String(i), host.getNextHighestDepth())
        row.privateBox = host.attachMovie("checkBox0", "private" + String(i), host.getNextHighestDepth())
        row.publicBox._x = 294
        row.privateBox._x = 374
        row.publicBox._y = y + 4
        row.privateBox._y = y + 4
        row.publicBox.toggled = row.public == 1
        row.privateBox.toggled = row.private == 1
        row.publicBox.__blRow = row
        row.privateBox.__blRow = row
        row.publicBox.addEventListener("release", this, this.__blToggle)
        row.privateBox.addEventListener("release", this, this.__blToggle)
        host.moveTo(4, y + 26)
        host.lineTo(407, y + 26)
        i = i + 1
    if len(this.__blRows) == 0:
        _global.__blText(host, "empty", "Чёрный список пуст", 8, 62, 390, 24, "left")
    status = this.__blStatus
    if this.__blPending:
        status = "Загрузка…"
    _global.__blText(host, "status", status, 8, 97 + i * 28, 392, 40, "left")
    this.scrollPan.setPosition(0, 0)
    this.scrollPan.chekSize()
    this.__blBusy(this.__blPending)

def __blBusy(value):
    if not this.__blPageActive:
        return
    this.__blAddButton.enabled = not value
    this.__blRemoveButton.enabled = not value
    i = 0
    while i < len(this.__blRows):
        row = this.__blRows[i]
        row.publicBox.enabled = not value
        row.privateBox.enabled = not value
        i = i + 1

def __blSend(op, nick, publicFlag, privateFlag):
    if this.__blPending:
        return
    this.__blRequest = this.__blRequest + 1
    message = new(lol.server.mess.CSMessage)
    message.name = "bl"
    message.addProp("req", this.__blRequest)
    message.addProp("op", new(lol.data.GDString, op))
    message.addProp("nick", new(lol.data.GDString, nick))
    message.addProp("public", publicFlag)
    message.addProp("private", privateFlag)
    this.__blPending = this.__blXMC.Send(message)
    this.__blBusy(this.__blPending)

def __blReply(obj):
    p = obj.param
    if p.req != this.__blRequest or not this.__blPending:
        return
    if p.phase == 0:
        this.__blIncoming = []
        this.__blStatus = p.text
    elif p.phase == 1 and this.__blIncoming != None and len(this.__blIncoming) < 200:
        this.__blIncoming.push({"nick":p.nick, "public":p.public, "private":p.private})
    elif p.phase == 2:
        this.__blRows = this.__blIncoming
        this.__blPending = False
        this.__blDraw()

def __blAdd(obj):
    this.__blPrompt("add", "Добавить персонажа в чёрный список")

def __blRemove(obj):
    this.__blPrompt("remove", "Убрать персонажа из чёрного списка")

def __blPrompt(op, title):
    if this.__blPending or lol.core.SceneShifter._ref.UIPanels.query.instance:
        return
    dialog = lol.core.SceneShifter.openNewWindow("query").content
    dialog.label = title + "<br>Введите никнейм:"
    _global.__gcConfirmInput(dialog, 32)
    dialog.__blOwner = this
    dialog.__blOperation = op
    this.__blDialog = dialog
    dialog.addEventListener("click", this, this.__blPromptDone)

def __blPromptDone(obj):
    dialog = obj.target
    nick = dialog.__gcInput.text
    operation = dialog.__blOperation
    dialog.removeEventListener("click", this, this.__blPromptDone)
    this.__blDialog = None
    lol.core.SceneShifter.closeWindow("query")
    if obj.success and not this.__blDead:
        this.__blSend(operation, nick, 1, 1)

def __blToggle(obj):
    row = obj.target.__blRow
    publicFlag = 0
    privateFlag = 0
    if row.publicBox.toggled:
        publicFlag = 1
    if row.privateBox.toggled:
        privateFlag = 1
    this.__blSend("set", row.nick, publicFlag, privateFlag)

def __blKill():
    this.__blDead = True
    this.__blXMC.removeEventListener("bl", this, this.__blReply)
    this.bookmark3_btn.removeEventListener("release", this, this.selectBookMark)
    if this.__blDialog:
        this.__blDialog.removeEventListener("click", this, this.__blPromptDone)
        lol.core.SceneShifter.closeWindow("query")
    return this.__blKillOrig()

def __blDelivery(obj):
    if obj.param.blocked == 1:
        peer = this.sendWithName
        message = this.sendMessUnescape
        if obj.data and obj.data.to:
            peer = obj.data.to
            message = obj.data.mess
        fragment = this.findTerminators(message)
        if fragment.index == None or fragment.index == 0:
            # The native "server" row always prints its fixed offline error.
            # Its event/system renderer accepts a literal notice in this same private tab.
            this.newMessage(0 - 1, "events", peer, "<b>Сервер:</b> Персонаж ограничил список людей, которые могут ему писать.")
        this.dispatchEvent({"type":"deliver"})
        return
    return this.__blDeliveryOrig(obj)
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('gpui', 'SettingsInterface'), 'init', '__blInitOrig', '__blInit'),
        (('gpui', 'SettingsInterface'), 'selectBookMark', '__blSelectOrig', '__blSelect'),
        (('gpui', 'SettingsInterface'), 'kill', '__blKillOrig', '__blKill'),
        (('core', 'Chat'), 'delivery', '__blDeliveryOrig', '__blDelivery')):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    # Page/event methods belong to SettingsInterface; wrappers are installed last.
    methods = [(name, params, body) for name, params, body in functions
               if name in ('__blPage', '__blDraw', '__blBusy', '__blSend', '__blReply', '__blAdd',
                           '__blRemove', '__blPrompt', '__blPromptDone', '__blToggle')]
    globals_ = [(name, params, body) for name, params, body in functions
                if name in ('__blText', '__blButton')]
    return dict(globals=globals_, methods=methods, wraps=tuple(wraps))


def artwork(tags):
    """Borrow blank settings tab/button skins without altering original symbols."""
    import struct
    import widescreen as w

    def exports(payload):
        at = 2
        for _ in range(struct.unpack_from('<H', payload)[0]):
            ident = struct.unpack_from('<H', payload, at)[0]
            at += 2
            end = payload.index(b'\0', at)
            yield payload[at:end].decode(), ident
            at = end + 1

    owned = {'__blBookmark', '__blBookmarkHit', '__blButton'}
    old = {ident for code, payload, _ in tags if code == 56
           for name, ident in exports(payload) if name in owned}
    clean = []
    for code, payload, long_header in tags:
        if code == 39 and struct.unpack_from('<H', payload)[0] in old:
            continue
        if code == 56:
            rows = [(name, ident) for name, ident in exports(payload) if name not in owned]
            if not rows:
                continue
            payload = struct.pack('<H', len(rows)) + b''.join(
                struct.pack('<H', ident) + name.encode() + b'\0' for name, ident in rows)
        clean.append((code, payload, long_header))
    links = {name: ident for code, payload, _ in clean if code == 56
             for name, ident in exports(payload)}
    definitions = {2, 6, 7, 10, 11, 14, 20, 21, 22, 32, 33, 34, 35, 36,
                   37, 39, 46, 48, 60, 75, 83, 84, 87, 90, 91}
    used = set()

    def collect(records):
        for code, payload, _ in records:
            if code in definitions:
                used.add(struct.unpack_from('<H', payload)[0])
            if code == 39:
                collect(w.split_tags(b'\x08\0\0\0\0\0' + payload[4:]))

    collect(clean)
    added, mapping = [], []
    for source_name, name in (('bookmark_btn', '__blBookmark'),
                              ('settingsBookMark_btn', '__blBookmarkHit'),
                              ('settingBg_btn', '__blButton')):
        source = next(p for c, p, _ in clean if c == 39
                      and struct.unpack_from('<H', p)[0] == links[source_name])
        ident = next(i for i in range(1, 65536) if i not in used)
        used.add(ident)
        children = w.split_tags(b'\x08\0\0\0\0\0' + source[4:])
        if name == '__blBookmark':
            # The original hotkey tab has its baked caption at depth six.
            children = [t for t in children if not (t[0] == 26
                        and struct.unpack_from('<H', t[1], 1)[0] == 6)]
        payload = struct.pack('<H', ident) + source[2:4] + w.join_tags(b'', children)
        added.append((39, payload, True))
        mapping.append((name, ident))
    added.append((56, struct.pack('<H', len(mapping)) + b''.join(
        struct.pack('<H', ident) + name.encode() + b'\0' for name, ident in mapping), False))
    at = next(i for i, t in enumerate(clean) if t[0] == 1)
    clean[at:at] = added
    return clean
