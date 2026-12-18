"""Execute quick-heal AVM1 against mixed inventories and room war changes.

Owner update: medicine category depends only on room war, not a personal
hit deadline. Both resource wrappers use the same selector.
"""
import os
import sys
from types import SimpleNamespace as NS
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
import widescreen as w
from testkit import check, fails
from avm_test import Arr, execute  # noqa: E402

class Item:

    def __init__(self, name, amount, cost, **extra):
        self.name = name
        self.inited = extra.pop('inited', True)
        self.rootID = 2
        self.props = dict(max_h_rest=amount, max_st_rest=amount, heal_cost=cost, use_count=1, _effects=[])
        self.props.update(extra)

    def getProp(self, key):
        return self.props.get(key, 0)

def run(entries, bag, war, array='healArr', max_ap=100, location=None, now_ms=0,
        health=30, stamina=20, premium=0, medicine=0, hands=()):
    gamer = NS(apManager=NS(maxAP=max_ap), premium=premium, attributes=NS(
        skillArray=[None, None, NS(level=medicine)],
        health=health, maxHealth=100, stamina=stamina, maxStamina=100))
    master = NS(currentLocation=location or NS(warStatus=war), gamer=gamer)
    global_obj = NS(lol=NS(core=NS(Master=NS(getInstance=lambda: master),
                                    objects=NS(Item=NS(HEAL_ITEM=2)))))
    primary, secondary = (list(hands) + [None, None])[:2]
    equip = NS(bag=NS(getItemsByRoot=lambda root: Arr(i for i in bag if i.rootID == root)),
               primary=NS(item=primary), secondary=NS(item=secondary))
    # UI lists and live inventory may diverge during a loot transfer.
    original_array = [dict(item=i) for i in entries]
    setattr(equip, array, original_array)
    sent = []
    original = '__quickHealOrig' if array == 'healArr' else '__quickEatOrig'
    setattr(equip, original, lambda: sent.append(getattr(equip, array)[0]['item'].name))
    env = {'this': equip, '_global': global_obj}
    env['__quickMedPick'] = lambda equip, resource: execute(w.fn_quick_med_pick().assemble(),
        dict(equip=equip, resource=resource, _global=global_obj, Number=float))
    execute(w.fn_quick_med_use(array, original).assemble(), env)
    assert getattr(equip, array) is original_array, 'original arrays must be restored'
    return sent
peace = Item('peace', 500, 0)
combat = Item('combat', 150, 6)
for array in ('healArr', 'eatArr'):
    for war in (False, True):
        basic = Item('basic', 100, 9 if war else 0)
        bandage = Item('bandage', 490, 21 if war else 0, need_skills=[0, 0, 8])
        for skill, expected in ((7, 'basic'), (8, 'bandage')):
            check(f'{array} ordinary medicine {skill} war={war}',
                  run([basic, bandage], [basic, bandage], war, array=array, medicine=skill),
                  [expected])
    for level in range(0, 11, 2):
        kits = [Item('P', 1035, 20, premium=1, use_count=5,
                     need_skills=[None, None, level] if level else None) for _ in range(20)]
        for status, skill in ((0, 10), (1, level), (2, max(0, level-1)), (2, 10)):
            expected = 'P' if status and skill >= level else 'combat'
            check(f'{array} P requirement {level}, status {status}, medicine {skill}',
                  run([combat] + kits, kits, True, array=array, premium=status, medicine=skill, hands=[combat]),
                  [expected])
buff = Item('buff', 1000, 0, bonus_act_time=300)
check('room war selects battle medicine even before personal damage', run([peace, combat, buff], [peace, combat, buff], True), ['combat'])
check('peace prefers ordinary medicine in the bag', run([peace, combat, buff], [peace, combat, buff], False), ['peace'])
check('peace bag medicine beats stronger hand medicine', run([peace], [peace], False, hands=[Item('hand', 900, 0)]), ['peace'])
check('peace falls back to battle medicine when no ordinary one exists', run([combat], [combat], False), ['combat'])
check('ordinary medicine is excluded in a room at war', run([peace], [peace], True), [])
check('buffs alone cause no automatic use', run([buff], [buff], False), [])
# HealItem stores effects in _effects, not the original wire field.
effect = Item('effect', 999, 4)
effect.props['_effects'] = [1]
check('client effect property excluded', run([effect, combat], [effect, combat], True), ['combat'])
check('too expensive battle item is skipped', run([combat], [combat], True, max_ap=5), [])
check('strongest eligible medicine is selected', run([combat], [combat], True, hands=[Item('strong', 200, 8)]), ['strong'])
check('empty inventory is safe', run([], [], False), [])
check('stamina hotkey uses the same filtering', run([peace, combat, buff], [peace, combat, buff], True, array='eatArr'), ['combat'])

hp_med = Item('hp', 500, 0, max_st_rest=9)
sp_med = Item('stamina', 20, 0, max_st_rest=100)
for entries in ([hp_med, sp_med], [sp_med, hp_med]):
    for hp in (30, 100):
        check('stamina selection uses numeric stamina restoration regardless of HP or item order',
              run(entries, entries, False, array='eatArr', health=hp), ['stamina'])
    check('health selection still uses health restoration from mixed medicines',
          run(entries, entries, False), ['hp'])
hp_only = Item('hp-only', 500, 0, max_st_rest=0)
check('stamina request never consumes a medicine that restores only HP',
      run([hp_only], [hp_only], False, array='eatArr'), [])


