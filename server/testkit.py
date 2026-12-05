"""What every suite checks with, and the report the runner reads.

check(label, got, want) is the one the suites always had: a line «  ok  label»
when got equals want, a failure kept in fails otherwise, printed by the suite
at its end. It also writes one JSON line per check to the file LAVA_TEST_REPORT
names (tools/suite.py sets it for each suite it runs), so that a run can be
read as a table rather than a scroll:

  suite      the script, test_bosses
  mechanic   what the suite is about: MECHANIC in the suite if it sets one,
             else the first line of its docstring
  section    the test inside it: the last «# --- name ---» header above the
             check in the suite's source, the way the suites are already cut
  check      the label
  ok         true or false; got and want on a failure
  seconds    the time since the check before it (since the suite began, for
             the first): what this check cost to reach

No LAVA_TEST_REPORT, no file: a suite run by hand prints what it always did.

connect(port, proc, log) is how a suite waits for the server it started: a
socket once the port answers, the server's own last lines if it died first.
With LAVA_TEST_GATEWAY set, that socket goes to the server through a relay
(see GATEWAY below), and the suite plays on as if it were direct.
"""
import atexit
import json
import linecache
import os
import re
import socket
import subprocess
import sys
import time

# Restoration suites pin the original map/actor tables as their fixture.
# Release-snapshot suites explicitly enable their manifest in a subprocess;
# both the baseline and the installed 13k-instance world are checked in CI.
# This module is test-only and is never imported by the running game.
os.environ.setdefault('LAVA_BOUNDARY_WORLD', 'off')

fails = []

_HEADER = re.compile(r"^\s*# -{2,}\s*(.+?)\s*-*\s*$")
_started = time.time()
_last = [_started]
_out = [None]
_headers = {}


def _report():
    if _out[0] is None:
        path = os.environ.get("LAVA_TEST_REPORT")
        _out[0] = open(path, "a", encoding="utf-8") if path else False
    return _out[0]


def _main():
    return sys.modules.get("__main__")


def suite():
    path = getattr(_main(), "__file__", None) or sys.argv[0] or "?"
    return os.path.splitext(os.path.basename(path))[0]


def mechanic():
    main = _main()
    named = getattr(main, "MECHANIC", None)
    if named:
        return named
    doc = (getattr(main, "__doc__", None) or "").strip()
    return doc.splitlines()[0].strip() if doc else suite()


def _sections(path):
    """Line number -> the header above it, for one source file."""
    if path not in _headers:
        marks, current = [], None
        for n, line in enumerate(linecache.getlines(path), 1):
            m = _HEADER.match(line)
            if m:
                current = m.group(1)
            marks.append(current)
        _headers[path] = marks
    return _headers[path]


def section(depth=2):
    """The header above the line that called check, in the suite's own file:
    the first frame up the stack that is not this module's."""
    frame = sys._getframe(depth)
    here = os.path.abspath(__file__)
    while frame is not None and os.path.abspath(frame.f_code.co_filename) == here:
        frame = frame.f_back
    if frame is None:
        return None
    marks = _sections(frame.f_code.co_filename)
    n = frame.f_lineno
    return marks[n - 1] if 0 < n <= len(marks) else None


def _short(v, limit=2000):
    s = repr(v)
    return s if len(s) <= limit else s[:limit] + " ..."


def check(label, got, want):
    ok = got == want
    if ok:
        print("  ok  %s" % label)
    else:
        fails.append("%s\n   got  %r\n   want %r" % (label, got, want))
    out = _report()
    if out:
        now = time.time()
        row = dict(suite=suite(), mechanic=mechanic(), section=section(), check=label,
                   ok=ok, seconds=round(now - _last[0], 3))
        if not ok:
            row.update(got=_short(got), want=_short(want))
        out.write(json.dumps(row, ensure_ascii=False) + "\n")
        out.flush()
        _last[0] = now
    return ok


