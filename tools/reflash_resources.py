"""Retry failed visible-player resources; never evict healthy shared bitmaps."""
from avm_codegen import Compiler

STALL_TIMEOUT_MS = 15_000
MAX_RESOURCE_RETRIES = 8

SOURCE = '''
def __rfFreshURL(url, nonce):
    if url.indexOf("http://") == 0 or url.indexOf("https://") == 0:
        sep = "?"
        if url.indexOf("?") >= 0:
            sep = "&"
        return url + sep + "reflash=" + (nonce or _global.__rfNonce)
    return url

def __rfSourceLoad(url):
    if not this.status:
        this.__rfStarted = getTimer()
        this.__rfProgressAt = this.__rfStarted
        this.__rfBytesLoaded = 0
        this.__rfFailed = False
        if not this.__rfRetrying:
            this.__rfBaseURL = url
    this.__rfSourceLoadOrig(url)

def __rfSourceProgress(target, loaded, total):
    if loaded > (this.__rfBytesLoaded or 0):
        this.__rfBytesLoaded = loaded
        this.__rfProgressAt = getTimer()
    this.__rfSourceProgressOrig(target, loaded, total)

def __rfSourceError(target, error, httpStatus):
    this.__rfFailed = True
    this.__rfSourceErrorOrig(target, error, httpStatus)

def __rfCanRetry():
    return (_global.__rfResources or 0) < __MAX_RESOURCE_RETRIES__

def __rfRetrySource(source):
    if not source or source.loaded or source.status == "loaded" or source.__rfAttempt == _global.__rfGeneration or not _global.__rfCanRetry():
        return
    if not source.__rfFailed:
        progress = source.__rfProgressAt
        if progress == None:
            progress = source.__rfStarted
        if source.status != "loading" or progress == None or getTimer() - progress < __STALL_TIMEOUT_MS__:
            return
    base = source.__rfBaseURL or source.sourceURL
    if not base:
        return
    source.__rfAttempt = _global.__rfGeneration
    source.__rfBaseURL = base
    if source.mcl:
        source.mcl.removeListener(source.mcl_list)
        source.mcl.unloadClip(source.cont_mc)
    source.mcl = None
    source.mcl_list = None
    source.frame_arr = []
    source.status = None
    source.loaded = False
    source.__rfFailed = False
    source.__rfRetrying = True
    source.loadSource(_global.__rfFreshURL(base))
    source.__rfRetrying = False
    _global.__rfResources = (_global.__rfResources or 0) + 1

def __rfRequestXML(af, url):
    if af.HR:
        af.killHR()
    af.AnimationList = []
    af.__rfXmlStarted = getTimer()
    af.__rfXmlFailed = False
    af.HR = new(lol.server.HTTPRequest)
    af.HR.addEventListener("onXML", af)
    af.HR.addEventListener("failed", af, _global.__rfAFFailed)
    af.HR.Send("", url)

def __rfAFFailed(obj):
    if not this.HR or obj.target != this.HR or this.infoLoaded:
        return
    this.__rfXmlFailed = True
    # Retire the failed request even when this factory has been replaced.
    this.killHR()
    if this.__rfXmlRetried or (this.pType != "mob" and this.pType != "player"):
        return
    if lol.display.AnimationFactory.persList[this.pType + this.persName] != this:
        return
    this.__rfXmlRetried = True
    if this.pType == "mob":
        url = lol.services.SSEmulator.getMobInfoURL(this.persName)
    else:
        url = lol.services.SSEmulator.getPersInfoURL(this.persName)
    # A model may fail before the first manual ReFlash sets its nonce.
    if url and url.indexOf("/undefined.xml") < 0:
        _global.__rfRequestXML(this, _global.__rfFreshURL(url, "auto-" + String(getTimer())))

def __rfBodySource(kind, action):
    # Some scenery actors (e.g. flags) have no movement sequence. Use
    # the native loading fallback without requesting an undefined file.
    record = this.AnimationList[kind][action]
    if (not record.action or not len(record.sequence)
            or (len(record.sequence) == 1 and record.sequence[0] == "")):
        return lol.display.SourceLibrary.getSource("default")
    return this.__rfBodyOrig(kind, action)

def __rfItemSource(kind, action, name, tid, root):
    # Unarmed poses are body-only, even with an item equipped.
    pose = this.AnimationList[kind][action].action
    if not pose or pose.indexOf("fist_") == 0:
        return None
    knife = root == 5 and pose == "pistol_in-out"
    # Retain only the most recent normalized name. Resolve the live library
    # entry every time so unloading or ReFlash cannot revive an old sprite.
    if name and this.aName:
        if this.__rfRawWeapon != name:
            this.__rfRawWeapon = name
            this.__rfCleanWeapon = lol.utils.ParseString.replaceAll(name, "/", "")
        layer = pose
        if knife:
            layer = "knife_in-out"
        src = lol.display.SourceLibrary._lib.store_arr[this.aName + this.__rfCleanWeapon + layer]
        if src and src.status == "loaded" and not src.__bcDead:
            return src
    # An uninitialised primary item has no asset folder. Do not start
    # a request that would cache a failed layer under the weapon key.
    # Root 0 is a valid firearm. The next frame looks up the item again.
    if root == None:
        return None
    if knife:
        # The body uses the shared sequence but the item has its own layer.
        # Keep the original animation table intact for the body and peers.
        records = {}
        records[action] = {"action":"knife_in-out"}
        table = {}
        table[kind] = records
        view = {"AnimationList":table, "aName":this.aName, "persName":this.persName}
        return this.__rfItemOrig.apply(view, [kind, action, name, tid, root])
    return this.__rfItemOrig(kind, action, name, tid, root)

def __rfAFInit():
    # Char asks for its default frame before the mob type has arrived.
    # A resolved type gets its own factory on the next getAF lookup.
    if (this.pType == "mob" or this.pType == "player") and this.persName == None:
        return
    if this.pType == "mob" and len(String(this.persName)):
        # Distinct NPC types often use the same model. Match the exact XML
        # URL and let the native libraries own both tables and sprite frames.
        url = lol.services.SSEmulator.getMobInfoURL(this.persName)
        if url and url.indexOf("/undefined.xml") < 0:
            this.aName = "mob:" + url + ":"
            this.__rfModelKey = this.aName
            this.__rfGeneration = _global.__rfGeneration
            row = lol.display.AnimationFactory.persList[this.__rfModelKey]
            if row and row.generation == this.__rfGeneration:
                this.killHR()
                this.AnimationList = row.actions
                this.composite = row.composite
                this.infoLoaded = True
                return
    this.infoLoaded = False
    this.__rfXmlStarted = getTimer()
    this.__rfXmlFailed = False
    this.__rfAFInitOrig()
    if this.HR:
        this.HR.addEventListener("failed", this, _global.__rfAFFailed)

def __rfCostume(model):
    key = String(model)
    return key == "96" or key == "97" or key == "98" or key == "99" or key == "125" or key == "127"

def __rfCheckSet():
    # A stationary character stops redrawing outside combat. Only wake
    # a stopped idle pose, never reset an active action or a moving player.
    info = this.thisPlayer.playerInfo
    before = info.setResID
    this.__rfCheckSetOrig()
    if before == info.setResID or not (_global.__rfCostume(before) or _global.__rfCostume(info.setResID)):
        return
    figure = lol.core.SceneShifter.locationScreen.displayLoc.playerList[this.id]
    if figure and not figure.onEnterFrame and (figure.behavior == "stand" or figure.behavior == "stand_mili"):
        figure.startAnimation()

def __rfCostumeActions(af):
    kinds = ["fist", "knife", "pistol", "rifle"]
    optional = ["arm_in", "arm_out", "use", "pickup", "standup", "fire_damage"]
    i = 0
    while i < len(kinds):
        row = af.AnimationList[kinds[i]]
        if row and row.stand.action:
            # Empty XML entries split into [""]. Use one real standing
            # frame instead of requesting the missing weapon animation.
            idle = {"action":row.stand.action, "sequence":[1]}
            j = 0
            while j < len(optional):
                key = optional[j]
                entry = row[key]
                if not entry.action or not len(entry.sequence) or not entry.sequence[0]:
                    row[key] = idle
                j = j + 1
            if String(af.persName) == "127":
                # The crocodile XML uses the longer dog sequences. Keep
                # their timing but stay within each directional strip.
                if row.standup.action == "fist_stand" and len(row.standup.sequence) > 7:
                    row.standup = idle
                if row.run.action == "fist_run" and len(row.run.sequence) == 20:
                    row.run.sequence = [1,2,3,4,4,5,6,7,8,8,9,10,11,12,12,13,14,15,16,16]
                if row.damage.action == "fist_damage" and len(row.damage.sequence) == 12:
                    row.damage.sequence = [1,2,3,4,5,5,6,7,8,9,10,10]
                if row.fire_out.action == "fist_fire" and len(row.fire_out.sequence) == 9:
                    row.fire_out.sequence = [16,16,17,17,18,18,19,19,19]
        i = i + 1

def __rfAFLoaded(obj):
    # A detached request may already have queued its callback. Never parse
    # its response into a newer factory generation or a completed model.
    if not this.HR or obj.target != this.HR:
        return
    # XML.onLoad can succeed for an HTML error page or an empty document.
    # Native onXML would mark that empty animation table as loaded forever.
    if obj.data.status != 0 or obj.data.firstChild.nodeName != "data" or not obj.data.firstChild.firstChild:
        this.infoLoaded = False
        _global.__rfAFFailed.apply(this, [obj])
        return
    this.__rfAFLoadedOrig(obj)
    if this.infoLoaded and this.pType == "player" and _global.__rfCostume(this.persName):
        _global.__rfCostumeActions(this)
    if not this.__rfModelKey or not this.infoLoaded or this.__rfXmlFailed:
        return
    stand = this.AnimationList.fist.stand
    if not stand.action or not len(stand.sequence) or not stand.sequence[0]:
        return
    # Keep neither the factory nor a request alive beyond its native scope.
    models = lol.display.AnimationFactory.persList
    if models["mob" + this.persName] == this:
        models[this.__rfModelKey] = {"generation":this.__rfGeneration, "actions":this.AnimationList, "composite":this.composite}

def __rfAFKill():
    if this.HR:
        this.HR.removeEventListener("failed", this, _global.__rfAFFailed)
    this.__rfAFKillOrig()

def __rfRetryXML(af):
    if not af or af.infoLoaded or af.__rfXmlAttempt == _global.__rfGeneration or not _global.__rfCanRetry():
        return
    if not af.__rfXmlFailed:
        if af.__rfXmlStarted == None or getTimer() - af.__rfXmlStarted < __STALL_TIMEOUT_MS__:
            return
    af.__rfXmlAttempt = _global.__rfGeneration
    # A manual retry must not trigger another automatic request.
    af.__rfXmlRetried = True
    url = lol.services.SSEmulator.getPersInfoURL(af.persName)
    _global.__rfRequestXML(af, _global.__rfFreshURL(url))
    _global.__rfResources = (_global.__rfResources or 0) + 1

def __rfRetryPlayerResources(player):
    walker = player.walker
    if not walker or walker.persType == None:
        return
    factory = lol.display.AnimationFactory
    library = lol.display.SourceLibrary._lib
    if not factory or not factory.persList or not library or not library.store_arr:
        return
    af = factory.persList["player" + String(walker.persType)]
    if not af:
        return
    if not af.infoLoaded:
        _global.__rfRetryXML(af)
        return
    kinds = ["fist", "knife", "pistol", "rifle"]
    actions = ["stand", "stand_mili", "run", "fire_in", "fire", "fire_out", "arm_in", "arm_out", "reload", "use", "damage", "die"]
    weapon = player.primaryItem
    weaponName = None
    if weapon and weapon.itemName:
        weaponName = lol.utils.ParseString.replaceAll(weapon.itemName, "/", "")
    i = 0
    while i < len(kinds):
        records = af.AnimationList[kinds[i]]
        if records:
            j = 0
            while j < len(actions):
                record = records[actions[j]]
                if record and record.action:
                    _global.__rfRetrySource(library.store_arr[af.aName + record.action])
                    if af.composite and weaponName:
                        pose = record.action
                        if weapon.rootID == 5 and pose == "pistol_in-out":
                            pose = "knife_in-out"
                        _global.__rfRetrySource(library.store_arr[af.aName + weaponName + pose])
                j = j + 1
        i = i + 1
'''


