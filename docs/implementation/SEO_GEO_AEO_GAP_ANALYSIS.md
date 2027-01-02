# SEO, GEO and AEO ruleset: what QC6 checks, what it adds, what remains

This document maps the owner's two reference documents, *Complete SEO + GEO + AEO Tags & Data Requirements for All
Websites* and *Universal SEO + GEO + AEO Ruleset*, against the rules QC6 already has. It then lists the rules this
work adds and the rules still open.

The ruleset's rule IDs (TECH-001 ... ACCESS-012) are used only as a cross-reference. QC6 keeps its own rule codes, so no
rule is duplicated and no existing rule changes meaning, severity or score.

## 1. Summary

The ruleset has 348 rules in 19 groups.

| Group | Rules | Covered | Partly covered | Newly covered (this work) | Missing, automatable | Needs a person or an outside service | Excluded by the ruleset |
|---|---:|---:|---:|---:|---:|---:|---:|
| Technical SEO (TECH) | 25 | 20 | 5 | 0 | 0 | 0 | 0 |
| Metadata (META) | 25 | 14 | 7 | 1 | 0 | 1 | 2 |
| Headings (HEAD) | 10 | 3 | 4 | 0 | 0 | 3 | 0 |
| Content quality (CONT) | 20 | 4 | 5 | 2 | 0 | 9 | 0 |
| Links (LINK) | 16 | 11 | 2 | 0 | 0 | 3 | 0 |
| Images (IMG) | 15 | 6 | 3 | 3 | 0 | 3 | 0 |
| Structured data (SCMA) | 20 | 4 | 3 | 10 | 0 | 3 | 0 |
| GEO (GEO) | 30 | 1 | 5 | 11 | 0 | 13 | 0 |
| AEO (AEO) | 25 | 0 | 5 | 3 | 0 | 17 | 0 |
| Trust and expertise (TRST) | 20 | 0 | 1 | 7 | 0 | 12 | 0 |
| International (INTL) | 15 | 6 | 3 | 1 | 0 | 5 | 0 |
| Performance (PERF) | 20 | 9 | 7 | 3 | 0 | 1 | 0 |
| Mobile (MOB) | 10 | 2 | 4 | 2 | 0 | 2 | 0 |
| Security (SEC) | 10 | 5 | 1 | 3 | 0 | 1 | 0 |
| Discovery and indexing (DISC) | 20 | 14 | 2 | 3 | 0 | 1 | 0 |
| Local SEO (LOC) | 15 | 0 | 4 | 5 | 0 | 6 | 0 |
| Ecommerce (ECO) | 28 | 11 | 6 | 3 | 0 | 8 | 0 |
| Video and media (MEDIA) | 12 | 0 | 1 | 9 | 0 | 2 | 0 |
| Accessibility (ACCESS) | 12 | 3 | 2 | 5 | 0 | 2 | 0 |
| **All** | **348** | **113** | **70** | **71** | **0** | **92** | **2** |

How to read the statuses:

- **Covered**: an existing QC6 rule decides it on every page it applies to (or on the sample the rule documents).
- **Partly covered**: a QC6 rule decides part of it. The note says which part.
- **Newly covered**: one of the rules added by this work (the 12 of section 2, then the backlog rules of sections
  2.1 to 2.8) decides it, fully or in the part the note names.
- **Missing, automatable**: it could be decided from what a check already fetches, but no rule exists yet. Section 6
  is the backlog.
- **Needs a person or an outside service**: either it is a judgement (is this claim supported, is this the right
  profile, is the answer complete), or it needs data QC6 doesn't have (server logs, another site's index, the
  owner's business facts). QC6 doesn't guess these: it doesn't mark a page as failing, and it doesn't treat it as
  passing either.
- **Excluded by the ruleset**: the ruleset itself says not to require it (meta keywords, optional metadata).

## 2. What this work adds: 12 rules, all unscored

All 12 rules are new, so they are not part of the health score (owner decision D4). They appear in Problems, Tickets,
both workbooks, the PDFs and the SEO page view like every other rule.

Each page rule applies only when the page has something to check. A page with no question headings, no FAQ markup or
no article is *not applicable* for those rules, never a pass. Each check records how many pages every rule applied to.

