// Typed client for /api/v2. Errors carry the server's plain-language title/detail.
import { noteRequestFailure } from "./connection";

/** fetch, telling the connection banner when the server can't be reached at all (then rethrown as before). */
async function reach(path: string, init: RequestInit): Promise<Response> {
  try {
    return await fetch(path, init);
  } catch (e) {
    noteRequestFailure(null);
    throw e;
  }
}
export class ApiError extends Error {
  constructor(public status: number, public title: string, public detail: string, public data: Record<string, any> = {}) { super(detail || title); }
}

/** How a fix is confirmed, and where the latest confirmation asked for it stands (GET /api/v2/fixes/{id}). */
export interface FixVerification {
  scope: "pages" | "site" | "journey";
  why: string | null;
  state: "not_started" | "running" | "verified" | "still_open" | "failed";
  reason: string | null;
  run: { id: number; kind: string; status: string; whole_site: boolean; created_at: string; finished_at: string | null;
         error: string | null; sitemap_complete: boolean | null } | null;
}

/* Content quality (qc6.content_quality / content_report). */
export type ContentSummary = {
  run_id: number; site_id: number; pages: number; blocks: number; words: number; affected_pages: number; truncated_pages: number;
  suppressed: number; not_listed: number; issues: number; by_category: Record<string, number>; by_severity: Record<string, number>;
  by_confidence: Record<string, number>; languages: Record<string, number>; change: Record<string, number>;
  top_mistakes: { rule: string; cat: string; orig: string; sugg: string; n: number; pages: number }[];
  most_affected: { url: string; title: string | null; n: number; n_spelling: number; n_grammar: number; n_punct: number }[];
  duplicates: { exact_blocks: number; near_pages: number }; conventions: { a: string; b: string; a_n: number; b_n: number }[];
  reviews: Record<string, number>; bands: { high: number; likely: number; review: number }; locale: string;
  states: { key: string; label: string }[]; categories: Record<string, string>; languages_label: Record<string, string>; can_edit: boolean;
};
export type ContentIssue = {
  id: string; url: string; rule: string; cat: string; orig: string; sugg: string; sentence: string; sugg_sentence: string; tag: string;
  path: string; section: string; lang: string; conf: number; band: string; sev: string; prio: string; method: string; why: string;
  rec: string; occ: number; change: string; site_occurrences: number; site_pages: number;
  review: { state: string; approved_correction?: string | null; owner?: string | null; note?: string | null; fix_date?: string | null; revalidation?: string | null };
};

async function req<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = { "X-QC-Requested-With": "qc6" };      // QC's own sign-in: proves the request is the app's
  const user = localStorageGet("qc6-user");
  if (user) headers["X-QC-User"] = user;
  const form = typeof FormData !== "undefined" && body instanceof FormData;
  if (body !== undefined && !form) headers["Content-Type"] = "application/json";
  const r = await reach(path, { method, headers, body: body === undefined ? undefined : form ? (body as FormData) : JSON.stringify(body) });
  const ct = r.headers.get("content-type") || "";
  const data = ct.includes("json") ? await r.json() : await r.text();
  if (!r.ok) {
    const d = (typeof data === "object" && data) || {};
    noteRequestFailure(r.status, (d as { code?: string }).code);
    if (r.status === 401 && (d as any).detail === "auth=local" && !path.startsWith("/api/v2/auth/")) window.location.reload();  // session ended: back to sign-in
    throw new ApiError(r.status, (d as any).title || `Request failed (${r.status})`, (d as any).detail || "", d as Record<string, any>);
  }
  return data as T;
}

/** POST that answers with a file (CSV): returns the file and how many rows it holds. */
export async function postForFile(path: string, body: unknown): Promise<{ blob: Blob; rows: number }> {
  const headers: Record<string, string> = { "X-QC-Requested-With": "qc6", "Content-Type": "application/json" };
  const user = localStorageGet("qc6-user");
  if (user) headers["X-QC-User"] = user;
  const r = await reach(path, { method: "POST", headers, body: JSON.stringify(body) });
  if (!r.ok) {
    const d = (r.headers.get("content-type") || "").includes("json") ? await r.json() : {};
    noteRequestFailure(r.status, d.code);
    throw new ApiError(r.status, d.title || `Request failed (${r.status})`, d.detail || "", d);
  }
  return { blob: await r.blob(), rows: Number(r.headers.get("X-Row-Count") || 0) };
}

/** GET a file the server makes on request (Excel, PDF): resolves when it has fully arrived, with the server's file name. */
export async function getFile(path: string): Promise<{ blob: Blob; name: string }> {
  const headers: Record<string, string> = { "X-QC-Requested-With": "qc6" };
  const user = localStorageGet("qc6-user");
  if (user) headers["X-QC-User"] = user;
  const r = await reach(path, { headers });
  if (!r.ok) {
    const d = (r.headers.get("content-type") || "").includes("json") ? await r.json() : {};
    noteRequestFailure(r.status, d.code);
    throw new ApiError(r.status, d.title || `Request failed (${r.status})`, d.detail || "", d);
  }
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(r.headers.get("content-disposition") || "");
  return { blob: await r.blob(), name: m ? decodeURIComponent(m[1]) : path.split("/").pop()!.split("?")[0] };
}

export function localStorageGet(k: string): string | null {
  try { return window.localStorage.getItem(k); } catch { return null; }
}
export function localStorageSet(k: string, v: string): void {
  try { window.localStorage.setItem(k, v); } catch { /* storage blocked */ }
}

export interface PipelineSource { rows: number; valid: number; invalid: number; duplicates: number; other_hosts: number; outside_scope: number; added: number }
export interface Pipeline { stage: string; sources: string[]; by_source: Record<string, PipelineSource>; sitemaps: number;
  read: number; valid: number; invalid: number; duplicates: number; other_hosts: number; outside_scope: number; rejected: number;
  queued: number; completed: number; failed: number; remaining: number; links_reused: number }
export interface Job { id: number; site_id: number; source: "sitemap" | "single" | "sheet" | "list" | "mixed"; pipeline?: Pipeline; label: string;
  status: "extracting" | "ready" | "failed" | "cancelled"; url_count: number; error: string | null; primary_host: string;
  progress: { sitemaps?: number; urls?: number; queued?: number; rows?: number; duplicates?: number; rejected?: number; errors?: number };
  note: { duplicates?: number; other_hosts?: number; outside_scope?: number; capped?: boolean };
  created_at: string; updated_at: string; sample?: string[];
  run_id: number | null; run_status: string | null; run_kind: string | null; run_error: string | null;
  run_progress: { stage?: string; pages_done?: number; pages_total?: number; visits_done?: number; visits_total?: number; stages_done?: string[] } | null;
  run_summary: { pages?: number; score?: number | null; visited?: number } | null; run_started: string | null; run_finished: string | null;
  results?: Partial<Record<Severity, { problems: number; pages: number }>>;
  speeds?: { id: string; label: string; rps: number; max_rps: number; minutes: number }[]; speed_default?: string }

export interface ImpactWindow { from: string; to: string; clicks: number; impressions: number; ctr: number | null; position: number | null }
export interface FixImpact { state: "ok" | "not_verified" | "no_search_console"; text: string; verified_at?: string; pages?: number;
  windows: { days: number; ready: boolean; days_so_far?: number; text?: string; before: ImpactWindow; after?: ImpactWindow;
    change?: { clicks: number; clicks_pct: number | null; impressions: number; impressions_pct: number | null; position: number | null } }[] }

export interface Brief { id: number; site_id: number; url: string; model: string; status: string; created_at: string; updated_at: string;
  sections: Record<string, { text: string; edited: boolean; written_at: string; edited_by?: string }>; order: string[]; labels: Record<string, string> }
export interface Anchors { internal_links: number; generic_links: number; generic_share: number; basis: string;
  generic: { anchor: string; links: number; pages: number; example_target: string; example_page: string }[];
  empty: { links: number; pages: number; examples: { page: string; target: string }[] };
  top: { anchor: string; links: number; targets: number }[];
  same_everywhere: { url: string; links: number; anchor: string; share: number }[];
  scattered: { url: string; links: number; variants: number; top_anchor: string; share: number }[] }

export interface QcRow { url: string; status: string; pages: number; example: string; examples: string; scope?: string; final_url?: string; text?: string; detail?: string }
export interface QcBlock { unique: number; pages: number; fix: string; rows: QcRow[] }
export interface OpsTicket { run_id: number; status: string;
  qc: { pages: { total: number; checked: number; ok: number; redirected: number; not_ok: number; rows: QcRow[]; fix: string };
    links: { unique: number }; images: { unique: number }; broken_links: QcBlock; redirects: QcBlock; broken_images: QcBlock };
  ticket: { title: string; priority: string; text: string } }

export interface InternalTicket { id: number; ticket_id: string; group_key: string; issue: string; title: string; text: string;
  priority: string; severity: Severity; type: string; urls: number; pages: number; affected: string; fixes: number;
  state: "to_raise" | "raised" | "closed"; raised_ref: string | null; raised_at: string | null; regressed: boolean; attachment: string;
  template_name?: string; component?: string }
