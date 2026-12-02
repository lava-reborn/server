"""Raw quest XP notifications; ordinary combat bonus messages stay native."""
from avm_codegen import Compiler


SOURCE = """
def __questXPInfo(obj):
    previous = _global.__questXPPlain
    previous_hold = _global.__questXPHold
    _global.__questXPPlain = obj.param.quest_xp == 1
    if _global.__questXPPlain:
        skills = []
        specs = []
        i = 0
        while i < this.skillNumber:
            value = this["skill" + i]
            skills[i] = [value.value, value.xp_skills, value.xp_max_skills]
            i = i + 1
        i = 0
        while i < this.specNumber:
            value = this["spec" + i]
            specs[i] = [value.value, value.xp_specs, value.xp_max_specs]
            i = i + 1
        # Native setters compare remainders only and may emit no XP event
        # when a level-up leaves less XP than before. Publish one full delta
        # after rp_info has updated levels, remainders and thresholds.
        _global.__questXPHold = True
    this.__questXPInfoOrig(obj)
    if _global.__questXPPlain:
        _global.__questXPHold = False
        i = 0
        while i < this.skillNumber:
            before = skills[i]
            value = this["skill" + i]
            if before[1] != undefined and before[2] > 0:
                gained = value.xp_skills - before[1]
                level = before[0]
                threshold = before[2]
                while level < value.value:
                    gained = gained + threshold
                    threshold = threshold * 2
                    level = level + 1
                if gained > 0:
                    this.dispatchEvent({"type":lol.core.player.PersAttributes.INCREASE_SKILL, "id":i, "value":gained})
            i = i + 1
        i = 0
        while i < this.specNumber:
            before = specs[i]
            value = this["spec" + i]
            if before[0] >= 0 and before[1] != undefined and before[2] > 0:
                gained = value.xp_specs - before[1]
                level = before[0]
                threshold = before[2]
                while level < value.value:
                    gained = gained + threshold
                    threshold = threshold * 8
                    level = level + 1
                if gained > 0:
                    this.dispatchEvent({"type":lol.core.player.PersAttributes.INCREASE_SPEC, "id":i, "value":gained})
            i = i + 1
    _global.__questXPHold = previous_hold
    _global.__questXPPlain = previous

def __questXPSkill(obj):
    if not _global.__questXPHold:
        this.__questXPSkillOrig(obj)

def __questXPSpec(obj):
    if not _global.__questXPHold:
        this.__questXPSpecOrig(obj)

def __questXPBonus(value):
    if _global.__questXPPlain:
        return [value, 0]
    return this.__questXPBonusOrig(value)

def __questXPWarState():
    if _global.__questXPPlain:
        # Pay the quest message now, outside a mixed combat XP queue.
        return False
    return this.__questXPWarStateOrig()
"""


def patches(Asm, undef):
    bodies = {name: (params, body) for name, params, body in Compiler(Asm, undef).functions(SOURCE)}
    wraps = []
    for path, method, keep, helper in (
        (('core', 'player', 'PersAttributes'), 'rp_info', '__questXPInfoOrig', '__questXPInfo'),
        (('core', 'player', 'PersAttributes'), 'increase_skill_func', '__questXPSkillOrig', '__questXPSkill'),
        (('core', 'player', 'PersAttributes'), 'increase_spec_func', '__questXPSpecOrig', '__questXPSpec'),
        (('services', 'SpecSkillMessages'), 'getRealAndBonus', '__questXPBonusOrig', '__questXPBonus'),
        (('services', 'SpecSkillMessages'), 'warState', '__questXPWarStateOrig', '__questXPWarState'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(wraps=tuple(wraps))
