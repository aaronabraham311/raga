'use strict';

const $ = id => document.getElementById(id);
const original = new Audio();
const guitar = new Audio();
const tracks = {original, guitar};
const songs = window.selectiveSongs || [];
let item, active = -2, chips = [], solo = '', playing = false, generation = 0;
let lastSync = 0;
const time = (seconds, detail = false) => {
  const tenths = Math.max(0, Math.round(seconds * 10));
  const sec = detail ? Math.floor(tenths / 10) : Math.max(0, Math.floor(seconds));
  return Math.floor(sec / 60) + ':' + String(sec % 60).padStart(2, '0') +
    (detail ? '.' + tenths % 10 : '');
};
const label = chord => !chord || chord === 'N' ? 'Rest' : chord.replace('#', '♯').replace('b', '♭');
function warning(message = '') {
  $('error').textContent = message;
  $('error').hidden = !message;
}
function drawShape(chord) {
  const frets = item.shapes?.[chord];
  const panel = $('shape');
  if (!Array.isArray(frets) || frets.length !== 6) {
    panel.replaceChildren();
    panel.removeAttribute('aria-label');
    return;
  }
  const positive = frets.filter(f => Number.isInteger(f) && f > 0);
  const base = Math.max(...positive) > 5 ? Math.min(...positive) : 1;
  const height = 18;
  let svg = '<svg viewBox="0 0 110 125" aria-hidden="true" stroke="currentColor" fill="none" stroke-width="1.15">';
  for (let j = 0; j < 6; j++) {
    const x = 12 + j * 17;
    svg += '<path d="M' + x + ' 23v90 M12 ' + (23 + j * height) + 'h85"/>';
    const fret = frets[j];
    if (fret === null) {
      svg += '<path d="M' + (x - 3) + ' 10l6 6m-6 0l6-6" stroke-width="1.6"/>';
    } else if (fret === 0) {
      svg += '<circle cx="' + x + '" cy="13" r="4"/>';
    } else if (Number.isInteger(fret)) {
      svg += '<circle cx="' + x + '" cy="' + (32 + (fret - base) * height) + '" r="6" fill="currentColor"/>';
    }
  }
  if (base === 1) svg += '<path d="M12 23h85" stroke-width="3"/>';
  else svg += '<text x="1" y="36" fill="currentColor" stroke="none" font-size="8">' + base + '</text>';
  panel.innerHTML = svg + '</svg><small>' + frets.map(f => f ?? '×').join(' ') + '</small>';
  panel.setAttribute('aria-label', 'Low E to high E: ' + frets.map(f => f ?? 'muted').join(', '));
}
function render(t) {
  $('seek').value = t;
  $('cursor').style.left = Math.min(100, t / item.duration * 100) + '%';
  $('now').textContent = time(t);
  const index = item.events.findIndex(e => t >= e.start && t < e.end);
  if (index === active) return;
  chips[active]?.removeAttribute('aria-current');
  active = index;
  const event = item.events[index];
  const next = item.events[index + 1] || item.events.find(e => e.start > t);
  $('chord').textContent = event ? label(event.chord) : '—';
  $('interval').textContent = event ? time(event.start, true) + ' – ' + time(event.end, true) : 'No charted chord';
  $('upnext').textContent = next ? 'Next · ' + label(next.chord) + ' at ' + time(next.start, true) : 'End of chart';
  drawShape(event?.chord);
  if (event?.chord === 'N' && next && next.chord !== 'N') {
    const jump = document.createElement('button');
    jump.textContent = index === 0 ? 'First chord →' : 'Next chord →';
    jump.addEventListener('click', () => seek(next.start));
    $('shape').append(jump);
  }
  if (chips[index]) {
    chips[index].setAttribute('aria-current', 'true');
    const panel = $('chords');
    const chip = chips[index];
    if ($('follow').checked && (chip.offsetTop < panel.scrollTop + panel.offsetTop ||
        chip.offsetTop + chip.offsetHeight > panel.offsetTop + panel.scrollTop + panel.clientHeight)) {
      panel.scrollTop = chip.offsetTop - panel.offsetTop - panel.clientHeight / 2;
    }
  }
}
function setPlaying(value) {
  playing = value;
  $('play').textContent = value ? '❚❚' : '▶';
  $('play').setAttribute('aria-label', value ? 'Pause' : 'Play');
}
function pause() {
  generation++;
  original.pause();
  guitar.pause();
  setPlaying(false);
}
async function play() {
  const token = ++generation;
  if (original.currentTime >= item.duration - .05) seek(0);
  setPlaying(true);
  try {
    guitar.currentTime = original.currentTime;
    await Promise.all([original.play(), guitar.play()]);
    if (token !== generation) return;
    warning();
  } catch (error) {
    if (token !== generation) return;
    pause();
    warning('Unable to play the local audio. Check that both WAV files are present.');
  }
}
function toggle() { playing ? pause() : play(); }
function seek(t) {
  const target = Math.max(0, Math.min(item.duration, t));
  original.currentTime = target;
  guitar.currentTime = target;
  render(target);
}
function mix() {
  original.muted = solo === 'guitar';
  guitar.muted = solo === 'original';
  original.volume = Number($('originalVolume').value) / 100;
  guitar.volume = Number($('guitarVolume').value) / 100;
  for (const button of document.querySelectorAll('[data-solo]')) {
    button.setAttribute('aria-pressed', String(button.dataset.solo === solo));
  }
  $('mix').setAttribute('aria-pressed', String(!solo));
}
function selectSong(id) {
  pause();
  item = songs.find(song => song.id === id) || songs[0];
  $('songs').value = item.id;
  $('title').textContent = item.title;
  $('artist').textContent = item.artist;
  $('compare').hidden = item.id === 'summer';
  $('compare').href = 'compare.html?variant=selective#' + item.id;
  $('book').href = 'artifacts/selective/songbook.html#' + item.id;
  $('originalVolume').value = item.originalLevel;
  $('guitarVolume').value = item.guitarLevel;
  $('end').textContent = time(item.duration);
  $('seek').max = item.duration;
  $('guitarDownload').href = item.guitar;
  $('mixDownload').href = item.mix;
  $('csv').href = item.csv;
  original.src = item.original;
  guitar.src = item.guitar;
  for (const track of Object.values(tracks)) track.playbackRate = Number($('speed').value);
  $('eventCount').textContent = item.events.filter(e => e.chord !== 'N').length + ' chord intervals';
  $('chords').replaceChildren();
  $('ribbon').replaceChildren();
  $('marks').replaceChildren();
  for (let i = 0; i <= 4; i++) {
    const mark = document.createElement('span');
    mark.textContent = time(i * item.duration / 4);
    $('marks').append(mark);
  }
  const colors = new Map();
  const palette = ['#b9d3c4','#dfb398','#d3c9ab','#86b7aa','#c4b4d0','#e4ca9e'];
  chips = item.events.map(e => {
    const chip = document.createElement('button');
    chip.className = 'chord-chip';
    const name = document.createElement('strong');
    name.textContent = label(e.chord);
    const stamp = document.createElement('span');
    stamp.className = 'chord-time';
    stamp.textContent = time(e.start, true);
    chip.append(name, stamp);
    chip.addEventListener('click', () => seek(e.start));
    $('chords').append(chip);
    const segment = document.createElement('span');
    segment.className = 'segment';
    segment.style.left = e.start / item.duration * 100 + '%';
    segment.style.width = (e.end - e.start) / item.duration * 100 + '%';
    if (!colors.has(e.chord)) colors.set(e.chord, palette[colors.size % palette.length]);
    segment.style.background = e.chord === 'N' ? '#e9e8e2' : colors.get(e.chord);
    $('ribbon').append(segment);
    return chip;
  });
  $('chords').scrollTop = 0;
  active = -2;
  warning();
  render(0);
  mix();
}
function tick(now) {
  if (item && playing) {
    const t = original.currentTime;
    if (now - lastSync > 250 && original.readyState >= 2 && guitar.readyState >= 2) {
      if (Math.abs(guitar.currentTime - t) > .075) guitar.currentTime = t;
      lastSync = now;
    }
    if (t >= item.duration) pause();
    render(t);
  }
  requestAnimationFrame(tick);
}
if (songs.length) {
  for (const song of songs) $('songs').append(new Option(song.title + ' · ' + song.artist, song.id));
  $('studio').hidden = false;
  $('songs').addEventListener('change', () => { location.hash = $('songs').value; });
  window.addEventListener('hashchange', () => selectSong(location.hash.slice(1)));
  $('play').addEventListener('click', toggle);
  $('restart').addEventListener('click', () => seek(0));
  $('seek').addEventListener('input', e => seek(Number(e.target.value)));
  $('speed').addEventListener('change', () => {
    for (const track of Object.values(tracks)) track.playbackRate = Number($('speed').value);
  });
  for (const track of Object.values(tracks)) {
    track.preload = 'auto';
    track.addEventListener('error', () => warning('One of the local audio files could not be loaded.'));
  }
  original.addEventListener('ended', () => { pause(); render(item.duration); });
  for (const id of ['originalVolume', 'guitarVolume']) $(id).addEventListener('input', mix);
  for (const button of document.querySelectorAll('[data-solo]')) {
    button.addEventListener('click', () => { solo = solo === button.dataset.solo ? '' : button.dataset.solo; mix(); });
  }
  $('mix').addEventListener('click', () => { solo = ''; mix(); });
  document.addEventListener('keydown', e => {
    if (e.target.matches('button,input,select,a') || e.altKey || e.metaKey || e.ctrlKey) return;
    if (e.code === 'Space') { e.preventDefault(); toggle(); }
    if (e.code === 'ArrowLeft' || e.code === 'ArrowRight') {
      e.preventDefault(); seek(original.currentTime + (e.code === 'ArrowLeft' ? -5 : 5));
    }
  });
  selectSong(location.hash.slice(1) || 'summer');
  requestAnimationFrame(tick);
} else {
  warning('No local selective listening data found. Generate artifacts/selective/data.js first.');
}
