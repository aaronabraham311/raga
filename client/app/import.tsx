import { useEffect, useRef, useState } from "react";
import { CloudUpload, FileMusic } from "lucide-react";
import {
  checkGeneration,
  startJob,
  upload,
  type Detail,
  type Capabilities,
  type Preflight,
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
          location.hash =
            "song/" +
            detail.id +
            (generation && !detail.version_count ? "/arrange" : "");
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
          ? "Next, choose a model. Generation starts only after you confirm."
          : pair
            ? "Choose the JSON and guitar WAV for this recording."
            : "Generation isn’t enabled. Include a saved arrangement to practice now."}
      </p>
      {error && <p role="alert">{error}</p>}
      <button className="primary" disabled={!audio || busy || !title.trim()}>
        {busy ? "Preparing audio…" : "Save to library"}
      </button>
    </form>
  );
}

function modelKey(model: Capabilities["models"][number]) {
  return JSON.stringify([model.model_id, model.provider]);
}

function recommended(model: Capabilities["models"][number]) {
  return (
    model.model_id === "openai/gpt-6.3-astra" &&
    model.reasoning_effort === "low"
  );
}

export function Generation({
  detail,
  models,
  offline,
}: {
  offline?: boolean;
  detail: Detail;
  models: Capabilities["models"];
}) {
  const recommendedIndex = models.findIndex(recommended);
  const [index, select] = useState(Math.max(0, recommendedIndex));
  const [busy, working] = useState(false);
  const [error, fail] = useState("");
  const key = useRef("");
  const selected = models[index];
  const [attempt, retry] = useState(0);
  const [compatibility, checked] = useState<{
    index: number;
    result?: Preflight;
    error?: string;
  }>();
  const ready =
    compatibility?.index === index && compatibility.result?.compatible === true;
  useEffect(() => {
    const controller = new AbortController();
    checked(undefined);
    checkGeneration(detail.id, selected, controller.signal).then(
      (result) => {
        if (!controller.signal.aborted) checked({ index, result });
      },
      (error) => {
        if (!controller.signal.aborted)
          checked({ index, error: message(error) });
      },
    );
    return () => controller.abort();
  }, [detail.id, index, selected, attempt]);
  const choices = models.filter(
    (model, i) =>
      models.findIndex((m) => modelKey(m) === modelKey(model)) === i,
  );
  const efforts = models
    .map((model, i) => ({ model, index: i }))
    .filter(({ model }) => modelKey(model) === modelKey(selected));
  function choose(index: number) {
    select(index);
    key.current = "";
  }
  return (
    <form
      onSubmit={async (e) => {
        e.preventDefault();
        if (busy || !ready) return;
        working(true);
        fail("");
        key.current ||= crypto.randomUUID();
        try {
          const job = await startJob(detail.id, {
            request_id: key.current,
            model: models[index],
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
      <fieldset className="generation-model" disabled={busy}>
        <legend>Model and reasoning</legend>
        <div className="generation-choices">
          <label>
            Model
            <select
              aria-label="Model"
              value={modelKey(selected)}
              onChange={(e) => {
                const matches = models
                  .map((model, i) => ({ model, index: i }))
                  .filter(({ model }) => modelKey(model) === e.target.value);
                const next =
                  matches.find(
                    ({ model }) =>
                      model.reasoning_effort === selected.reasoning_effort,
                  ) ??
                  matches.find(
                    ({ model }) => model.reasoning_effort === "low",
                  ) ??
                  matches[0];
                choose(next.index);
              }}
            >
              {choices.map((model) => (
                <option key={modelKey(model)} value={modelKey(model)}>
                  {model.model_id === "openai/gpt-6.3-astra"
                    ? "Astra"
                    : model.model_id}
                  {model.provider ? " · " + model.provider : ""}
                </option>
              ))}
            </select>
          </label>
          <label>
            Reasoning
            <select
              aria-label="Reasoning"
              value={index}
              onChange={(e) => choose(+e.target.value)}
            >
              {efforts.map(({ model, index }) => (
                <option key={index} value={index}>
                  {model.reasoning_effort
                    ? model.reasoning_effort[0].toUpperCase() +
                      model.reasoning_effort.slice(1)
                    : "Model default"}
                </option>
              ))}
            </select>
          </label>
        </div>
        {recommendedIndex >= 0 && (
          <div className="generation-recommendation">
            <span>
              Astra · Low <small>Recommended</small>
            </span>
            {!recommended(selected) && (
              <button type="button" onClick={() => choose(recommendedIndex)}>
                Use recommended
              </button>
            )}
          </div>
        )}
      </fieldset>
      <div aria-label="Generation compatibility">
        {!compatibility || compatibility.index !== index ? (
          <p role="status">Checking model compatibility…</p>
        ) : (
          <>
            <p role={ready ? "status" : "alert"}>
              {compatibility.error ?? compatibility.result?.message}
            </p>
            {!ready && (
              <button type="button" onClick={() => retry(attempt + 1)}>
                Check again
              </button>
            )}
          </>
        )}
      </div>
      <p>
        {offline
          ? "Offline demo with simulated responses and a local guitar render. No uploads or charges."
          : "Generation sends audio to Modal and remote model providers via OpenRouter. Model and sandbox charges depend on usage, with no preset spending cap. Text-only progress summaries also use a lightweight model. Your saved arrangements stay available."}
      </p>
      <label className="check">
        <input type="checkbox" required />
        {offline
          ? "Use the offline demo."
          : "I approve remote processing and variable model and sandbox charges."}
      </label>
      {error && <p role="alert">{error}</p>}
      <button disabled={busy || !ready} className="primary">
        {busy
          ? "Submitting…"
          : detail.version_count
            ? "Generate new version"
            : "Generate arrangement"}
      </button>
    </form>
  );
}
