import { useEffect, useState } from "react";
import type { Version } from "./api";

async function loadAudio(version: Version, signal: AbortSignal) {
  // One stereo transport makes drift between tracks impossible. Decode at the
  // prepared sample rate to avoid keeping two 48 kHz copies of a 15 min song.
  const decoder = new OfflineAudioContext(1, 1, 22050);
  const [source, guitar] = await Promise.all(
    ["source", "guitar"].map(async (kind) => {
      const response = await fetch(version.artifacts[kind], { signal });
      if (!response.ok) throw new Error("Missing audio");
      return decoder.decodeAudioData(await response.arrayBuffer());
    }),
  );
  signal.throwIfAborted();
  if (Math.abs(source.length - guitar.length) > 1)
    throw new Error("Mismatched tracks");
  const buffer = decoder.createBuffer(2, source.length, source.sampleRate);
  buffer.copyToChannel(source.getChannelData(0), 0);
  buffer.copyToChannel(guitar.getChannelData(0), 1);
  const pcm = source.getChannelData(0);
  const peaks = Array.from({ length: 360 }, (_, i) => {
    let peak = 0;
    for (
      let j = Math.floor((i * pcm.length) / 360);
      j < ((i + 1) * pcm.length) / 360;
      j++
    )
      peak = Math.max(peak, Math.abs(pcm[j]));
    return peak;
  });
  const max = Math.max(...peaks, 0.001);
  return {
    buffer,
    wave: peaks
      .map(
        (v, i) =>
          "M" +
          (3 * i + 1) +
          " " +
          (25 - (23 * v) / max) +
          "v" +
          (46 * v) / max,
      )
      .join(""),
  };
}

export type Passage = { start: number; end: number };
class Transport {
  private context = new AudioContext();
  private splitter = this.context.createChannelSplitter(2);
  private gains = [0, 1].map((_, i) => {
    const gain = this.context.createGain();
    gain.gain.value = 0;
    this.splitter.connect(gain, i);
    gain.connect(this.context.destination);
    return gain;
  });
  private node?: AudioBufferSourceNode;
  private when = 0;
  private offset = 0;
  private speed = 1;
  private loop?: Passage;
  constructor(
    private buffer: AudioBuffer,
    private ended: () => void,
  ) {}
  level(channel: number, volume: number) {
    this.gains[channel].gain.setTargetAtTime(
      volume,
      this.context.currentTime,
      0.008,
    );
  }
  position() {
    const elapsed =
      Math.max(0, this.context.currentTime - this.when) * this.speed;
    const t = this.offset + elapsed;
    if (this.loop && t >= this.loop.end) {
      const { start, end } = this.loop;
      return start + ((t - start) % (end - start));
    }
    return Math.min(t, this.buffer.duration);
  }
  start(offset: number, speed: number, loop?: Passage) {
    this.stop();
    void this.context.resume();
    this.speed = speed;
    this.offset = offset;
    this.loop = loop;
    const node = (this.node = this.context.createBufferSource());
    node.buffer = this.buffer;
    node.playbackRate.value = speed;
    if (loop) {
      node.loopStart = loop.start;
      node.loopEnd = loop.end;
      node.loop = true;
    }
    node.connect(this.splitter);
    node.onended = this.ended;
    this.when = this.context.currentTime;
    node.start(this.when, offset);
  }
  stop() {
    if (!this.node) return;
    this.node.onended = null;
    this.node.stop();
    this.node.disconnect();
    this.node = undefined;
  }
  dispose() {
    this.stop();
    void this.context.close();
  }
}

export function useAudio(version: Version) {
  const [audio, setAudio] = useState<Awaited<ReturnType<typeof loadAudio>>>();
  const [error, fail] = useState(false);
  const [attempt, retry] = useState(0);
  const [playing, play] = useState(false);
  const [now, display] = useState(0);
  const [speed, rate] = useState(1);
  const [loop, repeat] = useState<Passage>();
  const [mix, levels] = useState([0.65, 0.9]);
  const [transport, connect] = useState<Transport>();
  const duration =
    audio?.buffer.duration ?? version.performance.metrics.duration;
  useEffect(() => {
    const controller = new AbortController();
    loadAudio(version, controller.signal)
      .then(setAudio)
      .catch(() => {
        if (!controller.signal.aborted) fail(true);
      });
    return () => controller.abort();
  }, [version, attempt]);
  useEffect(() => () => transport?.dispose(), [transport]);
  useEffect(() => {
    if (!transport || !playing) return;
    let frame: number;
    function tick() {
      display(transport!.position());
      frame = requestAnimationFrame(tick);
    }
    tick();
    return () => cancelAnimationFrame(frame);
  }, [transport, playing]);
  function move(
    position: number,
    run: boolean,
    nextSpeed: number,
    passage?: Passage,
  ) {
    if (!audio) return;
    let t = Math.max(0, Math.min(duration, position));
    if (passage && (t < passage.start || t >= passage.end)) t = passage.start;
    if (t >= duration) run = false;
    if (run) {
      const engine =
        transport ??
        new Transport(audio.buffer, () => {
          display(duration);
          play(false);
        });
      if (!transport) {
        connect(engine);
        mix.forEach((v, i) => engine.level(i, v));
      }
      engine.start(t, nextSpeed, passage);
    } else transport?.stop();
    display(t);
    play(run);
    rate(nextSpeed);
    repeat(passage);
  }
  const position = () => (playing && transport ? transport.position() : now);
  return {
    ready: !!audio,
    error,
    retry: () => {
      fail(false);
      retry((n) => n + 1);
    },
    wave: audio?.wave,
    now,
    duration,
    playing,
    loop,
    mix,
    speed,
    toggle: () =>
      move(
        playing ? position() : now >= duration ? 0 : now,
        !playing,
        speed,
        loop,
      ),
    seek: (t: number) =>
      move(
        t,
        playing,
        speed,
        loop && t >= loop.start && t < loop.end ? loop : undefined,
      ),
    changeSpeed: (v: number) => move(position(), playing, v, loop),
    setLoop: (passage?: Passage) => move(position(), playing, speed, passage),
    setLevel: (i: number, v: number) => {
      levels(mix.map((old, j) => (i === j ? v : old)));
      transport?.level(i, v);
    },
  };
}
