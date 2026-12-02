"""The current UFO site and its ten-cell guaranteed patrol zone.

Population belongs to normal shared rooms. Entering/interception never creates
another pack and never shortens a dead patrol's ordinary respawn timer.
"""
from collections import deque
import math

SITE = 123
PATROL = 98
RADIUS = 10
COUNT = 4


def covers(x, y):
    import world
    center = world.cell_of(SITE)
    if center is None:
        return False
    x, y = math.floor(x), math.floor(y)
    if (x-center[0])**2 + (y-center[1])**2 > RADIUS**2:
        return False
    if not world.in_map(x, y) or not world.passable(x, y):
        return False
    # Do not place a patrol into any settlement or quest interior that might
    # later be restored inside the ring. The UFO scene itself is intentional.
    return world.location_at(x, y) in (SITE, world.pack(x, y))


def distributed_cells(loc, occupied=()):
    """Four reachable quarters of the real geometry, away from edge entries."""
    import progression
    import travel
    free = set(range(loc.width*loc.height)) - set(loc.obstacles)
    entries = set(loc.entries) | set(travel.exit_sides(loc))
    components, seen = [], set()
    for seed in sorted(entries & free):
        if seed in seen:
            continue
        component = {seed}
        seen.add(seed)
        queue = deque([seed])
        while queue:
            cell = queue.popleft()
            for other in progression.hex_neighbours(cell, loc.width, loc.height):
                if other in free and other not in seen:
                    component.add(other)
                    seen.add(other)
                    queue.append(other)
        components.append(component)
    if not components:
        raise ValueError('UFO patrol scene has no reachable entries')
    pool = max(components,key=lambda c:(len(c),-min(c)))
    occupied = set(occupied)
    pool = {c for c in pool if 4 <= c % loc.width < loc.width-4
            and 4 <= c // loc.width < loc.height-4 and c not in entries
            and all((c%loc.width-o%loc.width)**2 + (c//loc.width-o//loc.width)**2 > 16
                    for o in occupied)}
    selected = []
    for fx, fy in ((.25,.25),(.75,.25),(.25,.75),(.75,.75)):
        choices = pool - set(selected)
        if not choices:
            raise ValueError('UFO patrol scene cannot hold four fighters')
        selected.append(min(choices,key=lambda c:((c%loc.width-fx*loc.width)**2
                          + (c//loc.width-fy*loc.height)**2,c)))
    return selected


def populate(loc):
    """Called once when geometry is loaded, never when players enter it."""
    import world
    cell = world.cell_of(loc.id)
    if cell is None:
        candidate = world.unpack(loc.id)
        if world.in_map(*candidate) and world.location_at(*candidate) == loc.id:
            cell = candidate
    if cell is None or not loc.war or not covers(*cell):
        return
    existing = [(c,t) for c,t in loc.spawns if t == PATROL]
    if loc.id != SITE and existing:
        return  # Keep the existing shared patrol's authored size and cells.
    others = [(c,t) for c,t in loc.spawns if t != PATROL]
    cells = distributed_cells(loc,(c for c,t in others))
    loc.spawns = others + [(c,PATROL) for c in cells]
