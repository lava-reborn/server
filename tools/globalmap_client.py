"""Bound native map interpolation to the server's accepted endpoint.

The original MapObject timer/liveness/protocol paths remain in use. New optional
fields preserve clicked coordinates under latency and stop a delayed frame from
extrapolating beyond terrain. Old servers/clients keep their original fallback.
"""
from avm_codegen import Compiler

SOURCE = '''
def __gmTransport(fields):
    result = this.__gmTransportOrig(fields)
    # res arrives in ts_si. The normal itemUpdate can arrive later when
    # StringCollector finishes, or synchronously inside initialize.
    card = lol.core.SceneShifter.gmapScreen.rightPan.transport_mc
    if card and card.__igMapTransport and card.__igWaitingIcon == this and card.item == this and this.res != None:
        card.attachIcon(this)
    return result

def __gmDisplayPlayer(event):
    clip = this.__gmDisplayPlayerOrig(event)
    # DisplayMapObject.onDoubleClick only allocates an unused rectangle.
    # EMouse otherwise retains every player clip after it leaves the map.
    if clip and clip.onDoubleClick:
        mouse = lol.utils.EMouse
        mouse.removeEventListener(mouse.DOUBLE_CLICK, clip, clip.onDoubleClick)
    return clip

def __gmCursor(event):
    # The native handler writes HTML and moves the border. Repaint on
    # scale changes and when the asynchronous location table is published.
    names = lol.utils.GetLocName.instance.locations
    if this.__gmCursorX == event.x and this.__gmCursorY == event.y and this.__gmScale == event.mapScale and this.__gmNames == names:
        return
    this.__gmCursorX = event.x
    this.__gmCursorY = event.y
    this.__gmScale = event.mapScale
    this.__gmNames = names
    return this.__gmCursorOrig(event)

def __gmMark(mark):
    # redrawMap asks for every mark in turn. Keep a numeric hint only,
    # verifying identity after removals, quest refreshes or map re-entry.
    rows = this.markList
    if mark and rows:
        index = mark.__gmIndex
        if index != None and rows[index].markObj == mark:
            return index
        i = len(rows)
        while i > 0:
            i = i - 1
            rows[i].markObj.__gmIndex = i
        index = mark.__gmIndex
        if index != None and rows[index].markObj == mark:
            return index
    return this.__gmMarkOrig(mark)

def __gmRequest(dx, dy):
    message = new(lol.server.mess.CSM_GM_MovePlayer, dx, dy)
    walker = this.gamer.walker
    # Native interception cancel is playerMove(0,1); retain its tiny relative
    # control path (and the zero/no-op), rather than moving to a stale tick.
    if dx * dx + dy * dy > 1:
        message.addProp("tx", walker.x + dx / 100)
        message.addProp("ty", walker.y + dy / 100)
    this.XMC.Send(message)
    this.dispatchEvent({"type": "startMove"})

def __gmArm(walker, fields):
    if walker and fields.end_x != None and fields.end_y != None:
        x = Number(fields.end_x)
        y = Number(fields.end_y)
        if isFinite(x) and isFinite(y):
            walker.__gmEndX = x
            walker.__gmEndY = y
            walker.__gmBound = True

def __gmFrame(player, obj):
    if this.master and this.master.globalMap != this:
        return
    fields = obj.param
    if fields.end_x != None and fields.end_y != None and fields.dx != None and fields.dy != None:
        x = Number(fields.dx)
        y = Number(fields.dy)
        if isFinite(x) and isFinite(y):
            player.walker.x = x
            player.walker.y = y
    result = this.__gmFrameOrig(player, obj)
    _global.__gmArm(player.walker, fields)
    return result

def __gmUser(obj):
    # Local and global movement share the userMove command. A local path
    # must never be treated as dx/dy or start a second movement timer.
    if obj.param.path != None or (this.master and this.master.globalMap != this):
        return
    result = this.__gmUserOrig(obj)
    player = this.gamer
    if obj.param.id:
        player = this.playerList[obj.param.id]
    if player:
        _global.__gmArm(player.walker, obj.param)
    return result

def __gmStart(vx, vy, t):
    this.__gmBound = False
    return this.__gmStartOrig(vx, vy, t)

def __gmTick():
    if not this.__gmBound:
        return this.__gmTickOrig()
    speed2 = this.vx * this.vx + this.vy * this.vy
    if speed2 <= 0:
        return this.__gmTickOrig()
    tick = getTimer()
    elapsed = tick - this.startTime
    if elapsed < 0:
        elapsed = 0
    duration = ((this.__gmEndX - this.x0) * this.vx + (this.__gmEndY - this.y0) * this.vy) * 1000 / speed2
    this.moveTime = elapsed
    if elapsed >= duration:
        this.x = this.__gmEndX
        this.y = this.__gmEndY
        this.x0 = this.x
        this.y0 = this.y
        this.vx = 0
        this.vy = 0
        this.__gmBound = False
        clearInterval(this.interval)
        this.dispatchEvent({"type": "position", "x": this.x, "y": this.y, "time": tick})
        this.dispatchEvent({"type": "stopMove"})
        return
    this.x = this.x0 + elapsed * this.vx / 1000
    this.y = this.y0 + elapsed * this.vy / 1000
    this.dispatchEvent({"type": "position", "x": this.x, "y": this.y, "time": tick})
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('core', 'transport', 'TransObject'), 'initialize', '__gmTransportOrig', '__gmTransport'),
        (('core', 'globmap', 'DisplayGlobalMap'), 'addPlayer', '__gmDisplayPlayerOrig', '__gmDisplayPlayer'),
        (('gpui', 'GlobalMapInterface'), 'cursorPosition', '__gmCursorOrig', '__gmCursor'),
        (('core', 'globmap', 'MarkManager'), 'getMarkNum', '__gmMarkOrig', '__gmMark'),
        (('core', 'globmap', 'GlobalMap'), 'playerMove', '__gmRequestOrig', '__gmRequest'),
        (('core', 'globmap', 'GlobalMap'), 'moveObject', '__gmFrameOrig', '__gmFrame'),
        (('core', 'globmap', 'GlobalMap'), 'userMove', '__gmUserOrig', '__gmUser'),
        (('core', 'globmap', 'MapObject'), 'startMove', '__gmStartOrig', '__gmStart'),
        (('core', 'globmap', 'MapObject'), 'moveDirectionCalc', '__gmTickOrig', '__gmTick'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=tuple(f for f in functions if f[0] == '__gmArm'), wraps=tuple(wraps))
