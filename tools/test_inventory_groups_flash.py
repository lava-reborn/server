"""Opt-in hidden native Flash load probe with disposable items/account only.

LAVA_GROUP_BASELINE=1 disables just visual grouping inside the probe process.
Report real elapsed loading time, card count and charge/quantity separation;
this is not a game balance or production network latency benchmark.
"""
import json
import os
from pathlib import Path

from avm_codegen import Compiler
import test_location_transition as host
import widescreen as w


SOURCE = '''
def __groupProbe(url):
    _root.tick = _root.tick + 1
    report = new(LoadVars)
    report.tick = _root.tick
    report.keys = len(Key._listeners or [])
    report.resize = len(lol.core.SceneShifter._ref.__q_resizeStage or [])
    report.chatResize = len(lol.core.SceneShifter.chat.__q_chatRes or [])
    report.state = lol.core.Master.getInstance().currentState
    master = lol.core.Master.getInstance()
    models = master.gamer.equipment.bag.getItems()
    ready = 0
    i = 0
    while i < len(models):
        item = models[i]
        if item.typeID == 6067 and item.inited and item.getProp("use_count") != None:
            ready = ready + 1
        i = i + 1
    report.ready_models = ready
    if _root.groupDone and (_root.tick == _global.__groupCloseAt or _root.tick == _global.__groupFirstClose):
        # Use the same sliding window and teardown as the inventory hotkey.
        lol.core.SceneShifter.locationScreen.equip_key()
        _root.groupClosed = True
    if _global.__groupFirstClose and _root.groupClosed and _root.tick == _global.__groupFirstClose + 3:
        _root.groupClosed = False
        _root.groupDone = None
        _root.groupStarted = None
    if _root.groupClosed:
        report.closed_views = len(_global.__igViews or [])
        report.closed_weight_timer = Boolean(_global.__igWeightTimer)
    if _root.tick >= 14 and not _root.groupStarted and ready == _global.__groupExpected and master.currentLocation.locInfo.locID and master.currentState == "loc":
        if _global.__groupBaseline:
            _global.__igKey = _global.__groupUniqueKey
        _root.groupStarted = getTimer()
        lol.core.SceneShifter.locationScreen.equip_key()
    window = lol.core.SceneShifter._ref.UIPanels.equip.instance
    # Reading SimpleWindow.content would schedule a resize from the probe.
    panel = window._content
    if window and _global.__groupFirstClose and not window.__probeRecount:
        # Simulate the pending item update between rollBottom and its first frame.
        window.__probeRecount = True
        window.doLater(_global, "__igFlushWeights")
    bag = panel.bag_mc
    if bag and bag.sortMask and not bag.__probeAll:
        # Exercise every representative regardless of the saved category.
        # Use the bag event to avoid writing the player's saved filter.
        bag.__probeAll = True
        bag.sortMask = [True,True,True,True,True,True,True,True,False,False]
        bag.resort()
        panel.changeMaskBag({"sortMask":bag.sortMask})
    if bag:
        report.cards = len(bag.itemList)
        report.queue = len(bag.itemStack)
        report.grouped = Boolean(bag.__igEnabled)
        models = lol.core.Master.getInstance().gamer.equipment.bag.getItems()
        ready = 0
        i = 0
        while i < len(models):
            item = models[i]
            if item.typeID == 6067 and item.inited and item.getProp("use_count") != None:
                ready = ready + 1
            i = i + 1
        report.models = ready
        report.other_models = len(models) - ready
        spot = {"x":0,"y":0}
        panel.localToGlobal(spot)
        # Flash centers its original stage when the game window grows.
        lol.core.SceneShifter.linkGame.globalToLocal(spot)
        report.visible = (window._visible and panel._visible and bag._visible and window._y == window.bottom
                          and spot.x >= 0 and spot.y >= 0 and spot.x < Stage.width and spot.y < Stage.height)
        if ready == _global.__groupExpected and len(bag.itemStack) == 0 and report.visible and not _root.groupDone:
            _root.groupDone = getTimer() - _root.groupStarted
        report.load_ms = _root.groupDone
        if _root.groupDone:
            first = bag.itemList[0].item_mc
            report.first_uses = first.item.getProp("use_count")
            report.first_max_uses = first.item.getProp("max_use_count")
            report.first_size = first.item.getProp("size")
            report.badge = first.__igCountLabel.value
            report.badge_visible = first.__igCountLabel._visible
            report.badge_font = first.__igCountLabel.attachText
            report.weight = panel.weightPan.curWeight
            report.native_amount = first.amount_mc.value
            if _global.__groupMixed:
                quantities = []
                separate = 0
                i = 0
                while i < len(bag.itemList):
                    card = bag.itemList[i].item_mc
                    if card.item.typeID == 3470:
                        buff = card
                    root = card.item.rootID
                    if root == 0 or root == 1 or root == 5:
                        separate = separate + 1
                    elif card.item.typeID != 6067:
                        quantities.push(String(card.item.typeID) + ":" + String(card.amount_mc.value) + ":" + String(card.__igCountLabel.value or 0))
                    i = i + 1
                report.quantities = quantities.join(";")
                report.separate_gear = separate
                if not _root.dragChecks:
                    # Release on empty bag chrome (e.g. beside the scrollbar).
                    # Exercise the native drag and target handlers, then the
                    # transfer branch of onMouseUp without moving the OS cursor.
                    cards = bag.itemList.slice()
                    _root.dragChecks = 0
                    i = 0
                    while i < len(cards):
                        card = cards[i].item_mc
                        panel.startDragNDrop({"target":bag, "item_mc":card, "item_arr":[card]})
                        if panel.ddFlag:
                            panel.dropItem({"target":bag})
                            panel.ddFlag = False
                            panel.dragItemMc.kill()
                            panel.dragItemMc.removeMovieClip()
                            panel.sendTransferToServer()
                            panel.onMouseMove = None
                            panel.outfitInterface.clearSelect()
                            if not card.blockFlag and not panel.currDDOperation and not len(panel.ddOperation_arr) and not len(panel.equipment.transferStack):
                                _root.dragChecks = _root.dragChecks + 1
                        i = i + 1
                report.drag_checks = _root.dragChecks
                if not _root.buffUsed:
                    _root.buffUsed = True
                    buff.onPressBg()
                    buff.onReleaseBg()
                    buff.onPressBg()
                    buff.onReleaseBg()
                elif not _root.buffDragged and buff.amount_mc.value == "7":
                    buff.onPressBg()
                    buff.startDragNDrop()
                    _root.buffDragged = panel.ddFlag and panel.currDDOperation.fromItem == buff.item
                    _global.__icCancelDrag(panel)
                    panel.outfitInterface.clearSelect()
                report.buff_dragged = _root.buffDragged
    report.sendAndLoad(url, report, "POST")

def __groupUniqueKey(item):
    return "i" + String(item.id)

'''


