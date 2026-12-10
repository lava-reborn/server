"""A new local quest reward must not break optional range text publication."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from testkit import run_cases


class EdenTrainingCompatibility(unittest.TestCase):
    def test_cold_export_preserves_both_profiles_without_local_work_items(self):
        root = Path(__file__).resolve().parents[1]
        code = '''
import copy, json, os
import eden, items, names
from training import api, catalog, content, items as copies

registry_path = copies.PATH.with_name('training_item_ids.json')
registry_before = registry_path.read_bytes()
registry = json.loads(registry_before)
ordinary_before = dict(items.catalogue())
local_before = {t: copy.deepcopy(items.static_info(t)) for t in eden.LOCAL_ITEMS}
assert eden.BASKET in catalog.obtainable_sources()[1], 'Regression requires the actual craft reward'
excluded = eden.LOCAL_ITEMS | set(range(60022, 60027)) | set(range(60050, 60062))
actual_excluded = set(map(int, content.data()['excluded_sources']))
assert actual_excluded == excluded, (sorted(excluded - actual_excluded), sorted(actual_excluded - excluded))
assert excluded.isdisjoint(catalog.item_catalogue())

# Exercise the failing packaging entry point, not a manually prepared registry.
import export_texts
blob = export_texts.document_bytes()
assert export_texts.verify(blob) == ([], [])
assert api.enabled(), 'The optional range must stay enabled'
api.preload()
content.validate()
assert copies.COPIES and copies.SIMULATOR_COPIES
# Restoring an obtainable quest gun also requires append-only private metadata.
from training import display
from training.type_metadata import payload
expected = {25145: (55793, 4), 25335: (55794, 2), 25556: (55795, 5),
            25851: (55796, 3), 26087: (55797, 1)}
data = payload()
for source, (target, weapon_class) in expected.items():
    assert source in catalog.item_catalogue(), source
    assert registry['baseline'][str(source)] == target
    assert copies.copy_type(source) == target
    assert copies.source_type(target) == copies.profile_source(target) == source
    assert display.icon_source(source) == source
    original = items.static_info(source)[1]
    private = items.static_info(target)[1]
    assert private['weapon_type'] == weapon_class
    for field in ('name', 'desc', 'h_damage_min', 'h_damage_max', 'fire_mods',
                  'fire_costs', 'fire_times', 'clip_size', 'max_break_abs',
                  'max_range', 'opt_range', 'end_opt_range', 'target_size'):
        assert private[field] == original[field], (source, field)
    assert private['comp_array'] == [copies.copy_type(t) for t in original['comp_array']]
    assert all(items.root_of(t) == items.AMMO for t in private['comp_array'])
    assert all(private.get(f, 0) == 0 for f in ('cost', 'g_cost', 'sell_mod', 'premium', 'exchang'))
    index = data['copies'].index(target)
    assert data['sources'][index] == source and data['icons'][index] == source
    assert catalog.item_catalogue()[source][2] in data['labels'][index]
# Preparing/bootstrap twice must not mutate old/new templates or allocate ids.
prepared = copy.deepcopy((copies.COPIES, copies.SIMULATOR_COPIES, copies.SOURCES,
                          copies.PROFILE_SOURCES, copies.FRAMES, data))
copies.prepare(catalog.item_catalogue())
api.preload()
assert (copies.COPIES, copies.SIMULATOR_COPIES, copies.SOURCES,
        copies.PROFILE_SOURCES, copies.FRAMES, payload()) == prepared
for namespace, mapping in (('baseline', copies.COPIES), ('simulator', copies.SIMULATOR_COPIES)):
    assert excluded.isdisjoint(mapping), namespace
    for source, target in mapping.items():
        if source in copies.PROTOTYPES:
            continue
        # Unchanged simulator equipment deliberately reuses its baseline copy.
        assigned = registry[namespace].get(str(source))
        assert target in (registry['baseline'].get(str(source)), assigned), (namespace, source, target)
assert eden.LOCAL_ITEMS.isdisjoint(copies.SOURCES.values())
assert registry_path.read_bytes() == registry_before
assert items.catalogue() == ordinary_before
for t, before in local_before.items():
    assert items.static_info(t) == before, t
    for field in ('name', 'desc'):
        sid = before[1].get(field)
        if sid:
            assert names.known(sid), (t, field, sid)
assert export_texts.verify(export_texts.document_bytes()) == ([], [])
print('IMPACT_CHILD_PID=%d' % os.getpid())
'''
        # Keep the recorder and inherited paths in the cold child. Otherwise
        # this suite's main process touches no server code and records nothing.
        paths = [str(root / 'tools' / 'impact'), str(root / 'server'), str(root / 'tools')]
        if os.environ.get('PYTHONPATH'):
            paths.append(os.environ['PYTHONPATH'])
        with tempfile.TemporaryDirectory(prefix='eden_impact_') as temporary:
            record_dir = Path(os.environ.get('LAVA_IMPACT_OUT') or temporary)
            suite_name = os.environ.get('LAVA_IMPACT_SUITE') or 'test_eden_training_compat'
            env = dict(os.environ, PYTHONPATH=os.pathsep.join(paths),
                       LAVA_TRAINING_GROUND='1', LAVA_DB=':memory:', LAVA_DB_URL='',
                       LAVA_IMPACT_OUT=str(record_dir), LAVA_IMPACT_ROOT=str(root),
                       LAVA_IMPACT_SUITE=suite_name)
            result = subprocess.run([sys.executable, '-B', '-c', code], env=env,
                                    capture_output=True, text=True, encoding='utf-8', timeout=45)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            child_pid = next(line.split('=', 1)[1] for line in result.stdout.splitlines()
                             if line.startswith('IMPACT_CHILD_PID='))
            child_record = record_dir / ('%s-%s.txt' % (suite_name, child_pid))
            self.assertTrue(child_record.is_file(), result.stderr)
            dependencies = set(child_record.read_text(encoding='utf-8').splitlines())
            self.assertIn('server/training/content.py:data', dependencies)
            self.assertIn('server/training/content.py:validate', dependencies)


if __name__ == '__main__':
    run_cases(EdenTrainingCompatibility)
