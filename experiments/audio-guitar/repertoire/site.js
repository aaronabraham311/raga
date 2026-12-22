const $ = selector => document.querySelector(selector);
const repeat = (n, draw) => Array.from({length:n}, (_,i)=>draw(i)).join('');
function artwork(id){
  const petals = repeat(28,i=>`<path transform="rotate(${i*360/28})" d="M0 0 Q-130 -57 -54 -177 Q14 -211 0 0" fill="${i%2?'#d95e41':'#ef8656'}" stroke="#ffc188" stroke-width="2"/>`);
  const moon = id==='sakhi';
  const palette =
    ['#f2b366','#fff2b0','#db7642','#b84932','#78312c','#3e282b'];
  const [sky,sun,...land] = palette;
  const scene = id==='flower' ? `<rect width="500" height="260" fill="#492d50"/><g transform="translate(265 129)">${petals}<circle r="44" fill="#462547"/>${repeat(10,i=>`<circle r="${4+i*4}" fill="none" stroke="#ffc579" stroke-width="1.6"/>`)}</g>` :
    `<rect width="500" height="260" fill="${sky}"/>
    <circle cx="322" cy="102" r="71" fill="${sun}"/>
    ${repeat(4,i=>`<path fill="${land[i]}" d="M0 ${90+i*47} Q120 ${30+i*73} 245 ${135+i*31} T500 ${91+i*26} V260 H0Z"/>`)}
    ${repeat(17,i=>`<path fill="none" stroke="${sun}" opacity=".42" d="M-10 ${137+i*7} Q145 ${182+i*7} 263 ${174+i*5} T520 ${125+i*6}"/>`)}
    <g fill="none" stroke="${land[3]}" stroke-width="3">${repeat(3,i=>`<path transform="translate(${103+i*33} ${58-i*11+i%2*26})" d="M-12 -5 Q-4 -5 0 2 Q6 -6 13 -5"/>`)}</g>`;
  const night = `<rect width="500" height="260" fill="#204256"/>
    ${repeat(35,i=>`<circle cx="${(73*i+24)%500}" cy="${(17*i+6)%120}" r="${1+i%3*.4}" fill="#ffe4b4"/>`)}
    <circle cx="160" cy="93" r="58" fill="#ffdfad"/><circle cx="185" cy="74" r="53" fill="#204256"/>
    <path fill="#548184" d="M0 91L156 168 328 97 500 155V260H0Z"/>
    <path fill="#366572" d="M0 157L106 121 234 167 500 74V260H0Z"/>
    <path fill="#102b3a" d="M0 121L169 169 500 107V260H0Z"/>
    ${repeat(20,i=>`<path fill="none" stroke="#85b0a9" d="M0 ${170+i*5}q93 ${i-24} 244 0t256 -8"/><path stroke="#ffdc9b" stroke-width="2" d="M${154-i*1.7+10*Math.sin(i)} ${170+i*4}h${i*3+11}"/>`)}`;
  return `<svg viewBox="0 0 500 260" aria-hidden="true">${moon?night:scene}</svg>`;
}
function link(parent,href,text,cls=''){
  const a=document.createElement('a');
  a.href=href;
  a.className=cls;
  a.textContent=text;
  parent.append(a);
  return a;
}
for(const s of library.songs){
  const card=document.createElement('article');
  const dest=s.player?'#'+s.id:s.pdf||s.gp||s.tab;
  const cover=link(card,dest,'','cover');
  cover.setAttribute('aria-label',s.title);
  cover.innerHTML=artwork(s.id);
  if(s.seconds) cover.innerHTML+=`<time>${Math.floor(s.seconds/60)}:${String(s.seconds%60).padStart(2,'0')}</time>`;
  const detail=document.createElement('div');
  detail.className='detail';
  link(detail.appendChild(document.createElement('h3')),dest,s.title);
  detail.appendChild(document.createElement('p')).textContent=s.credit;
  const facts=detail.appendChild(document.createElement('div'));
  facts.className='facts';
  for(const f of [s.capo?'Capo '+s.capo:'No capo',s.meter,s.bpm+' BPM',s.key].filter(Boolean))
    facts.appendChild(document.createElement('span')).textContent=f;
  if(s.player) link(detail,dest,'▶  Open player','open');
  if(s.player && ['sakhi','kizhakku','pavazha','radhimaa','flower'].includes(s.id))
    link(detail,'compare.html#'+s.id,'Sparse + Carbon vs Astra →','compare');
  const assets=detail.appendChild(document.createElement('div'));
  assets.className='assets';
  if(s.player && ['sakhi','kizhakku','pavazha','radhimaa','flower'].includes(s.id))
    link(assets,'selective.html#'+s.id,'Selective guitar');
  if(s.pdf) link(assets,s.pdf,'PDF chart');
  if(s.lead) link(assets,s.lead,'Melody GP').download='';
  if(s.gp) link(assets,s.gp,s.lead?'Backing GP':'Guitar Pro').download='';
  if(!s.player && s.tab) link(assets,s.tab,'alphaTex').download='';
  card.append(detail);
  $('#songs').append(card);
}
for(const [title,url] of Object.entries(library.clips)) link($('.row'),url,title);
link($('.row'),'selective.html#summer','Full guitar guide');
function search(){
  const term=$('input').value.toLowerCase().trim();
  for(const card of document.querySelectorAll('article'))
    card.hidden=!card.textContent.toLowerCase().includes(term);
  $('#clips').hidden=!Object.keys(library.clips).length || !$('#clips').textContent.toLowerCase().includes(term);
  $('#empty').hidden=!!$('article:not([hidden])') || !$('#clips').hidden;
}
$('input').oninput=search;
function route(){
  const song=library.songs.find(s=>s.player && s.id===location.hash.slice(1));
  $('#stage').replaceChildren();
  $('main').hidden=$('#tag').hidden=!!song;
  $('#back').hidden=!song;
  document.title=(song?song.title:'Guitar repertoire')+' · Raga';
  if(song){
    const frame=document.createElement('iframe');
    frame.title=song.title;
    frame.src=song.player;
    $('#stage').append(frame);
  }
}
window.onhashchange=route;
search();
route();
