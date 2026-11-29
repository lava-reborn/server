"""Native settings tab and character-owned server blacklist; no chat commands."""
from avm_codegen import Compiler


SOURCE = '''
def __blText(host, name, text, x, y, width, height, align):
    host.createTextField(name, host.getNextHighestDepth(), x, y, width, height)
    field = host[name]
    field.selectable = False
    field.embedFonts = True
    # Match the game's embedded-font labels, including small text hinting.
    field.antiAliasType = "advanced"
    field.gridFitType = "subpixel"
    if align == "left":
        field.gridFitType = "pixel"
    field.textColor = 2236962
    format = new(TextFormat, "Arial", 12)
    format.align = align
    field.setNewTextFormat(format)
    field.text = text
    return field

def __blWideSkin(owner, sourceName, name, depth):
    # Copy the original pixels; insert one native texture strip in the centre.
    # Neither captions nor tabs are part of these two background-only symbols.
    source = owner.attachMovie(sourceName, "__blSkinSource", owner.getNextHighestDepth())
    native = new(flash.display.BitmapData, 496, 483, True, 0)
    native.draw(source)
    source.removeMovieClip()
    wide = new(flash.display.BitmapData, 544, 483, True, 0)
    wide.copyPixels(native, new(flash.geom.Rectangle, 0, 0, 248, 483), new(flash.geom.Point, 0, 0))
    wide.copyPixels(native, new(flash.geom.Rectangle, 200, 0, 48, 483), new(flash.geom.Point, 248, 0))
    wide.copyPixels(native, new(flash.geom.Rectangle, 248, 0, 248, 483), new(flash.geom.Point, 296, 0))
    native.dispose()
    layer = owner.createEmptyMovieClip(name, depth)
    layer.attachBitmap(wide, 0, "auto", False)
    return wide

def __blButton(host, name, x, y, owner, method):
    symbol = "__blAddButton"
    if name == "remove":
        symbol = "__blRemoveButton"
    button = host.attachMovie(symbol, name, host.getNextHighestDepth())
    button._x = x
    button._y = y
    button.addEventListener("release", owner, method)
    return button

def __blInit():
    this.__blInitOrig()
    Object.registerClass("__blBookmark", lol.gpui.controls.ToggleButton)
    Object.registerClass("__blBookmarkHit", lol.gpui.controls.GPUIButton)
    Object.registerClass("__blAddButton", lol.gpui.controls.GPUIButton)
    Object.registerClass("__blRemoveButton", lol.gpui.controls.GPUIButton)
    # Extend the native window, not its controls. Keep the original tab pixels,
    # coordinates and separate foreground/background layering unchanged.
    this.__blBackPixels = _global.__blWideSkin(this, "__blBackSkinSource", "__blWindowBack", this.bookmark0_mc.getDepth() - 1)
    this.__blFrontPixels = _global.__blWideSkin(this, "__blFrontSkinSource", "__blWindowFront", this.bg.getDepth() + 1)
    this.bg._alpha = 0
    this.bg._width = Math.round(this.bg._width) + 48
    this.default_btn._x = this.default_btn._x + 24
    this.close_btn._x = this.close_btn._x + 24
    this.scrollPan.setSize(467, 367)
    window = this._parent._parent
    window.closeBtn_mc._x = Math.round(this._x + this.bg._x + this.bg._width - window.closeBtn_mc._width)
    window.resize()
    x = Math.round(this.bookmark1_btn._x + this.bookmark1_btn._width) + 1
    tab = this.attachMovie("__blBookmark", "bookmark3_mc", this.bg.getDepth() - 1)
    tab._x = x
    tab._y = this.bookmark1_mc._y
    tab.toggled = False
    hit = this.attachMovie("__blBookmarkHit", "bookmark3_btn", this.getNextHighestDepth())
    hit._width = 56
    hit._x = x
    hit._y = this.bookmark1_btn._y
    hit.data = 3
    hit.addEventListener("release", this, this.selectBookMark)
    this.initPage3 = "__blPage"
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
    _global.__blText(host, "title", "Чёрный список", 78, 1, 305, 22, "center")
    this.__blAddButton = _global.__blButton(host, "add", 3, 0, this, this.__blAdd)
    this.__blRemoveButton = _global.__blButton(host, "remove", 391, 0, this, this.__blRemove)
    _global.__blText(host, "nickHeader", "Никнейм", 8, 32, 242, 21, "left")
    _global.__blText(host, "publicHeader", "Общие чаты", 299, 32, 101, 21, "center")
    _global.__blText(host, "privateHeader", "ЛС", 408, 32, 41, 21, "center")
    host.lineStyle(1, 5328970, 100)
    host.moveTo(4, 54)
    host.lineTo(455, 54)
    i = 0
    while i < len(this.__blRows):
        row = this.__blRows[i]
        y = 59 + i * 28
        field = _global.__blText(host, "nick" + String(i), row.nick, 8, y, 240, 25, "left")
        row.publicBox = host.attachMovie("checkBox", "public" + String(i), host.getNextHighestDepth())
        row.privateBox = host.attachMovie("checkBox", "private" + String(i), host.getNextHighestDepth())
        row.publicBox._x = 342
        row.privateBox._x = 421
        row.publicBox._y = y + 4
        row.privateBox._y = y + 4
        row.publicBox.toggled = row.public == 1
        row.privateBox.toggled = row.private == 1
        row.publicBox.__blRow = row
        row.privateBox.__blRow = row
        row.publicBox.addEventListener("release", this, this.__blToggle)
        row.privateBox.addEventListener("release", this, this.__blToggle)
        host.moveTo(4, y + 26)
        host.lineTo(455, y + 26)
        i = i + 1
    if len(this.__blRows) == 0:
        _global.__blText(host, "empty", "Чёрный список пуст", 8, 62, 390, 24, "left")
    status = this.__blStatus
    if this.__blPending:
        status = "Загрузка…"
    _global.__blText(host, "status", status, 8, 97 + i * 28, 440, 40, "left")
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
    this.__blWindowBack.removeMovieClip()
    this.__blWindowFront.removeMovieClip()
    if this.__blBackPixels:
        this.__blBackPixels.dispose()
        this.__blBackPixels = None
    if this.__blFrontPixels:
        this.__blFrontPixels.dispose()
        this.__blFrontPixels = None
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
            notice = "Персонаж ограничил список людей, которые могут ему писать."
            if obj.param.own == 1:
                notice = "Вы ограничили личные сообщения персонажу, которому хотите написать."
            this.newMessage(0 - 1, "events", peer, "<b>Сервер:</b> " + notice)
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
                if name in ('__blText', '__blButton', '__blWideSkin')]
    return dict(globals=globals_, methods=methods, wraps=tuple(wraps))


def artwork(tags):
    """Reuse native tab pixels and the unchanged 67x20 settings-close button.

    The three original tabs are never resized or rewritten. Our short fourth
    tab assembles the shipped end caps and centre strip at one pixel per pixel;
    only the invisible hit target is resized. Captions use shipped Arial glyphs.
    """
    import struct
    import zlib
    import widescreen as w
    from swfgen import BitWriter, rect, sbits

    def exports(payload):
        at = 2
        for _ in range(struct.unpack_from('<H', payload)[0]):
            ident = struct.unpack_from('<H', payload, at)[0]
            at += 2
            end = payload.index(b'\0', at)
            yield payload[at:end].decode(), ident
            at = end + 1

    # Retain an unmodified template so rebuilds can restore, then reapply,
    # the background-only patch without accumulating window changes.
    original_links = {name: ident for code, payload, _ in tags if code == 56
                      for name, ident in exports(payload)}
    # Container fixtures and non-settings SWFs have no settings artwork to patch.
    # A real settings symbol is still checked strictly below.
    if 'settingsInterface' not in original_links:
        return tags
    original_id = original_links.get('__blSettingsOriginal')
    settings_id = original_links['settingsInterface']
    if original_id is not None:
        original = next(p for c, p, _ in tags if c == 39
                        and struct.unpack_from('<H', p)[0] == original_id)
        tags = [(c, struct.pack('<H', settings_id) + original[2:], h)
                if c == 39 and struct.unpack_from('<H', p)[0] == settings_id else (c,p,h)
                for c,p,h in tags]
    owned = {'__blSettingsOriginal', '__blBackSkinSource', '__blFrontSkinSource',
             '__blBookmark', '__blBookmarkHit', '__blButton', '__blAddButton',
             '__blRemoveButton', '__blTabMask', '__blTabChrome', '__blTabBody',
             '__blTabCaption', '__blButtonUp', '__blClearCaption',
             '__blAddCaption', '__blRemoveCaption'}
    definitions = {2, 6, 7, 10, 11, 14, 20, 21, 22, 32, 33, 34, 35, 36,
                   37, 39, 46, 48, 60, 75, 83, 84, 87, 90, 91}
    old = {ident for code, payload, _ in tags if code == 56
           for name, ident in exports(payload) if name in owned}
    clean = []
    for code, payload, long_header in tags:
        if (code in definitions or code == 74) and struct.unpack_from('<H', payload)[0] in old:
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
    sprites = {struct.unpack_from('<H', payload)[0]: payload
               for code, payload, _ in clean if code == 39}
    shapes = {struct.unpack_from('<H', payload)[0]: (code, payload)
              for code, payload, _ in clean if code in (2, 22, 32, 83)}
    used = set()

    def collect(records):
        for code, payload, _ in records:
            if code in definitions:
                used.add(struct.unpack_from('<H', payload)[0])
            if code == 39:
                collect(w.split_tags(b'\x08\0\0\0\0\0' + payload[4:]))

    collect(clean)
    ids = {}
    for name in sorted(owned - {'__blButton'}):
        ident = next(i for i in range(1, 65536) if i not in used)
        used.add(ident)
        ids[name] = ident
    added = []
    original = sprites[settings_id]
    settings_children = w.split_tags(b'\x08\0\0\0\0\0' + original[4:])
    added.append((39, struct.pack('<H', ids['__blSettingsOriginal']) + original[2:], True))
    # Exact native layering: back below tabs, front above their underlays but
    # below click targets. The invisible drag area remains the original bg clip.
    def depth(record):
        return struct.unpack_from('<H', record[1], 1)[0] if record[0] == 26 else None

    for name, depths in (('__blBackSkinSource', {26}),
                          ('__blFrontSkinSource', {60,85,86,92})):
        children = [t for t in settings_children if depth(t) in depths]
        if len(children) != len(depths):
            raise ValueError('Unexpected native settings-window layers')
        children += [(1, b'', False), (0, b'', False)]
        added.append((39, struct.pack('<HH', ids[name], 1) + w.join_tags(b'', children), True))
    children = [t for t in settings_children if depth(t) not in {26,85,86,92}]
    patched = original[:4] + w.join_tags(b'', children)
    clean = [(c, patched, h) if c == 39 and struct.unpack_from('<H',p)[0] == settings_id
             else (c,p,h) for c,p,h in clean]

    def matrix(a=20, d=20, x=0, y=0):
        bw = BitWriter()
        bw.u(1, 1)
        n = sbits(a * 65536, d * 65536)
        bw.u(5, n)
        bw.s(n, a * 65536)
        bw.s(n, d * 65536)
        bw.u(1, 0)
        n = sbits(x, y)
        bw.u(5, n)
        bw.s(n, x)
        bw.s(n, y)
        return bw.bytes()

    def rectangles(name, bounds, fills, regions):
        """Compose native bitmap strips without scaling their visible pixels."""
        payload = struct.pack('<H', ids[name]) + rect(*bounds)
        payload += bytes((len(fills),)) + b''.join(fills) + b'\0'
        bits = max(1, len(fills).bit_length())
        bw = BitWriter()
        bw.u(4, bits)
        bw.u(4, 0)
        for style, x0, y0, x1, y1 in regions:
            bw.u(1, 0)
            bw.u(5, 5)  # MoveTo and FillStyle1.
            n = sbits(x0, y0)
            bw.u(5, n)
            bw.s(n, x0)
            bw.s(n, y0)
            bw.u(bits, style)
            for dx, dy in ((x1-x0, 0), (0, y1-y0), (x0-x1, 0), (0, y0-y1)):
                value = dx or dy
                n = max(2, sbits(value))
                bw.u(1, 1)
                bw.u(1, 1)
                bw.u(4, n-2)
                bw.u(1, 0)
                bw.u(1, 1 if dy else 0)
                bw.s(n, value)
        bw.u(1, 0)
        bw.u(5, 0)
        added.append((22, payload + bw.bytes(), True))

    def bitmap(ident, **transform):
        return b'\x43' + struct.pack('<H', ident) + matrix(**transform)

    # These are the source tab's exact left-cap, centre and underlay bitmaps.
    # Guard the source artwork so a different asset pack cannot silently mismatch.
    tab_source = sprites[links['bookmark_btn']]
    tab_children = w.split_tags(b'\x08\0\0\0\0\0' + tab_source[4:])
    tab_skin = next(p for c, p, _ in tab_children if c == 26
                    and struct.unpack_from('<H', p, 1)[0] == 6)
    skin_id = struct.unpack_from('<H', tab_skin, 3)[0]
    skin = shapes[skin_id][1]
    for native in (671, 672, 673):
        if skin.count(b'\x43' + struct.pack('<H', native)) == 0:
            raise ValueError('Unexpected native settings-tab artwork')
    width = 56
    rectangles('__blTabMask', (0, width*20, -80, 500), [b'\0\0\0\0'],
               [(1, 0, -80, width*20, 500)])
    rectangles('__blTabChrome', (0, width*20, 0, 500),
               [bitmap(673), bitmap(672, x=280), bitmap(673, a=-20, x=width*20)],
               [(1, 0, 0, 300, 500), (2, 280, 0, (width-14)*20, 500),
                (3, (width-15)*20, 0, width*20, 500)])
    rectangles('__blTabBody', (0, width*20, 240, 720), [bitmap(22, y=240)],
               [(1, 0, 240, width*20, 720)])

    font = next(struct.unpack_from('<H', p)[0] for c, p, _ in clean
                if c == 75 and not p[2] & 1
                and p[5:5+p[4]].rstrip(b'\0') == b'Arial')

    def caption(name, text, width):
        payload = (struct.pack('<H', ids[name]) + rect(0, width*20, 0, 360)
                   + b'\x8d\x31' + struct.pack('<HH', font, 220)
                   + bytes((170, 166, 138, 255, 2))
                   + struct.pack('<HHHh', 0, 0, 0, 0) + b'\0'
                   + text.encode('utf-8') + b'\0')
        added.append((37, payload, True))
        # The shipped label (1256) uses advanced text with zero thickness and
        # sharpness. Use the game's centred-text subpixel grid for captions.
        added.append((74, struct.pack('<HBffB', ids[name], 0x50, 0, 0, 0), False))

    def place_text(name, y):
        return (26, b'\x06' + struct.pack('<HH', 11, ids[name])
                + matrix(a=1, d=1, y=y*20), True)

    # Compensate the native textfield bearing without moving its bounds.
    caption('__blTabCaption', 'ЧС', width - 4)
    replacements = {1: '__blTabMask', 6: '__blTabChrome', 9: '__blTabBody'}
    children = []
    for code, payload, long_header in tab_children:
        if code == 26 and payload[0] & 2:
            name = replacements.get(struct.unpack_from('<H', payload, 1)[0])
            if name:
                payload = payload[:3] + struct.pack('<H', ids[name]) + payload[5:]
        children.append((code, payload, long_header))
    children.insert(next(i for i, t in enumerate(children) if t[0] == 1),
                    place_text('__blTabCaption', 1))
    added.append((39, struct.pack('<H', ids['__blBookmark']) + tab_source[2:4]
                  + w.join_tags(b'', children), True))
    hit = sprites[links['settingsBookMark_btn']]
    added.append((39, struct.pack('<H', ids['__blBookmarkHit']) + hit[2:], True))

    # The screenshot's original settings-close button, including its pressed state.
    # Only replace its caption bitmap; keep all frame geometry and textures intact.
    button_source = sprites[links['sclose_btn']]
    button_children = w.split_tags(b'\x08\0\0\0\0\0' + button_source[4:])
    up = next(p for c, p, _ in button_children if c == 26 and p[0] & 2)
    up_id = struct.unpack_from('<H', up, 3)[0]
    up_code, up_shape = shapes[up_id]
    marker = b'\x43' + struct.pack('<H', 655)
    if up_code != 22 or up_shape.count(marker) != 1:
        raise ValueError('Unexpected native settings-close caption')
    clear = struct.pack('<HBHH', ids['__blClearCaption'], 5, 1, 1) + zlib.compress(b'\0'*4)
    added.append((36, clear, True))
    blank = struct.pack('<H', ids['__blButtonUp']) + up_shape[2:]
    blank = blank.replace(marker, b'\x43' + struct.pack('<H', ids['__blClearCaption']))
    added.append((up_code, blank, True))
    for name, text, field in (('__blAddButton', 'Добавить', '__blAddCaption'),
                               ('__blRemoveButton', 'Убрать', '__blRemoveCaption')):
        caption(field, text, 67)
        children = []
        for code, payload, long_header in button_children:
            if code == 26 and payload[0] & 2 and struct.unpack_from('<H', payload, 3)[0] == up_id:
                payload = payload[:3] + struct.pack('<H', ids['__blButtonUp']) + payload[5:]
            children.append((code, payload, long_header))
        children.insert(next(i for i, t in enumerate(children) if t[0] == 1), place_text(field, 2))
        added.append((39, struct.pack('<H', ids[name]) + button_source[2:4]
                      + w.join_tags(b'', children), True))

    mapping = sorted(ids.items())
    added.append((56, struct.pack('<H', len(mapping)) + b''.join(
        struct.pack('<H', ident) + name.encode() + b'\0' for name, ident in mapping), True))
    at = next(i for i, t in enumerate(clean) if t[0] == 1)
    clean[at:at] = added
    return clean
