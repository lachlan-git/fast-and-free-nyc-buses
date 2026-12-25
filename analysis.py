"""Illustrative NYC bus scenario on actual MTA GTFS routes and schedules.

Run `uv venv && uv pip install --python .venv/bin/python -r requirements.txt`
then `.venv/bin/python analysis.py`. Raw downloads are cached in .cache/.
"""
import csv
import heapq
import io
import itertools
import json
import math
import statistics
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests
from scipy.spatial import cKDTree
from shapely.geometry import shape, mapping

CACHE = Path('.cache'); CACHE.mkdir(exist_ok=True)
DOCS = Path('docs'); DOCS.mkdir(exist_ok=True)
FEEDS = ('b', 'bx', 'm', 'q', 'si', 'busco', 'subway')
DATE = '20261216'  # ordinary Wednesday within every feed calendar
FARE = 3.0  # full-price local bus/subway; one payment per trip, free transfer
BUS_SPEED_UP = 1.30  # assumed target for moving portion of observed slow segments
MAX_LANE_MPH = 12.0  # illustrative bus-priority speed ceiling, not an agency target
MOVING_SHARE = .70  # remaining 30% of time (dwell/signals) does not improve
VOT = 20.0  # dollars/hour; used both for route choice and combined benefit
COMMUTE_DAYS = 220
WALK_MPS = 4.5 / 3.6
# Three illustrative destinations per borough, equally weighted. Not observed OD.
DESTINATIONS = {
 'Bronx': [(-73.895,40.817),(-73.987,40.755),(-73.906,40.862)],
 'Brooklyn': [(-73.989,40.693),(-73.987,40.755),(-73.989,40.713)],
 'Manhattan': [(-73.987,40.755),(-74.009,40.711),(-73.954,40.807)],
 'Queens': [(-73.803,40.703),(-73.987,40.755),(-73.870,40.750)],
 'Staten Island': [(-74.075,40.643),(-74.163,40.581),(-74.169,40.545)],
}

def download(url, path):
    if not path.exists():
        r = requests.get(url, timeout=120); r.raise_for_status(); path.write_bytes(r.content)
    return path.read_bytes()

def rows(z, name):
    return csv.DictReader(io.TextIOWrapper(z.open(name), encoding='utf-8-sig'))

def seconds(t):
    h,m,s = map(int,t.split(':')); return h*3600+m*60+s

def xy(p):
    return p[0]*84300,p[1]*111000  # local metric approximation

def neighborhoods():
    url = 'https://data.cityofnewyork.us/resource/9nt8-h7nd.geojson?$limit=500'
    features = json.loads(download(url,CACHE/'nta.geojson'))['features']
    out=[]
    for f in features:
        p=f['properties']
        if p['ntatype']!='0': continue  # nonresidential special-purpose NTAs
        geom=shape(f['geometry']); center=geom.representative_point()
        out.append(dict(id=p['nta2020'],name=p['ntaname'],borough=p['boroname'],
                        point=(center.x,center.y),
                        geometry=mapping(geom.simplify(.00022,preserve_topology=True))))
    return sorted(out,key=lambda x:x['id'])

def profile(n):
    path=CACHE/('pff-'+n['id']+'.json')
    data=json.loads(download('https://factfinder-api.herokuapp.com/survey/acs/ntas/'
                             +n['id']+'?compareTo=1',path))
    vars={x['variable']:x for x in data}
    return {k:(vars.get(v) or {}).get('sum') for k,v in
            [('income','mdhhinc'),('households','hh2'),
             ('transit_workers','cw_pbtrns'),('all_workers','wrkr16pl')]}

def profiles(ntas):
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs={pool.submit(profile,n):n for n in ntas}
        for job in as_completed(jobs):
            n=jobs[job]
            try: n.update(job.result())
            except (requests.RequestException,ValueError,KeyError) as exc:
                print('Missing ACS',n['id'],exc,flush=True)
                n.update(income=None,households=None,transit_workers=None,all_workers=None)

def active_services(z):
    services={r['service_id'] for r in rows(z,'calendar.txt')
              if r['start_date']<=DATE<=r['end_date'] and r['wednesday']=='1'}
    for r in rows(z,'calendar_dates.txt'):
        if r['date']==DATE:
            (services.add if r['exception_type']=='1' else services.discard)(r['service_id'])
    return services

def speed_observations():
    """November 2026 weekday 7-9am observed MTA timepoint-pair averages.

    The published dataset has ~11m rows. Aggregate server-side to ~3,500
    directed route/timepoint pairs. This is traffic performance, not a lane map.
    """
    path=CACHE/'speeds.json'
    if not path.exists():
        params={'$select':'route_id,direction,timepoint_stop_id,next_timepoint_stop_id,'
                'avg(average_road_speed) as mph,avg(average_travel_time) as minutes,count(*) as n',
                '$where':"year=2026 AND month=11 AND day_of_week IN "
                         "('Monday','Tuesday','Wednesday','Thursday','Friday') "
                         'AND hour_of_day BETWEEN 7 AND 9',
                '$group':'route_id,direction,timepoint_stop_id,next_timepoint_stop_id',
                '$limit':50000}
        r=requests.get('https://data.ny.gov/resource/kufs-yh3x.json',params=params,timeout=120)
        r.raise_for_status();path.write_bytes(r.content)
    return {(x['route_id'].upper(),x['timepoint_stop_id'],x['next_timepoint_stop_id']):
            (float(x['minutes'])*60,float(x['mph']))
            for x in json.loads(path.read_bytes()) if float(x['mph'])>0}

