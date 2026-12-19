"""Keep the native firearm report scoped to one shooter's trigger pull.

Location's native damage buffer belongs to the victim, not the attack. A
missed aim packet (joining a room mid-burst), a final miss or collateral
hit can leave it uncleared and attribute earlier damage to another gun.
Only reporting buffers change; server damage and FireEvents stay native.
"""
from avm_codegen import Compiler

SOURCE = '''
def __reportAim(obj):
    id = obj.param.id
    if not id:
        id = lol.core.player.Gamer.ID
    walker = this.getWalker(id)
    if walker:
        walker.__reportBurst = {"active":True}
    this.__reportAimOrig(obj)

def __reportShot(obj):
    id = obj.param.id
    if not id:
        id = lol.core.player.Gamer.ID
    walker = this.getWalker(id)
    if obj.param.status and walker and (obj.param.num_shots or not walker.__reportBurst):
        count = obj.param.num_shots or 1
        walker.__reportBurst = {"active":True}
        walker.numOfShot = count
        walker.currNumOfShot = count
    this.__reportShotOrig(obj)

def __reportHit(obj):
    event = this.curFireEvent
    this.__reportHitOrig(obj)
    if not event:
        return
    gunner = this.getWalker(event.gunnerID)
    id = obj.param.target
    if not id:
        id = lol.core.player.Gamer.ID
    victim = this.getWalker(id)
    if gunner and victim:
        if not gunner.__reportBurst:
            gunner.__reportBurst = {"active":True}
        row = gunner.__reportBurst[id]
        if not row:
            row = {"hp":0, "sp":0, "critical":False}
            gunner.__reportBurst[id] = row
        if obj.param.dmg:
            row.hp = row.hp + obj.param.dmg
        if obj.param.sdmg:
            row.sp = row.sp + obj.param.sdmg
        if obj.param.crit:
            row.critical = True
        victim.damage = 0
        victim.sdamage = 0

def __reportEnd(id):
    gunner = this.getWalker(id)
    if not gunner:
        return
    burst = gunner.__reportBurst
    gunner.__reportBurst = None
    if not burst:
        return
    row = burst[gunner.targetID]
    victim = this.getWalker(gunner.targetID)
    if not row or not victim or not this.curFireEvent:
        return
    victim.damage = row.hp
    victim.sdamage = row.sp
    hits = this.curFireEvent.hits
    # Native endOfShot reads hits[0] even when a bullet first crossed a
    # different body or a wall. Pair the displayed damage with its target.
    this.curFireEvent.hits = [{"critical":row.critical}]
    this.__reportEndOrig(id)
    this.curFireEvent.hits = hits
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    methods = (('faAim', '__reportAim', '__reportAimOrig'),
               ('faShot', '__reportShot', '__reportShotOrig'),
               ('faHit', '__reportHit', '__reportHitOrig'),
               ('endOfShot', '__reportEnd', '__reportEndOrig'))
    return dict(globals=functions, wraps=tuple(
        (('core', 'location', 'Location'), method, original, params, body)
        for method, name, original in methods
        for function, params, body in functions if function == name))
