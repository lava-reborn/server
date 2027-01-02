"""Bound the shared immutable source-frame cache; never dispose a consumer's image.

AnimationFactory clones source frames before composition. DisplaySprite and the
background renderer only read them. Eviction releases cache references, leaving
an attached frame alive through its display object's ordinary BitmapData reference.
"""
from avm_codegen import Compiler

SOURCE = '''
def __bcGet(frame):
    if this.__bcDead:
        return None
    if not frame:
        frame = 1
    # Native onLoadSource draws once before hiding the pivot. That temporary
    # image is not the final asset and must never enter the shared cache.
    if this.status != "loaded":
        return this.__bcGetOrig(frame)
    entry = this.frame_arr[frame]
    if entry.bitmap:
        # AnimationFactory reads the cached offset for this exact frame.
        # DisplaySprite still needs its live pivot on the hidden timeline.
        if not entry.__bcPose and this.cont_mc._currentframe != frame:
            this.cont_mc.gotoAndStop(frame)
        _global.__bcClock = _global.__bcClock + 1
        _global.__bcMissRun = 0
        entry.__bcUsed = _global.__bcClock
        return entry.bitmap
    # Native drawing can replace the frame metadata. Preserve only a number.
    used = entry.__bcUsed
    bitmap = this.__bcGetOrig(frame)
    if not bitmap:
        return bitmap
    size = bitmap.width * bitmap.height * 4
    if size <= 0 or size > 16777216:
        return bitmap
    _global.__bcStore(this, frame, bitmap, size, used)
    return bitmap

def __bcStore(owner, frame, bitmap, size, used):
    if not _global.__bcFrames:
        _global.__bcFrames = []
        _global.__bcBytes = 0
        _global.__bcClock = 0
        _global.__bcMissRun = 0
    rows = _global.__bcFrames
    if len(rows) >= 256 or _global.__bcBytes + size > 16777216:
        # A preloaded static prop can be attached without caching it. Once
        # full, don't flush animation frames just to admit one-use scenery.
        if (owner.cont_mc._totalframes == 1 and owner.sourceURL
                and owner.sourceURL.indexOf("/locations/libs/sprite/") >= 0
                and owner.sourceURL.indexOf(".png.swf") >= 0):
            return
        # A cyclic scan just larger than the cache can evict every frame
        # immediately before reuse. After eight consecutive replacements,
        # sample returning frames, but always admit a new working set.
        # Only throttle small frames (at most 1/64 of the byte budget)
        # in a populated cache. Keep ordinary LRU for large images.
        if len(rows) >= 64 and size <= 262144:
            run = _global.__bcMissRun + 1
            _global.__bcMissRun = run
            if run >= 16:
                _global.__bcMissRun = 8
            elif run > 8 and used:
                # Four table lengths of history. A second request before
                # any other cache access must be admitted immediately.
                age = _global.__bcClock - used
                if age > 0 and age <= 1024:
                    owner.frame_arr[frame].__bcUsed = _global.__bcClock
                    return
        else:
            _global.__bcMissRun = 0
        while len(rows) >= 256 or _global.__bcBytes + size > 16777216:
            _global.__bcRemove(_global.__bcOldest(rows))
    else:
        _global.__bcMissRun = 0
    entry = owner.frame_arr[frame]
    _global.__bcClock = _global.__bcClock + 1
    entry.bitmap = bitmap
    # Character sheets reserve frames 1 and 2, then eight directions.
    url = owner.sourceURL
    if (frame > 2 and url and entry.offset and owner.cont_mc._totalframes >= frame
            and (owner.cont_mc._totalframes - 2) % 8 == 0):
        entry.__bcPose = (url.indexOf("/personages/") >= 0 or url.indexOf("/mobs/") >= 0
                          or (url.indexOf("_0_") >= 0 and (url.indexOf("/classes/FireArm/") >= 0
                                                           or url.indexOf("/classes/ColdArm/") >= 0)))
    entry.__bcUsed = _global.__bcClock
    if not owner.__bcSlots:
        owner.__bcSlots = []
    slots = owner.__bcSlots
    rows.push({"owner":owner, "entry":entry, "size":size, "slot":len(slots)})
    slots.push(len(rows) - 1)
    _global.__bcBytes = _global.__bcBytes + size

def __bcOldest(rows):
    # Snapshot only under pressure. All entries added or touched later
    # are newer than every untouched candidate. Never retain source owners.
    candidates = _global.__bcCandidates
    while candidates and len(candidates) > 0:
        entry = candidates.pop()
        if entry.bitmap and entry.__bcUsed <= _global.__bcCutoff:
            return entry.__bcIndex
    candidates = []
    i = 0
    while i < len(rows):
        entry = rows[i].entry
        entry.__bcIndex = i
        candidates.push(entry)
        i = i + 1
    # NUMERIC | DESCENDING: pop the oldest timestamp from the end.
    candidates.sortOn("__bcUsed", 18)
    _global.__bcCutoff = _global.__bcClock
    _global.__bcCandidates = candidates
    return candidates.pop().__bcIndex

def __bcRemove(index):
    # Both arrays are unordered. LRU uses the timestamp, never array order.
    # Repair the owner index first: the global tail can have the same owner.
    rows = _global.__bcFrames
    row = rows[index]
    slots = row.owner.__bcSlots
    last = slots.pop()
    if row.slot < len(slots):
        slots[row.slot] = last
        rows[last].slot = row.slot
    tail = rows.pop()
    if index < len(rows):
        rows[index] = tail
        tail.entry.__bcIndex = index
        tail.owner.__bcSlots[tail.slot] = index
    row.entry.__bcIndex = None
    row.entry.bitmap = None
    if len(rows) == 0:
        _global.__bcCandidates = None
        _global.__bcMissRun = 0
    _global.__bcBytes = _global.__bcBytes - row.size

def __bcForget(owner):
    slots = owner.__bcSlots
    while slots and len(slots) > 0:
        _global.__bcRemove(slots[len(slots) - 1])
    owner.__bcSlots = None

def __bcKill():
    if this.__bcDead:
        return
    this.__bcDead = True
    _global.__bcForget(this)
    return this.__bcKillOrig()
'''


def patches(Asm, undef):
    functions=Compiler(Asm,undef).functions(SOURCE)
    bodies={name:(args,body) for name,args,body in functions}
    wraps=[]
    for method,keep,helper in (('getBitmap','__bcGetOrig','__bcGet'), ('kill','__bcKillOrig','__bcKill')):
        args,body=bodies[helper]
        wraps.append((('display','SpriteSource'),method,keep,args,body))
    return dict(globals=tuple(f for f in functions if f[0] in ('__bcStore','__bcOldest','__bcRemove','__bcForget')),wraps=tuple(wraps))
