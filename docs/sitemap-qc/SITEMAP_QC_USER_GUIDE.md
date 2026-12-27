---
title: "Sitemap QC — User Guide"
subtitle: "CrawlPulse QC V6 · running Sitemap QC and acting on the results"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — User Guide

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | User guide, version 1.1, 27 December 2026 (functional completion: whole-site fix confirmation, Sitemap files screen, retries, `<lastmod>` forms) |
| Audience | Anyone who runs checks or fixes sitemap problems |

Every screenshot in this guide was taken from the real app, running checks on local test sites (`faulty-site.test`). The numbers in the screenshots are real results of those checks.

## 1. Before you start

- You need a site under **Sites**. Pick it in the site selector at the top left.
- QC finds the sitemap by itself from robots.txt. To use a specific sitemap, open **Settings** and fill in **Sitemap address**, for example `https://www.example.com/sitemap_index.xml`. Leave it empty to let QC find it.

![Settings: the Sitemap address field (empty: QC finds it from robots.txt)](screenshots/01-configuration-sitemap-address.png)

## 2. Start Sitemap QC

1. Open **Command Center**.
2. Click **Check the site now**. This is a whole-site check. It reads every sitemap, checks the pages, and judges sitemap problems.

![Command Center: the "Check the site now" button starts a whole-site check](screenshots/02-entry-point-command-center.png)

Other ways to start a whole-site check are a **schedule** and the API. **New check → Sitemap** and spot checks only check pages: they do not judge the sitemap files.

## 3. Follow the check

The app opens **Live crawl**. The check is queued first. QC then reads the sitemaps and starts visiting pages.

![Live crawl: the check is queued](screenshots/03-running-queued.png)

![Live crawl: pages are being checked](screenshots/04-running-in-progress.png)

Reading the sitemaps usually takes a few seconds. A sitemap that never answers adds 15 seconds, and QC asks it once more (another 15 seconds) before it moves on. A busy server (429, 502, 503, 504) is asked up to 3 times, waiting as long as the site asks, up to 30 seconds.

When the check finishes, Live crawl shows **Completed** with the pages checked, the real-browser visits, and how long it took.