def probe(url):
    a = w.Asm()
    for name, args, body in Compiler(w.Asm, w.UNDEF).functions(SOURCE):
        a.var('_global').push(name).function(args, body).op('setmember')
    a.var('_global').push('__groupExpected', int(os.environ.get('LAVA_GROUP_ITEMS', '1000'))).op('setmember')
    a.var('_global').push('__groupBaseline', os.environ.get('LAVA_GROUP_BASELINE') == '1').op('setmember')
    a.var('_global').push('__groupMixed', os.environ.get('LAVA_GROUP_MIXED') == '1').op('setmember')
    repeat = os.environ.get('LAVA_GROUP_REPEAT') == '1'
    a.var('_global').push('__groupFirstClose', host.LAST - 16 if repeat else 0).op('setmember')
    close = host.LAST - 3 if repeat or os.environ.get('LAVA_GROUP_CLOSE') == '1' else 0
    a.var('_global').push('__groupCloseAt', close).op('setmember')
    a.push(url, 1, '__groupProbe').op('callfunc').op('pop')
    return a


def prepare(store, cid):
    import inventory
    fields = inventory.new_fields(6067)
    root = fields.pop('root')
    for i in range(int(os.environ.get('LAVA_GROUP_ITEMS', '1000'))):
        store.create_item(cid, 6067, root, **dict(fields, use_count=(1, 3, 5)[i % 3]))
    if os.environ.get('LAVA_GROUP_MIXED') == '1':
        for type_id, counts in ((6043, (3, 5)), (3112, (1,) * 7), (3470, (1,) * 8),
                                (2258, (7, 100, 3)), (6097, (7, 100, 3))):
            state = inventory.new_fields(type_id)
            kind = state.pop('root')
            for count in counts:
                store.create_item(cid, type_id, kind, **dict(state, count=count))
        for type_id in (25566, 11289, 3577):
            state = inventory.new_fields(type_id)
            kind = state.pop('root')
            for _ in range(2):
                store.create_item(cid, type_id, kind, **state)


