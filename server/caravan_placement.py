"""Pure, bounded placement of preselected caravan groups on native hexes.

No database, chance roll, loot, respawn or room ownership lives here. The caller
chooses one or two camels and their complete guard lists, then creates actors
only when this helper returns a complete placement. A failed fit returns None.
"""
from collections import deque
from dataclasses import dataclass
import math
import random
from types import MappingProxyType

import mobs
import progression
import travel

CAMEL_TYPES = frozenset((1949, 1950, 1951, 1952))
BASHI_TYPES = frozenset((1929, 1934, 1939, 1944))
ENTRY_CLEARANCE = 25.0
EXIT_MARGIN = 2
ACTOR_SPACING = 2.0
GROUP_SPACING = 12.0
GUARD_RADIUS = 5.0
MAX_ACTORS = 32
MAX_ENTRY_ATTEMPTS = 16
MAX_ANCHOR_ATTEMPTS = 512


@dataclass(frozen=True)
class GroupPlacement:
    camel: tuple                 # (hex, type_id)
    guards: tuple                # ((hex, type_id), ...)

    @property
    def spawns(self):
        return (self.camel,) + self.guards


@dataclass(frozen=True)
class Placement:
    entry: int
    side: str
    groups: tuple

    @property
    def spawns(self):
        return tuple(spawn for group in self.groups for spawn in group.spawns)


def _groups(groups):
    groups = tuple(groups)
    if not 1 <= len(groups) <= 2:
        raise ValueError('A caravan needs one or two camel groups')
    clean = []
    for camel, guards in groups:
        guards = tuple(guards)
        if type(camel) is not int or camel not in CAMEL_TYPES or not guards:
            raise ValueError('A native cargo camel and its guards are required')
        if any(type(t) is not int or t <= 0 or t in CAMEL_TYPES for t in guards):
            raise ValueError('Invalid caravan guard')
        clean.append((camel, guards))
    if sum(t in BASHI_TYPES for camel, guards in clean for t in guards) > 1:
        raise ValueError('Only one chief belongs to the whole caravan')
    if sum(1 + len(guards) for camel, guards in clean) > MAX_ACTORS:
        raise ValueError('Too many caravan actors')
    return tuple(clean)


def _range(type_id, ranges):
    value = (ranges or {}).get(type_id, 0)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError('Invalid caravan firing range')
    return float(value)


def _terrain(loc, occupied):
    if type(loc.width) is not int or type(loc.height) is not int or loc.width <= 0 or loc.height <= 0:
        raise ValueError('Invalid native scene dimensions')
    size = loc.width * loc.height
    occupied = set(occupied)
    if any(type(c) is not int or not 0 <= c < size for c in occupied):
        raise ValueError('Invalid occupied hex')
    free = set(range(size)) - set(loc.obstacles) - occupied
    components, labels = [], {}
    for seed in sorted(free):
        if seed in labels:
            continue
        label = len(components)
        component = {seed}
        labels[seed] = label
        queue = deque([seed])
        while queue:
            cell = queue.popleft()
            for other in progression.hex_neighbours(cell, loc.width, loc.height):
                if other in free and other not in labels:
                    labels[other] = label
                    component.add(other)
                    queue.append(other)
        components.append(component)
    return free, components, labels


@dataclass(frozen=True)
class PreparedTerrain:
    """Immutable geometry for one operation, never a long-lived room cache."""
    signature: tuple
    occupied: frozenset
    free: frozenset
    components: tuple
    labels: object
    exits: object


def prepare(loc, *, occupied=(), exits=None):
    occupied = frozenset(occupied)
    free, components, labels = _terrain(loc, occupied)
    exits = _exits(loc, exits)
    signature = (loc.width, loc.height, frozenset(loc.obstacles), tuple(loc.entries),
                 tuple(sorted(exits.items())))
    return PreparedTerrain(signature, occupied, frozenset(free),
                           tuple(frozenset(c) for c in components), MappingProxyType(labels),
                           MappingProxyType(exits))


