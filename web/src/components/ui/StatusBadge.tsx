import { cn } from "../../lib/utils";

/* Status shown the same way everywhere (R1): a word, a shape and a colour, never colour alone.
   The five SEO states keep their exact meaning from qc6/seo_status.py; nothing here maps one state to another. */
export type SeoStatus = "PASS" | "WARNING" | "FAIL" | "NOT_APPLICABLE" | "NOT_TESTED";
export type RunStatus = "queued" | "running" | "pausing" | "paused" | "cancelling" | "completed" | "failed" | "cancelled";

export const SEO_STATUS: Record<SeoStatus, { label: string; tone: Tone; help: string }> = {
  PASS: { label: "Pass", tone: "pass", help: "The checker ran on this page and found nothing" },
  WARNING: { label: "Warning", tone: "warn", help: "A medium or low problem was found" },
  FAIL: { label: "Fail", tone: "fail", help: "A critical or high problem was found" },
  NOT_APPLICABLE: { label: "Not applicable", tone: "na", help: "Nothing to judge on this page" },
  NOT_TESTED: { label: "Not tested", tone: "nt", help: "The check couldn't judge it; this is never a pass" },
};
export const RUN_STATUS: Record<RunStatus, { label: string; tone: Tone }> = {
  queued: { label: "Queued", tone: "nt" }, running: { label: "Running", tone: "run" }, pausing: { label: "Pausing", tone: "run" },
  paused: { label: "Paused", tone: "warn" }, cancelling: { label: "Stopping", tone: "run" }, completed: { label: "Completed", tone: "pass" }, failed: { label: "Failed", tone: "fail" },
  cancelled: { label: "Cancelled", tone: "na" },
};

export type Tone = "pass" | "warn" | "fail" | "na" | "nt" | "run" | "info";

/** A status pill. `reason` (e.g. why something is Not tested) is shown on hover and read after the label. */
export function StatusBadge({ tone, label, reason, className }: { tone: Tone; label: string; reason?: string; className?: string }) {
  return (
    <span className={cn("status", `status-${tone}`, className)} data-tone={tone} title={reason}>
      <span className="status-mark" aria-hidden="true" />
      {label}
      {reason && <span className="sr-only">: {reason}</span>}
    </span>
  );
}

export function SeoStatusBadge({ status, reason }: { status: SeoStatus; reason?: string }) {
  const s = SEO_STATUS[status];
  return <StatusBadge tone={s.tone} label={s.label} reason={reason || s.help} />;
}

export function RunStatusBadge({ status }: { status: string }) {
  const s = RUN_STATUS[status as RunStatus] || { label: status, tone: "info" as Tone };
  return <StatusBadge tone={s.tone} label={s.label} />;
}

/** An HTTP answer as a badge: 2xx pass, 3xx warn, 4xx/5xx fail, none "No answer". The code itself is the label. */
export function HttpStatus({ code }: { code: number | null | undefined }) {
  if (code === null || code === undefined || code === 0) return <StatusBadge tone="nt" label="No answer" />;
  const tone: Tone = code >= 400 ? "fail" : code >= 300 ? "warn" : code >= 200 ? "pass" : "info";
  return <StatusBadge tone={tone} label={String(code)} className="num" />;
}