def run_cases(*classes):
    """Run explicitly named regression cases through the common check report.

    TestCase supplies assertions, async loop isolation and fixture cleanup;
    testkit remains the reporting/exit interface used by the suite runner.
    Imported fixture classes are not collected a second time.
    """
    import io
    import unittest

    reported = set()

    class Result(unittest.TextTestResult):
        def stopTest(self, test):
            errors = [detail for case, detail in self.failures + self.errors
                      if case == test or getattr(case, "test_case", None) == test]
            errors += ["skipped: " + reason for case, reason in self.skipped if case == test]
            errors += [detail for case, detail in self.expectedFailures if case == test]
            if test in self.unexpectedSuccesses:
                errors.append("unexpected success")
            label = test.shortDescription() or test._testMethodName.removeprefix("test_").replace("_", " ")
            check(label, "\n".join(errors) if errors else True, True)
            reported.add(test)
            super().stopTest(test)

    suite = unittest.TestSuite(unittest.defaultTestLoader.loadTestsFromTestCase(cls)
                               for cls in classes)
    if not suite.countTestCases():
        check("the regression suite contains test cases", False, True)
    result = unittest.TextTestRunner(stream=io.StringIO(), resultclass=Result).run(suite)
    for test, detail in result.errors + result.failures:
        if test not in reported and getattr(test, "test_case", None) not in reported:
            check("fixture: " + str(test), detail, True)
    if fails:
        print("\n".join(fails))
    raise SystemExit(1 if fails or not result.wasSuccessful() else 0)


# How long a suite waits for its server to listen. Alone one starts in about
# two seconds; CI on GitHub's runners started a dozen at once on two cores,
# and a window of ten made a quarter of the suites fail in the crowd and pass
# alone, the reruns then outlasting the job (the self-hosted runner starts
# eight at once on four). A server that died says so at once below, so a
# long window costs nothing but on a server that hangs.
START_WAIT = float(os.environ.get("LAVA_START_WAIT") or 120)


def _tail(log, size=2000):
    if log is None:
        return ""
    if isinstance(log, str):
        try:
            with open(log, encoding="utf-8", errors="replace") as f:
                return f.read()[-size:]
        except OSError:
            return ""
    return "".join(log)[-size:]


# The Go gateway that will stand before this server (the repository
# reborn/game, its bin/game) has to be invisible to the client, and the
# suites are what says whether it is: LAVA_TEST_GATEWAY names its binary, and
# then every socket connect() hands out reaches the server through a gateway
# of its own, started here in front of that server's port. Nothing else
# changes: a suite starts its server and plays exactly as before. Unset, as
# in CI, there is no gateway and connect() is what it always was.
#
# The gateway is told its addresses the way it reads them, GAME_* in its
# environment. Its log goes beside the suite's report (LAVA_TEST_REPORT with
# ".gateway.log" for ".jsonl"), or nowhere when there is no report.
GATEWAY = os.environ.get("LAVA_TEST_GATEWAY") or ""
GATEWAY_WAIT = 20
_gateways = {}          # (host, port) of a server -> port of its gateway


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _gateway_port(host, port):
    """The port of the gateway before the server on host:port, started on
    the first call. The server already listens: connect() saw to that."""
    if (host, port) in _gateways:
        return _gateways[(host, port)]
    entrance = _free_port()
    env = dict(os.environ,
               GAME_GATEWAY_TCP_ADDR="127.0.0.1:%d" % entrance,
               GAME_GATEWAY_UPSTREAM_ADDR="%s:%d" % (host, port),
               GAME_HTTP_ADDR="127.0.0.1:%d" % _free_port(),
               # Nothing here uses the WebSocket entrance, but every
               # gateway opens one: on its default port the second gateway
               # of a parallel run would not start.
               GAME_GATEWAY_WS_ADDR="127.0.0.1:0",
               # The gateway's own limits are not what the suites are
               # about, and they would get in the way: every socket of a
               # suite comes from 127.0.0.1, and a suite may hold one
               # without a login for as long as it likes.
               GAME_GATEWAY_MAX_CONNS_PER_ADDR="0",
               GAME_GATEWAY_LOGIN_TIMEOUT="0")
    report = os.environ.get("LAVA_TEST_REPORT")
    out = (open(re.sub(r"\.jsonl$", "", report) + ".gateway.log", "a")
           if report else subprocess.DEVNULL)
    proc = subprocess.Popen([GATEWAY], env=env, stdout=out, stderr=out)
    atexit.register(proc.kill)
    end = time.time() + GATEWAY_WAIT
    while True:
        if proc.poll() is not None:
            raise SystemExit("gateway %s exited (%s) before it listened"
                             % (GATEWAY, proc.returncode))
        try:
            socket.create_connection(("127.0.0.1", entrance), 0.5).close()
            break
        except OSError:
            if time.time() > end:
                raise SystemExit("gateway %s did not start in %ds"
                                 % (GATEWAY, GATEWAY_WAIT))
            time.sleep(0.05)
    _gateways[(host, port)] = entrance
    return entrance


