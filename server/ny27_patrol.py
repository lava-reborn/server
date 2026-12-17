"""Deterministic seasonal encounter rules. Times are seconds, distances in map cells."""
from dataclasses import dataclass
from math import hypot

import new_year as ny

CORNERS = ((5973, 1726), (5987, 1726), (5987, 1716), (5973, 1716))
SPEED = .2
WAIT = 15
ROUND = 300
INTERVAL = 600
# Estimated four-player damage per second over 90s, ordinary weapons, levels 6..18.
FOUR_DPS = dict(enumerate((77, 93, 97, 112, 118, 133, 144, 157, 174, 174, 179, 234, 235), 6))


def position(elapsed):
    """Stop at each of four corners. Reaching A again ends this pass."""
    if not 0 <= elapsed < ROUND:
        return None
    for i, (x, y) in enumerate(CORNERS):
        if elapsed < WAIT:
            return x, y, i
        elapsed -= WAIT
        a, b = CORNERS[(i + 1) % len(CORNERS)]
        seconds = hypot(a - x, b - y) / SPEED
        if elapsed < seconds:
            p = elapsed / seconds
            return x + (a - x) * p, y + (b - y) * p, i
        elapsed -= seconds


@dataclass(frozen=True)
class Hero:
    cid: int
    account: int
    party: int
    level: int
    x: float
    y: float
    eligible: bool


class Patrol:
    """One controller per world. Call tick before handling a contact or confirmation."""
    def __init__(self):
        self.slot = -1
        self.party = None
        self.busy = False
        self.blocked = set()
        self.at = None

    def tick(self, now):
        if self.busy:
            return None
        if not ny.enabled('patrol', now):
            self.at = self.party = None
            return None
        slot = int((now - ny.OPEN) // INTERVAL)
        if self.party is not None:
            if now < self.until:
                return self.at
            self.blocked.add((self.party, self.at[2]))
            self.start += 30
            self.party = None
        if self.slot != slot and (self.at is None or now >= self.start + ROUND):
            self.slot = slot
            self.start = ny.OPEN + slot * INTERVAL
            self.blocked.clear()
        self.at = position(now - self.start)
        return self.at

    def contact(self, now, hero):
        at = self.tick(now)
        if (not at or self.party is not None or not hero.eligible or not hero.party
                or not 6 <= hero.level <= 18 or (hero.party, at[2]) in self.blocked
                or hypot(hero.x - at[0], hero.y - at[1]) > .3):
            return False
        self.party, self.leader, self.until = hero.party, hero.cid, now + 30
        return True

    def start_fight(self, now, confirmed):
        at = self.tick(now)
        if not at or self.party is None or not 3 <= len(confirmed) <= 5:
            return False
        if not valid_group(confirmed, self.leader, self.party) or any(
                hypot(h.x - at[0], h.y - at[1]) > 1 for h in confirmed):
            return False
        self.busy = True
        self.at = self.party = None
        return True

    def finish(self, now):
        self.busy = False
        self.slot = int((now - ny.OPEN) // INTERVAL)
        self.start = ny.OPEN + self.slot * INTERVAL - ROUND


def valid_group(heroes, leader, party):
    levels = [h.level for h in heroes]
    return (3 <= len(heroes) <= 5 and len({h.account for h in heroes}) == len(heroes)
            and leader in {h.cid for h in heroes} and max(levels) - min(levels) <= 2
            and all(h.eligible and 6 <= h.level <= 18 and h.party == party for h in heroes))


def boss_pool(dps_four, size):
    if dps_four <= 0 or size not in (3, 4, 5):
        raise ValueError('Invalid encounter profile')
    return round(dps_four * 90 * {3: .8, 4: 1, 5: 1.2}[size])


def target(current, visible_threat):
    """Caller supplies only visible enemies and effective damage + healing over 10 s."""
    if not visible_threat:
        return None
    best = max(visible_threat, key=visible_threat.get)
    if current in visible_threat and visible_threat[best] <= 1.25 * visible_threat[current]:
        return current
    return best


class Frost:
    def __init__(self):
        self.thresholds = [70, 35]
        self.cast_at = None
        self.last_white = float('-inf')

    def speak(self, now, line):
        if self.cast_at is None and now - self.last_white >= 15:
            self.last_white = now
            return 'white', line, 3

    def action(self, now, percent):
        if percent <= 0:
            self.cast_at = None
            return 'yield', None
        if self.cast_at is not None:
            if now < self.cast_at:
                return 'wait', None
            self.cast_at = None
            return 'wave', .35
        if self.thresholds and percent <= self.thresholds[0]:
            self.thresholds.pop(0)
            self.cast_at = now + 3
            return 'warn', ('red', '! Морозная волна! Уходите!', 3)
        return 'attack', .25