drink = Item('drink', 10, 0, max_st_rest=190)
food = Item('food', 90, 0, max_st_rest=10)
locked = Item('locked', 490, 0, max_st_rest=10, need_skills=[0, 0, 8])
battle_gold = Item('battle G', 980, 23, max_st_rest=1470, g_cost=5)
peace_gold = Item('peace G', 980, 0, max_st_rest=1000, g_cost=31)
check('no stamina drink or battle G for HP when skill blocks the food',
      run([locked, drink, battle_gold], [locked, drink, battle_gold], False), [])
check('food is not a substitute for a stamina item', run([food], [food], False, array='eatArr'), [])
check('full skill enables real HP kit', run([locked, drink], [locked, drink], False, medicine=8), ['locked'])
check('a late loot index cannot hide the live HP kit or select a stale one',
      run([peace_gold], [food], False), ['food'])
check('a newly picked up stamina kit works before the index is sorted',
      run([], [drink], False, array='eatArr'), ['drink'])
check('missing item details are never used', run([], [Item('loading', 400, 0, inited=False)], False), [])
check('a held HP kit remains available', run([], [drink], False, hands=[food]), ['food'])
for key, regular in (('healArr', food), ('eatArr', drink)):
    check('ordinary medicine before G ' + key, run([], [peace_gold, regular], False, array=key), [regular.name])
    check('combined G is eligible for either resource ' + key, run([], [peace_gold], False, array=key), ['peace G'])
    check('battle A before G ' + key, run([], [battle_gold, combat], True, array=key), ['combat'])
    check('battle G still works in combat ' + key, run([], [battle_gold], True, array=key), ['battle G'])

# Exercise the native F entry point before and after the deferred button refresh.
def press_f(bag, enabled=False, war=False, stamina=20, hands=(), **kw):
    sent = []
    def eat():
        if stamina < 100:
            sent.extend(run([], bag, war, array='eatArr', hands=hands, stamina=stamina, **kw))
    panel = NS(eat_btn=NS(enabled=enabled), equipment=NS(), eat=eat,
               gamer=NS(attributes=NS(stamina=stamina, maxStamina=100)))
    panel.__staminaKeyOrig = lambda: eat() if enabled else None
    execute(w.fn_stamina_key().assemble(), {'this': panel})
    return sent

for enabled in (False, True):
    for war in (False, True):
        for amount in (95, 195, 295, 395, 500, 750):
            afro = Item('A', 10, 12, max_st_rest=amount, g_cost='0')
            tag = f'F {amount} enabled={enabled} war={war}'
            for slots in ([], [afro], [food, afro]):
                bag = [food, battle_gold] + ([] if slots else [afro])
                check(tag + ' hands=' + str(len(slots)), press_f(bag, enabled, war, hands=slots), ['A'])
        check(tag + ' ordinary', press_f([afro, drink], enabled, war), ['A' if war else 'drink'])
        check(tag + ' G only', press_f([battle_gold], enabled, war), ['battle G'] if war else [])
        check(tag + ' full', press_f([afro], enabled, war, stamina=100), [])
        check(tag + ' empty', press_f([], enabled, war), [])
        check(tag + ' low AP', press_f([afro], enabled, war, max_ap=1), [] if war else ['A'])
        for bad in (Item('empty', 400, 0, use_count=0), Item('buff', 200, 0, bonus_act_time=30),
                    Item('locked', 200, 0, need_skills=[0, 0, 8]), Item('P', 200, 6, premium=1), food):
            check(tag + ' skip ' + bad.name, press_f([bad, afro], enabled, war), ['A'])

# A stale deadline from an older client patch must not affect either key.
location = NS(warStatus=True, __quickMedUntil=16000)
for array in ('healArr', 'eatArr'):
    check('room war selects battle medicine',
          run([peace, combat], [peace, combat], True, array=array, location=location, now_ms=1000), ['combat'])
    location.warStatus = False
    check('room peace immediately selects ordinary medicine while standing still',
          run([peace, combat], [peace, combat], False, array=array, location=location, now_ms=1001), ['peace'])
    check('battle medicine remains available in peace without ordinary medicine',
          run([combat], [combat], False, array=array, location=location, now_ms=1001), ['combat'])
    location.warStatus = True

check('both wrappers included in client injection', all((n.encode() in w.injected() for n in ('__quickHealOrig', '__quickEatOrig', '__quickMedPick'))), True)
# Cross-check client filtering against the effective server catalogue.
if os.environ.get('LAVA_RES'):
    import items
    mismatch = []
    categories = []
    for t, (root, name) in items.catalogue().items():
        if root != items.HEAL:
            continue
        p = items.params_of(t)
        if name.startswith(('Med_Battle_', 'Med_Pacific_')):
            if bool(p.get('heal_cost')) != name.startswith('Med_Battle_'):
                categories.append(t)
        if not items.stimulant_unavailable(t):
            continue
        obj = Item.__new__(Item)
        obj.name = str(t)
        obj.inited, obj.rootID = True, root
        obj.props = dict(p, use_count=1, _effects=p.get('effects', []))
        for war in (False, True):
            if run([obj], [obj], war):
                mismatch.append((t, war))
    check('client skips every stimulant currently blocked by server', mismatch, [])
    check('battle/peace category agrees with all current medical item data', categories, [])
empty = Item('empty', 1000, 6)
empty.props['use_count'] = 0
check('empty doses never block the next eligible medicine', run([empty, combat], [empty, combat], True), ['combat'])
if fails:
    print('\n'.join(fails))
    sys.exit(1)
