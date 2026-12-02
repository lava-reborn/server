"""Cthulhu recipes and owner-approved caravan drops (2026-12-02).

Guard pages use one fixed 25-percent roll, independent of scanner/active
quests; chiefs carry one clasp. This module creates no caravan encounters.
"""

GUSTAV = 1953
LOCATION = 74  # Native Dongola railway dead end, 5877:2009; do not move him.
PAGES = tuple(range(4719, 4735))
CHAPTERS = (4714, 4715, 4716, 4717)
CLASP = 4718
BOOK = 4713
CHAPTER_PAGES = {chapter: PAGES[i * 4:(i + 1) * 4]
                 for i, chapter in enumerate(CHAPTERS)}
CHAPTER_QUESTS = dict(zip(CHAPTERS, range(18450, 18454)))
ASSEMBLY = 18454
RETURN = 18455
REWARD_AFRO = 75000  # Owner-approved Reborn adaptation; archive says 80,000.
KEPT_ON_DEATH = frozenset((BOOK, *CHAPTERS, *PAGES))
AUCTION_ONLY = frozenset((BOOK, *CHAPTERS))
PAGE_CHANCE = 0.25
GUARD_FAMILIES = (
    (1930, 1931, 1932, 1933, 1979, 1980),
    (1935, 1936, 1937, 1938, 1981, 1982),
    (1940, 1941, 1942, 1943, 1983, 1984),
    (1945, 1946, 1947, 1948, 1985, 1986),
)
CHIEFS = frozenset((1929, 1934, 1939, 1944))
SOURCE_MAPPING = {guard: CHAPTER_PAGES[chapter]
                  for guards, chapter in zip(GUARD_FAMILIES, CHAPTERS)
                  for guard in guards}
SOURCE_MAPPING.update({chief: (CLASP,) for chief in CHIEFS})


def loot(mob_type, rng):
    """One fixed roll; caller retains ordinary coast/grey-loot gates.

    No scanner, player-level or active-quest input can multiply this drop.
    Chiefs need no random draw. Guards choose one page only after success.
    """
    choices = SOURCE_MAPPING.get(mob_type)
    if choices is None:
        return []
    if mob_type in CHIEFS:
        return [(CLASP, 1)]
    return [(rng.choice(choices), 1)] if rng.random() < PAGE_CHANCE else []