def lane_time(observed_seconds, mph):
    """Model an observed timepoint pair after hypothetical bus priority.

    Do not slow already-fast segments; preserve assumed dwell/signal time.
    """
    target=max(mph,min(MAX_LANE_MPH,mph*BUS_SPEED_UP))
    return observed_seconds*((1-MOVING_SHARE)+MOVING_SHARE*mph/target)

def network():
    stops,segments,departures={},defaultdict(list),defaultdict(int)
    observed=speed_observations(); paths={}
    for feed in FEEDS:
        raw=download('https://rrgtfsfeeds.s3.amazonaws.com/gtfs_'+feed+'.zip',
                     CACHE/('gtfs_'+feed+'.zip'))
        print('Reading',feed,flush=True)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            active=active_services(z); subway=feed=='subway'
            route_names={r['route_id']:r['route_short_name'].upper() for r in rows(z,'routes.txt')}
            eligible={rid for rid,name in route_names.items()
                      if subway or not name.startswith(('BM','QM','SIM','X'))}
            trips={r['trip_id']:feed+':'+r['route_id'] for r in rows(z,'trips.txt')
                   if r['service_id'] in active and r['route_id'] in eligible}
            for r in rows(z,'stops.txt'):
                if r['stop_lat'] and r['stop_lon']:
                    stops[feed+':'+r['stop_id']]=(float(r['stop_lon']),float(r['stop_lat']))
            prev=None; last_timepoint=None; between=[]
            # MTA stop_times are grouped by trip and ordered by stop sequence.
            for r in rows(z,'stop_times.txt'):
                trip=r['trip_id']; route=trips.get(trip)
                if not route: continue
                if not prev or prev[0]!=trip:
                    last_timepoint=None;between=[]
                sid=feed+':'+r['stop_id']
                arrive,depart=seconds(r['arrival_time']),seconds(r['departure_time'])
                if 7*3600<=depart<10*3600: departures[sid,route]+=1
                if prev and prev[0]==trip:
                    _,last,last_depart=prev
                    if 7*3600<=last_depart<10*3600 and 0<arrive-last_depart<3600:
                        segments[last,route,sid].append(arrive-last_depart)
                        between.append((last,route,sid))
                if not subway and r.get('timepoint')=='1':
                    if last_timepoint and between:
                        name=route_names[route.split(':',1)[1]]
                        key=(name,last_timepoint,r['stop_id'])
                        if key in observed and key not in paths:
                            paths[key]=tuple(between)
                    last_timepoint=r['stop_id'];between=[]
                prev=(trip,sid,depart)
    # Align observed timepoint-to-timepoint times with the actual consecutive
    # GTFS stop edges. Allocate observed travel time in proportion to schedule
    # edge durations. No matching observation => use GTFS schedule unchanged.
    calibrated=defaultdict(list)
    for key,path in paths.items():
        if not all(edge in segments for edge in path): continue
        observed_seconds,mph=observed[key]
        scheduled=sum(statistics.median(segments[e]) for e in path)
        if not scheduled or not 2<=mph<=25: continue
        after_ratio=lane_time(observed_seconds,mph)/observed_seconds
        for edge in path:
            baseline=observed_seconds*statistics.median(segments[edge])/scheduled
            calibrated[edge].append((baseline,baseline*after_ratio))
    calibrated={edge:(statistics.mean(x[0] for x in values),
                      statistics.mean(x[1] for x in values))
                for edge,values in calibrated.items()}
    print(len(paths),'observed timepoint pairs matched;',len(calibrated),
          'stop edges calibrated of',len(segments),flush=True)
    graph=defaultdict(list)
    for (a,route,b),times in segments.items():
        count=departures[a,route]
        # Half-headway for random arrival in the three-hour sample, capped at 20m.
        wait=min(1200,max(120,5400/max(1,count)))
        baseline,after=calibrated.get((a,route,b),(statistics.median(times),statistics.median(times)))
        graph[a].append((b,route,baseline,after,wait))
    ids=list(stops); coords=[xy(stops[s]) for s in ids]; tree=cKDTree(coords)
    walks=defaultdict(list)
    for i,sid in enumerate(ids):
        nearby=sorted((math.dist(coords[i],coords[j]),j)
                      for j in tree.query_ball_point(coords[i],180) if j!=i)[:8]
        for meters,j in nearby:
            walks[sid].append((ids[j],max(20,meters/WALK_MPS)))
    print(len(stops),'stops,',len(segments),'segments',flush=True)
    return stops,graph,walks,tree,ids

