import json, time, math
from pathlib import Path
from collections import defaultdict
ROOT=Path(__file__).resolve().parents[1]
BATCH=100
INTERVAL_MS=45000
FRESH_SECONDS=1500
DAY=86400
HISTORY_DAYS=14
CADENCE={'high':300,'medium':1800,'low':7200}
QUOTA={'high':40,'medium':15,'low':45}

def valid_time(value, now):
    try: value=float(value)
    except (ValueError,TypeError): return 0.
    return value if math.isfinite(value) and 0 < value <= now+5 else 0.

def group(row, favorites=(), now=None):
    now=time.time() if now is None else now
    if (row.get('uid') in favorites or
            fresh_live(row,now) is True or row.get('last_known') is True):
        return 'high'
    starts=[t for t in row.get('starts',[]) if 0<=now-t<=HISTORY_DAYS*DAY]
    # Repeated opening within the current two-hour window, not follower count.
    if len(starts)>=2:
        hour=time.localtime(now).tm_hour
        matching=0
        for t in starts:
            if (time.localtime(t).tm_hour-hour)%24 in (0,1,23):
                matching+=1
                if matching>=2:return 'high'
    if 0<row.get('last_live_at',0) and now-row['last_live_at']<=HISTORY_DAYS*DAY:return 'medium'
    return 'low'

def safe_id(x):
    x=str(x or '')
    return x if x.isdigit() and int(x)>0 else ''

DISCOVERY_CDNS=('https://api.vtbs.moe','https://cfapi.vtbs.moe','https://hkapi.vtbs.moe')
DISCOVERY_URL=DISCOVERY_CDNS[0]+'/v1/info'
CDN_FAILURE_THRESHOLD=5
DISCOVERY_MIN=60
DISCOVERY_JITTER=30
DISCOVERY_MAX_BYTES=32*1024*1024

def discovery_delay():
    import random
    return DISCOVERY_MIN+random.uniform(0,DISCOVERY_JITTER)

def parse_discovery(payload,now=None):
    """Only a complete valid public snapshot may replace the candidate list."""
    now=time.time() if now is None else now
    if not isinstance(payload,list) or not payload:
        raise ValueError('Invalid or empty directory response')
    rows={}
    valid=0
    for x in payload:
        if not isinstance(x,dict) or 'liveStartTime' not in x:
            raise ValueError('Incomplete directory response')
        uid=safe_id(x.get('mid'))
        room=safe_id(x.get('roomid'))
        if not uid:raise ValueError('Invalid directory UID')
        try:
            raw=float(x.get('liveStartTime') or 0)
        except (ValueError,TypeError):raise ValueError('Invalid stream start')
        if not math.isfinite(raw) or raw<0:raise ValueError('Invalid stream start')
        valid+=1
        if not room or not raw:continue
        start=valid_time(raw/1000,now)
        if not start:continue
        try:followers=max(0,int(x.get('follower') or 0))
        except (ValueError,TypeError,OverflowError):followers=0
        rows[uid]={'uid':uid,'room':room,'name':str(x.get('uname') or uid),
                   'followers':followers,'title':str(x.get('title') or ''),
                   'candidate_start':start,'viewers':'','live':None,
                   'checked':0.,'attempted':0.,'last_live_at':0.,'last_known':None,
                   'starts':[],'source':'','observed_since':0.}
    if valid!=len(payload):raise ValueError('Incomplete directory response')
    return rows

def probe_cdn(base):
    """Measure one small public ping, not a full roster download."""
    import urllib.request
    import http.client
    start=time.monotonic()
    try:
        request=urllib.request.Request(base+'/meta/ping',headers={
            'Accept':'text/plain, application/json','User-Agent':'DDM-VUP-Radar/1.6.4'})
        with urllib.request.urlopen(request,timeout=8) as response:
            if response.read(64).strip()!=b'pong':return None
        return time.monotonic()-start
    except (OSError,ValueError,http.client.HTTPException):return None