export interface TicketTemplate { title: string; body: string; is_default: boolean }
export interface InternalTickets { tickets: InternalTicket[]; counts: Record<string, number>; template: TicketTemplate;
  placeholders: { name: string; means: string }[]; grouping?: "template_component" | "issue_type" }

export type Severity = "critical" | "high" | "medium" | "low";
export type FixStatus = "open" | "in_progress" | "fixed_pending_check" | "verified" | "wont_fix" | "superseded";
export interface Site { id: number; name: string; base_url: string; primary_host: string; settings: Record<string, any>;
  score?: number | null; open_fixes?: number; last_run?: Run | null; created_at?: string; next_check_at?: string | null }
/* WP-3: sites that are one site by the www rule, made before it applied everywhere (owners only, read only). */
export interface SiteTwins { host: string; sites: { id: number; name: string; primary_host: string; base_url: string; created_at: string }[] }
export type SiteSort = "name" | "host" | "last_check" | "created";
/* Phase 3.4: count evidence of the check that last counted a fix; null = counted before 3.4 ("Count method not recorded")
 * or its check was deleted ("Count method unavailable (check deleted)"): counts_status says which (Phase 3.4.1). */
export type CountsStatus = "recorded" | "not_recorded" | "check_deleted";
export interface FixCounts { run_id: number; pages_checked: number | null; pages_found: number; pages_counted: number;
  count_method: "measured" | "projected"; examples_stored: number;
  projection: { template_id: number | null; template_name: string | null; template_pages: number } | null }
export interface Fix { id: number; rule: string; severity: Severity; dimension: string; scope: string; title: string; status: FixStatus;
  pages_affected: number; counts?: FixCounts | null; counts_status?: CountsStatus; template_name?: string | null; owner_id?: number | null; owner_name?: string | null; regressed: boolean;
  texts: { title: string; why: string; fix: string; verify: string }; example_url?: string | null; source: string;
  ticket_url?: string | null; updated_at: string; seo_status?: SeoState | null; seo_reason?: string | null; scored?: boolean }
/* SEO-1a: per-page SEO status, derived on read from a check's findings and its judged record (qc6/seo_status.py). */
export type SeoState = "FAIL" | "WARNING" | "NOT_TESTED" | "PASS" | "NOT_APPLICABLE";
export type SeoOutcome = "evaluated" | "unverified" | "skipped" | "error" | "incomplete" | "not_applicable" | "not_recorded";
export interface SeoFinding { fix_id: number; title: string; severity: Severity; status: string; subject: string; detail: string;
  recommendation: string; why: string }
export interface SeoRule { rule: string; state: SeoState; reason: string | null; reason_text: string; outcome: SeoOutcome; findings: SeoFinding[];
  scored?: boolean }
export interface SeoCard { key: string; label: string; expected: string; state: SeoState; counts: Record<SeoState, number>;
  finding_count: number; severity: Severity | null; recommendations: { fix_id: number; severity: Severity; text: string; why: string }[];
  actual: { label: string; value: unknown }[]; rules: SeoRule[] }
/* SEO-1b: the page's SEO elements as found in its HTML (qc6/seo_extract.py), with where each was found. */
export interface SeoElements { status: "extracted" | "failed" | "not_extracted"; data: SeoElementData | null;
  headings: Record<string, number> | null; x_robots_header: { bot: string; directives: string[] }[] | null; x_robots_raw: string | null;
  url: { scheme: string; host: string; path: string; segments: string[]; depth: number; query: { name: string; value: string }[];
    trailing_slash: boolean; fragment: boolean; percent_encoded: boolean; non_ascii: boolean; length: number } }
export interface SeoElementData {
  title: { present: boolean; count: number; empty: boolean; text: string };
  description: { present: boolean; count: number; empty: boolean; text: string };
  robots_meta: { name: string; directives: string[]; where: string }[];
  canonicals: { href: string; resolved: string | null; host: string; where: string; line: number }[];
  headings: { level: number; text: string; empty: boolean; from_alt: boolean; pos: number; line: number }[];
  hreflang: { lang: string; href: string; resolved: string | null; media: string | null }[];
  structured: { jsonld: { types: string[]; id: string | null; props: string[] }[]; jsonld_blocks: number; jsonld_invalid: number;
    microdata: { itemtype: string | null; line: number }[]; microdata_props: string[];
    rdfa: { typeof: string; vocab: string | null; line: number }[]; rdfa_props: string[] };
  images_alt: { images: number; missing: number; empty: number; filename_like: number; examples: { src: string; alt: string | null }[] };
  truncated: string[] }
/* SEO-1c: this page's canonical relationship and the pages that name it (qc6/seo_relations.py). */
export type RelVerdict = "same" | "variant" | "mismatch" | "review" | "not_tested" | "target_unusable" | "mobile_pair";
export type MobileVerdict = "pair_ok" | "pair_mismatch" | "not_reciprocal" | "not_tested";
export type LangVerdict = "lang_ok" | "lang_mismatch" | "not_tested";
export interface RelSide { url: string; status: number | null; indexable: boolean; canonical: string; title: string; h1: string;
  template: number | null; product_id: string | null }
export interface SeoRelations {
  canonical: ({ target_url: string; verdict: RelVerdict; source: RelSide; target: RelSide | { url: string }; explanation: string; method: string;
    title_similarity?: number | null; h1_similarity?: number | null; text_distance_bits?: number | null; same_template?: boolean | null;
    url_variant?: boolean; mobile_pair?: boolean; loop?: string[]; group_size?: number }) | null;
  named_by: { source_url: string; verdict: RelVerdict; title: string }[]; named_by_count: number; named_by_capped: boolean;
  mobile?: { desktop_url: string; mobile_url: string; verdict: MobileVerdict; source: RelSide; target: RelSide | { url: string };
    media: string; reciprocal?: boolean; cross_host?: boolean; differences?: string[]; explanation: string }[];
  hreflang?: { target_url: string; verdict: LangVerdict; lang: string; target_lang: string | null; target_status: number | null;
    explanation: string }[];
  hreflang_count?: number; hreflang_capped?: boolean }
export interface PageSeo { run_id: number; url: string; recorded: boolean; totals: Record<SeoState, number>; categories: SeoCard[];
  elements?: SeoElements; relations?: SeoRelations | null;
  check: { spot: boolean; whole: boolean; images: boolean | null; checker_errors: string[] };
  checks: { id: number; kind: string; status: string; at: string | null; spot: boolean }[] }
export interface Run { id: number; kind: string; status: string; progress: Record<string, any>; summary: Record<string, any>;
  error?: string | null; created_at: string; started_at?: string | null; finished_at?: string | null; options?: Record<string, any>;
  spot?: { label: string; source: string; file: string | null; count: number } | null }
export interface Member { id: number; name: string; email: string; role: string }
export interface TodayCard { kind: string; title: string; text: string; action: string; fix_id?: number; journey_run_id?: number }
export interface Today { greeting: string; lede: string; cards: TodayCard[]; score: number | null; trend: { score: number; at: string }[];
  checked: string; last_run: Run | null; fixes: { open: number; waiting: number; verified: number }; site: Site;
  kpis: { open_by_severity: Record<Severity, number>; pages: number | null; visited: number | null;
    journeys: { total: number; passed: number }; score_change: number | null };
  flow: { run_id: number; at: string; new: number; verified: number; regressed: number }[] }
export interface Step { idx: number; action: string; label: string; status: string; detail: string; screenshot?: string | null; duration_ms: number }
export interface Journey { id: number; name: string; device: string; enabled: boolean; source_yaml: string;
  recent: { id: number; status: string; failed_step: number | null; duration_ms: number; started_at: string }[] }

export interface Insights {
  runs_considered: number; last_run_id: number | null; headlines: string[];
  score: { points: { run_id: number; at: string; score: number; dimensions: Record<string, number>; formula?: string }[]; dimension_change?: Record<string, number>;
    explain?: ScoreExplain | null; basis: string };
  fix_flow: { runs: { run_id: number; at: string; new: number; verified: number; regressed: number;
    verified_removed?: number; unverified?: number }[];
    totals_after_first?: { new: number; verified: number; regressed: number }; basis: string };
  backlog: { by_severity: { severity: Severity; open: number; pages: number; pages_projected?: number; pages_not_recorded?: number; pages_check_deleted?: number }[];
    by_status: Record<string, number>; unowned: number; basis: string };
  time_to_verify: { median_days: Record<string, number>; median_hours?: Record<string, number>; count: number; basis: string };
  page_types: { items: { template_id: number; name: string; pages: number; open_fixes: number; worst: Severity | null; visited: number; trouble: number }[]; basis: string };
  vitals: { items: { template_id: number; name: string; device: string; visits: number; lcp: number | null; cls: number | null; inp: number | null;
    ttfb: number | null; rating: Record<string, string | null> }[]; basis: string; evidence_type?: string; evidence_source?: string };
  visits: { by_status: Record<string, number>; total?: number; reasons: { reason: string; visits: number }[]; basis: string };
  crawl: { status_mix: Record<string, number>; pages_by_run: { run_id: number; at: string; pages: number | null; minutes: number | null }[]; basis: string };
  owners: { items: { id: number; name: string; open: number; waiting: number; verified_30d: number }[]; basis: string };
  journeys: { items: { id: number; name: string; runs: number; passed: number; median_s: number | null }[]; basis: string };
  regressions: { items: { id: number; title: string; severity: Severity; pages_affected: number; at: string }[]; basis: string };
}

