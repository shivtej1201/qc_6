# Content quality: spelling, grammar, punctuation and language

Every check reads the text of every crawled page and looks for spelling, grammar and punctuation mistakes, style
notes, the page's language, duplicate sentences and blocks, and readability. The findings are shown in the SEO
report screen (section **Content quality**), in the workbook
`Website_Content_Quality_Intelligence_Report.xlsx`, as CSV, and in sheets 08 and 09 of the SEO data workbook.

Nothing new is fetched. The analysis reads the same HTML, in the same parse, as the crawl's other checks. It runs on
the server with no network access and no paid service.

## Where it runs

| Step | Code | What it does |
| --- | --- | --- |
| Extraction | `qc6/content_quality.py` `BlockParser` | Runs as one more listener of the crawl's shared parse (`TeeParser`). It records every text block with its tag, id, class, DOM path, section (header, nav, main, footer, aside, form, breadcrumb), raw and normalised text, word and character counts, language and visibility. It also reads the title, meta description, Open Graph and Twitter text, image alt and title, input placeholder and value, aria-label and the text properties of JSON-LD (name, headline, description, text …). Scripts, styles, code, pre, textarea, SVG and iframes are skipped. |
| Checks | `content_quality.analyse` | The rules below, on each block. Findings carry the original text, the suggestion, the sentence before and after the fix, the rule, the method, the confidence and the reason. |
| Storage | `ContentStore` → `runs/<id>/content.db` (SQLite, one row per page) | Kept beside the check's other files. It is not in PostgreSQL, so a crawl's database writes are unchanged. A write that fails is counted and logged, and the crawl goes on. |
| Site-wide analysis | `qc6/content_report.py` | Duplicate blocks (exact), near-duplicate pages (simhash, 64 bits, distance ≤ 3), mistakes repeated across pages, spelling conventions, comparison with the previous check. The result is cached as `runs/<id>/content_report.v1.sqlite` and rebuilt when the inputs change. |
| Review | `qc6/content_review.py`, migration `038_content_reviews.sql` | Each finding's review state, approved correction, owner, note, fix date and history. |

## Rules

| Rule | Kind | What it finds | Confidence |
| --- | --- | --- | --- |
| SPELLING_KNOWN_MISSPELLING | spelling | A word on the list of about 300 common misspellings (compony, recieve, seperate, accomodation, goverment, servises, adress, enviroment, sucessful, maintanance …) | 97 (85 for a capitalised word inside a sentence: it may be a name) |
| SPELLING_UNKNOWN_WORD | spelling | A word the optional dictionary doesn't know (only with `dictionary: pyspellchecker` and the package installed) | 70: review (a word missing from a dictionary is not an error) |
| SPELLING_CONVENTION_MIXED | style | The site uses both spellings of a word (colour / color) | 70 |
| GRAMMAR_REPEATED_WORD | grammar | "the the" | 95 (70 for words that can repeat: that that, had had) |
| GRAMMAR_ARTICLE | grammar | "a apple", "an university" (by sound; acronyms and the common exceptions are skipped) | 90 |
| GRAMMAR_MODAL_OF | grammar | could of / should of / would of | 95 |
| GRAMMAR_AGREEMENT | grammar | we was, he are, "Our company provide legal services." → "Our company provides legal services." | 85–92 |
| GRAMMAR_COMPARATIVE | grammar | more better | 92 |
| GRAMMAR_YOUR_YOURE | grammar | your welcome | 85 |
| PUNCT_SPACE_BEFORE | punctuation | a space before , ; : ! ? or a full stop | 88 |
| PUNCT_MISSING_SPACE | punctuation | "word,word" or "word.Word" between words (not in numbers, domains or abbreviations) | 80–85 |
| PUNCT_REPEATED | punctuation | ,, ;; and two full stops (an ellipsis of three is fine) | 90 |
| PUNCT_UNMATCHED | punctuation | a bracket or quotation mark opened and not closed in the block | 75: review |
| STYLE_EXCLAMATIONS, STYLE_ALL_CAPS, STYLE_HEADING_FULL_STOP | style | emphasis, capitals, a heading ending in a full stop: a choice, reported as a style note, never as an error | 62–70 |
| LANGUAGE_MISMATCH | language | the text's language differs from the page's `lang` (not raised on a page that mixes English with Hindi or Marathi) | the detection's confidence |
| LANGUAGE_UNCERTAIN | language | Devanagari text that could be Hindi or Marathi | 60: review |
| DUPLICATE_SENTENCE | duplicate | the same sentence twice in the page's main content | 90 |
| QUALITY_LONG_SENTENCE | quality | a sentence of more than 40 words | 70 |
| QUALITY_TERM_DOMINATES | quality | one word is over 5 % of the main text (possible keyword stuffing) | 65 |