class DiscoveryCDNs:
    """Rank official endpoints once per startup; fail over only after five
    consecutive scheduled availability failures. Never parallel-fetch data."""
    def __init__(self):
        self.order=DISCOVERY_CDNS
        self.latencies={}
        self.ready=False
        self.index=0
        self.failures=0

    @property
    def current(self):return self.order[self.index]

    def initialize(self,measure=None):
        if self.ready:return self.current
        from concurrent.futures import ThreadPoolExecutor
        measure=measure or probe_cdn
        with ThreadPoolExecutor(max_workers=len(DISCOVERY_CDNS)) as pool:
            values=tuple(pool.map(measure,DISCOVERY_CDNS))
        self.latencies=dict(zip(DISCOVERY_CDNS,values))
        self.order=tuple(sorted(DISCOVERY_CDNS,key=lambda base:(
            self.latencies[base] is None,self.latencies[base] if self.latencies[base] is not None else float('inf'))))
        self.ready=True
        return self.current

    def success(self):self.failures=0

    def failed(self):
        self.failures+=1
        if self.failures<CDN_FAILURE_THRESHOLD:return False
        self.index=(self.index+1)%len(self.order)
        self.failures=0
        return True

def discovery_error(exc):
    """A service-wide access/limit response is not a CDN outage."""
    from urllib.error import HTTPError
    from email.utils import parsedate_to_datetime
    limited=isinstance(exc,HTTPError) and exc.code in (401,403,429)
    delay=300 if limited else 0
    if isinstance(exc,HTTPError):
        header=exc.headers.get('Retry-After') if exc.headers else None
        if header:
            try:
                seconds=float(header)
                if math.isfinite(seconds):delay=max(delay,seconds)
            except (TypeError,ValueError):
                try:delay=max(delay,parsedate_to_datetime(header).timestamp()-time.time())
                except (TypeError,ValueError,OverflowError):pass
    return type(exc).__name__+(f' {exc.code}' if isinstance(exc,HTTPError) else ''),not limited,delay

def fetch_discovery(base=DISCOVERY_CDNS[0]):
    import urllib.request
    if base not in DISCOVERY_CDNS:raise ValueError('Unknown CDN')
    request=urllib.request.Request(base+'/v1/info',headers={
        'Accept':'application/json','User-Agent':'DDM-VUP-Radar/1.6.4'})
    # One scheduled request, no automatic retry.
    with urllib.request.urlopen(request,timeout=30) as response:
        raw=response.read(DISCOVERY_MAX_BYTES+1)
    if len(raw)>DISCOVERY_MAX_BYTES:raise ValueError('Directory response too large')
    return parse_discovery(json.loads(raw))

def merge_discovery(previous,candidates):
    """Candidate discovery never certifies a room or overwrites a native event."""
    result={}
    for uid,new in candidates.items():
        old=previous.get(uid)
        if old and old.get('room')==new['room'] and old.get('candidate_start')==new['candidate_start']:
            row={**old,'name':new['name'],'followers':new['followers']}
            if not row.get('title'):row['title']=new['title']
        else:row=new.copy()
        result[uid]=row
    return result

def fresh_live(row,now=None):
    now=time.time() if now is None else now
    age=now-row.get('checked',0)
    return row.get('live') if row.get('checked',0)>0 and 0<=age<FRESH_SECONDS else None

