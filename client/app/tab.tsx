import { useEffect, useRef, useState } from "react";
import type { AlphaTabApi } from "@coderline/alphatab";
import type { Version } from "./api";
import { notation } from "./notation";
import type { Chart } from "./harmony";

type AlphaTab = typeof import("@coderline/alphatab");
let pending: Promise<AlphaTab> | undefined;
function loadNotation() {
  if (!pending)
    pending = new Promise<AlphaTab>((resolve, reject) => {
      const script = document.createElement("script");
      script.src = "/notation/alphaTab.min.js";
      script.onload = () =>
        resolve(
          (window as unknown as Window & { alphaTab: AlphaTab }).alphaTab,
        );
      script.onerror = () => {
        pending = undefined;
        reject(Error("Notation library unavailable"));
      };
      document.head.append(script);
    });
  return pending;
}

export function DownloadTab({
  part,
  chart,
}: {
  part: Version["performance"];
  chart: Chart;
}) {
  const [error, fail] = useState(false);
  async function save() {
    try {
      const at = await loadNotation();
      const reader = new at.importer.AlphaTexImporter();
      reader.initFromString(notation(part, chart).text, new at.Settings());
      const bytes = new at.exporter.Gp7Exporter().export(reader.readScore());
      const a = document.createElement("a");
      a.href = URL.createObjectURL(new Blob([new Uint8Array(bytes)]));
      a.download = "arrangement.gp";
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
    } catch {
      fail(true);
    }
  }
  return (
    <>
      <button className="outline-btn" onClick={save}>
        Guitar Pro
      </button>
      <small>
        {error
          ? "Could not export tab. Performance JSON preserves all events."
          : "Tab uses measured passages and rounded rhythms at the opening tempo."}
      </small>
    </>
  );
}

type Engraving = { api: AlphaTabApi; starts: number[][] };

function Targets({
  rendered,
  measure,
  now,
}: {
  rendered: Engraving;
  measure: number;
  now: number;
}) {
  const { api, starts } = rendered;
  const staff = api.score?.tracks[0].staves[0];
  if (!staff || measure < 0) return null;
  const dots = [];
  for (let m = measure; m <= measure + 1 && m < starts.length; m++) {
    const beats = staff.bars[m]?.voices[0].beats;
    for (let j = 0; j < starts[m].length; j++) {
      const delta = starts[m][j] - now;
      if (delta > 0.85) break;
      if (delta < -0.16 || !beats?.[j]) continue;
      const beat = api.boundsLookup?.findBeat(beats[j]);
      for (const { noteHeadBounds: b, note } of beat?.notes ?? []) {
        const progress = Math.max(0, delta) / 0.85;
        dots.push(
          <i
            className="fret-target"
            key={m + "-" + j + "-" + note.string}
            data-hit={delta <= 0}
            style={{
              left: b.x + b.w / 2,
              top: b.y + b.h / 2,
              opacity: delta < 0 ? 1 + delta / 0.16 : 1 - progress,
              transform:
                "translate(-50%,-50%) scale(" + (1 + progress * 1.3) + ")",
            }}
          />,
        );
      }
    }
  }
  return (
    <div className="targets" aria-hidden="true">
      {dots}
    </div>
  );
}

export function Tab({
  part,
  chart,
  now,
  measure,
  seek,
}: {
  part: Version["performance"];
  chart: Chart;
  now: number;
  measure: number;
  seek: (time: number) => void;
}) {
  const host = useRef<HTMLDivElement>(null),
    cursor = useRef<HTMLDivElement>(null);
  const [rendered, update] = useState<Engraving>();
  const [error, fail] = useState(false);
  const jump = useRef(seek);
  useEffect(() => {
    jump.current = seek;
  }, [seek]);
  useEffect(() => {
    const node = host.current!;
    let api: AlphaTabApi | undefined;
    let disposed = false;
    loadNotation()
      .then((at) => {
        if (disposed) return;
        const { text, starts } = notation(part, chart);
        const settings = new at.Settings();
        settings.core.useWorkers = false;
        settings.core.includeNoteBounds = true;
        settings.display.barsPerRow =
          node.clientWidth < 520 ? 1 : node.clientWidth < 800 ? 2 : 4;
        settings.core.enableLazyLoading = false;
        settings.core.smuflFontSources = new Map([
          [at.FontFileFormat.Woff2, "/notation/Bravura.woff2"],
        ]);
        settings.player.scrollMode = at.ScrollMode.Off;
        settings.display.staveProfile = at.StaveProfile.Tab;
        settings.display.padding = [14, 16, 14, 16];
        settings.notation.rhythmMode = at.TabRhythmMode.ShowWithBars;
        const player = new at.AlphaTabApi(node, settings);
        api = player;
        player.error.on(() => {
          if (!disposed) fail(true);
        });
        player.renderFinished.on(() => {
          if (!disposed) update({ api: player, starts });
        });
        player.beatMouseDown.on((beat) => {
          const t = starts[beat.voice.bar.index]?.[beat.index];
          if (t !== undefined) jump.current(t);
        });
        player.tex(text);
      })
      .catch(() => {
        if (!disposed) fail(true);
      });
    return () => {
      disposed = true;
      api?.destroy();
      node.replaceChildren();
    };
  }, [part, chart]);
  useEffect(() => {
    const line = cursor.current!;
    line.hidden = true;
    if (!rendered || measure < 0) return;
    const { api, starts } = rendered;
    const times = starts[measure];
    const bar = api.score?.tracks[0].staves[0].bars[measure];
    if (!bar || !times) return;
    const beats = bar.voices[0].beats;
    let i = 0;
    while (i + 1 < times.length && times[i + 1] <= now) i++;
    if (!beats[i]) return;
    const bounds = api.boundsLookup?.findBeat(beats[i]);
    if (!bounds) return;
    const box = bounds.visualBounds;
    const next = beats[i + 1] && api.boundsLookup?.findBeat(beats[i + 1]);
    const fraction = Math.max(
      0,
      Math.min(
        1,
        (now - times[i]) /
          ((times[i + 1] ?? part.score.measures[measure].end) - times[i]),
      ),
    );
    const x = bounds.onNotesX;
    line.hidden = false;
    line.dataset.bar = String(measure + 1);
    line.style.left = x + "px";
    line.style.top = box.y - 4 + "px";
    line.style.height = box.h + 8 + "px";
    line.style.setProperty(
      "--travel",
      (next ? next.onNotesX - x : box.w * 0.6) * fraction + "px",
    );
    const panel = host.current!.parentElement!;
    if (
      box.y < panel.scrollTop ||
      box.y + box.h > panel.scrollTop + panel.clientHeight
    )
      panel.scrollTop = Math.max(0, box.y - 38);
  }, [now, rendered, measure, part]);
  return (
    <div className="tab-panel" aria-label="Guitar tablature">
      {error ? (
        <p role="alert">
          Couldn’t lay out this tab. Use Live for the original timed frets.
        </p>
      ) : (
        !rendered && <p>Engraving tab…</p>
      )}
      <div ref={host} className="tab-paper" />
      <div className="beat-cursor" ref={cursor} hidden />
      {rendered && <Targets rendered={rendered} measure={measure} now={now} />}
    </div>
  );
}
