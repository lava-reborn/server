"""Explicit completion of missing A/G services (owner request 2026-10-24).
Native Lewis Q services restored from their archived articles, 2026-12-04.

Use documented Mod tables, not every placeholder modification in objects.xml.
Starter weapons have no Mod tables: damage and precision are designed services.
Samostrel uses existing level-1 blueprints, available to a level-0 player.
All existing recipes and their identifiers remain authoritative.
"""
import json
import copy
from pathlib import Path


DATA = Path(__file__).resolve().parent


def residence_additions(existing):
    """P recipes inherit the exact A/G masters, thresholds and blueprint.

    For a distinct A/G pair only the A blueprint applies to P; shared and
    single blueprints keep their existing lines. No extra blueprint loot
    slots, currencies, experience or repeat upgrades are introduced.
    """
    import craft
    import items
    import names
    import residence_gear as gear
    afro = gear.market_afro_counterparts()
    public = {source: p for p, gold in gear.COUNTERPARTS.items()
              if items.root_of(p) == items.FIRE_ARM for source in (gold, afro[gold])}
    paired_afro = {(public[c['gun']], c['effect'])
                   for row in existing for c in (row['craft'],)
                   if c.get('family') == 'upgrade' and c.get('gun') in public
                   and c.get('line') == 'A' and craft.blueprint_line(c['blueprint']) == 'A'}
    outputs = {(r['base'], r['effect']): t for t, r in gear.MODIFICATIONS.items()}
    personal = {public_type: own for own, public_type in gear.PERSONAL_REWARDS.items()}
    made, seen = [], set()
    for row in existing:
        c = row['craft']
        gun = public.get(c.get('gun'))
        if c.get('family') != 'upgrade' or gun is None:
            continue
        if (c.get('line') == 'G' and craft.blueprint_line(c['blueprint']) == 'G'
                and (gun, c['effect']) in paired_afro):
            continue
        result = outputs[gun, c['effect']]
        variants = [(gun, result)]
        if gun in personal and result in personal:
            variants.append((personal[gun], personal[result]))
        for source, target in variants:
            identity = (source, target, c['blueprint'], tuple(row['give']), tuple(row['take']))
            if identity in seen:
                continue
            seen.add(identity)
            p = copy.deepcopy(row)
            p.pop('type', None)
            title = names.text(items.STRING_ID_OFFSET + source).split('$')[0]
            blueprint = names.text(items.STRING_ID_OFFSET + c['blueprint']).split('$')[0]
            # New blueprint labels may not yet be installed on the first build.
            if blueprint.startswith('#') and c['key'].startswith('upgrade:abu_hamed:mod_'):
                blueprint = row['name'].rsplit(': ', 1)[1].capitalize() + ' (18у)'
            p.update(name=title + ': ' + blueprint,
                     start=('Хочешь улучшить своё оружие? Мне нужен соответствующий чертёж '
                            'и само оружие.<Br><Br><b>Задача:</b> принести %s и чертёж «%s».'
                            '<Br><Br>Каждый экземпляр оружия можно улучшить только один раз.'
                            % (title, blueprint)),
                     objs=[dict(obj=source, num=1), dict(obj=c['blueprint'], num=1)],
                     rew_obj=[target], num_rew_obj=[1],
                     why='Owner 2026-12-08: P counterpart accepts this existing A/G blueprint; '
                         'P stats, status, binding and wear remain intact. No new drop source.')
            p['craft'].update(gun=source, mod=target, line='P',
                              key=c['key'] + ':residence-' + str(source))
            made.append(p)
    return made
FAMILIES = {
    "pistols_1_lvl_0": "halfa",
    "assault_rifle_1_lvl_1": "halfa",
    "pistols_1_lvl_6": "halfa",
    "sub_machine_guns_1_lvl_9": "dongola",
    "sub_machine_guns_2_lvl_9": "dongola",
    "sub_machine_guns_1_lvl_10": "dongola",
    **{"shotgun_%d_lvl_%d" % (i, level): "halfa"
       for level in range(9, 13) for i in (1, 2)},
    "machine_gun_0_lvl_16": "dongola",
    "machine_gun_2_lvl_16": "dongola",
    "assault_rifle_1_lvl_17": "abu_hamed",
}
STARTERS = {"pistols_1_lvl_0", "assault_rifle_1_lvl_1"}
# The old family index calls the native Q Lewis its A member.
# Keep its original variant at the existing class master.
NATIVE_Q_GUNS = frozenset((25145,))
# Missing ordinary A assembly services through the released level-17 ladder.
# Existing native recipes (including their parts, fees and XP) keep precedence.
# Halfa's shotgun bench also serves 9-12: the later towns have no such bench.
ASSEMBLY_GUNS = {
    'halfa': (25562, 25566, 25576, 25671, 25691, 25856, 25866,
              25983, 25996, 26009, 26022, 26035, 26048, 26061, 26074),
    'dongola': (25006, 25185, 25373, 25389, 25469, 25514, 25540, 25755, 25771),
    'abu_hamed': (25319,),
}
MISSING_GUNS = frozenset({
    25562, 26242, 25657, 25320, 25145,
    25373, 25374, 25389, 25390, 25405, 25406,
    25983, 25984, 25996, 25997, 26009, 26010, 26022, 26023,
    26035, 26036, 26048, 26049, 26061, 26062, 26074, 26075,
})


