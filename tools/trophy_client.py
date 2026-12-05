"""Reuse trophy cards and release retired views before rebuilds or closing.

Every registered trophy remains in the native collection. The initial list and
mutation rebuilds remain native; no paging, limits, protocol or item-cache edits.
"""
from avm_codegen import Compiler

SOURCE = '''
def __trDetachCard(card):
    if not card or card.__trReleased:
        return False
    card.__trReleased = True
    if card.item:
        card.item.removeEventListener("itemUpdate", card)
    if card.clickTimer:
        card.clickTimer.Clear()
    card.clickTimer = None
    # Retired GPUI doLater work must not reattach ScrollPan listeners.
    card.onEnterFrame = None
    card.onMouseMove = None
    card.methodTable = None
    card.__methodTable = None
    return True

def __trReleaseCard(card):
    if _global.__trDetachCard(card):
        card.kill()

def __trReleaseRows(owner):
    rows = owner.__trRows
    if rows == None:
        rows = owner.sortTrophyList_arr
    i = 0
    while rows and i < len(rows):
        _global.__trReleaseCard(rows[i].trophy_mc)
        i = i + 1
    owner.__trRows = None
    owner.sortTrophyList_arr = None

def __trReleasePublic(owner):
    slots = owner.publicTrophyList_arr
    i = 0
    while slots and i < len(slots):
        _global.__trReleaseCard(slots[i].item_mc)
        i = i + 1
    owner.publicTrophyList_arr = None

def __trList(obj):
    if this.__trPanelClosed:
        return
    _global.__trReleaseRows(this)
    this.__trListOrig(obj)
    this.__trRows = this.sortTrophyList_arr

def __trPublic(obj):
    if this.__trPanelClosed:
        return
    _global.__trReleasePublic(this)
    result = this.__trPublicOrig(obj)
    slots = this.publicTrophyList_arr
    i = 0
    while slots and i < len(slots):
        slots[i].__trTrophySlot = True
        i = i + 1
    return result

def __trRemovePublicItem():
    if this.__trTrophySlot:
        # Drag/drop replaces a slot before the next full public-list refresh.
        # Native removeItem still kills the card and removes the clip itself.
        _global.__trDetachCard(this.item_mc)
    return this.__trSlotRemoveOrig()

def __trPanelKill():
    if this.__trPanelClosed:
        return
    this.__trPanelClosed = True
    _global.__trReleaseRows(this)
    _global.__trReleasePublic(this)
    panes = [this.trophyListPan, this.publicListPan]
    i = 0
    while i < len(panes):
        pane = panes[i]
        if pane:
            # Native ScrollPan owns a Mouse listener and delayed init work.
            pane.onEnterFrame = None
            pane.methodTable = None
            pane.__methodTable = None
            pane.kill()
        i = i + 1
    return this.__trKillOrig()

def __trIndex(owner):
    if owner.__trRows == None:
        owner.setTrophyList()
    rows = owner.__trRows
    owner.sortTrophyList_arr = rows.slice()
    i = 0
    while i < len(rows):
        row = rows[i]
        item = row.trophy_mc.item
        row.type = item.getProp("name")
        row.v_name = item.getProp("v_name")
        row.v_lvl = item.getProp("v_lvl")
        row.time = item.getProp("time")
        row.search = String(row.type) + String(row.v_lvl) + String(row.v_name) + String(item.getProp("v_clan"))
        i = i + 1

def __trSort(obj, sort):
    if this.__trPanelClosed:
        return
    _global.__trIndex(this)
    field = sort
    if not field:
        field = obj.target.data
    this.sortTrophyList_arr.sortOn(field)
    i = 0
    x = 0
    y = 0
    while i < len(this.sortTrophyList_arr):
        card = this.sortTrophyList_arr[i].trophy_mc
        card._visible = True
        card._x = x * 170
        card._y = y * 85
        if x < 2:
            x = x + 1
        else:
            x = 0
            y = y + 1
        i = i + 1
    this.trophyListPan.chekSize()
    this.unselect()

def __trSearch():
    if this.__trPanelClosed:
        return
    text = this.search_txt.text.toUpperCase()
    this.cancelSearch_btn._visible = len(text) > 1
    _global.__trIndex(this)
    i = 0
    x = 0
    y = 0
    while i < len(this.sortTrophyList_arr):
        row = this.sortTrophyList_arr[i]
        card = row.trophy_mc
        if String(row.search).toUpperCase().indexOf(text) >= 0:
            card._visible = True
            card._x = x * 170
            card._y = y * 85
            if x < 2:
                x = x + 1
            else:
                x = 0
                y = y + 1
        else:
            card._visible = False
            card._x = 0
            card._y = 0
        i = i + 1
    this.trophyListPan.chekSize()
    this.unselect()

def __trOpen():
    # Native LEventDispatcher removes a duplicate before adding it. A manager
    # can be reopened, while each ordinary window still creates its own one.
    this.__trClosed = False
    this.XMC.addEventListener("ss_upd", this, this.ss_upd)
    return this.__trOpenOrig()

def __trClose():
    this.__trClosed = True
    this.XMC.removeEventListener("ss_upd", this, this.ss_upd)
    return this.__trCloseOrig()

def __trSessionAck(obj):
    # Consume the ordinary queued ACK, but do not start a closed window's
    # collection request. Removing a FIFO callback would misroute its reply.
    if this.__trClosed:
        return
    return this.__trSessionAckOrig(obj)

def __trRequestAck(obj):
    if this.__trClosed:
        return
    return this.__trRequestAckOrig(obj)
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for path, method, keep, helper in (
        (('gpui', 'TrophyInterface'), 'setTrophyList', '__trListOrig', '__trList'),
        (('gpui', 'TrophyInterface'), 'setPublicTrophyList', '__trPublicOrig', '__trPublic'),
        (('gpui', 'TrophyInterface'), 'kill', '__trKillOrig', '__trPanelKill'),
        (('gpui', 'SlotPan'), 'removeItem', '__trSlotRemoveOrig', '__trRemovePublicItem'),
        (('gpui', 'TrophyInterface'), 'sortBy', '__trSortOrig', '__trSort'),
        (('gpui', 'TrophyInterface'), 'search', '__trSearchOrig', '__trSearch'),
        (('core', 'player', 'TrophyManager'), 'createSession', '__trOpenOrig', '__trOpen'),
        (('core', 'player', 'TrophyManager'), 'closeSession', '__trCloseOrig', '__trClose'),
        (('core', 'player', 'TrophyManager'), 'createSessionAck', '__trSessionAckOrig', '__trSessionAck'),
        (('core', 'player', 'TrophyManager'), 'requestTrophyAck', '__trRequestAckOrig', '__trRequestAck'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    helpers = ('__trIndex', '__trDetachCard', '__trReleaseCard', '__trReleaseRows', '__trReleasePublic')
    return dict(globals=tuple(f for f in functions if f[0] in helpers), wraps=tuple(wraps))
