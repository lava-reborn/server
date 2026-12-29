"""Execute emitted cache ownership/eviction bytecode, without a Flash client."""
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from avm_test import Function
from testkit import run_cases
from bitmap_cache import patches
import widescreen as w


class BitmapCache(unittest.TestCase):
    def setUp(self):
        self.env={'_global':{}}
        feature=patches(w.Asm,w.UNDEF)
        for name,args,body in feature['globals']:
            self.env['_global'][name]=Function(args,body.assemble(),self.env)
        self.wraps={method:Function(args,body.assemble(),self.env) for _,method,_,args,body in feature['wraps']}

    def source(self,width=100,height=100):
        owner=dict(status='loaded',frame_arr={},draws=0,kills=0,frames=[])
        owner['cont_mc']=dict(gotoAndStop=lambda frame:owner['frames'].append(frame))
        def draw(frame):
            owner['draws']+=1
            owner['frame_arr'][frame]=dict(offset=dict(dx=frame,dy=0))
            return dict(width=width,height=height,serial=owner['draws'])
        owner['__bcGetOrig']=draw
        owner['__bcKillOrig']=lambda:owner.update(kills=owner['kills']+1)
        return owner

    def get(self,owner,frame=1):
        return self.wraps['getBitmap'].invoke(owner,[frame])

    def test_reuses_immutable_frame_and_preserves_frame_offset_and_position(self):
        owner=self.source()
        first=self.get(owner)
        for _ in range(50): self.assertIs(self.get(owner),first)
        second=self.get(owner,2)
        self.assertIsNot(first,second)
        self.assertEqual(owner['draws'],2)
        self.assertEqual(owner['frame_arr'][1]['offset'],dict(dx=1,dy=0))
        self.assertEqual(owner['frames'][-1],1)

    def test_same_stopped_frame_does_not_seek_but_external_turn_is_corrected(self):
        owner = self.source()
        clip = owner['cont_mc']
        image = self.get(owner, 3)
        clip['_currentframe'] = 3
        for _ in range(100):
            self.assertIs(self.get(owner, 3), image)
        self.assertFalse(owner['frames'])
        clip['_currentframe'] = 7
        self.assertIs(self.get(owner, 3), image)
        self.assertEqual(owner['frames'], [3])

    def test_only_cached_directional_poses_can_skip_seeking_the_hidden_clip(self):
        for path, frame, total, skip in (
                ('personages/0/0_fist_run.swf', 3, 114, True),
                ('mobs/1/1_fist_die.swf', 122, 122, True),
                ('classes/FireArm/rifle_0_fire.swf', 9, 18, True),
                ('classes/ColdArm/knife_0_fight.swf', 8, 18, True),
                ('classes/FireArm/example/ico.swf', 3, 18, False),
                ('effects/hit.swf', 3, 18, False),
                ('personages/0/0_fist_run.swf', 2, 114, False),
                ('personages/0/0_fist_run.swf', 3, 113, False),
                ('personages/0/0_fist_run.swf', 115, 114, False)):
            with self.subTest(path=path, frame=frame, total=total):
                owner = self.source()
                owner['sourceURL'] = 'file:///local/res/' + path
                owner['cont_mc'].update(_totalframes=total, _currentframe=1)
                original = self.get(owner, frame)
                self.assertIs(self.get(owner, frame), original)
                self.assertEqual(owner['frames'], [] if skip else [frame])
                self.assertEqual(owner['frame_arr'][frame]['offset']['dx'], frame)

    def test_body_and_weapon_keep_separate_offsets_on_turns_and_eviction(self):
        # AnimationFactory.renderFrame uses the body pivot as the origin of
        # copyPixels. A weapon can share the frame number but not the pivot.
        def layer(dx, dy):
            owner = self.source(128, 128)
            draw = owner['__bcGetOrig']
            def render(frame):
                image = draw(frame)
                image['frame'] = frame
                owner['frame_arr'][frame]['offset'] = dict(dx=dx + frame % 7, dy=dy - frame % 5)
                return image
            owner['__bcGetOrig'] = render
            return owner
        body, weapon = layer(-30, -94), layer(-17, -63)
        body['sourceURL'] = '/personages/0/0_rifle_run.swf'
        weapon['sourceURL'] = '/classes/FireArm/rifle_0_run.swf'
        for source in (body, weapon):
            source['cont_mc'].update(_totalframes=114, _currentframe=1)
        other = self.source(512, 512)
        for direction in range(8):
            for step in (1, 1, 2, 7, 14, 1):
                frame = 2 + direction * 14 + step
                a = self.get(body, frame)
                b = self.get(weapon, frame)
                self.assertIsNot(a, b)
                self.assertEqual((a['frame'], b['frame']), (frame, frame))
                origin = body['frame_arr'][frame]['offset']
                overlay = weapon['frame_arr'][frame]['offset']
                self.assertEqual((overlay['dx'] - origin['dx'], overlay['dy'] - origin['dy']), (13, 31))
                if step == 14:
                    for i in range(16):
                        self.get(other, i + 1)
                    self.assertIsNone(body['frame_arr'][frame]['bitmap'])
                    self.assertIsNone(weapon['frame_arr'][frame]['bitmap'])
        self.assertEqual(body['frames'], [])
        self.assertEqual(weapon['frames'], [])
        for source in (body, weapon, other):
            self.wraps['kill'].invoke(source, [])
        self.assertEqual(self.env['_global']['__bcBytes'], 0)

    def test_lru_budget_releases_cache_reference_without_disposing_displayed_bitmap(self):
        owner=self.source(1024,1024)
        displayed=self.get(owner,1)
        for frame in range(2,7): self.get(owner,frame)
        self.assertEqual(self.env['_global']['__bcBytes'],16*1024*1024)
        self.assertIsNone(owner['frame_arr'][1]['bitmap'])
        self.assertEqual(displayed['width'],1024)
        self.assertNotIn('disposed',displayed)
        self.assertIsNot(self.get(owner,1),displayed)
        self.assertLessEqual(len(self.env['_global']['__bcFrames']),256)

    def test_loading_pivot_frame_and_oversized_images_are_never_cached(self):
        owner=self.source()
        owner['status']='loading'
        self.get(owner)
        owner['status']='loaded'
        self.get(owner)
        self.assertEqual(owner['draws'],2)
        large=self.source(4096,4096)
        self.assertIsNot(self.get(large),self.get(large))
        self.assertEqual(self.env['_global']['__bcBytes'],40000)

    def test_preloaded_static_scenery_cannot_evict_animation_frames_when_full(self):
        for size, frames in ((64, 256), (512, 16)):
            with self.subTest(size=size):
                self.setUp()
                actor = self.source(size, size)
                cached = [self.get(actor, i) for i in range(1, frames + 1)]
                before = self.env['_global']['__bcBytes']
                prop = self.source(96, 96)
                prop['sourceURL'] = '/res/locations/libs/sprite/stall.png.swf'
                prop['cont_mc']['_totalframes'] = 1
                shown = self.get(prop)
                self.assertEqual(shown['width'], 96)
                self.assertEqual(self.env['_global']['__bcBytes'], before)
                for i, image in enumerate(cached, 1):
                    self.assertIs(self.get(actor, i), image)
                self.assertEqual(actor['draws'], frames)
                # The LRU still admits animated sources, even in this directory.
                prop['cont_mc']['_totalframes'] = 2
                self.assertIs(self.get(prop, 2), self.get(prop, 2))

    def test_static_scenery_still_reuses_pixels_with_spare_cache_capacity(self):
        prop = self.source()
        prop['sourceURL'] = '/res/locations/libs/sprite/market.png.swf'
        prop['cont_mc']['_totalframes'] = 1
        self.assertIs(self.get(prop), self.get(prop))
        self.assertEqual(prop['draws'], 1)

    def test_interleaved_eviction_and_scene_unload_preserve_lru_and_slot_ownership(self):
        # Four frames fill the byte budget. Evict a non-tail frame while
        # both the owner's last frame and the global tail move into holes.
        a, b, c = [self.source(1024, 1024) for _ in range(3)]
        first = self.get(a, 1)
        self.get(b, 1)
        third = self.get(a, 3)
        fourth = self.get(a, 4)
        self.get(c, 1)
        self.assertIsNone(a['frame_arr'][1]['bitmap'])
        self.assertEqual(first['width'], 1024)
        self.assertIs(self.get(a, 3), third)
        self.wraps['kill'].invoke(b, [])
        self.get(c, 2)
        self.get(c, 3)
        self.assertIsNone(a['frame_arr'][4]['bitmap'])
        self.assertEqual(fourth['height'], 1024)
        self.assertIs(self.get(a, 3), third)
        self.wraps['kill'].invoke(c, [])
        self.assertEqual(self.env['_global']['__bcBytes'], 4194304)
        self.assertIs(self.get(a, 3), third)
        self.wraps['kill'].invoke(a, [])
        self.assertEqual(self.env['_global']['__bcFrames'], [])
        self.assertEqual(self.env['_global']['__bcBytes'], 0)

    def test_repeated_full_scene_teardown_keeps_actor_and_no_stale_slots(self):
        actor = self.source(256, 256)
        held = self.get(actor)
        for _ in range(50):
            props = [self.source(256, 256) for _ in range(70)]
            for prop in props:
                prop['sourceURL'] = '/res/locations/libs/sprite/shop.png.swf'
                prop['cont_mc']['_totalframes'] = 1
                self.get(prop)
            self.assertEqual(self.env['_global']['__bcBytes'], 16777216)
            for prop in props[::2] + props[1::2]:
                self.wraps['kill'].invoke(prop, [])
                self.assertIsNone(prop['__bcSlots'])
            self.assertIs(self.get(actor), held)
            self.assertEqual(self.env['_global']['__bcBytes'], 262144)
            self.assertEqual(len(self.env['_global']['__bcFrames']), 1)

    def test_batch_eviction_matches_lru_during_weapon_changes_and_source_removal(self):
        from collections import OrderedDict
        import random
        rng = random.Random(84)
        state = self.env['_global']
        expected = OrderedDict()
        sizes = (64, 128, 256, 512)
        owners = [self.source(size, size) for size in sizes]
        total = 0
        for step in range(1600):
            index = rng.randrange(len(owners))
            owner = owners[index]
            side = sizes[index]
            if step % 101 == 100:
                self.wraps['kill'].invoke(owner, [])
                for key in list(expected):
                    if key[0] == index:
                        total -= expected.pop(key)[1]
                owners[index] = self.source(side, side)
            else:
                key = (index, rng.randrange(1, 24))
                image = self.get(owner, key[1])
                if key in expected:
                    self.assertIs(image, expected[key][0])
                    expected.move_to_end(key)
                else:
                    size = side * side * 4
                    while len(expected) >= 256 or total + size > 16777216:
                        total -= expected.popitem(last=False)[1][1]
                    expected[key] = (image, size)
                    total += size
            self.assertEqual(state['__bcBytes'], total)
            rows = state['__bcFrames']
            self.assertEqual(len(rows), len(expected))
            for entry in state.get('__bcCandidates') or []:
                if entry['bitmap']:
                    self.assertIs(rows[entry['__bcIndex']]['entry'], entry)
            for (who, frame), (image, _) in expected.items():
                self.assertIs(owners[who]['frame_arr'][frame]['bitmap'], image)
        for owner in owners:
            self.wraps['kill'].invoke(owner, [])
        self.assertIsNone(state['__bcCandidates'])
        self.assertEqual(state['__bcBytes'], 0)

    def test_full_frame_table_skips_reused_entries_and_handles_a_large_frame(self):
        actor = self.source(64, 64)
        for i in range(1, 258):
            self.get(actor, i)
        self.assertIsNone(actor['frame_arr'][1]['bitmap'])
        for i in range(2, 257):
            self.get(actor, i)
        self.get(actor, 258)
        self.assertIsNone(actor['frame_arr'][257]['bitmap'])
        self.assertIsNotNone(actor['frame_arr'][2]['bitmap'])
        large = self.source(2048, 2048)
        self.get(large)
        self.assertEqual(len(self.env['_global']['__bcFrames']), 1)
        self.assertEqual(self.env['_global']['__bcBytes'], 16777216)
        self.assertEqual(actor['__bcSlots'], [])

    def test_cyclic_overflow_reuses_frames_and_releases_all_owners(self):
        for size, count in ((128, 19), (160, 16)):
            self.setUp()
            state = self.env['_global']
            owners = [self.source(size, size) for _ in range(count)]
            for cycle in range(3):
                before = sum(actor['draws'] for actor in owners)
                for frame in range(1, 15):
                    for actor in owners:
                        image = self.get(actor, frame)
                        self.assertEqual(image['width'], size)
                        self.assertLessEqual(state['__bcBytes'], 16777216)
                        self.assertLessEqual(len(state['__bcFrames']), 256)
                draws = sum(actor['draws'] for actor in owners) - before
                if cycle:
                    self.assertLess(draws, 7 * count)
            for actor in owners:
                self.wraps['kill'].invoke(actor, [])
            self.assertEqual(state['__bcBytes'], 0)
            self.assertEqual(state['__bcMissRun'], 0)
            self.assertFalse(state['__bcFrames'])

    def test_full_cache_admits_new_set_and_immediate_reuse_after_bypass(self):
        state = self.env['_global']
        first, second = self.source(128, 128), self.source(128, 128)
        for actor in (first, second):
            for frame in range(1, 257):
                self.get(actor, frame)
        self.assertEqual(len(second['__bcSlots']), 256)
        self.assertFalse(first['__bcSlots'])
        # Recently evicted frames may be drawn without being cached.
        for frame in range(1, 17):
            shown = self.get(first, frame)
            if not first['frame_arr'][frame].get('bitmap'):
                break
        else:
            self.fail('expected a bypass after sustained overflow')
        self.assertEqual(shown['width'], 128)
        admitted = self.get(first, frame)
        self.assertIs(admitted, self.get(first, frame))
        self.assertEqual(state['__bcMissRun'], 0)

    def test_source_kill_removes_only_its_cache_entries(self):
        first,second=self.source(),self.source()
        self.get(first); self.get(second)
        self.wraps['kill'].invoke(first,[])
        self.wraps['kill'].invoke(first,[])
        self.assertEqual(first['kills'],1)
        self.assertIsNone(self.get(first))
        self.assertEqual(self.env['_global']['__bcBytes'],40000)
        self.assertIsNone(first['frame_arr'][1]['bitmap'])
        self.assertIsNotNone(second['frame_arr'][1]['bitmap'])


if __name__=='__main__':
    run_cases(BitmapCache)
