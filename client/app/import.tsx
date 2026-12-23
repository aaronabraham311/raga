import { useEffect, useRef, useState } from "react";
import { CloudUpload, FileMusic } from "lucide-react";
import {
  cancel,
  poll,
  startJob,
  upload,
  type Job,
  type Detail,
  type Capabilities,
} from "./api";

function message(error: unknown) {
  return error instanceof Error && !(error instanceof TypeError)
    ? error.message
    : "Connection lost. Check your local server before trying again.";
}
export function Import({ generation }: { generation: boolean }) {
  const [audio, setAudio] = useState<File>();
  const [title, setTitle] = useState("");
  const [pair, paired] = useState(false);
  const [busy, working] = useState(false);
  const [error, fail] = useState("");
  const [drag, dragging] = useState(false);
  function choose(file?: File) {
    if (!file) return;
    if (
      !/\.(wav|mp3)$/i.test(file.name) ||
      !file.size ||
      file.size > 256 * 1024 ** 2
    ) {
      setAudio(undefined);
      fail("Choose a nonempty WAV or MP3 up to 256 MiB.");
      return;
    }
    setAudio(file);
    setTitle(file.name.replace(/\.[^.]+$/, "").slice(0, 200));
    fail("");
  }
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        if (!audio || busy) return;
        const fields = new FormData(e.currentTarget);
        working(true);
        fail("");
        try {
          const detail = await upload({
            audio,
            title: title.trim(),
            ...(pair
              ? {
                  part: fields.get("part") as File,
                  guitar: fields.get("guitar") as File,
                }
              : {}),
          });
          location.hash = "song/" + detail.id;
        } catch (e) {
          working(false);
          fail(message(e));
        }
      }}
    >
      <label
        className={"drop" + (drag ? " drag" : "")}
        onDragOver={(e) => {
          e.preventDefault();
          dragging(true);
        }}
        onDragLeave={() => dragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          dragging(false);
          choose(e.dataTransfer.files[0]);
        }}
      >
        <input
          className="sr-only"
          type="file"
          aria-label="Recording"
          accept=".wav,.mp3"
          onChange={(e) => choose(e.target.files?.[0])}
        />
        {audio ? <FileMusic /> : <CloudUpload />}
        <strong>{audio?.name ?? "Drop audio here or browse"}</strong>
        <small>WAV or MP3 · Up to 15 min and 256 MiB</small>
      </label>
      {audio && (
        <label>
          Song title
          <input
            required
            maxLength={200}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
          />
        </label>
      )}
      <label className="check">
        <input
          type="checkbox"
          checked={pair}
          onChange={(e) => paired(e.target.checked)}
        />
        Include a saved arrangement
      </label>
      {pair && (
        <>
          <label>
            part.json
            <input name="part" type="file" accept=".json" required />
          </label>
          <label>
            guitar.wav
            <input name="guitar" type="file" accept=".wav" required />
          </label>
        </>
      )}
      <p>
        Saved on this computer.{" "}
        {generation
          ? "Importing never starts generation."
          : pair
            ? "Choose the JSON and guitar WAV for this recording."
            : "Generation is offline. Include an arrangement to practice now."}
      </p>
      {error && <p role="alert">{error}</p>}
      <button className="primary" disabled={!audio || busy || !title.trim()}>
        {busy ? "Preparing audio…" : "Save to library"}
      </button>
    </form>
  );
}

