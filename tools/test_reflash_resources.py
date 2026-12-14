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
                  data=dict(status=0,firstChild=dict(nodeName='data'))))
        target=factory('2')
        self.call('__rfAFInit',target)
        self.assertIs(target['AnimationList'],actions)
        self.assertEqual(target['aName'],mob['aName'])
        self.assertTrue(target['infoLoaded'])
        self.global_['__rfGeneration']=2
        self.call('__rfAFInit',factory('3'))
        self.assertEqual(self.calls,['fetch','fetch'])

    def test_only_current_mob_retries_failed_xml_once(self):
        mob=dict(pType='mob',persName='1',__rfModelKey='mob:/shared.xml:',HR=dict(id=1),
                 init=lambda:self.calls.append('retry'))
        event=dict(target=mob['HR'])
        self.call('__rfAFFailed',mob,event)
        self.factories['mob1']=mob
        self.call('__rfAFFailed',mob,dict(target=dict(id=2)))
        self.assertEqual(self.calls,[])
        self.call('__rfAFFailed',mob,event)
        mob['HR']=dict(id=3)
        self.call('__rfAFFailed',mob,dict(target=mob['HR']))
        self.assertEqual(self.calls,['retry'])

    def test_only_current_player_retries_failed_xml_once(self):
        player=dict(pType='player',persName='1',HR=dict(id=1),
                    init=lambda:self.calls.append('retry'))
        self.factories['player1']=player
        self.call('__rfAFFailed',player,dict(target=player['HR']))
        player['HR']=dict(id=2)
        self.call('__rfAFFailed',player,dict(target=player['HR']))
        self.assertEqual(self.calls,['retry'])

    def test_many_failure_callbacks_cannot_start_a_retry_storm(self):
        player=dict(pType='player',persName='1',HR=dict(id=1),
                    init=lambda:self.calls.append('retry'))
        self.factories['player1']=player
        for _ in range(1000):
            self.call('__rfAFFailed',player,dict(target=player['HR']))
        self.assertEqual(self.calls,['retry'])

    def test_loaded_or_replaced_player_factory_never_retries(self):
        player=dict(pType='player',persName='1',HR=dict(id=1),infoLoaded=True,
                    init=lambda:self.calls.append('retry'))
        self.factories['player1']=player
        self.call('__rfAFFailed',player,dict(target=player['HR']))
        player['infoLoaded']=False
        self.factories['player1']=dict(replacement=True)
        self.call('__rfAFFailed',player,dict(target=player['HR']))
        self.assertEqual(self.calls,[])

    def test_late_model_response_does_not_replace_current_or_completed_table(self):
        current=dict(id=1)
        factory=dict(HR=current,__rfAFLoadedOrig=lambda obj:self.calls.append('parse'))
        self.call('__rfAFLoaded',factory,dict(target=dict(id=2)))
        factory['HR']=None
        self.call('__rfAFLoaded',factory,dict(target=current))
        self.assertEqual(self.calls,[])

    def test_successful_http_with_invalid_xml_never_becomes_a_loaded_model(self):
        for data in (dict(status=0,firstChild=dict(nodeName='html')),
                     dict(status=0,firstChild=None),dict(status=-6)):
            with self.subTest(data=data):
                self.calls.clear()
                factory=dict(HR=dict(id=1),pType='player',persName='1',
                             __rfAFLoadedOrig=lambda obj:self.calls.append('parse'),
                             init=lambda:self.calls.append('retry'))
                self.factories['player1']=factory
                self.call('__rfAFLoaded',factory,dict(target=factory['HR'],data=data))
                self.assertFalse(factory['infoLoaded'])
                self.assertTrue(factory['__rfXmlFailed'])
                self.assertEqual(self.calls,['retry'])

    def test_valid_player_xml_still_uses_native_parser(self):
        factory=dict(HR=dict(id=1),pType='player',
                     __rfAFLoadedOrig=lambda obj:self.calls.append('parse'))
        self.call('__rfAFLoaded',factory,dict(target=factory['HR'],
                  data=dict(status=0,firstChild=dict(nodeName='data'))))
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
        af=dict(infoLoaded=False,__rfXmlFailed=True,persName=10,
                killHR=lambda:self.calls.append('kill-old-http'),AnimationList={'old':'partial'})
        self.call('__rfRetryXML',None,af)
        self.call('__rfRetryXML',None,af)
        self.assertEqual(self.calls,['kill-old-http',('listen','onXML'),('listen','failed'),
                                     ('xml','http://game/personages/10.xml?reflash=20000-1')])
        self.assertEqual(self.global_['__rfResources'],1)
        self.assertEqual(af['AnimationList'],[])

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
