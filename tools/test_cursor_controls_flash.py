"""Opt-in Flash regression: held clicks and retired MovieClip path owners.

Flash can resolve a removed MovieClip reference to a new clip at the same
path. Retiring an old cursor/selection must preserve the new scene's handlers
and rectangle, including while its modal window has disabled input.
Runs real cursor/selection methods in a private local world without desktop
mouse or keyboard input. Set LAVA_FLASH_PLAYER and LAVA_RES on Windows.
"""
import json
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_location_transition as host
from avm_codegen import Compiler
import widescreen as w
SOURCE='''
def __cpNoop():
    return

def __cpAction(mode, args):
    this.actions = (this.actions or 0) + 1

def __cpMode():
    return "move"

def __cpCreate():
    this.created = (this.created or 0) + 1

def __cpOwner(target):
    owner = {}
    owner.__proto__ = lol.core.location.CursorManager.prototype
    owner.target = target
    owner.sfManager = {"flared":None,"activate":_global.__cpNoop}
    owner.normalMode = _global.__cpMode
    owner.applyAction = _global.__cpAction
    owner.dispatchEvent = _global.__cpNoop
    owner.removeCurrentCursor = _global.__cpNoop
    owner.moveCMode = _global.__cpCreate
    return owner

def __cpProbe(url):
    _root.tick = _root.tick + 1
    master = lol.core.Master.getInstance()
    report = new(LoadVars)
    report.tick = _root.tick
    report.state = master.currentState
    if not _root.cpActive and master.gamer.playerInfo.name and master.persGen.xmlInfoLoaded:
        _root.cpActive = True
        master.persGen.activatePlayer(0)
    if _root.tick > 10 and not _root.cpDone and master.currentState == "loc":
        _root.cpDone = True
        helper = _root.createEmptyMovieClip("cursorProbe", _root.getNextHighestDepth())
        helper._visible = False
        target = {"helpers_mc":helper,"playerList":[],"bg_mc":{}}
        proto = lol.services.SelectionRect.prototype
        cursor = lol.core.location.CursorManager.prototype
        old = new(lol.services.SelectionRect, target)
        old.downed = True
        old.X0 = helper._xmouse
        old.Y0 = helper._ymouse
        old._onMouseMove = proto.__ccRectMoveOrig
        proto.__ccRectInitiateOrig.apply(old, [])
        before = _global.__cpOwner(target)
        before.selectRect = old
        report.old_hold_selection = old.rectFlag
        cursor.__ccUpOrig.apply(before, [])
        report.old_hold_actions = before.actions or 0
        fixed = new(lol.services.SelectionRect, target)
        fixed.downed = True
        fixed.X0 = helper._xmouse
        fixed.Y0 = helper._ymouse
        fixed.initiateMouseMove()
        after = _global.__cpOwner(target)
        after.selectRect = fixed
        report.new_hold_selection = fixed.rectFlag
        after.__onMouseUp()
        report.new_hold_actions = after.actions
        report.hold_pass = old.rectFlag == False and not fixed.rectFlag and before.actions != 1 and after.actions == 1
        report.released = helper.__ccSelection == None and helper.onMouseMove == None and not fixed.downed
        drag = new(lol.services.SelectionRect, target)
        drag.downed = True
        drag.X0 = helper._xmouse - 6
        drag.Y0 = helper._ymouse
        drag.initiateMouseMove()
        after.selectRect = drag
        report.drag_started = drag.rectFlag
        after.__onMouseUp()
        report.drag_pass = report.drag_started and after.actions == 1 and not drag.downed
        baseline = _global.__cpOwner(target)
        baseline.__ccActivateOrig(False)
        cursor.__ccOverOrig.apply(baseline, [{"flared":None}])
        report.old_late_cursor = baseline.created or 0
        enabled = _global.__cpOwner(target)
        enabled.activate(False)
        enabled.spriteOver({"flared":None})
        enabled.onKeyUp()
        report.new_late_cursor = enabled.created or 0
        report.disabled_handlers = target.bg_mc.onPress == None and target.bg_mc.onRelease == None and target.bg_mc.onReleaseOutside == None
        enabled.activate(True)
        report.active_handlers = target.bg_mc.onPress != None and target.bg_mc.onRelease != None and target.bg_mc.onReleaseOutside != None
        report.cursor_pass = baseline.created == 1 and enabled.created == 1 and report.disabled_handlers and report.active_handlers
        report.passed = report.hold_pass and report.released and report.drag_pass and report.cursor_pass
        oldTarget = _root.createEmptyMovieClip("cursorOwnerTarget", _root.getNextHighestDepth())
        oldTarget.createEmptyMovieClip("bg_mc", 0)
        retired = _global.__cpOwner(oldTarget)
        retired.__ccKillOrig = _global.__cpNoop
        retired.activate(True)
        retiredCreated = retired.created
        oldTarget.removeMovieClip()
        currentTarget = _root.createEmptyMovieClip("cursorOwnerTarget", _root.getNextHighestDepth())
        background = currentTarget.createEmptyMovieClip("bg_mc", 0)
        background.onPress = _global.__cpNoop
        background.onRelease = _global.__cpNoop
        background.onReleaseOutside = _global.__cpNoop
        live = _global.__cpOwner(currentTarget)
        live.activate(False)
        retired.activate(True)
        retired.spriteOver({"flared":None})
        retired.onKeyUp()
        report.stale_callbacks_pass = retired.created == retiredCreated
        report.stale_activate_pass = background.__ccOwner == live and background.onPress == None
        live.activate(True)
        report.current_reenabled = background.onPress != None
        press = background.onPress
        release = background.onRelease
        outside = background.onReleaseOutside
        retired.kill()
        report.reused_clip_pass = background.onPress == press and background.onRelease == release and background.onReleaseOutside == outside
        report.passed = report.passed and report.reused_clip_pass
        previousHelpers = _root.createEmptyMovieClip("rectangleOwnerProbe", _root.getNextHighestDepth())
        previous = new(lol.services.SelectionRect, {"helpers_mc":previousHelpers,"playerList":[]})
        previous.downed = True
        previous.X0 = previousHelpers._xmouse - 6
        previous.Y0 = previousHelpers._ymouse
        previous.initiateMouseMove()
        previousHelpers.removeMovieClip()
        currentHelpers = _root.createEmptyMovieClip("rectangleOwnerProbe", _root.getNextHighestDepth())
        current = new(lol.services.SelectionRect, {"helpers_mc":currentHelpers,"playerList":[]})
        current.downed = True
        current.X0 = currentHelpers._xmouse - 6
        current.Y0 = currentHelpers._ymouse
        current.initiateMouseMove()
        _global.__ccCancel(previous)
        report.reused_rectangle_pass = current.rect_mc._name == "rect_mc" and current.downed and currentHelpers.__ccSelection == current and currentHelpers.onMouseMove != None
        _global.__ccCancel(current)
        currentHelpers.removeMovieClip()
        report.passed = report.passed and report.stale_activate_pass and report.stale_callbacks_pass and report.current_reenabled and report.reused_rectangle_pass
        currentTarget.removeMovieClip()
        helper.removeMovieClip()
    report.sendAndLoad(url, report, "POST")
'''