The workbook's sheet **12 Dictionary & Rules** lists each rule with its method, confidence and exceptions, the
built-in allowlist and the site's own terms.

### Fewer false positives

- Before the checks, URLs, email addresses, domains, phone numbers, @handles, words with digits, snake_case, file
  names and template tokens (`{{ }}`, `${ }`) are masked, so they are never reported.
- Indian English words (lakh, crore, prepone, …) are allowed. A site can add its own terms (brand names, product
  names, local words): `settings.content_quality.allow`, a list of terms, or of `{term, category}`.
- Text that mixes English with Hindi or Marathi is normal and is not a finding on its own.
- Each finding has a confidence from 0 to 100, in bands the site can change:
  high (95 and over), likely (80–94), review (60–79). Below review the finding is not listed; it is counted as
  suppressed. A review-band finding is never counted as a confirmed mistake.
- Hidden text (hidden attribute, aria-hidden, inline `display:none` / `visibility:hidden`) is not checked unless the
  site turns on `check_hidden`.

### Languages

Spelling and grammar are checked in English (the locale en-IN, en-GB or en-US decides which spelling of a word the
convention check suggests). Hindi and Marathi text is identified, counted and checked for duplicates and language
mismatch; it is not spell-checked. The language of a block is chosen from its letters: Devanagari against Latin,
and Hindi against Marathi by common words of each language. If both scripts have at least 15 % of the letters, the
block is mixed.

## Settings

`PATCH /api/v2/sites/{id}` with `settings.content_quality` (checked, 400 with the reason if not valid):

```json
{"content_quality": {"enabled": true, "locale": "en-IN", "allow": ["QC6", {"term": "Pune", "category": "place"}],
                     "bands": {"high": 95, "likely": 80, "review": 60}, "dictionary": "builtin", "check_hidden": false}}
```

`enabled: false` turns the analysis off for the site's next checks. A check without content analysis answers the
content-quality endpoints with 404 "No content analysis for this check".

## API

| Method and path | What it returns |
| --- | --- |
| `GET /api/v2/runs/{id}/content-quality` | Totals, counts by kind, severity, confidence and language, top mistakes, the most affected pages, duplicates, conventions, changes since the previous check, review counts |
| `GET /api/v2/runs/{id}/content-quality/issues` | The findings, paged (`offset`, `limit`), sorted (`sort`), filtered by `cat`, `sev`, `band`, `lang`, `tag`, `section`, `prio`, `rule`, `url`, `change`, `state`, `q`, `min_conf`. Each finding carries its site-wide occurrences and pages, and its review. |
| `GET /api/v2/runs/{id}/content-quality/issues.csv` | The same filters, or `ids=` for the selected findings. Text that a spreadsheet would run as a formula gets a leading apostrophe (qc6.sheet_safe). |
| `GET /api/v2/runs/{id}/content-quality.xlsx` | The 12-sheet workbook (built in the background, kept until the inputs change) |
| `POST /api/v2/runs/{id}/content-reviews` | `{ids, state, approved_correction?, owner?, note?, fix_date?}`: moves the findings. Moves the lifecycle doesn't allow are refused and listed. Editors only. |
| `POST /api/v2/runs/{id}/content-reviews/revalidate` | Checks the fixed findings against this check (below) |
| `GET /api/v2/sites/{id}/content-reviews/{issue_key}/history` | Every state change with who, when, the check and the note |

## Review lifecycle

Detected → Under review → Approved → Fixed → Revalidated, and Rejected, False positive, Reopened.

A finding is **never** marked revalidated just because the page was crawled again. Revalidation reads the page's
text in the new check:

| What the new check shows | Result |
| --- | --- |
| The same finding again | Reopened |
| The page was not analysed in this check | Not re-checked (state unchanged) |
| The original text is still on the page | Still present (state unchanged) |
| The approved correction is not on the page | Correction not found (state unchanged) |
| The original text is gone and the correction is there | Revalidated |

A finding's key (`issue_key`, 20 hex characters) is the page, the rule, the text, the element and its occurrence on
the page, so it is the same in every check and the review follows it.

## The workbook

`Website_Content_Quality_Intelligence_Report.xlsx`:

| Sheet | One row per |
| --- | --- |
| 01 Executive Summary | figure, with live COUNTIF / COUNTA formulas over the detail sheets and three charts |
| 02 Page-wise Summary | page: words, blocks, language, readability, findings by kind, the worst finding |
| 03 Spelling Details, 04 Grammar Details, 05 Punctuation & Formatting | finding: page, element, section, DOM path, original, suggestion, sentence before and after, confidence, band, severity, priority, method, reason, change since the last check, review |
| 06 Duplicate Content | duplicate group (exact blocks, near-duplicate pages) and its pages |
| 07 Language Analysis | page: declared and detected language, confidence, mixed, words by script |
| 08 Global Repeated Mistakes | mistake repeated across the site: how often, on how many pages, examples |
| 09 Content Extraction | text block with its place and counts |
| 10 Content Quality | page: readability (Flesch), long sentences, dominant word |
| 11 Fix Priority & Action | error finding (spelling, grammar, punctuation, language, duplicate; style and quality notes are on their own sheets, not here), in priority order, with the review columns to fill in; the previous check's findings that are gone are listed as such |
| 12 Dictionary & Rules | rule, allowlist term, spelling convention |

Colours: critical red, high dark orange, medium orange, low yellow, review light yellow, informational blue, fixed
green. A sheet longer than Excel's 1,048,576 rows goes on in `<sheet>_2`, `<sheet>_3` …; nothing is cut.

## Limits

- Spelling and grammar are English only. Hindi and Marathi are identified, not spell-checked.
- The grammar checks are patterns, not a full parser: they find the common mistakes listed above, not every
  grammar mistake.
- Text that appears only after JavaScript runs is not read (the server HTML is).
- Per page, 40,000 characters of block text are kept in the extraction sheet, up to 1,500 blocks are checked and up
  to 400 findings are kept; anything beyond is counted (`truncated`, `dropped`) and shown.
- Double spaces are not reported (HTML collapses them on screen).
- The workbook has not been opened in Microsoft Excel; it was checked with openpyxl and LibreOffice (every formula
  recalculated by LibreOffice equals the value stored beside it).

## Cost

`PYTHONPATH=engine:. python scripts/bench_content_quality.py`: one thread, median of 30 pages of neutral text;
"parse" is the crawl's shared HTML parse alone, the other columns the time content analysis adds to it.

| Page | Words | Parse | First version | This version |
| --- | --- | --- | --- | --- |
| 2.4 KB, paragraphs repeated (template text) | 366 | 0.22 ms | 6.3 ms | 1.2 ms |
| 13.6 KB, paragraphs repeated | 2,166 | 0.89 ms | 36.5 ms | 6.4 ms |
| 53.9 KB, paragraphs repeated | 8,646 | 3.2 ms | 143 ms | 24.9 ms |
| 3.5 KB, every paragraph different | 565 | 0.24 ms | 8.6 ms | 4.8 ms |
| 19.0 KB, every paragraph different | 3,172 | 0.92 ms | 49.9 ms | 27.0 ms |
| 74.3 KB, every paragraph different | 12,481 | 3.3 ms | 198 ms | 108 ms |

About 9 ms per 1,000 words of text new to the check, much less for text that repeats: each distinct block (up to
2,000 characters; `BLOCK_CACHE_MAX` 20,000 blocks) is checked once per process and its findings are reported on every
page it is on. Language detection, the spelling list and the capitals check skip work that can't find anything, and the
near-duplicate hash counts its bits per column. On 306 pages and three settings the records of the two versions are
identical, field by field.

The analysis runs in the crawl's parse threads (`parse_workers`, 2 by default), so this time is CPU the crawl shares;
at the default request rates (12 requests a second in the 10,000-page benchmark) the crawl waits on the network, not
on it.

### 10,000 pages

`scripts/bench_spider.py --pages 10000 --mode sitemap` on the local test site, same machine, content analysis on
(this ran the branch's first version, before the speed-ups above) against the same run without it:

| | Without | With content analysis |
| --- | --- | --- |
| Whole check | 967.4 s | 964.0 s |
| Pages per second | 10.34 | 10.37 |
| Process peak memory | 855 MB | 875 MB |
| content.db | none | 129 MB as text; 41 MB with the compressed records this branch now writes |

The crawl was held at 12 requests a second by the rate limit in both runs, so the extra CPU didn't slow it. On
the same 10,000 records the 12-sheet workbook took 41.1 s to build (2.1 s analysis, 39.0 s writing), peaked at
46 MB and is 33.6 MB; the test site's text has no spelling or grammar mistakes, so its sheets are the 400,000
extracted text blocks, 30,000 language rows and 10,000 readability rows. 500,000 pages were not measured.