def connect(port, proc=None, log=None, timeout=None, host="127.0.0.1"):
    """A socket to the server on port, as soon as it listens. proc is the
    server's Popen: if it exits first, the suite stops with its exit code and
    the tail of log (the drained lines, or the path of its log file) instead
    of waiting out the window. timeout defaults to START_WAIT."""
    window = START_WAIT if timeout is None else timeout
    end = time.time() + window
    while True:
        if proc is not None and proc.poll() is not None:
            raise SystemExit("server exited (%s) before it listened:\n%s"
                             % (proc.returncode, _tail(log)))
        try:
            direct = socket.create_connection((host, port), 0.5)
            break
        except OSError:
            if time.time() > end:
                raise SystemExit("server did not start in %ds:\n%s"
                                 % (window, _tail(log)))
            time.sleep(0.1)
    if not GATEWAY:
        return direct
    # The wait above is still on the server itself: a gateway accepts at
    # once and hangs up when its server is not there, which would hand a
    # suite that restarts its server a dead socket instead of a wait.
    direct.close()
    return socket.create_connection(
        ("127.0.0.1", _gateway_port(host, port)), 0.5)


def scene_client(cls):
    """Record real placement frames for explicit socket-fixture navigation.

    No commands are rewritten: tests still send and assert the actual wire.
    """
    from functools import wraps
    from protocol import decode
    def observe(client, frames):
        for raw in frames:
            cmd, params = decode(raw) if isinstance(raw, str) else raw
            if not params.get('id') and params.get('recovery_ms', 0) > 0:
                client.scene_recovery_until = time.monotonic() + params['recovery_ms'] / 1000
            if cmd == 'lcall':
                client.scene_id = params['id']
                client.scene_cells = {}
            elif cmd == 'lenter':
                client.scene_pos = params['pos']
            elif cmd == 'lch':
                cells = getattr(client, 'scene_cells', {})
                if 'newUser' in params:
                    cells[params['newUser']] = params['pos']
                for key in ('lostUser', 'dead'):
                    cells.pop(params.get(key), None)
                client.scene_cells = cells
            elif cmd in ('userMove', 'actionCancel', 'breakMv'):
                cell = params.get('pos')
                if cmd == 'userMove':
                    if 'path' not in params:  # Global-map velocity packet, not a room route.
                        continue
                    cell = params['path'][-1]
                if cell is not None:
                    if not params.get('id'):
                        client.scene_pos = cell
                    else:
                        getattr(client, 'scene_cells', {})[params['id']] = cell
    for name in ('frames', 'until'):
        original = getattr(cls, name, None)
        if original is None:
            continue
        def wrap(original):
            @wraps(original)
            def receive(self, *args, **kwargs):
                frames = original(self, *args, **kwargs)
                observe(self, frames)
                return frames
            return receive
        setattr(cls, name, wrap(original))
    return cls


def walk_to(client, target, blocked=()):
    """Send a real path during fixture setup, then allow it to complete.

    Older socket fixtures used one-cell teleports, or jumps across the room.
    A stationary one-cell request is now only a stop. Approach occupied NPC
    cells instead, just as the real client's contact pathfinder does. Leave
    the reply on the socket so the calling test can check it normally.
    """
    import mobs
    import progression
    import world
    loc = world.location(client.scene_id)
    start = client.scene_pos
    occupied = set(getattr(client, 'scene_cells', {}).values())
    blocked = set(blocked) | occupied
    blocked.discard(start)
    goal = (lambda c: progression.within_reach(c, target, loc.width, loc.height)
            if target in occupied else c == target)
    path = mobs.find_path(loc, start, goal, blocked, limit=loc.width * loc.height, toward=target)
    assert path and goal(path[-1]), (loc.id, start, target, 'no fixture route')
    client.fixture_path = path
    client.send('moveTo;path=|%s|;' % '|'.join(map(str, path)))
    time.sleep((len(path) - 1) * mobs.HEX_MS / 1000 + 0.05)
    return path[-1]


