"""Focused failure/retry checks; never fetch assets or render Flash."""
import sys
from pathlib import Path
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from avm_test import Arr,Function
from reflash_resources import patches
import widescreen as w
from testkit import run_cases


class ReFlashResources(unittest.TestCase):
    def setUp(self):
        self.now=20000
        self.calls=[]
        self.global_=dict(__rfGeneration=1,__rfNonce='20000-1',__rfResources=0)
        self.store={}
        self.factories={}
        def http():
            return dict(addEventListener=lambda *a:self.calls.append(('listen',a[0])),
                        Send=lambda body,url:self.calls.append(('xml',url)))
        self.env=dict(_global=self.global_,String=str,getTimer=lambda:self.now,
            lol=dict(display=dict(AnimationFactory=dict(persList=self.factories),
                                  SourceLibrary=dict(_lib=dict(store_arr=self.store))),
                     server=dict(HTTPRequest=http),
                     services=dict(SSEmulator=dict(getPersInfoURL=lambda model:'http://game/personages/'+str(model)+'.xml')),
                     utils=dict(ParseString=dict(replaceAll=lambda text,a,b:text.replace(a,b)))))
        self.functions={}
        for name,args,body in patches(w.Asm,w.UNDEF)['globals']:
            fn=Function(args,body.assemble(),self.env)
            self.functions[name]=fn
            self.global_[name]=fn

    def call(self,name,target=None,*args):
        return self.functions[name].invoke(target,args)

    def source(self,status='loading',failed=True,started=0):
        source=dict(status=status,loaded=status=='loaded',__rfFailed=failed,__rfStarted=started,
                    sourceURL='http://game/model.swf?v=1',cont_mc={},mcl_list={},
                    mcl=dict(removeListener=lambda obj:self.calls.append('detach'),
                             unloadClip=lambda obj:self.calls.append('unload')))
        source['loadSource']=lambda url:self.calls.append(('sprite',url))
        return source

    def test_costumes_use_real_stand_frame_for_empty_and_missing_actions(self):
        for model in (96,97,98,99,125,127,"127",1):
            for kind in ('player','mob'):
                actions={}
                for weapon in ('fist','knife','pistol','rifle'):
                    actions[weapon]=dict(stand=dict(action='fist_stand',sequence=Arr(['1','2'])),
                                         arm_out=dict(action='invalid',sequence=Arr([''])),
                                         run=dict(action='fist_run',sequence=Arr(list(range(1,21)))))
                af=dict(HR=dict(id=1),infoLoaded=True,pType=kind,persName=model,
                        AnimationList=actions,__rfAFLoadedOrig=lambda obj:None)
                self.call('__rfAFLoaded',af,dict(target=af['HR'],data=dict(status=0,
                          firstChild=dict(nodeName='data',firstChild=dict(nodeName='fist')))))
                for row in actions.values():
                    if kind=='mob' or model==1:
                        self.assertNotIn('arm_in',row)
                        continue
                    for action in ('arm_in','arm_out','use','pickup','standup','fire_damage'):
                        self.assertEqual(row[action]['action'],'fist_stand')
                        self.assertEqual(list(row[action]['sequence']),[1])
                    self.assertEqual(len(row['run']['sequence']),20)
                    self.assertEqual(max(row['run']['sequence']),16 if int(model)==127 else 20)

    def test_costume_refresh_only_restarts_stopped_idle(self):
        info=dict(setResID=None)
        figure=dict(behavior='stand',startAnimation=lambda:self.calls.append(info['setResID']))
        self.env['lol']['core']=dict(SceneShifter=dict(locationScreen=dict(
            displayLoc=dict(playerList={7:figure}))))
        equip=dict(id=7,thisPlayer=dict(playerInfo=info))
        for model,pose in [(96,'stand'),(96,'stand'),(None,'stand'),(98,'run'),(99,'fire')]:
            figure['behavior']=pose
            equip['__rfCheckSetOrig']=lambda:info.update(setResID=model)
            self.call('__rfCheckSet',equip)
        self.assertEqual(self.calls,[96,None])

    def test_missing_player_model_waits_for_real_id_without_request(self):
        def start(model):
            factory = dict(pType='player', persName=model, HR=None,
                           __rfAFInitOrig=lambda: self.calls.append(model))
            self.call('__rfAFInit', factory)
        start(None)
        self.assertEqual(self.calls, [])
        start(0)
        start(70)
        self.assertEqual(self.calls, [0, 70])

    def test_missing_weapon_root_does_not_start_a_folderless_request(self):
        factory = dict(aName='A', AnimationList=dict(rifle=dict(draw=dict(action='rifle_in-out'))),
                       __rfItemOrig=lambda *args: self.calls.append(args) or 'native')
        def draw(root):
            return self.call('__rfItemSource', factory, 'rifle', 'draw', 'M/60', 25026, root)
        self.assertIsNone(draw(None))
        self.assertEqual(self.calls, [])
        self.assertEqual(draw(0), 'native')
        loaded = self.store['AM60rifle_in-out'] = dict(status='loaded')
        self.assertIs(draw(None), loaded)
        self.assertEqual(len(self.calls), 1)

    def test_weapon_lookup_reuses_name_but_never_retains_an_unloaded_sprite(self):
        names = []
        def clean(text, old, new):
            names.append(text)
            return text.replace(old, new)
        self.env['lol']['utils']['ParseString']['replaceAll'] = clean
        factory = dict(aName='A', AnimationList=dict(rifle=dict(fire=dict(action='burst'))),
                       __rfItemOrig=lambda *args: 'native')
        def get(name='M/60', root=4):
            return self.call('__rfItemSource', factory, 'rifle', 'fire', name, 12, root)
        key = 'AM60burst'
        first = self.store[key] = dict(status='loaded')
        for _ in range(100):
            self.assertIs(get(), first)
        self.assertEqual(names, ['M/60'])
        first['__bcDead'] = True
        self.assertEqual(get(), 'native')
        self.store[key] = dict(status='loading')
        self.assertEqual(get(), 'native')
        replacement = self.store[key] = dict(status='loaded')
        self.assertIs(get(), replacement)
        self.assertEqual(get('different'), 'native')
        del self.store[key]
        self.assertEqual(get(), 'native')
        factory['AnimationList']['rifle']['fire']['action'] = 'pistol_in-out'
        knife = self.store['AM60knife_in-out'] = dict(status='loaded')
        self.assertIs(get(root=5), knife)
        self.assertEqual(get(), 'native')

    def test_mob_actions_share_only_a_loaded_model_until_refresh(self):
        self.env['lol']['services']['SSEmulator']['getMobInfoURL']=lambda name:'/mobs/shared.xml'
        def factory(name):
            return dict(pType='mob',persName=name,killHR=lambda:None,
                        __rfAFInitOrig=lambda:self.calls.append('fetch'))
        mob=self.factories['mob1']=factory('1')
        self.call('__rfAFInit',mob)
        actions=dict(fist=dict(stand=dict(action='stand',sequence=Arr(['1']))))
        mob.update(infoLoaded=True,AnimationList=actions,composite=True,HR=dict(id=1),
                   __rfAFLoadedOrig=lambda obj:None)
        self.call('__rfAFLoaded',mob,dict(target=mob['HR'],
                  data=dict(status=0,firstChild=dict(nodeName='data',firstChild=dict(nodeName='fist')))))
        target=factory('2')
        self.call('__rfAFInit',target)
        self.assertIs(target['AnimationList'],actions)
        self.assertEqual(target['aName'],mob['aName'])
        self.assertTrue(target['infoLoaded'])
        self.global_['__rfGeneration']=2
        self.call('__rfAFInit',factory('3'))
        self.assertEqual(self.calls,['fetch','fetch'])

    def model(self, kind='player'):
        def kill():
            self.calls.append(('kill', af['HR']))
            af['HR']=None
        af=dict(pType=kind,persName='1',HR=dict(id=1),killHR=kill)
        self.factories[kind+'1']=af
        return af

    def test_live_models_retry_once_then_release_both_requests(self):
        self.global_.pop('__rfNonce')
        self.env['lol']['services']['SSEmulator']['getMobInfoURL']=lambda name:'https://game/mobs/a.xml?v=3'
        for kind,url in [('player','http://game/personages/1.xml?'),('mob','https://game/mobs/a.xml?v=3&')]:
            with self.subTest(kind=kind):
                self.calls.clear()
                af=self.model(kind)
                old=af['HR']
                self.call('__rfAFFailed',af,dict(target=old))
                retry=af['HR']
                self.assertIsNot(retry,old)
                self.assertEqual(self.calls,[('kill',old),('listen','onXML'),('listen','failed'),
                                             ('xml',url+'reflash=auto-20000')])
                self.call('__rfAFFailed',af,dict(target=old))
                self.assertIs(af['HR'],retry)
                self.call('__rfAFLoaded',af,dict(target=retry,data=dict(status=-6)))
                self.assertIsNone(af['HR'])
                self.assertTrue(af['__rfXmlFailed'])
                for _ in range(1000):
                    self.call('__rfAFFailed',af,dict(target=retry))
                self.assertEqual(self.calls[4:],[('kill',retry)])

    def test_loaded_or_replaced_player_factory_never_retries(self):
        af=self.model()
        old=af['HR']
        af['infoLoaded']=True
        self.call('__rfAFFailed',af,dict(target=old))
        self.assertEqual(self.calls,[])
        af['infoLoaded']=False
        self.factories['player1']=dict(replacement=True)
        self.call('__rfAFFailed',af,dict(target=old))
        self.assertEqual(self.calls,[('kill',old)])
        self.assertIsNone(af['HR'])

    def test_zero_mob_id_uses_model_key_but_empty_name_does_not(self):
        self.env['lol']['services']['SSEmulator']['getMobInfoURL']=lambda name:'/mobs/shared.xml'
        for name in (0,'',None):
            af=dict(pType='mob',persName=name,HR=None,__rfAFInitOrig=lambda:None)
            self.call('__rfAFInit',af)
            self.assertEqual('__rfModelKey' in af,name==0)

    def test_late_model_response_does_not_replace_current_or_completed_table(self):
        current=dict(id=1)
        factory=dict(HR=current,__rfAFLoadedOrig=lambda obj:self.calls.append('parse'))
        self.call('__rfAFLoaded',factory,dict(target=dict(id=2)))
        factory['HR']=None
        self.call('__rfAFLoaded',factory,dict(target=current))
        self.assertEqual(self.calls,[])

    def test_successful_http_with_invalid_xml_never_becomes_a_loaded_model(self):
        for data in (dict(status=0,firstChild=dict(nodeName='html')),
                     dict(status=0,firstChild=None),dict(status=-6),
                     dict(status=0,firstChild=dict(nodeName='data',firstChild=None))):
            with self.subTest(data=data):
                self.calls.clear()
                factory=self.model()
                factory['__rfAFLoadedOrig']=lambda obj:self.fail('Invalid XML parsed')
                self.call('__rfAFLoaded',factory,dict(target=factory['HR'],data=data))
                self.assertFalse(factory['infoLoaded'])
                self.assertEqual(self.calls[-1],('xml','http://game/personages/1.xml?reflash=auto-20000'))
                self.call('__rfAFLoaded',factory,dict(target=factory['HR'],data=data))
                self.assertIsNone(factory['HR'])
                self.assertTrue(factory['__rfXmlFailed'])

    def test_valid_player_xml_still_uses_native_parser(self):
        factory=dict(HR=dict(id=1),pType='player',
                     __rfAFLoadedOrig=lambda obj:self.calls.append('parse'))
        self.call('__rfAFLoaded',factory,dict(target=factory['HR'],
                  data=dict(status=0,firstChild=dict(nodeName='data',firstChild=dict(nodeName='fist')))))
        self.assertEqual(self.calls,['parse'])

    def test_failed_sprite_is_retried_once_without_replacing_shared_object(self):
        src=self.source()
        self.store['model']=src
        self.call('__rfRetrySource',None,src)
        self.call('__rfRetrySource',None,src)
        self.assertIs(self.store['model'],src)
        self.assertEqual(self.calls,['detach','unload',('sprite','http://game/model.swf?v=1&reflash=20000-1')])
        self.assertEqual(self.global_['__rfResources'],1)
        self.assertEqual(src['frame_arr'],[])
        self.assertEqual(src['__rfBaseURL'],'http://game/model.swf?v=1')

    def test_healthy_recent_and_never_requested_sources_are_not_reloaded(self):
        for src in (self.source('loaded'),self.source(failed=False,started=19000),
                    dict(status=None,loaded=False)):
            self.call('__rfRetrySource',None,src)
        self.assertEqual(self.calls,[])

    def test_loading_stuck_over_15_seconds_is_retried(self):
        self.call('__rfRetrySource',None,self.source(failed=False,started=4999))
        self.assertEqual(self.global_['__rfResources'],1)

    def test_slow_download_with_recent_progress_is_not_restarted(self):
        src=self.source(failed=False,started=0)
        src['__rfSourceProgressOrig']=lambda *args:None
        self.now=19000
        self.call('__rfSourceProgress',src,{},100,1000)
        self.now=20000
        self.call('__rfRetrySource',None,src)
        self.assertEqual(self.calls,[])
        self.assertEqual(src['__rfProgressAt'],19000)
        self.now=34001
        self.call('__rfRetrySource',None,src)
        self.assertEqual(self.global_['__rfResources'],1)

    def test_resource_retry_has_per_click_cap(self):
        for _ in range(20):
            self.call('__rfRetrySource',None,self.source())
        self.assertEqual(self.global_['__rfResources'],8)
        self.assertEqual(sum(isinstance(x,tuple) and x[0]=='sprite' for x in self.calls),8)

    def test_new_attempt_uses_original_url_without_growing_query_strings(self):
        src=self.source()
        self.call('__rfRetrySource',None,src)
        src.update(__rfFailed=True,status='loading',sourceURL=self.calls[-1][1])
        self.global_.update(__rfGeneration=2,__rfNonce='30000-2')
        self.call('__rfRetrySource',None,src)
        self.assertEqual(self.calls[-1],('sprite','http://game/model.swf?v=1&reflash=30000-2'))
        self.assertEqual(self.call('__rfFreshURL',None,'file:///game/model.swf'),'file:///game/model.swf')

    def test_model_xml_failure_is_retried_without_disposing_good_assets(self):
        af=dict(infoLoaded=False,__rfXmlFailed=True,persName=10,HR=dict(id=1),
                killHR=lambda:self.calls.append('kill-old-http'),AnimationList={'old':'partial'})
        self.call('__rfRetryXML',None,af)
        self.call('__rfRetryXML',None,af)
        self.assertEqual(self.calls,['kill-old-http',('listen','onXML'),('listen','failed'),
                                     ('xml','http://game/personages/10.xml?reflash=20000-1')])
        self.assertEqual(self.global_['__rfResources'],1)
        self.assertEqual(af['AnimationList'],[])
        self.assertTrue(af['__rfXmlRetried'])

    def test_loaded_and_recent_model_xml_are_left_alone(self):
        for af in (dict(infoLoaded=True),dict(infoLoaded=False,__rfXmlStarted=19000)):
            self.call('__rfRetryXML',None,af)
        self.assertEqual(self.calls,[])

    def test_only_visible_models_and_equipped_weapon_overlay_are_considered(self):
        base=self.source()
        overlay=self.source()
        untouched=self.source()
        self.store.update(player10idle=base,player10gunidle=overlay,player99idle=untouched)
        self.factories['player10']=dict(infoLoaded=True,aName='player10',composite=True,
                                      AnimationList=dict(rifle=dict(stand=dict(action='idle'))))
        player=dict(walker=dict(persType=10),primaryItem=dict(itemName='g/un'))
        self.call('__rfRetryPlayerResources',None,player)
        self.assertEqual(self.global_['__rfResources'],2)
        self.assertNotIn('__rfAttempt',untouched)

    def test_error_hook_marks_failure_and_loading_keeps_original_url(self):
        src=dict(status=None,__rfSourceLoadOrig=lambda url:self.calls.append(('load',url)),
                 __rfSourceErrorOrig=lambda *a:self.calls.append('native-error'))
        self.call('__rfSourceLoad',src,'http://game/model.swf')
        self.assertEqual(src['__rfBaseURL'],'http://game/model.swf')
        self.assertFalse(src['__rfFailed'])
        self.call('__rfSourceError',src,{},'LoadNeverCompleted',404)
        self.assertTrue(src['__rfFailed'])
        self.assertEqual(self.calls[-1],'native-error')


if __name__=='__main__':
    run_cases(ReFlashResources)
