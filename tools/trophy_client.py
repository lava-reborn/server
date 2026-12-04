"""Reuse collection cards for search/sort and release the closed manager listener.

Every registered trophy remains in the native collection. The initial list and
mutation rebuilds remain native; no paging, limits, protocol or item-cache edits.
"""
from avm_codegen import Compiler

SOURCE = '''
def __trList(obj):
    this.__trListOrig(obj)
    this.__trRows = this.sortTrophyList_arr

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
        (('gpui', 'TrophyInterface'), 'sortBy', '__trSortOrig', '__trSort'),
        (('gpui', 'TrophyInterface'), 'search', '__trSearchOrig', '__trSearch'),
        (('core', 'player', 'TrophyManager'), 'createSession', '__trOpenOrig', '__trOpen'),
        (('core', 'player', 'TrophyManager'), 'closeSession', '__trCloseOrig', '__trClose'),
        (('core', 'player', 'TrophyManager'), 'createSessionAck', '__trSessionAckOrig', '__trSessionAck'),
        (('core', 'player', 'TrophyManager'), 'requestTrophyAck', '__trRequestAckOrig', '__trRequestAck'),
    ):
        params, body = bodies[helper]
        wraps.append((path, method, keep, params, body))
    return dict(globals=tuple(f for f in functions if f[0] == '__trIndex'), wraps=tuple(wraps))