export interface InvPage { url: string; http_status: number | null; title: string | null; template_name: string | null; noindex?: boolean;
  canonical?: string; canonical_url?: string; depth?: number | null; inlinks?: number | null; authority?: number | null; words?: number | null;
  open_fixes?: number; co2_g?: number | null; co2_rating?: string | null; ref_domains?: number | null;
  backlinks?: { ref_domains: number | null; backlinks: number | null; page_score: number | null; domain_score: number | null; provider: string } | null;
  segment?: string | null; topic?: string | null; change: string | null; previous_status: number | null;
  indexable?: boolean | null; indexability?: "indexable" | "non_indexable" | "unknown" | null; indexability_reason?: string | null;
  crawl_depth?: number | null; discovery_source?: "homepage" | "sitemap" | "supplied" | "link" | "" | null;
  crawlability?: "crawled" | "robots_blocked" | "fetch_failed" | "pending" | null; discovered_from?: string | null; redirect_hops?: number | null }
export interface SegmentRule { name: string; match: "contains" | "starts" | "regex"; value: string }
export interface TreeNode { name: string; path: string | null; page?: boolean; pages: number; ok: number; redirects: number; errors: number;
  with_problems: number; children: TreeNode[] }
export interface Structure { run_id: number | null; tree: TreeNode | null;
  depth: { depth: number | null; pages: number; ok: number; redirects: number; errors: number; with_problems: number }[];
  topics: { topic: string; pages: number; examples: string[] }[];
  semantic_method?: string | null; low_relevance?: number | null; semantic_similar?: number | null }
export interface JsSnippet { name: string; code: string; mode: "value" | "flag" | "action" }
export interface GraphNode { id: number; url: string; path: string; status: number | null; template: string | null; depth: number | null;
  authority: number | null; inlinks: number | null; problems: number; topic: string | null; parent: number | null }
export interface CrawlGraph { run_id: number | null; root: number | null; nodes: GraphNode[]; edges: [number, number][]; total_pages: number; total_edges?: number }
export interface CustomJsResults { run_id: number | null; names: string[]; total: number; flagged: Record<string, number>; errors: Record<string, number>;
  rows: { url: string; device: string; values: Record<string, { value?: unknown; error?: string; flag?: boolean }> }[] }
export interface SegmentRow { segment: string | null; pages: number; ok: number; redirects: number; errors: number; noindex: number;
  pages_with_problems: number; problems: number }
export interface Inventory { run_id: number; previous_run_id: number | null; total: number; pages: InvPage[];
  changes: { new?: number; status_changed?: number; gone?: number }; checks: { id: number; finished_at: string; pages: number | null; imported: string | null; spot: string | null }[] }
export interface Compare { a: { id: number; finished_at: string }; b: { id: number; finished_at: string };
  pages: { before: number; after: number; added: number; removed: number; status_changed: number };
  samples: { added: { url: string; http_status: number }[]; removed: { url: string; http_status: number }[];
    status_changed: { url: string; before: number | null; after: number | null }[] };
  fixes: Record<"new" | "confirmed" | "back", { count: number; items: { id: number; title: string; severity: Severity; pages: number }[] }>;
  score: { before: number; after: number; change: number; dimensions: Record<string, number> } | null;
  page_types: { name: string; before: number; after: number }[];
  measures: CompareMeasure[]; changes: { kind: string; label: string; pages: number }[];
  rules: { rule: string; label: string; severity: Severity; before: number; after: number; change: number }[] }
export interface CompareMeasure { key: string; label: string; before: number | null; after: number | null; change: number | null;
  better: "up" | "down" | ""; good: boolean | null }
export interface ComparePages { kind: string; label: string; total: number;
  pages: { url: string; before: string | null; after: string | null; detail?: string }[] }

export interface Opportunity { url: string; template: string; score: number; bucket: string; reasons: string[];
  clicks: number | null; impressions: number | null; sessions: number | null; depth: number | null; authority: number | null;
  parts?: Record<string, number>; multiplier?: number; review?: { status: ReviewStatus; note: string; created_at: string; by: string | null } | null }
export interface Opportunities { run_id: number; total: number; pages: Opportunity[]; buckets: { id: string; label: string; pages: number }[];
  data: { search_console: boolean; ga4: boolean; links: boolean }; confidence: number; basis: string;
  review_counts: Record<string, number>; parts_labels: Record<string, string> }
export type ReviewStatus = "open" | "accepted" | "dismissed" | "done";
export interface SearchUrlRow { url: string; crawled: boolean; http_status: number | null; title: string | null; noindex: boolean | null;
  clicks: number; impressions: number; ctr: number | null; position: number | null; queries: number; top_query: string | null;
  verdict: string | null; coverage_state: string | null; google_canonical: string | null; user_canonical: string | null;
  inspected_at: string | null; inspect_error: string | null; prev_clicks: number | null; prev_impressions: number | null; change: number | null }
export type SearchUrlShow = "all" | "search" | "no_search" | "not_crawled" | "not_ok" | "not_indexed" | "other_canonical";
export type SearchUrlSort = "url" | "clicks" | "impressions" | "ctr" | "position" | "queries" | "status" | "index" | "change";
export type SearchQueryShow = "all" | "branded" | "non_branded" | "new" | "lost" | "top3" | "page1" | "striking" | "page2" | "rising" | "falling";
export type SearchQuerySort = "query" | "clicks" | "impressions" | "ctr" | "position" | "change" | "pages" | "prev_clicks";
export interface SearchQueryRow { query: string; clicks: number; impressions: number; ctr: number | null; position: number | null;
  prev_clicks: number | null; prev_impressions: number | null; prev_position: number | null; change: number | null;
  lost: boolean; new: boolean; branded: boolean; pages: number; top_page: string | null }
export interface SearchQueries extends Pick<SearchData, "config" | "last_sync"> {
  rows: SearchQueryRow[]; counts: Record<SearchQueryShow, number> & { clicks: number; impressions: number }; brand_terms: string[];
  detail: boolean; basis: string; limit: number; offset: number }
export interface Totals { clicks: number; impressions: number; ctr: number | null; position: number | null; days: number }
export interface DimRow { key: string; clicks: number; impressions: number; ctr: number | null; position: number | null;
  prev_clicks: number | null; prev_impressions: number | null; prev_position: number | null }
export interface Mover { key: string; clicks: number; prev_clicks: number; change: number; position: number | null; prev_position: number | null }
export interface SearchOverview extends Pick<SearchData, "config" | "last_sync"> {
  period: { start: string; end: string; prev_start: string | null; prev_end: string | null; days: number } | null;
  detail?: boolean; detail_error?: string | null;
  totals?: { cur: Totals; prev: Totals | null; change: { clicks: number | null; impressions: number | null; ctr: number | null; position: number | null } | null };
  days?: { day: string; clicks: number; impressions: number; ctr: number; position: number }[];
  prev_days?: { day: string; clicks: number; impressions: number; ctr: number; position: number }[];
  devices?: DimRow[]; countries?: DimRow[]; types?: DimRow[]; brand_terms?: string[];
  brand?: Record<"cur" | "prev", { branded?: { clicks: number; impressions: number; queries: number }; other?: { clicks: number; impressions: number; queries: number } }> | null;
  bands?: { band: string; cur?: { queries: number; clicks: number }; prev?: { queries: number; clicks: number } }[];
  churn?: { new: number; lost: number; queries: number } | null;
  movers?: { queries_up: Mover[]; queries_down: Mover[]; pages_up: Mover[]; pages_down: Mover[] };
  sitemaps?: { path: string; type: string | null; is_index: boolean; is_pending: boolean; last_submitted: string | null; last_downloaded: string | null;
    warnings: number | null; errors: number | null; submitted: number | null; indexed: number | null }[];
  basis?: string }
export interface ServerSetting { key: string; env_name: string; group: string; label: string; help: string;
  type: "int" | "float" | "bool" | "text" | "url" | "choice"; default: string; min?: number; max?: number; choices?: string[];
  value: string; source: "app" | "environment" | "default"; environment: string | null; updated_at: string | null; updated_by: string | null }
export interface UrlInspection { url: string; inspected_at: string; verdict: string | null; coverage_state: string | null;
  indexing_state: string | null; robots_txt_state: string | null; page_fetch_state: string | null; google_canonical: string | null;
  user_canonical: string | null; last_crawl_time: string | null; crawled_as: string | null; error: string | null }
