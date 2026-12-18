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
        this.cont_mc.gotoAndStop(frame)
        _global.__bcClock = _global.__bcClock + 1
        entry.__bcUsed = _global.__bcClock
        return entry.bitmap
    bitmap = this.__bcGetOrig(frame)
    if not bitmap:
        return bitmap
    size = bitmap.width * bitmap.height * 4
    if size <= 0 or size > 16777216:
        return bitmap
    _global.__bcStore(this, frame, bitmap, size)
    return bitmap

def __bcStore(owner, frame, bitmap, size):
    if not _global.__bcFrames:
        _global.__bcFrames = []
        _global.__bcBytes = 0
        _global.__bcClock = 0
    rows = _global.__bcFrames
    while len(rows) >= 256 or _global.__bcBytes + size > 16777216:
        # A preloaded static prop can be attached without caching it. Once
        # full, don't flush animation frames just to admit one-use scenery.
        if (owner.cont_mc._totalframes == 1 and owner.sourceURL
                and owner.sourceURL.indexOf("/locations/libs/sprite/") >= 0
                and owner.sourceURL.indexOf(".png.swf") >= 0):
            return
        oldest = 0
        i = 1
        while i < len(rows):
            if rows[i].entry.__bcUsed < rows[oldest].entry.__bcUsed:
                oldest = i
            i = i + 1
        _global.__bcRemove(oldest)
    entry = owner.frame_arr[frame]
    _global.__bcClock = _global.__bcClock + 1
    entry.bitmap = bitmap
    entry.__bcUsed = _global.__bcClock
    if not owner.__bcSlots:
        owner.__bcSlots = []
    slots = owner.__bcSlots
    rows.push({"owner":owner, "entry":entry, "size":size, "slot":len(slots)})
    slots.push(len(rows) - 1)
    _global.__bcBytes = _global.__bcBytes + size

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
        tail.owner.__bcSlots[tail.slot] = index
    row.entry.bitmap = None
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
    return dict(globals=tuple(f for f in functions if f[0] in ('__bcStore','__bcRemove','__bcForget')),wraps=tuple(wraps))
