"""Configurable loot shortcut using the native settings and modal filters."""
from avm_codegen import Compiler

SOURCE = '''
def __lootDefaults():
    this.__lootDefaultsOrig()
    this.hotKeyArr["LOOT_TAKE_ALL"] = {"keyCode":[69], "keyCode1":[69], "focus":True, "title":"Добыча", "about":"Взять всё из мешка"}

def __lootFilters():
    this.__lootFiltersOrig()
    this.lootArr.push("LOOT_TAKE_ALL")

def __lootInit():
    this.__lootInitOrig()
    lol.core.SceneShifter.hotKeyManager.addEventListener("LOOT_TAKE_ALL", this, _global.__lootTakeKey)

def __lootTakeKey():
    keys = lol.core.SceneShifter.hotKeyManager
    if keys.enabled and keys.checkFilter("loot") and this.loot and this.loot.status:
        this.transferAll()

def __lootKill():
    lol.core.SceneShifter.hotKeyManager.removeEventListener("LOOT_TAKE_ALL", this, _global.__lootTakeKey)
    if this.loot:
        this.loot.removeEventListener("transferAll", this, this.transferAllOk)
    this.__lootKillOrig()

def __lootTransferAll():
    if this.__lootTakePending or not this.status:
        return
    message = new(lol.server.mess.CSM_SSUpdate, lol.core.player.Loot.UPD_GET_ALL, new(lol.data.BigUINT, new(lol.data.BigUINTCluster, 0)))
    if this.XMC.Send(message):
        this.__lootTakePending = True
        lol.server.XMLCCallStack.addCall("cmdAck", this, this.allTranferAck)

def __lootTransferAck(obj):
    this.__lootTakePending = False
    this.__lootTransferAckOrig(obj)

def __ownLoot(obj):
    p = obj.param
    if not this.__ownBags:
        this.__ownBags = {}
    i = 0
    while p.own_hex and i < p.own_hex.length:
        pos = p.own_hex[i]
        this.__ownBags[pos] = True
        this.dispatchEvent({"type":"markBag", "pos":pos})
        i = i + 1
    i = 0
    while p.unown_hex and i < p.unown_hex.length:
        pos = p.unown_hex[i]
        this.__ownBags[pos] = False
        this.dispatchEvent({"type":"markBag", "pos":pos})
        i = i + 1
    if p.s_status == 0:
        i = 0
        while p.hex and i < p.hex.length:
            this.__ownBags[p.hex[i]] = False
            i = i + 1
    this.__ownLootOrig(obj)

def __ownBagsInit():
    if not this.currentLocation.__ownBags:
        this.currentLocation.__ownBags = {}
    this.currentLocation.addEventListener("markBag", this, _global.__ownBagMark)
    this.__ownBagsInitOrig()

def __ownBagAdded(obj):
    this.__ownBagAddedOrig(obj)
    _global.__ownBagMark.apply(this, [obj])

def __ownBagMark(obj):
    i = 0
    while this.lootBagList and i < this.lootBagList.length:
        bag = this.lootBagList[i]
        if bag.pos == obj.pos:
            own = this.currentLocation.__ownBags[obj.pos] == True
            if bag.__ownMark != own:
                bag.__ownMark = own
                if own:
                    bag.filters = [new(flash.filters.GlowFilter, 0x80D060, 9 / 10, 7, 7, 2, 1, False, False)]
                else:
                    bag.filters = []
            return
        i = i + 1

def __ownBagsKill():
    this.currentLocation.removeEventListener("markBag", this, _global.__ownBagMark)
    this.__ownBagsKillOrig()
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('services', 'HotKeyManager'), 'createDefaultArr', '__lootDefaultsOrig', '__lootDefaults'),
        (('services', 'HotKeyFilter'), 'createFilterArr', '__lootFiltersOrig', '__lootFilters'),
        (('gpui', 'LootInterface'), 'init', '__lootInitOrig', '__lootInit'),
        (('gpui', 'LootInterface'), 'kill', '__lootKillOrig', '__lootKill'),
        (('core', 'player', 'Loot'), 'transferAll', '__lootTransferAllOrig', '__lootTransferAll'),
        (('core', 'player', 'Loot'), 'allTranferAck', '__lootTransferAckOrig', '__lootTransferAck'),
        (('core', 'location', 'Location'), 'ss_loot', '__ownLootOrig', '__ownLoot'),
        (('core', 'location', 'DisplayLocScene'), 'initBags', '__ownBagsInitOrig', '__ownBagsInit'),
        (('core', 'location', 'DisplayLocScene'), 'addBag', '__ownBagAddedOrig', '__ownBagAdded'),
        (('core', 'location', 'DisplayLocScene'), 'kill', '__ownBagsKillOrig', '__ownBagsKill'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=functions, wraps=tuple(wraps))