export interface SearchUrls extends Pick<SearchData, "config" | "last_sync"> {
  run_id: number | null; run_at: string | null; rows: SearchUrlRow[]; basis: string; limit: number; offset: number;
  counts: Record<SearchUrlShow, number> & { clicks: number; impressions: number; inspected: number };
  inspect: { per_day: number; used_today: number } }
export interface SearchUrlDetail { url: string; total_queries: number;
  queries: { query: string; clicks: number; impressions: number; ctr: number; position: number }[];
  days: { day: string; clicks: number; impressions: number; position: number }[]; inspection: UrlInspection | null }
export interface SearchData {
  config: { service_account: boolean; service_account_error: string | null; gsc_property: string | null; ga4_property_id: string | null; ready: boolean };
  last_sync: { synced_at: string; start_date: string; end_date: string; gsc_rows: number; ga4_pages: number; truncated: boolean; error: string | null } | null;
  striking: { query: string; page: string; clicks: number; impressions: number; ctr: number; position: number; expected_ctr: number; clicks_at_position_3: number }[];
  cannibalisation: { query: string; impressions: number; clicks: number; pages_top20: number; pages: { page: string; position: number; clicks: number; impressions: number }[] }[];
  thresholds: { striking_min_impressions: number; cannibal_min_impressions: number } }

export interface AIDraft { id: number; kind: "fix_steps" | "title_description"; model: string; page_url: string | null; status: "draft" | "approved" | "rejected";
  evidence: Record<string, any>; draft: AIText; final: AIText | null; decided_by_name?: string | null; created_at: string }
export interface AIText { title?: string; description?: string; steps: string[]; reason: string; check?: string; warnings: string[] }
/** One measured value behind a finding, with what kind of measurement it is (qc6/evidence.py). Only known fields are present. */
export interface Measurement { page_url: string; metric: string; value: number | string; unit: string; type: string; type_label: string;
  source: string; measured_at?: string; device?: string; sample?: number; scope?: string; percentile?: number; limitations?: string }
export interface SpotStarted { run_id: number; urls: number; other_hosts: number; other_examples: string[]; duplicates: number; spot: boolean; label: string }


/* SEO-1d: the SEO report of a check (counted from the page screen's per-page states). */
export type SeoCounts = Record<SeoState, number>;
export interface SeoCheckMeta { id: number; kind: string; status: string; created_at: string | null; started_at: string | null;
  finished_at: string | null; spot: boolean; score: number | null; finished: boolean;
  record: { whole: boolean; spot: boolean; cut: string; relations: number; checker_errors: string[] } | null }
export interface SeoIssue { fix_id: number; rule: string; title: string; severity: Severity; category: string; pages: number;
  scored: boolean; recommendation: string; why: string; examples?: { page_url: string; detail: string }[] }
/* SEO, GEO and AEO scores of a check (qc6.search_scorecard): informational, beside the health score. */
export type ScoreResult = "PASS" | "PARTIAL" | "FAIL" | "NOT_APPLICABLE" | "NOT_TESTED";
export interface ScoreRule { rule: string; title: string; severity: Severity; weight: number; failing: number; judged: number | null;
  value: number | null; result: ScoreResult; why: string; site: boolean }
export interface ScoreArea { key: string; label: string; weight: number; score: number | null; rules: string[];
  counts: Record<ScoreResult, number>; note: string }
export interface ScoreDimension { key: string; label: string; description: string; score: number | null; coverage: number;
  confidence: "high" | "medium" | "low"; areas: ScoreArea[]; counts: Record<ScoreResult, number> }
export interface Scorecard { version: number; run_id: number; pages: number; recorded: boolean; dimensions: ScoreDimension[];
  blockers: ScoreRule[]; rules: ScoreRule[]; failing_by_severity: Record<string, number>; method: string;
  ai_crawlers: { agent: string; purpose: string; state: "blocked" | "allowed" | "not known"; detail: string }[] }
export interface SeoSummary { version: number; check: SeoCheckMeta; totals: SeoCounts; issue_count: number;
  coverage: { pages: number; recorded: boolean; pages_with_answer: number; pages_extracted: number; extraction_failed: number;
    outcomes: Record<string, number> };
  categories: { key: string; label: string; counts: SeoCounts; rules: { rule: string; counts: SeoCounts; scored: boolean;
    not_tested_reasons: Record<string, number> }[] }[];
  canonical: { pages: Record<string, number>; relations: Record<string, number>; loop_pages: number; shared_groups: number };
  mobile: Record<string, number>; hreflang: { pages: number; annotations: number; mismatched: number; not_tested: number };
  top_issues: SeoIssue[]; recommendations: { fix_id: number; severity: Severity; text: string; why: string }[] }
export interface SeoHistoryItem { check: SeoCheckMeta; totals: SeoCounts; issue_count: number;
  categories: { key: string; label: string; counts: SeoCounts }[] }
export interface SeoCompare { a: SeoCheckMeta; b: SeoCheckMeta; totals: { a: SeoCounts; b: SeoCounts };
  categories: { key: string; label: string; a: SeoCounts | null; b: SeoCounts }[];
  rules: { rule: string; category: string; scored: boolean; a: SeoCounts | null; b: SeoCounts; problem_pages_a: number | null;
    problem_pages_b: number; change: number | null }[] }

export type WiStatusCode = "PRESENT" | "NOT_PRESENT" | "BROKEN" | "DATA_MISMATCH" | "NOT_VERIFIED" | "NOT_APPLICABLE"
  | "UNKNOWN" | "FIXED_PENDING_RETEST" | "VERIFIED_FIXED";
export interface WiComponentStatus {
  key: string; label: string; type: string | null; expectation: string | null; priority: string | null; owner_team: string | null;
  defined: boolean; pages: number; sampled: number; client_only: number; hidden: number; counts: Record<WiStatusCode, number>;
  /** WI-8: the browser sample read on a phone, pages per status; null when the site doesn't read it on a phone. */
  phone?: Partial<Record<WiStatusCode, number>> | null;
}
export interface WiStatus { run_id: number | null; components: WiComponentStatus[];
  score: { version: string; score: number | null; areas_without_evidence: string[] } }
export interface WiPricing { run_id: number | null; total_mismatches: number;
  components: Record<string, { consistent: number; mismatch: number; not_compared: number }>;
  mismatches: { component: string; url: string; amounts: Record<string, string>; compared: number }[]; sources?: Record<string, string> }
/** WI-9: one value read inside a component, per source, and whether the sources agree. */
export interface WiField { sources: Record<string, string>; raw: Record<string, string>; value: string; consistent: boolean | null }
export interface WiCheck { check: string; result: "ok" | "mismatch" | "not_checked"; detail: string; expected?: string; method?: string }
export interface WiDataPage { component: string; url: string; status: WiStatusCode; summary: string; auto: boolean;
  plans: { fields: Record<string, WiField>; checks: WiCheck[] }[]; problems: string[]; missing: string[] }
export interface WiData { run_id: number | null; total_pages: number; labels: Record<string, string>; sources: Record<string, string>;
  components: { component: string; pages: number; auto: boolean; pages_with_mismatch: number; pages_missing_values: number;
    values_read: Record<string, number>; checks: Record<string, { ok: number; mismatch: number; not_checked: number }> }[];
  pages: WiDataPage[] }
export interface WiFinance { run_id: number | null; components: { component: string; auto_lead: { YES: number; NO: number; UNKNOWN: number };
  unknown_why: Record<string, number>; pages_with_plans: number }[] }

export type ImageDecision = "confirmed" | "false_positive" | "intentional" | "needs_review" | "resolved";
export type ImageQcItem = { fix_id: number; rule: string; image: string; image_key: string; title: string; severity: string; status: string;
  verdict: "confirmed" | "needs_review"; confidence: number | null; pages: number; findings_confirmed: number; findings_needs_review: number;
  example_page: string; reason: string; evidence: Record<string, unknown>; decision: ImageDecision | null; decision_note: string; decided_at: string | null };
export type ImageQcRule = { rule: string; title: string; severity: string; images: number; pages: number; confirmed: number; needs_review: number;
  findings_confirmed: number; findings_needs_review: number; decisions: Record<ImageDecision, number> };
export type ImageQc = { run_id: number | null; rules: ImageQcRule[]; headline?: string; can_edit: boolean; decisions: ImageDecision[];
  totals: null | { images: number; confirmed: number; needs_review: number; needs_review_undecided: number; decisions: Record<ImageDecision, number> };
  items: ImageQcItem[]; items_total: number; items_shown?: number; notes?: { ocr: string | null; vision: string | null } };
export type ImagePlaceholder = { id: number; label: string; category: string; status: string; enabled: boolean; image_url: string | null;
  sha256: string | null; dhash: string | null; threshold: number | null; width: number | null; height: number | null; source?: string;
  pages_seen?: number | null; created_at?: string; updated_at?: string };

