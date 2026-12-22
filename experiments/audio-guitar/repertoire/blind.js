(async () => {
  const $ = id => document.getElementById(id);
  const listeningSet = document.querySelector('main').dataset.listeningSet || 'blind';
  const dir = 'artifacts/' + listeningSet + '/';
  async function get(file) {
    if (location.protocol === 'file:') {
      const script = document.createElement('script');
      script.src = dir + file + '.js';
      try {
        await new Promise((resolve,reject) => {
          script.onload=resolve; script.onerror=reject; document.head.append(script);
        });
        const payload = script.payload;
        return {
          json: () => payload,
          arrayBuffer: () => {
            if (Uint8Array.fromBase64) return Uint8Array.fromBase64(payload).buffer;
            const raw=atob(payload), bytes=new Uint8Array(raw.length);
            for(let i=0;i<raw.length;i++) bytes[i]=raw.charCodeAt(i);
            return bytes.buffer;
          }
        };
      } finally { script.remove(); }
    }
    const response = await fetch(dir + file);
    if (!response.ok) throw Error('Listening asset unavailable');
    return response;
  }
  try {
    const data = await (await get('set.json')).json();
    const storage = (listeningSet === 'blind' ? 'raga.paired.' : 'raga.paired.' + listeningSet + '.') + data.id;
    const roundCount = data.songs[0].rounds.length;
    const room = document.querySelector('main').dataset;
    const balanced = listeningSet === 'ear-blind' || room.balanced === 'true';
    const criteria = ['Harmony', 'Rhythm', 'Playability', 'Overall'];
    const fresh = () => {
      const rounds = Array.from({length: roundCount}, (_, i) => i);
      for (let i = rounds.length-1; i > 0; i--) {
        const j = Math.floor(Math.random() * (i+1));
        [rounds[i], rounds[j]] = [rounds[j], rounds[i]];
      }
      // Balanced datasets already balance reference sides within each round.
      // Flip each whole round together to retain its concealed reference balance.
      const coin = () => crypto.getRandomValues(new Uint8Array(1))[0] % 2;
      const flips = rounds.map(coin);
      return {
      order: data.songs.map(s => rounds.map((i, round) => {
        const pair = s.rounds[i].slice();
        return (balanced ? flips[round] : coin()) ? pair.reverse() : pair;
      })),
      ballots: {}, rounds: 1, revealed: false
    };};
    let state = JSON.parse(localStorage.getItem(storage)) || fresh();
    let r = 0, s = 0, side = 0, buffers = [], nodes = [], gains = [];
    let offset = 0, start = 0, generation = 0, names = null;
    const ctx = new AudioContext();
    const save = () => localStorage.setItem(storage, JSON.stringify(state));
    const ballot = () => state.ballots[r + '/' + s] ||= {};
    const complete = round => data.songs.every((_, i) => criteria.every(k => state.ballots[round + '/' + i]?.[k]));
    function showScores() {
      const container=$('tables');
      container.replaceChildren();
      $('scores').hidden=!names;
      if ($('score-book')) {
        $('score-book').replaceChildren();
        if (names) {
          const link = document.createElement('a');
          const book = room.book || (listeningSet === 'ear-blind' ? 'ear-book' : 'score-book');
          link.href = room.scoreHref || 'artifacts/' + book + '/index.html';
          link.textContent = room.scoreHref ? 'Open the arrangements' : 'Open the actual scores';
          $('score-book').append(link);
        }
      }
      if (!names) return;
      for(let round=0;round<state.rounds;round++){
        const challenger=state.order[0][round].map(f=>names[f]).find(name=>name!=='Astra');
        const table=document.createElement('table');
        table.createCaption().textContent='Round '+(round+1)+' · '+challenger+' vs Astra';
        const header=table.createTHead().insertRow();
        for(const title of ['Preference','Wins','Ties','Losses','Unable']){
          const th=document.createElement('th'); th.scope='col'; th.textContent=title; header.append(th);
        }
        const body=table.createTBody();
        for(const k of ['Overall','Harmony','Rhythm','Playability']){
          const counts=[0,0,0,0];
          data.songs.forEach((_,song)=>{
            const choice=state.ballots[round+'/'+song]?.[k];
            if(choice==='Tie') counts[1]++;
            else if(choice==='Unable to judge') counts[3]++;
            else if(choice==='A'||choice==='B'){
              const winner=names[state.order[song][round][choice==='A'?0:1]];
              counts[winner===challenger?0:2]++;
            }
          });
          const row=body.insertRow();
          const th=document.createElement('th'); th.scope='row'; th.textContent=k; row.append(th);
          counts.forEach(n=>row.insertCell().textContent=n);
        }
        container.append(table);
      }
    }
    function buttons() {
      showScores();
      const finished=data.songs.filter((_, i) => criteria.every(k=>state.ballots[r+'/'+i]?.[k])).length;
      $('progress').textContent='Round '+(r+1)+' of '+roundCount+' · '+finished+' of '+data.songs.length+' songs voted';
      $('prev').disabled=s===0; $('next').disabled=s===data.songs.length-1;
      const allRated = Array.from({length:state.rounds}, (_, i) => complete(i)).every(Boolean);
      $('extra').disabled = state.revealed || state.rounds === roundCount || !allRated;
      $('reveal').disabled = state.revealed || (listeningSet !== 'blind' && state.rounds !== roundCount) || !allRated;
      if ($('hint')) {
        const pending = Array.from({length:state.rounds}, (_,i)=>i).flatMap(round=>
          data.songs.flatMap((_,song)=>criteria.every(k=>state.ballots[round+'/'+song]?.[k]) ? [] : [{round,song}]));
        const next = pending.find(p=>p.round!==r || p.song!==s);
        $('unrated').hidden = state.revealed || !next;
        $('unrated').onclick = () => {if(next){r=next.round; s=next.song; load();}};
        $('hint').textContent = state.revealed ? 'Voting closed. Export your ballot to include model names.'
          : pending.length ? 'Still to rate · '+pending.map(p=>'R'+(p.round+1)+' '+data.songs[p.song].title).join(' · ')
          : state.rounds===roundCount ? 'All '+(roundCount*data.songs.length)+' comparisons complete. Reveal identities, then export your ballot.'
          : 'Round '+state.rounds+' complete. Open round '+(state.rounds+1)+' below.';
      }
      $('result').textContent = names ? state.order[s][r].map((f,i) => 'AB'[i] + ' = ' + names[f]).join(' · ') : '';
      if(names){const link=document.createElement('a'); link.href='#result-'+r+'-'+s; link.textContent='Link to this result'; $('result').append(' · ',link);}
    }
    const option = (value, label) => new Option(label, value);
    for (const [i, song] of data.songs.entries()) $('song').add(option(i,song.title));
    for (const k of criteria) {
      const label = document.createElement('label'), select = document.createElement('select');
      label.append(k,select); $('votes').append(label); select.id=k;
      for (const v of ['', 'A','B','Tie','Unable to judge']) select.add(option(v,v || 'Choose'));
      select.onchange = () => {ballot()[k]=select.value; save(); buttons();};
    }
    $('notes').oninput = () => {ballot().notes=$('notes').value; save();};
    let loopStart=null;
    function position() {
      const t=offset + (nodes.length ? Math.max(0,ctx.currentTime-start) : 0);
      return loopStart!==null && t>=loopStart+10 ? loopStart+(t-loopStart)%10 : t;
    }
    function setLoop(t) {
      if (!$('loop')) return;
      loopStart=t;
      $('loop').setAttribute('aria-pressed',String(t!==null));
      $('loop').textContent=t===null ? 'Loop 10s' : 'Stop loop';
      $('loopRange').textContent=t===null ? '' : Math.floor(t)+'–'+Math.floor(t+10)+' s';
    }
    if ($('loop')) $('loop').onclick=()=>{
      const active=nodes.length;
      stop();
      if (loopStart!==null) setLoop(null);
      else {offset=Math.max(0,Math.min(offset,buffers[0].duration-10)); setLoop(offset);}
      if (active || loopStart!==null) play();
    };
    function stop() {
      offset = position();
      nodes.forEach(n => {n.stop(); n.disconnect();}); nodes=[];
      gains.forEach(g => g.disconnect()); gains=[]; $('play').textContent='Play';
    }
    function mix() {
      const songLevel=Number($('songGain').value)/100, guitarLevel=Number($('guitarGain').value)/100;
      const headroom=.96/Math.max(1,songLevel+guitarLevel);
      gains.forEach((g,i) => g.gain.setTargetAtTime(headroom*(i===0 ? ($('solo').checked ? 0 : songLevel) : (i===side+1 ? guitarLevel : 0)),ctx.currentTime,.008));
      $('songLevel').textContent=$('songGain').value+'%'; $('guitarLevel').textContent=$('guitarGain').value+'%';
      ['a','b'].forEach((id,i) => $(id).setAttribute('aria-pressed',String(i===side)));
    }
    function play() {
      if (!buffers.length || nodes.length) return;
      if (offset >= buffers[0].duration) offset=0;
      ctx.resume(); start=ctx.currentTime+.025;
      buffers.forEach(b => {
        const n=ctx.createBufferSource(), g=ctx.createGain();
        g.gain.value=0; n.buffer=b; n.connect(g).connect(ctx.destination);
        if(loopStart!==null){n.loopStart=loopStart; n.loopEnd=loopStart+10; n.loop=true;}
        n.start(start,offset); nodes.push(n); gains.push(g);
      });
      mix(); $('play').textContent='Pause';
    }
    function seek(t) {const active=nodes.length; stop(); setLoop(null); offset=Math.max(0,t); if(active) play();}
    $('play').onclick=() => nodes.length ? stop() : play();
    $('seek').oninput=() => seek(Number($('seek').value));
    $('replay').onclick=() => {seek(position()-5); play();};
    $('solo').onchange=mix;
    $('songGain').oninput=$('guitarGain').oninput=mix;
    ['a','b'].forEach((id,i) => $(id).onclick=() => {side=i; mix();});
    function tick() {
      if(buffers.length && nodes.length && position()>=buffers[0].duration) {stop(); offset=buffers[0].duration;}
      const t=Math.max(0,position()); $('seek').value=t;
      $('time').textContent=Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0');
      requestAnimationFrame(tick);
    }
    async function load() {
      const gen=++generation; stop(); buffers=[]; offset=0; side=0; mix();
      setLoop(null);
      if ($('loop')) $('loop').disabled=true;
      $('round').replaceChildren(...Array.from({length:state.rounds},(_,i)=>option(i,i+1)));
      $('round').value=r; $('song').value=s;
      criteria.forEach(k => {$(k).value=ballot()[k]||''; $(k).disabled=state.revealed;});
      $('notes').value=ballot().notes||''; $('notes').disabled=state.revealed;
      buttons(); $('status').textContent='Loading audio…'; $('play').disabled=true;
      try {
        const audio=await Promise.all([data.songs[s].backing,...state.order[s][r]].map(async f =>
          ctx.decodeAudioData(await (await get(f)).arrayBuffer())));
        if(gen!==generation)return;
        buffers=audio; $('seek').max=audio[0].duration; $('play').disabled=false;
        if ($('loop')) $('loop').disabled=audio[0].duration<10;
        $('status').textContent='Ready · Preferences save on this device.';
      } catch {if(gen===generation)$('status').textContent='Audio unavailable. Check the local listening set.';}
    }
    $('prev').onclick=()=>{if(s>0){s--; load();}};
    $('next').onclick=()=>{if(s<data.songs.length-1){s++; load();}};
    $('song').onchange=()=>{s=Number($('song').value); load();};
    $('round').onchange=()=>{r=Number($('round').value); load();};
    $('extra').onclick=()=>{r=state.rounds++; s=0; save(); load();};
    $('reveal').onclick=async()=>{
      if(!confirm('Reveal identities and close this session to further votes and rounds?'))return;
      const current = state;
      const identities = await (await get('reveal.json')).json();
      if (current !== state || $('reveal').disabled) return;
      names=identities; state.revealed=true; save(); load();
    };
    $('reset').onclick=()=>{
      if(!confirm('Start a new randomized session? Export this ballot first to keep a copy.'))return;
      state=fresh(); names=null; r=s=0; save(); load();
    };
    $('export').onclick=()=>{
      // Earlier ballots can include a retired song at the end of the set.
      const rows=Object.entries(state.ballots).filter(([k])=>data.songs[Number(k.split('/')[1])]).map(([k,v])=>{
        const [round,song]=k.split('/').map(Number);
        return {round:round+1,song:data.songs[song].title,...v,
          ...(names?{A:names[state.order[song][round][0]],B:names[state.order[song][round][1]]}:{})};
      });
      const url=URL.createObjectURL(new Blob([JSON.stringify({set:data.id,rows},null,2)],{type:'application/json'}));
      const a=document.createElement('a'); a.href=url; a.download=listeningSet === 'blind' ? 'listening-ballot.json' : listeningSet + '-ballot.json'; a.click();
      setTimeout(()=>URL.revokeObjectURL(url),1000);
    };
    document.addEventListener('keydown', e=>{
      if(e.altKey||e.ctrlKey||e.metaKey||e.repeat||e.target.matches('input,select,textarea')) return;
      const key=e.key.toLowerCase();
      if(key===' ' && e.target.matches('button'))return;
      if(['a','b',' '].includes(key)){e.preventDefault(); $(key===' '?'play':key).click();}
    });
    if(state.revealed) {
      names=await (await get('reveal.json')).json();
      const match=location.hash.match(/^#result-([0-9]+)-([0-9]+)$/);
      if(match && +match[1]<state.rounds && +match[2]<data.songs.length) {r=+match[1]; s=+match[2];}
    }
    save(); tick(); await load();
  } catch { $('status').textContent='Could not open the local listening set. Run the generator, then reopen this page.'; }
})();
