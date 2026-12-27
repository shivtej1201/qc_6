---
title: "Sitemap QC — Standard Operating Procedure"
subtitle: "CrawlPulse QC V6 · before, during and after a Sitemap QC run"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Standard Operating Procedure

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | SOP, version 1.1, 27 December 2026 (Sitemap files screen; confirming fixes with a whole-site check) |
| Owner | QC lead |
| Applies to | Every Sitemap QC run on a site in CrawlPulse QC V6 |

## 1. Purpose and outcome

Run Sitemap QC the same way every time, so that results are complete, comparable and verifiable. A run is finished when:

- the whole-site check has completed;
- every sitemap fix has an owner or a decision;
- the results have been exported.

## 2. Roles

| Role | Responsibility |
|---|---|
| QC analyst | Prepares, runs and reviews the check. Assigns fixes. Exports results. |
| Site owner or developer | Corrects the sitemaps and marks fixes **I've fixed it**. |
| QC lead | Reviews blocked or incomplete runs. Approves **Won't fix**. Owns escalation. |
| Administrator | Server settings, access and schedules. |

## 3. Before QC

### Checklist

- [ ] The site exists under **Sites** with the right base address (scheme, host, port).
- [ ] Settings → Site → **Sitemap address** is either empty (QC uses robots.txt) or the exact index address agreed with the site owner.
- [ ] The sitemap address opens in a browser and answers HTTP 200.
- [ ] robots.txt lists the sitemap (`Sitemap: https://…`), or the address is set in Settings.
- [ ] Settings → Discovery → **Most pages in one check** is at least the number of addresses the sitemaps list. Otherwise the tree is cut and some sitemaps are not judged.
- [ ] The crawl speed preset was agreed with the site owner. Do not raise it to finish sooner.
- [ ] Nobody else is running a check on the same site (**Crawl queue**).
- [ ] If the site is behind a CDN that blocks unknown clients, the allow rule has been requested from the site's CDN team. QC does not try to get past a block.

### Inputs to record

- Site name and base address
- Sitemap index address
- Expected number of sitemap files and addresses, if known
- Who asked for the run, and why

## 4. During QC

1. Open **Command Center** for the site and click **Check the site now**. A schedule or an API call with kind `full` is also valid.
   - Do **not** use **New check → Sitemap** or a spot check for Sitemap QC. They do not judge sitemap files.
2. Watch **Live crawl**. The check is queued, then starts. Pages appear once discovery has finished.
3. Note the time if discovery takes longer than expected. One sitemap that never answers adds 15 s, and each one adds another 15 s.
4. Do not cancel the check because of a slow sitemap. A cancelled check judges nothing.
5. If the check fails with `NO_SEEDS`, see Troubleshooting T-05.

### Checklist

- [ ] Status reached **Completed**.
- [ ] Pages checked is in line with the number of addresses expected.
- [ ] No unexpected failure message on Live crawl.

## 5. After QC

1. Open **Problems** and type `sitemap` in the search box. Review every sitemap fix:
   - **What's wrong** and **Why it matters** hold the evidence: the HTTP status, address count, size, or the exact format problems.
   - A **Not scored** badge marks SITEMAP_FORMAT_INVALID. It still needs fixing.
   - Open **Sitemap files** for the same check. Every file the check read is listed with its HTTP status, download result, attempts, response time, addresses, size, redirects, validation and findings. Files under **No clear answer** were not judged: note them as *incomplete*.
2. Assign an owner to each fix, or mark it **Won't fix** with the QC lead's approval.
3. Check **Health & trends** → *What the score is made of* for the points each scored sitemap fix costs.
4. Export:
   - Reports → **Download PDF** (summary);
   - the full workbook (sheets *QC Problems*, *QC Problem Pages*, *Sitemap Progress*);
   - the complete report (ZIP) if it is needed.
5. Record the result:

   | Field | Value |
   |---|---|
   | Check number and date | |
   | Sitemap fixes, open by rule | |
   | Blocked or unreachable sitemaps (Sitemap files → *No clear answer*) | |
   | Overall | Pass / Fail / Incomplete |

   - **Pass:** no open sitemap fix.
   - **Fail:** at least one open sitemap fix.
   - **Incomplete:** any sitemap was blocked, rate-limited, gave a 5xx, timed out, or the tree was cut.
6. After the site owner corrects the sitemaps, open a sitemap fix and click **Check the whole site now** (or run **Check the site now**). One whole-site check covers every fix of the site. *Confirming the fix* shows **Running**, then **Verified**, **Still open** or **Failed**. A fix stays open when the check could not read the whole tree.

### Checklist

- [ ] Every sitemap fix has an owner or a decision.
- [ ] Exports saved with the request.
- [ ] Incomplete runs escalated (section 6).
- [ ] Re-check scheduled after the corrections.

## 6. Escalation

| Situation | First action | Escalate to | When |
|---|---|---|---|
| Sitemap answers 403 or 429 in two checks in a row | Ask the site owner to allow QC's requests | QC lead, then the site's CDN team | after the second check |
| 5xx or timeout on the same sitemap in two checks | Tell the site owner: the file is unreliable for search engines too | QC lead | after the second check |
| Check fails with `NO_SEEDS` | Confirm the sitemap address, or turn on Follow internal links | QC lead | same day |
| Tree cut by the page limit | Raise **Most pages in one check** if the server can handle it | Administrator | before the next run |
| A fix stays open although the site owner says it is fixed | Open the sitemap address yourself and compare it with the evidence | QC lead | after the re-check |
| Results look wrong (a finding with no matching problem) | Collect the check number, the sitemap address and the fix id | Product maintainers (release document §6) | immediately |

## 7. Do and do not

- **Do** use a whole-site check for Sitemap QC.
- **Do** treat 403, 429, 5xx and timeouts as *incomplete*, not as pass or fail.
- **Do not** change the crawl speed, worker counts or limits to finish sooner.
- **Do not** expect a URL-list check or spot check to verify sitemap fixes.
- **Do not** report SITEMAP_FORMAT_INVALID as affecting the score. It is not scored.
