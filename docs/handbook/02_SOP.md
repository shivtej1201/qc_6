# QC V6 Standard Operating Procedure (SOP)

| | |
|---|---|
| Applies to | everyone who runs QC, reviews its results or changes QC itself |
| Owner | the QC lead |
| Review | every quarter, and after any release that changes a procedure below |
| Related | [User Guide](01_USER_GUIDE.md), [Data Workbook Guide](03_DATA_WORKBOOK_GUIDE.md), [Image QC Guide](04_IMAGE_QC_GUIDE.md), [Admin Guide](05_ADMIN_SETUP_GUIDE.md) |

## 1. Purpose

To check a site's pages, links, images and SEO signals the same way every time; to turn what QC finds into owned
fixes; and to confirm every fix with evidence from a later check, never by assumption.

## 2. Roles

| Role | QC role | Responsible for |
|---|---|---|
| QC lead | owner | the procedure, site settings, schedules, approvals, Clear all data |
| QC operator | editor | running checks, triage, owners and statuses of fixes, tickets, image decisions |
| SEO analyst | editor | the data workbook analysis (§6), SEO / GEO / AEO findings |
| Fix owner (dev, content, ops) | viewer or editor | making the change, then marking the fix "Fixed, waiting for a check" |
| Administrator | server access | install, updates, backups, keys (Admin Guide) |

| Activity | QC lead | Operator | Analyst | Fix owner | Admin |
|---|---|---|---|---|---|
| Onboard a site (§3) | A | R | C | | C |
| Run and watch checks (§4) | I | R | | | |
| Triage (§5) | A | R | R | I | |
| Analyse the workbook (§6) | I | C | R | | |
| Fix and mark fixed (§7) | I | C | | R | |
| Verify (§7) | I | R (QC decides) | | I | |
| Image decisions (§8) | A | R | C | | |
| Reports (§9) | A | R | R | | |
| Incidents (§10) | A | R | | | R |
| Updates and releases (§12) | A | | | | R |

R responsible · A accountable · C consulted · I informed

## 3. Onboard a site

1. **New check** with the site's sitemap address. QC creates the site from it.
2. In **Settings**, check the name, sitemap, speed preset (Careful 8 / Standard 12 / Fast 14 / Large site 16→18
   requests a second), page limit, cookie banner answer and brand terms.
3. If the site has a CDN or firewall, ask its owner to allow QC's user agent (`QC-Audit/6.0`) and the
   `X-QC-Audit` token. QC never works around bot protection.
4. Pre-production sites: set the login in Settings; QC sends it only to the site's own hosts.
5. Set a **Schedule** (e.g. "weekdays 07:15") and the alert webhooks.
6. Run the first full check and keep it as the baseline.

**Done when:** a full check finished with every page answered, and the schedule is set.

## 4. Run and watch a check

1. Scheduled checks start by themselves. For an unscheduled one: **New check** → Start crawling.
2. Watch **Live crawl** for the first minutes: speed steady, no run of errors, no challenge message.
3. If another check of the same site is running, QC says which: pause or cancel it, or wait.
4. When it finishes, confirm on **Crawl queue** that it is *completed* and not *cut*, *paused* or *failed*.

A check that did not reach every page (spot check, page limit, pages without an answer) can only judge what it saw.
Site-wide rules wait for a whole-site check. This is by design: treat such a check as partial.

## 5. Triage after every full check

Do this the same working day.

1. **Command Center**: read what changed. New fixes and fixes *back again* come first.
2. **Problems**: filter Status = Open and sort by priority.
   - **P0 / P1**: give each an owner today.
   - **Needs manual review**: decide it (confirm, or dismiss as false positive or intentional) or give it to the
     analyst. Never report it as a confirmed defect while it is undecided.
   - **not scored**: newer rules; report them, but they don't move the score.
3. Raise **Tickets** for issue types another team owns (§7.3).
4. Post the short summary in the team channel (the Email summary, or the Ops ticket text).

**Done when:** every P0 / P1 fix has an owner, and every new fix has been seen by a person.

## 6. Analyse with the data workbook (weekly, or after a release of the site)

Download **Reports → Detailed SEO data workbook (Excel)**. In this order:

1. **24 Reconciliation**: every row must say *Matches*. If one says *Differs*, stop and report it (§10); the
   figures are not safe to present.
2. **23 Rule Coverage**: note rules with low coverage %. Their *Not checked* pages are unknown, not passes.
3. **20 Pareto Analysis**: the rules marked "in the first 80 %" are the few that make most of the findings. Start there.
4. **21 Root Cause Analysis**: *Confirmed* causes are proven (one value on many pages): fix once. *Inferred* causes
   are likely, not proven: check one example page before you act.
5. **16 Fix Priority**: the work list, P0 first.
6. **22 Pivot Summary**: the numbers for the report (pre-aggregated, not Excel PivotTables).

Record the Pareto top five and the confirmed causes in the weekly report (§9).

## 7. Fix lifecycle

### 7.1 Statuses

Open → In progress → Fixed, waiting for a check → **Verified** (only QC sets it, from a check that saw the pages) ·
Won't fix (a person, with a reason) · Back again (QC, when a verified fix is found again).

