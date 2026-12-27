---
title: "Sitemap QC — Functional Documentation"
subtitle: "CrawlPulse QC V6 · what Sitemap QC does, in plain terms"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Functional Documentation

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | Functional documentation, version 1.1, 27 December 2026 (functional completion: whole-site fix confirmation, Sitemap files screen, retries, `<lastmod>` forms) |
| Audience | QC analysts, SEO leads, product owners |

## 1. Purpose

A sitemap tells search engines which pages a site wants them to find. Sitemap QC checks that the site's sitemaps are reachable, readable, within the limits and correctly formed. It reports each problem as a fix that the team can own, track and have verified by the next check.

## 2. Terms

| Term | Meaning |
|---|---|
| Sitemap | An XML file that lists page addresses (`<urlset>`). |
| Sitemap index | An XML file that lists other sitemaps (`<sitemapindex>`). An index can list further indexes (nested). |
| `<loc>` | The address of one page, or of one sitemap in an index. |
| `<lastmod>` | The date a page last changed, in W3C format (`2026`, `2026-12`, `2026-12-01` or `2026-12-01T10:00:00+00:00`). Optional. |
| Whole-site check | A check started with **Check the site now**, by a schedule, or by the API with kind `full`. Only this kind of check runs Sitemap QC findings. |
| Finding | One problem found by one check. |
| Fix | One thing to fix, tracked across checks. A sitemap fix is about one sitemap file and one rule. |
| Verified | A later check judged the sitemap and the problem was gone. |
| Conclusive answer | An answer that is the site's own statement about the file: read fine, 404/410, unreadable, or too large. A 403, 429, 5xx, timeout or network error is not conclusive. |
| Scored / not scored | Whether a fix lowers the health score. |

## 3. What a whole-site check does with sitemaps

1. **Finds the sitemaps.** It uses the **Sitemap address** in Settings if one is set. Otherwise it uses the `Sitemap:` lines in robots.txt, and otherwise `/sitemap.xml` on the site.
2. **Reads every file.** It follows sitemap indexes up to 5 levels deep, follows redirects, and opens gzip files. A transient failure (timeout, failed connection, 429, 502, 503, 504) is asked again, at most 3 times (a timeout twice), one file at a time; a 404, 410, 403, 500, invalid file or safety refusal is not.
3. **Validates each file** against the sitemaps.org protocol: well-formed XML, the right namespace, absolute http(s) addresses, valid dates, only allowed elements, at most 50,000 addresses and 50 MB, and no repeated addresses.
4. **Keeps a record of every file** with the check: address, parent, type, HTTP status, outcome, addresses found, size, response time, redirects, attempts, repeats and format problems.
5. **Raises findings** for problems that are the site's own answer about a file.
6. **Checks the pages** the sitemaps list, up to the check's page limit.
7. **Updates the fixes.** Problems found again stay open. Problems that are gone are verified, but only when every sitemap file gave a conclusive answer.
8. **Updates the health score.** Scored sitemap fixes lower the Technical dimension.

## 4. The four sitemap rules

| What you see in Problems | Rule | Severity | Scored | When it is raised |
|---|---|---|---|---|
| A sitemap could not be fetched | SITEMAP_UNAVAILABLE | High | Yes | A sitemap address answers 404 or 410. |
| A sitemap is over the size limit | SITEMAP_TOO_LARGE | High | Yes | One file lists more than 50,000 addresses or is over 50 MB. |
| A sitemap lists the same address more than once | SITEMAP_DUPLICATE_URLS | Low | Yes | An address is listed again in the same file or in an earlier sitemap of the site. |
| A sitemap doesn't follow the sitemap format **(Not scored)** | SITEMAP_FORMAT_INVALID | Medium | No | Broken XML, not a sitemap, empty file, wrong namespace, empty, relative or non-http(s) addresses, invalid dates, or elements the protocol does not allow. |

Each fix shows four texts:

- **What's wrong**
- **Why it matters**, with the exact evidence, for example "HTTP 410: the sitemap address doesn't exist"
- **How to fix**, naming the sitemap address
- **How we'll know**

## 5. What does *not* raise a finding