def main():
    if not host.PLAYER or os.name != 'nt':
        print('SKIP: set LAVA_FLASH_PLAYER and LAVA_RES on Windows')
        return
    baseline = os.environ.get('LAVA_GROUP_BASELINE') == '1'
    expected = int(os.environ.get('LAVA_GROUP_ITEMS', '1000'))
    mixed = os.environ.get('LAVA_GROUP_MIXED') == '1'
    assert not (mixed and baseline), 'The mixed regression requires grouping'
    host.probe, host.resize = probe, lambda *args: None
    host.RESIZE_AT = 9999
    host.LAST = int(os.environ.get('LAVA_GROUP_TICKS', str(max(35, expected // 20 + 30))))
    repeat = os.environ.get('LAVA_GROUP_REPEAT') == '1'
    if repeat:
        host.LAST += 13
    host.RUN_TIMEOUT = host.LAST + 40
    rows = host.run(True, prepare_store=prepare)
    if os.environ.get('LAVA_GROUP_REPORT'):
        Path(os.environ['LAVA_GROUP_REPORT']).write_text(json.dumps(rows, indent=2), encoding='utf-8')
    complete = [row for row in rows if row.get('load_ms', '').isdigit()]
    if not complete:
        raise AssertionError(('native inventory never finished loading', rows[-3:]))
    row = complete[-1]
    assert row['visible'] == 'true', row
    assert int(row['models']) == expected, row
    # Three states of one medicine type; unrelated starter items stay native.
    assert int(row['cards']) == (min(expected, 3) + 5 + 6 if mixed else
                                (expected if baseline else min(expected, 3)) + int(row['other_models'])), row
    assert row['grouped'] == 'true', row
    assert row['first_size'] == '1', row
    assert row['first_max_uses'] == '5', row
    assert row['first_uses'] == '1', row
    if not mixed:
        assert row['weight'] == str(sum((30, 90, 150)[i % 3] for i in range(expected))), row
    else:
        quantities = {int(parts[0]): parts[1:] for cell in row['quantities'].split(';')
                      if (parts := cell.split(':'))}
        assert quantities == {6043: ['8', '0'], 3112: ['7', '0'], 3470: ['7', '0'],
                              2258: ['110', '0'], 6097: ['110', '0']}, row
        assert row['separate_gear'] == '6', row
        assert row['buff_dragged'] == 'true', row
        assert row['drag_checks'] == row['cards'], row
    assert row['native_amount'] == '1/5', row
    if not baseline and expected > 3:
        assert row['badge'] == str((expected + 2) // 3), row
        assert row['badge_visible'] == 'true' and row['badge_font'] == 'numChar', row
    if repeat or os.environ.get('LAVA_GROUP_CLOSE') == '1':
        before = next(r for r in rows if r.get('tick') == '14')
        if repeat:
            assert any(int(r['tick']) < host.LAST - 16 for r in complete)
            assert any(int(r['tick']) > host.LAST - 13 for r in complete)
        for key in ('keys', 'resize', 'chatResize'):
            assert rows[-1][key] == before[key], (key, before, rows[-1])
        assert int(rows[-1]['tick']) == host.LAST, rows[-1]
        assert rows[-1]['closed_views'] == '0', rows[-1]
        assert rows[-1]['closed_weight_timer'] == 'false', rows[-1]
    print(json.dumps(dict(baseline=baseline, items=expected, result=row), ensure_ascii=False))


if __name__ == '__main__':
    main()