def select_batch(entries,priority=(),now=None,*,favorites=(),tracked=()):
    now=time.time() if now is None else now
    favorites=set(favorites);priority=set(priority);tracked=set(tracked)
    by_room={}
    for r in entries.values():
        room=r.get('room')
        if room and (room not in by_room or r.get('uid') in favorites):by_room[room]=r
    groups=defaultdict(list)
    changes=[]
    for room,r in by_room.items():
        attempted=max(r.get('attempted',0),r.get('checked',0))
        if attempted and now-attempted<60:continue
        if room in priority:
            changes.append((attempted, room))
            continue
        # Keep useful samples for the rooms in rotation within the existing
        # batch budget. Never fetch additional data to calculate a ranking.
        active=room in tracked and fresh_live(r,now) is True
        tier='high' if active else group(r,favorites,now)
        if attempted and now-attempted<(120 if active else 300 if r.get('candidate_start') else CADENCE[tier]):continue
        groups[tier].append((attempted,room,active))
    for arr in groups.values():arr.sort()
    # Drain explicit priority requests first, within the same batch budget.
    picked=[row[1] for row in sorted(changes)[:BATCH]]
    if len(picked)==BATCH:return picked
    # Leave space for the rest of the high tier, even with 32 tracked rooms.
    timely=[item for item in groups['high'] if item[2]][:16]
    if timely:
        marked=set(timely)
        groups['high']=timely+[item for item in groups['high'] if item not in marked]
    for tier in ('high','medium','low'):
        count=min(QUOTA[tier],BATCH-len(picked))
        picked.extend(x[1] for x in groups[tier][:count])
        groups[tier]=groups[tier][count:]
    # Unused capacity helps the oldest due rows, preserving each tier's reserve.
    if len(picked)<BATCH:
        remaining=sorted(x for arr in groups.values() for x in arr)
        picked.extend(x[1] for x in remaining[:BATCH-len(picked)])
    return picked

def normalize_status(data):
    return {str(k):{'live':v.get('live') if type(v.get('live')) is bool and v.get('live_known',True) else None,
                    'title':str(v.get('title') or ''),'viewers':str(v.get('viewers') or ''),
                    'name':str(v.get('uname') or ''),'start':v.get('live_start_ts',0)}
            for k,v in data.items() if isinstance(v,dict)}

def native_fetch(ids):
    from ddm import bili
    query=getattr(bili,'_rooms_status_base',None)
    if not callable(query):raise RuntimeError('宿主缺少安全批量接口')
    data,_=query(list(ids)[:BATCH],resolve_missing=False,timeout=8)
    if not isinstance(data,dict):raise RuntimeError('直播状态格式异常')
    return normalize_status(data)


# Trends use only real, timestamped popularity responses from the existing
# batch. They are never estimated from followers or a native live transition.
TREND_WINDOW=900
TREND_MAX=12
TREND_FRESH=180
FORECAST_SECONDS=300

def clean_heat_samples(samples,now):
    if not isinstance(samples,list):return []
    out={}
    for value in samples:
        if not isinstance(value,(tuple,list)) or len(value)!=2:continue
        try:t,v=map(float,value)
        except (ValueError,TypeError):continue
        if not math.isfinite(t) or not math.isfinite(v) or v<0 or not 0<=now-t<=TREND_WINDOW:continue
        out[t]=v
    return [[t,v] for t,v in sorted(out.items())][-TREND_MAX:]

def record_heat(row,found,live,old,now):
    if not live:
        row['heat_samples']=[];row['heat_start']=0.
        return
    start=valid_time(found.get('start'),now)
    prev_start=row.get('heat_start',0.)
    # Never carry the last broadcast's curve into a newly started session.
    if old is False or (start and prev_start and abs(start-prev_start)>120):
        row['heat_samples']=[]
    if start:row['heat_start']=start
    elif old is False:row['heat_start']=now
    samples=clean_heat_samples(row.get('heat_samples',[]),now)
    # Missing heat from an event is not zero, not a new sample.
    if 'viewers' in found:
        value=heat_value(found.get('viewers'))
        if math.isfinite(value) and value>=0:
            if samples and now-samples[-1][0]<15:
                # Duplicate/interleaved confirmations do not inflate confidence.
                samples[-1]=[now,value]
            else:samples.append([now,value])
    row['heat_samples']=samples[-TREND_MAX:]

