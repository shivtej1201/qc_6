import { useEffect, useRef, useState } from "react";
import { api, type ImageDecision, type ImagePlaceholder, type ImageQcItem, type Site } from "../api";
import { ErrorBox, count, useLoad } from "../ui";
import { Button, DataTable, Drawer, Field, Panel, SegmentedControl, Skeleton, Stat, StatusBadge, useToast, type Column } from "../components/ui";
import { cropRect, type Crop } from "./imageCrop";

/* Image QC (qc6/image_review.py): per rule, problems confirmed by QC and problems that need manual review are counted
   apart; a person's decision is shown beside QC's verdict and never turns a needs-review problem into a confirmed one. */
const DECISION_LABEL: Record<ImageDecision, string> = {
  confirmed: "Confirm", false_positive: "False positive", intentional: "Intentional", needs_review: "Needs review", resolved: "Resolved",
};
const DECISION_SHOWN: Record<ImageDecision, string> = {
  confirmed: "Confirmed by a person", false_positive: "False positive", intentional: "Intentional", needs_review: "Needs review",
  resolved: "Resolved, waiting for a check",
};
const VERDICTS = [{ value: "", label: "All" }, { value: "confirmed", label: "Confirmed by QC" }, { value: "needs_review", label: "Needs review" }];
const DECISIONS = [{ value: "", label: "Any" }, { value: "none", label: "Not reviewed" }, { value: "false_positive", label: "False positive" },
  { value: "intentional", label: "Intentional" }, { value: "confirmed", label: "Confirmed" }, { value: "resolved", label: "Resolved" }];
const SKIP_EVIDENCE = new Set(["qc_verdict", "confidence", "reason", "screenshot"]);
const BULK_MAX = 200;                       // the API's limit for one bulk decision
const BULK_ORDER: ImageDecision[] = ["confirmed", "false_positive", "intentional", "resolved", "needs_review"];

function short(u: string) {
  try { const x = new URL(u); return x.pathname.split("/").filter(Boolean).pop() || x.host; } catch { return u; }
}

