"""Preserve click-to-move and retire selection only while this cursor owns it.

No input polling, new timers or protocol changes. Native targeting and the
200 ms selection delay remain; a drag also needs four pixels of movement.
"""
from avm_codegen import Compiler

SOURCE = '''
def __ccCancel(rect):
    if not rect:
        return
    rect.downed = False
    if rect.cont_mc.__ccSelection == rect:
        rect.cont_mc.onMouseMove = None
        rect.cont_mc.__ccSelection = None
    if rect.rect_mc:
        rect.rect_mc.removeMovieClip()
    rect.rect_mc = None
    rect.rectFlag = False

def __ccActivate(active):
    this.__ccEnabled = active
    if not active:
        _global.__ccCancel(this.selectRect)
    this.__ccActivateOrig(active)
    if not active:
        # Native deactivate deletes target.onPress, but activate installed
        # its handlers on target.bg_mc instead.
        this.target.bg_mc.onPress = None
        this.target.bg_mc.onRelease = None
        this.target.bg_mc.onReleaseOutside = None

def __ccDown():
    if this.__ccEnabled == False:
        return
    _global.__ccCancel(this.selectRect)
    return this.__ccDownOrig()

def __ccUp():
    if this.__ccEnabled == False or not this.selectRect or not this.selectRect.downed:
        return
    return this.__ccUpOrig()

def __ccOver(obj):
    # Focus updates can arrive while a modal window disables the scene.
    # They must not recreate its cursor or change the current input mode.
    if this.__ccEnabled != False:
        return this.__ccOverOrig(obj)

def __ccMode(mode):
    # Key-up and focus callbacks can also arrive after deactivate/kill.
    if this.__ccEnabled != False:
        return this.__ccModeOrig(mode)

def __ccKill():
    this.__ccEnabled = False
    _global.__ccCancel(this.selectRect)
    this.target.bg_mc.onPress = None
    this.target.bg_mc.onRelease = None
    this.target.bg_mc.onReleaseOutside = None
    return this.__ccKillOrig()

def __ccRectInitiate():
    if not this.downed:
        return
    this.cont_mc.__ccSelection = this
    return this.__ccRectInitiateOrig()

def __ccRectMove():
    if not this.downed:
        return
    if not this.rectFlag:
        dx = this.cont_mc._xmouse - this.X0
        dy = this.cont_mc._ymouse - this.Y0
        if dx * dx + dy * dy < 16:
            return
    return this.__ccRectMoveOrig()

def __ccRectUp():
    if not this.downed:
        return
    owner = this.cont_mc.__ccSelection
    if owner and owner != this:
        _global.__ccCancel(this)
        return
    this.__ccRectUpOrig()
    if this.cont_mc.__ccSelection == this:
        this.cont_mc.__ccSelection = None
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (args, body) for name, args, body in functions}
    cursor = ('core', 'location', 'CursorManager')
    rect = ('services', 'SelectionRect')
    wraps = []
    for path, method, keep, helper in (
            (cursor, 'activate', '__ccActivateOrig', '__ccActivate'),
            (cursor, '__onMouseDown', '__ccDownOrig', '__ccDown'),
            (cursor, '__onMouseUp', '__ccUpOrig', '__ccUp'),
            (cursor, 'spriteOver', '__ccOverOrig', '__ccOver'),
            (cursor, 'cursorMode', '__ccModeOrig', '__ccMode'),
            (cursor, 'kill', '__ccKillOrig', '__ccKill'),
            (rect, 'initiateMouseMove', '__ccRectInitiateOrig', '__ccRectInitiate'),
            (rect, '_onMouseMove', '__ccRectMoveOrig', '__ccRectMove'),
            (rect, '_onMouseUp', '__ccRectUpOrig', '__ccRectUp')):
        args, body = bodies[helper]
        wraps.append((path, method, keep, args, body))
    return dict(globals=functions, wraps=tuple(wraps))
