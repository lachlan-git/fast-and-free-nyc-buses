// Worker-side port of analysis.py route(): the same stop links, walking links,
// boarding wait and generalized-cost fare rules. Input coordinates are [lon,lat].
const FARE_SECONDS = 3 / 20 * 3600;
const WALK_MPS = 4.5 / 3.6;
const xy = p => [p[0] * 84300, p[1] * 111000];

class Heap {
  constructor() { this.a = []; }
  push(x) {
    const a=this.a;let i=a.length;a.push(x);
    while(i){let p=(i-1)>>1;if(a[p][0]<=x[0])break;a[i]=a[p];i=p}a[i]=x;
  }
  pop() {
    const a=this.a,top=a[0],last=a.pop();
    if(a.length){let i=0;while(2*i+1<a.length){let c=2*i+1;if(c+1<a.length&&a[c+1][0]<a[c][0])c++;if(a[c][0]>=last[0])break;a[i]=a[c];i=c}a[i]=last}return top;
  }
  get length(){return this.a.length}
}

function access(point,stops){
  const p=xy(point),near=new Map();
  for(let i=0;i<stops.length;i++){
    const dx=(stops[i][0]*84300-p[0]),dy=(stops[i][1]*111000-p[1]);
    const meters=Math.hypot(dx,dy);
    if(meters<=650)near.set(i,meters/WALK_MPS);
  }
  return near;
}

function route(origin,target,net,faster){
  const sources=access(origin,net.stops),exits=access(target,net.stops);
  if(!sources.size||!exits.size)return null;
  // State = (stop, currently boarded route, used subway, used bus).
  const key=(sid,aboard,sub,bus)=>`${sid}|${aboard}|${sub?1:0}|${bus?1:0}`;
  const best=new Map(),previous=new Map(),q=new Heap();let goal=null;
  for(const [sid,walk] of sources){const k=key(sid,-1,false,false);best.set(k,walk);q.push([walk,walk,sid,-1,false,false,k])}
  while(q.length){
    const [cost,elapsed,sid,aboard,sub,bus,k]=q.pop();
    if(goal&&cost>=goal.cost)break;
    if(cost>best.get(k)+.001)continue;
    const exit=exits.get(sid);
    if(exit!==undefined&&(sub||bus)&&(!goal||cost+exit<goal.cost)){
      goal={cost:cost+exit,minutes:(elapsed+exit)/60,fare:sub||!faster?3:0,key:k};
    }
    for(const [dest,rid,baseline,after,wait] of net.edges[sid]){
      const isSub=net.routes[rid].startsWith('subway:');
      const extra=(!faster&&!sub&&!bus)||(faster&&isSub&&!sub)?FARE_SECONDS:0;
      const dt=(faster?after:baseline)+(aboard===rid?0:wait);
      const ns=sub||isSub,nb=bus||!isSub,nk=key(dest,rid,ns,nb),nc=cost+dt+extra;
      if(nc<(best.get(nk)??Infinity)){
        best.set(nk,nc);previous.set(nk,[k,sid,dest,rid]);
        q.push([nc,elapsed+dt,dest,rid,ns,nb,nk]);
      }
    }
    for(const [dest,walk] of net.walks[sid]){
      const nk=key(dest,-1,sub,bus),nc=cost+walk;
      if(nc<(best.get(nk)??Infinity)){
        best.set(nk,nc);previous.set(nk,[k,sid,dest,-1]);
        q.push([nc,elapsed+walk,dest,-1,sub,bus,nk]);
      }
    }
  }
  if(!goal)return null;
  const segments=[];let k=goal.key;
  while(previous.has(k)){const [prior,from,to,rid]=previous.get(k);segments.push([from,to,rid]);k=prior}
  segments.reverse();
  const lines=[];let current=null;
  for(const [from,to,rid] of segments){
    const mode=rid<0?'walk':net.routes[rid].startsWith('subway:')?'subway':'bus';
    if(!current||current.mode!==mode){current={mode,points:[[net.stops[from][1],net.stops[from][0]]]};lines.push(current)}
    current.points.push([net.stops[to][1],net.stops[to][0]]);
  }
  return {minutes:goal.minutes,fare:goal.fare,links:segments.filter(x=>x[2]>=0).length,lines};
}

self.BusRouter={route,access};
let network;
self.onmessage=async e=>{
  const {id,origin,target}=e.data;
  try{
    if(!network){const response=await fetch('network.json?v=1');if(!response.ok)throw Error('Stop network unavailable');network=await response.json()}
    self.postMessage({id,before:route(origin,target,network,false),after:route(origin,target,network,true)});
  }catch(error){self.postMessage({id,error:error.message})}
};
