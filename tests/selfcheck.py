from pathlib import Path
import json,time,tempfile
from types import SimpleNamespace as N
def check_auto_wall(c,t):
    class Tile:
        def __init__(self,rid='',live=None,known=False,status='',**kw):
            self.room={'room_id':rid,'live':live,'live_known':known,**kw}
            self._status_text=status;self._player_active=False
    class Host:
        _closing=False
        def __init__(self):
            self.fixed=Tile('1',False,True,'已下播',locked=True)
            self.native=Tile('2',False,True,'已下播')
            self.active=Tile('3',True,True,'播放中')
            self.unknown=Tile('4',False,False,'未开播')
            self.record=Tile('5',False,True,'已下播')
            self.overseas=Tile('twitch:abc',False,True,'已下播')
            self.hidden=Tile('6',False,True,'已下播')
            self.pending=Tile('7',False,True,'已下播')
            self.fav=Tile('8',False,True,'已下播')
            self.flagged=Tile('9',False,True,'已下播',fixed=True)
            self.off=Tile('10',False,True,'已下播')
            self.frees=[Tile() for _ in range(5)]
            self.visible=[self.fixed,self.native,self.active,self.unknown,self.record,self.overseas,self.pending,self.fav,self.flagged,self.off]+self.frees
            self.wall=N(tiles=self.visible+[self.hidden],visible_tiles=lambda:list(self.visible),video_slots=lambda:list(self.visible))
            self.sidebar=N(rooms=lambda:[{'room_id':'2'},{'room_id':'18'}],drag_session=N(active=False))
            self.players={self.active:object()};self._resolvers={self.pending:object()}
            self.recorder=N(sessions={self.record:object()});self._pending_capture={}
            self.auto_recording=N(watched_rooms=lambda:{'5':None})
            self.calls=[]
            self.room_placement=N(drop_room=self.drop,replacement=None)
        def _tile_of(self,rid):
            return next((tile for tile in self.wall.tiles if c.room_id(tile.room)==rid),None)
        def drop(self,tile,rid,room):
            self.calls.append((c.room_id(tile.room),rid));tile.room=dict(room)
    h=Host();entries={}
    for i in range(1,21):
        if i==8:live=False
        else:live=True
        entries[str(i)]={'uid':str(i),'room':str(i),'name':f'room{i}','title':'test','live':live,'checked':t,'viewers':str(i*1000),'followers':i}
    entries['17']['viewers']='1.5万';entries['16']['viewers']='2.1万';entries['15']['checked']=t-181;entries['15']['viewers']='99万'
    entries['18']['viewers']='999万' # native follow candidate must not be selected
    assert c.heat_value('1.5万')==15000 and c.heat_value('2.1万')==21000 and c.heat_value('1,234')==1234 and c.heat_value('bad')==-1
    protected=[h.fixed,h.native,h.active,h.unknown,h.record,h.overseas,h.hidden,h.pending,h.fav,h.flagged]
    snapshot=[dict(x.room) for x in protected]
    for _ in range(6):
        rid,_=c.auto_wall_step(h,entries,{'8'},now=t)
        assert rid is not None
    assert h.calls[0]==('', '16'),h.calls
    assert h.calls[-1][0]=='10' and len(set(rid for _,rid in h.calls))==6
    assert [x.room for x in protected]==snapshot
    assert all(rid not in ('15','18') for _,rid in h.calls)
    assert c.auto_wall_step(h,entries,{'8'},now=t)[0] is None
    # Independently verify both orderings, using the same protected fixture.
    f=Host();baseline=[dict(getattr(f,x).room) for x in ('fixed','native','active','record','hidden')]
    entries['19']['followers']=100000
    entries['18']['followers']=999999 # native follow already excluded
    entries['15']['followers']=999998 # stale already excluded
    entries['16']['followers']=100
    rid,note=c.auto_wall_step(f,entries,{'8'},now=t,rank_by='followers')
    assert rid=='19' and '100,000' in note,(rid,note)
    assert [getattr(f,x).room for x in ('fixed','native','active','record','hidden')]==baseline
    f2=Host();assert c.auto_wall_step(f2,entries,{'8'},now=t,rank_by='heat')[0]=='16'
    # Surge sorting uses genuine growth; no data => heat fallback.
    entries['19']['heat_samples']=[[t-180,10000],[t-90,14000],[t,24000]]
    entries['16']['heat_samples']=[[t-180,21000],[t-90,21000],[t,21000]]
    f4=Host();assert c.auto_wall_step(f4,entries,{'8'},now=t,rank_by='surge')[0]=='19'
    for r in entries.values():r.pop('heat_samples',None)
    f5=Host();assert c.auto_wall_step(f5,entries,{'8'},now=t,rank_by='surge')[0]=='16'
    # Equal follower numbers use popularity, not extra API requests.
    entries['19']['followers']=entries['16']['followers']=100000
    f3=Host();assert c.auto_wall_step(f3,entries,{'8'},now=t,rank_by='followers')[0]=='16'

    h2=Host();h2.sidebar.rooms=lambda:None
    assert c.auto_wall_step(h2,entries,{'8'},now=t)[0] is None and not h2.calls
    h3=Host();h3.sidebar.drag_session.active=True
    assert c.auto_wall_step(h3,entries,{'8'},now=t)[0] is None
    # Verify fixed/recording/native protection with zero live candidates.
    h4=Host()
    assert c.auto_wall_step(h4,{},now=t)[0] is None and not h4.calls
    full=Host();full.visible=[Tile() for _ in range(16)];full.wall.tiles=full.visible;full.sidebar.rooms=lambda:[]
    for _ in range(16):assert c.auto_wall_step(full,entries,now=t)[0] is not None
    assert all(c.room_id(tile.room) for tile in full.visible) and len({c.room_id(tile.room) for tile in full.visible})==16
    assert c.auto_wall_step(full,entries,now=t)[0] is None
    fallback=Host();fallback.visible=[fallback.unknown];fallback.wall.tiles=fallback.visible
    entries['4'].update(live=False,source='B站批量',checked=t)
    rid,_=c.auto_wall_step(fallback,entries,now=t,excluded={'16','20'})
    assert rid not in (None,'16','20') and fallback.calls[0][0]=='4'
    return {'surge_rank':True,'surge_fallback':True,'followers_rank':True,'heat_rank_unchanged':True,'followers_tie_break_heat':True,'radar_offline_fallback':True,'manual_close_exclusion':True,'full_wall':16,'filled':len(h.calls),'protected_unchanged':len(protected),'excluded_stale_and_native':True,'native_follow_snapshot_failure_safe':True,'drag_safe':True}


