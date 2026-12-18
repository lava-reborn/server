"""Level 1-16 camp patrols outside Abu Hamed can drop any magazine page.

The original pairs still govern recovery of missing quest pages on grey
kills. Normal patrols use one roll, with a floor for lower-yield sources.
"""
ALL_PAGES = tuple(range(420, 436))
PAGES = frozenset(ALL_PAGES)
FINAL = 232
BASE_CHANCE = .08
# Two Abu Hamed patrols include level 16 fighters as well.
ABU_HAMED_CAMPS = frozenset((132, 168, 263))
BANDS = (
    ((420, 421), (259, 260, 261, 262, 263, 266, 267), .05),
    ((422, 423), (271, 272, 273, 274, 276, 277, 278, 280), .05),
    ((424, 425), (301, 302, 304, 306, 308), .05),
    ((426, 427), (315, 316, 317, 318, 319, 321, 322), .05),
    ((428, 429), (348, 349, 350, 351, 352, 353, 354, 355), .05),
    ((430, 431), (362, 363, 364, 365, 366, 367), .05),
    ((432, 433), (395, 396, 397, 398), .025),
    ((434, 435), (399, 401, 403, 405), .025),
)
SOURCES = {mob: (pages, chance) for pages, mobs, chance in BANDS for mob in mobs}


def loot(mob_type, rng, wanted=None, *, loc_id=None):
    pages, chance = SOURCES.get(mob_type, ((), 0))
    if wanted is not None:
        return [(page, 1) for page in pages if page in wanted and rng.random() < chance]
    # Match the actual patrol spawn. Camp interiors and other encounters
    # may reuse its fighter type, including as a caravan loot template.
    import world
    import mobs
    if loc_id is None or not 1 <= mobs.stats(mob_type).level <= 16:
        return []
    if not any(row.get('patrol') and row['patrol'] not in ABU_HAMED_CAMPS
               and row['type'] == mob_type for row in world.placed_in(loc_id)):
        return []
    rate = max(BASE_CHANCE, len(pages) * chance)
    return [(rng.choice(ALL_PAGES), 1)] if rng.random() < rate else []