**From the page's server HTML** (`qc6/answer_checks.py`, run in the crawl's parse step; no extra request)

| QC6 rule | Severity | Ruleset | What it reports |
|---|---|---|---|
| `QUESTION_HEADING_NO_ANSWER` | low | AEO-002, AEO-016, AEO-023, GEO-009 | A heading ending in "?" with fewer than 3 words of answer before the next heading of the same or a higher level. Text under a sub-heading counts as part of the answer. |
| `FAQ_SCHEMA_NOT_VISIBLE` | medium | AEO-020, SCMA-008 | An FAQPage question, or its answer, that the page's text doesn't show. The first 80 characters are compared, as lower-case words. |
| `ARTICLE_AUTHOR_MISSING` | low | GEO-007, TRST-007, SCMA-012 | An article (Article, BlogPosting, NewsArticle and their kinds, or og:type article) with no author anywhere: structured data, meta author, rel=author or itemprop=author. |
| `ARTICLE_DATE_MISSING` | low | GEO-016, TRST-016, CONT-019 | An article with no publication date anywhere: structured data, article:published_time, `<time datetime>` or itemprop=datePublished. |
| `SCHEMA_DATE_INVALID` | medium | SCMA-013, GEO-016, MEDIA-006 | datePublished, dateModified, dateCreated or uploadDate that isn't ISO 8601, is more than 2 days in the future, or a dateModified earlier than datePublished. |
| `SCHEMA_SAMEAS_INVALID` | low | SCMA-011, GEO-006 | A sameAs entry that isn't a full http(s) address. Whether a profile is the right one is a judgement, so it is not checked. |
| `ENTITY_NAME_MISMATCH` | low | GEO-027, GEO-003, SCMA-009 | og:site_name, the WebSite name and the page's only Organization name disagree (neither name contains the other). A page with several Organizations makes no claim. |
| `MAIN_LANDMARK_MISSING` | low | ACCESS-008 | No `<main>` element and no role="main". |
| `FORM_FIELD_NO_LABEL` | low | ACCESS-003 | A form field with no label, aria-label, aria-labelledby, title or placeholder (the names the browser's accessibility check accepts). |
| `BUTTON_NO_NAME` | low | ACCESS-002 | A `<button>` with no text, aria-label, aria-labelledby, title, image alt or SVG title. |

**From the check's own robots.txt** (`qc6/robots_check.py`; already fetched by every check)

| QC6 rule | Severity | Ruleset | What it reports |
|---|---|---|---|
| `SEARCH_ENGINE_BLOCKED` | high | GEO-022, TECH-010 | Googlebot's or Bingbot's own group keeps it out of the home page. A block under `User-agent: *` alone stays `ROBOTS_TXT_BLOCKS_SITE`, so the two never report the same thing. |
| `AI_CRAWLER_BLOCKED` | low | GEO-021, GEO-023, the AI crawler registry | An AI crawler's own group keeps it out of the home page: one problem per crawler, so each can be marked won't fix on its own. |

Server HTML only: content a script adds later isn't seen. `CONTENT_ONLY_AFTER_JS` already reports pages whose content
needs scripts, and the ruleset's own exclusion ("JavaScript-only content: inspect rendered DOM") is why these rules
name the server HTML in their text.

### 2.1 From the backlog: 8 more rules, all unscored

The backlog's High rules (section 6), in `qc6/ruleset_page_checks.py`. `qc6.answer_checks.scan` runs them on the same
server HTML in the same scan record, so they are judged, held and counted as applicable exactly like the rules above.
Nothing is requested: not the image addresses, not the business's pages.

| QC6 rule | Severity | Ruleset | What it reports | Applies to |
|---|---|---|---|---|
| `SCHEMA_TYPE_UNKNOWN` | medium | SCMA-003 | An `@type` that isn't a schema.org type, with the likely name ("product": did you mean Product?). One problem per type. | Pages with JSON-LD in the schema.org vocabulary |
| `SCHEMA_PROPERTY_UNKNOWN` | low | SCMA-004 | Property names that aren't in the schema.org vocabulary (a typo, the wrong case), with the type they are on and the likely name. | The same |
| `SCHEMA_IMAGE_URL_INVALID` | medium | SCMA-014 | An `image`, `logo` or `thumbnailUrl` value that can't be fetched: empty, not text, a `data:` or other non-web address, or an unfilled template value. Relative addresses resolve against the page and are fine. | Pages whose structured data gives an image |
| `LOCAL_BUSINESS_ADDRESS_MISSING` | medium | LOC-002 | A LocalBusiness, or any of its 131 kinds (Restaurant, Dentist, Store ...), with no `address`, or a PostalAddress without `streetAddress` or `addressLocality`. | Pages with a local business |
| `VIDEO_THUMBNAIL_MISSING` | medium | MEDIA-003 | A VideoObject with no `thumbnailUrl` (or `thumbnail` ImageObject). | Pages with a VideoObject |
| `VIDEO_SCHEMA_INCOMPLETE` | medium | MEDIA-004 | A VideoObject without `name` or `uploadDate`, the other two fields a video result needs. | The same |
| `SECRET_IN_PAGE` | high | SEC-008 | A credential in the page's HTML, scripts and comments included: a cloud access key ID, a private key block, a live payment secret key, a source-hosting or chat app token, a chat webhook address, an OAuth client secret, a database address with a real password. | Every HTML page |
| `PRIVACY_LINK_MISSING` | medium | TRST-004 | A form that asks for personal details (an e-mail, phone or password field, or a field whose name or autocomplete says name, address, postcode or date of birth) on a page with no link to a privacy policy (by the link's address, text, title or label, in English and the common European words). | Pages with such a form |

How they avoid false reports:

- **Vocabulary.** Types and properties are checked against the names of schema.org release 29.4
  (`qc6/schemaorg_vocab.py`: 932 types, 1,520 properties; enumeration members such as InStock are values, not types).
  `scripts/make_schemaorg_vocab.py` rebuilds it from a release's files. A block whose `@context` isn't schema.org is
  not judged at all. Extension types and properties (a full address outside schema.org, or a prefix such as `gs1:`)
  are left alone. Whether a property belongs on that type is not checked: the vocabulary allows a lot, and search
  engines accept more.
- **Credentials.** Only formats specific enough that a match is a credential are reported. Keys that are public by
  design are not: browser map keys, publishable payment keys, test keys. A database address whose password is a
  placeholder (`password`, `${DB_PASSWORD}`, `****`) is not reported. The finding names the kind and the line only;
  the value is never stored, not even in part (the end-to-end test checks the findings and fixes tables for it).
- **Privacy link.** Search forms, hidden fields, checkboxes and forms with no personal field don't make the rule
  apply. Any link on the page counts, the footer's included.

### 2.2 From the backlog: commerce, local business, video and audio (12 rules, unscored)

In `qc6/ruleset_schema_checks.py`, called by `qc6.ruleset_page_checks.scan` with the same structured data, so they
are judged, held and counted as applicable like the rules above. Nothing is requested.

| QC6 rule | Severity | Ruleset | What it reports | Applies to |
|---|---|---|---|---|
| `OFFER_SHIPPING_MISSING` | low | ECO-016 | A priced offer of a product with no `shippingDetails`, when no organisation on the page gives `hasShippingService`. Worded as "could add": the property is recommended, not required. | Pages with a priced offer |
| `OFFER_RETURN_POLICY_MISSING` | low | ECO-017 | A priced offer with no `hasMerchantReturnPolicy`, on the offer or on an organisation on the page. Also "could add". | The same |
| `MERCHANT_POLICY_INCOMPLETE` | medium | ECO-028 | A MerchantReturnPolicy without `applicableCountry` or a valid `returnPolicyCategory` (or a finite window without `merchantReturnDays`); an OfferShippingDetails without `shippingDestination`, or without `shippingRate` when it ships. | Pages with either |
| `LOCAL_BUSINESS_PHONE_MISSING` | low | LOC-003 | A local business with no `telephone`, on itself or its `contactPoint`. | Pages with a local business |
| `LOCAL_BUSINESS_HOURS_MISSING` | low | LOC-004 | A local business with neither `openingHours` nor `openingHoursSpecification`. | The same |
| `OPENING_HOURS_INVALID` | medium | LOC-013 | `openingHours` text not in the "Mo-Fr 09:00-17:00" form (several parts may be separated by ";"); an `openingHoursSpecification` day that isn't a day, or `opens` / `closes` that aren't hh:mm(:ss). | Pages that give opening hours |
| `SCHEMA_DUPLICATE_CONFLICT` | medium | SCMA-017 | The same entity described twice with different values: the same `@id`, or two products with the same `sku`, disagreeing on name, price, url, sku or telephone. Repeating an identical block, or referring to an entity by `@id` alone, is fine. | Pages with an `@id` or a product sku |
| `VIDEO_NOT_MARKED_UP` | low | MEDIA-001 | A video people watch (a `<video>`, or a player embedded from a video host) and no VideoObject, in JSON-LD or microdata. Background videos (autoplay and muted, or looping, without controls) don't count. | Pages with a video |
| `VIDEO_DESCRIPTION_MISSING` | low | MEDIA-002 | A VideoObject with no `description`. | Pages with a VideoObject |
| `VIDEO_DURATION_INVALID` | low | MEDIA-005 | A `duration` that isn't an ISO 8601 duration (PT1M30S), or is zero. A missing duration is allowed. | VideoObjects that give a duration |
| `VIDEO_CONTENT_URL_MISSING` | low | MEDIA-008 | A VideoObject with neither `contentUrl` nor `embedUrl`, so the video itself can't be found from the markup. | Pages with a VideoObject |
| `AUDIO_METADATA_MISSING` | low | MEDIA-011 | An `<audio>` player (with controls) and no AudioObject, PodcastEpisode or MusicRecording; or an AudioObject with no `name`. An `<audio>` without controls is a sound effect and doesn't count. | Pages with audio |

Product kinds (Product and its 12 sub-types: ProductGroup, Car, Drug ...) come from the same schema.org release
(`qc6/schemaorg_vocab.py`, `PRODUCT_TYPES`).

### 2.3 From the backlog: trust, accessibility, security and content on the page (9 rules, unscored)

In `qc6/ruleset_trust_checks.py`, called by `qc6.ruleset_page_checks.scan` on the same server HTML; nothing is
requested. The home page is the site's root address (`/`, or `/index.html` and the like).

| QC6 rule | Severity | Ruleset | What it reports | Applies to |
|---|---|---|---|---|
| `ABOUT_LINK_MISSING` | low | TRST-002 | No link to an About page ("about", "who we are", "our story", and the common European forms) in the link's address, title or text. | The home page |
| `CONTACT_ROUTE_MISSING` | low | TRST-003; LOC-011 in part | No link to a contact or customer service page, and no `tel:`, `mailto:` or chat link. LOC-011 also asks that the contact page itself works: that part stays with the broken-link checks. | The home page |
| `FAVICON_MISSING` | low | META-021 | No `<link rel="icon">` (or `shortcut icon`, `apple-touch-icon`) in the head. A `/favicon.ico` the server answers without being declared isn't fetched, so it isn't credited. | The home page |
| `TERMS_LINK_MISSING` | low | TRST-005 | A page that sells (a priced offer in its structured data, or an add-to-cart / buy-now label) with no link to terms and conditions ("terms", "conditions", "legal", and the common European forms). | Pages that sell |
| `NAV_LANDMARK_MISSING` | low | ACCESS-007 | 5 or more links and no `<nav>` or `role="navigation"`. | Pages with 5 or more links |
| `TABLE_HEADERS_MISSING` | low | ACCESS-009 | A data table (2 or more rows and 2 or more columns) with no `<th>`. Tables marked `role="presentation"` or `"none"`, and tables that hold other tables, are layout and don't count. | Pages with a data table |
| `SCRIPT_INTEGRITY_MISSING` | low | SEC-004 | A script or stylesheet of a fixed version (a version number in its address) from a public library CDN with no `integrity` attribute. Analytics, tag managers and widgets change behind the same address and can't carry a hash, so they aren't reported; nor are "latest" addresses. | Pages with such files |
| `TERM_REPEATED` | low | CONT-006 | One word (4 letters or more, not a common function word) at least 20 times, at least 3 times the next word and at least 6% of the page's words, on a page of 150 words or more. The finding gives the two counts, never a percentage or a "keyword density": it is a sign for a person to read the page, not a verdict. | Pages of 150 words or more |
| `IMAGE_FILENAME_UNINFORMATIVE` | low | IMG-013 | Image files named as a camera or tool names them (`IMG_1234`, `DSC0042`, `image1`, `Screenshot ...`, `untitled`, `WhatsApp Image ...`). Plain numbers, product codes and build hashes are deliberate and aren't reported; nor are SVG and GIF files. | Pages with images |

### 2.4 From the backlog: the organisation compared across pages (3 rules, unscored)

In `qc6/ruleset_cross_checks.py`. Each page's scan keeps a short record of the organisations its structured data
describes (Organization and every type below it: LocalBusiness, OnlineStore, Corporation ...; at most 5 a page, each
value cut to 200 characters); after the check the records are compared, as OG_IMAGE_SHARED compares og:images. Judged
only by a whole-site check, not cut by limits, in which every page answered and has a scan record (the `entity_compare`
checker); a spot check never confirms them fixed. Nothing is requested.

An organisation is the same one on two pages when it has the same `@id`, or, without one, the same name. Stores of a
chain with their own names or `@id`s are different organisations and are never compared with each other. Which value
is right isn't known: the pages that differ from most pages are reported, with both values; when no value is given by
more pages than every other, every page that gives one is reported. One fix per organisation and rule.

| QC6 rule | Severity | Ruleset | What it reports | Compared as |
|---|---|---|---|---|
| `CONTACT_DETAILS_INCONSISTENT` | low | LOC-006, TRST-019; GEO-005 in part | A different `telephone` (on the organisation or its `contactPoint`), `email` or `address`. GEO-005 also asks that the details be official: that needs a person. | A telephone's last 10 digits; an e-mail without `mailto:` and case; an address's words |
| `BRAND_DETAILS_INCONSISTENT` | low | GEO-018 | A different `logo`, `url` or `description`; for the same `@id`, a different `name`. | Addresses without scheme, `www.`, query or closing slash; a description's words |
| `ENTITY_ID_UNSTABLE` | low | SCMA-010 | The same organisation (by name) under different `@id`s. A relative `@id` ("#org") is read against each page's address, so it makes one per page. | The `@id` as resolved |

### 2.5 From the backlog: response headers (2 rules, unscored)

In `qc6/ruleset_header_checks.py`, from the headers the crawl already receives; nothing is fetched again. The crawl
now also keeps, for each page, its cookies' names and security flags (`qcv5 ... cookie_flags`: never a value, nor
Path, Domain or Expires), and for each image its `Cache-Control` and `Expires` headers (with its image facts).

| QC6 rule | Severity | Ruleset | What it reports | Judged |
|---|---|---|---|---|
| `COOKIE_FLAGS_MISSING` | low | SEC-009 | A cookie the page sets without the flags it needs: on an https page, no `Secure`; `SameSite=None` without `Secure` (browsers refuse it); a cookie whose name says it holds a session or sign-in (session, sid, auth, token, jwt, login, remember) without `HttpOnly`. A missing `SameSite` isn't reported: browsers then use Lax. Only the final response is read, not the redirects before it. | Pages whose response was recorded with the cookie summary (checks made before it: not judged) |
| `STATIC_FILES_NOT_CACHED` | low | PERF-012 in part | Images served with `Cache-Control: no-store`, `no-cache` or `max-age=0`, or with neither a `max-age` nor an `Expires` date. One finding for the site, with how many of the images and examples. PERF-012 also covers scripts and stylesheets, which the crawl doesn't fetch: that part isn't judged. | A whole-site check with 5 or more images whose headers are known |

### 2.6 From the backlog: the sitemaps' extensions (5 rules, unscored)

In `qc6/ruleset_sitemap_checks.py`, from the sitemap files a whole-site check already reads; nothing is fetched
again. The sitemap reader now also checks each `<url>` entry's extensions (Google's image, video and news sitemap
namespaces, and `xhtml:link` hreflang alternates) and keeps, per file, how many entries use each, how many break it
and up to 5 examples (`runs/<id>/sitemap_files.json.gz`). These are reported apart from the sitemaps.org format:
`SITEMAP_FORMAT_INVALID` is unchanged.

