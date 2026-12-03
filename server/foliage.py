"""Approved plant collision contours; hard scenery always takes priority."""
from collections import namedtuple
from functools import lru_cache
from fractions import Fraction
import json
import math
from pathlib import Path
import re
from types import MappingProxyType

PATH = Path(__file__).resolve().parents[1] / 'data/foliage_cover.json'
PlantProfile = namedtuple('PlantProfile', 'footprints ground')


@lru_cache(maxsize=1)
def catalogue():
    raw = json.loads(PATH.read_text(encoding='utf-8'))
    share = raw.get('damage_share')
    if (raw.get('format') != 1 or isinstance(share, bool)
            or not isinstance(share, (int, float)) or not math.isfinite(share)
            or not 0 < share <= 1):
        raise ValueError('Invalid foliage damage share')
    profiles = {}
    for key, row in raw['profiles'].items():
        patterns = []
        for pattern in row['footprints']:
            if not pattern or len(pattern) > 20:
                raise ValueError('Invalid foliage footprint: ' + key)
            cells = []
            for dx, dy, codes in pattern:
                if (type(dx) is not int or type(dy) is not int or abs(dx) > 8 or abs(dy) > 8
                        or not isinstance(codes, str) or not codes or set(codes) - set('234')):
                    raise ValueError('Invalid foliage material: ' + key)
                cells.append((dx, dy, codes))
            if len({(x, y) for x, y, _ in cells}) != len(cells):
                raise ValueError('Duplicate foliage footprint cell: ' + key)
            patterns.append(tuple(cells))
        if not patterns:
            raise ValueError('Missing foliage footprint: ' + key)
        ground = tuple(sorted(tuple(cell) for cell in row['ground']))
        if ground not in patterns:
            raise ValueError('Unverified decorative plant contour: ' + key)
        profiles[key] = PlantProfile(tuple(patterns), ground)
    result = {}
    for row in raw['models']:
        key = row['type'], row['library'], row['id']
        if (key[0] not in ('ext', 'lib') or not all(isinstance(v, str) for v in key)
                or not key[2] or (key[0] == 'ext' and key[1]) or key in result):
            raise ValueError('Invalid foliage model key')
        result[key] = profiles[row['profile']]
    excluded = {(r['type'], r['library'], r['id']) for r in raw['excluded']}
    if excluded & result.keys():
        raise ValueError('Excluded scenery cannot be soft foliage')
    return share, MappingProxyType(result)


def damage_share():
    return catalogue()[0]


def damage_ratio():
    """An exact ratio: 90 * 0.7 must be 63, never 62 from float rounding."""
    ratio = Fraction(str(damage_share()))
    return ratio.numerator, ratio.denominator


