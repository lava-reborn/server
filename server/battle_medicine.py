"""Short, process-local medicine cooldown shared by a character's sessions.

No per-tick writes or database queries. One expiry callback removes each
active entry; room transitions and reconnects share the Store's deadline.
"""
import asyncio
import math

COOLDOWN_SECONDS = 6.0
AFRO_COOLDOWN_SECONDS = 3.0
PREMIUM_COOLDOWN_SECONDS = 4.5
DESCRIPTION = 'Усталость после использования боевой медицины'


def duration(type_id):
    """The committed dose sets one shared deadline, regardless of next item."""
    import items
    _root, name = items.catalogue().get(type_id, (None, ''))
    if items.battle_medicine(type_id) and items.premium(type_id):
        return PREMIUM_COOLDOWN_SECONDS
    return AFRO_COOLDOWN_SECONDS if name.startswith('Med_Battle_') and name.endswith('_A') else COOLDOWN_SECONDS


def remaining_ms(store, char_id, now):
    deadlines = getattr(store, '_battle_medicine_deadlines', None)
    if not deadlines:
        return 0
    deadline = deadlines.get(char_id, 0)
    remaining = deadline - now
    if remaining <= 0:
        deadlines.pop(char_id, None)
        return 0
    return min(int(COOLDOWN_SECONDS * 1000), max(1, math.ceil(remaining * 1000 - 1e-6)))


def validate_duration(duration):
    """Validate extension output before the caller spends medicine or AP."""
    if isinstance(duration, bool):
        raise ValueError("Invalid battle medicine cooldown")
    try:
        duration = float(duration)
    except (TypeError, ValueError):
        raise ValueError("Invalid battle medicine cooldown") from None
    if not math.isfinite(duration) or not 0 < duration <= COOLDOWN_SECONDS:
        raise ValueError("Invalid battle medicine cooldown")
    return duration


def start(store, char_id, now, duration=COOLDOWN_SECONDS):
    duration = validate_duration(duration)
    deadlines = getattr(store, '_battle_medicine_deadlines', None)
    if deadlines is None:
        deadlines = {}
        store._battle_medicine_deadlines = deadlines
    deadline = now + duration
    deadlines[char_id] = deadline

    def expire():
        if deadlines.get(char_id) == deadline:
            deadlines.pop(char_id, None)

    asyncio.get_running_loop().call_later(duration, expire)
    return math.ceil(duration * 1000)
