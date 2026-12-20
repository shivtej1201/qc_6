import type { ReactNode } from "react";
import { cn } from "../../lib/utils";

/* Layout primitives (R1): page header, panels, stat tiles. They render the existing .head / .panel / .kpi
   classes so screens move onto them without a visual change. */

export type Crumb = { label: string; href?: string };

export function Breadcrumbs({ items }: { items: Crumb[] }) {
  if (!items.length) return null;
  return (
    <nav className="crumbs" aria-label="Breadcrumb">
      <ol>
        {items.map((c, i) => {
          const last = i === items.length - 1;
          return (
            <li key={`${i}-${c.label}`}>
              {c.href && !last ? <a href={c.href}>{c.label}</a> : <span aria-current={last ? "page" : undefined}>{c.label}</span>}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

export function PageHeader({ title, lede, actions, className }: { title: string; lede?: ReactNode; actions?: ReactNode; className?: string }) {
  return (
    <div className={cn("head", className)}>
      <div>
        <h1>{title}</h1>
        {lede && <p className="lede">{lede}</p>}
      </div>
      {actions && <div className="head-actions">{actions}</div>}
    </div>
  );
}

export function Panel({ title, actions, children, className, labelledBy }: {
  title?: string; actions?: ReactNode; children: ReactNode; className?: string; labelledBy?: string }) {
  const id = labelledBy || (title ? `p-${title.toLowerCase().replace(/[^a-z0-9]+/g, "-")}` : undefined);
  return (
    <section className={cn("panel", className)} aria-labelledby={title ? id : undefined}>
      {(title || actions) && (
        <div className="panel-head">
          {title && <h2 className="section-label" id={id}>{title}</h2>}
          {actions}
        </div>
      )}
      {children}
    </section>
  );
}

/** One figure with its label. `value` null means "not available": shown as a dash with the reason, never as 0. */
export function Stat({ label, value, unit, delta, missing, href }: {
  label: string; value: number | string | null; unit?: string; delta?: { text: string; good?: boolean | null }; missing?: string; href?: string }) {
  const body = (
    <>
      <span className="stat-label">{label}</span>
      {value === null || value === undefined
        ? <b className="stat-value na" title={missing}>—<span className="sr-only">{missing ? `not available: ${missing}` : "not available"}</span></b>
        : <b className="stat-value">{typeof value === "number" ? value.toLocaleString("en-IN") : value}{unit && <small>{unit}</small>}</b>}
      {delta && <span className={cn("stat-delta", delta.good === true && "up", delta.good === false && "down")}>{delta.text}</span>}
    </>
  );
  return href ? <a className="stat" href={href}>{body}</a> : <div className="stat">{body}</div>;
}