![Live crawl: check #1 completed (33 pages, 56 s)](screenshots/05-completed-check-1.png)

## 4. See which pages came from the sitemaps

**All pages** lists every page checked. The *Found via* column says **Sitemap** for pages taken from the sitemaps.

![All pages: pages found via the sitemap](screenshots/06-inventory-pages-found-via-sitemap.png)

**Sitemap files** (under *Intelligence*) lists every sitemap file a whole-site check read: its type (index or pages), the HTTP answer, whether it was read, the addresses it lists, its size, the response time, redirects, how many times QC asked, the validation result and its sitemap problems. Pick another check at the top right. *With problems* shows the files with a finding, format notes or no clear answer; *No clear answer* shows the files QC could not judge (refused, rate-limited, server error, no answer, not fetched).

![Sitemap files: every file of check 13](screenshots/24-sitemap-files.png)

![Sitemap files: only the files with problems](screenshots/25-sitemap-files-problems.png)

Click a file to see its details: where it is listed, what happened, each attempt and why QC asked again or stopped, the format notes, and its findings with a link to each problem.

![A sitemap file that timed out: two attempts, not judged](screenshots/26-sitemap-file-detail.png)

The screen shows checks made with this version in full. For older checks, type, response time, redirects and attempts were not recorded and stay empty.

## 5. Review sitemap problems

1. Open **Problems**.
2. Type `sitemap` in the search box (*Find a fix or page type*).

Each row is one problem in one sitemap file, worst first.

![Problems filtered to sitemap problems](screenshots/07-findings-list-sitemap.png)

Click a row to open it. The panel shows:

- **What's wrong**
- **Why it matters**, with the evidence: here "HTTP 404: the sitemap address doesn't exist"
- **How to fix**, naming the sitemap address
- **How we'll know**
- the sitemap address under *Example pages*
- the fix's history

![A sitemap could not be fetched: details and evidence](screenshots/08-finding-detail-unavailable.png)

Format problems carry a **Not scored** badge. They do not lower the health score, but search engines may still skip the file, so fix them too.

![A sitemap doesn't follow the sitemap format: Not scored](screenshots/09-finding-detail-format-not-scored.png)

What each problem means:

| Problem | Rule | Severity | What to do |
|---|---|---|---|
| A sitemap could not be fetched | SITEMAP_UNAVAILABLE | High | Publish the file, or remove the address from the index |
| A sitemap is over the size limit | SITEMAP_TOO_LARGE | High | Split it into files of at most 50,000 addresses and 50 MB, listed in an index |
| A sitemap lists the same address more than once | SITEMAP_DUPLICATE_URLS | Low | List each address once |
| A sitemap doesn't follow the sitemap format | SITEMAP_FORMAT_INVALID | Medium, not scored | Fix the XML, namespace, addresses, dates or elements named in the evidence |

## 6. Assign and track

In the problem panel:

| Button | What it does |
|---|---|
| Owner picker | Choose who owns the fix. |
| **Start working** | Status becomes *In progress*. |
| **I've fixed it** | Status becomes *Waiting for check*. The next whole-site check decides. |
| **Won't fix** | Accept it as is. Agree this with your QC lead. |
| **Check the whole site now** | Shown instead of *Check this fix now* for sitemap problems (and other problems that depend on the whole site). Starts a whole-site check, or joins the one already under way: QC never starts a second. The fix is verified only if that check reads every sitemap file and the problem is gone. |
| **Check this fix now** | Page problems only: a spot check of the fix's pages. It confirms the fix when every page is clean. Unchanged. |

**Confirming the fix** in the panel shows where it stands, and updates by itself while a check is under way:

| State | Meaning |
|---|---|
| Not checked yet | Nobody has asked for a check from this fix yet. |
| Check under way | The check is queued, running or paused. The panel links to it. |
| Verified | A whole-site check confirmed it. The panel links to that check. |
| Still open | The check found the problem again, or could not judge it (for example, a sitemap file was refused or timed out). The reason is shown. |
| Check didn't finish | The check failed or was cancelled. It decided nothing; start it again. |

A sitemap problem shows why: it depends on the whole site, so checking its pages alone cannot confirm it.

![The fix panel before a check](screenshots/19-fix-confirming-not-checked.png)

![Still open: the whole-site check found it again](screenshots/20-fix-still-open.png)

![Verified by the whole-site check, with its history](screenshots/21-fix-verified-history.png)

## 7. Check the score

**Command Center** shows the health score.

![Command Center after check #1: health 44 of 100](screenshots/10-score-command-center-check-1.png)

**Health & trends** → *What the score is made of* lists the points each problem costs. Here two over-the-limit sitemaps and two missing sitemaps cost 2.1 Technical points each, on a 33-page check.

![Health & trends: sitemap problems in the score breakdown](screenshots/11-score-breakdown-health.png)

## 8. Export the results

Open **Reports**:

- **Download PDF** gives the summary report for people.
- **Download complete report (ZIP)** gives the full package.
- The *Report Centre* builds the Excel workbooks:
  - *Full audit workbook* has the sheets *QC Problems*, *QC Problem Pages* and *Sitemap Progress*.
  - *Management report* is the other workbook.

![Reports for check #1](screenshots/12-report-export-check-1.png)

## 9. After the sitemaps are corrected: verify

1. Ask the site owner to publish the corrected sitemaps.
2. Click **Check the site now** again.
3. When the check completes, open **Problems → Verified**.

![Check #5 completed after the corrections (50 pages, 41 s)](screenshots/13-completed-check-5-after-fixes.png)

All 13 sitemap problems of check #1 moved to **Verified**:

![Problems → Verified: 13 sitemap fixes](screenshots/14-fix-verification-verified-list.png)

The fix panel shows **Verified**, and the history says "The check confirmed it's fixed".

![A verified sitemap fix](screenshots/15-fix-verification-detail.png)

![Command Center after check #5: health 48, 13 confirmed fixed](screenshots/16-score-command-center-check-5.png)

**History** lists both checks. **Compare two checks** shows what changed between them.

![History: check #1 and check #5](screenshots/17-history-two-checks.png)

![Reports for check #5](screenshots/18-report-export-check-5.png)

A fix is verified only if the re-check read **every** sitemap file with a clear answer. If any sitemap answered 403, 429 or 5xx, or did not answer, QC keeps the fixes as they are and does not guess.

## 10. FAQ

**Which check runs Sitemap QC?**
**Check the site now**, a schedule, or the API with kind `full`. New check → Sitemap and spot checks do not judge sitemap files.

**QC did not find my sitemap.**
Add a `Sitemap:` line to robots.txt, or fill in Settings → **Sitemap address**. Without either, QC tries `/sitemap.xml`.

**The check failed with "NO_SEEDS: No pages found in the sitemap".**
QC found no pages to check. Set the sitemap address, upload a URL list, or turn on **Follow internal links** under Settings → Discovery.

**A sitemap answered 403 or 429. Why is there no problem for it?**
The site or its CDN refused QC. That says nothing about the file, so QC raises nothing and keeps existing fixes unchanged. Ask the site owner to allow QC.

**Why is the format problem "Not scored"?**
By decision of the product owner, SITEMAP_FORMAT_INVALID is medium severity but does not count in the score. Fix it anyway: search engines may skip the file.

**I fixed the sitemap but the problem is still open.**
Open the fix and click **Check the whole site now** (or run **Check the site now**). Read *Confirming the fix*: it says whether the check found the problem again or could not judge it. If the problem is still open after the whole-site check, open the sitemap address yourself and compare it with the evidence in *Why it matters*.

**Does QC check future `<lastmod>` dates?**
QC checks that each date is a real W3C date (`2026`, `2026-12`, `2026-12-01` or a full date and time with a time zone). It counts dates more than a day in the future, and entries without a date, and shows both in **Sitemap files** for each file. Neither raises a problem: the date is optional, and a future date is still a valid date.

**My site has more than 300,000 pages.**
The check stops reading sitemaps at **Most pages in one check**. Sitemaps after that point are not judged. Raise the limit only if the server can handle the larger check.

**Can I see a list of every sitemap file?**
Not in the app. The data is saved with each check. Ask a maintainer, or see `excel/SITEMAP_QC_RESULTS.xlsx` for the test checks in this package.
