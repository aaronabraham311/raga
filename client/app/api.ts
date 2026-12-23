import { useEffect, useState } from "react";
import type { components, operations } from "../schema";

type Schema = components["schemas"];
export type Song = Schema["SongSummary"];
export type Detail = Schema["SongDetail"];
export type Version = Schema["SongVersion"];
export type Capabilities = Schema["StudioCapabilities"];
export type Job = Schema["Job"];
export type JobSummary = Schema["JobSummary"];
export type Submission = Schema["JobRequest"];
export type Preflight = Schema["GenerationPreflight"];

export function time(seconds: number, precise = false) {
  const ticks = Math.floor(seconds * 100);
  return (
    Math.floor(ticks / 6000) +
    ":" +
    String(Math.floor(ticks / 100) % 60).padStart(2, "0") +
    (precise ? "." + String(ticks % 100).padStart(2, "0") : "")
  );
}

async function request<T>(
  path: string,
  signal?: AbortSignal,
  body?: FormData | Submission | Schema["PreflightRequest"] | null,
  method?: "DELETE",
): Promise<T> {
  const post = body !== undefined;
  const mutation = post || method === "DELETE";
  const form = body instanceof FormData;
  const res = await fetch("/api/v1/" + path, {
    signal,
    cache: "no-store",
    method: method ?? (post ? "POST" : "GET"),
    headers: mutation
      ? {
          "X-Raga-Studio": "1",
          ...(!form && body ? { "Content-Type": "application/json" } : {}),
        }
      : {},
    body: form ? body : body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    if (
      (method === "DELETE" && (res.status === 409 || res.status === 503)) ||
      path.endsWith("/preflight") ||
      (path.endsWith("/jobs") && (res.status === 422 || res.status === 503))
    ) {
      const error: Schema["ApiError"] = await res.json();
      throw new Error(error.detail);
    }
    throw new Error(
      (
        {
          403: "Open Studio on localhost to continue.",
          404: "This item is no longer in your library.",
          405: "Imports are disabled on this server.",
          409: path.includes("jobs")
            ? "This request conflicts with existing work or unresolved billing. Check the existing job before submitting again."
            : "This item is active, missing or damaged. Check its jobs and saved files.",
          413: "Choose a smaller recording or arrangement.",
          422:
            path === "songs"
              ? "Check that the audio is playable, under 15 minutes and matches any arrangement files."
              : "Check your model and budget.",
          503: "Service unavailable. For audio conversion, check that FFmpeg is installed.",
        } as Record<number, string>
      )[res.status] ?? "Could not reach the local library.",
    );
  }
  if (res.status === 204) return undefined as T;
  return res.json();
}

export async function library(signal: AbortSignal) {
  const songs: Song[] = [];
  while (true) {
    const page = await request<Song[]>("songs?offset=" + songs.length, signal);
    songs.push(...page);
    if (page.length < 100) return songs.reverse();
  }
}

export const capabilities = (signal: AbortSignal) =>
  request<Capabilities>("capabilities", signal);
export const song = (id: string, signal: AbortSignal) =>
  request<Detail>("songs/" + id, signal);
export const version = (id: string, signal: AbortSignal) =>
  request<Version>("song-versions/" + id, signal);
export const startJob = (id: string, body: Submission) =>
  request<Job>("songs/" + id + "/jobs", undefined, body);
export const checkGeneration = (
  id: string,
  model: Submission["model"],
  signal: AbortSignal,
) => request<Preflight>("songs/" + id + "/preflight", signal, { model });
export const poll = (id: string, signal: AbortSignal) =>
  request<Job>("jobs/" + id, signal);
export const cancel = (id: string) =>
  request<Job>("jobs/" + id + "/cancel", undefined, null);
export const deleteSong = (id: string) =>
  request<void>("songs/" + id, undefined, undefined, "DELETE");

export function useJobs() {
  const [data, update] = useState<JobSummary[]>();
  const [error, fail] = useState("");
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function refresh() {
      try {
        const jobs: JobSummary[] = [];
        while (true) {
          const page = await request<JobSummary[]>(
            "jobs?offset=" + jobs.length,
            controller.signal,
          );
          jobs.push(...page);
          if (page.length < 100) break;
        }
        if (!controller.signal.aborted) {
          update(jobs);
          fail("");
        }
      } catch (error) {
        if (!controller.signal.aborted)
          fail(error instanceof Error ? error.message : "Could not load jobs.");
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(refresh, 3000);
      }
    }
    void refresh();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [attempt]);
  return { data, error, retry: () => retry((n) => n + 1) };
}

type Multipart =
  operations["uploadSong"]["requestBody"]["content"]["multipart/form-data"];
// The OpenAPI generator maps multipart binary fields to strings.
export function upload(files: {
  [K in keyof Multipart]: K extends "title" ? Multipart[K] : File;
}) {
  const body = new FormData();
  for (const [name, value] of Object.entries(files))
    if (value) body.append(name, value);
  return request<Detail>("songs", undefined, body);
}

export function useLoad<T>(load: (signal: AbortSignal) => Promise<T>) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState("");
  const [attempt, retry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setError("");
    load(signal)
      .then((value) => {
        if (!signal.aborted) setData(value);
      })
      .catch((e) => {
        if (!signal.aborted)
          setError(
            e instanceof TypeError
              ? "Check that the local Studio server is running."
              : e.message,
          );
      });
    return () => controller.abort();
  }, [load, attempt]);
  return { data, error, update: setData, retry: () => retry((n) => n + 1) };
}

export function watchJob(
  id: string,
  update: (job: Job) => void,
  fail: (message: string) => void,
) {
  const controller = new AbortController();
  const { signal } = controller;
  let timer: ReturnType<typeof setTimeout>;
  const stream =
    typeof EventSource === "undefined"
      ? null
      : new EventSource("/api/v1/jobs/" + id + "/events");

  function receive(job: Job) {
    if (signal.aborted) return false;
    update(job);
    if (job.status === "queued" || job.status === "running") return true;
    stream?.close();
    return false;
  }

  async function fallback() {
    stream?.close();
    try {
      if (receive(await poll(id, signal))) timer = setTimeout(fallback, 2000);
    } catch (error) {
      if (!signal.aborted)
        fail(
          error instanceof Error && !(error instanceof TypeError)
            ? error.message
            : "Updates paused. Check your local Studio server.",
        );
    }
  }

  if (stream) {
    stream.onmessage = (event) => receive(JSON.parse(event.data));
    stream.onerror = fallback;
  } else void fallback();

  return () => {
    controller.abort();
    clearTimeout(timer);
    stream?.close();
  };
}
