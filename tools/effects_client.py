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
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    _name, params, body = functions[0]
    _panel_name, panel_params, panel_body = functions[1]
    _buff_name, buff_params, buff_body = functions[2]
    return dict(globals=(), wraps=(
        (('core', 'effects', 'EffectManager'), 'e_list',
         '__effectSceneListOrig', params, body),
        (('gpui', 'LocationInterface'), 'effectsUpdate',
         '__effectPanelUpdateOrig', panel_params, panel_body),
        (('core', 'effects', 'Effect'), 'isBuff',
         '__effectIsBuffOrig', buff_params, buff_body),
    ))