| QC6 rule | Severity | Ruleset | What it reports | Judged |
|---|---|---|---|---|
| `SITEMAP_IMAGE_ENTRY_INVALID` | low | DISC-015 | Image entries (`<image:image>`) without an absolute http(s) `<image:loc>`. One finding per sitemap file. | A whole-site check that read the sitemap: every sitemap when the reader saw the whole tree and every file answered, else the files it read |
| `SITEMAP_VIDEO_ENTRY_INVALID` | low | DISC-016, MEDIA-009 | Video entries without `<video:thumbnail_loc>`, `<video:title>`, `<video:description>`, or a `<video:content_loc>` or `<video:player_loc>`. | As above |
| `SITEMAP_NEWS_ENTRY_INVALID` | low | DISC-017 | News entries without `<news:publication>` (`<news:name>`, `<news:language>`), a W3C `<news:publication_date>` or `<news:title>`. It doesn't judge whether the articles are recent: that needs the publishing date each article really has. | As above |
| `SITEMAP_HREFLANG_INVALID` | low | INTL-015 | hreflang alternates with a code that isn't a language code (ISO 639, optional script and region, or `x-default`), one code given two addresses, or without the entry's own address. Whether the other pages list the entry back is not checked here. | As above |
| `IMAGE_SITEMAP_MISSING` | low | IMG-015 | A site with 200 or more different images on its pages whose sitemaps list none. Image sitemaps are optional: it says they could help, nothing more. | A whole-site check in which the reader saw the whole sitemap tree and image QC ran |

