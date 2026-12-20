"""Dongola's restored Prototype: explicit profile and separate one-off assembly.

Identity/art: original objects.xml 1314 universal_quest_rifle.
Published numbers: original wiki Прототип, revision 15728 (2013-10-06).
The original client links its four-part assembly to Technomaster in Dongola.
Owner adaptations (2026-12-01): once per character, level 13, equal random
parts, personal/non-auctionable, retained on death, no weapon specialization.
Reload 4 AP / 1.5 s and zero independent stamina damage were agreed where
the historical article has no numbers. Ordinary armour/ammunition still
redirect health damage to stamina; this is not armour-piercing true damage.
Critical/anti-critical use ordinary rifle attribute weights without a
specialization term (owner adaptation); gear and effects still apply.
"""

WEAPON = 1314
PARTS = (1310, 1311, 1312, 1313)
LEGACY_ASSEMBLY = 703
ASSEMBLY = 18403
OTHER_WEAPON = 6  # Outside the six specialized classes; native rifle stance.
KEPT_ON_DEATH = frozenset((WEAPON, *PARTS))
FULL_REPAIR_COST = 750000
# Ordinary repair rmod is 0.3; keep this independent of the resale price.
REPAIR_VALUATION = FULL_REPAIR_COST * 10 // 3
CALIBRES = ('7.62х39мм', '7.62х51мм НАТО', '5.56х45мм НАТО', '7.62х54R')
NAME = 'Прототип'
DESCRIPTION = 'Единственное, что известно об этом устройстве — скорее всего это оружие.'


CELLAR_RETURN = 18502
CELLAR_PAID = 704
CELLAR_BOX = 700


def cellar_allowed(store, char_id, kind):
    """Each paid entry covers one box reward, including unused legacy visits."""
    if kind not in (CELLAR_RETURN, CELLAR_PAID, CELLAR_BOX):
        return True
    # Hand-ins are serialized per character. The wall clock can move backwards.
    rows = store.db.execute(
        "SELECT type FROM char_quests_done WHERE char_id = ? AND type IN (699, 700, 704, 707, 18502)"
        " ORDER BY id", (char_id,)).fetchall()
    # Old visits could be paid back to back. An unmatched old box must
    # never consume a later payment, so a plain difference of counts is unsafe.
    pending = 0
    for row in rows:
        if row["type"] == CELLAR_BOX:
            pending = max(0, pending - 1)
        elif row["type"] in (699, CELLAR_PAID):
            pending += 1
    if kind == CELLAR_PAID:
        return pending == 0 and any(row["type"] == CELLAR_BOX for row in rows)
    if kind == CELLAR_BOX:
        # Even with older unused payments, an interrupted exit cannot
        # authorize a second box until the next entry through Naim.
        return pending > 0 and rows[-1]["type"] in (699, CELLAR_PAID, CELLAR_RETURN)
    return pending > 0


def profile():
    """Fresh lists for the wire; disabled modes use finite harmless fillers."""
    return dict(weapon_type=OTHER_WEAPON, cost=48500, g_cost=0, weight=14200,
                exchang=0, quest=0, max_break_abs=30, clip_size=30,
                repair_cost=REPAIR_VALUATION, repair_mod=1, repair_factory_scale=1,
                need_skills_m=2, need_skills=[13], need_specs_m=0, need_specs=[],
                h_damage_min=[750, 0, 0], h_damage_max=[750, 0, 0],
                st_damage_min=[0, 0, 0], st_damage_max=[0, 0, 0],
                fire_mods=[1, 0, 0], fire_costs=[30, 1, 1],
                fire_times=[1500, 0, 0], reload_time=1500, reload_cost=4,
                max_range=[12, 1, 1], opt_range=[8, 1, 1],
                end_opt_range=[12, 1, 1], target_size=[0.396, 1, 1],
                piercing=[1, 1, 1])
