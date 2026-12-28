// Connection status (qc6.connectivity): is the database answering, and which operations are paused because it
// wasn't? Fed by GET /api/v2/system/connection, which answers even while the database is away (it reads the
// workers' local status files), and nudged by api.ts whenever a request comes back 503 DATABASE_UNAVAILABLE or
// can't reach the server at all. Polling is gentle: every 30 s when all is well, and while there is trouble a bounded
// backoff with jitter (2, 4, 8, 16, then every 30 s), never a tight loop.
import { create } from "zustand";

export type OpState = "RUNNING" | "PAUSED_CONNECTION_LOST" | "RECONNECTING" | "RESUMING" | "COMPLETED" | "FAILED";

export interface PausedOperation {
  state: OpState;
  connection: string | null;                 // postgresql | sqlite_working | internal
  operation: { kind?: string; id?: number; name?: string; run_id?: number; site?: string } | null;
  reason: string | null;
  paused_at: string | null;
  checkpoint: { pages_done?: number; pages_total?: number; pages_failed?: number; pages_pending?: number;
                stages_done?: string[]; stage?: string } | null;
  attempts: number | null;
  next_attempt_at: string | null;
  window_exceeded: boolean | null;
  updated_at: string | null;
}

export interface ConnectionStatus {
  database: "ok" | "unavailable";
  checked_at: string;
  operations: PausedOperation[];
  details_shown: boolean;
}

/** Where the connection stands, as the screens show it. "server" = the QC web app itself can't be reached. */
export type Phase = "ok" | "lost" | "server" | "restored";

type ConnState = {
  phase: Phase;
  status: ConnectionStatus | null;
  since: string | null;                      // when this outage was first seen here
  troubleCount: number;                      // checks that found trouble in a row (drives the backoff)
  restoredCount: number;                     // outages recovered from while this page was open (re-open live streams)
  report: (s: ConnectionStatus | null, serverDown?: boolean) => void;
  trouble: (kind: "database" | "server") => void;
  settle: () => void;                        // "restored" shown long enough: back to ok
};

export const useConnection = create<ConnState>((set, get) => ({
  phase: "ok",
  status: null,
  since: null,
  troubleCount: 0,
  restoredCount: 0,
  report: (s, serverDown) => {
    const was = get().phase;
    if (serverDown || !s) {
      set({ phase: "server", since: get().since || new Date().toISOString(), troubleCount: get().troubleCount + 1 });
      return;
    }
    const paused = s.operations.some((o) => o.state !== "RUNNING" && o.state !== "COMPLETED");
    if (s.database === "unavailable" || paused) {
      set({ phase: "lost", status: s, since: get().since || new Date().toISOString(), troubleCount: get().troubleCount + 1 });
      return;
    }
    const back = was === "lost" || was === "server";
    set({ phase: back || was === "restored" ? "restored" : "ok", status: s,
          since: was === "ok" ? null : get().since, troubleCount: 0, restoredCount: get().restoredCount + (back ? 1 : 0) });
  },
  trouble: (kind) => {
    if (get().phase === "ok" || get().phase === "restored")
      set({ phase: kind === "server" ? "server" : "lost", since: new Date().toISOString() });
    poke();
  },
  settle: () => { if (get().phase === "restored") set({ phase: "ok", since: null }); },
}));

/** The delay before the next status check: 30 s when all is well; with trouble 2, 4, 8, 16, then 30 s, with jitter. */
export function nextDelay(troubleCount: number, rnd: () => number = Math.random): number {
  if (troubleCount <= 0) return 30_000;
  const d = Math.min(30_000, 2_000 * 2 ** (troubleCount - 1));
  return Math.round(d / 2 + rnd() * (d / 2));
}

let timer: ReturnType<typeof setTimeout> | null = null;
let inFlight = false;
let started = false;

export async function checkNow(): Promise<void> {
  if (inFlight) return;
  inFlight = true;
  try {
    const r = await fetch("/api/v2/system/connection", { headers: { "X-QC-Requested-With": "qc6" }, cache: "no-store" });
    if (!r.ok) throw new Error(String(r.status));
    useConnection.getState().report((await r.json()) as ConnectionStatus);
  } catch {
    useConnection.getState().report(null, true);
  } finally {
    inFlight = false;
    schedule();
  }
}

function schedule(): void {
  if (!started) return;
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => void checkNow(), nextDelay(useConnection.getState().troubleCount));
}

/** A request just failed for a connection reason: check soon (once; repeated nudges don't stack up requests). */
function poke(): void {
  if (!started || inFlight) return;
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => void checkNow(), 1_000);
}

export function startConnectionWatch(): () => void {
  if (started) return () => undefined;
  started = true;
  void checkNow();
  return () => { started = false; if (timer) clearTimeout(timer); timer = null; };
}

/** api.ts calls this for every failed request: a 503 with code DATABASE_UNAVAILABLE, or no answer at all. */
export function noteRequestFailure(status: number | null, code?: string): void {
  if (status === null) useConnection.getState().trouble("server");
  else if (status === 503 && code === "DATABASE_UNAVAILABLE") useConnection.getState().trouble("database");
}

/** The paused-for-connection entry of a check, if the status board has one (the Live screen shows it instead of "running"). */
export function pausedCheck(status: ConnectionStatus | null, runId: number | undefined): PausedOperation | null {
  if (!status || runId === undefined) return null;
  return status.operations.find((o) => (o.operation?.kind === "check" && o.operation?.id === runId)
    || (o.operation?.run_id === runId && o.operation?.kind === "check")) || null;
}

export const STATE_TEXT: Record<OpState, string> = {
  RUNNING: "Running",
  PAUSED_CONNECTION_LOST: "Paused: connection lost",
  RECONNECTING: "Reconnecting",
  RESUMING: "Resuming",
  COMPLETED: "Completed",
  FAILED: "Failed",
};
