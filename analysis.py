"""Illustrative NYC bus scenario on actual MTA GTFS routes and schedules.

Run `uv venv && uv pip install --python .venv/bin/python -r requirements.txt`
then `.venv/bin/python analysis.py`. Raw downloads are cached in .cache/.
"""
import csv
import gzip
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
OD_LIMIT = 20  # most common distinct destination NTAs per residential NTA
WALK_MPS = 4.5 / 3.6
CONSTRUCTION_BUDGET = 1_000_000_000  # hypothetical one-time citywide outlay, not a plan
CONSTRUCTION_YEARS = 20  # straight-line allocation; no interest or maintenance
INCOME_BINS = [
    ('hhiu10',0,10000),('hhi10t14',10000,15000),
    ('hhi15t24',15000,25000),('hhi25t34',25000,35000),
    ('hhi35t49',35000,50000),('hhi50t74',50000,75000),
    ('hhi75t99',75000,100000),('hi100t149',100000,150000),
    ('hi150t199',150000,200000),('hhi200pl',200000,None),
]
# Census LODES 2023 primary jobs gives residence-to-workplace block flows.
# We aggregate to NTAs, *not* to individual income deciles or transit mode.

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
    result={k:(vars.get(v) or {}).get('sum') for k,v in
            [('income','mdhhinc'),('households','hh2'),
              ('transit_workers','cw_pbtrns'),('all_workers','wrkr16pl')]}
    result['income_counts']=[(vars.get(v) or {}).get('sum') for v,_,_ in INCOME_BINS]
    return result

def profiles(ntas):
    with ThreadPoolExecutor(max_workers=5) as pool:
        jobs={pool.submit(profile,n):n for n in ntas}
        for job in as_completed(jobs):
            n=jobs[job]
            try: n.update(job.result())
            except (requests.RequestException,ValueError,KeyError) as exc:
                print('Missing ACS',n['id'],exc,flush=True)
                n.update(income=None,households=None,transit_workers=None,
                         all_workers=None,income_counts=None)

def cms_income_rates():
    """NYC DOT 2024 CMS transit workers per household by broad income band.

    Person work_mode 102=bus/shuttle/vanpool, 105=subway/train/rail. Join on
    hh_id; citywide survey weights apply to numerator and denominator. The
    ≥$200k CMS categories are pooled because ACS NTA data have only one bin.
    """
    path=CACHE/'cms-income-rates-2024.json'
    if path.exists(): return json.loads(path.read_bytes())
    base='https://data.cityofnewyork.us/resource/'
    def get(dataset,fields):
        r=requests.get(base+dataset+'.json',
                       params={'$select':fields,'$limit':20000},timeout=90)
        r.raise_for_status();return r.json()
    households=get('5mb3-padx','hh_id,income_broad,hh_weight_citywide')
    people=get('i2im-iqtt','hh_id,work_mode,person_weight_citywide')
    income={h['hh_id']:h.get('income_broad') for h in households}
    den=defaultdict(float);num=defaultdict(float)
    for h in households:
        g=h.get('income_broad')
        if g in map(str,range(1,9)):
            den[g]+=float(h['hh_weight_citywide'])
    for p in people:
        g=income.get(p['hh_id'])
        if g in den and p.get('work_mode') in ('102','105'):
            num[g]+=float(p['person_weight_citywide'])
    broad=[num[str(i)]/den[str(i)] for i in range(1,6)]
    high=sum(num[str(i)] for i in range(6,9))/sum(den[str(i)] for i in range(6,9))
    rates=[broad[i] for i in (0,0,0,1,1,2,3,4,4)]+[high]
    path.write_text(json.dumps(rates))
    return rates

