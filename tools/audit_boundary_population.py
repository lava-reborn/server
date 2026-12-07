"""Read-only comparison of original inhabitants with the installed map snapshot."""
import argparse, collections, hashlib, json, os, sys
from pathlib import Path
from audit_boundary_runtime import approved_spawns
import mountain_trail_rosters
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))


# Owner-approved quest scenes. This is a coordinate-specific roster contract,
# not permission for these actor types on any other cell or in any other count.
RESTORED_QUEST_SCENES = {
    '5873,2010': dict(id=48113626, template=136, source_location=136,
                      exits=('E', 'S'), roster=((4192, 800, 0),)),
    '5912,1993': dict(id=48433097, template=134, source_location=134,
                      exits=('N', 'E', 'S', 'W'),
                      roster=((1882, 802, 0), (2921, 802, 0), (3024, 802, 0),
                              (3225, 802, 0), (3635, 802, 0), (3744, 801, 0),
                              (3814, 802, 0), (3913, 802, 0), (4561, 802, 0),
                              (4766, 802, 0), (5230, 802, 0), (6036, 802, 0),
                              (6755, 802, 0))),
}


def restored_quest_scene(key, record, actors):
    """Allow only the two exact scenes, including their native hex roster."""
    approved = RESTORED_QUEST_SCENES.get(key)
    return bool(approved
                and all(record.get(field) == approved[field]
                        for field in ('id', 'template', 'source_location'))
                and set(record.get('allowed_exits', ())) == set(approved['exits'])
                and collections.Counter(actors) == collections.Counter(approved['roster']))