def heat_trend(row,now=None):
    from statistics import median
    now=time.time() if now is None else now
    if fresh_live(row,now) is not True:return {'state':'offline' if fresh_live(row,now) is False else 'unknown','score':0.}
    samples=clean_heat_samples(row.get('heat_samples',[]),now)
    if not samples:return {'state':'learning','count':0,'score':0.}
    # Cut at a data gap; no interpolation across an unobserved interval.
    for i in range(len(samples)-1,0,-1):
        if samples[i][0]-samples[i-1][0]>300:
            samples=samples[i:];break
    samples=samples[-6:]
    n=len(samples);t,cur=samples[-1];age=now-t
    if age>TREND_FRESH:return {'state':'stale','count':n,'age':age,'score':0.}
    result={'state':'learning','count':n,'age':age,'current':cur,'score':0.}
    if n<2:return result
    span=t-samples[0][0];delta=cur-samples[0][1]
    result.update(span=span,delta=delta,relative=delta/max(1.,samples[0][1]),values=[v for _,v in samples])
    if n<3 or span<60:return result
    # Median pairwise slopes on real time; blend with most recent pace,
    # damp the extrapolation and cap it at finite nonnegative estimates.
    slopes=[(samples[j][1]-samples[i][1])/(samples[j][0]-samples[i][0])
            for i in range(n) for j in range(i+1,n) if samples[j][0]>samples[i][0]]
    if not slopes:return result
    latest=(cur-samples[-2][1])/(t-samples[-2][0])
    slope=0.65*median(slopes)+0.35*latest
    gain=max(-.8*cur,min(2*max(cur,1.),slope*FORECAST_SECONDS*.70))
    predicted=max(0.,cur+gain)
    # Do not give a tiny stream a huge score just because its denominator
    # is tiny. Positive measured growth and positive forecast both required.
    observed=max(0.,delta/span*FORECAST_SECONDS)
    score=(.65*observed+.35*gain)*(1+min(2.,gain/max(cur,1000.))) if delta>0 and gain>0 else 0.
    result.update(state='ready',forecast=predicted,gain=gain,score=max(0.,score))
    return result

def apply_batch(entries,requested,result,now=None,*,source='B站批量'):
    now=time.time() if now is None else now
    wanted=set(requested);started=[];seen=set()
    for r in entries.values():
        room=r.get('room')
        if room not in wanted:continue
        old=r.get('last_known',r.get('live'))
        old_checked=r.get('checked',0)
        if old_checked>now:continue
        found=result.get(room,{})
        live=found.get('live') if type(found.get('live')) is bool else None
        r['attempted']=now
        if live is None:
            # Preserve last verified state and timestamp, but flag current uncertainty.
            r['live']=None
            continue
        r['checked']=now
        r['source']=source
        r['live']=live
        r['last_known']=live
        if not live or old is False:
            r.pop('online_at',None);r.pop('concurrent',None)
        record_heat(r,found,live,old,now)
        r['observed_since']=r.get('observed_since',0) or now
        if found.get('name'):r['name']=str(found['name'])
        if found.get('title'):r['title']=str(found['title'])
        if 'viewers' in found:r['viewers']=str(found.get('viewers') or '') if live else ''
        elif not live:r['viewers']=''
        starts=[t for t in r.get('starts',[]) if 0<=now-t<=HISTORY_DAYS*DAY]
        if live:
            r['last_live_at']=now
            # Use actual server start when provided; otherwise observed false->true.
            start=valid_time(found.get('start'),now)
            if start and start<now-HISTORY_DAYS*DAY:start=0.
            if not start and old is False:start=now
            if start and not any(abs(start-t)<120 for t in starts):starts.append(start)
            if old is False and old_checked and now-old_checked<=FRESH_SECONDS and room not in seen:
                started.append(r.copy());seen.add(room)
        r['starts']=sorted(starts)[-64:]
    return started

