"use client";
import { useCallback, useEffect, useState } from "react";
import {
  ArrowUpRight,
  AudioLines,
  ChevronRight,
  LayoutGrid,
  List,
  Music2,
  Plus,
  Search,
  Trash2,
} from "lucide-react";
import {
  capabilities,
  library,
  song,
  time,
  useJobs,
  useLoad,
  version,
  type Capabilities,
  type Detail,
  type Song,
} from "./api";
import { Dialog, Loading } from "./components";
import { Cover } from "./cover";
import { DeleteSong } from "./deletion";
import { Generation, Import } from "./import";
import { JobView } from "./job";
import { isActive, JobsError, JobsView, SongJob } from "./jobs";
import { Player } from "./player";

function Library({
  open,
  config,
  jobs,
}: {
  open: () => void;
  config: Capabilities;
  jobs: ReturnType<typeof useJobs>;
}) {
  const request = useLoad(library);
  const [query, search] = useState("");
  const [grid, setGrid] = useState(true);
  const [deleting, showDeletion] = useState<Song>();
  const songs = request.data;
  if (!songs) return <Loading {...request} />;
  const filtered = songs.filter((s) =>
    s.title.toLowerCase().includes(query.trim().toLowerCase()),
  );
  return (
    <main className="library wrap">
      <div className="library-head">
        <h1>Library</h1>
        {songs.length > 0 && (
          <div className="tools">
            <label className="search">
              <Search size={18} />
              <input
                type="search"
                value={query}
                onChange={(e) => search(e.target.value)}
                placeholder="Search songs"
                aria-label="Search songs"
              />
            </label>
            <div className="switch">
              <button
                aria-label="Grid view"
                aria-pressed={grid}
                onClick={() => setGrid(true)}
              >
                <LayoutGrid />
              </button>
              <button
                aria-label="List view"
                aria-pressed={!grid}
                onClick={() => setGrid(false)}
              >
                <List />
              </button>
            </div>
          </div>
        )}
      </div>
      {!songs.length ? (
        <div className="empty">
          <AudioLines size={52} />
          <h2>Start your repertoire</h2>
          <p>Bring in a recording or a saved guitar arrangement.</p>
          <button className="primary" onClick={open}>
            <Plus />
            Import your first song
          </button>
        </div>
      ) : !filtered.length ? (
        <div className="empty">
          <p>No songs match your search.</p>
          <button className="outline-btn" onClick={() => search("")}>
            Clear search
          </button>
        </div>
      ) : (
        <div className={grid ? "sleeves" : "rows"}>
          {filtered.map((s) => (
            <div className="record-item" key={s.id}>
              <a className="record" href={"#song/" + s.id}>
                <div className="art">
                  <Cover song={s.title} />
                </div>
                <div className="record-info">
                  <h2>{s.title}</h2>
                  <p>
                    {s.version_count
                      ? s.version_count +
                        " arrangement" +
                        (s.version_count === 1 ? "" : "s")
                      : "Source only"}
                    <span>·</span>
                    {time(s.duration_seconds)}
                  </p>
                </div>
                <span className="go">
                  <ArrowUpRight />
                </span>
              </a>
              {config.imports && (
                <button
                  className="icon library-delete"
                  aria-label={"Delete " + s.title}
                  title={"Delete " + s.title}
                  onClick={() => showDeletion(s)}
                >
                  <Trash2 />
                </button>
              )}
            </div>
          ))}
        </div>
      )}
      {deleting && (
        <DeleteSong
          detail={deleting}
          jobs={jobs}
          canCancel={config.models.length > 0}
          close={() => showDeletion(undefined)}
          deleted={() => {
            request.update((songs) =>
              songs?.filter((song) => song.id !== deleting.id),
            );
            showDeletion(undefined);
          }}
        />
      )}
    </main>
  );
}

