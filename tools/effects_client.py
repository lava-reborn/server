"""Keep effect metadata live and respect the saved panel visibility."""
from avm_codegen import Compiler

SOURCE = '''
def __effectSceneList(obj):
    # EffectsFactory survives scene changes; its prototypes retain the first
    # manager. Rebind before cloning so late e_si/e_di reach the live scene.
    if this.isGamer and obj.param.mobi_id == this.mobID:
        types = obj.param.effects
        i = 0
        while types and i < len(types):
            proto = lol.core.effects.EffectsFactory.fxStore[types[i]]
            if proto:
                proto._em = this
            i = i + 1
    return this.__effectSceneListOrig(obj)

def __effectPanelUpdate():
    # EffectsPan already restores FX_PAN_OPEN and its manual button saves it.
    # NEED_OPEN_FXPAN must not undo the player's choice on scene entry.
    return

def __effectIsBuff():
    # Boss restrictions are debuffs with no combat-stat penalties.
    if this.typeID == 200002 or this.typeID == 200003:
        return False
    return this.__effectIsBuffOrig()

def __effectClone(obj):
    this.__effectCloneOrig(obj)
    # Native clone checks truthiness, losing a zero multiplier (icicle).
    if obj.pl_exp != None and obj.pl_exp == 0:
        this._player_exp = 0
    elif obj.player_exp != None and obj.player_exp == 0:
        this._player_exp = 0

def __effectSendCall():
    # The global map filters out e_get_di. Counting those as sent fills
    # all five slots permanently. The next local list requests fresh times.
    factory = lol.core.effects.EffectsFactory
    queue = factory.callStack
    while len(queue) and factory.callCount < factory.packageLength:
        # Send can synchronously dispatch onSend to other listeners.
        message = queue.shift()
        factory.callCount = factory.callCount + 1
        if factory._ref.XMC.Send(message):
            return
        factory.callCount = factory.callCount - 1
        if message.name != "e_get_di":
            # Resume the static request when the scene filter changes.
            queue.unshift(message)
            return
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    handlers = {name: (params, body) for name, params, body in functions}
    return dict(globals=(), send_call=handlers['__effectSendCall'][1], wraps=(
        (('core', 'effects', 'EffectManager'), 'e_list',
         '__effectSceneListOrig', *handlers['__effectSceneList']),
        (('gpui', 'LocationInterface'), 'effectsUpdate',
         '__effectPanelUpdateOrig', *handlers['__effectPanelUpdate']),
        (('core', 'effects', 'Effect'), 'isBuff',
         '__effectIsBuffOrig', *handlers['__effectIsBuff']),
        (('core', 'effects', 'Effect'), 'clone',
         '__effectCloneOrig', *handlers['__effectClone']),
    ))
