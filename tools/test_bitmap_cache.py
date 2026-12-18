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