STATE_KEYS=('live','checked','attempted','last_live_at','last_known','starts','source','observed_since','title','viewers','heat_samples','heat_start')
def save_state(entries,path=None,*,gate=0.,priority=(),cooldown=0.,blocked=False,discovery_gate=0.):
    path=Path(path or ROOT/'radar_state.json')
    rows={r['room']:{k:r[k] for k in STATE_KEYS if k in r} for r in entries.values() if r.get('room') and (r.get('checked') or r.get('attempted'))}
    data={'version':1,'saved':time.time(),'gate':gate,'priority':list(priority)[:100],'cooldown':cooldown,'blocked':bool(blocked),'discovery_gate':discovery_gate}
    tmp=path.with_suffix('.tmp')
    # Keep individual encoder calls short so a large checkpoint cannot hold
    # the interpreter lock over the whole roster.
    encode=json.JSONEncoder(ensure_ascii=False,separators=(',',':')).encode
    with tmp.open('w',encoding='utf-8') as f:
        f.write(encode(data)[:-1]+',"rooms":{')
        for i,(rid,row) in enumerate(rows.items()):
            if i:f.write(',')
            f.write(encode(str(rid))+':'+encode(row))
        f.write('}}')
    tmp.replace(path)

def restore_state(entries,path=None,now=None):
    path=Path(path or ROOT/'radar_state.json')
    now=time.time() if now is None else now
    try:data=json.loads(path.read_text(encoding='utf-8'))
    except (OSError,ValueError):return {}
    if not isinstance(data,dict) or data.get('version')!=1 or not isinstance(data.get('rooms'),dict):return {}
    for r in entries.values():
        saved=data['rooms'].get(r['room'])
        if not isinstance(saved,dict):continue
        for k in ('checked','attempted','last_live_at','observed_since'):r[k]=valid_time(saved.get(k),now)
        for k in ('live','last_known'):r[k]=saved.get(k) if type(saved.get(k)) is bool else None
        for k in ('source','title','viewers'):r[k]=str(saved.get(k) or '')[:512]
        r['heat_samples']=clean_heat_samples(saved.get('heat_samples',[]),now) if r.get('last_known') is True else []
        r['heat_start']=valid_time(saved.get('heat_start'),now)
        starts=saved.get('starts',[])
        r['starts']=sorted(set(t for t in (valid_time(v,now) for v in starts) if t and now-t<=HISTORY_DAYS*DAY))[-64:] if isinstance(starts,list) else []
    return {k:data.get(k) for k in ('gate','priority','cooldown','blocked','saved','discovery_gate')}

class LiveSignals:
    """Listen on the CE blivedm handlers that are already connected.

    CE has one handler per connection. Only fill unhandled command slots on
    that instance. Never replace its handler or modify the shared class table.
    """
    def __init__(self, events):
        self.events=events
        self.links={}

    def _subscribe(self, handler, rid):
        table=getattr(handler,'_CMD_CALLBACK_DICT',None)
        if not isinstance(table,dict) or not hasattr(handler,'__dict__'):return
        owned='_CMD_CALLBACK_DICT' in vars(handler)
        events=self.events
        callbacks={}
        def receive(_,client,command):
            if not isinstance(command,dict):return
            cmd=str(command.get('cmd','')).partition(':')[0]
            if cmd not in callbacks:return
            # The binding is to the transport, never a user-supplied chat field.
            events.put((rid,cmd=='LIVE',{'signal':True},time.time()))
        for cmd in ('LIVE','PREPARING'):
            if table.get(cmd) is None:callbacks[cmd]=receive
        if not callbacks:return
        local={**table,**callbacks}
        try:handler._CMD_CALLBACK_DICT=local
        except (AttributeError,TypeError):return
        self.links[id(handler)]=(handler,rid,table,owned,local,callbacks)

    def _detach(self,key):
        handler,_,table,owned,local,callbacks=self.links.pop(key)
        commands=tuple(callbacks.items())
        callbacks.clear()
        if getattr(handler,'_CMD_CALLBACK_DICT',None) is not local:return
        try:
            restored=local.copy()
            for cmd,callback in commands:
                if restored.get(cmd) is callback:
                    if cmd in table:restored[cmd]=table[cmd]
                    else:restored.pop(cmd,None)
            if restored!=table:handler._CMD_CALLBACK_DICT=restored
            elif owned:handler._CMD_CALLBACK_DICT=table
            else:del handler._CMD_CALLBACK_DICT
        except (AttributeError,TypeError):pass

    def sync(self,host,rooms):
        active={}
        clients=getattr(host,'_danmaku_clients',{})
        history=getattr(getattr(host,'_ddm_history_v1',None),'clients',{})
        for source in (clients,history):
            if not isinstance(source,dict):continue
            for rid,worker in list(source.items()):
                rid=str(rid)
                if rid not in rooms:continue
                if isinstance(worker,(list,tuple)) and worker:worker=worker[0]
                handler=getattr(getattr(worker,'_client',None),'_handler',None)
                if handler is not None:active[id(handler)]=(handler,rid)
        for key in list(self.links):
            if key not in active or active[key][1]!=self.links[key][1]:self._detach(key)
        attached=set()
        for key,(handler,rid) in active.items():
            if key not in self.links:
                self._subscribe(handler,rid)
                if key in self.links:attached.add(rid)
        return attached

    def close(self):
        for key in list(self.links):self._detach(key)

