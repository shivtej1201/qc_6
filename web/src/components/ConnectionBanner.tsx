// The banner above every screen while QC's connection to its database is lost (and briefly once it is back).
// It says what is paused, since when, how far it got, how reconnecting is going, and that it resumes by itself:
// there is no Resume button for a lost connection, because none is needed.
import { useEffect } from "react";
import { STATE_TEXT, startConnectionWatch, useConnection, type PausedOperation } from "../connection";
import { StatusBadge } from "./ui";

const CONNECTION: Record<string, string> = {
  postgresql: "the database (PostgreSQL)",
  sqlite_working: "the check's working file",
  internal: "QC's own services",
};

function clock(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function opName(o: PausedOperation): string {
  const op = o.operation || {};
  if (op.name) return op.name;
  if (op.kind === "check" && op.id !== undefined) return `Check #${op.id}`;
  if (op.kind === "report" && op.id !== undefined) return `Report #${op.id}`;
  return "QC's worker";
}

function progressText(o: PausedOperation): string | null {
  const c = o.checkpoint;
  if (!c) return null;
  if (c.pages_total) {
    const left = Math.max(0, c.pages_total - (c.pages_done || 0));
    return `${(c.pages_done || 0).toLocaleString()} of ${c.pages_total.toLocaleString()} pages saved, ${left.toLocaleString()} to go`;
  }
  if (c.pages_done) return `${c.pages_done.toLocaleString()} pages saved`;
  if (c.stages_done && c.stages_done.length) return `finished so far: ${c.stages_done.join(", ")}`;
  return null;
}

export function OperationLine({ o }: { o: PausedOperation }) {
  const bits = [
    o.paused_at && `paused at ${clock(o.paused_at)}`,
    progressText(o),
    o.attempts ? `reconnection attempt ${o.attempts}` : null,
    o.next_attempt_at && o.state === "RECONNECTING" ? `next try at ${clock(o.next_attempt_at)}` : null,
    o.connection && `lost: ${CONNECTION[o.connection] || o.connection}`,
  ].filter(Boolean) as string[];
  return (
    <li className="conn-op" data-state={o.state}>
      <StatusBadge tone={o.state === "RESUMING" ? "run" : "warn"} label={STATE_TEXT[o.state] || o.state} />
      <b>{opName(o)}</b>
      {o.operation?.id !== undefined && o.operation?.kind && <span className="conn-id">({o.operation.kind} id {o.operation.id})</span>}
      <span className="conn-facts">{bits.join(" · ")}</span>
      {o.reason && <span className="conn-reason">Reason: {o.reason}</span>}
      {o.window_exceeded && (
        <span className="conn-long">The database has been away for a long time. QC keeps it paused and tries about once a
          minute; check that PostgreSQL is running. Nothing is marked failed.</span>
      )}
    </li>
  );
}

export function ConnectionBanner({ onRestored }: { onRestored?: () => void }) {
  const { phase, status, since, settle } = useConnection();
  useEffect(() => startConnectionWatch(), []);
  useEffect(() => {
    if (phase !== "restored") return;
    onRestored?.();                                    // fetch the screen's figures again, now that they can be read
    const t = setTimeout(settle, 6000);
    return () => clearTimeout(t);
  }, [phase]);                                         // eslint-disable-line react-hooks/exhaustive-deps
  if (phase === "ok") return null;
  const ops = (status?.operations || []).filter((o) => o.state !== "RUNNING" && o.state !== "COMPLETED");
  if (phase === "restored") {
    return (
      <section className="conn-banner restored" role="status" aria-live="polite" aria-label="Connection status">
        <p className="conn-title"><StatusBadge tone="pass" label="Connection restored" />Connection restored. Paused work is
          resuming automatically from where it stopped.</p>
      </section>
    );
  }
  if (phase === "server") {
    return (
      <section className="conn-banner" role="status" aria-live="polite" aria-label="Connection status">
        <p className="conn-title"><StatusBadge tone="warn" label="Can't reach QC" />This page can't reach the QC web app
          {since ? ` (since ${clock(since)})` : ""}.</p>
        <p className="conn-body">QC may have been stopped or restarted. This page keeps trying and carries on when it answers;
          a check in progress is paused, not lost.</p>
      </section>
    );
  }
  const dbDown = status?.database === "unavailable";
  return (
    <section className="conn-banner" role="status" aria-live="polite" aria-label="Connection status">
      <p className="conn-title">
        <StatusBadge tone="warn" label={dbDown ? "Paused: connection lost" : "Reconnecting"} />
        {dbDown ? "QC lost its connection to the database" : "A QC worker lost its connection to the database"}
        {since ? ` (since ${clock(since)})` : ""}.
      </p>
      <p className="conn-body">Work in progress is paused and resumes automatically when the connection is back. Nothing
        already saved is lost, and there is nothing you need to press.</p>
      {ops.length > 0 && <ul className="conn-ops">{ops.map((o, i) => <OperationLine key={`${o.operation?.kind}-${o.operation?.id}-${i}`} o={o} />)}</ul>}
      {ops.length === 0 && status && !status.details_shown && (
        <p className="conn-body">Details of paused checks are shown on the computer QC runs on.</p>
      )}
    </section>
  );
}