def cells(txt, attrs, width, height):
    """Resolve complete plant contours once per location, never per bullet.

    Checked native plant obstacles become shoot-through cover. Pure visual
    plants use their canonical ground contour only where every cell is free.
    Movement, walls and excluded scenery retain
    their native grid. A sprite's depth front only reserves hard scenery;
    it never defines a plant collision footprint.
    """
    models = catalogue()[1]
    codes = {}
    match = re.search(r'<obstacles>(.*?)</obstacles>', txt, re.S)
    packed = ''.join(match[1].split()) if match else ''
    if len(packed) % 5:
        return frozenset()
    candidates, hard = [], {}

    def reserve(points):
        if not points:
            return
        left = max(0, min(x for x, _y in points))
        right = min(width - 1, max(x for x, _y in points))
        if right < left:
            return
        mask = ((1 << (right - left + 1)) - 1) << left
        for y in range(max(0, min(y for _x, y in points)),
                       min(height - 1, max(y for _x, y in points)) + 1):
            hard[y] = hard.get(y, 0) | mask

    try:
        for i in range(0, len(packed), 5):
            point = int(packed[i:i + 2], 16), int(packed[i + 2:i + 4], 16)
            codes.setdefault(point, set()).add(packed[i + 4].lower())
        for match in re.finditer(r'<sprite\b([^>]*)>(.*?)</sprite>', txt, re.S):
            at = dict(re.findall(r'(\w+)="([^"]*)"', match[1]))
            kind = at.get('type') or 'lib'
            key = kind, attrs.get('library', '') if kind != 'ext' else '', at.get('id', '')
            profile = models.get(key)
            templates = profile.footprints if profile else ()
            anchors = ''.join(match[2].split())
            front = ''.join(at.get('front', '').split())
            if len(anchors) % 4 or len(front) % 4:
                return frozenset()
            for i in range(0, len(anchors), 4):
                ax, ay = int(anchors[i:i + 2], 16), int(anchors[i + 2:i + 4], 16)
                complete = False
                attempted = []
                for template in templates:
                    footprint = [(ax + dx + (1 if ay % 2 and dy % 2 else 0), ay + dy, code)
                                 for dx, dy, code in template]
                    attempted.extend((x, y) for x, y, _code in footprint)
                    if all(0 <= x < width and 0 <= y < height
                           and len(codes.get((x, y), ())) == 1
                           and next(iter(codes[x, y])) in code
                           for x, y, code in footprint):
                        candidates.append([(x, y) for x, y, _code in footprint])
                        complete = True
                        break
                if complete:
                    continue
                ground = ([(ax + dx + (1 if ay % 2 and dy % 2 else 0), ay + dy)
                           for dx, dy, _code in profile.ground] if profile else [])
                if ground and all(0 <= x < width and 0 <= y < height and (x, y) not in codes
                                  for x, y in ground):
                    # An unobstructed decorative bush is cover too. Never
                    # clear a wall/water code under it to force this match.
                    candidates.append(ground)
                    continue
                if templates and (ax, ay) not in codes:
                    # Pure visual decoration has no movement obstruction of
                    # its own. It cannot reserve a hard box over another plant.
                    continue
                reserve(attempted)
                points = [(ax, ay)]
                for j in range(0, len(front) if len(front) > 4 else 0, 4):
                    dx = int(front[j:j + 2], 16) - 128
                    dy = int(front[j + 2:j + 4], 16) - 128
                    points.append((ax + dx + (1 if ay % 2 and dy % 2 else 0), ay + dy))
                reserve(points)
    except (ValueError, IndexError):
        return frozenset()
    return frozenset(y * width + x for footprint in candidates
                     if not any(hard.get(y, 0) & (1 << x) for x, y in footprint)
                     for x, y in footprint)


def ray_crossing(bushes, width, height, origin, direction, length, row_height, start_cell):
    """First foliage cell entered by a continuous ray, or None.

    Cell interiors match mobs.cell_at: a row-height strip, odd rows shifted
    by half a cell. Only crossed rows and columns are inspected; the full
    foliage catalogue/set is never scanned per bullet. Zero-length corner
    touches do not count; travelling along a shared edge does. Starting cell is excluded
    as in flight's native movement/body sampling.
    """
    if not bushes or length <= 0:
        return None
    ax, ay = origin
    ux, uy = direction
    eps = 1e-10

    def clipped(p, v, lo, hi, begin=0.0, end=length):
        if abs(v) < eps:
            return (begin, end) if lo - eps <= p <= hi + eps else None
        t1, t2 = (lo - p) / v, (hi - p) / v
        first, last = max(begin, min(t1, t2)), min(end, max(t1, t2))
        return (first, last) if last - first > eps else None

    min_y, max_y = sorted((ay, ay + uy * length))
    first_row = max(0, int(math.floor(min_y / row_height - .5)))
    last_row = min(height - 1, int(math.ceil(max_y / row_height + .5)))
    nearest = None
    for row in range(first_row, last_row + 1):
        span = clipped(ay, uy, (row - .5) * row_height, (row + .5) * row_height)
        if span is None:
            continue
        begin, end = span
        if nearest is not None and begin >= nearest:
            continue
        shift = .5 * (row % 2)
        x1, x2 = sorted((ax + ux * begin - shift, ax + ux * end - shift))
        left = max(0, int(math.floor(x1 - .5)))
        right = min(width - 1, int(math.ceil(x2 + .5)))
        for col in range(left, right + 1):
            cell = row * width + col
            if cell == start_cell or cell not in bushes:
                continue
            overlap = clipped(ax, ux, col + shift - .5, col + shift + .5, begin, end)
            if overlap is not None and (nearest is None or overlap[0] < nearest):
                nearest = overlap[0]
    return nearest
