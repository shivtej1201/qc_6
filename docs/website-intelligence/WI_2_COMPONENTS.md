# Website Intelligence — WI-2: components observed in four views

For a site with component definitions (WI-1), each coverage or full check now records where each component is
found, per page:

* **in the server HTML**, on every crawled page;
* **in a real browser**, on a sample of pages (owner decision D2).

The check derives one status per component and page (`qc6.wi.status`) and stores it in `wi_observations`. No
findings, fixes or score changes come from this step.

## Views

| View | Where | When |
|---|---|---|
| `ssr` | every 2xx HTML page | during the crawl, from the HTML already fetched (`qc6.wi.observe.SsrObserver`); no extra request |
| `dom` | sampled pages | in the browser, right after the document is parsed |
| `hydrated` | sampled pages | after load, plus up to 3 s for the network to go quiet |
| `visible` | sampled pages | a matched element has a size and isn't `display:none`, `visibility:hidden` or `opacity:0` |

The browser only reads the page. It never clicks, types or submits anything; interactions come in WI-5.

## The browser sample

* The first `wi_per_template` pages of each page type, sorted by address, so each check opens the same pages. The
  default is 3 and the maximum 50; 0 turns the browser views off.
* Plus the site's own list `wi_urls`: up to 200 full addresses. Only pages that are part of this check are opened,
  and the summary counts the ones that weren't (`wi_urls_not_in_check`).
* Both settings are site settings, changed with `PATCH /api/v2/sites/{id}`.
* At most 2,000 pages a check, opened by 3 tabs (`QC6_WI_TABS`).

The browser is polite and guarded in the same way as the custom JavaScript stage:

* the same per-host request budget, robots.txt Crawl-delay included;
* the same SSRF route guard as the visits;
* images, media and fonts aren't downloaded;
* a page gets 20 s to load.

A paused check resumes without opening the pages it already read.

## Status per page

Each component on each page gets one status, from the rules in WI-1:

* **Present:** found in any view where it is expected.
* **Not present:** a `required` component missing from all four views. This needs the browser, so only sampled
  pages can show it.
* **Not verified:** missing from the server HTML on a page the browser didn't open. The evidence says why:
  * "Not in the browser sample";
  * "Browser views are off for this site";
  * "The browser could not be started: …";
  * "Page did not load in the browser: …";
  * the page's server HTML couldn't be read for components.
* **Broken:** a `forbidden` component that was found.
* **Not applicable:** not expected on this page, and not found. These rows aren't stored.

Each row's evidence also flags two things:

* `client_only`: found by the browser but not in the server HTML, so crawlers that read only the HTML miss it;
* `hidden`: in the DOM after the scripts ran, but not shown.

**No browser is never a pass.** If no browser can start, the check still completes. Pages whose server HTML lacks a
component are Not verified, with the reason, and the summary says `wi_browser_unavailable: true`. A test checks this.

**This stage never fails a check.** An error in it is written to the check's timeline ("Your components could not
be checked: …") and to its summary (`wi_error`), and the check carries on. A database outage still pauses the check,
as it does everywhere else.

## Storage

In `wi_observations`, one row per component, page and view:

* the view's row holds `found` (true / false);
* the `ssr` row holds the page's status and evidence;
* `value.text` keeps the first match's text: at most 160 characters, redacted (`qc6.wi.redact`).

Each check replaces its own rows, so a resumed check doesn't duplicate them.

## API

| Method | Path | What |
|---|---|---|
| GET | `/api/v2/sites/{id}/wi/status?run=` | Per component: pages per status; pages sampled, client-only and hidden; label, type, expectation, priority, owner; and the WI components score (`qc6.wi.weights`, apart from the health score) |
| GET | `/api/v2/sites/{id}/wi/observations?component=&status=&run=&offset=&limit=` | One component's pages: status, each view (true / false / null when not observed), server and browser text, evidence |

Without `run`, both use the site's latest check that has component results. An unknown status is a 400; a check
without results is a 404.

## Cost

Measured locally on a 94 kB page with 20 components of 2 selectors each (`SsrObserver.run`, 50 runs):

| Page | Before the speed-ups | Now |
|---|---|---|
| every class selector matches | 12.4 ms | 2.6 ms |
| no selector matches | 12.4 ms | 3.8 ms |
| attribute selectors that match | — | 9.9 ms |

Two speed-ups, each checked by tests to give exactly the same elements as cssselect:

* **A per-page class index.** Plain `.name` selectors are looked up in an index built in one pass over the page.
* **A literal-word pre-filter.** A selector whose class names, ids or attribute names aren't in the page can't match,
  so it isn't evaluated.

The server-HTML view runs only for sites with components. Sites without them do no extra work.

## Not in this step

* `WI_` problems with fix tracking (for example a required component missing on a page type, or a component only in
  client-side HTML): the next step, registered unscored.
* Mobile browser views (desktop only for now), screenshots (D5's evidence cap), API capture (WI-3), pricing and
  finance values (WI-4), interactions (WI-5), screens and reports (WI-6).