def wait_recovery(client):
    """A protocol fixture waits for the same committed release as Flash.

    Keep incoming frames in the caller's transcript; never resend or alter
    a command, and do not consume this delay for deliberately refused actions.
    """
    out = []
    while True:
        left = getattr(client, 'scene_recovery_until', 0) - time.monotonic()
        if left <= 0:
            return out
        out += client.frames(min(left + 0.01, 0.2))


def walk_frames(client, target, blocked=(), attempts=4, exact=False):
    """Fixture navigation with authoritative stop feedback, never teleport.

    A mob can enter a route after it was accepted. Read that stop before
    finding the next leg, and keep every reply for the caller's assertions.
    """
    import progression
    import world
    frames = []
    for _ in range(attempts):
        frames += wait_recovery(client)
        walk_to(client, target, blocked)
        frames += client.frames(0.25)
        if client.scene_pos == target:
            return frames
        occupied = set(getattr(client, 'scene_cells', {}).values())
        loc = world.location(client.scene_id)
        if not exact and target in occupied and progression.within_reach(
                client.scene_pos, target, loc.width, loc.height):
            return frames
    raise AssertionError((client.scene_id, client.scene_pos, target, 'fixture walk stopped'))


def kill_and_fade(rc, mob):
    """Use native death/loot handling for an isolated synthetic-mob fixture."""
    if mob.eid in rc.mobs:
        raise AssertionError('Synthetic mob ID is already in use')
    rc.mobs[mob.eid] = mob
    try:
        mob.hp = 0
        rc.kill(mob, None)
        rc.corpse_gone(mob, [])
    finally:
        # Each synthetic life is independent; keep bulk-loot fixtures bounded.
        rc.mobs.pop(mob.eid, None)


def contact_npc(client, npc_id):
    """Prepare contact instantly on a CHEATS server; keep native reach checks."""
    from protocol import decode
    import progression
    import world
    target = getattr(client, 'scene_cells', {}).get(npc_id)
    if target is None:
        return []
    loc = world.location(client.scene_id)
    if progression.within_reach(client.scene_pos, target, loc.width, loc.height):
        return []
    client.send('userMsg;entry=@/test-contact %d@;group=0;' % npc_id)
    out = []
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        out += client.frames(0.05)
        decoded = [decode(frame) if isinstance(frame, str) else frame for frame in out]
        if any(cmd == 'userMsg' and p.get('entry') == 'Тестовая позиция установлена.'
               for cmd, p in decoded):
            assert progression.within_reach(client.scene_pos, target, loc.width, loc.height)
            return out
    raise AssertionError((client.scene_id, npc_id, 'fixture contact did not complete'))


def scene_positions(frames):
    """Observed current cells, including the final stop before death."""
    cells = {}
    for cmd, params in frames:
        if cmd == 'lch' and 'newUser' in params:
            cells[params['newUser']] = params['pos']
        elif cmd == 'userMove' and params.get('path'):
            cells[params['id']] = params['path'][-1]
        elif cmd in ('actionCancel', 'breakMv') and 'pos' in params:
            cells[params.get('id', 0)] = params['pos']
    return cells


def clear_approach(client, goals, fire, enemies, reach):
    """Walk a fixture through guards using real shots, never through occupied cells.

    Old story fixtures could teleport past a guard in a one-cell corridor.
    Keep the new occupancy rules intact: clear visible hostiles before each
    step, and bound the approach so a bad fixture fails with its actual cell.
    ``fire`` returns the received death frames, or None on failure.
    """
    import mobs
    import world
    loc = world.location(client.scene_id)
    goal = goals if callable(goals) else set(goals).__contains__
    enemies = set(enemies)
    frames = []
    for _ in range(min(256, loc.width * loc.height)):
        cells = client.scene_cells
        visible = sorted((mobs.hex_distance(client.scene_pos, cell, loc.width), eid)
                         for eid, cell in cells.items() if eid in enemies
                         and mobs.hex_distance(client.scene_pos, cell, loc.width) <= reach
                         and mobs.line_of_fire(loc, client.scene_pos, cell) is None)
        if visible:
            _distance, eid = visible[0]
            got = fire(eid)
            assert got is not None, (loc.id, client.scene_pos, eid, 'guard did not fall')
            frames += got
            enemies.discard(eid)
            continue
        if goal(client.scene_pos):
            return frames
        blocked = set(cells.values())
        path = mobs.find_path(loc, client.scene_pos, goal,
                              blocked, limit=loc.width * loc.height)
        if not path:
            # Plan up to a guard, then shoot it when the corridor opens sight.
            blocked = {cell for eid, cell in cells.items() if eid not in enemies}
            path = mobs.find_path(loc, client.scene_pos, goal,
                                  blocked, limit=loc.width * loc.height)
        assert path and len(path) > 1 and path[1] not in cells.values(), (
            loc.id, client.scene_pos, 'no clear fixture approach')
        # Send one leg to the next firing lane, not one request per hex.
        # This keeps socket scenarios quick while still clearing a corridor
        # before crossing the guard occupying it.
        leg = path[-1]
        for cell in path[1:]:
            if any(mobs.hex_distance(cell, other, loc.width) <= reach
                   and mobs.line_of_fire(loc, cell, other) is None
                   for eid, other in cells.items() if eid in enemies):
                leg = cell
                break
        frames += walk_frames(client, leg, exact=True)
    raise AssertionError((loc.id, client.scene_pos, 'fixture approach exhausted'))