### 7.2 Rules

- Only a check closes a fix. A person can never set *Verified*.
- *Won't fix* needs a comment that says why and who agreed.
- A fix found again after verification is *Back again*: treat it as P1 at least, and find out why it came back.
- A spot check verifies only the pages it looked at; a page QC couldn't judge keeps the fix as it is.

### 7.3 Tickets to other teams

1. **Tickets** → To raise. One ticket per issue type.
2. Copy the ticket into the team's tool and attach **Download attachment (Excel)**.
3. Type the ticket number and press **Mark raised**.
4. QC closes the ticket when a check finds none of its addresses failing. Don't close it by hand.

## 8. Image review

Follow the [Image QC Guide](04_IMAGE_QC_GUIDE.md). In short:

- QC's verdict (*Confirmed by QC* or *Needs manual review*) never changes. A person adds a **decision**: Confirmed
  by a person, False positive, Intentional, Needs review, Resolved (waiting for a check).
- Use bulk review (up to 200 at once) only for problems that are truly the same (same rule, same cause). Add a note.
- Dismissals (False positive, Intentional) are kept for later checks: record why in the note.
- The outline on the cropped preview is a drawing, not evidence; the screenshot is the evidence.

## 9. Reporting

| When | What | To whom | From |
|---|---|---|---|
| Every full check | Email summary / Ops ticket text | team channel | Email summary, New check |
| Weekly | Management report (Excel) + Pareto top five and confirmed causes | QC lead, site owners | Reports, data workbook 20–21 |
| Monthly | PDF summary and Health & trends | leadership | Reports, Health & trends |
| After a site release | Compare the checks before and after | release owner | History |

Rules for every report: state which check it comes from (date and check number); state whether it was a whole-site
check; never count *Needs manual review* as confirmed; never present a *Not checked* page as passed.

## 10. Incidents

| Symptom | First action | Escalate to |
|---|---|---|
| Check *paused* after a connection loss | wait: it resumes by itself when the site or database is back | admin, if paused over 30 min |
| "Challenged" / access blocked message | stop; send the site owner the allow rule QC shows | QC lead |
| Check *failed* | open it on Crawl queue, read the reason; re-run once | admin, if it fails again |
| Worker not running | the screen says so; restart QC (Admin Guide) | admin |
| Reconciliation says *Differs* | don't present the workbook's figures; keep the file | admin, with the check number |
| Numbers look wrong | compare with the Problems screen for the same check | QC lead |

Record every incident: date, check number, symptom, action, outcome.

## 11. Data and privacy

- QC keeps the crawl data under the data folder (`var` by default). Back it up with `var/secret.key` (Admin Guide).
- Don't send crawl files, workbooks or screenshots outside the team without the QC lead's approval.
- Never put a password, key or token in a ticket, comment, note or report. `SECRET_IN_PAGE` reports only the kind and
  line of a credential found in a page, never its value. Keep it that way when you write the ticket.
- **Clear all data** is for the QC lead only, after written agreement; it cannot be undone.

## 12. Changing QC itself (releases)

1. Every change is a pull request with tests; the test results are stated in the PR from a real run.
2. The owner approves each merge explicitly.
3. **Stacked PRs**: merge from the bottom of the stack **into `main`**, one at a time, and check after each that the
   next PR's base is `main`. A stacked PR merged into a base branch that was already merged is *not* in `main`
   (this happened to #197–#203 and #206–#208 on 2 January 2027; #207–#208 reached `main` with #209 and the rest
   with #210). After merging, check: `git merge-base --is-ancestor <PR head commit> origin/main` must succeed.
4. **Built files** (`web/dist/`): never resolve a merge conflict in them by hand. Take either side, then rebuild
   with `cd web && npm ci && npm run build` and commit the result. `web/dist/index.html` must load exactly one
   script and one stylesheet, and both files must exist (a hand-merged `index.html` broke the web app in `main` on
   2 January 2027; PR #211 rebuilds it).
5. **Conflicts in source files**: after resolving, delete the marker lines *whole*, including the branch name
   they carry, and run `pytest tests/test_sources_whole.py` (about 2 seconds). It fails on any file that doesn't
   compile or keeps a marker or a lone branch-name line. On 2 January 2027 such leftovers broke the SEO data
   workbook download in `main`; PR #211 repairs it.
6. **Wait for CI** on the PR before merging, every time. A change merged while its CI is still running can break
   `main` for everyone.
7. After a merge to `main`, confirm `main`'s CI is green.
8. Update this handbook when a procedure or screen changes, then run `docs/handbook/build.sh`.

## 13. Records

| Record | Where | Kept |
|---|---|---|
| Checks, fixes, tickets, decisions | QC's database | until deleted |
| Audit log (who changed what) | QC's database | always (survives Clear all data) |
| Per-minute figures of finished checks | QC's database | 90 days (`QC6_KEEP_METRICS_DAYS`) |
| Weekly and monthly reports | the team's shared folder | per your retention policy |
| Incident records | the team's tracker | per your retention policy |
