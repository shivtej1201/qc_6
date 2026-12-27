---
title: "Sitemap QC — Troubleshooting"
subtitle: "CrawlPulse QC V6 · 20 scenarios: symptoms, causes, diagnosis, resolution"
version: "1.1"
date: "27 December 2026"
---

# Sitemap QC — Troubleshooting

| | |
|---|---|
| Product | CrawlPulse QC V6, version 6.0.0 |
| Document | Troubleshooting, version 1.1, 27 December 2026 (functional completion: whole-site fix confirmation, Sitemap files screen, retries, `<lastmod>` forms) |

Diagnosis steps refer to what a user sees in the app. Where a maintainer is needed, the step names the saved data:

- `runs.options._sitemap_audit`
- `runs/<check id>/sitemap_files.json.gz`
- the app log

Commands use `curl`, which is available on Windows 10 and later, macOS and Linux.

---

### T-01 QC did not read my sitemap

- **Symptoms:** No sitemap problems. *All pages* shows no pages *Found via* Sitemap, or only the home page.
- **Causes:** robots.txt has no `Sitemap:` line, and `/sitemap.xml` does not exist. Or the Settings address is wrong.
- **Diagnosis:** Open `https://<site>/robots.txt` and look for `Sitemap:`. Check Settings → Site → **Sitemap address**.
- **Resolution:** Add `Sitemap: https://<site>/sitemap_index.xml` to robots.txt, or fill in the Sitemap address. Run **Check the site now**.

### T-02 "A sitemap could not be fetched" (HTTP 404 or 410)

- **Symptoms:** SITEMAP_UNAVAILABLE, high severity, with "HTTP 404" or "HTTP 410" in *Why it matters*.
- **Causes:** The index or robots.txt lists an address that does not exist (any more).
- **Diagnosis:** `curl -I <sitemap address>`.
- **Resolution:** Publish the file, or remove the address from the index and robots.txt. Run a whole-site check.

### T-03 A sitemap answered 403 or 429, but no problem appears

- **Symptoms:** A sitemap you know about has no problem. A maintainer sees outcome `blocked` in the saved records.
- **Causes:** The site or its CDN refused QC, or rate-limited it. QC never treats a refusal as a file problem.
- **Diagnosis:** Ask a maintainer for the check's sitemap records, or open the address from the QC server's network.
- **Resolution:** Ask the site owner or CDN team to allow QC's requests. QC does not try to get past a block. Re-run after access is allowed. Until then, fixes on that sitemap are held.

### T-04 Sitemap answers 5xx, or the check took 15 s longer than expected

- **Symptoms:** Discovery is slow. A maintainer sees `server_error`, or `unreachable` with "timeout: no answer within 15 s".
- **Causes:** The server failed, or did not answer within the 15 s read timeout. There is one attempt per file, and files are read one at a time.
- **Diagnosis:** `curl -o /dev/null -w "%{http_code} %{time_total}\n" <sitemap address>`
- **Resolution:** Fix the server. Re-run the check later. Search engines face the same failures.

### T-05 The check failed with "NO_SEEDS: No pages found in the sitemap"

- **Symptoms:** Live crawl shows *Failed* within a second or two.
- **Causes:** No sitemap pages: no sitemap, an empty sitemap, every address out of scope, or every sitemap blocked. And *Follow internal links* is off.
- **Diagnosis:** Do T-01. Check the site's scope settings.
- **Resolution:** Set the sitemap address, upload a URL list, or turn on **Follow internal links** (Settings → Discovery). With link following on, QC crawls from the home page and still reports SITEMAP_UNAVAILABLE for a missing `/sitemap.xml`.

### T-06 The check failed: "refused to show QC its sitemap (HTTP 403 from the CDN)"

- **Symptoms:** The check fails at discovery with that message.
- **Causes:** Every sitemap answered 403, so there are no pages to check.
- **Diagnosis:** Open the sitemap in your own browser. If it loads there, the CDN blocks QC.
- **Resolution:** Either save the sitemap from your browser and use **Upload a file** (a list check, which does not judge sitemap files), or ask the CDN team to add the allow rule.