function SongView({
  id,
  selected,
  config,
  arrange = false,
  jobs,
}: {
  id: string;
  selected?: string;
  config: Capabilities;
  arrange?: boolean;
  jobs: ReturnType<typeof useJobs>;
}) {
  const latestJob = jobs.data?.find((job) => job.song_id === id);
  const completedVersion =
    latestJob?.status === "completed" ? latestJob.song_version_id : undefined;
  const request = useLoad(
    useCallback(
      (signal: AbortSignal) => song(id, signal),
      [id, completedVersion],
    ),
  );
  const [generating, generate] = useState(arrange && config.models.length > 0);
  const [deleting, showDeletion] = useState(false);
  const [initialVersion, setInitialVersion] = useState<string>();
  const detail = request.data;
  const current = selected ?? initialVersion ?? detail?.versions.at(-1)?.id;
  const active = latestJob && isActive(latestJob);
  useEffect(() => {
    if (current && !selected) {
      setInitialVersion(current);
      history.replaceState(history.state, "", "#song/" + id + "/" + current);
    }
  }, [current, id, selected]);
  if (!detail) return <Loading {...request} />;
  const newArrangement =
    config.models.length > 0 && !active ? (
      <button className="outline-btn" onClick={() => generate(true)}>
        <Plus />
        New arrangement
      </button>
    ) : null;
  const action = (
    <>
      {newArrangement}
      {config.imports && (
        <button
          className="outline-btn danger"
          onClick={() => showDeletion(true)}
        >
          <Trash2 />
          Delete song
        </button>
      )}
    </>
  );
  const currentIndex = detail.versions.findIndex((v) => v.id === current);
  const completedIndex = detail.versions.findIndex(
    (v) => v.id === completedVersion,
  );
  const hasArrangement = currentIndex >= 0;
  const notice = (
    <>
      {jobs.error && <JobsError retry={jobs.retry} />}
      {latestJob &&
        (latestJob.status !== "completed" || completedIndex > currentIndex) && (
          <SongJob job={latestJob} hasArrangement={hasArrangement} />
        )}
    </>
  );
  return (
    <>
      {hasArrangement ? (
        <Arrangement
          key={current}
          id={current!}
          detail={detail}
          action={action}
          notice={<div className="wrap">{notice}</div>}
        />
      ) : (
        <div className="empty wrap">
          <Music2 />
          <h2>{detail.title}</h2>
          {selected ? (
            <a href={"#song/" + id}>
              Open the latest version <ChevronRight />
            </a>
          ) : (
            !latestJob && (
              <p>
                Source saved.{" "}
                {jobs.error
                  ? "Job status is unavailable."
                  : !jobs.data
                    ? "Checking arrangement jobs…"
                    : newArrangement
                      ? "Create your first arrangement."
                      : "Arrangement generation is disabled on this server. Enable a generation model to turn this recording into a guitar part."}
              </p>
            )
          )}
          {notice}
          <div className="song-tools">{action}</div>
        </div>
      )}
      {generating && (
        <Dialog
          title="New arrangement"
          close={() => {
            generate(false);
            if (arrange) location.hash = "song/" + id;
          }}
        >
          <Generation
            detail={detail}
            models={config.models}
            offline={config.offline_fixture}
          />
        </Dialog>
      )}
      {deleting && (
        <DeleteSong
          detail={detail}
          jobs={jobs}
          canCancel={config.models.length > 0}
          close={() => showDeletion(false)}
          deleted={() => {
            location.hash = "";
          }}
        />
      )}
    </>
  );
}
function Arrangement({
  id,
  detail,
  action,
  notice,
}: {
  id: string;
  detail: Detail;
  action: React.ReactNode;
  notice: React.ReactNode;
}) {
  const request = useLoad(
    useCallback((signal: AbortSignal) => version(id, signal), [id]),
  );
  return request.data ? (
    <Player
      detail={detail}
      version={request.data}
      action={action}
      notice={notice}
    />
  ) : (
    <Loading {...request} />
  );
}

export default function Studio() {
  const [route, navigate] = useState<string>();
  const [show, modal] = useState(false);
  const config = useLoad(capabilities);
  const jobs = useJobs();
  const activeJobs = jobs.data?.filter(isActive).length ?? 0;
  useEffect(() => {
    const update = () => {
      navigate(location.hash.slice(1));
      modal(false);
      window.scrollTo(0, 0);
    };
    update();
    window.addEventListener("hashchange", update);
    return () => window.removeEventListener("hashchange", update);
  }, []);
  const match = route?.match(
    /^(song|job)\/([a-f0-9]{32})(?:\/([a-f0-9]{32}|arrange))?$/,
  );
  return (
    <>
      <header>
        <div className="wrap top">
          <a href="#" className="brand" aria-label="Raga Studio library">
            <svg
              width="36"
              height="36"
              viewBox="0 0 38 36"
              fill="none"
              stroke="currentColor"
              strokeLinecap="round"
              strokeWidth="3.7"
              aria-hidden="true"
            >
              <path d="M3 18v8m6-14v17m6-22v24m6-26v22m6-20v15m6-12v7" />
            </svg>
            Raga<span>Studio</span>
          </a>
          <nav className="studio-nav" aria-label="Studio">
            <a
              href="#"
              aria-current={!match && route !== "jobs" ? "page" : undefined}
            >
              Library
            </a>
            <a
              href="#jobs"
              aria-current={route === "jobs" ? "page" : undefined}
            >
              Jobs
              {activeJobs > 0 && (
                <span className="jobs-count">{activeJobs}</span>
              )}
            </a>
            <button className="primary" onClick={() => modal(true)}>
              <Plus />
              Import song
            </button>
          </nav>
        </div>
      </header>
      {config.data?.offline_fixture && (
        <aside className="demo-banner" aria-label="Demo environment">
          <div className="wrap">
            <strong>Demo environment</strong>
            <span>
              Synthetic examples · Simulated generation · Separate library
            </span>
          </div>
        </aside>
      )}
      {route === undefined || !config.data ? (
        <Loading {...config} />
      ) : route === "jobs" ? (
        <JobsView request={jobs} />
      ) : match?.[1] === "job" ? (
        <JobView
          key={route}
          id={match[2]}
          offline={config.data.offline_fixture}
        />
      ) : match ? (
        <SongView
          key={route}
          id={match[2]}
          selected={match[3] === "arrange" ? undefined : match[3]}
          arrange={match[3] === "arrange"}
          config={config.data}
          jobs={jobs}
        />
      ) : (
        <Library open={() => modal(true)} config={config.data} jobs={jobs} />
      )}
      {show && config.data && (
        <Dialog title="Import song" close={() => modal(false)}>
          {config.data.imports ? (
            <Import generation={config.data.models.length > 0} />
          ) : (
            <p>
              Read-only library. Restart the Studio server with{" "}
              <code>--allow-imports</code> to add songs.
            </p>
          )}
        </Dialog>
      )}
    </>
  );
}
