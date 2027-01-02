# QC V6 User Guide

Task by task: what to click, what you will see, what it means. Screen names are exactly as in QC's menu.

## 1. Find your way around

The menu has eight groups. **Ctrl+K** (or **/**) jumps to any screen, fix or page by name. On a phone the menu slides
in from the top bar, with Check, Problems and Tickets as bottom tabs.

| Group | Screens |
|---|---|
| Overview | **Command Center** (home: health, what needs you today), **Sites** |
| Crawl | **New check**, **Live crawl**, **Crawl queue**, **Schedules**, **History** |
| Intelligence | **Health & trends**, **Performance**, **SEO report**, **All pages**, **Sitemap files**, **Components**, **Links**, **Images** |
| Work | **Problems** (the fixes), **Tickets** |
| Reports | **Reports** (the Report Centre), **Email summary** |
| Data | **Search growth**, **Log files**, **Journeys**, **Data explorer**, **Custom search** |
| Settings | **Settings**, **Connections**, **Account** (QC's own sign-in only), **Design system** |

Screens show the site of the check you opened last; **Sites** switches site.

## 2. Run a check

1. Open **New check**.
2. Choose **Sitemap** and paste its address (an index is followed to every sitemap it lists), or **One page**, or
   **Upload a sheet** (CSV, TSV, TXT or Excel .xlsx; addresses in any column).
3. QC lists the addresses as it reads them. **Download URLs** gives the list as Excel or CSV.
4. Pick a **Speed**. Each shows how long this list will take. Standard (12 requests a second) is chosen below
   50,000 pages, Large site (16, rising to 18 while the site keeps up) from 50,000.
5. **Start crawling.** **Live crawl** shows pages done, speed and time left, every second.
   **Pause**, **Resume** and **Cancel** take effect within seconds; nothing already checked is lost.

QC slows down by itself when the site answers slowly or says "too many requests", follows robots.txt, and identifies
itself honestly (`QC-Audit/6.0`). If a CDN challenges it, QC stops and tells you the allow rule to add; it never
tries to get around bot protection.

**Spot check** (**Check pages** on Command Center or All pages): paste a few addresses or upload a sheet. A spot
check judges only the pages it looked at. It never closes a fix for a page it didn't see, and site-wide rules
(orphan pages, duplicates across pages, llms.txt) wait for a full check.

**If the connection drops** during a check, QC pauses it and carries on by itself when the site or the database is
back. Nothing checked is lost.

## 3. Read the result

When a check finishes, **New check** shows four numbers (pages not OK, broken links, broken images, redirecting
links, each with how many pages have one), the top problems with what to do, and an **Ops ticket** tab ready to copy.

- **Command Center**: the health score, what changed since the last check, and what needs a person.
- **Health & trends**: scores over time, per dimension. Every number says what it is based on; every chart has a
  table view.
- **All pages**: every page of the check, filterable (answer, page type, indexable, canonical, open fixes), with
  what is new, gone or changed since the previous check.
- **SEO report**: every SEO element per page, with Download for the PDF and the detailed data workbook.
- **Links** and **Images**: every link and picture found, with its status.

### What a problem's labels mean

| Label | Meaning |
|---|---|
| Severity (Critical, High, Medium, Low) | how bad the problem is where it occurs |
| Priority (P0–P4) | what to do first: severity, reach and effort together (see the Quick Reference) |
| **not scored** | a newer rule that is reported but never changes a score (owner decision D4) |
| **Needs manual review** | QC is not sure; a person decides. Never counted as a confirmed defect |
| Basis: Measured / Rule-based / Heuristic | in the data workbook only: how QC knows. A measurement, a definite rule on the HTML, or a likely sign a person should confirm |

## 4. Work on fixes (Problems)

QC groups findings into **fixes**: one per root cause, not one per row. A broken link used on 900 pages is one fix.

1. Open **Problems**. Filter by severity, priority, dimension, status or owner.
2. Open a fix. The **drawer** says what is wrong, why it matters, how to fix it and how QC will know it is fixed, with
   the affected pages and evidence (screenshots for browser findings).
3. Give it an **owner** and move it along:

| Status | Who sets it | Meaning |
|---|---|---|
| Open | QC | found and not yet worked on |
| In progress | a person | someone is on it |
| Fixed, waiting for a check | a person | the change is live; the next check confirms it |
| Verified | **only QC** | a check saw the pages and the problem is gone. A person can't set it: it needs evidence |
| Won't fix | a person | accepted as it is (say why in a comment) |
| Back again (regressed) | QC | was verified, then found again |

A spot check verifies only the pages it saw. A page QC couldn't judge (no answer, robots-blocked, rule not run) keeps
the fix as it is: missing evidence is never a pass.

## 5. Raise tickets

**Tickets** holds **one ticket per issue type**, not per address: all redirecting links are one ticket, all broken
links another. Each is numbered (QC-0001 …), written from the site's ticket template (issue, priority, reach, the
first 20 addresses with their status, steps to reproduce, expected, actual, how to fix), and has **Download
attachment (Excel)** with every affected address.

1. Copy the ticket into your team's tool and attach the sheet.
2. Type the number it got there and press **Mark raised**.
3. QC closes the ticket itself when a check finds none of its addresses failing.

With a GitHub or Jira token set (see the Admin guide) the fix drawer also has **Create ticket**.

## 6. Download reports

Open **Reports** (the Report Centre), or **Download report** on New check, All pages or SEO report.

| Report | For | Notes |
|---|---|---|
| Management report (Excel) | presenting | dashboard, pivot summary, non-200 responses, tickets, problem links |
| Full audit workbook (Excel) | the detail | Summary, Ops Ticket, Broken Links, Broken Images, Redirects, Pages Not OK, then the V5 layout |
| One sheet (CSV / Excel / ZIP) | sharing rows | one row per problem and page; ZIP is about a fortieth of the size |
| PDF summary | leadership | printed by the local Chromium |
| **Detailed SEO data workbook (Excel)** | SEO analysts | sheets 01–24; see the [Data Workbook Guide](03_DATA_WORKBOOK_GUIDE.md) |
| All links (CSV) | very large sites | every link of the check, when there are more than one sheet holds |
| All data as CSVs (ZIP) | machines, archives | every link-level file |

A sheet longer than Excel's 1,048,576 rows goes on over numbered sheets with the same header; Contents lists each part.

**Times in reports** are in the site's time zone, and the zone is named beside them: `21:45 IST` in PDF files and
e-mails; in Excel, titles such as *Check started (Asia/Kolkata)* and the date cells themselves. CSV files keep UTC
text. The zone is the server's `QC6_TIMEZONE` unless the site has its own (Admin guide).

**File names** from the Report Centre say what is inside: the report, the site, the check number and when the check
ran, in the site's time zone, e.g. `qc-content-quality-shop.example.test-check-12-2027-01-02-2145-IST.xlsx`.
Reports made before this change keep their old names.

## 7. Compare two checks

**History** lists past checks; pick two to see fixes new, confirmed, still open and back again, and pages new, gone
or changed. **All pages** shows the same per page.

## 8. Images

See the [Image QC Guide](04_IMAGE_QC_GUIDE.md): QC's verdict, your decision (one or many at once), the cropped
preview in the drawer.

## 9. Settings you may touch

**Settings** has every site option on one screen: name, sitemap, speed preset, page limits, timeouts, retries,
visitors, cookie banner answer, Search Console property, brand terms, schedule and alerts. A value saved here wins
over the server's environment value within a minute; **Reset** brings the environment value back. Keys and passwords
are never entered here: they stay in the server's environment (Admin guide).

## 10. Deleting

- A past check: **Live crawl** or **History** → Delete.
- A whole site: open one of its checks → Delete … and all its checks (type the site's name).
- **Clear all data** (bottom of the menu, owners only; type DELETE): erases every site, check, report, problem and
  ticket and their files. Sign-in accounts and the audit log stay. It can't be undone and is refused while a check runs.

Fixes with comments or a ticket are kept when a check is deleted.
