"""Opt-in native Flash death/respawn soak, using a disposable localhost server.

The fixture triggers real Fighter.die/resurrect and native scene replacement;
it does not alter production combat or install an admin command in the game.
Set LAVA_DEATH_TRAVEL_AFTER=315, LAVA_DEATH_EVERY=33, LAVA_DEATH_CYCLES=8
and LAVA_DEATH_PEERS=7 to exercise ten transitions after five minutes.
LAVA_DEATH_SWAP_ON_RETURN=1 requests a swap on the first usable frame
after each resurrection. LAVA_DEATH_IDLE_PEERS=1 isolates room entry cost.
"""
import json
import os
from pathlib import Path
import tempfile

from avm_codegen import Compiler
import test_location_transition as host
import widescreen as w


SOURCE = '''
# Test-only timing. changePrimary fires inside the ACK, not the later
# ss_obj_move. Attribute only the ACK that actually triggered the event.
def __deathAdd(cmd):
    if _root.probeSwapAt and cmd.messID == "cmdAck":
        cmd.probeArrival = getTimer()
        cmd.probeAhead = len(this.sequence)
        cmd.probeExecute = cmd.execute
        cmd.execute = _global.__deathAck
    # Count commands seen by the client since this probe was installed.
    # Server fire requests and network writes are not rendered shots.
    if cmd.messID == "faShot":
        _root.probeShots = (_root.probeShots or 0) + 1
    elif cmd.messID == "faHit":
        _root.probeHits = (_root.probeHits or 0) + 1
    elif cmd.messID == "ss_obj_move":
        _root.probeMoves = (_root.probeMoves or 0) + 1
    return this.probeAdd(cmd)

def __deathAck():
    previous = _root.probeCurrentAck
    this.probeStart = getTimer()
    _root.probeCurrentAck = this
    try:
        this.probeExecute()
    finally:
        _root.probeCurrentAck = previous

def __deathProbe(url):
    _root.tick = _root.tick + 1
    master = lol.core.Master.getInstance()
    report = new(LoadVars)
    report.faShot = _root.probeShots or 0
    report.faHit = _root.probeHits or 0
    report.ss_obj_move = _root.probeMoves or 0
    report.queue = len(lol.server.SCMCommands.instance.sequence or [])
    report.tick = _root.tick
    report.state = master.currentState
    report.loc = master.currentLocation.locInfo.locID
    report.resize = len(lol.core.SceneShifter._ref.__q_resizeStage or [])
    report.chatResize = len(lol.core.SceneShifter.chat.__q_chatRes or [])
    report.keys = len(Key._listeners or [])
    report.deaths = _root.probeDeaths or 0
    report.double_click_listeners = len(lol.utils.EMouse.refDispatcher.__q_onDoubleClick or [])
    report.return_to_swap_ms = _root.probeReturnToSwap or 0
    report.first_loc_ms = _root.probeFirstLoc or 0
    report.startup_gap_ms = _root.probeStartupGap or 0
    report.party_listeners = len(lol.core.party.PartyManager.getInstance().__q_PARTY_LIST_REFRESH or [])
    report.now = getTimer()
    report.frames = _root.probeFrames or 0
    # Per sample, so a slow initial load cannot hide later combat stalls.
    report.frame_gap_ms = _root.probeFrameGap or 0
    report.frames_over_100ms = _root.probeSlowFrames or 0
    _root.probeFrameGap = 0
    _root.probeSlowFrames = 0
    report.swaps = _root.probeSwaps or 0
    report.swap_refused = _root.probeRefused or 0
    report.swap_last_ms = _root.probeSwapLast or 0
    report.swap_max_ms = _root.probeSwapMax or 0
    if _root.probeSwapQueue != None:
        report.swap_queue_ms = _root.probeSwapQueue
        report.swap_ahead = _root.probeSwapAhead
        report.swap_to_ack_ms = _root.probeSwapToAck
    report.transfers = len(master.gamer.equipment.transferStack or [])
    if not _root.probeActivated and master.gamer.playerInfo.name and master.persGen.xmlInfoLoaded:
        _root.probeActivated = True
        # Install before joining the room so the initial volleys count too.
        dispatcher = lol.server.SCMCommands.getInstance()
        dispatcher.probeAdd = dispatcher.add
        dispatcher.add = _global.__deathAdd
        master.persGen.activatePlayer(0)
    # A new scene may already be dead by the next one-second sample.
    # Suppress duplicate requests only for the same location instance.
    if (master.currentState == "dead" and master.currentLocation and not master.currentLocation.__probeResurrecting
            and (not _global.__deathSwapOnReturn or _root.tick < _global.__deathLast - 2)):
        master.currentLocation.__probeResurrecting = True
        # Stray bullets can kill the observer between scripted deaths too.
        # Count each actual resurrection request once, not only /probe-death.
        _root.probeDeaths = (_root.probeDeaths or 0) + 1
        _root.probeReturnSwap = _global.__deathSwapOnReturn
        if _global.__deathSwapOnReturn:
            _root.probeReturnAt = getTimer()
        master.resurrector.resurrect(0)
    if master.currentState == "loc" and master.currentLocation.locInfo.locID and _root.tick >= 14:
        master.currentLocation.__probeResurrecting = False
        if _root.probeWaiting:
            _root.probeWaiting = False
        if not _root.probeSwapInstalled:
            _root.probeSwapInstalled = True
            master.gamer.equipment.addEventListener("transferAck", _global, _global.__deathTransfer)
            master.gamer.equipment.addEventListener("changePrimary", _global, _global.__deathSwapped)
        # The sample is taken before issuing actions. A swap on the last
        # tick would reach the server after the final client counters.
        if (not _global.__deathSwapOnReturn and _root.tick < _global.__deathLast
                and _root.tick % 3 == 2 and not _root.probeWaiting and len(master.gamer.equipment.transferStack) == 0):
            _root.probeSwapAt = getTimer()
            master.gamer.equipment.changePrimary()
        if _root.tick % _global.__deathEvery == 0 and not _root.probeWaiting and (_root.probeDeaths or 0) < _global.__deathExpected:
            _root.probeWaiting = True
            master.chat.sendMessage({"group":0, "mess":"/probe-death"})
        # A stray death can occupy the scheduled tick. Send the next trip
        # after resurrection and measure its deadline from the actual send.
        if _global.__travelAfter and _root.tick >= (_root.nextTrip or _global.__travelAfter) and (_root.trips or 0) < 10:
            _root.trips = (_root.trips or 0) + 1
            _root.nextTrip = _root.tick + 5
            report.trip = _root.trips
            if master.currentLocation.locInfo.locID == 128:
                master.chat.sendMessage({"group":0, "mess":"/goto 102"})
            else:
                master.chat.sendMessage({"group":0, "mess":"/goto 128"})
    # Include the probe's own listener in the baseline as well as later samples.
    report.primary_listeners = len(master.gamer.equipment.__q_changePrimary or [])
    report.sendAndLoad(url, report, "POST")

def __deathFrame():
    _root.probeFrames = (_root.probeFrames or 0) + 1
    now = getTimer()
    if _root.probeLastFrame:
        gap = now - _root.probeLastFrame
        _root.probeFrameGap = Math.max(_root.probeFrameGap or 0, gap)
        if gap > 100:
            _root.probeSlowFrames = (_root.probeSlowFrames or 0) + 1
        if not _root.probeFirstLoc:
            _root.probeStartupGap = Math.max(_root.probeStartupGap or 0, gap)
    _root.probeLastFrame = now
    if _root.probeReturnSwap and _root.probeSwapInstalled and _root.tick < _global.__deathLast:
        master = lol.core.Master.getInstance()
        if master.currentState == "loc" and master.currentLocation.locInfo.locID and not len(master.gamer.equipment.transferStack):
            _root.probeReturnSwap = False
            _root.probeSwapAt = getTimer()
            master.gamer.equipment.changePrimary()
    if not _root.probeFirstLoc:
        master = lol.core.Master.getInstance()
        if master.currentState == "loc" and master.currentLocation.locInfo.locID:
            _root.probeFirstLoc = now

def __deathTransfer(event):
    # StuffManager announces the result before applyTransfer. A rollback
    # can also fire changePrimary when it puts the weapon back.
    if _root.probeSwapAt and _root.probeCurrentAck:
        if event.res == 0:
            _root.probeCurrentAck.probeAccepted = True
        else:
            _root.probeRefused = (_root.probeRefused or 0) + 1
            _root.probeSwapAt = None
            _root.probeReturnAt = None

def __deathSwapped(event):
    if _root.probeSwapAt and _root.probeCurrentAck.probeAccepted:
        now = getTimer()
        elapsed = now - _root.probeSwapAt
        if _root.probeReturnAt:
            _root.probeReturnToSwap = now - _root.probeReturnAt
            _root.probeReturnAt = None
        _root.probeSwaps = (_root.probeSwaps or 0) + 1
        ack = _root.probeCurrentAck
        _root.probeSwapQueue = None
        if ack and ack.probeArrival >= _root.probeSwapAt:
            _root.probeSwapQueue = ack.probeStart - ack.probeArrival
            _root.probeSwapAhead = ack.probeAhead
            _root.probeSwapToAck = ack.probeArrival - _root.probeSwapAt
        _root.probeSwapLast = elapsed
        _root.probeSwapMax = Math.max(_root.probeSwapMax or 0, elapsed)
        _root.probeSwapAt = None
'''