def local_income_deciles(counts, households, transit_workers, rates, fare, minutes,
                         construction_household=0):
    """Split ACS income-bin households into ten equal local rank groups.

    Uniform dollar distribution *within* each published income bin; dollar
    thresholds above $200k cannot be resolved. CMS income-mode rates are
    calibrated so local groups sum to the NTA's ACS transit-worker total.
    OD paths and per-rider benefits stay common to all income groups.
    """
    if not counts or any(c is None or c<0 for c in counts) or not households:
        return []
    total=sum(counts)
    if not total: return []
    def boundary(q):
        if q==1: return None
        target=q*total;seen=0
        for count,(_,lo,hi) in zip(counts,INCOME_BINS):
            if count and target<=seen+count+1e-9:
                if target<=seen+1e-9: return lo
                return None if hi is None else lo+(hi-lo)*(target-seen)/count
            seen+=count
        return None
    groups=[]
    for d in range(10):
        start,end=d*total/10,(d+1)*total/10
        seen=0;score=0
        for count,rate in zip(counts,rates):
            overlap=max(0,min(seen+count,end)-max(seen,start))
            score+=overlap*rate;seen+=count
        groups.append({'decile':d+1,'income_low':boundary(d/10),
                       'income_high':boundary((d+1)/10),
                       'raw_rate':score/(total/10)})
    normalizer=sum(g['raw_rate'] for g in groups)*households/10
    factor=(transit_workers or 0)/normalizer if normalizer else 0
    for g in groups:
        rate=g.pop('raw_rate')*factor
        cash=round(fare*2*COMMUTE_DAYS*rate,2) if fare is not None else None
        combined=(round((fare+minutes/60*VOT)*2*COMMUTE_DAYS*rate,2)
                  if fare is not None and minutes is not None else None)
        g.update(households=round(households/10,2),
                  transit_workers=round(rate*households/10,2),
                  workers_per_household=round(rate,4),
                  cash_household=cash,
                  time_household=round(minutes*2*COMMUTE_DAYS/60*rate,2) if minutes is not None else None,
                  combined_household=combined,
                  # Illustrative self-funding: each local decile replaces only
                  # its own lost fare revenue, evenly across its households.
                  # This is NOT an enacted tax or a full program budget.
                  tax_burden_household=cash,
                  construction_household=round(construction_household,2),
                  after_tax_household=round(combined-cash-construction_household,2)
                     if combined is not None else None)
    return groups

def workplace_flows():
    """Aggregate Census LODES primary-job OD block pairs to residential NTAs.

    Only within-NY jobs whose home and work tracts map to NYC residential NTAs
    are usable. Intra-NTA trips are omitted: a single NTA point cannot represent
    a local journey. Both exclusions are reported as coverage, not hidden.
    """
    derived=CACHE/'lodes-nta-2023.json'
    if derived.exists():
        return json.loads(derived.read_bytes())
    r=requests.get('https://data.cityofnewyork.us/resource/hm78-6dwm.json',
                   params={'$select':'geoid,ntacode,ntatype','$limit':5000},timeout=90)
    r.raise_for_status()
    tract={x['geoid']:x['ntacode'] for x in r.json() if x['ntatype']=='0'}
    path=CACHE/'lodes-ny-od-2023.csv.gz'
    if not path.exists():
        download('https://lehd.ces.census.gov/data/lodes/LODES8/ny/od/'
                 'ny_od_main_JT01_2023.csv.gz',path)
    flows=defaultdict(int); totals=defaultdict(int); skipped=defaultdict(int)
    with gzip.open(path,'rt',newline='') as stream:
        for row in csv.DictReader(stream):
            home=tract.get(row['h_geocode'][:11])
            if not home: continue
            jobs=int(row['S000']); totals[home]+=jobs
            work=tract.get(row['w_geocode'][:11])
            if work and work!=home: flows[home,work]+=jobs
            else: skipped[home]+=jobs
    by_origin=defaultdict(list)
    for (home,work),jobs in flows.items():
        by_origin[home].append([work,jobs])
    result={home:{'pairs':sorted(by_origin[home],key=lambda x:-x[1]),
                  'total_jobs':totals[home],
                  'cross_nta_jobs':sum(x[1] for x in by_origin[home]),
                  'excluded_jobs':skipped[home]} for home in totals}
    derived.write_text(json.dumps(result,separators=(',',':')))
    return result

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

def export_browser_network(network_data):
    """Ship the exact stop-link graph used by the Python OD router for pin trips."""
    stops,graph,walks,_,ids=network_data
    stop_index={sid:i for i,sid in enumerate(ids)}
    route_ids=sorted({rid for edges in graph.values() for _,rid,*_ in edges})
    route_index={rid:i for i,rid in enumerate(route_ids)}
    data={
        'stops':[[round(stops[s][0],6),round(stops[s][1],6)] for s in ids],
        'routes':route_ids,
        'edges':[[[stop_index[dest],route_index[rid],round(before,3),round(after,3),round(wait,3)]
                  for dest,rid,before,after,wait in graph[sid]] for sid in ids],
        'walks':[[[stop_index[dest],round(seconds,3)] for dest,seconds in walks[sid]]
                  for sid in ids],
    }
    (DOCS/'network.json').write_text(json.dumps(data,separators=(',',':')))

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

