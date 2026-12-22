import { type HTMLAttributes, type ReactNode, useMemo, useState } from "react";
import { cn } from "../../lib/utils";
import { ErrorBox } from "../../ui";
import { EmptyState, Skeleton } from "./States";

/* The table primitive (R1). Deliberate responsive behaviour, not accidental overflow:
   - wider than 767 px: a normal table; it scrolls sideways inside its own box if the columns need it;
   - 767 px and narrower: every row becomes a card, each cell labelled with its column (data-label), the
     existing .table-wrap card pattern (styles/responsive.css).
   Sorting is a real <button> in the header with aria-sort on the <th>. With `sort` + `onSort` the server sorts
   (large data); without them the rows given are sorted here (small data only). Paging is the caller's: pass
   `footer` (e.g. <Pager>). Loading, error and empty states are built in so no table is ever a blank box. */

export type Column<T> = {
  key: string;
  header: string;
  cell: (row: T) => ReactNode;
  sortValue?: (row: T) => string | number | null;   // makes the column sortable
  numeric?: boolean;
  className?: string;
  tdProps?: (row: T) => Record<`data-${string}`, string | number | undefined>;   // e.g. data-count on the cell itself
  bare?: boolean;            // no data-label: the cell names itself (e.g. the page address on a phone card)
};

export type SortState = { key: string; desc: boolean };

export function DataTable<T>({ caption, columns, rows, rowKey, loading, error, onRetry, empty, sort, onSort, footer, onRowClick, rowProps, className, flat, wrapClassName }: {
  caption: string;
  columns: Column<T>[];
  rows: T[] | null;
  rowKey: (row: T) => string | number;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  empty?: { title: string; body?: ReactNode; action?: ReactNode };
  sort?: SortState | null;
  onSort?: (s: SortState) => void;
  footer?: ReactNode;
  onRowClick?: (row: T) => void;
  rowProps?: (row: T) => HTMLAttributes<HTMLTableRowElement> & Record<`data-${string}`, string | number | undefined>;   // e.g. aria-current
  className?: string;
  flat?: boolean;            // inside a panel: no second border
  wrapClassName?: string;    // e.g. "rt": rows become cards under 768 px (styles/responsive.css)
}) {
  const [local, setLocal] = useState<SortState | null>(null);
  const current = onSort ? sort ?? null : local;
  const shown = useMemo(() => {
    if (!rows || onSort || !current) return rows;
    const col = columns.find((c) => c.key === current.key);
    if (!col?.sortValue) return rows;
    const v = col.sortValue;
    return [...rows].sort((a, b) => {
      const x = v(a), y = v(b);
      if (x === y) return 0;
      if (x === null || x === undefined) return 1;           // missing values last, either direction
      if (y === null || y === undefined) return -1;
      const r = x < y ? -1 : 1;
      return current.desc ? -r : r;
    });
  }, [rows, columns, current, onSort]);

  if (error) return <ErrorBox text={error} onRetry={onRetry} />;
  if (loading && !rows) return <Skeleton lines={5} label={`Loading ${caption.toLowerCase()}…`} />;
  if (rows && rows.length === 0)
    return <EmptyState title={empty?.title || "Nothing to show"} action={empty?.action}>{empty?.body}</EmptyState>;

  const toggle = (key: string) => {
    const next = { key, desc: current?.key === key ? !current.desc : false };
    if (onSort) onSort(next); else setLocal(next);
  };
  return (
    <div className={cn("dt", className)}>
      <div className={cn("table-wrap", flat && "flat", wrapClassName)} role="region" aria-label={caption} tabIndex={0}>
        <table aria-busy={loading || undefined}>
          <caption className="sr-only">{caption}</caption>
          <thead>
            <tr>{columns.map((c) => {
              const on = current?.key === c.key;
              return (
                <th key={c.key} scope="col" className={cn(c.numeric && "num", c.className)}
                  aria-sort={c.sortValue ? (on ? (current!.desc ? "descending" : "ascending") : "none") : undefined}>
                  {c.sortValue ? (
                    <button type="button" className="th-sort" onClick={() => toggle(c.key)}>
                      {c.header}<span aria-hidden="true" className="th-arrow">{on ? (current!.desc ? "↓" : "↑") : "↕"}</span>
                    </button>
                  ) : c.header}
                </th>
              );
            })}</tr>
          </thead>
          <tbody>{(shown || []).map((r) => (
            <tr key={rowKey(r)} {...rowProps?.(r)} className={cn(onRowClick && "click", rowProps?.(r)?.className)} onClick={onRowClick ? () => onRowClick(r) : undefined}>
              {columns.map((c) => <td key={c.key} {...c.tdProps?.(r)} data-label={c.bare ? undefined : c.header} className={cn(c.numeric && "num", c.className)}>{c.cell(r)}</td>)}
            </tr>))}
          </tbody>
        </table>
      </div>
      {footer}
    </div>
  );
}

/** Previous / next paging with the position in words. `total` null means the total isn't known. */
export function Pager({ offset, limit, count, total, onPage }: { offset: number; limit: number; count: number; total: number | null; onPage: (offset: number) => void }) {
  const from = count ? offset + 1 : 0, to = offset + count;
  return (
    <nav className="pager" aria-label="Pages of results">
      <span className="faint">{total === null ? `${from}–${to}` : `${from}–${to} of ${total.toLocaleString("en-IN")}`}</span>
      <button type="button" className="btn small" disabled={offset === 0} onClick={() => onPage(Math.max(0, offset - limit))}>Previous</button>
      <button type="button" className="btn small" disabled={total !== null ? to >= total : count < limit} onClick={() => onPage(offset + limit)}>Next</button>
    </nav>
  );
}