def probe(url):
    a = w.Asm()
    for name, args, body in Compiler(w.Asm, w.UNDEF).functions(SOURCE):
        a.var('_global').push(name).function(args, body).op('setmember')
    a.var('_global').push('__deathSwapOnReturn', os.environ.get('LAVA_DEATH_SWAP_ON_RETURN') == '1').op('setmember')
    a.var('_global').push('__deathLast', host.LAST).op('setmember')
    a.var('_global').push('__deathExpected', int(os.environ.get('LAVA_DEATH_CYCLES', '20'))).op('setmember')
    a.var('_global').push('__deathEvery', int(os.environ.get('LAVA_DEATH_EVERY', '3'))).op('setmember')
    a.var('_global').push('__travelAfter', int(os.environ.get('LAVA_DEATH_TRAVEL_AFTER', '0'))).op('setmember')
    a.var('_root').push('onEnterFrame').var('_global').member('__deathFrame').op('setmember')
    a.push(url, 1, '__deathProbe').op('callfunc').op('pop')
    return a


def prepare(store, cid):
    import progression
    ch = progression.Character.load(store, cid)
    ch.set_skill(progression.SHOOTING, 17)
    ch.save(store)
    store.db.execute('UPDATE characters SET home_loc=128,home_gx=6183,home_gy=1976 WHERE id=?', (cid,))
    store.save_position(cid, 128, 0, 6183, 1976, False)
    store.db.commit()