# No network here. The host is the sole owner of the video tiles.
def concurrent(row,now=None):
    # Only accept the numeric online field supplied by CE's room stats.
    now=time.time() if now is None else now
    if not 0<=now-row.get('online_at',0)<180:return -1
    return row.get('concurrent',-1)

def heat_value(value):
    import re
    text=str(value or '').strip().replace(',','')
    m=re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*([万亿wWkK]?)",text)
    if not m:return -1
    try:return float(m[1])*{'':1,'万':10000,'亿':100000000,'w':10000,'W':10000,'k':1000,'K':1000}[m[2]]
    except (ValueError,KeyError):return -1

def room_id(room):
    return str(room.get('room_id') or '') if isinstance(room,dict) else ''

def wall_protected(host):
    # A failed native-follow snapshot must not lead to unprotected replacement.
    native=host.sidebar.rooms()
    if not isinstance(native,(list,tuple)):raise ValueError('unknown native follow list')
    protected={room_id(r) for r in native}
    # Native recording/monitoring plans should never be interrupted.
    watcher=getattr(host,'auto_recording',None)
    if watcher is not None:
        protected.update(str(rid) for rid in watcher.watched_rooms())
    protected.discard('')
    return protected

def auto_wall_step(host,entries,favorites=(),*,now=None,excluded=(),rank_by="heat"):
    now=time.time() if now is None else now
    if getattr(host,'_closing',True) or getattr(host,'_startup_layout_pending',False) or getattr(host,'_applying_room_preset',False) or getattr(host,'_interactive_resize',False):return None,'布局调整中'
    if getattr(host,'_fullscreen_tile',None) is not None or getattr(getattr(host,'_tray',None),'playback_suspended',False):return None,'暂停补墙'
    if getattr(host,'_match_sync_active',False):return None,'赛事工作区保护'
    try:
        wall=host.wall;placement=host.room_placement
        if getattr(getattr(host.sidebar,'drag_session',None),'active',False):return None,'正在拖动'
        if getattr(getattr(placement,'replacement',None),'replacement_rooms',None):return None,'正在手动替换'
        # Native visibility excludes hidden slots and dedicated chat panels.
        visible=list(wall.visible_tiles());video=set(wall.video_slots())
        targets=[tile for tile in visible if tile in video]
        native=wall_protected(host)
        all_tiles=list(wall.tiles)+list(getattr(getattr(host,'picture_in_picture',None),'parallel_tiles',()))
        occupied={room_id(tile.room) for tile in all_tiles}
        protected=set(native)
        protected.update(r['room'] for r in entries.values() if r.get('uid') in favorites and r.get('room'))
        players=host.players;resolvers=host._resolvers;recording=host.recorder.sessions;capture=host._pending_capture
        if not callable(placement.drop_room) or not callable(host._tile_of):return None,'宿主接口不支持'
    except (AttributeError,RuntimeError,ValueError,TypeError):return None,'无法确认保护状态，保持画面不变'
    by_room={r['room']:r for r in entries.values() if r.get('room')}
    def safe(tile):
        if tile in players or tile in resolvers or tile in recording or tile in capture or getattr(tile,'_player_active',False):return False
        r=tile.room;rid=room_id(r)
        if not rid:return True
        if rid in protected or not rid.isdigit():return False
        if any(r.get(k) is True for k in ('pinned','fixed','locked','auto_follow','followed')):return False
        # Confirmed native offline only. Never treat an unknown, pause or stream failure as offline.
        native_off=(r.get('live') is False and r.get('live_known') is True
                    and getattr(tile,'_status_text','') in ('未开播','已下播'))
        # A recently confirmed radar offline status can supplement a stale native slot,
        # but never override an active player, native live flag, unknown cache, or protected room.
        measured=by_room.get(rid,{})
        radar_off=(fresh_live(measured,now) is False and now-measured.get('checked',0)<=180 and
                   measured.get('source') in ('B站批量','CE实时事件') and r.get('live') is not True)
        return native_off or radar_off
    targets=[t for t in targets if safe(t)]
    if not targets:return None,'暂无可替换格'
    # Keep native follow rooms under native control. Do not duplicate hidden/PiP rooms.
    candidates={}
    for row in entries.values():
        rid=row.get('room')
        if not rid or rid in occupied or rid in native or rid in excluded or fresh_live(row,now) is not True or now-row.get('checked',0)>180:continue
        if rid not in candidates or row['checked']>candidates[rid]['checked']:candidates[rid]=row
    if not candidates:return None,'等待近期核实的在播候选'
    def rank(row):
        heat=heat_value(row.get('viewers'))
        try:followers=max(0,int(row.get('followers') or 0))
        except (ValueError,TypeError):followers=0
        if rank_by=='concurrent':return (concurrent(row,now),heat,row['checked'],row['room'])
        if rank_by=='followers':return (followers,heat,row['checked'],row['room'])
        if rank_by=='surge':
            trend=heat_trend(row,now);score=trend['score']
            return (score,heat,row['checked'],row['room'])
        return (heat,row['checked'],row['room'])
    row=max(candidates.values(),key=rank)
    tile=next((t for t in targets if not room_id(t.room)),targets[0])
    old=room_id(tile.room)
    try:
        # Revalidate immediately before touching exact tile; avoid swap to any other slot.
        if tile not in wall.visible_tiles() or tile not in wall.video_slots() or room_id(tile.room)!=old or not safe(tile) or host._tile_of(row['room']) is not None:return None,'画面已变化'
        if old and old in wall_protected(host):return None,'原生房间保护'
        room={'room_id':row['room'],'uname':row['name'],'title':row.get('title',''),'viewers':row.get('viewers',''),'live':True,'live_known':True,'platform':'bilibili'}
        placement.drop_room(tile,row['room'],room=room)
        if room_id(tile.room)!=row['room']:return None,'宿主未完成放置'
        # Keep the host tile audio settings; do not alter unrelated audio.
        if rank_by=='concurrent':
            value=concurrent(row,now)
            return row['room'],f"已补墙 {row['name']} · "+(f'同接 {value}' if value>=0 else '同接未知，按人气补位')
        if rank_by=='followers':
            return row['room'],f"已补墙 {row['name']} · 粉丝 {rank(row)[0]:,}"
        if rank_by=='surge':
            trend=heat_trend(row,now)
            if trend['score']>0:return row['room'],f"已补墙 {row['name']} · 飙升 {trend['score']:,.0f}"
            return row['room'],f"已补墙 {row['name']} · 暂无可信飙升，按人气补位"

        return row['room'],f"已补墙 {row['name']} · 人气 {row.get('viewers') or '未知'}"
    except (AttributeError,RuntimeError,ValueError,TypeError):return None,'宿主未完成放置'
