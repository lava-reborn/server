"""Build-time AVM1 cleanup for retired scenes and interrupted asset loads.

No per-frame hooks, new timers, network requests or shared texture eviction.
Only the departing object's own subscriptions and timer handles are removed.
"""
from avm_codegen import Compiler

SOURCE = '''
def __lcTimeout(target, callback, delay):
    this.target = target
    this.callback = callback
    this.args = []
    i = 3
    while i < len(arguments):
        this.args.push(arguments[i])
        i = i + 1
    this.id = setInterval(_global.__lcTimeoutFire, delay, this)

def __lcTimeoutClear():
    _global.__lcStopTimer(this, "id")
    this.target = None
    this.callback = None
    this.args = None

def __lcTimeoutFire(timer):
    callback = timer.callback
    target = timer.target
    args = timer.args
    _global.__lcTimeoutClear.apply(timer, [])
    if callback:
        callback.apply(target, args)

def __lcInstallTimeout():
    old = lol.utils.Timeout
    if not old or old.__lcPatched:
        return
    replacement = _global.__lcTimeout
    replacement.prototype.Clear = _global.__lcTimeoutClear
    # Bootstrap timers still reference their original registry until they fire.
    replacement._intervals = old._intervals
    replacement.__lcPatched = True
    lol.utils.Timeout = replacement

def __lcEffectsInit():
    this.__lcEffectsSource = this.master.gamer.effects
    this.__lcEffectsDisposed = False
    this.__lcEffectsInitOrig()

def __lcEffectsKill():
    if this.__lcEffectsDisposed:
        return
    this.__lcEffectsDisposed = True
    _global.__lcStopTimer(this, "effectsTimer")
    source = this.__lcEffectsSource
    if source:
        source.removeEventListener(lol.events.PlayerEvent.UPDATE_EFFECTS, this, this.effectsUpdate)
        source.removeEventListener(lol.events.PlayerEvent.UPDATE_ONE_EFFECT, this, this.oneEffectUpdate)
    this.__lcEffectsSource = None
    this.__lcEffectsKillOrig()

def __lcInfoNick(id):
    this.__lcInfoDisposed = False
    this.__lcInfoNickOrig(id)
    this.__lcInfoPlayer = this.player
    this.__lcInfoParty = lol.core.party.PartyManager.getInstance()

def __lcInfoKill():
    if this.__lcInfoDisposed:
        return
    this.__lcInfoDisposed = True
    _global.__lcStopTimer(this, "timer")
    _global.__lcStopTimer(this, "removePhraseInterval")
    party = this.__lcInfoParty
    events = lol.core.party.PartyEvent
    if party:
        # Native kill removes partyColorUpdate_pause, but setNick registered
        # partyColorUpdate. The dispatcher requires the same function object.
        types = [events.JOIN_TO_PARTY, events.DISBAND_PARTY, events.KICKED_FROM_PARTY, events.LEAVE_PARTY, events.PARTY_LIST_REFRESH]
        i = 0
        while i < len(types):
            party.removeEventListener(types[i], this, this.partyColorUpdate)
            i = i + 1
    player = this.__lcInfoPlayer
    if player:
        player.removeEventListener(lol.events.PlayerEvent.UPDATE_INFO, this, this.userInfoUpdate)
    this.__lcInfoKillOrig()
    this.__lcInfoParty = None
    this.__lcInfoPlayer = None

def __lcPrepareTimer(seconds):
    # A delayed Flash frame can skip the exact second native code waits for.
    # Retire the display timer once its deadline has passed as well.
    if getTimer() - this.startTimer >= seconds * 1000:
        this.timerFlag = False
        _global.__lcStopTimer(this, "timer")
        this.prepare_txt.text = ""
        return
    return this.__lcPrepareTimerOrig(seconds)

def __lcDisableTraderNotice():
    this.traderMessage_bool = False

def __lcFilter(name):
    if name == "persInfo":
        # The preceding window patch constructs this filter dynamically;
        # it has no persInfoArr field. Preserve that wrapper in the chain.
        return this.__lcFilterOrig(name)
    base = this[name + "Arr"]
    if not base:
        base = []
    return base.concat([lol.services.HotKeyEvent.CTRL, lol.services.HotKeyEvent.SHIFT])

def __lcStopTimer(owner, key):
    if owner[key] != None:
        clearInterval(owner[key])
        owner[key] = None

def __lcUnlisten(source, events, target):
    if not source:
        return
    i = 0
    while i < len(events):
        source.removeEventListener(events[i], target)
        i = i + 1

def __lcSceneInit():
    _global.__lcStopTimer(this, "areaInterval")
    this.__lcDisposed = False
    this.__lcState = lol.core.SceneShifter._ref
    this.__lcMaster = this.master
    this.__lcGamer = this.master.gamer
    this.__lcChat = this.master.chat
    this.__lcAttributes = this.master.gamer.attributes
    this.__lcEquipment = this.master.gamer.equipment
    this.__lcSceneInitOrig()

def __lcSceneKill():
    if this.__lcDisposed:
        return
    this.__lcDisposed = True
    _global.__lcStopTimer(this, "areaInterval")
    _global.__lcStopTimer(this, "spt_int")
    # Native scene kill never calls kill on the surviving name/health panels.
    _global.__lcKillHelpers(this.helperObjects)
    _global.__lcUnlisten(this.currentLocation, ["addPlayer", "removePlayer", "position", "finishPart", "finishMove", "aim", "fireAck", "dead", "enemy", "addBag", "removeBag"], this)
    state = this.__lcState
    if state:
        state.removeEventListener("sceneEnabled", this)
    master = this.__lcMaster
    if master:
        master.removeEventListener(lol.events.PlayerEvent.UPDATE_STATE, this, this.userStateUpdate)
    gamer = this.__lcGamer
    if gamer:
        gamer.removeEventListener(lol.events.PlayerEvent.UPDATE_STATE, this, this.gamerUpdate)
    if this.__lcAttributes:
        this.__lcAttributes.removeEventListener(lol.events.PlayerEvent.UPDATE_PARAMS, this, this.gamerUpdate)
    if this.__lcEquipment:
        this.__lcEquipment.removeEventListener("changePrimary", this)
    if this.__lcChat:
        this.__lcChat.removeEventListener("refresh", this, this.chatRefreshed)
    # LocBuilder.kill is empty. A transition can interrupt either overlay
    # before the corresponding key-up releases its private bitmap.
    builder = this.lBuilder
    if builder:
        builder.target.removeEventListener("enterFrame", builder)
        _global.__lcStopTimer(builder, "spt_int")
        if builder.frontBM:
            builder.clearFronts()
        if builder.obstBM:
            builder.clearObstacles()
    # This bitmap belongs to the retired scene, not SourceLibrary. Release
    # its full-location pixel buffer before native kill drops the managers.
    if this.bg_mc and this.bg_mc.backgroundBM:
        this.bg_mc.backgroundBM.dispose()
        this.bg_mc.backgroundBM = None
    this.__lcSceneKillOrig()
    this.__lcState = None
    this.__lcMaster = None
    this.__lcGamer = None
    this.__lcChat = None
    this.__lcAttributes = None
    this.__lcEquipment = None

def __lcCursorKill():
    # moveHexCursor starts this clock over an exit. Native kill removes
    # mouse/key listeners but leaves the repeating timer and scene alive.
    _global.__lcStopTimer(this, "exitTimer")
    # TargetList subscribes independently, even when it has no current target.
    if this.targetList:
        Key.removeListener(this.targetList)
    return this.__lcCursorKillOrig()

def __lcSlideKill():
    # Native SlideWindowContainer kills only the contents. Calling each
    # SimpleWindow.kill as well would run the content destructor twice.
    i = 0
    while this.windowList and i < len(this.windowList):
        panel = this.windowList[i]
        if panel:
            lol.core.SceneShifter._ref.removeEventListener("resizeStage", panel)
        i = i + 1
    return this.__lcSlideKillOrig()

def __lcModalRemove():
    # Native closeWindow may reuse this clip's path before onUnload runs.
    _global.__lcModalUnload.apply(this, [])
    return this.__lcRemoveOrig()

def __lcModalUnload():
    lol.core.SceneShifter._ref.removeEventListener("resizeStage", this)
    lol.core.SceneShifter.chat.removeEventListener("chatRes", this)

def __lcMiniInit():
    if not this.__lcMiniDisposed:
        return this.__lcMiniInitOrig()

def __lcMiniShow(show):
    # Both doLater and the slide queues can finish after a scene switch.
    if not this.__lcMiniDisposed:
        return this.__lcMiniShowOrig(show)

def __lcMiniKill():
    if this.__lcMiniDisposed:
        return
    this.__lcMiniDisposed = True
    this.onEnterFrame = None
    if this.openEQ.run:
        this.openEQ.Break()
    if this.closeEQ.run:
        this.closeEQ.Break()
    if this.locationMap:
        this.locationMap.removeEventListener("position", this)
    lol.core.SceneShifter._ref.removeEventListener("resizeStage", this)
    return this.__lcMiniKillOrig()

def __lcGlobalKill():
    Key.removeListener(this)
    Mouse.removeListener(this)
    if this.globalMapFrame:
        Key.removeListener(this.globalMapFrame)
    if this.tStopMove:
        this.tStopMove.Clear()
    lol.core.SceneShifter._ref.removeEventListener("resizeStage", this)
    this.master.removeEventListener("changeWorld", this, this.chWAck)
    walker = this.globalMap.gamer.walker
    if walker:
        walker.removeEventListener("stopMove", this, this.stopMoveGamer)
        walker.removeEventListener("startMove", this, this.startMoveGamer)
    return this.__lcGlobalKillOrig()

def __lcMapInit():
    this.__lcMapDisposed = False
    this.__lcMapModel = this.globalMap
    this.__lcMapInitOrig()

def __lcMapKill():
    if this.__lcMapDisposed:
        return
    this.__lcMapDisposed = True
    _global.__lcStopTimer(this, "spt_int")
    if this.__lcMapModel:
        this.__lcMapModel.removeEventListener("addPlayer", this)
    this.__lcMapKillOrig()
    this.__lcMapModel = None

def __lcNativeSort():
    # A fallback must not add wrappers to every recursive collision check.
    find = this.findCollisions
    turned = this.turned
    this.findCollisions = this.__lcFindOrig
    this.turned = this.__lcTurnedOrig
    this.__lcSortOrig()
    this.findCollisions = find
    this.turned = turned

def __lcSort():
    # Native zSort visits scenery in display-list order. A candidate whose
    # horizontal extent misses the current front cannot affect its depth.
    rows = this.objectList
    if len(rows) < 96:
        return _global.__lcNativeSort.apply(this, [])
    # A sorted dense scene usually has only one remaining depth root.
    # One native scan is cheaper than constructing a spatial index for it.
    size = len(rows)
    # Every narrow root already has minD == 1, so one counter suffices.
    narrow = 0
    common = True
    sharedLeft = None
    sharedRight = None
    i = 0
    while i < size and (narrow < 4 or common):
        obj = rows[i]
        if common:
            if not obj.left or not obj.right:
                common = False
            else:
                if sharedLeft == None or obj.left.x > sharedLeft:
                    sharedLeft = obj.left.x
                if sharedRight == None or obj.right.x < sharedRight:
                    sharedRight = obj.right.x
                if sharedLeft > sharedRight:
                    common = False
        if obj.minD == 1 and narrow < 4 and obj.left and obj.right:
            span = obj.right.x - obj.left.x
            if span <= 4 or (span < 8 and Math.floor(obj.right.x / 4) <= Math.floor(obj.left.x / 4) + 1):
                narrow = narrow + 1
        i = i + 1
    # If all horizontal extents intersect, bins cannot discard a candidate.
    # Stop checking as soon as both useful conditions are established.
    # Wider queries fall back to the full list in __lcFind. Without several
    # narrow roots an index would cost allocations but discard no work.
    if narrow < 4 or common:
        return _global.__lcNativeSort.apply(this, [])
    bins = {}
    i = 0
    while i < size:
        obj = rows[i]
        i = i + 1
        if not obj.left or not obj.right:
            continue
        first = Math.floor(obj.left.x / 4)
        last = Math.floor(obj.right.x / 4)
        if not (first <= last and last - first <= 32):
            return _global.__lcNativeSort.apply(this, [])
        # Query objects may extend into the next bin. Include each candidate
        # once in the preceding bin too, preserving the original traversal.
        k = first - 1
        while k <= last:
            if not bins[k]:
                bins[k] = []
            bins[k].push(obj)
            k = k + 1
    this.__lcPass = {}
    this.__lcBins = bins
    this.__lcRows = rows
    this.__lcSortOrig()
    this.__lcPass = None
    this.__lcBins = None
    this.__lcRows = None

def __lcFind(obj):
    if not this.__lcBins:
        return this.__lcFindOrig(obj)
    saved = this.objectList
    first = Math.floor(obj.left.x / 4)
    if Math.floor(obj.right.x / 4) <= first + 1 and this.__lcBins[first]:
        this.objectList = this.__lcBins[first]
    else:
        this.objectList = this.__lcRows
    # findCollisions can recurse. Restore the caller's exact list on return.
    this.__lcFindOrig(obj)
    this.objectList = saved

def __lcTurned(obj):
    if not this.__lcBins:
        return this.__lcTurnedOrig(obj)
    # Native findCollisions marks each visited object immediately after this
    # check. The per-sort marker avoids scanning that array on every call.
    if obj.__lcVisited == this.__lcPass:
        return True
    obj.__lcVisited = this.__lcPass
    return False

def __lcDisplay(name, url):
    src = lol.display.SourceLibrary._lib.store_arr[name]
    # Only reuse a fully preloaded, single-frame scenery image. Keep the
    # native MovieClipLoader for animations, missing assets and URL changes.
    if (src and src.status == "loaded" and src.sourceURL == url and src.cont_mc._totalframes == 1
            and url.indexOf("/locations/libs/sprite/") >= 0 and url.indexOf(".png.swf") >= 0):
        bitmap = src.getBitmap(1)
        if bitmap and bitmap.width > 0 and bitmap.height > 0:
            bounds = src.cont_mc.getRect(src.cont_mc)
            this.display_mc = this.createEmptyMovieClip("display_mc", 0)
            this.display_mc.attachBitmap(bitmap, 0)
            this.display_mc._x = bounds.xMin
            this.display_mc._y = bounds.yMin
            this.onLoadSource(this.display_mc)
            return
    this.__lcDisplayOrig(name, url)

def __lcLoadError(event):
    # Retry a transient failure once per shared image, before any individual
    # scenery clips fall back to their own loaders. clearList detaches us.
    src = event.target
    url = src.sourceURL
    if (src and src.mcl and not src.__lcRetried and event.httpStatus != 404
            and url and url.indexOf("/locations/libs/sprite/") >= 0):
        src.__lcRetried = True
        src.mcl.removeListener(src.mcl_list)
        src.status = None
        src.loadSource(url)
        return
    this.__lcErrorOrig(event)

def __lcLoaderClear():
    sources = this.sourceList
    i = 0
    while sources and i < len(sources):
        if sources[i]:
            sources[i].removeEventListener("onLoadError", this)
        i = i + 1
    this.__lcLoaderClearOrig()

def __lcUnloadSources(locInfo):
    # Native exist() scans every scenery record for each retained name,
    # including the growing tail of null names from previous locations.
    keep = {}
    keep[locInfo.libraryID] = True
    if locInfo.back.resType == "ext":
        keep[locInfo.back.id] = True
    groups = [locInfo.sprites, locInfo.bgDecorations]
    g = 0
    while g < len(groups):
        rows = groups[g]
        i = 0
        while i < len(rows):
            row = rows[i]
            if row.resType == "ext":
                keep[row.resID] = True
            i = i + 1
        g = g + 1
    _global.__lcUnloadUnused(this, keep)
'''