def server_fixture():
    """Test-only damage/death driver; never copied to a served installation."""
    import asyncio
    import inventory
    import items
    import progression
    import server
    from collections import Counter
    original = server.Session.cmd_userMsg
    peers = []
    counts = Counter()

    class Sink:
        def write(self, data):
            pass
        def close(self):
            pass
        def is_closing(self):
            return False

    def message(self, p):
        if str(p.get('entry', '')) == '/probe-death':
            self.send('cmdAck', res=0)
            if not self.combat.dead:
                self.combat.rc.kill(self.combat, peers[0].combat if peers else None)
            return
        return original(self, p)

    server.Session.cmd_userMsg = message

    async def drive():
        while True:
            observer = next((s for s in server.ONLINE if s.nick == 'Probe' and s.room), None)
            if observer:
                break
            await asyncio.sleep(.1)
        # send() alone misses batched broadcasts and grouped shots. Observe
        # only this receiver's complete frames, without changing fanout.
        if os.environ.get('LAVA_DEATH_SERVER_REPORT'):
            from protocol import TERM
            write = observer.writer.write

            def measured_write(data):
                write(data)
                for packet in data.split(TERM):
                    name = packet.partition(b';')[0]
                    if name in (b'faHit', b'faShot', b'ss_obj_move'):
                        counts[name.decode('ascii')] += 1

            observer.writer.write = measured_write
        store, loc = server.STORE, observer.loc
        free = sorted(set(range(loc.width * loc.height)) - loc.obstacles)
        kinds = (('gun', 25026, inventory.PRIMARY, 1), ('ammo', 6097, inventory.BAG, 100000))
        for i in range(int(os.environ.get('LAVA_DEATH_PEERS', '0'))):
            aid, _ = store.register('soak-%d' % i, 'local-only')
            cid, _ = store.create_character(aid, 'Soak%d' % i, 0, '1', home=(128, 6183, 1976))
            ch = progression.Character.load(store, cid)
            ch.set_skill(progression.SHOOTING, 17)
            ch.set_spec(6, 5)
            ch.save(store)
            ids = {}
            for label, kind, slot, count in kinds:
                fields = inventory.new_fields(kind, count)
                root = fields.pop('root')
                fields['slot'] = slot
                if label == 'gun':
                    fields.update(ammo_count=7, ammo_type=6097, cur_mode=1)
                ids[label] = inventory.oid_of(store.create_item(cid, kind, root, **fields))
            s = server.Session(Sink(), 'local-soak')
            s.char_id, s.active = cid, store.character(cid)
            s.load_character(cid)
            s.loc, s.pos, s.gx, s.gy, s.on_map = loc, free[i + 1], 6183, 1976, False
            server.ONLINE.add(s)
            s.enter_room()
            s.probe_items = ids
            peers.append(s)
        fighters = [] if os.environ.get('LAVA_DEATH_IDLE_PEERS') == '1' else peers
        turn = 0
        while True:
            for s in fighters:
                if not s.combat.dead:
                    # Endurance only: prevent unscripted deaths from ending
                    # the load. Every scripted death uses native kill/respawn.
                    s.char.hp = s.char.sp = 1000000
                    s.combat.ap = s.combat.ap_max
            for i, s in enumerate(fighters):
                target = peers[(i + 1) % len(peers)]
                gun = store.item(inventory.parse_oid(s.probe_items['gun'])[0])
                if gun['ammo_count'] == 0:
                    s.cmd_ss_use(dict(type=1,obj=s.probe_items['gun'],target=s.probe_items['ammo']))
                    counts['reload_requests'] += 1
                else:
                    s.cmd_ss_use(dict(type=16, obj=s.probe_items['gun'],
                                      target='1%08x' % target.pid))
                    counts['fire_requests'] += 1
            if fighters:
                victim = peers[turn % len(peers)]
                victim.combat.rc.kill(victim.combat, peers[(turn + 1) % len(peers)].combat)
                victim.combat.resurrect(dict(res_type=0))
                victim.cmd_lenter(dict(accept=1))
                counts['peer_deaths'] += 1
            present = sum(s.room is not None and s.loc is not None and s.loc.id == loc.id for s in peers)
            counts['peers_min'] = min(counts.get('peers_min', len(peers)), present)
            counts['peers_last'] = present
            turn += 1
            if os.environ.get('LAVA_DEATH_SERVER_REPORT'):
                Path(os.environ['LAVA_DEATH_SERVER_REPORT']).write_text(json.dumps(dict(counts)), encoding='utf-8')
            await asyncio.sleep(2)

    async def run():
        driver = asyncio.create_task(drive())
        try:
            await server.main()
        finally:
            driver.cancel()
            await asyncio.gather(driver, return_exceptions=True)
            for s in peers:
                s.close(force=True)

    asyncio.run(run())