def owns_recipe(row):
    """Keep completion keys stable even if a repaired source row now resolves."""
    c = row["craft"]
    if c.get("key", "").startswith("upgrade:festival:"):
        return False
    return c["gun"] in MISSING_GUNS or (c["gun"] == 25006 and c["effect"] == "attrition_x2")


def assembly_additions(city, existing, salvage, *, service, native=()):
    """Use each gun's existing salvage tier; preserve native assembly rows.

    No new part, premium/gold output, high-level release or salvage economy.
    New services use the native assembly XP for the same weapon class.
    """
    import craft
    import items
    import names

    wanted = ASSEMBLY_GUNS.get(city['name'], ())
    seen = {r['craft']['gun'] for r in existing}
    references = [*native, *existing]
    out = []
    for gun in wanted:
        if gun in seen:
            continue
        weapon, level = craft.salvageable(gun) or (None, None)
        if (weapon is None or level > 17 or items.acquisition_blocked(gun)
                or items.out_of_game(gun) or items.premium(gun)):
            raise ValueError('Unreleased assembly completion: %s' % gun)
        bench = next((r for r in salvage if r['craft']['weapon'] == weapon
                      and r['craft']['levels'][0] <= level <= r['craft']['levels'][1]), None)
        smith = city.get('gunsmiths', {}).get(weapon)
        candidates = [r for r in references if r['craft']['weapon'] == weapon
                      and craft.gun_level(r['craft']['gun']) <= 17]
        if bench is None or smith is None or not candidates:
            raise ValueError('Missing assembly bench or native XP reference: %s' % gun)
        reference = min(candidates, key=lambda r: (
            abs(craft.gun_level(r['craft']['gun']) - level),
            craft.gun_level(r['craft']['gun']), r['craft']['gun']))
        parts = [{'obj': r['obj'], 'num': 1} for r in bench['rew_random']]
        title = names.text(items.STRING_ID_OFFSET + gun).split('$', 1)[0] + ' (A)'
        part_names = ', '.join(names.text(items.STRING_ID_OFFSET + r['obj']).split('$', 1)[0]
                               for r in parts)
        row = dict(
            kind='bring_l_obj', name=title,
            start=('Для сборки модели «%s» нужны детали.<Br><Br><b>Задача:</b> '
                   'принести по одной детали: %s.' % (title, part_names)),
            notfinish='Жду от тебя деталей.', finish='Готово, пользуйся.',
            give=[smith], take=[smith], objs=parts, rew_obj=[gun], num_rew_obj=[1],
            rew_spec_xp=dict(reference.get('rew_spec_xp', {})),
            craft=dict(family='assembly', gun=gun, weapon=weapon,
                       key='assembly:%s:completion-%d' % (city['name'], gun)),
            why=('Owner 2026-12-07: complete missing assembly of released ordinary A guns. '
                 'Use the existing salvage class/level parts and native class assembly XP; '
                 'Halfa retains shotgun services through level 12. Existing recipes unchanged.'))
        out.append(service(city, row))
    return out