### T-07 "A sitemap is over the size limit"

- **Symptoms:** SITEMAP_TOO_LARGE with "N addresses, B bytes", or "over 52,428,800 bytes: QC stopped downloading at the limit".
- **Causes:** More than 50,000 addresses or more than 50 MB uncompressed in one file.
- **Diagnosis:** Count the `<loc>` entries and check the uncompressed size.
- **Resolution:** Split the file into several files listed in an index.

### T-08 "A sitemap lists the same address more than once"

- **Symptoms:** SITEMAP_DUPLICATE_URLS with "N addresses listed again".
- **Causes:** The generator repeats entries, or the same pages appear in two sitemaps of the site.
- **Diagnosis:** Compare the total and unique `<loc>` counts across all the site's sitemaps.
- **Resolution:** Deduplicate in the generator, and give each page to one sitemap only.

### T-09 "the file is not well-formed XML"

- **Symptoms:** SITEMAP_FORMAT_INVALID (Not scored), with a line and column.
- **Causes:** An unescaped `&`, a truncated file, or a stray character.
- **Diagnosis:** Open the file at that line. Validate it with any XML validator.
- **Resolution:** Escape special characters (`&amp;`) and regenerate the file. QC keeps the addresses it could recover, but search engines may not.

### T-10 "not a readable sitemap: Malformed XML: syntax error: line 1, column 0"

- **Symptoms:** SITEMAP_FORMAT_INVALID on an address that opens as a web page.
- **Causes:** The address serves HTML, such as a login page, an error page or a soft-404.
- **Diagnosis:** `curl -s <address> | head`
- **Resolution:** Serve the XML sitemap at that address, or correct the address in the index.

### T-11 "the sitemap answered HTTP 200 with an empty body"

- **Symptoms:** SITEMAP_FORMAT_INVALID on an empty file.
- **Causes:** The generator wrote nothing, for example after a failed build job.
- **Diagnosis:** `curl -s -o /dev/null -w "%{size_download}\n" <address>`
- **Resolution:** Fix the generator job, and publish only non-empty files.

### T-12 Namespace problem

- **Symptoms:** "the `<urlset>` root has no sitemap namespace" or "uses namespace '…'".
- **Causes:** The generator omits `xmlns`, or uses an old or invented namespace.
- **Diagnosis:** Look at the root element.
- **Resolution:** Use `xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"`.

### T-13 Relative, empty or non-http(s) `<loc>`

- **Symptoms:** "N entries without a `<loc>` address", "… are relative", "… are not http(s) URLs".
- **Causes:** The generator writes paths instead of full addresses, or other schemes (`ftp:`, `mailto:`).
- **Diagnosis:** Search the file for `<loc>/` and `<loc></loc>`.
- **Resolution:** Write absolute `https://` addresses in every `<loc>`.

### T-14 "N `<lastmod>` values are not W3C dates"

- **Symptoms:** SITEMAP_FORMAT_INVALID about dates.
- **Causes:**
  - local formats (`01/12/2026`), words (`yesterday`) or impossible dates;
  - a time without a time zone (`2026-12-01T10:00`), or an impossible offset (`+24:00`).
  - Year-only and year-month values (`2026`, `2026-12`) are valid W3C forms and are no longer reported (they were before this version).
- **Diagnosis:** List the `<lastmod>` values. **Sitemap files** → the file → *&lt;lastmod&gt;* gives the counts.
- **Resolution:** Use `YYYY-MM-DD` or `YYYY-MM-DDThh:mm:ss+00:00`. Missing or future dates are counted there too but are not problems.

### T-15 "elements a `<urlset>` may not contain"

- **Symptoms:** SITEMAP_FORMAT_INVALID naming elements such as `<extra>`.
- **Causes:** Custom elements that are not in a declared extension namespace.
- **Diagnosis:** Compare the elements with the sitemaps.org protocol.
- **Resolution:** Remove them, or put them in a declared extension namespace (image, video, news or hreflang `xhtml:link`).

