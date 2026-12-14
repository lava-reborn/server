"""Preserve click-to-move and retire selection only while this cursor owns it.

No input polling, new timers or protocol changes. Native targeting and the
200 ms selection delay remain; a drag also needs four pixels of movement.
"""
from avm_codegen import Compiler

SOURCE = '''
def __ccCurrent(owner):
    bg = owner.target.bg_mc
    return (owner.__ccEnabled != False and not owner.__ccDisposed
            and (not bg.__ccOwner or bg.__ccOwner == owner))

def __ccCancel(rect):
    if not rect:
        return
    rect.downed = False
    if rect.cont_mc.__ccSelection == rect:
        rect.cont_mc.onMouseMove = None
        rect.cont_mc.__ccSelection = None
        # Flash MovieClip references can resolve a replacement at the same
        # path. An obsolete rectangle must not remove its successor's clip.
        if rect.rect_mc:
            rect.rect_mc.removeMovieClip()
    rect.rect_mc = None
    rect.rectFlag = False

def __ccActivate(active):
    bg = this.target.bg_mc
    if this.__ccDisposed or (bg.__ccOwner and bg.__ccOwner != this):
        return
    this.__ccEnabled = active
    # Keep ownership while disabled too: a late old activation must not
    # take over a new scene whose modal window has temporarily disabled it.
    bg.__ccOwner = this
    if not active and bg.__ccOwner == this:
        _global.__ccCancel(this.selectRect)
    this.__ccActivateOrig(active)
    if not active:
        # Native deactivate deletes target.onPress, but activate installed
        # its handlers on target.bg_mc instead.
        bg.onPress = None
        bg.onRelease = None
        bg.onReleaseOutside = None

def __ccDown():
    if not _global.__ccCurrent(this):
        return
    _global.__ccCancel(this.selectRect)
    return this.__ccDownOrig()

def __ccUp():
    if not _global.__ccCurrent(this) or not this.selectRect or not this.selectRect.downed:
        return
    return this.__ccUpOrig()

def __ccOver(obj):
    # Focus updates can arrive while a modal window disables the scene.
    # They must not recreate its cursor or change the current input mode.
    if _global.__ccCurrent(this):
        return this.__ccOverOrig(obj)

def __ccMode(mode):
    # Key-up and focus callbacks can also arrive after deactivate/kill.
    if _global.__ccCurrent(this):
        return this.__ccModeOrig(mode)

def __ccKill():
    if this.__ccDisposed:
        return
    this.__ccDisposed = True
    this.__ccEnabled = False
    _global.__ccCancel(this.selectRect)
    bg = this.target.bg_mc
    if bg.__ccOwner == this:
        bg.onPress = None
        bg.onRelease = None
        bg.onReleaseOutside = None
        bg.__ccOwner = None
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
