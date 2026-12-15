"""Execute emitted cursor bytecode: movement clicks, drag and modal lifetime."""
import sys
from pathlib import Path
import unittest
from avm_test import Function
import widescreen as w
from cursor_controls_client import patches
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from testkit import run_cases


class CursorControls(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.global_ = {}
        env = dict(_global=self.global_)
        self.functions = {}
        for name,args,body in patches(w.Asm,w.UNDEF)['globals']:
            self.functions[name] = self.global_[name] = Function(args,body.assemble(),env)

    def call(self,name,owner=None,*args):
        return self.functions[name].invoke(owner,args)

    def rect(self,x=0,y=0):
        rect = dict(downed=True,rectFlag=False,X0=0,Y0=0,
                    cont_mc=dict(_xmouse=x,_ymouse=y,onMouseMove='selection'),
                    rect_mc=dict(removeMovieClip=lambda:self.calls.append('remove')),
                    __ccRectMoveOrig=lambda:self.calls.append('drag'),
                    __ccRectInitiateOrig=lambda:self.calls.append('init'),
                    __ccRectUpOrig=lambda:self.calls.append('up'))
        rect['cont_mc']['__ccSelection'] = rect
        return rect

    def test_long_click_and_small_jitter_do_not_become_a_selection(self):
        for x,y in ((0,0),(1,1),(3,0),(0,-3)):
            self.call('__ccRectMove',self.rect(x,y))
        self.assertFalse(self.calls)

    def test_real_drag_starts_at_four_pixels_in_all_directions(self):
        for x,y in ((4,0),(-4,0),(0,4),(0,-4),(3,3),(20,-8)):
            self.call('__ccRectMove',self.rect(x,y))
        self.assertEqual(self.calls,['drag']*6)

    def test_started_drag_can_return_to_its_origin(self):
        rect = self.rect();rect['rectFlag']=True
        self.call('__ccRectMove',rect)
        self.assertEqual(self.calls,['drag'])

    def test_inactive_scene_ignores_hover_press_and_release(self):
        owner=dict(__ccEnabled=False,selectRect=self.rect(),
                   __ccOverOrig=lambda obj:self.calls.append('hover'),
                   __ccDownOrig=lambda:self.calls.append('down'),
                   __ccUpOrig=lambda:self.calls.append('up'))
        self.call('__ccOver',owner,{})
        self.call('__ccDown',owner)
        self.call('__ccUp',owner)
        self.assertFalse(self.calls)

    def test_active_hover_and_release_preserve_native_targeting(self):
        owner=dict(__ccEnabled=True,selectRect=self.rect(),
                   __ccOverOrig=lambda obj:self.calls.append(obj),
                   __ccUpOrig=lambda:self.calls.append('release'))
        self.call('__ccOver',owner,dict(target=42))
        self.call('__ccUp',owner)
        self.assertEqual(self.calls,[dict(target=42),'release'])

    def test_release_without_a_matching_press_does_not_move(self):
        owner=dict(__ccEnabled=True,__ccUpOrig=lambda:self.fail('stray click'))
        self.call('__ccUp',owner)
        owner['selectRect']=self.rect();owner['selectRect']['downed']=False
        self.call('__ccUp',owner)

    def test_deactivation_cancels_only_its_selection_and_disables_background_handlers(self):
        rect=self.rect()
        bg=dict(onPress='press',onRelease='release',onReleaseOutside='outside')
        owner=dict(selectRect=rect,target=dict(bg_mc=bg),
                   __ccActivateOrig=lambda active:self.calls.append(active))
        self.call('__ccActivate',owner,False)
        self.assertEqual(self.calls,['remove',False])
        self.assertFalse(rect['downed']);self.assertFalse(rect['rectFlag'])
        self.assertIsNone(rect['cont_mc']['onMouseMove'])
        self.assertIsNone(rect['cont_mc']['__ccSelection'])
        self.assertTrue(all(bg[key] is None for key in ('onPress','onRelease','onReleaseOutside')))
        self.assertIs(bg['__ccOwner'], owner)
        self.call('__ccRectInitiate',rect)
        self.call('__ccRectMove',rect)
        self.assertEqual(self.calls,['remove',False])

    def test_old_selection_cannot_clear_a_new_selections_mouse_handler(self):
        old=self.rect();current=self.rect()
        old['cont_mc']=current['cont_mc']
        self.call('__ccRectUp',old)
        self.assertIs(current['cont_mc']['__ccSelection'],current)
        self.assertEqual(current['cont_mc']['onMouseMove'],'selection')
        self.assertEqual(self.calls,[])

    def test_selection_release_drops_its_owner_reference(self):
        rect=self.rect()
        self.call('__ccRectUp',rect)
        self.assertEqual(self.calls,['up'])
        self.assertIsNone(rect['cont_mc']['__ccSelection'])

    def test_rapid_press_retires_the_previous_rectangle_before_native_press(self):
        rect=self.rect()
        owner=dict(selectRect=rect,__ccDownOrig=lambda:self.calls.append('press'))
        self.call('__ccDown',owner)
        self.assertEqual(self.calls,['remove','press'])
        self.assertFalse(rect['downed'])

    def test_cursor_kill_preserves_native_cleanup_and_cancels_delayed_selection(self):
        rect=self.rect()
        owner=dict(selectRect=rect,target=dict(bg_mc={}),
                   __ccKillOrig=lambda:self.calls.append('native-kill'))
        self.call('__ccKill',owner)
        self.assertEqual(self.calls,['remove','native-kill'])
        self.assertFalse(owner['__ccEnabled'])
        self.call('__ccRectInitiate',rect)
        self.assertEqual(self.calls,['remove','native-kill'])

    def test_activation_reinstalls_native_handlers(self):
        bg={}
        def activate(active):
            if active: bg.update(onPress='press',onRelease='release',onReleaseOutside='outside')
        owner=dict(target=dict(bg_mc=bg),__ccActivateOrig=activate)
        self.call('__ccActivate',owner,False)
        self.call('__ccActivate',owner,True)
        self.assertTrue(owner['__ccEnabled'])
        self.assertEqual({key:bg[key] for key in ('onPress','onRelease','onReleaseOutside')},
                         dict(onPress='press',onRelease='release',onReleaseOutside='outside'))
        self.assertIs(bg['__ccOwner'], owner)

    def test_retired_cursor_cannot_clear_a_replacement_background(self):
        current=dict(identity='new')
        bg=dict(__ccOwner=current,onPress='new-press',onRelease='new-release',onReleaseOutside='new-outside')
        old=dict(target=dict(bg_mc=bg),__ccKillOrig=lambda:self.calls.append('old-kill'))
        self.call('__ccKill',old)
        self.assertEqual(self.calls,['old-kill'])
        self.assertIs(bg['__ccOwner'],current)
        self.assertEqual(bg['onPress'],'new-press')
        self.call('__ccActivate',old,True)
        self.call('__ccKill',old)
        self.assertEqual(self.calls,['old-kill'])

    def test_old_activation_cannot_steal_a_new_scenes_disabled_background(self):
        current=dict(identity='new')
        bg=dict(__ccOwner=current,onPress=None)
        old=dict(target=dict(bg_mc=bg),__ccActivateOrig=lambda active:self.fail('stale activation'))
        for active in (True,False):
            self.call('__ccActivate',old,active)
        self.assertIs(bg['__ccOwner'],current)
        self.assertIsNone(bg['onPress'])

    def test_old_callbacks_cannot_control_a_replacement_scene_before_kill(self):
        bg=dict(__ccOwner=dict(identity='new'))
        def unexpected(*args): self.fail('old callback reached native scene')
        old=dict(target=dict(bg_mc=bg),__ccEnabled=True,selectRect=self.rect(),
                 __ccOverOrig=unexpected,__ccDownOrig=unexpected,
                 __ccUpOrig=unexpected,__ccModeOrig=unexpected)
        self.call('__ccOver',old,{})
        self.call('__ccMode',old,'move')
        self.call('__ccDown',old)
        self.call('__ccUp',old)

    def test_kill_releases_owned_background_and_is_idempotent(self):
        bg=dict(onPress='press',onRelease='release',onReleaseOutside='outside')
        owner=dict(target=dict(bg_mc=bg),__ccKillOrig=lambda:self.calls.append('kill'))
        bg['__ccOwner']=owner
        self.call('__ccKill',owner)
        self.call('__ccKill',owner)
        self.assertEqual(self.calls,['kill'])
        self.assertTrue(all(value is None for value in bg.values()))

    def test_late_key_or_focus_mode_cannot_recreate_a_disabled_cursor(self):
        owner=dict(__ccEnabled=False,__ccModeOrig=lambda mode:self.calls.append(mode))
        self.call('__ccMode',owner,'move')
        self.assertFalse(self.calls)
        owner['__ccEnabled']=True
        self.call('__ccMode',owner,'fire')
        self.assertEqual(self.calls,['fire'])

    def test_constructor_mode_is_preserved_before_first_activation(self):
        owner=dict(__ccModeOrig=lambda mode:self.calls.append(mode))
        self.call('__ccMode',owner,'move')
        self.assertEqual(self.calls,['move'])

    def test_repeated_cancellation_releases_selection_and_mouse_ownership(self):
        for i in range(1000):
            rect=self.rect()
            self.call('__ccCancel',None,rect)
            self.call('__ccRectInitiate',rect)
            self.call('__ccRectUp',rect)
            self.assertIsNone(rect['cont_mc']['__ccSelection'])
            self.assertIsNone(rect['cont_mc']['onMouseMove'])
            self.assertIsNone(rect['rect_mc'])
        self.assertEqual(self.calls,['remove']*1000)


if __name__=='__main__':
    run_cases(CursorControls)
