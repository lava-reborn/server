"""Execute emitted AVM1 map bounds; native interval/legacy paths stay intact."""
import math
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from avm_test import Function
from globalmap_client import patches
from testkit import run_cases
import widescreen as w


class Message:
    def __init__(self,dx,dy):
        self.fields=dict(dx=dx,dy=dy)
    def addProp(self,key,value):
        self.fields[key]=value


class GlobalMapClient(unittest.TestCase):
    def setUp(self):
        self.t,self.stops,self.starts = 0,[],[]
        self.env=dict(_global={},getTimer=lambda:self.t,Number=float,isFinite=math.isfinite,
                      clearInterval=self.stops.append,
                      lol=dict(server=dict(mess=dict(CSM_GM_MovePlayer=Message))))
        feature=patches(w.Asm,w.UNDEF)
        for name,args,body in feature['globals']:
            self.env['_global'][name]=Function(args,body.assemble(),self.env)
        self.wraps={method:Function(args,body.assemble(),self.env) for _,method,_,args,body in feature['wraps']}

    def call(self,method,owner,*args):
        return self.wraps[method].invoke(owner,args)

    def walker(self,x=0,y=0):
        a=dict(x=x,y=y,x0=x,y0=y,vx=0,vy=0,startTime=self.t,interval=None,moveTime=0,events=[])
        def start(vx,vy,t):
            self.stops.append(a['interval'])
            a.update(vx=vx,vy=vy,x0=a['x'],y0=a['y'],startTime=self.t,moveTime=0,liveTimer=0)
            self.starts.append(a)
            a['interval']=len(self.starts)
        def tick():
            a['moveTime']=self.t-a['startTime']
            before=a['x'],a['y']
            a['x']=a['x0']+a['moveTime']*a['vx']/1000
            a['y']=a['y0']+a['moveTime']*a['vy']/1000
            a['events'].append(dict(type='position',x=a['x'],y=a['y']))
            if before==(a['x'],a['y']):self.stops.append(a['interval'])
        a.update(__gmStartOrig=start,__gmTickOrig=tick,dispatchEvent=a['events'].append,startMove=self.wraps['startMove'])
        return a

    def game(self,walker,others=None):
        game=dict(gamer=dict(walker=walker),playerList=others or {},requests=[],events=[])
        def frame(player,obj):
            p=obj['param'];self.call('startMove',player['walker'],p['vx'],p['vy'],p.get('t',0))
        def user(obj):
            p=obj['param'];player=game['playerList'][p['id']] if p.get('id') else game['gamer']
            player['walker'].update(x=p['dx'],y=p['dy']);frame(player,obj)
        game.update(__gmFrameOrig=frame,__gmUserOrig=user,
                    XMC=dict(Send=game['requests'].append),dispatchEvent=game['events'].append)
        return game

    def frame(self,game,**p):
        self.call('moveObject',game,game['gamer'],dict(param=p))

    def test_map_replacement_detaches_before_shared_walker_changes(self):
        from avm_test import execute
        calls = []
        master = {}
        def replace(obj):
            calls.append('install')
            master['globalMap'] = dict(kill=lambda: calls.append('kill'))
        master['__mailMapOrig'] = replace
        code = w.fn_mail_scene(False).assemble()
        env = dict(this=master, _global={}, obj=dict(param=dict(x=1, y=2)))
        for _ in range(101):
            execute(code, env)
        self.assertEqual(calls, ['install'] + ['kill', 'install'] * 100)
        master['currentLocation'] = dict(active=True)
        execute(code, env)
        self.assertEqual(calls[-2:], ['install', 'install'])

    def test_retired_map_cannot_restart_a_local_or_replacement_walker(self):
        walker = self.walker(7, 8)
        old, active = self.game(walker), self.game(walker)
        old['master'] = active['master'] = dict(globalMap=active)
        fields = dict(id=0, dx=3, dy=4, vx=1, vy=0, t=0, end_x=5, end_y=4)
        self.call('userMove', old, dict(param=fields))
        self.frame(old, **fields)
        self.call('userMove', active, dict(param=dict(id=0, path=[5, 6, 7], step_ms=0)))
        self.assertEqual((walker['x'], walker['y'], self.starts), (7, 8, []))
        self.call('userMove', active, dict(param=fields))
        self.assertEqual((walker['x'], walker['y'], len(self.starts)), (3, 4, 1))

    def test_walk_larva_diagonal_and_fast_models_stop_exactly_at_endpoint_without_extra_timer(self):
        for vx,vy in ((.35,0),(1.575,0),(-1.575,0),(.945,1.26),(35,0)):
            with self.subTest(velocity=(vx,vy)):
                a=self.walker();game=self.game(a)
                self.frame(game,dx=0,dy=0,vx=vx,vy=vy,end_x=vx,end_y=vy,t=0)
                starts=len(self.starts)
                for elapsed in (100,500,1300):
                    self.t=a['startTime']+elapsed;self.call('moveDirectionCalc',a)
                self.assertEqual((a['x'],a['y']),(vx,vy))
                self.assertEqual((a['vx'],a['vy']),(0,0))
                self.assertEqual(len(self.starts),starts)
                for e in a['events']:
                    if e['type']=='position':self.assertLessEqual(e['x']*vx+e['y']*vy,vx*vx+vy*vy+1e-10)

    def test_click_preserves_absolute_point_even_when_server_advances_before_receiving_it(self):
        a=self.walker(10.2,20.4);game=self.game(a)
        self.call('playerMove',game,180,-40)
        p=game['requests'][0].fields
        self.assertEqual(p,dict(dx=180,dy=-40,tx=12,ty=20))
        self.assertEqual(game['events'],[dict(type='startMove')])
        # A newer authoritative origin no longer adds the stale relative offset.
        self.frame(game,dx=10.6,dy=20.4,vx=1.4,vy=-.4,end_x=p['tx'],end_y=p['ty'],t=0)
        self.t+=1400;self.call('moveDirectionCalc',a)
        self.assertEqual((a['x'],a['y']),(12,20))

    def test_old_server_without_bounds_uses_native_origin_and_tick(self):
        a=self.walker(10,20);game=self.game(a)
        self.frame(game,vx=1,vy=-.5,t=0)
        self.t=2000;self.call('moveDirectionCalc',a)
        self.assertEqual((a['x'],a['y']),(12,19))
        self.assertFalse(a['__gmBound'])

    def test_new_direction_new_speed_and_zero_stop_replace_previous_bounds(self):
        a=self.walker();game=self.game(a)
        self.frame(game,dx=0,dy=0,vx=2,vy=0,end_x=4,end_y=0,t=0)
        self.t=500;self.call('moveDirectionCalc',a)
        self.frame(game,dx=1,dy=0,vx=0,vy=.35,end_x=1,end_y=.7,t=0)
        self.t=3000;self.call('moveDirectionCalc',a)
        self.assertEqual((a['x'],a['y']),(1,.7))
        self.call('userMove',game,dict(param=dict(id=0,dx=1,dy=.6,vx=0,vy=0,t=0)))
        self.assertFalse(a['__gmBound'])
        self.t=4000;self.call('moveDirectionCalc',a)
        self.assertEqual((a['x'],a['y']),(1,.6))

    def test_observer_frame_and_recreated_relogin_walker_have_independent_bounds(self):
        own,other=self.walker(),self.walker()
        game=self.game(own,{7:dict(walker=other)})
        self.call('userMove',game,dict(param=dict(id=7,dx=5,dy=6,vx=1.575,vy=0,end_x=6,end_y=6,t=0)))
        self.t=1000;self.call('moveDirectionCalc',other)
        self.assertEqual((other['x'],other['y']),(6,6))
        self.assertEqual((own['x'],own['y']),(0,0))
        fresh=self.walker(6,6);newgame=self.game(fresh)
        self.frame(newgame,vx=0,vy=0,t=0)
        self.assertFalse(fresh['__gmBound'])

    def test_invalid_optional_bounds_preserve_native_fallback(self):
        a=self.walker();game=self.game(a)
        self.frame(game,vx=1,vy=0,t=0,end_x='nan',end_y=0)
        self.t=1000;self.call('moveDirectionCalc',a)
        self.assertEqual(a['x'],1)
        self.assertFalse(a['__gmBound'])

    def test_native_interception_cancel_and_zero_requests_keep_relative_control_path(self):
        game=self.game(self.walker(10.2,20.4))
        for dx,dy in ((0,1),(0,0)):
            self.call('playerMove',game,dx,dy)
            self.assertEqual(game['requests'][-1].fields,dict(dx=dx,dy=dy))

    def test_transport_starts_art_before_strings_only_on_current_waiting_card(self):
        from inventory_groups_client import patches as groups
        functions = {(path[-1], method): Function(args, body.assemble(), self.env)
                     for path, method, _, args, body in groups(w.Asm,w.UNDEF)['wraps']}
        scene = {}
        self.env['lol']['core'] = dict(SceneShifter=scene)
        for state in ('waiting', 'synchronous', 'closed', 'replaced', 'missing'):
            icons = []
            vehicle = dict(rootID=7, addEventListener=lambda *args: None)
            vehicle['getProp'] = vehicle.get
            card = dict(item=vehicle, name_txt={}, __igMapTransport=True,
                        attachIcon=functions['ItemContainer', 'attachIcon'],
                        __igCardUpdateOrig=lambda e: None,
                        __igAttachIconOrig=lambda item: icons.append(item['res']))
            scene['gmapScreen'] = dict(rightPan=dict(transport_mc=card))
            card['attachIcon'].invoke(card, [vehicle])
            self.assertFalse(icons)
            if state == 'closed':
                scene.clear()
            if state == 'replaced':
                card['item'] = dict(rootID=7, id=99)
            def update():
                functions['ItemContainer', 'itemUpdate'].invoke(card, [dict(target=vehicle)])
            def initialize(fields):
                vehicle.update(fields)
                if state == 'synchronous':
                    update()
            vehicle['__gmTransportOrig'] = initialize
            self.call('initialize', vehicle, {} if state == 'missing' else dict(res=3))
            if state in ('waiting', 'synchronous'):
                self.assertEqual(icons, [3])
                update()
                self.assertEqual(icons, [3])
            else:
                self.assertFalse(icons)

    def test_cursor_redraws_on_cell_zoom_or_late_names(self):
        names = {}
        self.env['lol']['utils'] = dict(GetLocName=dict(instance=names))
        calls = []
        ui = dict(__gmCursorOrig=calls.append)
        for x, y, scale in [(0, 0, 8), (1, 0, 8), (1, 1, 8), (1, 1, 1)]:
            for _ in range(10):
                self.call('cursorPosition', ui, dict(x=x, y=y, mapScale=scale))
        self.assertEqual(len(calls), 4)
        names['locations'] = {'1_1': 'Абри'}
        self.call('cursorPosition', ui, dict(x=1, y=1, mapScale=1))
        self.assertEqual(len(calls), 5)

    def test_marker_index_after_removal_refresh_and_reopening(self):
        marks = [dict(title='same', serial=i) for i in range(100)]
        rows = [dict(markObj=m) for m in marks]
        misses = []
        manager = dict(markList=rows, __gmMarkOrig=misses.append)
        def verify():
            for i, row in enumerate(rows):
                self.assertEqual(self.call('getMarkNum', manager, row['markObj']), i)
        verify()
        rows.pop(0)
        rows.pop(24)
        rows.append(dict(markObj=dict(title='new')))
        verify()
        rows.reverse()
        verify()
        self.assertFalse(misses)
        self.call('getMarkNum', manager, marks[0])
        self.assertEqual(misses, [marks[0]])

    def test_player_clip_unsubscribes_only_unused_global_double_click(self):
        removed = []
        mouse = dict(DOUBLE_CLICK='onDoubleClick', removeEventListener=lambda *a: removed.append(a))
        self.env['lol']['utils'] = dict(EMouse=mouse)
        clip = dict(onDoubleClick=object())
        owner = dict(__gmDisplayPlayerOrig=lambda event: clip)
        self.assertIs(self.call('addPlayer', owner, {}), clip)
        self.assertEqual(removed, [('onDoubleClick', clip, clip['onDoubleClick'])])

    def test_bytecode_wraps_existing_native_methods_and_adds_no_interval_or_call_stack(self):
        feature=patches(w.Asm,w.UNDEF)
        for path,method,*_ in feature['wraps']:
            source=Path(__file__).resolve().parents[1]/'recon/as-src/lol'/Path(*path).with_suffix('.as')
            self.assertIn('function '+method+'(',source.read_text(encoding='utf-8'))
        payload=w.injected()
        for marker in ['__gmArm'] + [keep for _, _, keep, *_ in feature['wraps']]:
            self.assertIn(marker.encode(),payload)
        own=b''.join(body.assemble() for *_args,body in feature['wraps'])
        for forbidden in (b'setInterval',b'setTimeout',b'callCount',b'cmdAck'):
            self.assertNotIn(forbidden,own)


if __name__=='__main__':
    run_cases(GlobalMapClient)
