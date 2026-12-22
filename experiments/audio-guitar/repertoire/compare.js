'use strict';
const $ = id => document.getElementById(id);
const tracks = [new Audio(), new Audio(), new Audio()];
const [song,guideA,guideB] = tracks;
const optionalGuides = {hybrid:new Audio(),second:new Audio(),revised:new Audio(),selective:new Audio()};
const allTracks = [...tracks,...Object.values(optionalGuides)];
const methods = {offline:'Sparse',hybrid:'Sparse + Carbon',second:'Second listen',revised:'Revised Carbon',selective:'Selective Carbon',astra:'Astra'};
let original, charts={}, variantKey='offline', referenceKey='astra';
let preferredVariant=new URLSearchParams(location.search).get('variant')==='selective'?'selective':'revised', preferredReference='astra';
const method = () => methods[variantKey];
const referenceMethod = () => methods[referenceKey];
const descriptions = {match:'Same triad',root:'Different root',quality:'Major / minor',
  other:'Power or suspended',rest:'Both rest','one-rest':'One rests',outside:'Outside arrangement'};
const isDifferent = e => ['root','quality','one-rest'].includes(e.kind);
const time = (s,detail=false) => {
  const n = Math.max(0,Math.floor(s*100+0.00001));
  return Math.floor(n/6000)+':'+String(Math.floor(n/100)%60).padStart(2,'0')+(detail?'.'+String(n%100).padStart(2,'0'):'');
};
const percent = x => x==null?'—':(x*100).toFixed(1)+'%';
const label = s => !s?'—':s==='N'?'Rest':s.replace('#','♯').replace('b','♭');
const pressed = (id,on) => $(id).setAttribute('aria-pressed',String(on));
const option = (node,text,value) => node.add(new Option(text,value));
let item, active=-1, focusIndex=-1, choice=1, loop=null, playing=false, generation=0;
let visibleRows=new Map(), differences=[], votes={}, pending=null, lastSync=0;
const storeKey='raga-sparse-astra-1';
try { votes=JSON.parse(localStorage.getItem(storeKey))||{}; } catch {}
function warning(message){
  $('error').textContent=message;
  $('error').hidden=!message;
}
function idFor(index){
  const e=item.intervals[index];
  const version=charts[variantKey]?[variantKey,charts[variantKey].chart_id]:[];
  if(referenceKey!=='astra')version.push('against-'+referenceKey,charts[referenceKey].chart_id);
  return [...version,item.id,item.audio_sha256.slice(0,10),e.start,e.end,item.sparse[e.a].chord,item.astra[e.b].chord].join('|');
}
function diagram(e){
  if(!e.chord||e.chord==='N') return '<span class="diagram"></span>';
  let svg='<svg aria-hidden="true" viewBox="0 0 108 116" stroke="currentColor" stroke-width="1.3">';
  for(let j=0;j<6;j++){
    const x=9+18*j,y=20+18*j;
    svg+='<path d="M'+x+' 20v90 M9 '+y+'h90"/>';
    const f=e.frets[j];
    if(f==='x') svg+='<path stroke-width="1.8" d="M'+(x-3)+' 6l6 6m-6 0l6 -6"/>';
    else svg+='<circle cx="'+x+'" cy="'+(f==='0'?9:11+18*Number(f))+'" r="'+(f==='0'?3.5:6)+'" fill="'+(f==='0'?'none':'currentColor')+'"/>';
  }
  return '<span class="diagram">'+svg+'<path d="M8 20h92" stroke-width="4"/></svg><small>'+e.frets+'</small></span>';
}
function card(id,events,index){
  const e=events[index],next=events[index+1],isA=id==='a',name=label(e.chord);
  const selected=(isA?1:2)===choice;
  const cue=selected&&$('mix').value!=='song'?'GUIDE ON':'';
  const shape=e.chord==='N'?'No chord':!e.chord?'No written part':'Shape · '+label(e.shape);
  const future=next?'Next <b>'+label(next.chord)+'</b> at '+time(next.start,true):'End of chart';
  $(id).innerHTML='<span class="top"><span class="letter">'+id.toUpperCase()+'</span>'+
    (isA?method():referenceMethod())+'<span class="badge">'+cue+'</span></span>'+
    '<span><strong class="chord '+(name.length>4?'wide':'')+'">'+name+'</strong>'+
    '<span class="shape">'+shape+'</span><span class="upnext">'+future+'</span></span>'+diagram(e);
  $(id).setAttribute('aria-label',(isA?'A · '+method():'B · '+referenceMethod())+', '+name+', '+shape+', '+e.frets.split('').join(' ')+'. Select guide.');
  pressed(id,selected);
}
function drawCards(){
  const e=item.intervals[active];
  if(!e)return;
  card('a',item.sparse,e.a); card('b',item.astra,e.b);
  $('verdict').textContent=descriptions[e.kind];
  $('verdict').className=isDifferent(e)?'diff':'';
}
function waveform(){
  let path='',diff='';
  item.peaks.forEach((v,i)=>{const d=Math.max(1,v*.34);path+='M'+(i*2+1)+' '+(36-d)+'v'+(2*d)});
  for(const e of item.intervals.filter(isDifferent)){
    diff+='<rect x="'+1200*e.start/item.duration+'" width="'+Math.max(.4,1200*(e.end-e.start)/item.duration)+'" y="75" height="7" fill="'+(e.kind==='one-rest'?'#b5a5cb':'#bd562d')+'"/>';
  }
  $('wave').querySelector('svg').innerHTML='<path stroke="#478274" stroke-width="1.42" d="'+path+'"/>'+diff;
}
function stats(){
  const s=item.stats;
  $('stats').innerHTML=[
    [percent(s.agreement),'Triad agreement · '+s.eligible.toFixed(1)+' s ('+percent(s.eligible/item.duration)+')'],
    [percent(s.timing),'Timing F1 · ±250 ms'],
    [s.sparse_changes+' / '+s.astra_changes,'Changes · A / B']
  ].map(([v,k])=>'<span class="metric"><b>'+v+'</b>'+k+'</span>').join('');
}
function renderTable(){
  visibleRows.clear();
  const body=$('rows');
  body.replaceChildren();
  item.intervals.forEach((e,i)=>{
    const mode=$('filter').value;
    const vote=votes[idFor(i)]?.vote;
    if(mode==='diff'&&!differences.includes(i)||mode==='harmony'&&!['root','quality'].includes(e.kind)||
       mode==='rest'&&e.kind!=='one-rest'||mode==='voted'&&!vote)return;
    const tr=body.insertRow(); tr.dataset.i=i;
    const button=document.createElement('button');button.textContent=time(e.start,true);
    button.title='Jump to '+time(e.start,true);tr.insertCell().append(button);
    for(const text of [label(item.sparse[e.a].chord),label(item.astra[e.b].chord),descriptions[e.kind],vote||'—']) tr.insertCell().textContent=text;
    if(isDifferent(e))tr.cells[3].className='diff';
    tr.onclick=()=>{setLoop(null);seek(e.start);setFocus(i)};
    visibleRows.set(i,tr);
  });
  $('empty').hidden=visibleRows.size>0;
  visibleRows.get(active)?.classList.add('current');
  visibleRows.get(focusIndex)?.classList.add('target');
}
function setFocus(i){
  visibleRows.get(focusIndex)?.classList.remove('target');
  focusIndex=i;
  const row=visibleRows.get(i),e=item.intervals[i];
  row?.classList.add('target');
  $('reviewTime').textContent=time(e.start,true)+' – '+time(e.end,true)+'  ·  '+label(item.sparse[e.a].chord)+' / '+label(item.astra[e.b].chord);
  for(const b of document.querySelectorAll('[data-vote]')) b.setAttribute('aria-pressed',String(votes[idFor(i)]?.vote===b.dataset.vote));
  $('export').textContent='Export votes ('+Object.keys(votes).length+')';
  $('export').disabled=!Object.keys(votes).length;
}
function centerRow(i){
  const row=visibleRows.get(i);
  if(!row||!$('follow').checked)return;
  const panel=row.closest('.scroll');
  const offset=row.getBoundingClientRect().top-panel.getBoundingClientRect().top;
  if(offset<42||offset+row.offsetHeight>panel.clientHeight)panel.scrollTop+=offset-panel.clientHeight*.45;
}
function syncView(t){
  $('seek').value=t;
  $('now').textContent=time(t);
  $('cursor').style.left=Math.min(100,t/item.duration*100)+'%';
  const section=item.sections.findIndex(s=>t>=s.start&&t<s.end);
  $('sections').value=String(section);
  let i=item.intervals.findIndex(e=>t<e.end);
  if(i<0)i=item.intervals.length-1;
  if(i===active)return;
  visibleRows.get(active)?.classList.remove('current');
  active=i;
  drawCards();
  visibleRows.get(i)?.classList.add('current');centerRow(i);
  if(loop?.type!=='phrase')setFocus(i);
}
function mix(){
  const mode=$('mix').value;
  song.volume=mode==='both' ? .65 : 1;
  song.muted=mode==='guide';
  const selected=choice===1?(optionalGuides[variantKey]||guideA):(optionalGuides[referenceKey]||guideB);
  for(const guide of tracks.slice(1))guide.muted=guide!==selected||mode==='song';
  drawCards();
}
function selectGuide(n){
  choice=n;
  if($('mix').value==='song')$('mix').value='both';
  mix();
}
function setLoop(value){
  loop=value;
  pressed('loop',value?.type==='section');pressed('repeat',value?.type==='phrase');
  $('region').textContent=value?'Loop  '+time(value.start,true)+' – '+time(value.end,true):'';
  if(!value&&active>=0)setFocus(active);
}
function seek(t){
  t=Math.max(0,Math.min(item.duration,t));
  pending=t;
  for(const a of tracks)if(a.readyState)a.currentTime=t;
  if(tracks.every(a=>a.readyState))pending=null;
  syncView(t);
}
function stop(){
  ++generation;
  playing=false;
  for(const a of tracks)a.pause();
  $('play').textContent='▶';$('play').setAttribute('aria-label','Play');
}
async function play(){
  if(playing)return;
  if(song.ended||song.currentTime>=item.duration-.005)seek(loop?.start||0);
  if(loop&&(song.currentTime<loop.start||song.currentTime>=loop.end))seek(loop.start);
  for(const a of tracks.slice(1))if(a.readyState && Math.abs(a.currentTime-song.currentTime)>.025)a.currentTime=pending??song.currentTime;
  playing=true;
  const token=++generation;
  $('play').textContent='Ⅱ';$('play').setAttribute('aria-label','Pause');
  try{await Promise.all(tracks.map(a=>a.play().catch(err=>{
    if(generation!==token||!tracks.includes(a))return;
    const key=Object.keys(optionalGuides).find(k=>optionalGuides[k]===a);
    if(key){dropOptional(key);return}
    throw err;
  })))}
  catch(err){if(generation===token){stop();warning('Playback could not start. Check that the recording and both guides are available locally. '+err.message)}}
}
function tick(stamp){
  if(playing&&pending===null){
    const t=song.currentTime;
    if(loop&&t>=loop.end){seek(loop.start)}
    else{
      syncView(t);
      if(stamp-lastSync>300&&!song.seeking){
        lastSync=stamp;
        for(const a of tracks.slice(1))if(a.readyState>=2&&!a.seeking&&Math.abs(a.currentTime-t)>.055)a.currentTime=t;
      }
    }
  }
  requestAnimationFrame(tick);
}
function phrase(i){
  const e=item.intervals[i];
  return {type:'phrase',index:i,start:Math.max(0,e.start-1.5),end:Math.min(item.duration,e.end+1.5)};
}
function jump(direction){
  const anchor=loop?.type==='phrase'?loop.index:active;
  const i=direction>0?(differences.find(j=>j>anchor)??differences[0]):(differences.findLast(j=>j<anchor)??differences.at(-1));
  if(i==null)return;
  const repeat=loop?.type==='phrase';
  setLoop(repeat?phrase(i):null);
  seek(repeat?loop.start:item.intervals[i].start);setFocus(i);centerRow(i);
}
function variant(t=null){
  for(const opt of $('variant').options)opt.disabled=opt.value!=='offline'&&!charts[opt.value];
  variantKey=[preferredVariant,'revised','second','hybrid','offline'].find(k=>k==='offline'||charts[k]);
  $('variant').value=variantKey;
  const chart=charts[variantKey];
  for(const opt of $('reference').options){
    const key=opt.value;
    if(key==='astra')continue;
    const comparison=chart?.['vs_'+key];
    opt.disabled=!Boolean(key!==variantKey&&charts[key]&&
      chart?.[key+'_chart_id']===charts[key].chart_id&&comparison?.intervals?.length&&comparison.stats);
  }
  referenceKey=Array.from($('reference').options).some(opt=>opt.value===preferredReference&&!opt.disabled)?preferredReference:'astra';
  $('reference').value=referenceKey;
  item=chart?{...original,sparse:chart.events,intervals:chart.intervals,stats:chart.stats}:original;
  if(referenceKey!=='astra'){
    item={...item,astra:charts[referenceKey].events,...chart['vs_'+referenceKey]};
  }
  $('voteA').textContent=$('leftHead').textContent='A · '+method();
  $('voteA').dataset.vote=method();
  $('voteB').textContent=$('rightHead').textContent='B · '+referenceMethod();
  $('voteB').dataset.vote=referenceMethod();
  $('coverage').textContent=chart?chart.coverage:'Offline model · 50-second blocks';
  $('paired').textContent=chart?.comparison||charts.revised?.comparison||charts.second?.comparison||charts.hybrid?.comparison||'';
  $('paired').hidden=!$('paired').textContent;
  document.title=item.title+' · '+method()+' vs '+referenceMethod()+' · Raga';
  active=focusIndex=-1;
  differences=item.intervals.flatMap((e,i)=>isDifferent(e)&&e.end-e.start>=.5?[i]:[]);
  $('previous').disabled=$('next').disabled=!differences.length;
  renderTable();stats();waveform();mix();
  if(t!==null){
    syncView(t);
    if(loop?.type==='phrase'){
      const mid=(loop.start+loop.end)/2;
      loop.index=Math.max(0,item.intervals.findIndex(e=>mid<e.end));
      setFocus(loop.index);
    }
    centerRow(active);
  }
}
function dropOptional(key){
  if(!charts[key])return;
  const guide=optionalGuides[key];
  const t=pending??song.currentTime;
  guide.pause();
  tracks.splice(tracks.indexOf(guide),1);
  delete charts[key];
  variant(t);
  if(pending!==null&&tracks.every(a=>a.readyState))seek(pending);
  warning(methods[key]+' audio is unavailable. Showing the remaining guides.');
}
function loadSong(){
  stop();warning('');
  const id=location.hash.slice(1);
  original=window.comparisons.find(x=>x.id===id)||window.comparisons[0];
  item=original;
  charts={};
  const mismatches=[];
  for(const [key,data] of Object.entries({hybrid:window.hybridCharts,second:window.secondCharts,revised:window.revisedCharts,selective:window.selectiveCharts})){
    const chart=data?.[item.id];
    if(!chart)continue;
    if(chart.source_sha256===item.audio_sha256&&chart.astra_sha256===item.chart_sha256)charts[key]=chart;
    else mismatches.push(methods[key]);
  }
  if(mismatches.length)warning(mismatches.join(' and ')+' use another recording or arrangement.');
  tracks.length=3;
  const available=Object.keys(charts);
  for(const key of available)tracks.push(optionalGuides[key]);
  active=focusIndex=-1;pending=0;visibleRows.clear();
  setLoop(null);
  $('songs').value=item.id;

  $('title').textContent=item.title;
  $('credit').textContent=[item.credit,item.key,item.meter,item.bpm+' BPM'].join('  ·  ');
  $('original').href='index.html#'+item.id;
  $('capo').textContent=(item.capo?'Capo '+item.capo:'No capo')+' · Shapes relative to '+(item.capo?'capo':'nut');
  $('end').textContent=time(item.duration);$('seek').max=item.duration;
  $('sections').replaceChildren();option($('sections'),'Full song',-1);
  item.sections.forEach((s,i)=>option($('sections'),time(s.start)+'  '+s.name,i));
  const base='artifacts/sparse-compare/'+item.id;
  ['artifacts/audio/'+item.id+'.wav',base+'-sparse.wav',base+'-astra.wav',...available.map(key=>base+'-'+key+'.wav')].forEach((src,i)=>{
    const a=tracks[i];
    a.preload='auto';a.src=src;a.load();
    a.playbackRate=Number($('speed').value);
  });
  $('filter').value='all';
  variant();
  // Start on an audible contrast. The entire recording remains seekable.
  const first=item.intervals.find(e=>['root','quality'].includes(e.kind)&&e.end-e.start>=.5);
  seek(first?first.start+.001:0);
  centerRow(active);
}
function init(){
  if(!window.comparisons?.length){
    warning('Local comparison data is missing. From experiments/audio-guitar run python -m examples.compare_sparse with the recordings and frozen Sparse model available.');return;
  }
  $('studio').hidden=false;
  for(const x of window.comparisons)option($('songs'),x.title,x.id);
  for(const a of allTracks){
    a.onloadedmetadata=()=>{
      a.playbackRate=Number($('speed').value);
      if(pending!==null&&tracks.every(t=>t.readyState))seek(pending);
    };
    a.onerror=()=>{
      if(!tracks.includes(a)||!a.error)return;
      const key=Object.keys(optionalGuides).find(k=>optionalGuides[k]===a);
      if(key){dropOptional(key);return}
      stop();warning('A local audio file could not be loaded. Check '+a.getAttribute('src'));
    };
  }
  song.onended=()=>{
    if(loop&&playing){stop();seek(loop.start);play()}
    else {stop();syncView(item.duration)}
  };
  $('restart').onclick=()=>{setLoop(null);seek(0)};
  $('play').onclick=()=>playing?stop():play();
  $('variant').onchange=()=>{
    preferredVariant=$('variant').value;
    choice=1;
    variant(pending??song.currentTime);
  };
  $('reference').onchange=()=>{
    preferredReference=$('reference').value;
    choice=2;
    variant(pending??song.currentTime);
  };
  $('songs').onchange=()=>{location.hash=$('songs').value};
  window.onhashchange=loadSong;
  $('a').onclick=()=>selectGuide(1);$('b').onclick=()=>selectGuide(2);
  $('mix').onchange=mix;
  $('speed').onchange=()=>tracks.forEach(a=>a.playbackRate=Number($('speed').value));
  $('seek').oninput=()=>{setLoop(null);seek(Number($('seek').value))};
  $('sections').onchange=()=>{
    const s=item.sections[Number($('sections').value)];
    setLoop(loop?.type==='section'&&s?{...s,type:'section'}:null);
    seek(s?.start??0);
  };
  $('loop').onclick=()=>{
    if(loop?.type==='section'){setLoop(null);return}
    const current=item.sections[Number($('sections').value)];
    const s=current||item.sections[0];
    setLoop({...s,type:'section'});if(!current)seek(s.start);
  };
  $('repeat').onclick=()=>{
    if(loop?.type==='phrase'){setLoop(null);return}
    setLoop(phrase(focusIndex));seek(loop.start);play();
  };
  $('next').onclick=()=>jump(1);
  $('previous').onclick=()=>jump(-1);
  $('filter').onchange=()=>{renderTable();centerRow(active)};
  $('follow').onchange=()=>centerRow(active);
  $('vote').onclick=event=>{
    const vote=event.target.dataset.vote;
    if(!vote)return;
    const key=idFor(focusIndex),e=item.intervals[focusIndex];
    if(votes[key]?.vote===vote)delete votes[key];
    else votes[key]={song:item.title,id:item.id,start:e.start,end:e.end,method:method(),...(charts[variantKey]?{[variantKey]:item.sparse[e.a].chord,chartId:charts[variantKey].chart_id}:{sparse:item.sparse[e.a].chord}),
      ...(referenceKey==='astra'?{astra:item.astra[e.b].chord}:{reference:referenceMethod(),referenceChartId:charts[referenceKey].chart_id,[referenceKey]:item.astra[e.b].chord}),
      vote,recording:item.audio_sha256,arrangement:item.chart_sha256,at:new Date().toISOString()};
    try{localStorage.setItem(storeKey,JSON.stringify(votes))}catch{warning('Storage unavailable. Export your votes before leaving this page.')}
    setFocus(focusIndex);renderTable();centerRow(focusIndex);
  };
  $('export').onclick=()=>{
    const a=document.createElement('a');
    a.href=URL.createObjectURL(new Blob([JSON.stringify(Object.values(votes),null,2)],{type:'application/json'}));
    a.download='raga-listening-votes.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  };
  $('about').onclick=$('explain').onclick=()=>$('help').showModal();
  document.addEventListener('keydown',e=>{
    if($('help').open||e.metaKey||e.ctrlKey||e.altKey||e.target.matches('select,input,textarea'))return;
    const key=e.key.toLowerCase();
    if(key==='a'||key==='b')selectGuide(key==='a'?1:2);
    else if(key==='arrowleft'||key==='arrowright')jump(key==='arrowright'?1:-1);
    else if(key===' '&&!e.target.matches('button'))$('play').click();
    else return;
    e.preventDefault();
  });
  loadSong();requestAnimationFrame(tick);
}
init();

