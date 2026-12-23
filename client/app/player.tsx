import { useEffect, useState } from "react";
import {
  BookOpen,
  ChevronDown,
  Download,
  Pause,
  Play,
  Repeat2,
  RotateCcw,
  RotateCw,
} from "lucide-react";
import { time, type Detail, type Version } from "./api";
import { useAudio } from "./audio";
import { Dialog } from "./components";
import { Stage } from "./stage";

function Guide({ version: v }: { version: Version }) {
  const {
    performance: p,
    provenance: { configuration: c },
  } = v;
  return (
    <>
      <p className="guide">{p.score.guide}</p>
      <p>
        String 1 is the highest string. Numbers count frets from the nut.{" "}
        {p.score.capo
          ? "Play fret " + p.score.capo + " open at the capo."
          : "Zero means an open string."}{" "}
        Follow the highlighted column from top to bottom for simultaneous notes.
      </p>
      <details>
        <summary>Arrangement details</summary>
        <dl>
          <dt>Saved</dt>
          <dd>{new Date(v.created_at).toLocaleString()}</dd>
          <dt>Version ID</dt>
          <dd>{v.id.slice(0, 8)}</dd>
          <dt>Performance</dt>
          <dd>
            Schema {p.schema_version} · {p.events.length} events
          </dd>
          <dt>Max fret span</dt>
          <dd>{p.diagnostics.relative_max_fret_span}</dd>
          {c && (
            <>
              <dt>Model</dt>
              <dd>
                {c.model.model_id} · {c.model.reasoning_effort}
              </dd>
              <dt>Action limit</dt>
              <dd>{c.arrangement.max_actions}</dd>
              <dt>Runtime</dt>
              <dd>{c.runtime_revision.slice(0, 8)}</dd>
            </>
          )}
        </dl>
      </details>
    </>
  );
}

