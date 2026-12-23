import { useEffect, useState } from "react";
import type { Version } from "./api";

async function loadAudio(version: Version, signal: AbortSignal) {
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
  const pcm = new DataView(new ArrayBuffer(source.length * 4));
  for (const [channel, buffer] of [source, guitar].entries()) {
    const samples = buffer.getChannelData(0);
    for (let i = 0; i < source.length; i++)
      pcm.setInt16(
        i * 4 + channel * 2,
        Math.round(
          Math.max(-1, Math.min(32767 / 32768, samples[i] ?? 0)) * 32768,
        ),
        true,
      );
  }
  const samples = source.getChannelData(0);
  const peaks = Array.from({ length: 360 }, (_, i) => {
    let peak = 0;
    for (
      let j = Math.floor((i * samples.length) / 360);
      j < ((i + 1) * samples.length) / 360;
      j++
    )
      peak = Math.max(peak, Math.abs(samples[j]));
    return peak;
  });
  const max = Math.max(...peaks, 0.001);
  return {
    pcm: new Blob([pcm]),
    sampleRate: source.sampleRate,
    duration: source.duration,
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

type LoadedAudio = Awaited<ReturnType<typeof loadAudio>>;
export type Passage = { start: number; end: number };

function playbackBlob(audio: LoadedAudio, passage?: Passage) {
  const first = Math.round((passage?.start ?? 0) * audio.sampleRate);
  const last = Math.round((passage?.end ?? audio.duration) * audio.sampleRate);
  const pcm = audio.pcm.slice(first * 4, last * 4);
  const header = new DataView(new ArrayBuffer(44));
  for (const [offset, text] of [
    [0, "RIFF"],
    [8, "WAVEfmt "],
    [36, "data"],
  ] as const)
    for (let i = 0; i < text.length; i++)
      header.setUint8(offset + i, text.charCodeAt(i));
  header.setUint32(4, pcm.size + 36, true);
  header.setUint32(16, 16, true);
  header.setUint16(20, 1, true);
  header.setUint16(22, 2, true);
  header.setUint32(24, audio.sampleRate, true);
  header.setUint32(28, audio.sampleRate * 4, true);
  header.setUint16(32, 4, true);
  header.setUint16(34, 16, true);
  header.setUint32(40, pcm.size, true);
  return new Blob([header, pcm], { type: "audio/wav" });
}

class Transport {
  private context = new AudioContext();
  private media = new Audio();
  private source = this.context.createMediaElementSource(this.media);
  private splitter = this.context.createChannelSplitter(2);
  private gains = [0, 1].map((_, i) => {
    const gain = this.context.createGain();
    gain.gain.value = 0;
    this.splitter.connect(gain, i);
    gain.connect(this.context.destination);
    return gain;
  });
  private url?: string;
  private loop?: Passage;
  private revision = 0;
  constructor(
    private audio: LoadedAudio,
    ended: () => void,
    private failed: () => void,
  ) {
    this.media.preservesPitch = true;
    this.media.preload = "auto";
    this.media.onended = ended;
    this.media.onerror = failed;
    this.source.connect(this.splitter);
  }
  level(channel: number, volume: number) {
    this.gains[channel].gain.setTargetAtTime(
      volume,
      this.context.currentTime,
      0.008,
    );
  }
  position() {
    return Math.min(
      (this.loop?.start ?? 0) + this.media.currentTime,
      this.loop?.end ?? this.audio.duration,
    );
  }
  start(offset: number, speed: number, loop?: Passage) {
    this.stop();
    const revision = this.revision;
    if (
      !this.url ||
      loop?.start !== this.loop?.start ||
      loop?.end !== this.loop?.end
    ) {
      if (this.url) URL.revokeObjectURL(this.url);
      this.url = URL.createObjectURL(playbackBlob(this.audio, loop));
      this.media.src = this.url;
      this.loop = loop;
    }
    this.media.loop = !!loop;
    this.media.playbackRate = speed;
    this.media.currentTime = offset - (loop?.start ?? 0);
    void Promise.all([this.context.resume(), this.media.play()]).catch(() => {
      if (revision === this.revision) {
        this.stop();
        this.failed();
      }
    });
  }
  stop() {
    this.revision++;
    this.media.pause();
  }
  dispose() {
    this.stop();
    this.media.onended = this.media.onerror = null;
    this.media.removeAttribute("src");
    this.media.load();
    if (this.url) URL.revokeObjectURL(this.url);
    this.source.disconnect();
    void this.context.close();
  }
}

export function useAudio(version: Version) {
  const [audio, setAudio] = useState<LoadedAudio>();
  const [error, fail] = useState(false);
  const [attempt, retry] = useState(0);
  const [playing, play] = useState(false);
  const [now, display] = useState(0);
  const [speed, rate] = useState(1);
  const [loop, repeat] = useState<Passage>();
  const [mix, levels] = useState([0.65, 0.9]);
  const [transport, connect] = useState<Transport>();
  const duration = audio?.duration ?? version.performance.metrics.duration;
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
        new Transport(
          audio,
          () => {
            display(duration);
            play(false);
          },
          () => {
            play(false);
            fail(true);
          },
        );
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
      connect(undefined);
      setAudio(undefined);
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