export function ImageQcPanel({ site }: { site: Site }) {
  const [rule, setRule] = useState("");
  const [verdict, setVerdict] = useState("");
  const [decision, setDecision] = useState("");
  const [open, setOpen] = useState<ImageQcItem | null>(null);
  const [placeholders, setPlaceholders] = useState(false);
  const [sel, setSel] = useState<Set<number>>(new Set());
  const [bulkNote, setBulkNote] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const data = useLoad(() => api.imageQc(site.id, { rule, verdict, decision }), [site.id, rule, verdict, decision]);
  const d = data.data;
  const filter = (f: (v: string) => void) => (v: string) => { setSel(new Set()); f(v); };   // a new filter clears the pick
  const decideMany = async (dec: ImageDecision) => {
    if (!sel.size) return;
    setBusy(true);
    try {
      const r = await api.imageReviewMany(site.id, [...sel], dec, bulkNote);
      toast(`${DECISION_SHOWN[dec]}: ${count(r.images.length)} picture(s), ${count(r.fixes_moved.length)} fix(es) updated`
        + (r.refused.length ? `; ${count(r.refused.length)} refused (${r.refused[0].why})` : "") + ".");
      setSel(new Set());
      setBulkNote("");
      data.reload();
    } catch (e) { toast(String((e as Error).message || e)); } finally { setBusy(false); }
  };
  if (data.error) return <Panel title="Image QC"><ErrorBox text={data.error} onRetry={data.reload} /></Panel>;
  if (!d) return <Panel title="Image QC"><Skeleton lines={3} label="Loading image QC…" /></Panel>;
  const t = d.totals;
  const pick: Column<ImageQcItem>[] = d.can_edit ? [{ key: "pick", header: "Select", bare: true, cell: (r) => (
    <input type="checkbox" aria-label={`Select ${r.rule} ${short(r.image)}`} checked={sel.has(r.fix_id)}
      onChange={(e) => setSel((x) => { const n = new Set(x); if (e.target.checked) n.add(r.fix_id); else n.delete(r.fix_id); return n; })} />) }] : [];
  const shownIds = d.items.map((r) => r.fix_id);
  const columns: Column<ImageQcItem>[] = [...pick,
    { key: "rule", header: "Problem", className: "max-w-[220px]", cell: (r) => <><span className="mono">{r.rule}</span></> },
    { key: "image", header: "Image", className: "mono wrap-anywhere max-w-[300px]", cell: (r) => <span title={r.image}>{short(r.image)}</span> },
    { key: "verdict", header: "QC verdict", cell: (r) => r.verdict === "confirmed" ? <StatusBadge tone="fail" label="Confirmed by QC" />
      : <StatusBadge tone="warn" label="Needs review" /> },
    { key: "pages", header: "Pages", className: "num", cell: (r) => count(r.pages) },
    { key: "why", header: "What QC measured", className: "wrap-anywhere max-w-[280px]", cell: (r) => r.reason || String(r.evidence.value ?? "") },
    { key: "decision", header: "Review", cell: (r) => r.decision ? DECISION_SHOWN[r.decision] : <span className="faint">not reviewed</span> },
    { key: "open", header: "", cell: (r) => <Button size="small" onClick={() => setOpen(r)}>Details</Button> },
  ];
  return (
    <Panel title="Image QC" actions={<Button size="small" onClick={() => setPlaceholders(true)}>Placeholder images</Button>}>
      {d.notes && (d.notes.ocr || d.notes.vision) && <p className="faint">{[d.notes.ocr, d.notes.vision].filter(Boolean).join(" ")}</p>}
      {!t || !t.images ? <p className="muted">No image problems in check #{d.run_id ?? "—"}. QC still reports what it could not measure on the check's
        summary; an image is never called correct only because it loaded.</p> : <>
        <p className="muted">{d.headline}</p>
        <div className="stats">
          <Stat label="Image problems" value={t.images} />
          <Stat label="Confirmed by QC" value={t.confirmed} />
          <Stat label="Need manual review" value={t.needs_review} />
          <Stat label="Not reviewed yet" value={t.needs_review_undecided} />
        </div>
        <div className="toolbar">
          <label className="sr-only" htmlFor="imgqc-rule">Rule</label>
          <select id="imgqc-rule" value={rule} onChange={(e) => filter(setRule)(e.target.value)}>
            <option value="">Every rule</option>
            {d.rules.map((r) => <option key={r.rule} value={r.rule}>{r.rule} ({r.images})</option>)}
          </select>
          <SegmentedControl label="QC verdict" value={verdict} onChange={filter(setVerdict)} options={VERDICTS} />
          <label className="sr-only" htmlFor="imgqc-decision">Review</label>
          <select id="imgqc-decision" value={decision} onChange={(e) => filter(setDecision)(e.target.value)}>
            {DECISIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </div>
        {d.can_edit && d.items.length > 0 && (
          <div className="row flex flex-row flex-wrap gap-2 mt-2" role="group" aria-label="Review the selected image problems">
            <span className="faint">{count(sel.size)} selected:</span>
            <Button size="small" disabled={busy} onClick={() => setSel(new Set(shownIds.slice(0, BULK_MAX)))}>
              {shownIds.length > BULK_MAX ? `Select the first ${count(BULK_MAX)} shown` : "Select all shown"}</Button>
            <Button size="small" disabled={busy || !sel.size} onClick={() => setSel(new Set())}>Clear</Button>
            {BULK_ORDER.map((k) => <Button key={k} size="small" disabled={busy || !sel.size} onClick={() => decideMany(k)}>{DECISION_LABEL[k]}</Button>)}
            <label className="sr-only" htmlFor="imgqc-bulk-note">Note for the selected image problems (optional)</label>
            <input id="imgqc-bulk-note" placeholder="Note (optional)" maxLength={2000} value={bulkNote} onChange={(e) => setBulkNote(e.target.value)} />
            <span className="faint">The same decision for each selected picture, kept in later checks, exactly as deciding them one at a time.</span>
          </div>)}
        <DataTable<ImageQcItem> caption="Image problems in the check" columns={columns} rows={d.items} rowKey={(r) => String(r.fix_id)}
          loading={data.loading} error={null} empty={{ title: "Nothing matches", body: "Try another filter." }}
          footer={d.items_total > d.items.length && !rule && !verdict && !decision
            ? <p className="faint">Showing {count(d.items.length)} of {count(d.items_total)}; every one is in the workbooks (sheet Image QC).</p> : null} />
      </>}
      <ImageQcDrawer site={site} item={open} canEdit={d.can_edit} onClose={() => setOpen(null)} onDone={() => { setOpen(null); data.reload(); }} />
      <PlaceholderDrawer site={site} open={placeholders} onClose={() => setPlaceholders(false)} />
    </Panel>
  );
}

function ImageQcDrawer({ site, item, canEdit, onClose, onDone }: { site: Site; item: ImageQcItem | null; canEdit: boolean; onClose: () => void;
  onDone: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const decide = async (d: ImageDecision) => {
    if (!item) return;
    setBusy(true);
    try {
      const r = await api.imageReview(site.id, item.fix_id, d, note);
      toast(`${DECISION_SHOWN[d]}. ${r.fixes_moved.length} fix(es) updated.`);
      setNote("");
      onDone();
    } catch (e) { toast(String((e as Error).message || e)); } finally { setBusy(false); }
  };
  const ev = item ? Object.entries(item.evidence).filter(([k, v]) => !SKIP_EVIDENCE.has(k) && v !== null && v !== "" && typeof v !== "object") : [];
  return (
    <Drawer title={item ? item.rule : ""} open={!!item} onClose={onClose} wide
      footer={item && canEdit ? <div className="row gap-2 flex-wrap">
        {(["confirmed", "false_positive", "intentional", "resolved", "needs_review"] as ImageDecision[]).map((d) =>
          <Button key={d} size="small" disabled={busy} variant={d === "confirmed" ? "primary" : undefined} onClick={() => decide(d)}>{DECISION_LABEL[d]}</Button>)}
      </div> : undefined}>
      {item && <>
        <p><b>{item.title.replace("{n_pages} ", "").replace(": {subject}", "")}</b></p>
        <p>{item.verdict === "confirmed" ? <StatusBadge tone="fail" label="Confirmed by QC" /> : <StatusBadge tone="warn" label="Needs manual review" />}
          {item.confidence !== null && <span className="faint"> confidence {item.confidence}</span>}</p>
        <p className="mono wrap-anywhere"><a href={item.image} target="_blank" rel="noreferrer noopener">{item.image}</a></p>
        {item.reason && <p>{item.reason}</p>}
        <p>Seen on {count(item.pages)} page(s), for example <a href={`#/page?url=${encodeURIComponent(item.example_page)}`}>{item.example_page}</a>.</p>
        {item.evidence.screenshot && <ImagePreview key={item.fix_id} item={item} />}
        {ev.length > 0 && <dl className="kv mt-3.5">{ev.map(([k, v]) => <div key={k} className="contents"><dt>{k.replace(/_/g, " ")}</dt>
          <dd className="mono wrap-anywhere">{String(v)}</dd></div>)}</dl>}
        <p className="faint">Review: {item.decision ? `${DECISION_SHOWN[item.decision]}${item.decision_note ? ` — ${item.decision_note}` : ""}` : "not reviewed"}.
          A decision is kept for this picture in later checks. False positive and intentional move its fix to won't fix; resolved waits for a check.</p>
        {canEdit && <Field label="Note (optional)"><textarea maxLength={2000} rows={2} value={note} onChange={(e) => setNote(e.target.value)} /></Field>}
      </>}
    </Drawer>
  );
}

/** The image cut out of the visit's screenshot, outlined, with the page around it; the whole screenshot when the check
   didn't record where the image is or the image is below the part the screenshot shows (imageCrop.ts). */
function ImagePreview({ item }: { item: ImageQcItem }) {
  const src = api.objectUrl(String(item.evidence.screenshot));
  const ref = useRef<HTMLCanvasElement>(null);
  const [crop, setCrop] = useState<Crop | null>(null);
  const [shot, setShot] = useState<HTMLImageElement | null>(null);
  const ev = item.evidence;
  const placed = "position" in ev && "box" in ev;            // a rule that records no place shows the whole screenshot
  useEffect(() => {                                          // a new item is a new component (key): no reset needed
    if (!placed) return;
    const img = new Image();
    let live = true;
    img.onload = () => { if (live) { setShot(img); setCrop(cropRect(ev.position, ev.box, ev.device, img.naturalWidth, img.naturalHeight)); } };
    img.onerror = () => { if (live) setCrop({ ok: false, why: "The screenshot could not be loaded." }); };
    img.src = src;
    return () => { live = false; };
  }, [ev, placed, src]);
  useEffect(() => {
    const c = ref.current;
    if (!c || !shot || !crop || !crop.ok) return;
    const g = c.getContext("2d");
    if (!g) return;
    g.drawImage(shot, crop.sx, crop.sy, crop.sw, crop.sh, 0, 0, crop.sw, crop.sh);
    g.lineWidth = Math.max(2, Math.round(crop.sw / 200));
    g.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue("--critical").trim() || "currentColor";
    g.strokeRect(crop.mark.x, crop.mark.y, crop.mark.w, crop.mark.h);
  }, [shot, crop]);
  const whole = <img className="shot" src={src} alt={`Screenshot of ${item.example_page}`} loading="lazy" />;
  if (!placed || !crop) return whole;
  if (!crop.ok) return <>{crop.why && <p className="faint">{crop.why} The whole screenshot:</p>}{whole}</>;
  return <figure className="m-0">
    <canvas ref={ref} width={crop.sw} height={crop.sh} className="shot-crop" role="img"
      aria-label={`The image on ${item.example_page}, outlined, cut from the visit's screenshot`} />
    <figcaption className="faint">The image as the visit drew it{item.evidence.device ? ` (${String(item.evidence.device)})` : ""}, outlined,
      cut from the visit's screenshot of the top of the page{crop.partly ? "; it goes on past the edge of the screenshot" : ""}.{" "}
      <a href={src} target="_blank" rel="noreferrer noopener">Whole screenshot</a></figcaption>
  </figure>;
}

function PlaceholderDrawer({ site, open, onClose }: { site: Site; open: boolean; onClose: () => void }) {
  const list = useLoad(() => (open ? api.imagePlaceholders(site.id) : Promise.resolve(null)), [site.id, open]);
  const [url, setUrl] = useState("");
  const [label, setLabel] = useState("");
  const toast = useToast();
  const run = async (f: () => Promise<unknown>, ok: string) => {
    try { await f(); toast(ok); list.reload(); } catch (e) { toast(String((e as Error).message || e)); }
  };
  const l = list.data;
  const cols: Column<ImagePlaceholder>[] = [
    { key: "label", header: "Name", cell: (r) => r.label || <span className="faint">—</span> },
    { key: "what", header: "Picture", className: "mono wrap-anywhere max-w-[240px]", cell: (r) => r.image_url || (r.sha256 ? `sha256 ${r.sha256.slice(0, 12)}…` : r.dhash) },
    { key: "status", header: "Status", cell: (r) => <StatusBadge tone={r.status === "confirmed" ? "fail" : r.status === "suggested" ? "warn" : "pass"}
      label={r.status === "suggested" ? "Suggested by QC" : r.status === "confirmed" ? "Placeholder" : "Not a placeholder"} /> },
    { key: "pages", header: "Pages", className: "num", cell: (r) => (r.pages_seen ? count(r.pages_seen) : "") },
    { key: "act", header: "", cell: (r) => l?.can_edit ? <div className="row gap-1">
      {r.status !== "confirmed" && <Button size="small" onClick={() => run(() => api.editImagePlaceholder(site.id, r.id, { status: "confirmed" }), "Marked as a placeholder")}>Placeholder</Button>}
      {r.status !== "not_placeholder" && <Button size="small" onClick={() => run(() => api.editImagePlaceholder(site.id, r.id, { status: "not_placeholder" }), "Marked as not a placeholder")}>Not one</Button>}
      <Button size="small" onClick={() => run(() => api.deleteImagePlaceholder(site.id, r.id), "Removed")}>Remove</Button></div> : null },
  ];
  return (
    <Drawer title="Placeholder images" open={open} onClose={onClose} wide>
      <p className="muted">Pictures a person says are a default or "no image" picture. QC only suggests a picture repeated as the main image of
        many pages; a suggestion is never treated as confirmed until a person decides.</p>
      {list.error ? <ErrorBox text={list.error} onRetry={list.reload} /> : !l ? <Skeleton lines={3} /> : <>
        {l.can_edit && <form className="row gap-2" onSubmit={(e) => { e.preventDefault(); if (url.trim()) run(() => api.addImagePlaceholder(site.id,
          { image_url: url.trim(), label: label.trim() || undefined, status: "confirmed" }), "Added").then(() => { setUrl(""); setLabel(""); }); }}>
          <label className="sr-only" htmlFor="ph-url">Image address</label>
          <input id="ph-url" type="url" placeholder="Image address" value={url} onChange={(e) => setUrl(e.target.value)} maxLength={2000} />
          <label className="sr-only" htmlFor="ph-label">Name</label>
          <input id="ph-label" placeholder="Name (optional)" value={label} onChange={(e) => setLabel(e.target.value)} maxLength={120} />
          <Button type="submit" size="small">Add</Button>
        </form>}
        <DataTable<ImagePlaceholder> caption="Placeholder images of this site" columns={cols} rows={l.entries} rowKey={(r) => String(r.id)}
          empty={{ title: "No placeholder images yet" }} />
      </>}
    </Drawer>
  );
}