def access(point,stops,tree,ids):
    nearby=tree.query_ball_point(xy(point),650)
    return {ids[i]:math.dist(xy(point),xy(stops[ids[i]]))/WALK_MPS for i in nearby}

def route(origin,target,network,faster):
    stops,graph,walks,tree,ids=network
    sources=access(origin,stops,tree,ids); exits=access(target,stops,tree,ids)
    if not sources or not exits: return None
    # State = stop, currently boarded route, has used subway, has used bus.
    # Dijkstra minimizes minutes + fare / VOT. Time and fare are kept separately.
    q=[]; best={}; fare_seconds=FARE/VOT*3600
    serial=itertools.count(); goal=None
    for sid,walk in sources.items():
        state=(sid,None,False,False);best[state]=(walk,walk)
        heapq.heappush(q,(walk,next(serial),walk,state))
    while q:
        cost,_,elapsed,state=heapq.heappop(q)
        if goal is not None and cost>=goal[0]: break
        if cost>best[state][0]+.001: continue
        sid,aboard,sub,bus=state
        if sid in exits and (sub or bus):
            travel=elapsed+exits[sid]
            candidate=cost+exits[sid]
            if goal is None or candidate<goal[0]:
                goal=(candidate,dict(minutes=travel/60,
                      fare=FARE if sub or not faster else 0,bus=bus,subway=sub))
        for dest,rid,baseline,after,wait in graph[sid]:
            is_sub=rid.startswith('subway:')
            extra=fare_seconds if ((not faster and not (sub or bus))
                                   or (faster and is_sub and not sub)) else 0
            dt=after if faster else baseline
            if aboard!=rid: dt+=wait
            ns=(dest,rid,sub or is_sub,bus or not is_sub)
            new=cost+dt+extra
            if new<best.get(ns,(math.inf,))[0]:
                best[ns]=(new,elapsed+dt);heapq.heappush(q,(new,next(serial),elapsed+dt,ns))
        for dest,walk in walks[sid]:
            ns=(dest,None,sub,bus);new=cost+walk
            if new<best.get(ns,(math.inf,))[0]:
                best[ns]=(new,elapsed+walk);heapq.heappush(q,(new,next(serial),elapsed+walk,ns))
    return goal[1] if goal else None

def main():
    ntas=neighborhoods(); print(len(ntas),'residential NTAs',flush=True)
    profiles(ntas)
    ranked=sorted((n for n in ntas if n.get('income') and n.get('households')),
                  key=lambda n:(n['income'],n['id']))
    for i,n in enumerate(ranked): n['decile']=min(10,i*10//len(ranked)+1)
    network_data=network(); output=[]
    for i,n in enumerate(ntas,1):
        pairs=[]
        for dest in DESTINATIONS[n['borough']]:
            a=route(n['point'],dest,network_data,False)
            b=route(n['point'],dest,network_data,True)
            if a and b: pairs.append((a,b))
        if i%10==0: print(i,'/',len(ntas),'routed',flush=True)
        minutes=statistics.mean(a['minutes']-b['minutes'] for a,b in pairs) if pairs else None
        fare=statistics.mean(a['fare']-b['fare'] for a,b in pairs) if pairs else None
        hh=n.get('households') or 0; workers=n.get('transit_workers') or 0
        annual=2*COMMUTE_DAYS
        out={k:n.get(k) for k in ('id','name','borough','income','households',
              'transit_workers','all_workers','decile','geometry')}
        out.update(destinations=len(pairs),
            before_minutes=round(statistics.mean(a['minutes'] for a,b in pairs),2) if pairs else None,
            after_minutes=round(statistics.mean(b['minutes'] for a,b in pairs),2) if pairs else None,
            before_fare=round(statistics.mean(a['fare'] for a,b in pairs),2) if pairs else None,
            after_fare=round(statistics.mean(b['fare'] for a,b in pairs),2) if pairs else None,
            fare_saving_trip=round(fare,2) if fare is not None else None,
            minutes_saved_trip=round(minutes,2) if minutes is not None else None,
            expense_person=round(fare*annual) if fare is not None else None,
            expense_household=round(fare*annual*workers/hh) if fare is not None and hh else None,
            time_person=round(minutes*annual/60,1) if minutes is not None else None,
            combined_person=round((fare+minutes/60*VOT)*annual) if minutes is not None else None)
        output.append(out)
    (DOCS/'data.json').write_text(json.dumps({'metadata':{'date':DATE,'nta_count':len(ntas),
        'speed_multiplier':BUS_SPEED_UP,'max_lane_mph':MAX_LANE_MPH,
        'moving_share':MOVING_SHARE,'fare':FARE,'vot':VOT,'days':COMMUTE_DAYS},
        'neighborhoods':output},separators=(',',':')))
    print('Wrote docs/data.json;',sum(bool(n['destinations']) for n in output),'with paths',flush=True)

if __name__=='__main__': main()
