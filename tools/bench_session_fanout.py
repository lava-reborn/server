"""Offline CPU cost of Room -> Session -> memory. Run with the same res on both revisions."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys
import time
from types import SimpleNamespace


def messages(players):
    for step in range(4):
        for i, peer in enumerate(players):
            yield 'userMove', dict(id=peer.pid if step % 2 else 100 + i,
                                   path=list(range(i, i + 6)), step_ms=step)
    for i in range(60):
        shooter = players[i % len(players)].pid
        target = players[(i + 1) % len(players)].pid
        yield 'faShot', dict(id=shooter, status=1, recovery_ms=200)
        yield 'faHit', dict(target=target, dmg=i, sdmg=3, crit=0)
        yield 'faShot', dict(id=shooter, status=0, recovery_ms=200)


async def run():
    # server constructs its store at import time. Never use a configured DB.
    os.environ.pop('LAVA_DB_URL', None)
    os.environ.update(LAVA_DB=':memory:', LAVA_LOC='118')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
    import server
    import rooms

    for size in (10, 30, 60, 100):
        players = []
        outputs = [[] for _ in range(size)]
        for index, output in enumerate(outputs, 1):
            transport = SimpleNamespace(get_write_buffer_size=lambda: 0)
            writer = SimpleNamespace(write=output.append, transport=transport)
            peer = server.Session(writer, 'local')
            peer.char_id = index
            players.append(peer)
        room = SimpleNamespace(players=players)
        packets = list(messages(players))
        samples = []
        for iteration in range(17):
            for output in outputs:
                output.clear()
            start = time.process_time_ns()
            for packet in packets:
                rooms.Room.broadcast(room, packet)
            elapsed = time.process_time_ns() - start
            if any(len(output) != len(packets) for output in outputs):
                raise RuntimeError('incomplete delivery')
            digest = hashlib.sha256(b''.join(frame for out in outputs for frame in out)).hexdigest()
            if iteration == 0:
                expected = digest
            elif digest != expected:
                raise RuntimeError('inconsistent delivery')
            else:
                samples.append(elapsed / 1e6)
        print(json.dumps(dict(players=size, frames=size * len(packets),
                              median_cpu_ms=round(statistics.median(samples), 3),
                              sha256=expected)), flush=True)


if __name__ == '__main__':
    asyncio.run(run())
