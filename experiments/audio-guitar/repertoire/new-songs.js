(async()=>{
  const $=id=>document.getElementById(id), dir='artifacts/new-songs/';
  async function asset(file,json=false){
    if(location.protocol!=='file:'){
      const r=await fetch(dir+file); if(!r.ok)throw Error('Asset unavailable');
      return json?r.json():r.arrayBuffer();
    }
    const script=document.createElement('script');script.src=dir+file+'.js';
    try{
      await new Promise((resolve,reject)=>{script.onload=resolve;script.onerror=reject;document.head.append(script);});
      if(json)return script.payload;
      const raw=atob(script.payload),bytes=new Uint8Array(raw.length);
      for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
      return bytes.buffer;
    }finally{script.remove();}
  }
  try{
    const library=await asset('library.json',true), ctx=new AudioContext();
    let song,part,buffers=[],nodes=[],gains=[],offset=0,started=0,rate=1,loop=null,generation=0;
    const clock=t=>Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
    const duration=()=>buffers[0]?.duration||0;
    function position(){let t=offset+(nodes.length?Math.max(0,ctx.currentTime-started)*rate:0);return loop!==null&&t>=loop+10?loop+(t-loop)%10:t;}
    function stop(){offset=position();for(const n of nodes){n.stop();n.disconnect();}for(const g of gains)g.disconnect();nodes=[];gains=[];$('play').textContent='Play';}
    function mix(){gains.forEach((g,i)=>g.gain.setTargetAtTime(i===0?($('solo').checked?0:Number($('songGain').value)/200):Number($('guitarGain').value)/200,ctx.currentTime,.01));}
    function play(){if(!buffers.length||nodes.length)return;if(offset>=duration())offset=0;ctx.resume();started=ctx.currentTime+.03;buffers.forEach(b=>{const n=ctx.createBufferSource(),g=ctx.createGain();n.buffer=b;n.playbackRate.value=rate;n.connect(g).connect(ctx.destination);if(loop!==null){n.loop=true;n.loopStart=loop;n.loopEnd=loop+10;}n.start(started,offset);nodes.push(n);gains.push(g);});mix();$('play').textContent='Pause';}
    function setLoop(value){loop=value;$('loop').setAttribute('aria-pressed',String(value!==null));$('loop').textContent=value===null?'Loop 10 seconds':'Loop '+clock(value)+'–'+clock(value+10);}
    function seek(t){const active=nodes.length;stop();setLoop(null);offset=Math.max(0,Math.min(t,duration()));if(active)play();}
    function notes(t){const active={};for(const [time,string,fret,length,velocity] of part?.events||[]){if(time>t)break;if(velocity>0)active[string]={fret,end:time+length};else delete active[string];}for(let s=1;s<=6;s++){const note=active[s],span=$('s'+s);span.hidden=!note||note.end<t;span.textContent=note?note.fret-(part.capo||0):'';}}
    async function load(){
      const gen=++generation;stop();buffers=[];offset=0;setLoop(null);
      song=library[Number($('song').value)];part=song.models[$('model').value];
      $('title').textContent=song.title;$('source').href=song.url;$('capo').textContent=part.capo!==undefined?(part.capo?'Capo '+part.capo:'No capo'):'Awaiting part';
      $('guide').textContent=part.guide||'No valid arrangement has been submitted yet.';
      for(const id of ['play','back','loop'])$(id).disabled=true;
      $('chart').hidden=$('guitar').hidden=part.status!=='complete';
      if(part.status!=='complete'){$('status').textContent=part.status==='failed'?'This arranger did not finish a playable part.':'Arrangement pending.';notes(0);return;}
      $('chart').href=dir+part.chart;$('chart').download=part.chart;$('guitar').href=dir+part.audio;$('guitar').download=part.audio;
      $('status').textContent='Loading synchronized audio…';
      try{const loaded=await Promise.all([song.source,part.audio].map(async name=>ctx.decodeAudioData(await asset(name))));if(gen!==generation)return;buffers=loaded;$('seek').max=duration();for(const id of ['play','back','loop'])$(id).disabled=false;$('status').textContent=part.title+' · Standard tuning · Slow playback lowers pitch along with tempo.';}catch{if(gen===generation)$('status').textContent='Could not load this arrangement’s local audio.';}
    }
    library.forEach((s,i)=>$('song').add(new Option(s.title,i)));
    for(const [key,model] of Object.entries(library[0].models))$('model').add(new Option(model.title,key));
    const available=Object.keys(library[0].models).find(key=>library[0].models[key].status==='complete');
    if(available)$('model').value=available;
    for(const [i,label] of ['e','B','G','D','A','E'].entries()){const row=document.createElement('div');row.className='string';const name=document.createElement('b');name.textContent=label;const wire=document.createElement('div');wire.className='wire';const fret=document.createElement('span');fret.id='s'+(i+1);fret.hidden=true;wire.append(fret);row.append(name,wire);$('strings').append(row);}
    $('song').onchange=$('model').onchange=load;
    $('play').onclick=()=>nodes.length?stop():play();$('back').onclick=()=>seek(position()-5);$('seek').oninput=()=>seek(Number($('seek').value));
    $('speed').onchange=()=>{const active=nodes.length;stop();rate=Number($('speed').value);if(active)play();};
    $('loop').onclick=()=>{const active=nodes.length;stop();if(loop!==null)setLoop(null);else{offset=Math.max(0,Math.min(offset,duration()-10));setLoop(offset);}if(active||loop!==null)play();};
    for(const id of ['songGain','guitarGain','solo'])$(id).oninput=mix;
    function tick(){let t=position();if(nodes.length&&t>=duration()){stop();offset=duration();t=offset;}$('seek').value=t;$('clock').textContent=clock(t)+' / '+clock(duration());notes(t);requestAnimationFrame(tick);}tick();
    if(library.every(s=>Object.values(s.models).every(m=>m.status==='complete'))){$('blind').hidden=false;$('blindPending').hidden=true;}
    document.addEventListener('keydown',e=>{if(e.code==='Space'&&!e.target.matches('input,select,textarea,button')&&!$('play').disabled){e.preventDefault();$('play').click();}});
    await load();
  }catch{$('status').textContent='Local song library unavailable. Build the prototype assets, then reopen this page.';}
})();