def additions(city, existing, *, blueprint, eligible, params, service,
              camp_mobs, titles):
    """New rows before numbering; callbacks use the builder's real catalogue.

    Halfa's shotgun masters also serve 9-12: Abri and Dongola have none.
    Its rifle apprentice handles the starter AK. Other cities keep their masters.
    """
    def load(name):
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    families = load("firearm_families.json")["lines"]
    wiki = load("items_wiki.json")["items"]
    seen = {(r["craft"]["gun"], r["craft"]["effect"])
            for r in existing if r.get("craft", {}).get("family") == "upgrade"}
    classes = {"pistols": "pistol", "assault_rifle": "assault",
               "shotgun": "shotgun", "sub_machine_guns": "smg", "machine_gun": "mg"}
    out = []
    for family, home in sorted(FAMILIES.items()):
        if home != city["name"]:
            continue
        entry = families[family]
        cls = classes[entry["cls"]]
        level = entry["level"]
        for line in ("A", "G"):
            gun = entry["members"].get(line)
            if str(gun) not in wiki or not eligible(gun):
                continue
            variant = "Q" if gun in NATIVE_Q_GUNS else line
            effects = {k.split(":", 1)[1] for k, t in entry["members"].items()
                       if k.startswith(line + ":") and str(t) in wiki}
            # A documented counterpart's service must not disappear merely
            # because this variant has no separate wiki article. Use only
            # existing matching modification types, never invent new items.
            effects |= {k.split(":", 1)[1] for k, t in entry["members"].items()
                        if k.startswith(("A:", "G:")) and str(t) in wiki
                        and entry["members"].get(line + ":" + k.split(":", 1)[1]) is not None}
            if not effects:
                # FN F2000 has no Mod tables: mirror the existing A recipes.
                bases = {entry["members"].get(v) for v in ("A", "G")}
                effects = {r["craft"]["effect"] for r in existing
                           if r.get("craft", {}).get("family") == "upgrade"
                           and r["craft"]["gun"] in bases}
            if family in STARTERS:
                effects = {"damage", "precision"}
            for effect in sorted(effects):
                if (gun, effect) in seen:
                    continue
                mod = entry["members"][line + ":" + effect]
                bp_level = max(level, 1)
                bp = blueprint(effect, bp_level, variant)
                if not eligible(mod) or not eligible(bp):
                    raise ValueError("missing completion item: %s %s %s" % (family, line, effect))
                if params(mod)["max_break_abs"] < params(gun)["max_break_abs"]:
                    raise ValueError("completion would reduce durability: %s" % mod)
                masters = city["masters"].get((cls, variant))
                if not masters:
                    raise ValueError("no completion master: %s %s %s" % (home, cls, line))
                name = wiki[str(gun)]["name_ru"] + (" (G)" if line == "G" else "")
                slot = {"obj": bp, "num": 1}
                chiefs = camp_mobs(city, bp_level, chiefs_only=True)
                if chiefs:
                    slot.update(mobs=chiefs, drop=0.1, one_of="craft_blueprint")
                craft = dict(family="upgrade", gun=gun, mod=mod, blueprint=bp,
                             effect=effect, line=variant, level=level,
                             key="upgrade:%s:completion-%d-%s" % (home, gun, effect))
                if bp_level != level:
                    craft["blueprint_level"] = bp_level
                row = dict(
                    kind="bring_l_obj", name="%s: %s" % (name, titles[effect].lower()),
                    start=("Хочешь улучшить свое оружие? Мне нужен соответствующий чертеж и, "
                           "собственно, само оружие.<Br><b>Задача:</b> принести %s и "
                           "Чертеж: %s (%dу)<Br><Br><b>Внимание!!! Каждый экземпляр оружия "
                           "можно улучшить только один раз.</b>" % (name, titles[effect], bp_level)),
                    notfinish="Само собой ничего не сделается.", finish="Готово, пользуйся.",
                    give=list(masters), take=list(masters),
                    objs=[{"obj": gun, "num": 1}, slot], rew_obj=[mod], num_rew_obj=[1],
                    craft=craft,
                    why=("DESIGNED, owner 2026-10-24: complete missing A/G upgrades with "
                         "existing items; documented Mod tables, or damage/precision for "
                         "starter weapons. Samostrel uses level-1 blueprints. "
                         "Halfa shotgun masters also serve levels 9-12; its rifle apprentice "
                         "serves the starter AK. No existing recipe is replaced."))
                if gun in NATIVE_Q_GUNS:
                    row["why"] = (
                        "RECOVERED: archived original-game Wiki quests «Lewis: вес» and "
                        "«Lewis: скорострельность», their native Mod II/X tables, and "
                        "Подмастерье Али at the Dongola machine-gun masters. Owner 2026-12-04: "
                        "restore only documented native Q modifications using existing "
                        "level-16 blueprints and the current service, wear and ammunition rules. "
                        "No weapon stats, prices, specializations or placeholder Mods changed.")
                out.append(service(city, row))
                seen.add((gun, effect))
    return out