def healing_fixture(type_id=6043):
    import combat, inventory, items, progression
    from types import SimpleNamespace as NS
    class HealingActor(NS):
        is_player = True
        prepare_weapon = combat.Fighter.prepare_weapon
        prepare_melee = combat.Fighter.prepare_melee
        healing_spec = combat.Fighter.healing_spec
        healing_multiplier = combat.Fighter.healing_multiplier
        medicine_cooldown_seconds = combat.Fighter.medicine_cooldown_seconds
    row = dict(uniq=1, char_id=1, root=items.HEAL, type_id=type_id, use_count=1)
    ch = progression.Character()
    ch.hp = 30
    events, consumed = ([], [])
    room = NS(ws=False, broadcast=lambda frame, **kw: events.append(frame))
    frames = []
    sess = NS(char_id=1, room=room, inv=NS(find=lambda _: row, push_status=lambda *a: None, wear_worn=lambda *a: None), answer=events.append, push_stats=lambda **k: None, push_vitals=lambda: None, send=lambda name, **p: frames.append((name, p)))
    f = HealingActor(sess=sess, rc=NS(room=room), ap=100, healing=None, dead=False, eid=1, damage_revision=0, character=lambda: ch, ack=events.append, store=NS(item=lambda _: row, delete_item=consumed.append))
    f.heal_now = lambda *args: combat.Fighter.heal_now(f, *args)
    f.c_ap = lambda: None
    f.frames = frames
    return (f, ch, room, consumed)


def start_healing(f):
    import combat, inventory
    combat.Fighter.use_heal(f, dict(obj='1'), inventory.USE_IDLE)
    if f.healing is None:
        raise AssertionError('Healing fixture was not accepted')
    timer = f.healing
    args = timer._args[-1]
    timer.cancel()
    return args


def attack_fixture(type_id=25566):
    import combat, inventory, items
    from types import SimpleNamespace as NS
    f, ch, room, used = healing_fixture(6055)
    events = []
    f.sess.send = lambda cmd, **p: events.append((cmd, p))
    f.c_ap = lambda: events.append(('c_ap', dict(ap=f.ap)))
    f.aim = f.strike = None
    f.sess.walk = None
    for skill in ch.skill:
        skill[0] = 20
    ch.spec[1][0] = 4
    row = dict(inventory.new_fields(type_id), type_id=type_id, uniq=2, root=items.COLD_ARM if type_id == 6241 else items.FIRE_ARM, slot=inventory.PRIMARY, char_id=1, ammo_count=10, ammo_type=6101, brk=100, cur_mode=0)
    f.sess.on_map = False
    f.sess.loc = NS(war=True, width=20, height=20)
    f.sess.inv.find = lambda obj: row if obj == 'weapon' else dict(uniq=1, char_id=1, root=items.HEAL, type_id=6055, use_count=1)
    f.cell = 0
    f.preparing = lambda: False
    room.broadcast = lambda frame, **kw: events.append(frame)
    f.rc.set_ws = lambda ws: setattr(room, 'ws', ws)
    f.fire_now = lambda *args: events.append(('resolved_fire', args))
    f.strike_now = lambda *args: events.append(('resolved_strike', args))
    f.strike_with = lambda *args: combat.Fighter.strike_with(f, *args)
    return (f, ch, room, used, events, row)
