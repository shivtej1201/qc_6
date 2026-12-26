import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/* Loading, empty and partial states (R1). Every screen shows one of these instead of a blank area. */

/** Grey placeholder blocks while data loads. Hidden from screen readers, which hear `label` once instead. */
export function Skeleton({ lines = 3, label = "Loading…", className }: { lines?: number; label?: string; className?: string }) {
  return (
    <div className={cn("skeleton", className)} role="status">
      <span className="sr-only">{label}</span>
      {Array.from({ length: lines }, (_, i) => <span key={i} className="skeleton-line" aria-hidden="true" style={{ width: `${92 - (i % 3) * 17}%` }} />)}
    </div>
  );
}

/** Nothing to show yet: say why, and offer the one action that changes it. */
export function EmptyState({ title, children, action, className }: { title: string; children?: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <div className={cn("panel empty-state", className)}>
      <p className="empty-title">{title}</p>
      {children && <div className="empty-body">{children}</div>}
      {action && <div className="empty-action">{action}</div>}
    </div>
  );
}

/** Some of the data is missing or incomplete: say what, so a partial figure is never read as complete. */
export function PartialNotice({ children }: { children: ReactNode }) {
  return <p className="panel notice partial" role="note">{children}</p>;
}

/** A screen that needs a finished check, before there is one: its own heading, why it's empty, and how to change that. */
export function NoCheckYet({ title, text = "This appears after the first check of this site." }: { title: string; text?: string }) {
  return (
    <div className="view">
      <div className="head"><div><h1>{title}</h1></div></div>
      <EmptyState title="No check yet" action={<a className="btn primary" href="#/start">Start a check</a>}>{text}</EmptyState>
    </div>
  );
}

/** Charts over checks (DESIGN.md §5): with fewer than 2 checks there is no trend to draw, so a chart shows the figure
    it has and this sentence instead of a one-bar or one-point chart. Every chart over checks uses this, not its own text. */
export const TREND_PENDING = "The trend appears after the next check.";
export function TrendPending({ figure }: { figure?: ReactNode }) {
  return <p className="empty trend-pending">{figure ? <>{figure} </> : null}<span>{TREND_PENDING}</span></p>;
}