def check_trends(c,t):
    row={'uid':'7','room':'7','name':'fixture','live':None,'checked':0.,'last_known':None,'starts':[]}
    entries={'7':row}
    for i,value in enumerate(('1.0万','1.4万','2.4万')):
        c.apply_batch(entries,['7'],{'7':{'live':True,'viewers':value,'start':t-1000}},t-180+i*90)
    tr=c.heat_trend(row,t)
    assert tr['state']=='ready' and tr['delta']==14000 and tr['forecast']>24000 and tr['score']>0
    old=list(row['heat_samples'])
    c.apply_batch(entries,['7'],{'7':{'live':True,'start':t-1000}},t+1,source='CE实时事件')
    assert row['heat_samples']==old
    assert c.heat_trend(row,t+181)['state']=='stale'
    tiny=dict(row,heat_samples=[[t-180,1],[t-90,10],[t,100]])
    assert c.heat_trend(tiny,t+1)['score']<tr['score']
    stable=dict(row,heat_samples=[[t-180,24000],[t-90,24000],[t,24000]])
    assert c.heat_trend(stable,t+1)['score']==0 and c.heat_trend(stable,t+1)['forecast']==24000
    decline=dict(row,heat_samples=[[t-180,24000],[t-90,14000],[t,10000]])
    assert c.heat_trend(decline,t+1)['score']==0 and 0<=c.heat_trend(decline,t+1)['forecast']<10000
    gap=dict(row,heat_samples=[[t-500,1000],[t-90,14000],[t,24000]])
    assert c.heat_trend(gap,t+1)['state']=='learning'
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)/'state.json';c.save_state(entries,path)
        rr={'uid':'7','room':'7'};c.restore_state({'7':rr},path,now=t+1)
        assert rr['heat_samples']==old and c.heat_trend(rr,t+1)['state']=='ready'
    c.apply_batch(entries,['7'],{'7':{'live':False}},t+2)
    assert not row['heat_samples']
    c.apply_batch(entries,['7'],{'7':{'live':True,'viewers':'500','start':t+3}},t+3)
    assert len(row['heat_samples'])==1 and c.heat_trend(row,t+3)['state']=='learning'
    c.apply_batch(entries,['7'],{'7':{'live':True,'viewers':'700','start':t+200}},t+200)
    assert len(row['heat_samples'])==1
    return {'actual_samples':True,'prediction_positive_negative':True,'tiny_room_not_dominant':True,'native_no_fake_samples':True,'gap_and_stale':True,'restart_cache':True,'new_broadcast_reset':True}