### T-16 The site owner fixed the sitemap, but the problem is still open

- **Symptoms:** The fix stays open after a re-check.
- **Causes:**
  - The check that ran was not a whole-site check. (Since this release a sitemap fix offers only **Check the whole site now**; an older script calling the recheck endpoint without `whole_site` gets HTTP 409 `needs: site_check`.)
  - The whole-site check could not read every sitemap: 403, 429, 5xx or timeout, so fixes are held.
  - The page limit cut the tree.
  - The file still has the problem, for example a cached old copy.
- **Diagnosis:** Open the fix and read *Confirming the fix*: it names the check and says *found the problem again* or why it could not judge it. Did every sitemap answer? Open the address and compare it with the evidence.
- **Resolution:** Run **Check the site now** after any CDN cache is cleared. Resolve the blocked or slow sitemaps first.

### T-17 A verified sitemap problem is open again

- **Symptoms:** The fix is open again and marked as regressed.
- **Causes:** A later whole-site check found the same problem in the same sitemap.
- **Diagnosis:** Check the fix history and the evidence of the latest check.
- **Resolution:** Fix the generator rather than the published file, so that the next build does not bring the problem back.

### T-18 Sitemap problems do not change the score as expected

- **Symptoms:** A sitemap problem seems to have little or no effect.
- **Causes:**
  - SITEMAP_FORMAT_INVALID is not scored, by owner decision.
  - Each sitemap fix counts as one affected page out of all pages checked, so on a large site the effect is small. On a 4-page site one high fix cost 17.5 Technical points.
- **Diagnosis:** Health & trends → *What the score is made of*.
- **Resolution:** No action needed. This is the approved formula (`qcv6-health-2.0`), and it must not be changed to make a number look different.

### T-19 Some sitemaps were not judged on a large site

- **Symptoms:** Problems from earlier checks are neither found again nor verified. A maintainer sees `cut: true` in the saved records.
- **Causes:** The sitemaps list more addresses than **Most pages in one check**, so reading stopped.
- **Diagnosis:** Compare the number of sitemap addresses with the page limit.
- **Resolution:** Raise the page limit if the server can handle it, or narrow the scope. Re-run.

### T-20 A child sitemap is missing from the results

- **Symptoms:** An address listed in the index raised no problem, and its pages were not checked.
- **Causes:** The address failed the safety check: a private or internal address, a scheme other than http(s), or a host name that does not resolve. QC records it as `rejected` and does not fetch it.
- **Diagnosis:** Check the address in the index. Resolve its host name from the QC server.
- **Resolution:** Use a public `https://` address on a host that resolves. For test sites on a private network, an administrator can enable `QC6_ALLOW_PRIVATE_TARGETS`, in test environments only.

### T-21 A sitemap file shows 2 or 3 attempts

- **Symptoms:** In **Sitemap files**, *Attempts* is above 1 for a file.
- **Causes:** The first answer was transient: a timeout, a failed connection, 429, 502, 503 or 504. QC asked again, at most 3 times (a timeout twice), one file at a time.
- **Diagnosis:** Open the file. *Attempts* lists each answer, the wait and why QC stopped (answered, no retry left, the site asked for a wait longer than 30 seconds, or the check's 30 seconds of retry time were used up).
- **Resolution:** If the last attempt answered, nothing is needed. If not, the file stays *Not judged* and its fixes stay as they are: ask the site owner to check the server or the rate limit, then run a whole-site check.

### T-22 Sitemap files says "This check didn't read the sitemaps" or "isn't available"

- **Symptoms:** The screen shows a message instead of the table.
- **Causes:** The chosen check was a spot check, a URL list or stopped before discovery ("didn't read"); or the check's per-file record is missing ("isn't available"), for example after its data was deleted.
- **Diagnosis:** The check picker lists only checks that read sitemaps; a check opened by its number from another screen may not have.
- **Resolution:** Pick another check, or run **Check the site now**.