def patches(Asm, undef):
    source = SOURCE.replace('__STALL_TIMEOUT_MS__', str(STALL_TIMEOUT_MS))
    source = source.replace('__MAX_RESOURCE_RETRIES__', str(MAX_RESOURCE_RETRIES))
    functions=Compiler(Asm,undef).functions(source)
    bodies={name:(params,body) for name,params,body in functions}
    wraps=[]
    for path,method,keep,helper in (
        (('core','player','PersEquip'),'checkFullSet','__rfCheckSetOrig','__rfCheckSet'),
        (('display','ExternalSource'),'loadSource','__rfSourceLoadOrig','__rfSourceLoad'),
        (('display','SpriteSource'),'onLoadError','__rfSourceErrorOrig','__rfSourceError'),
        (('display','SpriteSource'),'onLoadProgress','__rfSourceProgressOrig','__rfSourceProgress'),
        (('display','AnimationFactory'),'getSource','__rfBodyOrig','__rfBodySource'),
        (('display','AnimationFactory'),'getItemSource','__rfItemOrig','__rfItemSource'),
        (('display','AnimationFactory'),'init','__rfAFInitOrig','__rfAFInit'),
        (('display','AnimationFactory'),'onXML','__rfAFLoadedOrig','__rfAFLoaded'),
        (('display','AnimationFactory'),'killHR','__rfAFKillOrig','__rfAFKill'),
    ):
        params,body=bodies[helper]
        wraps.append((path,method,keep,params,body))
    return dict(globals=functions,wraps=tuple(wraps))