export function Generation({
  detail,
  models,
}: {
  detail: Detail;
  models: Capabilities["models"];
}) {
  const [index, select] = useState(0);
  const [budget, amount] = useState("");
  const [busy, working] = useState(false);
  const [error, fail] = useState("");
  const key = useRef("");
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy) return;
        working(true);
        fail("");
        key.current ||= crypto.randomUUID();
        try {
          const job = await startJob(detail.id, {
            request_id: key.current,
            model: models[index],
            budget_usd: Number(budget),
            regenerate: detail.version_count > 0,
          });
          location.hash = "job/" + job.id;
        } catch (e) {
          working(false);
          fail(message(e));
        }
      }}
    >
      <strong>{detail.title}</strong>
      <label>
        Model and reasoning
        <select
          value={index}
          onChange={(e) => {
            select(+e.target.value);
            key.current = "";
          }}
        >
          {models.map((m, i) => (
            <option key={i} value={i}>
              {[m.model_id, m.provider, m.reasoning_effort]
                .filter(Boolean)
                .join(" · ")}
            </option>
          ))}
        </select>
      </label>
      <label>
        Model budget (USD)
        <input
          type="number"
          step="0.01"
          min="0.01"
          required
          value={budget}
          onChange={(e) => {
            amount(e.target.value);
            key.current = "";
          }}
        />
      </label>
      <p>
        Generation can send audio to Modal and remote model providers via
        OpenRouter. Model costs are estimated. Sandbox costs are separate. Your
        saved arrangements stay available.
      </p>
      <label className="check">
        <input type="checkbox" required />I approve remote processing and
        charges.
      </label>
      {error && <p role="alert">{error}</p>}
      <button disabled={busy} className="primary">
        {busy
          ? "Submitting…"
          : detail.version_count
            ? "Generate new version"
            : "Generate arrangement"}
      </button>
    </form>
  );
}

const guidance = {
  queued: "Waiting for the worker.",
  running: "The worker is arranging your song.",
  failed: "Check the model configuration and budget before submitting again.",
  interrupted:
    "Check usage and billing before starting a new job. Nothing will restart automatically.",
  cancelled:
    "Existing arrangements are still available. In-flight requests may still incur charges.",
  completed: "Your arrangement is ready.",
};
export function JobView({ id }: { id: string }) {
  const [job, update] = useState<Job>();
  const [error, fail] = useState("");
  const [stopping, stop] = useState(false);
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const data = await poll(id, controller.signal);
        if (controller.signal.aborted) return;
        update(data);
        if (["queued", "running"].includes(data.status))
          timer = setTimeout(refresh, 1000);
      } catch (e) {
        if (!controller.signal.aborted) fail(message(e));
      }
    }
    if (!stopping) void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id, attempt, stopping]);
  return (
    <main className="empty wrap" aria-live="polite">
      <h2 className="capitalize">{job?.status ?? "Checking job…"}</h2>
      {job && (
        <>
          <p>{guidance[job.status]}</p>
          {job.message && <p>{job.message}</p>}
          {job.billing_status === "unknown" && (
            <p role="alert">Model billing is unresolved. Further generation is paused until the charge is verified.</p>
          )}
          {job.cleanup_confirmed === false && (
            <p role="alert">Sandbox cleanup was not confirmed. Check the local run record.</p>
          )}
          {job.cost_usd != null && (
            <p>Recorded model cost ${job.cost_usd.toFixed(4)}</p>
          )}
          {["queued", "running"].includes(job.status) && (
            <button
              className="outline-btn"
              disabled={stopping || job.cancel_requested}
              onClick={async () => {
                stop(true);
                fail("");
                try {
                  update(await cancel(id));
                } catch (e) {
                  fail(message(e));
                } finally {
                  stop(false);
                }
              }}
            >
              {stopping || job.cancel_requested ? "Cancellation requested…" : "Cancel job"}
            </button>
          )}
          <a
            className="primary"
            href={
              "#song/" +
              job.song_id +
              (job.song_version_id ? "/" + job.song_version_id : "")
            }
          >
            {job.song_version_id ? "Open arrangement" : "Return to song"}
          </a>
        </>
      )}
      {error && (
        <>
          <p role="alert">{error}</p>
          <button
            className="outline-btn"
            onClick={() => {
              fail("");
              retry((v) => v + 1);
            }}
          >
            Check status again
          </button>
        </>
      )}
    </main>
  );
}
