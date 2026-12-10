"""Exact approved city rosters for the three existing mountain approaches.

Only replace the authored level-19 patrols; retain their cells and counts.
No masters, exits, event bosses or level-18 content are added.
"""
from collections import Counter

# Native ordinary combat profiles. Abu-Hamed's level-18 content stays closed.
PROFILES = {
    'halfa': (304, 308, 310, 305, 309),
    'dongola': (398, 400, 403, 401, 402),
    'abu_hamed': (765, 769, 770, 766, 772),
}
LEVELS = {'halfa': (6, 8), 'dongola': (14, 16), 'abu_hamed': (16, 17)}
# (coordinate, template, original identity, standing cells), in native order.
SCENES = {
    'halfa': (
        ('6016,1742', 6, 598, (2765, 4506, 7021, 7070, 7251)),
        ('6016,1743', 6, 623, (2765, 4506, 7021, 7070, 7251)),
        ('6016,1744', 6, None, (2702, 4506, 7021, 7070, 7251)),
        ('6016,1745', 6, None, (2702, 4506, 7006, 7021, 7252)),
        ('6015,1746', 3, None, (1097, 3336, 4760, 4904, 5388, 6178, 6870, 6957)),
        ('6016,1746', 15, None, (1437, 2092, 2257, 4202, 4503, 5476, 5909)),
        ('6017,1746', 9, None, (1363, 2397, 2997, 3623, 4531, 6194, 6689)),
    ),
    'dongola': (
        ('5908,2001', 6, 162, (2702, 4506, 7006, 7021, 7252)),
        ('5908,2002', 6, None, (2765, 4506, 7006, 7021, 7251)),
        ('5908,2003', 6, None, (2702, 4506, 7021, 7070, 7250)),
        ('5908,2004', 6, None, (2765, 4506, 7021, 7070, 7250)),
        ('5907,2005', 3, None, (1034, 3465, 4695, 4966, 5388, 6241, 6957, 6999)),
        ('5908,2005', 15, None, (1438, 2092, 3537, 4201, 4566, 5413, 5910)),
        ('5909,2005', 9, None, (1363, 2397, 2997, 3623, 4531, 6194, 6689)),
    ),
    'abu_hamed': (
        ('6211,1945', 6, 163, (2765, 4506, 7021, 7070, 7251)),
        ('6211,1946', 6, 53, (2765, 4506, 7021, 7070, 7251)),
        ('6211,1947', 6, None, (2765, 4506, 7021, 7070, 7250)),
        ('6211,1948', 6, None, (2702, 4506, 7006, 7021, 7251)),
        ('6210,1949', 3, None, (1034, 3465, 4695, 4903, 5388, 6178, 6935, 6957)),
        ('6211,1949', 15, None, (1442, 2284, 3602, 4267, 4631, 5604, 5843)),
        ('6212,1949', 9, None, (1363, 2397, 2997, 3623, 4531, 6130, 6690)),
    ),
}


def scenes():
    for city, rows in SCENES.items():
        profile = PROFILES[city]
        for key, template, source, positions in rows:
            x, y = map(int, key.split(','))
            ident = source if source is not None else x * 8192 + y
            yield key, city, template, ident, [(p, profile[i % len(profile)])
                                              for i, p in enumerate(positions)]


def approved_scene(key, record, actors):
    expected = EXPECTED.get(key)
    if expected is None:
        return False
    _city, template, ident, roster = expected
    return (record['id'] == ident and record['source_location'] == ident
            and record['template'] == template
            and Counter(actors) == Counter((p, t, 0) for p, t in roster))


EXPECTED = {key: (city, template, ident, roster)
            for key, city, template, ident, roster in scenes()}
