"""Approved passive magazine pages; one independent fixed roll per page.

Sources1/2 have direct archived New-Colonist evidence; the remaining
progression and5%/2.5% are owner-approved Reborn choices,2026-12-04.
The caller keeps coast/grey rules and owns durable corpse creation.
"""
PAGES = frozenset(range(420, 436))
FINAL = 232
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


def loot(mob_type, rng, wanted=None):
    """Passive normally; wanted restricts the existing grey recovery branch.

    No scanner input, ordinary-drop cap, second quest roll or missing-page
    selection. Duplicate pages remain ordinary goods for storage/trade.
    """
    pages, chance = SOURCES.get(mob_type, ((), 0))
    return [(page, 1) for page in pages
            if (wanted is None or page in wanted) and rng.random() < chance]
