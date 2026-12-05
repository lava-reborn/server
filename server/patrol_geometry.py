"""Reachable, open standing cells shared by patrol placement and interception.

Only geometry is cached, never actors. No timer, per-tick flood or extra pack.
"""
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import progression


@dataclass(frozen=True)
class Area:
    connected: frozenset
    open_cells: frozenset


@lru_cache(maxsize=32)
def _area(width, height, obstacles, exits):
    free = set(range(width * height)) - obstacles
    seen, components = set(), []
    for seed in sorted(exits & free):
        if seed in seen:
            continue
        component = {seed}
        seen.add(seed)
        pending = deque([seed])
        while pending:
            cell = pending.popleft()
            for other in progression.hex_neighbours(cell, width, height):
                if other in free and other not in seen:
                    component.add(other)
                    seen.add(other)
                    pending.append(other)
        components.append(component)
    connected = max(components, key=lambda cells: (len(cells), -min(cells)), default=set())
    # Six walkable neighbours leave room to approach the body and its loot,
    # and keep figures away from narrow rock pockets and clipped map edges.
    open_cells = {cell for cell in connected
                  if len(neighbours := progression.hex_neighbours(cell, width, height)) == 6
                  and all(other in connected for other in neighbours)}
    return Area(frozenset(connected), frozenset(open_cells))


def area(loc):
    import travel
    return _area(loc.width, loc.height, frozenset(loc.obstacles),
                 frozenset(travel.exit_sides(loc)))


def place(loc, type_id):
    """Repair only this patrol's unsafe slots, preserving count and other NPCs."""
    if not any(kind == type_id for cell, kind in loc.spawns):
        return
    import travel
    geometry = area(loc)
    exits = travel.exit_sides(loc)
    pool = geometry.open_cells - set(exits) - set(loc.entries)
    occupied = {cell for cell, kind in loc.spawns if kind != type_id}
    reserved = {cell for cell, kind in loc.spawns if kind == type_id and cell in pool}
    result = []
    for cell, kind in loc.spawns:
        if kind == type_id:
            if cell not in pool or cell in occupied:
                # Do not let a repaired early slot steal a later safe slot.
                choices = pool - occupied - reserved
                if not choices:
                    raise ValueError('Patrol scene has no reachable open standing cell')
                cell = min(choices, key=lambda other: (
                    (other % loc.width - cell % loc.width) ** 2
                    + (other // loc.width - cell // loc.width) ** 2, other))
            occupied.add(cell)
        result.append((cell, kind))
    loc.spawns = result


def arrival(loc, side, guards, preferred=None, occupied=()):
    """Stay on the crossed face and in the patrol's open, escapable component."""
    import travel
    geometry = area(loc)
    if any(cell not in geometry.connected for cell, _kind in guards):
        return None
    blocked = set(occupied) | {cell for cell, _kind in guards}
    exits = travel.exit_sides(loc)
    face = {cell for cell, edge in exits.items()
            if edge == side and cell in geometry.connected}
    if not face:
        return None
    candidates = {cell for cell in geometry.open_cells - blocked - set(exits)
                  if travel._edge_distance(loc, cell, side) <= travel.EDGE_BAND}
    if not candidates:
        return None
    if preferred in candidates:
        return preferred
    middle = travel._edge_middle(loc, side)
    return travel._nearest(loc, candidates, middle)