export function Player({
  detail,
  version,
  action,
}: {
  detail: Detail;
  version: Version;
  action: React.ReactNode;
}) {
  const [modal, show] = useState<"guide" | "export" | "loop">();
  const audio = useAudio(version);
  const { now, duration, playing, ready, loop } = audio;
  const [start, setStart] = useState("0");
  const [end, setEnd] = useState(String(duration));
  useEffect(() => setEnd(String(duration)), [duration]);
  const valid =
    !!start &&
    !!end &&
    +start >= 0 &&
    +end <= duration &&
    +end - +start >= Math.min(0.1, duration);
  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (
        e.key !== " " ||
        modal ||
        e.altKey ||
        e.ctrlKey ||
        e.metaKey ||
        (e.target as Element).closest("input,select,button,a,summary,dialog")
      )
        return;
      e.preventDefault();
      if (!e.repeat) audio.toggle();
    }
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [audio, modal]);
  return (
    <main>
      <div className="wrap song-head">
        <div className="title-block">
          <h1>{detail.title}</h1>
          <label className="picker">
            Version {detail.versions.findIndex((v) => v.id === version.id) + 1}{" "}
            of {detail.versions.length}
            <ChevronDown size={14} />
            <select
              aria-label="Arrangement version"
              value={version.id}
              onChange={(e) =>
                (location.hash = "song/" + detail.id + "/" + e.target.value)
              }
            >
              {detail.versions.map((v, i) => (
                <option key={v.id} value={v.id}>
                  Version {i + 1} ·{" "}
                  {new Date(v.created_at).toLocaleDateString()}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="song-actions flex gap-2">
          {action}
          <button className="outline-btn" onClick={() => show("guide")}>
            <BookOpen />
            Guide
          </button>
          <button className="outline-btn" onClick={() => show("export")}>
            <Download />
            Export
          </button>
        </div>
      </div>
      <Stage version={version} now={now} ready={ready} seek={audio.seek} />
      {audio.error ? (
        <div className="empty" role="alert">
          Could not decode both tracks. Check the saved audio.
          <button className="outline-btn" onClick={audio.retry}>
            Try again
          </button>
        </div>
      ) : (
        <fieldset className="wrap deck" disabled={!ready}>
          <div className="scrub">
            <time>{time(now, true)}</time>
            <div className="wave">
              <svg
                viewBox="0 0 1080 50"
                preserveAspectRatio="none"
                aria-hidden="true"
              >
                <path d={audio.wave} stroke="#b1b2b9" strokeWidth="2" />
                <path
                  d={audio.wave}
                  stroke="var(--blue)"
                  strokeWidth="2"
                  style={{
                    clipPath:
                      "inset(0 " + (100 - (now / duration) * 100) + "% 0 0)",
                  }}
                />
              </svg>
              {loop && (
                <i
                  style={{
                    left: (loop.start / duration) * 100 + "%",
                    width: ((loop.end - loop.start) / duration) * 100 + "%",
                  }}
                />
              )}
              <b style={{ left: (now / duration) * 100 + "%" }} />
              <input
                type="range"
                min={0}
                max={duration}
                step="any"
                value={now}
                onChange={(e) => audio.seek(+e.target.value)}
                aria-label="Seek"
                aria-valuetext={time(now, true)}
              />
            </div>
            <time>{time(duration, true)}</time>
          </div>
          <div className="deck-controls">
            <div className="options">
              <button
                className="outline-btn"
                aria-pressed={!!loop}
                onClick={() => show("loop")}
              >
                <Repeat2 />
                {loop ? "Loop on" : "Loop"}
              </button>
              <label className="outline-btn picker">
                {audio.speed}×<ChevronDown />
                <select
                  aria-label="Playback speed"
                  value={audio.speed}
                  onChange={(e) => audio.changeSpeed(+e.target.value)}
                >
                  {[0.5, 0.75, 0.9, 1].map((v) => (
                    <option value={v} key={v}>
                      {v}× {v < 1 ? "(lower pitch)" : ""}
                    </option>
                  ))}
                </select>
              </label>
            </div>
            <div className="transport">
              <button
                aria-label="Back 5 seconds"
                onClick={() => audio.seek(Math.max(loop?.start ?? 0, now - 5))}
              >
                <RotateCcw />
                <small>5</small>
              </button>
              <button
                className="play"
                aria-label={playing ? "Pause" : "Play"}
                onClick={audio.toggle}
              >
                {playing ? (
                  <Pause fill="currentColor" />
                ) : (
                  <Play fill="currentColor" />
                )}
              </button>
              <button
                aria-label="Forward 5 seconds"
                onClick={() => audio.seek(Math.min(duration, now + 5))}
              >
                <RotateCw />
                <small>5</small>
              </button>
            </div>
            <div className="mix">
              {["Source", "Guitar"].map((track, i) => (
                <label key={track}>
                  {track}
                  <input
                    type="range"
                    min={0}
                    max={100}
                    value={Math.round(audio.mix[i] * 100)}
                    onChange={(e) => audio.setLevel(i, +e.target.value / 100)}
                  />
                </label>
              ))}
            </div>
          </div>
          <div className="deck-note">
            {!ready
              ? "Loading audio…"
              : audio.speed < 1
                ? "Slower playback lowers pitch."
                : null}
            {loop &&
              " Loop " + time(loop.start, true) + " – " + time(loop.end, true)}
          </div>
        </fieldset>
      )}
      {modal && (
        <Dialog
          title={
            {
              guide: "Playing guide",
              export: "Export arrangement",
              loop: "Loop passage",
            }[modal]
          }
          close={() => show(undefined)}
        >
          {modal === "guide" ? (
            <Guide version={version} />
          ) : modal === "export" ? (
            <div className="downloads">
              {(["part", "guitar", "source"] as const).map((kind) => (
                <a
                  className="outline-btn"
                  key={kind}
                  href={version.artifacts[kind]}
                  download={kind + (kind === "part" ? ".json" : ".wav")}
                >
                  <Download />
                  {kind === "part"
                    ? "Performance JSON"
                    : kind === "guitar"
                      ? "Guitar WAV"
                      : "Source WAV"}
                </a>
              ))}
            </div>
          ) : (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                if (valid) {
                  audio.setLoop({ start: +start, end: +end });
                  show(undefined);
                }
              }}
            >
              <p>
                Set the start and end in seconds. Seeking outside the passage
                turns looping off.
              </p>
              <div className="flex gap-4">
                {["Start", "End"].map((text, i) => (
                  <div className="min-w-0" key={text}>
                    <label>
                      {text}
                      <input
                        type="number"
                        min="0"
                        max={duration}
                        step="any"
                        required
                        value={i ? end : start}
                        onChange={(e) =>
                          (i ? setEnd : setStart)(e.target.value)
                        }
                      />
                    </label>
                    <button
                      className="use-time"
                      type="button"
                      onClick={() =>
                        (i ? setEnd : setStart)(
                          String(Math.min(duration, +now.toFixed(2))),
                        )
                      }
                    >
                      Use current time
                    </button>
                  </div>
                ))}
              </div>
              {!valid && (
                <p role="alert">
                  Choose a passage of at least 0.1 seconds within the song.
                </p>
              )}
              <button className="primary" disabled={!valid}>
                Apply loop
              </button>
              {loop && (
                <button
                  type="button"
                  className="outline-btn"
                  onClick={() => {
                    audio.setLoop();
                    show(undefined);
                  }}
                >
                  Turn off loop
                </button>
              )}
            </form>
          )}
        </Dialog>
      )}
    </main>
  );
}