A sitemap read before this change has no extensions record: it isn't judged, and its fixes stay as they are.

### 2.7 From the backlog: llms.txt (2 rules, unscored)

In `qc6/ruleset_llms_checks.py`. The one extra request that was approved: each whole-site check asks for `/llms.txt`
once, after the crawl, as one more request of the check. robots.txt decides first (the check's own robots policy),
the request takes a slot on the check's pacing (so Crawl-delay and a host cooldown apply), it goes through the
SSRF-safe client (every address checked and pinned), redirects are followed only on the same site (at most 3), and at
most 512 KB is read. A spot check, a URL list or a paused check makes none.

llms.txt is an optional proposal (llmstxt.org): a site without one gets no finding, and an address that answers with
an HTML page is taken as no llms.txt.

| QC6 rule | Severity | Ruleset | What it reports | Judged |
|---|---|---|---|---|
| `LLMS_TXT_LINK_BROKEN` | low | GEO-026 in part | Links in llms.txt to this site's pages that the check found broken (4xx / 5xx), redirected or noindex. The links are not fetched again: a link to a page the check didn't fetch is listed as not checked. Whether the descriptions in the file are accurate needs a person: not judged. | A whole-site check in which llms.txt answered, when every link to the site's pages was fetched by the check or one is broken |
| `LLMS_TXT_INVALID` | low | GEO-026 in part | The file has no H1 title, the only part the proposal requires. | A whole-site check in which llms.txt answered |

robots.txt disallowing `/llms.txt`, an error, a 5xx or 429, or a redirect to another site: nothing is judged, and
fixes stay as they are.

### 2.8 From the backlog: what the browser visit sees of the page's loading (6 rules, unscored)

In `qc6/visit_page_checks.py`. No extra requests: these are read during the real-browser visit QC already makes, on
the same sample (up to 25 pages per template, a random device each) and with the same route guard and host budget.
When the page has settled, before any scrolling or consent click, a small script reads the page's positions, widths
and JSON-LD types. Through the whole visit, QC counts the page's own answered requests (scripts, stylesheets, images
and fonts; a request QC's guard blocked or one that failed isn't counted) and reads Chromium's console warnings
about unused preloads. Only a compact summary is stored with the visit: counts, up to 10 examples and 10 hosts.

