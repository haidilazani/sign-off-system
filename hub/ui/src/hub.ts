// The page's only link to the hub, and everything it knows. Documents and web pages can be hostile, so text is
// cleaned once, here, and React shows it as text only. The session token and all content stay in memory:
// locking, or losing the hub, drops them.
import { useSyncExternalStore } from "react";

export type SubsystemName = "guidelines" | "extraction" | "reports" | "research";
export type Screen = "dashboard" | "documents" | SubsystemName | "account";

export interface Subsystem { name: SubsystemName; label: string; state: string; queued: number; detail: string }
export interface StoredFile { id: string; name: string }
export interface Value { name: string; value: string; unit: string }
export interface Result {
  project_name: string; report_date: string; doc_type: string; confidence: string; flags: string;
  values: Value[]; report_note: string;
}
export interface Doc {
  id: string; name: string; size: number; uploaded: number; indexed: boolean;
  extraction: "OK" | "FLAGGED" | "ERROR" | null; report: "Final" | "Needs review" | "FAILED" | null;
  working: SubsystemName[]; failed: SubsystemName[]; files: StoredFile[]; result: Result | null;
}
export interface Message {
  id: string; role: "user" | "hub" | "subsystem"; source: SubsystemName | null; topic: "question" | "research" | "document";
  kind: "info" | "answer" | "warning" | "error"; text: string; created: number; files: StoredFile[];
}
export interface Prospect {
  id: string; url: string; created: number; row: Record<string, string>; skipped: { url: string; reason: string }[];
}
export interface Overview {
  hub: { account: string; sandbox: boolean; research_internet: boolean; audit_ok: boolean; idle_lock_minutes: number; damaged: number };
  model: { configured: boolean; name: string };
  subsystems: Subsystem[]; documents: Doc[]; messages: Message[]; prospects: Prospect[];
}
export interface Upload { id: number; name: string; state: "waiting" | "uploading" | "failed"; error: string; file: File | null }
export interface Notice { id: number; text: string; tone: "warning" | "danger" }
export type Gate = "connecting" | "nokey" | "offline" | "create" | "signin" | "open";

interface State {
  gate: Gate; note: string; minPassword: number;
  data: Overview | null; connection: string; notices: Notice[]; uploads: Upload[];
  screen: Screen; selected: string; // the document shown in Extraction and Reports
}

export const MAX_PDF = 20 * 1024 * 1024;
export const MAX_QUESTION = 2000;
const POLL_MS = 2000;
const CLOSED = { data: null, connection: "", notices: [], uploads: [], screen: "dashboard" as Screen, selected: "" };

let state: State = { gate: "connecting", note: "", minPassword: 10, ...CLOSED };
let session: AbortController | null = null; // of the open workspace; null when locked
let token = "";
let timer = 0;
let pollNo = 0;
let failures = 0;
let nextId = 0;
let lastReply = "";

const listeners = new Set<() => void>();
function set(patch: Partial<State>) {
  state = { ...state, ...patch };
  for (const listener of listeners) listener();
}
const subscribe = (listener: () => void) => {
  listeners.add(listener);
  return () => void listeners.delete(listener);
};
export const useHub = () => useSyncExternalStore(subscribe, () => state);

// ---------- requests

// Direction-override characters can make "exe.pdf" read as something else.
const HIDDEN = /[\u200e\u200f\u061c\u202a-\u202e\u2066-\u2069]/g;
const parse = (text: string) => JSON.parse(text, (_, v) => (typeof v === "string" ? v.replace(HIDDEN, "") : v));

export class ApiError extends Error {
  // status 0: the hub could not be reached
  constructor(message: string, readonly status = 0, readonly wait = 0) { super(message); }
}
class Ended extends Error {} // the workspace closed while a request was running

interface Options { json?: unknown; body?: Blob; headers?: Record<string, string>; signal?: AbortSignal }

async function request(method: string, path: string, { json, body, headers = {}, signal }: Options = {}): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(path, {
      method, signal, cache: "no-store", redirect: "error",
      headers: json === undefined ? headers : { ...headers, "Content-Type": "application/json" },
      body: json === undefined ? body : JSON.stringify(json),
    });
  } catch {
    throw new ApiError("The hub is not answering. Check that it is still running.");
  }
  if (response.ok) return response;
  const data = await response.json().catch(() => ({}));
  const text = typeof data?.error === "string" ? data.error : `The hub refused this request (${response.status}).`;
  throw new ApiError(text, response.status, Math.ceil(Number(data?.wait_s) || 0));
}