def _prepared(loc, occupied, exits, layout):
    if layout is None:
        return prepare(loc, occupied=occupied, exits=exits)
    occupied = frozenset(occupied)
    exits = _exits(loc, exits)
    signature = (loc.width, loc.height, frozenset(loc.obstacles), tuple(loc.entries),
                 tuple(sorted(exits.items())))
    if layout.signature == signature and layout.occupied == occupied:
        return layout
    # Live occupants/obstacles/passages may have changed since preparation.
    # Rebuild their connectivity instead of trusting an obsolete component map.
    return prepare(loc, occupied=occupied, exits=exits)


def _exits(loc, exits):
    value = travel.exit_sides(loc) if exits is None else exits
    size = loc.width * loc.height
    return {cell: side for cell, side in value.items()
            if type(cell) is int and 0 <= cell < size and side in travel.SIDES}


def _edge_distance(loc, cell, side):
    x, y = cell % loc.width, cell // loc.width
    return {travel.W:x, travel.E:loc.width-1-x, travel.N:y, travel.S:loc.height-1-y}[side]


def _entries(loc, side, exits, free, labels):
    edge = {cell for cell, value in exits.items() if value == side and cell in free}
    if not edge:
        return []
    accepted = {labels[cell] for cell in edge}
    pool = {cell for cell in loc.entries if cell in free
            and _edge_distance(loc, cell, side) <= travel.EDGE_BAND}
    for cell in edge:
        pool.update(other for other in progression.hex_neighbours(cell, loc.width, loc.height)
                    if other in free and other not in exits)
    pool = {cell for cell in pool if labels[cell] in accepted}
    if not pool:
        pool = edge
    middle = ((loc.height//2)*loc.width + (0 if side == travel.W else loc.width-1)
              if side in (travel.W, travel.E) else
              loc.width//2 + (0 if side == travel.N else (loc.height-1)*loc.width))
    return sorted(pool, key=lambda cell: (cell in exits, mobs.hex_distance(cell, middle, loc.width), cell))


def _expand(loc, seeds, depth, free=None):
    reached = set(seeds)
    frontier = reached
    for _step in range(depth):
        frontier = {other for cell in frontier
                    for other in progression.hex_neighbours(cell, loc.width, loc.height)
                    if other not in reached and (free is None or other in free)}
        reached.update(frontier)
    return reached


def _clear_entry(loc, entry, cell, type_id, ranges):
    return mobs.hex_distance(entry, cell, loc.width) > max(ENTRY_CLEARANCE, _range(type_id, ranges) + 1)


def _cluster(loc, camel, guards, anchor, pool, component, used, entry, ranges, rng):
    if not _clear_entry(loc, entry, anchor, camel, ranges):
        return None
    nearby = [cell for cell in sorted(_expand(loc, (anchor,), 6, component)) if cell in pool and cell not in used
              and ACTOR_SPACING <= mobs.hex_distance(cell, anchor, loc.width) <= GUARD_RADIUS]
    rng.shuffle(nearby)
    chosen = []
    # Fit the longest range first, without changing the caller's actor order.
    for index in sorted(range(len(guards)), key=lambda i: _range(guards[i], ranges), reverse=True):
        kind = guards[index]
        cell = next((cell for cell in nearby if cell not in used
                     and _clear_entry(loc, entry, cell, kind, ranges)
                     and all(mobs.hex_distance(cell, other, loc.width) >= ACTOR_SPACING
                             for other in (anchor, *used, *(c for c, _i in chosen)))), None)
        if cell is None:
            return None
        chosen.append((cell, index))
    ordered = sorted(chosen, key=lambda row: row[1])
    return GroupPlacement((anchor, camel), tuple((cell, guards[index]) for cell, index in ordered))


def plan(loc, groups, side, *, occupied=(), ranges=None, rng=None, exits=None, layout=None):
    """Place every requested actor, or None; never silently trim a group.

    groups is [(native_camel_type, (guard_type, ...)), ...]. ranges is the
    manager's ready type->range mapping; omitted ranges retain a geometric 25
    hex entry clearance. Explicit exits is for synthetic geometry/fixtures.
    """
    groups = _groups(groups)
    if side not in travel.SIDES:
        raise ValueError('Unknown crossed side')
    for camel, guards in groups:
        for kind in (camel, *guards):
            _range(kind, ranges)
    rng = rng if rng is not None else random.Random()
    layout = _prepared(loc, occupied, exits, layout)
    free, components, labels, exits = layout.free, layout.components, layout.labels, layout.exits
    entries = _entries(loc, side, exits, free, labels)
    # Plan-only clearance is not needed by landmark/free-entry callers.
    margins = _expand(loc, set(exits) | {c for c in loc.entries if c in free}, EXIT_MARGIN)
    roomy = {cell for cell in free if cell not in margins
             and len(progression.hex_neighbours(cell, loc.width, loc.height)) == 6
             and all(other in free for other in progression.hex_neighbours(cell, loc.width, loc.height))}
    for entry in entries[:MAX_ENTRY_ATTEMPTS]:
        component = components[labels[entry]]
        pool = roomy & component
        anchors = [cell for cell in sorted(pool)
                   if _clear_entry(loc, entry, cell, groups[0][0], ranges)]
        rng.shuffle(anchors)
        budget = [MAX_ANCHOR_ATTEMPTS]

        def place(index, done, used):
            if index == len(groups):
                return tuple(done)
            camel, guards = groups[index]
            for anchor in anchors:
                if budget[0] <= 0:
                    return None
                if anchor in used or any(mobs.hex_distance(anchor, previous.camel[0], loc.width) < GROUP_SPACING
                                         for previous in done):
                    continue
                budget[0] -= 1
                group = _cluster(loc, camel, guards, anchor, pool, component, used, entry, ranges, rng)
                if group is None:
                    continue
                result = place(index+1, done+[group], used | {cell for cell, kind in group.spawns})
                if result is not None:
                    return result
            return None

        placed = place(0, [], set())
        if placed is not None:
            return Placement(entry, side, placed)
    return None


def landmark_cell(loc, spawns, *, occupied=(), rng=None, layout=None):
    """One shared research site near the caravan, on its connected ground."""
    spawns = tuple(spawns)
    if not spawns:
        return None
    layout = _prepared(loc, occupied, None, layout)
    free, components, labels = layout.free, layout.components, layout.labels
    anchor = spawns[0][0]
    if anchor not in free:
        return None
    actors = {cell for cell, kind in spawns}
    component = components[labels[anchor]]
    exits = set(layout.exits)
    candidates = [cell for cell in sorted(component - actors - exits - set(loc.entries))
                  if 2 <= mobs.hex_distance(anchor, cell, loc.width) <= 7
                  and all(mobs.hex_distance(cell, other, loc.width) >= ACTOR_SPACING
                          for other in actors)]
    (rng if rng is not None else random.Random()).shuffle(candidates)
    return candidates[0] if candidates else None


def free_entry(loc, side, spawns, *, occupied=(), ranges=None, exits=None, layout=None):
    """Choose another free entry to the same actors; never create a new pack."""
    if side not in travel.SIDES:
        raise ValueError('Unknown crossed side')
    spawns = tuple(spawns)
    size = loc.width * loc.height
    if (not spawns or len(spawns) > MAX_ACTORS or any(type(cell) is not int or not 0 <= cell < size
                          or type(kind) is not int or kind <= 0 for cell, kind in spawns)
            or len({cell for cell, kind in spawns}) != len(spawns)):
        raise ValueError('Invalid existing caravan placement')
    if any(cell in loc.obstacles for cell, kind in spawns):
        return None
    for cell, kind in spawns:
        _range(kind, ranges)
    spawn_cells = {cell for cell, kind in spawns}
    occupied = set(occupied)
    layout = _prepared(loc, occupied - spawn_cells, exits, layout)
    free, components, labels, exits = layout.free, layout.components, layout.labels, layout.exits
    for entry in _entries(loc, side, exits, free, labels):
        if entry in occupied or entry in spawn_cells:
            continue
        component = components[labels[entry]]
        if all(cell in component and _clear_entry(loc, entry, cell, kind, ranges) for cell, kind in spawns):
            return entry
    return None