def check_existing_replay(mod):
    from types import SimpleNamespace as NS
    class Context:
        on=True
        def setting(self,k,d=None):return self.on if k=='auto_replay' else d
    ctx=Context()
    class Tile:
        def __init__(self,r):
            self.room={'room_id':r,'live':True}
    a,b,c=map(Tile,('A','B','C'))
    pa,pb,pc=[NS(play_session=i) for i in ('sa','sb','sc')]
    host=NS(settings={'recording_replay_storage':'ram','recording_replay_minutes':3},players={a:pa,b:pb,c:pc})
    class Memory:
        def __init__(self):
            self.instant={'A'};self.caches={'A':NS(player=pa,session='sa')};self.calls=[]
        def sync(self,rooms):
            self.calls.append(set(w.sources))
            assert set(w.sources)<= {'manual'},'auto source must not reach capture planner'
            return bool(self.instant)
    class Wall:
        _ram=True
        def __init__(self):
            self.host=host;self.memory=Memory();self.sources={'manual':NS(minutes=4)};self.closed=[];self.configured=[]
        def _remove(self,rid):self.sources.pop(rid);self._close_review(rid)
        def _close_review(self,rid):self.closed.append(rid)
        def sync_storage(self):
            self._ram=self.host.settings['recording_replay_storage']=='ram'
        def configure(self,durations,**kw):self.configured.append(dict(durations))
    w=Wall()
    bridge=mod.ExistingReplayBridge(ctx,w)
    assert w.memory.sync({'A':a,'B':b,'C':c})
    assert set(w.sources)=={'manual','A'} and w.sources['A'].minutes==3
    src=w.sources['A']
    src.comments.append((1,{}))
    w.memory.sync({'A':a,'B':b})
    assert w.sources['A'] is src and len(src.comments)==1
    # 1.1.7 retains the published buffer while switching its input.
    limits=[]
    w.instant_minutes=lambda rid:5
    w._reviews={'A':NS(set_limit=limits.append)}
    w.memory.caches['A']=NS(player=None,session='sa',capture=object())
    w.memory.sync({'A':a})
    assert w.sources['A'] is src and src.minutes==5 and limits==[300]
    assert not w.closed and len(src.comments)==1
    w.memory.caches['A']=NS(player=pa,session='sa')
    w.memory.sync({'A':a})
    assert w.sources['A'] is src and limits==[300]
    # A new room already has the host's native instant cache: expose it.
    # C is live but never added to native cache, so it must not get a source.
    w.memory.instant={'B','C'}
    w.memory.caches={'B':NS(player=pb,session='sb')}
    w.memory.sync({'B':b,'C':c})
    assert set(w.sources)=={'manual','B'} and 'A' in w.closed
    assert all(x=={'manual'} for x in w.memory.calls)
    # Turning the feature off retains native manual selections.
    ctx.on=False
    w.memory.sync({'B':b})
    assert set(w.sources)=={'manual'}
    ctx.on=True
    w.memory.sync({'B':b})
    assert 'B' in w.sources
    # RAM -> disk must remove all auto sources before native storage switch.
    host.settings['recording_replay_storage']='disk'
    w.sync_storage()
    assert set(w.sources)=={'manual'} and not w._ram
    w.memory.sync({'B':b})
    assert set(w.sources)=={'manual'}
    host.settings['recording_replay_storage']='ram';w.sync_storage()
    w.memory.sync({'B':b})
    assert 'B' in w.sources
    # Unload removes only the bridge-owned sources, restores methods.
    bridge.close()
    assert set(w.sources)=={'manual'} and w.memory.sync==bridge.original_sync
    return {'existing_buffer_only':True,'room_replacement':True,'keeps_same_source':True,'uncached_excluded':True,'disk_no_auto_sources':True,'toggle_manual_preserved':True,'unload_restores':True,'capture_planner_auto_sources':0}