def draft_choices(doc):
    """Compare either resolved editor previews or the saved manual draft marks."""
    if 'boundary_preview' in doc:
        return {key: row['template'] for key, row in doc['boundary_preview']['placements'].items()}
    if isinstance(doc.get('scene_edits'), dict):
        return doc['scene_edits']
    raise ValueError('Draft has neither preview placements nor saved scene edits')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--manifest', type=Path, required=True)
    ap.add_argument('--draft', type=Path, help='Optional local comparison; requires --previous-draft')
    ap.add_argument('--previous-draft', type=Path, help='Optional local comparison; requires --draft')
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args()
    os.environ['LAVA_BOUNDARY_WORLD'] = 'off'
    import world, rooms, boundary_world as bw, camp_elites, encounters
    manifest = json.loads(args.manifest.read_bytes())
    if bool(args.draft) != bool(args.previous_draft):
        ap.error('--draft and --previous-draft must be supplied together')
    a, b = {}, {}
    if args.draft is not None:
        a = draft_choices(json.loads(args.previous_draft.read_bytes()))
        b = draft_choices(json.loads(args.draft.read_bytes()))
    types = world.mob_types()
    original_cells = {**world.borders(), **world.settlements(), **world.eden_map.CELL_TO_LOC}
    for ident in world.placements():
        if world.is_wilderness(ident):
            original_cells.setdefault(world.unpack(ident), ident)
    ids = set(world.static_ids()) | set(world.placements()) | set(original_cells.values())
    ids.update(r['source_location'] for r in manifest['cells'].values())
    before, escorts, titles = {}, {}, {}
    native_files = {}
    for i, ident in enumerate(sorted(ids), 1):
        # Only native XML bytes are cached. Every coordinate's hand placements,
        # camp filling and filtered roster are still evaluated independently.
        path = world.source_path_for(ident)
        if not path:
            continue
        if path not in native_files:
            text = Path(path).read_text(encoding='utf-8-sig')
            native_files[path] = any(int(c[4:8], 16) for c in world._chunks(text, 'mobs', 8))
        if not native_files[path] and not world.placed_in(ident) and not world.camp_fill(ident):
            before[ident] = []
            continue
        loc = world.location(ident)
        room = rooms.Room(loc, rooms.IdAllocator(), types)
        before[ident] = sorted((n.cell, n.type_id, n.root) for n in room.npcs.values())
        escorts[ident] = sorted((room.npcs[e].cell, room.npcs[e].type_id) for e in room.escorts)
        titles[ident] = (loc.title, loc.fn)
        if i % 2000 == 0:
            print('Baseline identities', i, flush=True)
        world._CACHE.clear()
    print('Original rosters collected:', len(before), flush=True)

    os.environ['LAVA_BOUNDARY_WORLD'] = str(args.manifest)
    for fn in (bw.manifest, bw.by_id, bw.blocked_cells, bw.regions, bw.overlay_path):
        fn.cache_clear()
    world._CACHE.clear()
    errors, additions, retired = [], collections.Counter(), []
    quest_scenes = {}
    patrol_overlays = {}
    trail_scenes = {}
    for key in mountain_trail_rosters.EXPECTED.keys() - manifest['cells'].keys():
        errors.append(dict(cell=key, problem='mountain_trail_scene_missing'))
    for key in RESTORED_QUEST_SCENES.keys() - manifest['cells'].keys():
        errors.append(dict(cell=key, problem='restored_quest_scene_missing'))
    preserved = 0
    copies = {key:record['source_location'] for key,record in manifest['cells'].items()
              if record['source_location'] in (599,624)
              and record['source_location'] != original_cells.get(tuple(map(int,key.split(','))),world.pack(*map(int,key.split(','))))}
    retired_cells = set(manifest['retired'])
    # Original IDs, including interiors, are compared through Room, not merely XML.
    for ident, roster in before.items():
        if not roster or bw.row(ident):
            continue
        room = rooms.Room(world.location(ident), rooms.IdAllocator(), types)
        actual = sorted((n.cell, n.type_id, n.root) for n in room.npcs.values())
        if actual != roster:
            errors.append(dict(id=ident, problem='original_roster_changed', before=roster, after=actual))
        if sorted((room.npcs[e].cell, room.npcs[e].type_id) for e in room.escorts) != escorts.get(ident, []):
            errors.append(dict(id=ident, problem='original_escort_changed'))
        preserved += len(roster)
    for i, (key, record) in enumerate(manifest['cells'].items(), 1):
        cell = tuple(map(int, key.split(',')))
        source = original_cells.get(cell, world.pack(*cell))
        expected = before.get(source, [])
        if key in copies:
            expected = before[copies[key]]
        if key in retired_cells and expected and all(t == 1790 for c, t, r in expected):
            retired.append(dict(cell=key, source=source, palms=len(expected)))
            expected = []
        loc = world.location(record['id'])
        raw_spawns = record['spawns'] + record.get('scheduled_spawns', [])
        expected_spawns = approved_spawns(loc, raw_spawns)
        room = rooms.Room(loc, rooms.IdAllocator(), types)
        actual = collections.Counter((n.cell, n.type_id, n.root) for n in room.npcs.values())
        # A patrol authored on the previous desert geometry can move only in
        # the approved UFO zone. Keep every other original actor exact, and
        # independently require the entire new patrol roster, not just its type.
        import ufo_patrols
        if loc.war and ufo_patrols.covers(*cell):
            patrols = collections.Counter((pos, kind, types[kind][0])
                for pos, kind in expected_spawns if kind == 98)
            actual_patrols = collections.Counter({actor: count for actor, count in actual.items()
                                                  if actor[1] == 98})
            if actual_patrols != patrols:
                errors.append(dict(cell=key, problem='ufo_patrol_overlay_changed'))
            if any(kind == 98 for _, kind, _ in expected):
                expected = [actor for actor in expected if actor[1] != 98] + list(patrols.elements())
            if expected_spawns != list(map(tuple, raw_spawns)):
                patrol_overlays[key] = sorted(patrols.elements())
        trail_scene = mountain_trail_rosters.approved_scene(key, record, actual.elements())
        if key in mountain_trail_rosters.EXPECTED:
            if trail_scene:
                trail_scenes[key] = sorted(actual.elements())
                # Only the previous generated patrols are replaced here.
                # Every native actor of another type still has to survive.
                expected = [actor for actor in expected if actor[1] != 98]
            else:
                errors.append(dict(cell=key, problem='mountain_trail_roster_changed'))
        missing = collections.Counter(expected) - actual
        if missing:
            errors.append(dict(cell=key, problem='original_actor_missing_or_moved', actors=list(missing.elements())))
        quest_scene = restored_quest_scene(key, record, actual.elements())
        if key in RESTORED_QUEST_SCENES:
            if quest_scene:
                quest_scenes[key] = dict(id=record['id'], source_location=record['source_location'],
                                         actors=sorted(actual.elements()))
            else:
                errors.append(dict(cell=key, problem='restored_quest_scene_changed',
                                   actors=sorted(actual.elements())))
        extra = actual - collections.Counter(expected)
        for (hex_cell, kind, root), count in extra.items():
            if not quest_scene and not trail_scene and kind != 98 and not (record.get('crocodile') and kind == record['crocodile']['type_id']):
                errors.append(dict(cell=key, problem='unapproved_new_actor', hex=hex_cell, type=kind, root=root))
            additions[kind] += count
        if key not in copies:
            preserved += len(expected)
        if source in escorts and escorts[source] and record['id'] != source:
            errors.append(dict(cell=key, problem='escort_identity_changed'))
        if sorted((room.npcs[e].cell, room.npcs[e].type_id) for e in room.escorts) != escorts.get(source, []):
            errors.append(dict(cell=key, problem='original_escort_changed'))
        if i % 1000 == 0:
            print('Installed rooms', i, 'errors', len(errors), flush=True)
            world._CACHE.clear()
    for cell, source in original_cells.items():
        key = '%d,%d' % cell
        if key in retired_cells:
            continue
        if before.get(source) and key in bw.blocked_cells():
            errors.append(dict(cell=key, problem='inhabited_original_cell_blocked', id=source))

    camps = set(camp_elites.locations()) | {b.camp for b, reach in encounters.bands()}
    camps.update(i for i, (title, fn) in titles.items() if 'лагер' in title.lower() or 'bandit_camp' in fn.lower())
    camp_rows = []
    for camp in sorted(camps):
        locations = [c for c, ident in original_cells.items() if ident == camp]
        nearby = []
        for x, y in locations:
            for dx in range(-2, 3):
                for dy in range(-2, 3):
                    key = '%d,%d' % (x + dx, y + dy)
                    old = a.get(key); new = b.get(key)
                    if old != new:
                        nearby.append(dict(cell=key, before=old, after=new))
        current = rooms.Room(world.location(camp), rooms.IdAllocator(), types)
        actual = sorted((n.cell, n.type_id, n.root) for n in current.npcs.values())
        if actual != before.get(camp, []):
            errors.append(dict(id=camp, problem='camp_roster_changed'))
        camp_rows.append(dict(id=camp, title=titles.get(camp, ('', ''))[0], cells=locations,
                              inhabitants=len(actual), nearby_changes=nearby))
    report = dict(manifest_sha256=hashlib.sha256(args.manifest.read_bytes()).hexdigest(),
                  original_identities_checked=len(before), original_inhabited_identities=sum(bool(v) for v in before.values()),
                  preserved_actor_placements=preserved, new_combat_actors=dict(additions),
                  authorised_service_copies=copies, authorised_palm_retirements=retired,
                  authorised_quest_scenes=quest_scenes,
                  authorised_mountain_trail_scenes=trail_scenes,
                  authorised_ufo_patrol_overlays=patrol_overlays,
                  camps=camp_rows, errors=errors)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in report.items() if k not in ('camps', 'authorised_palm_retirements')}, ensure_ascii=False), flush=True)
    if errors:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