Judged like the other visit rules: per template, a problem counts when it shows on at least half of that template's
successful visits (of the device it applies to), and a fix is verified only when every page and device it was last
found on had a successful visit in this check and the problem is gone from it.

| QC6 rule | Severity | Ruleset | What it reports | Judged |
|---|---|---|---|---|
| `IMAGES_EAGER_BELOW_FOLD` | low | IMG-010 | 3 or more drawn images more than two screens down, without `loading="lazy"`, that the browser had already downloaded when the page settled, before anyone scrolled. | Every visit of the template |
| `MOBILE_HORIZONTAL_OVERFLOW` | medium | MOB-002 | On the phone visit the page is wider than the screen (more than 2 px), with the widest element named. A page without a viewport tag is laid out 980 px wide and isn't counted here (`VIEWPORT_MISSING` covers it). | Phone visits |
| `MOBILE_STRUCTURED_DATA_MISSING` | medium | MOB-010 | JSON-LD types in the page's server HTML (from the crawl) that the rendered phone page doesn't have. | Phone visits |
| `THIRD_PARTY_SCRIPTS_MANY` | low | PERF-015 in part | 20 or more script files from hosts that aren't the site's own (the primary host, its domain and subdomains), with the top hosts. What each one costs isn't measured. | Every visit of the template |
| `STATIC_FILE_REQUESTED_TWICE` | low | PERF-020 | A script, stylesheet, image or font requested more than once in one visit. A file referenced twice and served from the browser's memory cache is one request (checked in Chromium), so a file counted twice was downloaded twice. | Every visit of the template |
| `PRELOAD_UNUSED` | low | PERF-019 | A `<link rel="preload">` that Chromium reports as not used within a few seconds of the load. | Every visit of the template |