def check_status_sources(panel,app):
    from PySide6.QtCore import QObject, Signal
    class Worker(QObject):
        updated=Signal(dict)
    class Handler:
        _CMD_CALLBACK_DICT={'DANMU_MSG':object()}
    host=panel.context.window
    worker=Worker()
    host._poller=worker
    wall,hidden=Handler(),Handler()
    host._danmaku_clients={'1':N(_client=N(_handler=wall))}
    host._ddm_history_v1=N(clients={'2':[N(_client=N(_handler=hidden)),'name','已连接',object()]})
    panel.tick.stop()
    panel.set_scan(True)
    panel.next_due=time.monotonic()+60
    panel.discovery_due=time.monotonic()+90
    panel.poll()
    assert len(panel.signals.links)==2
    assert set(panel.priority)=={'1','2'}
    assert 'LIVE' not in Handler._CMD_CALLBACK_DICT
    assert wall._CMD_CALLBACK_DICT['DANMU_MSG'] is Handler._CMD_CALLBACK_DICT['DANMU_MSG']
    worker.updated.emit({'3':{'live':True,'uname':'Test'},'4':{'live':False,'live_known':False}})
    app.processEvents()
    panel.poll()
    assert panel.entries['3']['live'] and panel.entries['3']['source']=='DD 状态'
    assert panel.entries['4']['live'] is None
    def push(handler,cmd):
        handler._CMD_CALLBACK_DICT[cmd](handler,None,{'cmd':cmd})
    panel.status_started=time.time()-1
    push(wall,'LIVE')
    push(hidden,'PREPARING')
    panel.results.put(('status',['1','2'],{'1':{'live':False},'2':{'live':True}},None))
    panel.poll()
    assert panel.entries['1']['live'] is True and panel.entries['2']['live'] is False
    assert panel.entries['1']['source']=='弹幕推送'
    assert panel.next_due-time.monotonic()>43
    assert not panel.priority and not panel.start_worker('status',['3'])
    push(hidden,'LIVE')
    push(wall,'PREPARING')
    panel.poll()
    assert panel.entries['1']['live'] is False and panel.entries['2']['live'] is True
    # No shared-data path remains, even when the scheduler is due.
    panel.next_due=time.monotonic()+60
    assert not panel.start_worker('feed',None)
    assert not panel.start_worker('catalog',None)
    assert panel.entries['2']['live'] is True
    old=hidden._CMD_CALLBACK_DICT['PREPARING']
    replacement=Handler()
    host._ddm_history_v1.clients['2'][0]._client._handler=replacement
    panel.sync_status_sources()
    assert hidden._CMD_CALLBACK_DICT is Handler._CMD_CALLBACK_DICT
    old(hidden,None,{'cmd':'PREPARING'})
    assert panel.event_queue.empty()
    # A different listener installed later must survive teardown.
    extra=object()
    replacement._CMD_CALLBACK_DICT['LIVE']=extra
    panel.set_scan(False)
    assert wall._CMD_CALLBACK_DICT is Handler._CMD_CALLBACK_DICT
    assert replacement._CMD_CALLBACK_DICT['LIVE'] is extra
    assert 'PREPARING' not in replacement._CMD_CALLBACK_DICT
    worker.updated.emit({'3':{'live':False}})
    app.processEvents()
    assert panel.event_queue.empty()
    del host._poller,host._danmaku_clients,host._ddm_history_v1