export const api = {
  me: () => req<{ member: Member; workspace: { id: number; name: string } }>("GET", "/api/v2/me"),
  members: () => req<{ members: Member[] }>("GET", "/api/v2/members"),
  sites: (q = "", sort: SiteSort = "name") =>
    req<{ sites: Site[] }>("GET", `/api/v2/sites${q || sort !== "name" ? `?${new URLSearchParams({ ...(q ? { q } : {}), ...(sort !== "name" ? { sort } : {}) })}` : ""}`),
  siteDuplicates: () => req<{ groups: SiteTwins[] }>("GET", "/api/v2/sites/duplicates"),
  createSite: (b: { name: string; base_url: string }) => req<Site>("POST", "/api/v2/sites", b),
  today: (sid: number) => req<Today>("GET", `/api/v2/sites/${sid}/today`),
  insights: (sid: number, runs = 12) => req<Insights>("GET", `/api/v2/sites/${sid}/insights?runs=${runs}`),
  fixes: (sid: number, view: string, q: string, limit = 100, category = "", seoStatus = "") =>
    req<{ fixes: Fix[]; counts: Record<string, number>; categories?: { key: string; label: string }[]; seo_states?: SeoState[];
      seo_check?: number | null }>("GET", `/api/v2/sites/${sid}/fixes?${new URLSearchParams({ view, q, limit: String(limit),
        ...(category ? { category } : {}), ...(seoStatus ? { seo_status: seoStatus } : {}) })}`),
  seoSummary: (run: number) => req<SeoSummary>("GET", `/api/v2/runs/${run}/seo/summary`),
  seoScorecard: (run: number) => req<Scorecard>("GET", `/api/v2/runs/${run}/seo/scorecard`),
  contentQuality: (run: number) => req<ContentSummary>("GET", `/api/v2/runs/${run}/content-quality`),
  contentIssues: (run: number, q: Record<string, string>) =>
    req<{ total: number; offset: number; limit: number; items: ContentIssue[] }>("GET",
      `/api/v2/runs/${run}/content-quality/issues?${new URLSearchParams(Object.fromEntries(Object.entries(q).filter(([, v]) => v)))}`),
  contentReview: (run: number, body: { ids: string[]; state: string; approved_correction?: string; owner?: string; note?: string; fix_date?: string }) =>
    req<{ state: string; changed: string[]; refused: { id: string; from: string; to: string; why: string }[]; not_found: string[] }>(
      "POST", `/api/v2/runs/${run}/content-reviews`, body),
  contentRevalidate: (run: number) =>
    req<{ run_id: number; checked: number; revalidated: number; reopened: number; noted: number }>("POST", `/api/v2/runs/${run}/content-reviews/revalidate`),
  seoHistory: (sid: number) => req<{ checks: SeoHistoryItem[] }>("GET", `/api/v2/sites/${sid}/seo/history`),
  seoCompare: (sid: number, a: number, b: number) => req<SeoCompare>("GET", `/api/v2/sites/${sid}/seo/compare?a=${a}&b=${b}`),
  pageSeo: (sid: number, url: string, run?: number | null) =>
    req<PageSeo>("GET", `/api/v2/sites/${sid}/page/seo?${new URLSearchParams({ url, ...(run ? { run: String(run) } : {}) })}`),
  recheckFix: (id: number, wholeSite = false) => req<{ run_id: number; pages: number | null; kind: string; scope: "pages" | "site"; joined?: boolean }>(
    "POST", `/api/v2/fixes/${id}/recheck`, wholeSite ? { whole_site: true } : undefined),
  fixImpact: (id: number) => req<FixImpact>("GET", `/api/v2/fixes/${id}/impact`),
  fix: (id: number) => req<{ fix: Fix; pages: string[]; examples: { page_url: string; screenshot: string }[]; measurements?: Measurement[];
    events: { kind: string; detail: any; created_at: string; actor: string | null; run_id?: number | null }[]; page_history?: Record<string, string>;
    verification?: FixVerification }>("GET", `/api/v2/fixes/${id}`),
  patchFix: (id: number, b: Record<string, unknown>) => req<Fix>("PATCH", `/api/v2/fixes/${id}`, b),
  runs: (sid: number) => req<{ runs: Run[] }>("GET", `/api/v2/sites/${sid}/runs`),
  aiStatus: () => req<{ ready: boolean; reachable: boolean; model: string; models: string[]; help: string | null;
    provider?: string; provider_name?: string; local?: boolean }>("GET", "/api/v2/ai/status"),
  connections: () => req<{ checks: Record<string, boolean>; backlinks?: Record<string, boolean>; backlinks_provider?: string | null }>("GET", "/api/v2/connections"),
  feed: (sid: number) => req<{ enabled: boolean; hint: string | null; created_at: string | null }>("GET", `/api/v2/sites/${sid}/feed`),
  makeFeed: (sid: number) => req<{ token: string; urls: Record<string, string> }>("POST", `/api/v2/sites/${sid}/feed`, {}),
  stopFeed: (sid: number) => req<{ ok: boolean }>("DELETE", `/api/v2/sites/${sid}/feed`),
  aiDrafts: (fixId: number) => req<{ suggestions: AIDraft[] }>("GET", `/api/v2/fixes/${fixId}/ai`),
  aiDraft: (fixId: number) => req<AIDraft>("POST", `/api/v2/fixes/${fixId}/ai`, {}),
  aiDecide: (id: number, status: "approved" | "rejected", final?: Partial<AIText>) => req<AIDraft>("PATCH", `/api/v2/ai/${id}`, { status, final }),
  deleteRun: (id: number) => req<{ pages: number; fixes_removed: number; screenshots_removed: number }>("DELETE", `/api/v2/runs/${id}`),
  deleteJourney: (id: number) => req<{ runs: number }>("DELETE", `/api/v2/journeys/${id}`),
  clearAllData: (confirm: string) =>
    req<{ sites: number; checks: number; url_lists: number; screenshots_removed: number }>("POST", "/api/v2/workspace/clear-data", { confirm }),
  deleteSite: (sid: number, confirm: string) => req<{ checks: number }>("DELETE", `/api/v2/sites/${sid}`, { confirm }),
  run: (id: number) => req<{ run: Run; recent_visits: any[]; found: { id: number; title: string; severity: Severity; pages: number }[] }>("GET", `/api/v2/runs/${id}`),
  authMode: () => req<{ mode: string; signed_in: boolean | null; signup?: boolean; signup_domains?: string[] }>("GET", "/api/v2/auth/mode"),
  login: (email: string, password: string) => req<{ two_factor: boolean }>("POST", "/api/v2/auth/login", { email, password }),
  secondFactor: (code: string) => req<{ ok: boolean; recovery_codes_left: number | null }>("POST", "/api/v2/auth/2fa", { code }),
  forgot: (email: string) => req<{ ok: boolean; mail: boolean }>("POST", "/api/v2/auth/forgot", { email }),
  resetPassword: (token: string, password: string) => req<{ ok: boolean }>("POST", "/api/v2/auth/reset", { token, password }),
  signup: (email: string, password: string) => req<{ ok: boolean }>("POST", "/api/v2/auth/signup", { email, password }),
  verifySignup: (token: string) => req<{ ok: boolean; email: string; role: string }>("POST", "/api/v2/auth/verify", { token }),
  logout: () => req<{ ok: boolean }>("POST", "/api/v2/auth/logout"),
  account: () => req<{ email: string; two_factor: boolean; recovery_codes_left: number }>("GET", "/api/v2/auth/account"),
  changePassword: (current: string, next: string) => req<{ ok: boolean }>("POST", "/api/v2/auth/password", { current, new: next }),
  twoFactorSetup: () => req<{ secret: string; uri: string }>("POST", "/api/v2/auth/2fa/setup"),
  twoFactorEnable: (secret: string, code: string) => req<{ recovery_codes: string[] }>("POST", "/api/v2/auth/2fa/enable", { secret, code }),
  twoFactorDisable: (current: string) => req<{ ok: boolean }>("POST", "/api/v2/auth/2fa/disable", { current, new: "" }),
  checkUrls: (sid: number, text: string, kind: string) =>
    req<SpotStarted>("POST", `/api/v2/sites/${sid}/checks/urls`, { text, kind }),
  checkUpload: (sid: number, file: File, kind: string, wholeSite: boolean) => {
    const f = new FormData();
    f.append("file", file); f.append("kind", kind); f.append("whole_site", String(wholeSite));
    return req<SpotStarted>("POST", `/api/v2/sites/${sid}/checks/upload`, f);
  },
  startRun: (sid: number, kind: string, options: Record<string, unknown> = {}) =>
    req<{ run_id: number }>("POST", `/api/v2/sites/${sid}/runs`, { kind, options }),
  inventory: (sid: number, params: Record<string, string>) =>
    req<Inventory>("GET", `/api/v2/sites/${sid}/inventory?${new URLSearchParams(params)}`),
  inventoryCsv: (sid: number, params: Record<string, string>) => `/api/v2/sites/${sid}/inventory.csv?${new URLSearchParams(params)}`,
  compare: (sid: number, a: number, b: number) => req<Compare>("GET", `/api/v2/sites/${sid}/compare?a=${a}&b=${b}`),
  comparePages: (sid: number, a: number, b: number, change: string, q = "", offset = 0) =>
    req<ComparePages>("GET", `/api/v2/sites/${sid}/compare/pages?${new URLSearchParams({ a: String(a), b: String(b), change, q, offset: String(offset), limit: "100" })}`),
  compareCsv: (sid: number, a: number, b: number, change: string, q = "") =>
    `/api/v2/sites/${sid}/compare/pages.csv?${new URLSearchParams({ a: String(a), b: String(b), change, q })}`,
  opportunities: (sid: number, bucket = "", limit = 50, offset = 0, review = "") =>
    req<Opportunities>("GET", `/api/v2/sites/${sid}/growth/opportunities?${new URLSearchParams({ bucket, review, limit: String(limit), offset: String(offset) })}`),
  reviewOpportunity: (sid: number, url: string, status: ReviewStatus, note = "", score?: number) =>
    req<{ id: number }>("POST", `/api/v2/sites/${sid}/growth/opportunities/review`, { url, status, note, score }),
  opportunityHistory: (sid: number, url: string) => req<{ history: { status: string; note: string; score: number | null; created_at: string; by: string | null }[] }>(
    "GET", `/api/v2/sites/${sid}/growth/opportunities/review?${new URLSearchParams({ url })}`),
  searchData: (sid: number) => req<SearchData>("GET", `/api/v2/sites/${sid}/growth/search`),
  searchUrls: (sid: number, p: { show: SearchUrlShow; q: string; sort: SearchUrlSort; dir: "asc" | "desc"; offset: number; limit?: number }) =>
    req<SearchUrls>("GET", `/api/v2/sites/${sid}/growth/urls?${new URLSearchParams({ show: p.show, q: p.q, sort: p.sort, dir: p.dir,
      offset: String(p.offset), limit: String(p.limit ?? 50) })}`),
  searchUrlsCsv: (sid: number, p: { show: SearchUrlShow; q: string; sort: SearchUrlSort; dir: "asc" | "desc" }) =>
    `/api/v2/sites/${sid}/growth/urls.csv?${new URLSearchParams(p)}`,
  searchInspect: (sid: number, limit = 100) => req<{ inspected: number; indexed: number; errors: number; left_today: number; queued: number;
    note: string | null }>("POST", `/api/v2/sites/${sid}/growth/inspect`, { limit }),
  searchUrl: (sid: number, url: string) => req<SearchUrlDetail>("GET", `/api/v2/sites/${sid}/growth/url?${new URLSearchParams({ url })}`),
  searchSync: (sid: number) => req<{ rows: number; ga4_pages: number; days: number; detail: boolean; detail_error: string | null }>("POST", `/api/v2/sites/${sid}/growth/sync`),
  searchOverview: (sid: number) => req<SearchOverview>("GET", `/api/v2/sites/${sid}/growth/overview`),
  searchQueries: (sid: number, p: { show: SearchQueryShow; q: string; sort: SearchQuerySort; dir: "asc" | "desc"; offset: number; limit?: number }) =>
    req<SearchQueries>("GET", `/api/v2/sites/${sid}/growth/queries?${new URLSearchParams({ show: p.show, q: p.q, sort: p.sort, dir: p.dir,
      offset: String(p.offset), limit: String(p.limit ?? 50) })}`),
  searchQueriesCsv: (sid: number, p: { show: SearchQueryShow; q: string; sort: SearchQuerySort; dir: "asc" | "desc" }) =>
    `/api/v2/sites/${sid}/growth/queries.csv?${new URLSearchParams(p)}`,
  searchQuery: (sid: number, query: string) => req<{ query: string; pages: { page: string; clicks: number; impressions: number; ctr: number; position: number }[] }>(
    "GET", `/api/v2/sites/${sid}/growth/query?${new URLSearchParams({ query })}`),
  serverSettings: () => req<{ can_edit: boolean; settings: ServerSetting[]; basis: string }>("GET", "/api/v2/server-settings"),
  saveServerSettings: (values: Record<string, string | null>) => req<{ saved: Record<string, string>; settings: ServerSetting[] }>("PUT", "/api/v2/server-settings", { values }),
  templates: (sid: number) => req<{ templates: { id: number; name: string; path_pattern: string; page_count: number; visits: number; open_fixes: number }[] }>("GET", `/api/v2/sites/${sid}/templates`),
  pages: (sid: number, q: string) => req<{ pages: { url: string; http_status: number; title: string; template_name: string }[] }>("GET", `/api/v2/sites/${sid}/pages?${new URLSearchParams({ q })}`),
  page: (sid: number, url: string) => req<{ page: any; visit: any; fixes: { id: number; title: string; severity: Severity; status: string }[] }>("GET", `/api/v2/sites/${sid}/page?${new URLSearchParams({ url })}`),
  journeys: (sid: number) => req<{ journeys: Journey[] }>("GET", `/api/v2/sites/${sid}/journeys`),
  saveJourney: (sid: number, yaml: string) => req<{ journey_id: number }>("POST", `/api/v2/sites/${sid}/journeys`, { yaml }),
  journeyRun: (id: number) => req<{ journey_run: any; steps: Step[] }>("GET", `/api/v2/journey-runs/${id}`),
  access: (sid: number) => req<{ header: string; token: string; ua_suffix: string; rules: Record<string, string> }>("GET", `/api/v2/sites/${sid}/access`),
  accessTest: (sid: number) => req<{ ok: boolean; text: string; results: string[] }>("POST", `/api/v2/sites/${sid}/access/test`),
  integrations: () => req<{ integrations: any[]; not_included: { name: string; reason: string }[]; attribution: string }>("GET", "/api/v2/integrations"),
  runIntegration: (id: string, url: string, params: Record<string, unknown> = {}) => req<any>("POST", `/api/v2/integrations/${id}/run`, { url, params }),
  objectUrl: (name: string) => `/api/v2/objects/${encodeURIComponent(name)}`,
  jobs: () => req<{ jobs: Job[] }>("GET", "/api/v2/lists"),
  job: (id: number) => req<Job>("GET", `/api/v2/lists/${id}`),
  newList: (source: "sitemap" | "single" | "list", value: string) =>
    req<Job>("POST", "/api/v2/lists", source === "list" ? { source, text: value } : { source, url: value }),
  uploadList: (files: File[]) => { const f = new FormData(); files.forEach((x) => f.append("file", x)); return req<Job & { skipped_files?: string[] }>("POST", "/api/v2/lists/upload", f); },
  cancelList: (id: number) => req<{ ok: boolean }>("POST", `/api/v2/lists/${id}/cancel`),
  deleteList: (id: number) => req<{ ok: boolean }>("DELETE", `/api/v2/lists/${id}`),
  startList: (id: number, browser: boolean, preset?: string, reuse = true) => req<{ run_id: number }>("POST", `/api/v2/lists/${id}/start`, { browser, preset, reuse }),
  addToList: (id: number, source: "sitemap" | "list", value: string) =>
    req<Job>("POST", `/api/v2/lists/${id}/add`, source === "sitemap" ? { source, url: value } : { source, text: value }),
  addFilesToList: (id: number, files: File[]) => { const f = new FormData(); files.forEach((x) => f.append("file", x)); return req<Job>("POST", `/api/v2/lists/${id}/add-upload`, f); },
  worker: () => req<{ alive: boolean; waiting: number }>("GET", "/api/v2/worker"),
  briefs: (sid: number, url = "") => req<{ briefs: Brief[] }>("GET", `/api/v2/sites/${sid}/briefs?${new URLSearchParams({ url })}`),
  makeBrief: (sid: number, url: string) => req<Brief>("POST", `/api/v2/sites/${sid}/briefs`, { url }),
  editBrief: (id: number, name: string, text: string) => req<Brief>("PUT", `/api/v2/briefs/${id}/sections/${name}`, { text }),
  rewriteBrief: (id: number, name: string) => req<Brief>("POST", `/api/v2/briefs/${id}/sections/${name}/rewrite`),
  deleteBrief: (id: number) => req<{ ok: boolean }>("DELETE", `/api/v2/briefs/${id}`),
  internalTickets: (sid: number, view: string, q = "") =>
    req<InternalTickets>("GET", `/api/v2/sites/${sid}/internal-tickets?view=${view}&q=${encodeURIComponent(q)}`),
  setTicketGrouping: (sid: number, mode: "template_component" | "issue_type") => req<{ mode: string }>("PUT", `/api/v2/sites/${sid}/ticket-grouping`, { mode }),
  saveTicketTemplate: (sid: number, title: string, body: string) => req<TicketTemplate>("PUT", `/api/v2/sites/${sid}/ticket-template`, { title, body }),
  markRaised: (sid: number, tid: number, ref: string) =>
    req<{ ok: boolean; raised_ref: string | null }>("POST", `/api/v2/sites/${sid}/internal-tickets/${tid}/raised`, { ref }),
  opsTicket: (runId: number) => req<OpsTicket>("GET", `/api/v2/runs/${runId}/ops-ticket`),
  anchors: (runId: number) => req<Anchors>("GET", `/api/v2/runs/${runId}/anchors`),
  inspect: (sid: number, url: string, live = false) => req<any>("GET", `/api/v2/sites/${sid}/inspect?${new URLSearchParams({ url, live: String(live) })}`),
  pauseRun: (id: number) => req<{ status: string }>("POST", `/api/v2/runs/${id}/pause`),
  resumeRun: (id: number) => req<{ status: string }>("POST", `/api/v2/runs/${id}/resume`),
  retryRun: (id: number) => req<{ status: string }>("POST", `/api/v2/runs/${id}/retry`),
  timeline: (id: number) => req<{ events: { kind: string; message: string; data: Record<string, any>; created_at: string }[];
    minutes: { minute: string; pages: number; errors: number; avg_ms: number | null }[] }>("GET", `/api/v2/runs/${id}/timeline`),
  cancelRun: (id: number) => req<{ status: string }>("POST", `/api/v2/runs/${id}/stop`),
  facts: (runId: number, dataset: string, params: Record<string, string | number>) =>
    req<{ total: number; rows: any[]; summary: { rows: number; unique_urls: number; broken: number; redirects: number } }>(
      "GET", `/api/v2/runs/${runId}/facts/${dataset}?${new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)]))}`),
  imageQc: (sid: number, f: { rule?: string; verdict?: string; decision?: string } = {}) =>
    req<ImageQc>("GET", `/api/v2/sites/${sid}/image-qc?${new URLSearchParams(Object.entries(f).filter(([, v]) => v) as [string, string][])}`),
  imageReview: (sid: number, fixId: number, decision: ImageDecision, note = "") =>
    req<{ rule: string; image_key: string; decision: ImageDecision; fixes_moved: { fix_id: number; from: string; to: string }[] }>(
      "POST", `/api/v2/sites/${sid}/image-qc/${fixId}/review`, { decision, note }),
  imageReviewMany: (sid: number, fixIds: number[], decision: ImageDecision, note = "") =>
    req<{ decision: ImageDecision; images: { rule: string; image_key: string; fix_ids: number[] }[];
      refused: { fix_id: number; why: string }[]; fixes_moved: { fix_id: number; from: string; to: string }[] }>(
      "POST", `/api/v2/sites/${sid}/image-qc/reviews`, { fix_ids: fixIds, decision, note }),
  imagePlaceholders: (sid: number) => req<{ entries: ImagePlaceholder[]; categories: string[]; statuses: string[]; can_edit: boolean }>(
    "GET", `/api/v2/sites/${sid}/image-placeholders`),
  addImagePlaceholder: (sid: number, b: Partial<ImagePlaceholder>) => req<ImagePlaceholder>("POST", `/api/v2/sites/${sid}/image-placeholders`, b),
  editImagePlaceholder: (sid: number, id: number, b: Partial<ImagePlaceholder>) =>
    req<ImagePlaceholder>("PATCH", `/api/v2/sites/${sid}/image-placeholders/${id}`, b),
  deleteImagePlaceholder: (sid: number, id: number) => req<{ deleted: number }>("DELETE", `/api/v2/sites/${sid}/image-placeholders/${id}`),
  exploreSchema: (runId: number) => req<ExploreSchema>("GET", `/api/v2/runs/${runId}/explore/schema`),
  explore: (runId: number, sql: string, offset = 0, limit = 100) => req<ExploreResult>("POST", `/api/v2/runs/${runId}/explore`, { sql, offset, limit }),
  mail: () => req<MailSettings>("GET", "/api/v2/mail"),
  saveMail: (b: MailForm) => req<MailSettings>("PUT", "/api/v2/mail", b),
  testMail: (b: MailForm) => req<{ ok: boolean; to: string[] }>("POST", "/api/v2/mail/test", b),
  extractResults: (sid: number, q = "", offset = 0) =>
    req<ExtractResults>("GET", `/api/v2/sites/${sid}/extract?${new URLSearchParams({ q, offset: String(offset) })}`),
  extractTest: (sid: number, url: string, rules: ExtractRule[]) =>
    req<{ url: string; final_url: string; status: number | null; values: Record<string, string[]> }>("POST", `/api/v2/sites/${sid}/extract/test`, { url, rules }),
  extractCsvUrl: (sid: number, run: number) => `/api/v2/sites/${sid}/extract.csv?run=${run}`,
  schedules: () => req<Schedules>("GET", "/api/v2/schedules"),
  createSchedule: (b: ScheduleForm) => req<{ id: number }>("POST", "/api/v2/schedules", b),
  updateSchedule: (id: number, b: ScheduleForm) => req<{ ok: boolean }>("PATCH", `/api/v2/schedules/${id}`, b),
  deleteSchedule: (id: number) => req<{ ok: boolean }>("DELETE", `/api/v2/schedules/${id}`),
  runSchedule: (id: number) => req<{ started: boolean; run_id?: number; list?: number; note?: string }>("POST", `/api/v2/schedules/${id}/run`),
  sendSummary: (runId: number) => req<{ ok: boolean; to: number; subject: string; report_note: string }>("POST", `/api/v2/runs/${runId}/send-summary`),
  runReports: (runId: number) => req<{ reports: RunReport[] }>("GET", `/api/v2/runs/${runId}/reports`),
  buildReport: (runId: number, kind?: ReportKind) =>
    req<{ building: boolean; id?: number; kind?: ReportKind }>("POST", `/api/v2/runs/${runId}/reports`, kind ? { kind } : undefined),
  siteReports: (sid: number) => req<{ checks: ReportCheck[] }>("GET", `/api/v2/sites/${sid}/reports`),
  queue: (runId: number, state: string, q: string, offset: number, limit = 100) =>
    req<RunQueue>("GET", `/api/v2/runs/${runId}/queue?${new URLSearchParams({ state, q, offset: String(offset), limit: String(limit) })}`),
  // Website Intelligence (WI-1..WI-6): component definitions and what the checks found
  wiStatus: (sid: number) => req<WiStatus>("GET", `/api/v2/sites/${sid}/wi/status`),
  wiComponentsText: (sid: number) => req<string>("GET", `/api/v2/sites/${sid}/wi/components?format=yaml`),
  saveWiComponents: (sid: number, text: string) => req<{ components: unknown[] }>("PUT", `/api/v2/sites/${sid}/wi/components`, { text }),
  wiPricing: (sid: number) => req<WiPricing>("GET", `/api/v2/sites/${sid}/wi/pricing?limit=50`),
  wiFinance: (sid: number) => req<WiFinance>("GET", `/api/v2/sites/${sid}/wi/finance`),
  wiData: (sid: number) => req<WiData>("GET", `/api/v2/sites/${sid}/wi/data?limit=100`),
  sitemapFiles: (sid: number, run: number | null, show: string, q: string, offset: number, limit = 200) =>
    req<SitemapInventory>("GET", `/api/v2/sites/${sid}/sitemap-files?${new URLSearchParams({ ...(run ? { run: String(run) } : {}), show, q, offset: String(offset), limit: String(limit) })}`),
  retryFailed: (runId: number) => req<{ list_id: number; urls: number }>("POST", `/api/v2/runs/${runId}/queue/retry-failed`),
  factsCsvUrl: (runId: number, dataset: string, filter: string) => `/api/v2/runs/${runId}/export/${dataset}.csv?${new URLSearchParams({ filter })}`,
  presets: (sid: number) => req<{ current: string; rate_rps: number | null; pages: number | null; presets: { id: string; label: string;
    description: string; target_rps: number; max_rps: number; estimate: { minutes: number; pages: number } | null }[] }>("GET", `/api/v2/sites/${sid}/presets`),
  patchSite: (sid: number, b: Record<string, unknown>) => req<Site>("PATCH", `/api/v2/sites/${sid}`, b),
  crawlGraph: (sid: number, nodes = 150) => req<CrawlGraph>("GET", `/api/v2/sites/${sid}/crawl-graph?nodes=${nodes}`),
  structure: (sid: number) => req<Structure>("GET", `/api/v2/sites/${sid}/structure`),
  openCrawlFile: (file: File) => { const f = new FormData(); f.append("file", file);
    return req<{ run_id: number; site_id: number; site: string; pages: number; findings: number; new_problems: number }>("POST", "/api/v2/crawl-files", f); },
  customJs: (sid: number) => req<CustomJsResults>("GET", `/api/v2/sites/${sid}/custom-js`),
  customJsCsv: (sid: number) => `/api/v2/sites/${sid}/custom-js.csv`,
  segments: (sid: number) => req<{ run_id: number | null; segments: SegmentRow[]; rules: SegmentRule[] }>("GET", `/api/v2/sites/${sid}/segments`),
  sitemapUrl: (sid: number, run?: number, images = false) =>
    `/api/v2/sites/${sid}/sitemap.xml?${new URLSearchParams({ ...(run ? { run: String(run) } : {}), ...(images ? { images: "true" } : {}) })}`,
  site: (sid: number) => req<Site>("GET", `/api/v2/sites/${sid}`),
  testAlert: (sid: number) => req<{ sent: { channel: string; ok: boolean; status?: number; error?: string }[] }>("POST", `/api/v2/sites/${sid}/alerts/test`),
  convertRecording: (sid: number, code: string, name: string, device: string) =>
    req<{ yaml: string; skipped: string[]; origin: string }>("POST", `/api/v2/sites/${sid}/journeys/convert`, { code, name, device }),
  createTicket: (fixId: number) => req<{ url: string; key: string }>("POST", `/api/v2/fixes/${fixId}/ticket`),
  logs: (sid: number) => req<{ analyses: LogAnalysis[] }>("GET", `/api/v2/sites/${sid}/logs`),
  log: (sid: number, aid: number) => req<LogAnalysis>("GET", `/api/v2/sites/${sid}/logs/${aid}`),
  uploadLogs: (sid: number, files: File[], verify: boolean) => { const f = new FormData(); files.forEach((x) => f.append("file", x));
    f.append("verify", verify ? "true" : "false"); return req<LogAnalysis>("POST", `/api/v2/sites/${sid}/logs`, f); },
  logUrls: (sid: number, aid: number, view: string, bot: string, offset: number, limit = 100) =>
    req<{ total: number; rows: LogRow[] }>("GET", `/api/v2/sites/${sid}/logs/${aid}/urls?${new URLSearchParams({ view, offset: String(offset), limit: String(limit), ...(bot ? { bot } : {}) })}`),
  logCsvUrl: (sid: number, aid: number, view: string, bot: string) =>
    `/api/v2/sites/${sid}/logs/${aid}/urls.csv?${new URLSearchParams({ view, ...(bot ? { bot } : {}) })}`,
  deleteLog: (sid: number, aid: number) => req<{ ok: boolean }>("DELETE", `/api/v2/sites/${sid}/logs/${aid}`),
  loginTest: (sid: number) => req<{ ok: boolean; cookies: number }>("POST", `/api/v2/sites/${sid}/login-test`),
  fetchBacklinks: (sid: number, pages: number) => req<{ run_id: number; pages: number; provider: string }>("POST", `/api/v2/sites/${sid}/backlinks`, { pages }),
  syncTickets: (sid: number) => req<{ moved_to_waiting: number }>("POST", `/api/v2/sites/${sid}/tickets/sync`),
};