A visit stored without these facts (collection failed, or a visit from before this change) judges none of them on
that page: their fixes there are held. A page not in this check's sample, or visited only on the other device for
the two phone rules, leaves its fixes as they are.

## 3. AI crawler registry and policy

The registry is the ruleset's list, with what each crawler's robots.txt group controls:

| Crawler | What its group controls | QC6 |
|---|---|---|
| OAI-SearchBot | ChatGPT search results | `AI_CRAWLER_BLOCKED` |
| GPTBot | OpenAI model training | `AI_CRAWLER_BLOCKED` |
| PerplexityBot | Perplexity search results | `AI_CRAWLER_BLOCKED` |
| ClaudeBot | Anthropic model training | `AI_CRAWLER_BLOCKED` |
| Applebot | Apple search services | `AI_CRAWLER_BLOCKED` |
| Googlebot | Google Search | `SEARCH_ENGINE_BLOCKED` |
| Bingbot | Bing (and Copilot) | `SEARCH_ENGINE_BLOCKED` |

The ruleset says: "Never automatically unblock every AI crawler. The owner should decide which crawlers can access the
website." So:

- `AI_CRAWLER_BLOCKED` is low, unscored, and its text says the block can be intended.
- Its fix is "confirm the choice; if not wanted, mark the problem won't fix". A won't-fix decision stays across checks,
  like every other problem.