async function api<T>(method: string, path: string, options: Options, read: (r: Response) => Promise<T>): Promise<T> {
  const mine = session;
  if (!mine) throw new Ended();
  const signal = options.signal ? AbortSignal.any([mine.signal, options.signal]) : mine.signal;
  try {
    const result = await read(await request(method, path, {
      ...options, signal, headers: { ...options.headers, "X-Session-Token": token },
    }));
    if (session !== mine) throw new Ended();
    return result;
  } catch (error) {
    if (session !== mine) throw new Ended();
    if (error instanceof ApiError && error.status === 401) {
      close();
      start("The vault is locked or this session has ended. Sign in to continue.");
      throw new Ended();
    }
    throw error instanceof ApiError ? error : new ApiError("The hub's answer could not be read.");
  }
}
const send = (method: string, path: string, options: Options = {}) => api(method, path, options, async () => {});

// ---------- signing in

// The terminal prints the address with this key, so no other program can claim or lock out the vault.
function launchKey(): string {
  const key = new URLSearchParams(location.hash.slice(1)).get("key") ?? "";
  return /^[!-~]+$/.test(key) ? key : "";
}

export async function start(note = "") {
  clearTimeout(timer);
  if (!launchKey()) return set({ gate: "nokey" });
  let reply;
  try {
    reply = await (await request("GET", "/api/state", { signal: AbortSignal.timeout(10000) })).json();
  } catch {
    set({ gate: "offline" });
    timer = window.setTimeout(() => start(note), 3000);
    return;
  }
  if (reply.vault === "unlocked" && !note) {
    note = "The hub is still open. A reloaded or new page needs your password again, and signing in here ends any other session.";
  }
  set({ gate: reply.vault === "none" ? "create" : "signin", note, minPassword: reply.min_password });
}

/** Creates the owner account or signs in. Throws an ApiError the form can show. */
export async function enter(how: "create" | "unlock", username: string, password: string) {
  let reply;
  try {
    reply = await (await request("POST", `/api/vault/${how}`, {
      json: { username, password }, headers: { "X-Launch-Key": launchKey() },
    })).json();
  } catch (error) {
    if (error instanceof ApiError && error.status === 403) return set({ gate: "nokey" });
    throw error;
  }
  close();
  session = new AbortController();
  token = reply.token;
  set({ gate: "open", note: "" });
  if (reply.failed_attempts > 0) {
    notice(`${plural(reply.failed_attempts, "failed sign-in")} since you last signed in. If that was not you, someone else may have used this computer.`, "warning");
  }
  poll();
}

function close() {
  clearTimeout(timer);
  session?.abort();
  session = null;
  token = lastReply = "";
  failures = 0;
  pollNo++;
  set({ gate: "connecting", ...CLOSED });
}

export async function lock() {
  const headers = { "X-Session-Token": token };
  close();
  let note = "Locked.";
  try {
    await request("POST", "/api/lock", { headers, signal: AbortSignal.timeout(15000) });
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 401) note = "The hub did not confirm the lock. Stop the hub program to be sure.";
  }
  set({ gate: "signin", note });
}

// ---------- staying up to date

async function poll() {
  clearTimeout(timer);
  const mine = ++pollNo; // a reply that started before a newer request is out of date
  let text = "", problem = "";
  try {
    text = await api("GET", "/api/overview", { signal: AbortSignal.timeout(10000) }, (r) => r.text());
    failures = 0;
  } catch (error) {
    if (error instanceof Ended || mine !== pollNo) return;
    problem = (error as ApiError).message;
    if ((error as ApiError).status === 0 && ++failures >= 5) {
      close(); // the hub is gone, so nothing would ever lock this page: drop the data
      return start();
    }
  }
  if (mine !== pollNo) return;
  timer = window.setTimeout(poll, POLL_MS);
  if (text && text !== lastReply) {
    lastReply = text;
    set({ data: parse(text), connection: "" });
  } else if (problem !== state.connection) {
    set({ connection: problem });
  }
}

