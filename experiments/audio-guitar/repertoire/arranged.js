(() => {
  const $ = id => document.getElementById(id);
  const data = window.practiceLibrary;
  if (!data) { $('status').textContent = 'Local practice assets are unavailable.'; return; }
  const root = 'artifacts/arranged/';
  const labels = ['Song','Backing','Melody'];
  const tracks = labels.map((label,i) => {
    const audio = new Audio();
    audio.preload = 'auto';
    const on = document.createElement('input'), vol = document.createElement('input');
    on.type='checkbox'; on.checked=i===1; on.setAttribute('aria-label',label);
    vol.type='range'; vol.min=0; vol.max=1; vol.step=.01; vol.value=i===0?.55:.85;
    vol.setAttribute('aria-label',label+' volume');
    const row=document.createElement('label'); row.append(on,document.createTextNode(label));
    // Each volume slider needs a separate label from the track toggle.
    const container=document.createElement('div'); container.className='channel';
    container.append(row,vol); $('mix').append(container);
    const update=()=>{audio.volume=Number(vol.value);audio.muted=!on.checked;};
    on.onchange=vol.oninput=update; update();
    return audio;
  });
  const master=tracks[0];
  let song,arr, playing=false, generation=0;
  function stop() {
    generation++; playing=false; tracks.forEach(t=>t.pause()); $('play').textContent='Play';
  }
  function seek(time) {
    tracks.forEach(t=>{if(t.readyState) t.currentTime=Math.min(time,t.duration);});
  }
  function ready() {
    $('play').disabled=!tracks.every(t=>t.readyState>=2);
    if (!$('play').disabled) { $('seek').max=master.duration; $('status').textContent='Ready'; }
  }
  tracks.forEach(t=>{
    t.onloadeddata=t.oncanplay=ready;
    t.onerror=()=>{stop();$('play').disabled=true;$('status').textContent='An audio file could not be opened.';};
  });
  function load() {
    stop(); song=data[$('song').value]; arr=song.models[$('model').value];
    $('play').disabled=true; $('status').textContent='Loading audio…';
    [song.source,arr.audio,song.lead].forEach((file,i)=>{tracks[i].src=root+file; tracks[i].load();});
    $('backChart').href=root+arr.chart; $('leadChart').href=root+song.leadChart;
  }
  for(const [key,s] of Object.entries(data)) $('song').add(new Option(s.title,key));
  for(const [key,m] of Object.entries(Object.values(data)[0].models)) $('model').add(new Option(m.title,key));
  $('song').onchange=$('model').onchange=load;
  $('play').onclick=async()=>{
    if(playing){stop();return;}
    const id=++generation;
    if(master.ended) seek(0);
    playing=true; $('play').textContent='Pause';
    tracks.forEach(t=>t.playbackRate=Number($('speed').value));
    try {await Promise.all(tracks.map(t=>t.play()));}
    catch {if(id===generation){stop();$('status').textContent='Playback interrupted. Press Play to retry.';}}
  };
  master.onended=stop;
  $('speed').onchange=()=>tracks.forEach(t=>t.playbackRate=Number($('speed').value));
  $('seek').oninput=()=>seek(Number($('seek').value));
  function frame(){
    const t=master.currentTime;
    if(playing && !master.seeking && !master.paused) tracks.slice(1).forEach(a=>{
      if(!a.seeking && !a.ended && a.readyState>=2 && Math.abs(a.currentTime-t)>.075) a.currentTime=t;
    });
    $('clock').value=Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
    $('seek').value=t;
    const current=rows=>rows.find(r=>r.start<=t && t<r.end);
    const c=current(arr.timeline), n=current(song.notes);
    $('chord').textContent=c && c.chord!=='N' && c.pattern!=='rest'?c.chord:'Rest';
    $('shape').textContent=c?.frets?'Capo '+arr.capo+' · low to high '+c.frets.map(f=>f??'×').join(' '):'—';
    $('note').textContent=n?['C','C♯','D','D♯','E','F','F♯','G','G♯','A','A♯','B'][n.midi%12]+(Math.floor(n.midi/12)-1):'Rest';
    $('tab').textContent=n?'String '+n.string+' · fret '+n.fret+' · no capo':'—';
    requestAnimationFrame(frame);
  }
  load(); frame();
})();