- QC6 never suggests opening the site to every crawler. Only a crawler's own group counts. `User-agent: *` decides for
  every crawler alike and has its own rule.
- The optional *AI access* integration (engine `integrations/ai_access.py`) is unchanged. It covers more agents and
  reads llms.txt and Content-Signal when someone runs it.

## 4. False-positive prevention (ruleset section 26)

| The ruleset says | QC6 |
|---|---|
| Multiple H1: a structural recommendation | `H1_MULTIPLE` is low |
| Missing meta keywords: ignore | no rule; the tag is only shown on the SEO tags sheet |
| Missing FAQ schema: don't require it | no rule requires FAQ markup; `FAQ_SCHEMA_NOT_VISIBLE` applies only to pages that have it |
| Missing llms.txt: optional | no rule; the optional AI access integration reports it |
| Missing Open Graph or Twitter tags: low-priority social | `OPEN_GRAPH_INCOMPLETE` is low; Twitter tags are shown, not judged |
| Long title: a pixel-width diagnostic | `TITLE_OVER_PIXELS` uses the pixel estimate |
| Short content: judge usefulness | `THIN_CONTENT` is a candidate for a person to judge |
| No author on every page: page-specific | `ARTICLE_AUTHOR_MISSING` applies to articles only |
| No LocalBusiness or Product schema everywhere: only on suitable pages | product rules apply to product pages only; nothing requires LocalBusiness |
| robots.txt disallow is not noindex | crawl (robots) and indexing (noindex) rules stay separate |
| JavaScript-only content: inspect the rendered page | the real-browser visits check a sample per template |
| Empty alt on a decorative image may be right | `IMAGE_ALT_MISSING` reports a missing alt attribute, never `alt=""` |
| Missing sitemap is not deindexing | sitemap rules are discovery problems |
| Mandatory AI crawler access | `AI_CRAWLER_BLOCKED` is told, never judged (section 3) |