| Situation | What QC does | Why |
|---|---|---|
| The sitemap answers 403 or 429 | Records the file as *blocked*. No finding. Existing fixes are held. | The site or its CDN refused QC. That says nothing about the file. |
| The sitemap answers 5xx | Records *server_error*. No finding. Fixes held. | Often temporary. |
| No answer within 15 s, DNS, TLS or connection failure | Records *unreachable*. No finding. Fixes held. | Network problem, not a file problem. |
| A child address fails the safety check (private address, other scheme, host that does not resolve) | Records *rejected*. Not fetched. | QC never fetches unsafe addresses. |
| The check reached its page limit before reading every sitemap | Problems found are raised. Sitemaps not read are not judged. | The check cannot speak for files it did not read. |

## 6. Other sitemap-related problems

These come from the page analysis, not from the sitemap file reader. They are listed so that users know where they come from.

| Rule | Severity | Meaning |
|---|---|---|
| NOT_IN_SITEMAP | low | A crawled page is missing from the sitemaps. |
| ROBOTS_TXT_SITEMAP | low | robots.txt names no sitemap. |
| SITEMAP_URL_REDIRECTS, SITEMAP_URL_BLOCKED_BY_ROBOTS, SITEMAP_URL_PRIVATE | medium | A page in the sitemap redirects, is blocked by robots.txt, or is private. |
| SITEMAP_URL_NOT_HTML, SITEMAP_URL_PARAMETERS | low | A page in the sitemap is not HTML, or has parameters. |
| SITEMAP_SLASH_DUPLICATE | medium | The same page is listed with and without a trailing slash. |

Three V5 rules appear only for sites imported from V5. No V6 check raises them:

- SITEMAP_LASTMOD_INVALID
- SITEMAP_LASTMOD_FUTURE
- SITEMAP_LASTMOD_MISSING

## 7. Fix statuses

| Status | Set by | Meaning |
|---|---|---|
| Open | the check | Found and not yet handled. |
| In progress | a person (**Start working**) | Someone is on it. |
| Waiting for check | a person (**I've fixed it**) | The team says it is fixed. The next whole-site check decides. |
| Verified | the check | The sitemap was judged and the problem is gone. |
| Open again (regressed) | the check | A verified problem came back. |
| Won't fix | a person | Accepted as is. |

## 8. Where results appear

| Place | What it shows |
|---|---|
| Live crawl | Progress and the result of the check: pages, real-browser visits, duration. |
| Problems | Every sitemap fix with severity, a Not scored badge where it applies, status and history. Use the search box ("sitemap") to list them. |
| Command Center | Health score, open fixes, latest check. |
| Health & trends | What the score is made of, including sitemap fixes and their points. |
| Sitemap files | Every sitemap file of a whole-site check: type, HTTP answer, read or not, addresses, size, time, redirects, attempts, validation and findings, with filters and a detail panel per file. |
| History, and Compare two checks | Every check, and differences between two checks. |
| Reports | Summary PDF, the complete report (ZIP), and workbooks. Sitemap fixes are in *QC Problems* and *QC Problem Pages*; pages per sitemap in *Sitemap Progress*. |

Not available yet: a workbook sheet that lists every sitemap file. The **Sitemap files** screen shows them; for the fixture checks this package also provides `excel/SITEMAP_QC_RESULTS.xlsx`.

## 9. Business rules (fixed)

- Severity and scoring come from the rule catalogue. Analysts cannot change them.
- SITEMAP_FORMAT_INVALID is medium and not scored, by owner decision on 26 December 2026.
- One finding per rule and sitemap file, however many entries in the file are wrong.
- A sitemap fix is never verified by a spot check or a URL-list check. From its panel it offers **Check the whole site now**, which starts a whole-site check or joins the one under way, never a second one.
- The fix panel shows the verification state: not checked yet, check under way, verified, still open (with the reason) or check didn't finish.
- A sitemap fix is verified only when the re-check read the whole sitemap tree with conclusive answers.
- Retries change nothing about what a file's answer means: a file that recovers on a later attempt is judged on that answer; one that never gives a clear answer stays not judged.
