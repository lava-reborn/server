"""Offline Flash cache baseline. No server, sockets, live rooms or client writes.

Use the same script and XML inputs for each checkout. Resource sizes are
synthetic, so report cache misses, not network bytes, FPS or load times.
"""
import json
from pathlib import Path
import xml.etree.ElementTree as ET

from test_client_lifecycle import Arr, Lifecycle
from test_bitmap_cache import BitmapCache
import world


ROOT = Path(__file__).resolve().parents[1]
# Include shared, disjoint, identical and immediately revisited scenery.
ROUTE = (118, 1447, 118, 1442, 1444, 1442, 1397, 1399, 1397, 1381,
         1399, 1399, 1397, 1399, 118, 1447, 1446, 1447, 118, 118)


def scenery(number):
    root = ET.parse(ROOT / 'data/locations/static' / f'{number}.xml').getroot()
    def group(tag):
        return Arr(dict(resType='ext', resID=node.get('id'))
                   for node in root.findall(tag) if node.get('type') == 'ext')
    return dict(libraryID=root.get('library'), back=dict(resType='lib'),
                sprites=group('sprite'), bgDecorations=group('bgdecoration'))


def transitions():
    scenes = {i: scenery(i) for i in set(ROUTE)}
    test = Lifecycle()
    test.setUp()
    cache = {}
    loader = dict(loadedSourceList=cache, unloadSource=lambda name: None)
    misses = peak = 0
    for i in ROUTE * 50:
        scene = scenes[i]
        names = {r['resID'] for g in ('sprites', 'bgDecorations') for r in scene[g]}
        for name in names - cache.keys():
            misses += 1
            cache[name] = dict(status='loaded', totalBytes=8192,
                               sourceURL='/res/locations/libs/sprite/' + name + '.swf',
                               cont_mc=dict(_totalframes=1, _width=192, _height=192))
        test.call('__lcUnloadSources', loader, scene)
        assert names <= cache.keys()
        extra = len(cache) - len(names)
        assert extra <= 40 and extra * 192**2 <= 1048576 and extra * 8192 <= 524288
        peak = max(peak, extra)
    return dict(entries=len(ROUTE)*50, sprite_misses=misses, peak_extra=peak)


def isolated_scene(count):
    # Parse a private copy of the geometry. Never register it with world.location.
    loc = world.Location(118)
    loc.spawns = []
    cells = [c for c in range(loc.width * loc.height)
             if c not in loc.obstacles and c not in loc.entries]
    positions = cells[::max(1, len(cells)//count)][:count]
    assert len(set(positions)) == count
    test = BitmapCache()
    test.setUp()
    state = test.env['_global']
    actors = {cell: test.source(128, 128) for cell in positions}
    peak = 0
    # Distinct model sources deliberately stress eviction. No combat logic.
    for cycle in range(2):
        for frame in range(1, 15):
            for actor in actors.values():
                image = test.get(actor, frame)
                assert image['width'] == 128
            peak = max(peak, state['__bcBytes'])
            assert peak <= 16777216 and len(state['__bcFrames']) <= 256
    for actor in actors.values():
        test.wraps['kill'].invoke(actor, [])
    assert not state['__bcFrames'] and not state['__bcBytes']
    return dict(actors=count, draws=sum(a['draws'] for a in actors.values()),
                peak_bytes=peak, remaining_bytes=state['__bcBytes'])


if __name__ == '__main__':
    print(json.dumps(transitions()), flush=True)
    for count in (10, 30, 60):
        print(json.dumps(isolated_scene(count)), flush=True)