export function notice(text: string, tone: Notice["tone"] = "danger") {
  set({ notices: [...state.notices, { id: ++nextId, text, tone }] });
}
export const dismiss = (id: number) => set({ notices: state.notices.filter((n) => n.id !== id) });

/** Runs a button's request and refreshes. Problems become a notice; true when it worked. */
async function act(work: () => Promise<unknown>): Promise<boolean> {
  try {
    await work();
    await poll();
    return true;
  } catch (error) {
    if (!(error instanceof Ended)) notice((error as Error).message);
    return false;
  }
}

// ---------- what the person can do

export const go = (screen: Screen, selected = state.selected) => set({ screen, selected });

const doc = (id: string) => `/api/documents/${encodeURIComponent(id)}`;
export const setRunning = (name: SubsystemName, on: boolean) => act(() => send("POST", `/api/subsystems/${name}/${on ? "start" : "stop"}`));
export const retry = (id: string) => act(() => send("POST", `${doc(id)}/retry`));
export const removeDocument = (id: string) => act(() => send("DELETE", doc(id)));
export const clearMessages = () => act(() => send("DELETE", "/api/messages"));
export const removeDamaged = () => act(() => send("DELETE", "/api/damaged"));

/** These three belong to forms, which show the problem themselves. Returns "" when it worked. */
async function submit(path: string, json: unknown): Promise<{ problem: string; wait: number }> {
  try {
    await send("POST", path, { json });
    poll();
    return { problem: "", wait: 0 };
  } catch (error) {
    return error instanceof ApiError ? { problem: error.message, wait: error.wait } : { problem: "", wait: 0 };
  }
}
export const ask = (question: string) => submit("/api/ask", { question });
export const research = (url: string) => submit("/api/research", { url });
export const changePassword = (current: string, next: string) => submit("/api/account/password", { current, new: next });

/** A plain link cannot send the session token, and the token must never be in an address. */
export const download = (id: string, name: string) => act(async () => {
  const blob = await api("GET", `/api/files/${encodeURIComponent(id)}`, {}, (r) => r.blob());
  // A neutral type, so the browser never displays the file as a page of this site
  const url = URL.createObjectURL(new Blob([blob], { type: "application/octet-stream" }));
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 10000); // some browsers read it after click() returns
});

// ---------- uploads, one at a time

const patchUpload = (id: number, patch: Partial<Upload>) =>
  set({ uploads: state.uploads.map((u) => (u.id === id ? { ...u, ...patch } : u)) });
export const dismissUpload = (id: number) => set({ uploads: state.uploads.filter((u) => u.id !== id) });

export function addFiles(files: File[]) {
  if (!session || !files.length) return;
  const added = files.map((file): Upload => ({ id: ++nextId, name: file.name.replace(HIDDEN, ""), state: "waiting", error: "", file }));
  set({ uploads: [...state.uploads, ...added], screen: "documents" });
  uploadNext();
}

async function uploadNext() {
  if (state.uploads.some((u) => u.state === "uploading")) return;
  const next = state.uploads.find((u) => u.state === "waiting");
  if (!next?.file) return;
  const { id, file } = next;
  patchUpload(id, { state: "uploading" });
  try {
    if (file.size > MAX_PDF) throw new ApiError(`This file is ${size(file.size)}. The limit is 20 MB.`);
    const head = await file.slice(0, 5).text().catch(() => {
      throw new ApiError("This could not be read. Folders cannot be uploaded.");
    });
    if (head !== "%PDF-") throw new ApiError("This is not a PDF file.");
    await send("POST", "/api/documents", {
      body: file,
      headers: { "Content-Type": "application/pdf", "X-File-Name": encodeURIComponent(file.name.replace(/\p{Surrogate}/gu, "_")) },
    });
    dismissUpload(id);
    poll();
  } catch (error) {
    if (error instanceof Ended) return;
    patchUpload(id, { state: "failed", error: (error as Error).message, file: null });
  }
  uploadNext();
}

// ---------- wording

export const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
export const size = (bytes: number) =>
  bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`;

// ---------- the page itself

// A page restored from the browser's back/forward memory could show data from before a lock.
window.addEventListener("pagehide", close);
window.addEventListener("pageshow", (event) => event.persisted && start());
// Pasting the printed address into this tab changes only the part after #, which does not reload the page.
window.addEventListener("hashchange", () => !session && start());
