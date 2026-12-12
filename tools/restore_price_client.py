"""Update the existing restore button after each native repair-slot path."""
from avm_codegen import Compiler


SOURCE = '''
def __restorePrice(panel):
    item = panel.repair_slot.item_mc.item
    panel.restoreGold_btn.enabled = False
    panel.restoreGoldCost_txt.text = ""
    panel.__restoreGoldIcon._visible = True
    panel.__restoreAfroIcon._visible = False
    if not item:
        panel.restoreGoldCost_txt.text = "0"
        return
    base = item.getProp("g_restore_base")
    afro = item.getProp("a_restore_base")
    divisor = 100
    modifier = lol.core.GConstatns.gold_restore_price_mod
    if afro:
        base = afro
        divisor = 1
        modifier = 1
        panel.__restoreGoldIcon._visible = False
        panel.__restoreAfroIcon._visible = True
    factory = item.getProp("max_break_abs")
    ceiling = item.getProp("max_break_cur")
    current = item.getProp("__break")
    if not base or not factory or ceiling < 0 or ceiling >= factory:
        return
    if current < 0 or current > ceiling:
        return
    if current != ceiling and not (current == 0 and ceiling == 1):
        return
    price = Math.max(1, Math.round(base * modifier * (factory - ceiling) / factory))
    panel.restoreGoldCost_txt.text = String(price / divisor)
    panel.restoreGold_btn.enabled = True

def __restoreInit():
    this.__restoreInitOrig()
    _global.__restorePrice(this)

def __restoreCount():
    this.__restoreCountOrig()
    _global.__restorePrice(this)

def __restoreDoubleClick():
    this.__restoreDoubleClickOrig()
    _global.__restorePrice(this)

def __restoreDrop():
    this.__restoreDropOrig()
    _global.__restorePrice(this)
'''


def patches(Asm, undef):
    functions = Compiler(Asm, undef).functions(SOURCE)
    bodies = {name: (params, body) for name, params, body in functions}
    wraps = []
    for method, keep, helper in (
        ('init', '__restoreInitOrig', '__restoreInit'),
        ('repairCostCount', '__restoreCountOrig', '__restoreCount'),
        ('onDoubleClick', '__restoreDoubleClickOrig', '__restoreDoubleClick'),
        ('drop', '__restoreDropOrig', '__restoreDrop'),
    ):
        params, body = bodies[helper]
        wraps.append((('gpui', 'RepairInterface'), method, keep, params, body))
    return dict(globals=[(name, params, body) for name, params, body in functions
                         if name == '__restorePrice'], wraps=tuple(wraps))


def artwork(tags):
    """Switch between the repair window's native A/G icons, without redrawing art."""
    import struct
    import widescreen as w

    # Verified native repairInterface (653): Afro sprite 99, gold sprite 102.
    # The gold restoration icon is depth 135, beside restoreGoldCost_txt.
    out = []
    for code, payload, long_header in tags:
        if code != 39 or struct.unpack_from('<H', payload)[0] != 653:
            out.append((code, payload, long_header))
            continue
        if b'restoreGoldCost_txt\0' not in payload:
            raise ValueError('Unexpected native repair interface')
        children = w.split_tags(b'\x08\0\0\0\0\0' + payload[4:])
        icons = [p for c, p, _ in children if c == 26 and
                 struct.unpack_from('<H', p, 1)[0] == 135]
        if len(icons) != 1 or icons[0][0] not in (6, 38) or struct.unpack_from('<H', icons[0], 3)[0] != 102:
            raise ValueError('Unexpected restoration currency icon')
        gold = icons[0]
        if gold[0] == 38:
            if not gold.endswith(b'__restoreGoldIcon\0'):
                raise ValueError('Unexpected named restoration icon')
            gold = gold[:-len(b'__restoreGoldIcon\0')]
        gold = bytes([38]) + gold[1:] + b'__restoreGoldIcon\0'
        afro = bytes([38]) + struct.pack('<HH', 136, 99) + icons[0][5:]
        if icons[0][0] == 38:
            afro = afro[:-len(b'__restoreGoldIcon\0')]
        afro += b'__restoreAfroIcon\0'
        if any(c == 26 and struct.unpack_from('<H', p, 1)[0] == 136
               and not p.endswith(b'__restoreAfroIcon\0') for c, p, _ in children):
            raise ValueError('Restoration icon depth already occupied')
        patched = []
        for c, p, h in children:
            depth = struct.unpack_from('<H', p, 1)[0] if c == 26 else None
            if depth == 136:
                continue
            if depth == 135:
                patched.extend(((26, gold, False), (26, afro, False)))
            else:
                patched.append((c, p, h))
        out.append((code, payload[:4] + w.join_tags(b'', patched), long_header))
    return out
