# Troubleshooting and FAQ

## Troubleshooting

| What you see | Why it happens | What to do |
|---|---|---|
| The check is **paused** by itself | the connection to the site or the database dropped | wait: QC carries on when it is back, and nothing is lost. If it stays paused, check the network, then **Resume** |
| "Access challenged" / the site blocks QC | a CDN or firewall challenged QC's requests | QC stops by design. Send the site owner the allow rule QC shows (user agent `QC-Audit/6.0`, header `X-QC-Audit`) |
| "The worker isn't running" | the worker window was closed or it stopped | start QC again (`start.bat` / `start.command`). A check it was running goes back to the queue and continues |
| A new check says another check of the site is running | one site runs one check at a time | pause or cancel the other check, or wait |
| The check is much slower than the estimate | the site answers slowly or says "too many requests"; QC slows down on purpose | leave it; to go faster the site owner must allow more. Don't raise the speed for a site that is struggling |
| A fix didn't close after it was fixed | the check didn't see those pages (spot check, page limit, page without an answer, browser sample) | run a whole-site check. Only a check that saw the pages can verify |
| A fix says **Back again** | it was verified, then found again | treat as P1; find out what brought it back (a release, a template, content) |
| Workbook 24 Reconciliation says **Differs** | the workbook's count and the database's count disagree | don't present the figures; report with the check number (SOP §10) |
| A workbook column says **NOT RECORDED** | the check was made before QC kept that value | run a new check for the value; it isn't a pass |
| 06 Link Details shows fewer links than the check has | more links than one Excel sheet holds: only links with a problem are listed | **All links (CSV)** has every link |
| A sheet ends with `_2`, `_3` | more rows than Excel's 1,048,576 | nothing is cut; the parts continue with the same header |
| An image rule shows nothing for a page | that page wasn't in the browser sample (up to 25 pages per template) | expected; the fix there stays as it is |
| Vision rules never report | no AI provider is set | set one (Admin Guide §3); they are optional |
| Bulk review refused some problems | they aren't image problems of this site | the rest were applied; the refused ones are listed |
| Saved passwords stopped working after a move | the encryption key changed | restore `var/secret.key` (or `QC6_SECRET_KEY`) from the backup, or enter them again |
| "Keep screen awake" says it can't | the browser allows it only on https or on the same computer | open QC on 127.0.0.1 / localhost, or over https |
| macOS says `start.command` can't be opened | it was downloaded | right-click → Open once |

## FAQ

**Why do report times differ from the server's log times?**
Reports show times in the site's time zone and name it (`IST`, `Asia/Kolkata`); server logs and CSV files use UTC.
Both are the same moment.

**How do I keep a copy of everything before moving QC?**
`python -m qc6.admin backup` saves the database and the stored files; `verify-backup` checks a copy and `restore`
puts it back (Admin guide §5). Make the backup when no check is running.

**Does "Needs manual review" count as a defect?**
No, never: not in a report, not in a score, not even after a person confirms it in bulk. QC's verdict stays; a
person's decision is stored next to it.

**Why can't I set a fix to Verified?**
Because it needs evidence. Only a check that saw the pages, and found the problem gone, can verify.

**What does "not scored" mean?**
The rule is newer. It is reported and shown, but it never changes a score (decision D4). The SEO weights (35 / 25 /
20 / 10 / 10) are unchanged.

**Why does a spot check not close anything site-wide?**
Site-wide rules (orphan pages, duplicates across pages, llms.txt) need every page. A spot check judges only the pages
it saw.

**Is a page QC couldn't check a pass?**
No. No answer, robots-blocked, not in the sample or not checked is never counted as a pass. On workbook sheet 23
each page is in exactly one state.

**Is the Pivot Summary a real Excel PivotTable?**
No. It is a set of pre-aggregated tables, labelled so. The writer QC uses can't create PivotTables.

**Has the workbook been checked in Microsoft Excel?**
It is read back and recalculated with LibreOffice in the tests. It has not been validated in Microsoft Excel itself.

**Does QC send my data anywhere?**
Only to the services you configure (an AI provider, PageSpeed Insights, Search Console, GitHub / Jira, SMTP). By
default the AI runs locally (Ollama). Crawl data stays in your data folder and database.

**Why did QC make one request to `/llms.txt`?**
The owner approved one request per whole-site check. It follows robots.txt, takes a slot in the site's pacing, goes
through the same SSRF-safe client, reads at most 512 KB, and is never made by a spot check or a paused check.

**What is the largest check QC has run?**
The crawl engine has been proven at 300,000 pages (3 h 22 min). No 500,000-page benchmark has been run.

**Where are the older Word SOP and guide?**
`docs/sop/`. They are correct for what they cover, but predate the features since November 2026. This handbook
covers those.
