"""Bound native map interpolation to the server's accepted endpoint.

The original MapObject timer/liveness/protocol paths remain in use. New optional
fields preserve clicked coordinates under latency and stop a delayed frame from
extrapolating beyond terrain. Old servers/clients keep their original fallback.
"""
from avm_codegen import Compiler

SOURCE = '''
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
        (('core', 'globmap', 'GlobalMap'), 'playerMove', '__gmRequestOrig', '__gmRequest'),
        (('core', 'globmap', 'GlobalMap'), 'moveObject', '__gmFrameOrig', '__gmFrame'),
        (('core', 'globmap', 'GlobalMap'), 'userMove', '__gmUserOrig', '__gmUser'),
        (('core', 'globmap', 'MapObject'), 'startMove', '__gmStartOrig', '__gmStart'),
        (('core', 'globmap', 'MapObject'), 'moveDirectionCalc', '__gmTickOrig', '__gmTick'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=tuple(f for f in functions if f[0] == '__gmArm'), wraps=tuple(wraps))