## 5. Scores: the SEO, GEO and AEO scorecard

`qc6/search_scorecard.py` counts three separate scores for every finished check, as the ruleset asks. They are
informational: the health score, its weights and its formula don't change, and the scorecard writes nothing back.

**Where it shows.** The SEO report screen (a panel above the elements), `GET /api/v2/runs/{id}/seo/scorecard`, the
SEO workbook (sheets SEO GEO AEO scores, Score rules, Fix first, AI crawlers, and three Summary rows), the full audit
workbook (the same four sheets), the management workbook (SEO GEO AEO Scores, Fix First), the executive SEO PDF (the
three scores and the problems to fix first) and the technical SEO PDF (also each area and the AI crawlers).

**One rule in one check**, from what the check already recorded (no request, no re-scan):

| Result | When | In the score |
|---|---|---|
| Pass | no judged page fails | 100 % |
| Partly | some judged pages fail | 1 − failing pages ÷ judged pages |
| Fail | every judged page fails; for a rule about the host (robots.txt, HTTP redirect) or the sitemap files, any failure | 0 % |
| Not applicable | a ruleset rule had nothing to check on any page (no question heading, no FAQ markup, no article ...) | left out, counted |
| Not tested | the checker didn't run or failed, gave no answer, or the check is older than the rule | left out, counted, with the reason |

Judged pages are the pages the rule's checker gave an answer for (the judged record of fix verification); for the
`answer_checks` rules, only the pages where the rule applied. A rule that found problems where its record says
nothing counts those pages as judged, never as a pass.

**Weights.** Rules weigh their severity points from the ruleset (critical 10, high 7, medium 4, low 2). An area's score
is the weighted mean of its tested rules. A score is the weighted mean of its tested areas, with the ruleset's area
weights:

| SEO | | GEO | | AEO | |
|---|---:|---|---:|---|---:|
| Technical SEO | 30 | Entity clarity | 25 | Direct answer quality | 30 |
| On-page SEO | 25 | Information quality and evidence | 25 | Question coverage | 20 |
| Content quality | 20 | Crawl and AI accessibility | 20 | Content structure | 20 |
| Internal links | 15 | Source attribution and trust | 15 | Supporting evidence | 15 |
| Structured data | 10 | Content structure and freshness | 15 | Relevant structured data | 15 |

An area with no tested rule is left out and the rest are re-weighted; the share of the weight that could be tested is
shown beside each score (with confidence high at 80 % or more, medium at 50 %, low below). *Question coverage* has no
automated rule: whether a page answers the questions people ask is a judgement (AEO-003, AEO-012), so that area always
reads not tested, never pass.

**Fix first.** Critical and high rules that fail or partly fail are listed apart, whatever the scores.

**AI crawlers.** The registry (section 3) with each crawler's state in the check: blocked by its own group, allowed,
or not known. Told, never scored.

## 6. Missing but automatable: the backlog

Each of these could be decided from what a check already fetches, or with one extra request per check (marked). The
High ones are built (section 2.1), and so are the commerce, local business, video and audio ones (section 2.2) and
the page-level trust, accessibility, security and content ones (section 2.3) and the organisation compared across
pages (section 2.4), two from response headers (section 2.5), the sitemaps' extensions (section 2.6), llms.txt
(section 2.7) and what the browser visit sees of the page's loading (section 2.8). None is left: every rule the
ruleset marks automatable now has a QC6 rule, fully or in the part its note names.

## 7. Full mapping


