"""Firearm recovery from native firing frames; legacy blade cadence."""
from functools import lru_cache
import json
import math
from pathlib import Path

import items

@lru_cache(maxsize=1)
def sequences():
    return json.loads((Path(__file__).resolve().parents[1] / 'data/action_animation.json').read_text(encoding='utf-8'))


def duration_ms(session, params=None, shots=1, *, aimed_for=0, mode=0):
    """Weapon aim/strike time is authoritative; add no cosmetic recovery.

    Bare fists have no separate strike timer, so their native sequence
    remains their cadence. Medicine cooldowns and reload timers are separate.
    """
    if params:
        return 0
    return native_duration_ms(session, params, shots, aimed_for=aimed_for)


def frame_counts(session, params=None, shots=1, *, include_lowering=True, model_look=None):
    params = params or {}
    if params.get('weapon_type') is not None:
        kind = 'pistol' if params['weapon_type'] == items.PISTOL else 'rifle'
        cycles = 1 if params['weapon_type'] == items.SHOTGUN else max(1, shots)
    else:
        kind = 'knife' if params else 'fist'
        cycles = 1
    look = model_look
    if look is None:
        look = getattr(session.inv, 'look', 0) or (getattr(session, 'active', None) or {}).get('sex', 0)
    data = sequences()
    fallback = data['models']['0']
    model = data['models'].get(str(look), fallback)
    sequence = model.get(kind, fallback[kind])
    frames = sequence['fire'] * cycles
    if include_lowering:
        frames += sequence['fire_out']
    return sequence['fire_in'], frames


def native_duration_ms(session, params=None, shots=1, *, aimed_for=0):
    raising, frames = frame_counts(session, params, shots)
    rate = sequences()['frame_rate']
    raise_ms = max(0, raising * 1000 / rate - max(0, aimed_for) * 1000)
    # Round once, upwards; a partial frame must not release an attack early.
    return math.ceil(raise_ms + frames * 1000 / rate)