export interface LogSummary { lines: number; bot_requests: number; files_skipped: number; first_day: string | null; last_day: string | null;
  bots: Record<string, number>; statuses: Record<string, Record<string, number>>; by_day: Record<string, Record<string, number>>;
  verified: boolean; unverified_dropped: number; addresses?: number }
export interface LogAnalysis { id: number; run_id: number | null; file_names: string[]; summary: LogSummary; created_at: string;
  compare?: { run_id: number | null; not_in_check?: number; not_crawled?: number; check_pages?: number; errors: number; redirects: number } }
export interface LogRow { url: string; bot: string | null; hits: number; last_at: string | null; last_status: number | null; check_status: number | null }
export interface ExploreSchema { views: { name: string; columns: string[] }[]; tables: { name: string; columns: string[] }[];
  examples: { name: string; sql: string }[]; limits: { timeout_s: number; page_max: number; export_max_rows: number } }
export interface ExploreResult { columns: string[]; rows: (string | number | null)[][]; total: number | null; has_more: boolean;
  offset: number; limit: number; elapsed_ms: number }
export interface ExtractRule { name: string; kind: "css" | "xpath" | "regex"; expr: string; value: "text" | "html" | "attr" | "count"; attr?: string }
export interface ExtractResults { run_id: number | null; names: string[]; total: number; pages?: number; filled: Record<string, number>;
  rows: { url: string; http_status: number | null; values: Record<string, string[]> }[] }