def probe(url):
    a=w.Asm()
    for name,args,body in Compiler(w.Asm,w.UNDEF).functions(SOURCE):
        a.var('_global').push(name).function(args,body).op('setmember')
    a.push(url,1,'__cpProbe').op('callfunc').op('pop')
    return a


def main():
    if os.name != 'nt' or not host.PLAYER or not host.SRC.is_file():
        print('SKIP: set LAVA_FLASH_PLAYER and LAVA_RES on Windows')
        return
    names = ('SRC', 'probe', 'resize', 'RESIZE_AT', 'LAST', 'RUN_TIMEOUT')
    previous = {name: getattr(host, name) for name in names}
    try:
        host.SRC = Path(os.environ.get('LAVA_CLIENT_MAIN') or host.SRC)
        host.probe = probe
        host.resize = lambda *args: None
        host.RESIZE_AT, host.LAST, host.RUN_TIMEOUT = 9999, 15, 65
        rows = host.run(True)
    finally:
        for name, value in previous.items():
            setattr(host, name, value)
    tests = [row for row in rows if 'hold_pass' in row]
    output = os.environ.get('LAVA_CURSOR_REPORT')
    if output:
        Path(output).write_text(json.dumps(rows, indent=2), encoding='utf-8')
    assert len(tests) == 1 and tests[0].get('passed') == 'true', tests
    print(json.dumps(tests[0], indent=2))
    print('PASS: native held clicks, drag, modal lifetime, stale input and replacement MovieClip ownership')


if __name__ == '__main__':
    main()