def assign_deciles(ntas):
    """Equal-count *neighborhood* bins, not household-income quantiles."""
    ranked=sorted((n for n in ntas if n.get('income') and n.get('households')),
                  key=lambda n:(n['income'],n['id']))
    for i,n in enumerate(ranked): n['decile']=min(10,i*10//len(ranked)+1)

def job_weighted(pairs,fn):
    total=sum(jobs for _,_,jobs in pairs)
    return sum(fn(a,b)*jobs for a,b,jobs in pairs)/total if total else None

def main():
    ntas=neighborhoods(); print(len(ntas),'residential NTAs',flush=True)
    profiles(ntas)
    households_total=sum(n.get('households') or 0 for n in ntas)
    construction_household=CONSTRUCTION_BUDGET/CONSTRUCTION_YEARS/households_total
    rates=cms_income_rates()
    print('CMS income-band transit rates:',[round(x,3) for x in rates],flush=True)
    flows=workplace_flows(); centers={n['id']:n['point'] for n in ntas}
    assign_deciles(ntas)
    network_data=network(); output=[]
    export_browser_network(network_data)
    for i,n in enumerate(ntas,1):
        pairs=[]; routed_pairs=[]
        od=flows.get(n['id'],{'pairs':[],'cross_nta_jobs':0,'total_jobs':0})
        for target,jobs in od['pairs'][:OD_LIMIT]:
            if target not in centers: continue
            a=route(n['point'],centers[target],network_data,False)
            b=route(n['point'],centers[target],network_data,True)
            if a and b:
                pairs.append((a,b,jobs)); routed_pairs.append([target,jobs])
        if i%10==0: print(i,'/',len(ntas),'routed',flush=True)
        def mean(fn): return job_weighted(pairs,fn)
        minutes=mean(lambda a,b:a['minutes']-b['minutes'])
        fare=mean(lambda a,b:a['fare']-b['fare'])
        hh=n.get('households') or 0; workers=n.get('transit_workers') or 0
        annual=2*COMMUTE_DAYS
        out={k:n.get(k) for k in ('id','name','borough','income','households',
              'transit_workers','all_workers','decile','geometry')}
        out.update(destinations=len(pairs),
            od_pairs=routed_pairs,
            od_jobs=od['total_jobs'],
            od_eligible_jobs=od['cross_nta_jobs'],
            od_sample_jobs=sum(jobs for a,b,jobs in pairs),
            od_coverage=round(sum(jobs for a,b,jobs in pairs)/od['total_jobs'],3)
                if od['total_jobs'] else None,
            before_minutes=round(mean(lambda a,b:a['minutes']),2) if pairs else None,
            after_minutes=round(mean(lambda a,b:b['minutes']),2) if pairs else None,
            before_fare=round(mean(lambda a,b:a['fare']),2) if pairs else None,
            after_fare=round(mean(lambda a,b:b['fare']),2) if pairs else None,
            fare_saving_trip=round(fare,2) if fare is not None else None,
            minutes_saved_trip=round(minutes,2) if minutes is not None else None,
            expense_person=round(fare*annual) if fare is not None else None,
             expense_household=round(fare*annual*workers/hh) if fare is not None and hh else None,
             time_person=round(minutes*annual/60,1) if minutes is not None else None,
             combined_person=round((fare+minutes/60*VOT)*annual) if minutes is not None else None)
        out['income_deciles']=local_income_deciles(n.get('income_counts'),hh,workers,
                                                     rates,fare,minutes,construction_household)
        output.append(out)
    (DOCS/'data.json').write_text(json.dumps({'metadata':{'date':DATE,'nta_count':len(ntas),
        'speed_multiplier':BUS_SPEED_UP,'max_lane_mph':MAX_LANE_MPH,
        'moving_share':MOVING_SHARE,'fare':FARE,'vot':VOT,'days':COMMUTE_DAYS,
        'od_source':f'Census LODES8 2023 NY primary jobs; top {OD_LIMIT} NYC cross-NTA workplaces',
         'income_deciles':'ACS 2020-2024 NTA household-income bins + NYC DOT 2024 CMS income/commute-rate calibration',
         'construction_budget':CONSTRUCTION_BUDGET,'construction_years':CONSTRUCTION_YEARS,
         'households_total':households_total,'construction_household':round(construction_household,2)},
        'neighborhoods':output},separators=(',',':')))
    print('Wrote docs/data.json;',sum(bool(n['destinations']) for n in output),'with paths',flush=True)

if __name__=='__main__': main()