export interface ScheduleAlerts { score_drop: number; new_problems: boolean; broken_up: number; failed: boolean }
export interface Schedule { id: number; label: string; source: "sitemap" | "list"; sitemap_url: string | null; url_count: number; host: string;
  site_id: number; schedule: string; timezone: string; when: string; preset: string | null; email: "every" | "alerts" | "off";
  recipients: string[]; alerts: ScheduleAlerts; enabled: boolean; next_at: string | null; last_fired_at: string | null;
  last_status: string | null; last_note: string | null; reading: boolean;
  last_run: { id: number; status: string | null; finished_at: string | null; score: number | null; pages: number | null } | null;
  history: { run_id: number | null; kind: "summary" | "alert" | "failed"; subject: string; reasons: string[]; sent: boolean; error: string | null; created_at: string }[] }
export interface Schedules { schedules: Schedule[]; mail: { ready: boolean; recipients: number };
  lists: { id: number; source: string; label: string; url_count: number; primary_host: string }[];
  presets: { id: string; label: string; rps: number }[]; defaults: ScheduleAlerts; max: number; can_edit: boolean }
export interface ScheduleForm { sitemap_url?: string; list_id?: number; fixed_pages?: boolean; label?: string; schedule?: string;
  timezone?: string; preset?: string | null; email?: Schedule["email"]; recipients?: string[]; alerts?: ScheduleAlerts; enabled?: boolean }
