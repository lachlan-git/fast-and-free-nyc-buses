const fmtMoney = v => v == null ? 'No estimate' : '$' + Math.round(v).toLocaleString();
const fmtFare = v => v == null ? '—' : '$' + v.toFixed(2);
const fmtMinutes = v => v == null ? 'No estimate' : (v < 0 ? '−' : '+') + Math.abs(v).toFixed(1) + ' min';
const fmtHours = v => v == null ? 'No estimate' : (v < 0 ? '−' : '+') + Math.abs(v).toFixed(1) + ' h';
const fmtNet = v => v == null ? 'No estimate' : (v < 0 ? '−' : '') + '$' + Math.round(Math.abs(v)).toLocaleString();
const fmtRange = d => d.income_low == null ? '$200k+ (unresolved)' : d.income_high == null ? fmtMoney(d.income_low)+'+' : fmtMoney(d.income_low)+' – '+fmtMoney(d.income_high);
const colors = ['#e1efdc','#b8daa9','#83bd88','#4b9168','#216546','#0f442f'];
const metrics = {
 expense_household: {label:'Estimated cash saving / household / year',unit:'money'},
 minutes_saved_trip: {label:'Minutes saved / one-way trip',unit:'minutes'},
 combined_person: {label:'Cash + time value / transit commuter / year',unit:'money'}
};
const map = L.map('map',{scrollWheelZoom:false,zoomControl:false}).setView([40.73,-73.93],10);
L.control.zoom({position:'topleft'}).addTo(map);
L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png',{attribution:'&copy; OpenStreetMap contributors',maxZoom:18}).addTo(map);
let ntas=[],layer,metric='expense_household',borough='all',decile='all',selected=null,limits=[];
const value = n => n[metric];
const display = (v,m=metric) => m==='minutes_saved_trip' ? fmtMinutes(v) : fmtMoney(v);
const matches = n => (borough==='all'||n.borough===borough) && (decile==='all'||n.decile===Number(decile));
function scale(v){if(v==null)return '#d9deda';let i=limits.findIndex(x=>v<=x);return colors[i<0?colors.length-1:i]}
function setLimits(){let vals=ntas.filter(n=>matches(n)&&value(n)!=null).map(value).sort((a,b)=>a-b);limits=colors.slice(0,-1).map((_,i)=>vals[Math.min(vals.length-1,Math.floor((i+1)*vals.length/colors.length))]??0)}
function detail(n){
 selected=n.id;
 const names=Object.fromEntries(ntas.map(x=>[x.id,x.name]));
 const top=(n.od_pairs||[]).slice(0,3).map(([id,jobs])=>
   `<li>${names[id]??id} <b>${Math.round(100*jobs/n.od_sample_jobs)}%</b></li>`).join('');
 document.getElementById('detail-body').innerHTML=`<h3>${n.name}</h3><p class="subline">${n.borough} · ${n.id} · Neighborhood median-income rank ${n.decile??'n/a'} / 10</p>
  <div class="comparison"><span>BEFORE → SCENARIO / ONE WAY</span><div>Fare <b>${fmtFare(n.before_fare)} → ${fmtFare(n.after_fare)}</b></div><div>Trip <b>${n.before_minutes?.toFixed(1)??'—'} → ${n.after_minutes?.toFixed(1)??'—'} min</b></div><div>Transit worker cash / year <b>${fmtMoney(n.expense_person)}</b></div></div>
 <div class="bigstat"><label>Household fare saving / year</label><strong>${fmtMoney(n.expense_household)}</strong><small>Transit-worker proxy per household; cash, not time</small></div>
 <div class="bigstat"><label>Time saved / one-way trip</label><strong>${fmtMinutes(n.minutes_saved_trip)}</strong><small>${n.destinations} workplace NTAs routed; LODES job-weighted</small></div>
 <div class="bigstat"><label>Combined / transit worker / year</label><strong>${fmtMoney(n.combined_person)}</strong><small>Fare + ${n.time_person == null ? 'unknown' : n.time_person.toFixed(1)} hours valued at $20/hour</small></div>
 <div class="od-summary"><strong>Where the sampled jobs go</strong><ul>${top}</ul><small>${Math.round(100*(n.od_coverage??0))}% of within-NY-state primary jobs represented by routed pairs. Percentages above are of routed jobs; LODES does not identify transit riders.</small></div>
   <p class="source-line">Median household income: ${fmtMoney(n.income)} · Estimated transit commuters: ${(n.transit_workers??0).toLocaleString()} · Fare saving / trip: ${fmtFare(n.fare_saving_trip)}. Figures are modeled, not observed.</p><a class="detail-table-link" href="#deciles">See ${n.name}'s ten local household deciles ↓</a>`;
 document.getElementById('detail-count').textContent=n.id;layer.setStyle(style);
}
function style(feature){let n=feature.properties;let focused=n.id===selected;return {fillColor:scale(value(n)),weight:focused?3:0.8,color:focused?'#173e2a':'#718c7e',fillOpacity:matches(n)?.83:.12}}
function legend(){let low=limits[0]??0,hi=limits.at(-1)??0;document.getElementById('legend').innerHTML=`<div>${metrics[metric].label}</div><div class="swatches">${colors.map(c=>`<span style="background:${c}"></span>`).join('')}</div><div class="legend-ends"><span>${display(low)}</span><span>${display(hi)}+</span></div>`}
function weighted(rows,key,weight){let valid=rows.filter(n=>n[key]!=null&&n[weight]>0),den=valid.reduce((s,n)=>s+n[weight],0);return den?valid.reduce((s,n)=>s+n[key]*n[weight],0)/den:null}
function showAverage(){
 const rows=ntas.filter(n=>matches(n)&&n.destinations);
 const all=borough==='all'&&decile==='all';
 const heading=all?'Citywide average':'Filtered average';
 const label=[borough==='all'?'All boroughs':borough,decile==='all'?'all neighborhood ranks':'median-income rank '+decile].join(' · ');
 const average=(key,weight='transit_workers')=>weighted(rows,key,weight);
 const jobs=rows.reduce((sum,n)=>sum+n.od_jobs,0),sample=rows.reduce((sum,n)=>sum+n.od_sample_jobs,0);
 document.getElementById('detail-count').textContent=all?'NYC / ALL':'FILTERED';
 document.getElementById('detail-body').innerHTML=rows.length?`<h3>${heading}</h3><p class="subline">${label} · ${rows.length} neighborhoods</p>
 <div class="comparison"><span>BEFORE → SCENARIO / ONE WAY</span><div>Average fare <b>${fmtFare(average('before_fare'))} → ${fmtFare(average('after_fare'))}</b></div><div>Average trip <b>${average('before_minutes')?.toFixed(1)??'—'} → ${average('after_minutes')?.toFixed(1)??'—'} min</b></div></div>
 <div class="bigstat"><label>Average household fare saving / year</label><strong>${fmtMoney(average('expense_household','households'))}</strong><small>Weighted by households</small></div>
 <div class="bigstat"><label>Average time saved / one-way trip</label><strong>${fmtMinutes(average('minutes_saved_trip'))}</strong><small>Weighted by estimated transit commuters</small></div>
 <div class="bigstat"><label>Average combined / transit worker / year</label><strong>${fmtMoney(average('combined_person'))}</strong><small>Cash + time at $20/hour; transit-commuter weighted</small></div>
 <p class="source-line">${jobs?Math.round(sample/jobs*100):0}% of within-NY-state primary jobs represented by routed OD pairs. These are averages of modeled neighborhood results, not observed individual trips.</p>`
 :`<h3>${heading}</h3><p class="subline">${label}</p><p>No residential neighborhoods match these filters. Press Escape or tap Citywide average to reset.</p>`;
}
function table(){
 const visible=ntas.filter(matches);
 const picked=ntas.find(n=>n.id===selected);
 const group=picked&&matches(picked)?[picked]:visible;
 const measure={expense_household:['cash_household','Average cash saved / household / year',fmtMoney],
                minutes_saved_trip:['time_household','Average time saved / household / year',fmtHours],
                combined_person:['combined_household','Average cash + time / household / year',fmtMoney]}[metric];
 const allGroups=group.flatMap(n=>n.income_deciles||[]);
 const chosen=weighted(allGroups,measure[0],'households');
 const label=picked&&matches(picked)?picked.name+' · 10 local household deciles':
             `${borough==='all'?'All boroughs':borough} · ${decile==='all'?'all neighborhood ranks':'neighborhood rank '+decile} · ${group.length} neighborhoods`;
 document.getElementById('decile-summary').innerHTML=`<span>${label}</span><strong>${measure[1]}: ${measure[2](chosen)}</strong>`;
 document.querySelectorAll('th[data-column]').forEach(th=>th.classList.toggle('selected-metric',th.dataset.column===metric));
 document.getElementById('decile-rows').innerHTML=allGroups.length?Array.from({length:10},(_,i)=>{
   const local=allGroups.filter(d=>d.decile===i+1);
   const hh=local.reduce((sum,d)=>sum+d.households,0);
   const rate=hh?local.reduce((sum,d)=>sum+d.transit_workers,0)/hh:null;
   const cell=(key,content)=>`<td class="${metric===key?'selected-metric':''}">${content}</td>`;
   return `<tr><td>${String(i+1).padStart(2,'0')} <span style="font-weight:400;color:#798d7d">${i===0?'lowest':i===9?'highest':''}</span></td><td>${group.length===1?fmtRange(local[0]):'Varies by neighborhood'}</td><td>${Math.round(hh).toLocaleString()}</td><td>${rate?.toFixed(2)??'—'}</td>${cell('expense_household',fmtMoney(weighted(local,'cash_household','households')))}${cell('minutes_saved_trip',fmtHours(weighted(local,'time_household','households')))}${cell('combined_person',fmtNet(weighted(local,'combined_household','households')))}<td>${fmtMoney(weighted(local,'tax_burden_household','households'))}</td>${cell('combined_person',fmtNet(weighted(local,'after_tax_household','households')))}</tr>`;
 }).join(''):'<tr><td colspan="9">No local income estimates for these filters.</td></tr>';
}
function selectNeighborhood(n){
 borough=n.borough;decile=String(n.decile);selected=n.id;
 document.getElementById('borough').value=borough;
 document.getElementById('decile').value=decile;
 setLimits();legend();table();detail(n);
}
function render(){setLimits();if(layer)map.removeLayer(layer);let features=ntas.map(n=>({type:'Feature',geometry:n.geometry,properties:n}));layer=L.geoJSON({type:'FeatureCollection',features},{style,onEachFeature(f,l){l.on({click(){selectNeighborhood(f.properties)},mouseover(){l.setStyle({weight:2,color:'#153e2a'})},mouseout(){layer.resetStyle(l)}});l.bindTooltip(f.properties.name,{sticky:true})}}).addTo(map);legend();table();if(!selected)showAverage();if(borough!=='all'){let subset=L.featureGroup(layer.getLayers().filter(l=>l.feature.properties.borough===borough));if(subset.getLayers().length)map.fitBounds(subset.getBounds(),{padding:[16,16]})}else map.setView([40.72,-73.94],10)}
function resetOverview(scroll=false){
 borough='all';decile='all';selected=null;
 document.getElementById('borough').value='all';document.getElementById('decile').value='all';
 render();
 if(scroll)document.getElementById('detail').scrollIntoView({behavior:'smooth',block:'center'});
}
document.querySelectorAll('.measure button').forEach(b=>b.addEventListener('click',()=>{document.querySelector('.measure .active').classList.remove('active');b.classList.add('active');metric=b.dataset.metric;render()}));
document.getElementById('borough').addEventListener('change',e=>{borough=e.target.value;selected=null;render()});
document.getElementById('decile').addEventListener('change',e=>{decile=e.target.value;selected=null;render()});
document.getElementById('overview-button').addEventListener('click',()=>resetOverview());
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&ntas.length){e.preventDefault();resetOverview(true)}});
fetch('data.json?v=3').then(r=>{if(!r.ok)throw Error('Data unavailable');return r.json()}).then(d=>{ntas=d.neighborhoods;render()}).catch(e=>{document.getElementById('detail-body').textContent='Could not load analysis data. '+e.message;document.getElementById('decile-rows').innerHTML='<tr><td colspan="9">Data unavailable.</td></tr>'});