def run():
    report={}
    try:
        from PySide6.QtWidgets import QApplication,QWidget
        from PySide6.QtCore import Qt
        from ddm import plugins as host_api
        import importlib.util,sys
        from ..src import catalog_core as c
        path=Path(__file__).resolve().parents[1]/'plugin.py'
        spec=importlib.util.spec_from_file_location('ddm_plugin_vup_radar_validation',path)
        mod=importlib.util.module_from_spec(spec);sys.modules[spec.name]=mod;spec.loader.exec_module(mod)
        assert isinstance(mod.plugin,host_api.Plugin)
        app=QApplication.instance() or QApplication([])
        class Host(QWidget):
            def __init__(self):super().__init__();self.received=[]
            def _place_live_notice_rooms(self,rooms):self.received=list(rooms)
        class Mock:
            window=Host()
            def setting(self,k,d=None):return d
            def set_setting(self,k,v):pass
            def notify(self,*args,**kw):return True
        class Owner:
            context=Mock()
            def set_running(self,_):pass
            def set_checked(self,_):pass
        with tempfile.TemporaryDirectory() as d:
            mod._core.ROOT=Path(d)
            blank=mod.Radar(Owner(),Path(d)/'empty.json')
            blank.tick.stop()
            blank.set_scan(True)
            assert not blank.entries and blank.scan
            original_fetch=mod.fetch_discovery
            original_probe=mod._core.probe_cdn
            mod._core.probe_cdn=lambda base: 0.1 if base==mod._core.DISCOVERY_CDNS[1] else 0.3
            now=time.time()
            calls=[]
            def fetch(base):
                assert base==mod._core.DISCOVERY_CDNS[1]
                calls.append(time.monotonic())
                return c.parse_discovery([dict(mid=1,roomid=1,uname='Test',liveStatus=0,liveStartTime=(now-100)*1000)],now)
            mod.fetch_discovery=fetch
            assert blank.start_discovery()
            blank.discovery_worker.join()
            blank.poll_discovery()
            assert len(blank.entries)==1 and blank.entries['1']['live'] is None
            assert 59<=blank.discovery_due-time.monotonic()<=90
            assert not blank.start_discovery() and len(calls)==1
            def fail(base):
                calls.append(time.monotonic())
                raise TimeoutError()
            mod.fetch_discovery=fail
            blank.discovery_due=time.monotonic()-1
            assert blank.start_discovery()
            blank.discovery_worker.join()
            blank.poll_discovery()
            assert blank.discovery_error=='TimeoutError' and len(blank.entries)==1
            assert not blank.start_discovery() and len(calls)==2
            assert blank.discovery_cdns.failures==1
            for i in range(4):
                blank.discovery_due=time.monotonic()-1
                assert blank.start_discovery()
                blank.discovery_worker.join();blank.poll_discovery()
            assert blank.discovery_cdns.current==mod._core.DISCOVERY_CDNS[0] and blank.discovery_cdns.failures==0
            assert len(calls)==6 and len(blank.entries)==1 and not blank.start_discovery()
            mod.fetch_discovery=original_fetch
            mod._core.probe_cdn=original_probe
            blank.shutdown()
            sample=[dict(mid=i,roomid=i,uname='SampleHost' if i==1 else f'主播{i}',follower=i,liveStartTime=(now-100)*1000) for i in range(1,831)]
            def seed(panel):
                panel.entries=c.parse_discovery(sample,now)
                panel.index_rooms()
                panel.discovery_due=time.monotonic()+90
                panel.render()
            probe=mod.Radar(Owner(),Path(d)/'push.json')
            seed(probe)
            try:check_status_sources(probe,app)
            finally:probe.shutdown()
            state=Path(d)/'state.json';p=mod.Radar(Owner(),state)
            seed(p)
            assert len(p.entries)==830 and p.model.rowCount()==830 and p.auto_wall.isChecked()
            assert p.wall_rank.currentData()=='heat'
            p.wall_rank.setCurrentIndex(1);assert p.wall_rank.currentData()=='followers'
            p.wall_rank.setCurrentIndex(0);assert p.wall_rank.currentData()=='heat'
            p.wall_rank.setCurrentIndex(2);assert p.wall_rank.currentData()=='surge'
            p.wall_rank.setCurrentIndex(0)
            assert p.model.columnCount()==13
            assert p.table.horizontalHeader().hiddenSectionCount()==5
            assert not p.routes.isEnabled() and not p.chat_toggle.isEnabled()
            p.toggle_column(4,True)
            assert not p.table.isColumnHidden(4)
            p.reset_columns()
            assert p.table.isColumnHidden(4)
            assert p.wall_rank.findData('concurrent')==3
            rid=next(iter(p._rooms))
            p.accept_stats({rid:{'online':123,'popularity':800}})
            row=next(iter(p._rooms[rid].values()))
            assert c.concurrent(row)==123 and c.concurrent(row,time.time()+181)==-1
            p.accept_stats({rid:{'popularity':5000}})
            assert c.concurrent(row)==123

            p.search.setText('sam');p.search.setText('SampleHost')
            assert p.search_timer.isActive()
            p.search.returnPressed.emit()
            assert p.model.rowCount()==1 and p.clear_search.isEnabled() and not p.search_timer.isActive()
            host=p.context.window
            submitted=[]
            added=[]
            from types import SimpleNamespace as Sidebar
            host.sidebar=Sidebar(rooms=lambda:added,default_folder=lambda:{'id':'my-default'})
            def follow(batch,*,folder_id,pending_count,on_complete):
                assert folder_id=='my-default' and pending_count==0
                submitted.append(batch);added.extend(batch);on_complete()
            host._import_selected_follows=follow
            p.follow_clicked(p.model.index(0,7))
            assert len(submitted)==1 and submitted[0][0]['room_id']==p.model.rows[0]['room']
            assert p.model.rows[0]['uid'] in p.followed
            p.follow_selected(rows=[p.model.rows[0]])
            assert len(submitted)==1 and len(added)==1
            added.clear();p.sync_follows()
            assert not p.followed
            from PySide6.QtCore import QItemSelectionModel
            p.table.selectRow(0)
            p.clear_search.click()
            assert len(p.selected())==1
            another=next(i for i,r in enumerate(p.model.rows) if r['room'] and r['uid']!=p.selected()[0]['uid'])
            p.table.selectionModel().select(p.model.index(another,0),QItemSelectionModel.Select|QItemSelectionModel.Rows)
            assert not p.row_actions['打开 B 站'].isEnabled()
            p.filter.setCurrentIndex(6)
            assert p.model.rowCount()==2 and len(p.selected())==2
            p.row_actions['优先刷新开播状态'].click()
            assert set(p.priority)=={r['room'] for r in p.selected()}
            p.set_scan(False)
            p.row_actions['批量上墙'].click();assert len(p.context.window.received)==2
            p.row_actions['清空选择'].click()
            assert not p.selected() and not p.row_actions['复制房号'].isEnabled() and p.filter.currentIndex()==0
            p.load_columns(dict(order=list(reversed(range(15))),visible=[1,8,11,14],widths=list(range(100,115))))
            assert p.table.horizontalHeader().logicalIndex(0)==12 and p.widths[12]==114
            assert not p.table.isColumnHidden(12) and p.table.horizontalHeader().hiddenSectionCount()==11
            p.reset_columns()
            t=time.time()
            batch=c.select_batch(p.entries,now=t)
            assert len(batch)==100 and len(set(batch))==100
            r=next(x for x in p.entries.values() if x['room']==batch[0])
            c.apply_batch(p.entries,[r['room']],{r['room']:{'live':False}},t-2)
            assert c.fresh_live(r,t-2) is False
            assert len(c.apply_batch(p.entries,[r['room']],{r['room']:{'live':True,'title':'fixture','viewers':'1'}},t-1))==1
            assert c.fresh_live(r,t+1600) is None
            assert c.group(r,now=t)=='high'
            c.apply_batch(p.entries,[r['room']],{},t)
            assert c.fresh_live(r,t) is None and r['last_known'] is True and r['checked']==t-1
            p.priority=[r['room']];p.next_due=time.monotonic()+45
            p.persist()
            assert not p.start_worker('feed',None)
            p.set_scan(True)
            assert p.dialog is None and not p.isWindow() and not p.isVisible()
            p.context.window.setProperty('appearanceLight',False)
            p.show();app.processEvents()
            dialog=p.dialog
            assert isinstance(dialog,mod.QDialog) and dialog.parentWidget() is p.context.window
            assert p.window() is dialog and dialog.isVisible() and not p.light_mode
            assert p.settings_box.isHidden() and p.monitor_label.isVisible()
            p.settings_btn.click()
            assert p.settings_box.isVisible() and p.routes.isVisible()
            p.settings_btn.click()
            assert p.settings_box.isHidden() and len(p.row_actions)==6
            for light in (True,False):
                p.context.window.setProperty('appearanceLight',light)
                app.processEvents();app.processEvents()
                assert dialog.light_mode==p.light_mode==light
                dialog.close();app.processEvents()
                assert not p.isVisible() and p.tick.isActive() and p.scan
                p.show();app.processEvents()
                assert p.window() is dialog and p.isVisible()
            p.hide_panel();assert not dialog.isVisible()
            p.show();dialog.reject();assert not p.isVisible() and p.scan
            p.set_scan(False)
            p.shutdown();app.processEvents()
            p2=mod.Radar(Owner(),state)
            p2.tick.stop()
            assert not p2.entries
            assert p2.discovery_due>time.monotonic()
            seed(p2)
            rr=p2.entries[r['uid']]
            assert rr['checked']==0 and rr['last_known'] is None
            assert not p2.start_worker('status',[r['room']])
            p2.event_queue.put((r['room'],False,{},t+.1));p2.poll()
            assert c.fresh_live(rr,t+.1) is False and rr['source']=='CE实时事件'
            p2.shutdown();app.processEvents()
            # Verify delayed background launch without relying on CE app.started.
            from PySide6.QtWidgets import QToolButton
            plugin=mod.VupRadarPlugin();plugin.context=Owner.context;plugin.panel=None;plugin.button=QToolButton(Owner.context.window);plugin.pending_events=[]
            original=mod.Radar;mod.Radar=lambda owner:original(owner,Path(d)/'startup.json')
            plugin.start_background_if_enabled();assert plugin.panel is not None and plugin.panel.scan and plugin.panel.auto_wall.isChecked()
            plugin.panel.shutdown();mod.Radar=original;app.processEvents()
            entries=c.parse_discovery(sample,now)
            ids=c.select_batch(entries,now=t)
            assert len(ids)==100 and len(set(ids))==100
            wall=check_auto_wall(c,t)
            trends=check_trends(c,t)
            replay=check_existing_replay(mod)
            report={'trend':trends,'replay_bridge':replay,'startup_auto_wall_default':'PASS','auto_wall':wall,'ui':'PASS','actual_loader_import':'PASS','candidates':830,'batch':100,'restart_cache':'PASS','request_gate_restart':'PASS','unknown_preserves_last_state':'PASS','live_discovery':'PASS','failure_no_retry':'PASS','cdn_five_failover':'PASS','native_event_reuse':'PASS','push_and_reconnect':'PASS','batch_wall_dispatch':'PASS','network':'not called during offline test'}
    except Exception as e:
        import traceback
        report={'ui':'FAIL','error':str(e),'trace':traceback.format_exc()}
    Path(__file__).with_name('selfcheck_result.json').write_text(json.dumps(report,ensure_ascii=True,indent=2),encoding='utf-8')
    return 0 if report.get('ui')=='PASS' else 1