export interface MailForm { enabled: boolean; host: string; port: number; security: "starttls" | "ssl" | "none"; username: string;
  password?: string | null; sender: string; recipients: string[]; attach_report: boolean }
export interface MailSettings extends Partial<MailForm> { enabled: boolean; can_edit: boolean; password_set?: boolean;
  secret_key_set?: boolean; max_attach_mb?: number;
  last_result: { ok?: boolean; error?: string; at?: string; run_id?: number; to?: number; report?: string } }

/* Phase 3.5 Report Centre: the reports the worker can build and keep (package = the complete report ZIP). */
export type ReportKind = "package" | "management" | "full_audit" | "one_sheet" | "non_domain" | "seo_workbook" | "seo_data" | "summary_pdf" | "components" | "content_quality";
export interface RunReport { id: number; run_id: number; kind: ReportKind; label: string; file_name: string;
  status: "queued" | "building" | "ready" | "failed" | "replaced";
  size_bytes: number | null; files: number | null; rows: Record<string, number>; seconds: number | null; error: string | null;
  downloads: number; created_at: string | null; finished_at: string | null; download: string | null }

export interface ReportCheck { id: number; kind: string; status: string; spot: string | null; pages: number | null; score: number | null;
  created_at: string | null; finished_at: string | null; can: { summary: boolean; page_reports: boolean; package: boolean; components?: boolean; content?: boolean };
  package: RunReport | null; package_pending: "queued" | "building" | null }

/* A whole-site check's sitemap files (GET /api/v2/sites/{id}/sitemap-files, qc6.sitemap_inventory). Fields a check made
   before this version didn't record are null. */
export type SitemapValidation = "valid" | "issues" | "invalid" | "too_large" | "not_found" | "unread";
export interface SitemapAttempt { attempt: number; http_status: number; ms: number; result: "ok" | "retried" | "final"; reason: string; wait_s: number }
export interface SitemapFileRow { url: string; parent: string; kind: "index" | "urlset" | null; depth: number | null; outcome: string;
  validation: SitemapValidation; http_status: number | null; classification: string; urls: number | null; size_bytes: number | null;
  duplicates: number; response_time_ms: number | null; content_type: string | null; redirects: number | null; final_url: string | null;
  attempts: number | null; attempt_log: SitemapAttempt[]; lastmod?: { missing: number; invalid: number; future: number } | null; format_issues: string[]; error: string;
  findings: { rule: string; value: string; fix_id: number | null; fix_status: FixStatus | null }[] }
export interface SitemapInventory {
  checks: { id: number; kind: string; status: string; created_at: string; finished_at: string | null }[];
  run: { id: number; kind: string; status: string; created_at: string; finished_at: string | null; spot: boolean } | null;
  state: "none" | "not_read" | "reading" | "no_record" | "ok";
  summary: { complete?: string; files?: number; indexes?: number; outcomes?: Record<string, number>; urls_listed?: number;
    urls_extracted?: number; duplicates?: number; rejected?: number; format_issue_files?: number; cut?: boolean } | null;
  counts: { all: number; problems: number; ok: number; unread: number } | null;
  files: SitemapFileRow[]; total: number; offset: number; limit: number }
export interface RunQueue { run_status: string; started_at: string | null; finished_at: string | null;
  counts: { QUEUED: number; COMPLETED: number; FAILED: number; EXCLUDED: number; TOTAL: number }; total: number; offset: number; limit: number;
  rows: { id: number; url: string; state: string; attempts: number; status: number | null; ms: number | null; done_at: string | null;
    error: string; sitemap: string; links: number | null; sources: string[] }[] }

/* Why the health score is what it is (Phase 3.2): per area, the points the costliest open fixes cost. */
export type ScoreExplain = {
  formula: string; pages_total: number;
  dimensions: Record<string, { score: number; points_lost: number; capped: boolean; fixes: number; weight: number;
    top: { fix_id: number | null; rule: string | null; title: string | null; severity: Severity; pages_affected: number; points: number;
      counts?: FixCounts | null; counts_status?: CountsStatus }[];
    other: { fixes: number; points: number } }>;
};