def main():
    if not host.PLAYER or os.name != 'nt':
        print('SKIP: set LAVA_FLASH_PLAYER and LAVA_RES on Windows')
        return
    # Keep the host unchanged: its subprocess runs this isolated entry point.
    server = host.SERVER
    fixture = Path(tempfile.mkdtemp(prefix='lava_death_fixture_'))
    (fixture / 'bootstrap_http.py').write_bytes((server / 'bootstrap_http.py').read_bytes())
    (fixture / 'server.py').write_text(
        'import sys\n'
        f'sys.path.insert(0, {str(server)!r})\n'
        f'sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})\n'
        'from test_respawn_flash import server_fixture\n'
        'server_fixture()\n', encoding='utf-8')
    host.SERVER = fixture
    host.probe, host.resize = probe, lambda *args: None
    host.RESIZE_AT = 99999
    cycles = int(os.environ.get('LAVA_DEATH_CYCLES', '20'))
    travel = int(os.environ.get('LAVA_DEATH_TRAVEL_AFTER', '0'))
    every = int(os.environ.get('LAVA_DEATH_EVERY', '3'))
    host.LAST = travel + 60 if travel else 20 + cycles * every
    host.RUN_TIMEOUT = host.LAST + 60 + cycles
    rows = host.run(True, prepare_store=prepare)
    if os.environ.get('LAVA_DEATH_REPORT'):
        Path(os.environ['LAVA_DEATH_REPORT']).write_text(json.dumps(rows, indent=2), encoding='utf-8')
    settled = [r for r in rows if r.get('state') == 'loc' and int(r.get('tick', 0)) >= 14]
    assert settled and int(settled[-1]['deaths']) >= cycles, rows[-5:]
    counts = [int(r['primary_listeners']) for r in settled]
    assert max(counts) <= counts[0] + 1, ('retired weapon listeners accumulate', counts)
    last = settled[-1]
    if os.environ.get('LAVA_DEATH_SWAP_ON_RETURN') == '1':
        # A stray shot may kill the player between the ACK and the next
        # sample. The final counters remain valid on the death screen.
        last = max(rows, key=lambda row: int(row['tick']))
        refused = int(last['swap_refused'])
        assert int(last['swaps']) + refused == int(last['deaths']), ('missed return swap', last)
        if os.environ.get('LAVA_DEATH_IDLE_PEERS') == '1' or not int(os.environ.get('LAVA_DEATH_PEERS', '0')):
            assert not refused, ('unexpected swap refusal', last)
        assert not cycles or int(last['swaps']), ('no accepted return swaps', last)
    else:
        assert int(last['swaps']) >= cycles // 2, ('weapon swaps stalled', last)
    assert int(last['transfers']) == 0, last
    if travel:
        trips = [r for r in settled if 'trip' in r]
        assert [int(r['trip']) for r in trips] == list(range(1, 11)), trips
        for i, trip in enumerate(trips):
            start = int(trip['tick'])
            assert trip['loc'] == ('128' if i % 2 == 0 else '102'), trip
            visits = [r for r in settled if start < int(r['tick']) < start + 5]
            assert visits and visits[-1].get('loc') == ('102' if i % 2 == 0 else '128'), (i, visits)
    for key in ('resize', 'chatResize', 'keys', 'double_click_listeners'):
        assert int(settled[-1][key]) <= int(settled[0][key]) + 1, (key, settled[0], settled[-1])
    print(json.dumps(dict(cycles=cycles, first=settled[0], last=last,
                          max_primary_listeners=max(counts)), ensure_ascii=False))


if __name__ == '__main__':
    main()