def kill_helpers(Asm):
    """Enumerate native sparse entity IDs, never scan an array's length."""
    a = Asm()
    a.var('helpers').op('not').iftrue('done')
    a.var('helpers').op('enumerate2').label('next')
    a.push('key').op('stackswap').op('definelocal')
    a.var('key').push(None).op('equals2').iftrue('done')
    a.push('panel').var('helpers').var('key').op('getmember').op('definelocal')
    a.var('panel').op('not').iftrue('skip')
    a.var('panel').member('kill').op('not').iftrue('skip')
    a.push(0).var('panel').push('kill').op('callmethod').op('pop')
    a.label('skip').push(True).iftrue('next')
    a.label('done').push(None).op('return')
    return a


def unload_unused(Asm):
    """Keep the native unload set; erase only its obsolete index entries."""
    a = Asm()
    a.push('sources').var('loader').member('loadedSourceList').op('definelocal')
    a.var('sources').op('enumerate2').label('next')
    a.push('key').op('stackswap').op('definelocal')
    a.var('key').push(None).op('equals2').iftrue('done')
    a.push('source').var('sources').var('key').op('getmember').op('definelocal')
    a.var('source').op('not').iftrue('erase')
    a.var('keep').var('key').op('getmember').iftrue('next')
    a.var('key').push(1).var('loader').push('unloadSource').op('callmethod').op('pop')
    a.label('erase').var('sources').var('key').op('delete').op('pop')
    a.push(True).iftrue('next')
    a.label('done').push(None).op('return')
    return a


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    functions.append(('__lcKillHelpers', ('helpers',), kill_helpers(Asm)))
    functions.append(('__lcUnloadUnused', ('loader', 'keep'), unload_unused(Asm)))
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        # Disable only the obsolete top-up advertisement. Do not suppress
        # generic service messages, quest notices or inventory warnings.
        (('gpui', 'LocationInterface'), 'checkTrader', '__lcTraderOrig', '__lcDisableTraderNotice'),
        (('gpui', 'LocationInterface'), 'checkPlayerAfterLoading', '__lcTraderLoadedOrig', '__lcDisableTraderNotice'),
        (('services', 'HotKeyFilter'), 'getFilter', '__lcFilterOrig', '__lcFilter'),
        (('core', 'location', 'DisplayLocScene'), 'init', '__lcSceneInitOrig', '__lcSceneInit'),
        (('core', 'location', 'DisplayLocScene'), 'kill', '__lcSceneKillOrig', '__lcSceneKill'),
        (('core', 'location', 'CursorManager'), 'kill', '__lcCursorKillOrig', '__lcCursorKill'),
        (('gpui', 'view', 'SlideWindowContainer'), 'kill', '__lcSlideKillOrig', '__lcSlideKill'),
        (('gpui', 'MiniMapPan'), 'init', '__lcMiniInitOrig', '__lcMiniInit'),
        (('gpui', 'MiniMapPan'), 'showMM', '__lcMiniShowOrig', '__lcMiniShow'),
        (('gpui', 'MiniMapPan'), 'kill', '__lcMiniKillOrig', '__lcMiniKill'),
        (('gpui', 'GlobalMapInterface'), 'kill', '__lcGlobalKillOrig', '__lcGlobalKill'),
        (('core', 'globmap', 'DisplayGlobalMap'), 'init', '__lcMapInitOrig', '__lcMapInit'),
        (('core', 'globmap', 'DisplayGlobalMap'), 'kill', '__lcMapKillOrig', '__lcMapKill'),
        (('core', 'location', 'LDepthManager'), 'zSort', '__lcSortOrig', '__lcSort'),
        (('core', 'location', 'LDepthManager'), 'findCollisions', '__lcFindOrig', '__lcFind'),
        (('core', 'location', 'LDepthManager'), 'turned', '__lcTurnedOrig', '__lcTurned'),
        (('display', 'AnimationSprite'), 'display', '__lcDisplayOrig', '__lcDisplay'),
        (('core', 'location', 'LocSourceLoader'), 'onLoadError', '__lcErrorOrig', '__lcLoadError'),
        (('core', 'location', 'LocSourceLoader'), 'clearList', '__lcLoaderClearOrig', '__lcLoaderClear'),
        (('core', 'location', 'LocSourceLoader'), 'unloadAllSources', '__lcUnloadOrig', '__lcUnloadSources'),
        (('core', 'effects', 'DisplayFX'), 'init', '__lcEffectsInitOrig', '__lcEffectsInit'),
        (('core', 'effects', 'DisplayFX'), 'kill', '__lcEffectsKillOrig', '__lcEffectsKill'),
        (('core', 'location', 'CharInfo'), 'setNick', '__lcInfoNickOrig', '__lcInfoNick'),
        (('core', 'location', 'CharInfo'), 'kill', '__lcInfoKillOrig', '__lcInfoKill'),
        (('core', 'location', 'CharInfo'), 'prepareTimer', '__lcPrepareTimerOrig', '__lcPrepareTimer'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=functions, wraps=tuple(wraps))
