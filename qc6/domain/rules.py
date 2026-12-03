"""Rule catalogue: every finding the product can report, written for people (blueprint §10.7, design spec §2).

Each rule has a scope that decides how findings group into fixes:
  template -> caused by the layout (one fix per page type)
  subject  -> one broken target referenced from many pages (one fix per target)
  page     -> genuinely page-specific
Message fields are str.format templates. Available fields: n_pages, template, subject, example, value.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict

SEVERITIES = ("critical", "high", "medium", "low")
DIMENSIONS = ("technical", "links", "content", "experience", "performance", "security")


@dataclass(frozen=True)
class Rule:
    code: str
    scope: str
    severity: str
    dimension: str
    title: str      # <= 140 chars after formatting with typical values
    why: str
    fix: str
    verify: str


RULES: Dict[str, Rule] = {}


def _r(code, scope, severity, dimension, title, why, fix, verify="The next run shows 0 pages for this fix."):
    RULES[code] = Rule(code, scope, severity, dimension, title, why, fix, verify)


# ---- coverage crawl (raw HTML / HTTP) -------------------------------------------------------------------------
_r("PAGE_NOT_FOUND", "page", "critical", "technical",
   "A sitemap page returns {value}",
   "People and search engines following the sitemap land on an error instead of the page.",
   "Restore the page, or redirect it and remove it from the sitemap.")
_r("PAGE_SERVER_ERROR", "page", "critical", "technical",
   "A sitemap page fails with a server error ({value})",
   "Visitors see an error and search engines may drop the page if it keeps failing.",
   "Check the server logs for this URL and fix the error.")
_r("BROKEN_LINK", "subject", "high", "links",
   "{n_pages} pages link to a page that no longer exists",
   "Visitors who click it hit a dead end, and search engines waste crawl time on it.",
   "Update or remove the link to {subject}. If the target moved, redirect it to its new address.")
_r("REDIRECTED_LINK", "subject", "low", "links",
   "{n_pages} pages link to an address that redirects",
   "Each redirect adds a delay for visitors and dilutes the link for search engines.",
   "Point the links straight at {value}.")
_r("BROKEN_IMAGE", "subject", "high", "content",
   "An image used on {n_pages} pages does not load",
   "Visitors see an empty box and the page looks broken.",
   "Restore the image at {subject} or replace it in the {template} template.")
_r("H1_MISSING", "template", "medium", "content",
   "{n_pages} {template} have no main heading",
   "Search engines and screen-reader users use the main heading to understand what a page is about.",
   "Add one <h1> to the {template} template that states the page's topic.",
   "The next run shows 0 pages without a heading. You can check one now: {example}")
_r("TITLE_MISSING", "template", "high", "content",
   "{n_pages} {template} have no page title",
   "The title is what people see in search results and browser tabs.",
   "Give every page in the {template} template a specific title of about 30-60 characters.")
_r("TITLE_DUPLICATE", "page", "low", "content",
   "{n_pages} pages share the title \"{subject}\"",
   "Search results can't tell these pages apart, so the wrong one may rank.",
   "Write a title for each page that names what makes it different.")
_r("DESCRIPTION_MISSING", "template", "low", "content",
   "{n_pages} {template} have no meta description",
   "Search engines will pick text from the page for the result snippet, often a poor one.",
   "Add a meta description of about 70-160 characters to the {template} template.")
_r("NOINDEX_IN_SITEMAP", "page", "high", "technical",
   "A page in the sitemap tells search engines not to index it",
   "The sitemap and the page disagree; the page will not appear in search.",
   "Either remove noindex or remove the page from the sitemap.")
_r("CANONICAL_ELSEWHERE", "page", "medium", "technical",
   "A sitemap page points its canonical to another address",
   "Search engines will index {value} instead of this page.",
   "List only canonical addresses in the sitemap, or fix the canonical tag.")
_r("SLOW_SERVER", "template", "medium", "performance",
   "{template} take {value} to start responding",
   "Visitors wait before anything appears; slow responses also slow down search engine crawling.",
   "Cache these pages at the CDN or speed up the server work behind the {template} template.")
_r("MIXED_CONTENT", "template", "medium", "security",
   "{n_pages} {template} load files over plain HTTP",
   "Browsers block or warn about insecure files on secure pages.",
   "Load every script, style and image in the {template} template over https://.")

# ---- real-visitor review (rendered) ---------------------------------------------------------------------------
_r("CONTENT_ONLY_AFTER_JS", "template", "medium", "experience",
   "{template} show their main heading only after JavaScript runs",
   "Search engines that don't run JavaScript, and visitors on slow phones, see an empty page first.",
   "Render the heading and main text in the server HTML of the {template} template.")
# ---- product pages (structured data for shopping results) -------------------------------------------------------
_r("PRODUCT_DATA_MISSING", "template", "medium", "content",
   "{n_pages} {template} have no product data",
   "Most pages of this type describe their product to search engines; these don't, so they can't show price or stock in results.",
   "Add Product structured data (JSON-LD) with name, image, offers (price, priceCurrency, availability) and sku or gtin.",
   "The next check finds Product data on these pages.")
_r("PRODUCT_NAME_MISSING", "template", "medium", "content",
   "{n_pages} {template} have product data without a name",
   "Search engines need the product's name to show it as a product.",
   "Add \"name\" to the Product data, matching the product's heading.")
_r("PRODUCT_PRICE_MISSING", "template", "high", "content",
   "{n_pages} {template} have product data without a usable price",
   "Without a price above zero, search engines won't show the price and may not show the product in shopping results.",
   "Put the selling price in offers.price as a plain number (for example 74999.00, no currency sign or commas).")
_r("PRODUCT_CURRENCY_MISSING", "template", "medium", "content",
   "{n_pages} {template} have a price without a currency",
   "A price means nothing to search engines without its currency.",
   "Add offers.priceCurrency as a 3-letter code, for example INR.")
_r("PRODUCT_AVAILABILITY_MISSING", "template", "medium", "content",
   "{n_pages} {template} don't say whether the product is in stock",
   "Search engines show stock status in results, and may drop offers whose availability is unclear.",
   "Add offers.availability with a schema.org value, for example https://schema.org/InStock or https://schema.org/OutOfStock.")
_r("PRODUCT_IDENTIFIER_MISSING", "template", "low", "content",
   "{n_pages} {template} have no product identifier (SKU, GTIN or MPN)",
   "Identifiers let search engines match the product across sellers and reviews.",
   "Add sku, and gtin13 (or mpn) when the product has one.")
_r("PRODUCT_IMAGE_MISSING", "template", "low", "content",
   "{n_pages} {template} have product data without an image",
   "Product results with a picture get noticed; without one the product may not show as a rich result.",
   "Add \"image\" to the Product data with the main product photo's full address.")

# ---- structured data (every schema type QC checks) and EMI (qc6.schema_check) -------------------------------------
_r("SCHEMA_FIELD_MISSING", "template", "medium", "content",
   "{n_pages} {template} have structured data without {subject}",
   "A required field is missing, so search engines may ignore this structured data or show a poorer result.",
   "Add {subject} to the page's JSON-LD (schema.org), filled from the page's own data.",
   "The next check finds {subject} on these pages.")
_r("SCHEMA_VALUE_INVALID", "template", "medium", "content",
   "{n_pages} {template} have an invalid {subject} in their structured data",
   "Search engines reject a value they can't read ({value}).",
   "Fix {subject} in the JSON-LD: {value}.",
   "The next check finds a valid {subject} on these pages.")
_r("SCHEMA_RECOMMENDED_MISSING", "template", "low", "content",
   "{n_pages} {template} could add {subject} to their structured data",
   "{subject} is recommended (not required) for this schema type: with it the page can qualify for a richer result.",
   "Add {subject} to the page's JSON-LD (schema.org) where the page has the data.",
   "The next check finds {subject} on these pages.")
_r("EMI_MISSING", "template", "medium", "content",
   "{n_pages} {template} show no EMI information",
   "These pages have a price (or match the EMI pages setting) but no EMI anywhere: not in structured data, the page's "
   "embedded data or its visible text.",
   "Show the EMI (for example \"EMI from ₹3,125/month\") on these pages, and keep it in the page's data.",
   "The next check finds EMI information on these pages.")
_r("EMI_INVALID", "template", "medium", "content",
   "{n_pages} {template} show EMI information QC can't read",
   "EMI is on the page but {value}.",
   "Show the EMI amount as a number with the currency (₹3,125/month), in the visible text and the page's data.",
   "The next check finds a valid EMI amount on these pages.")

# ---- environment URLs on production pages (qc6.host_audit; left out of the health score) -----------------------
_r("ENV_URL_QA", "subject", "high", "technical",
   "{n_pages} pages link to the QA host {subject}",
   "A QA environment URL on production pages sends visitors and search engines to a test system.",
   "Replace {subject} with the production host in the component that writes it (see the template and component).",
   "The next check finds no URL on {subject}.")
_r("ENV_URL_UAT", "subject", "high", "technical",
   "{n_pages} pages link to the UAT host {subject}",
   "A UAT environment URL on production pages sends visitors and search engines to a test system.",
   "Replace {subject} with the production host in the component that writes it (see the template and component).",
   "The next check finds no URL on {subject}.")
_r("ENV_URL_DEV", "subject", "high", "technical",
   "{n_pages} pages link to the development / staging host {subject}",
   "A development or staging URL on production pages usually means an environment setting leaked into production.",
   "Replace {subject} with the production host, and check the environment configuration of the component that writes it.",
   "The next check finds no URL on {subject}.")
_r("ENV_URL_OTHER_SUBDOMAIN", "subject", "low", "technical",
   "{n_pages} pages link to {subject}, a subdomain not in the allowed list",
   "It may be a test or old host. If it's a real production host, add it to the allowed subdomains.",
   "Check {subject}; replace it with the production host, or add it to host_policy.allowed_subdomains.",
   "The next check finds no URL on {subject}, or it is allowed.")

# ---- link graph, canonical targets, near-duplicates (computed after the crawl) --------------------------------
_r("DEEP_PAGE", "template", "low", "links",
   "{n_pages} {template} are more than 3 clicks from the home page",
   "People rarely dig that deep, and search engines visit deep pages less often and treat them as less important.",
   "Link to these pages from higher up: category pages, hubs, related links or breadcrumbs. The deepest is {value} clicks.",
   "The next check finds them within 3 clicks of the home page.")
_r("NOT_REACHABLE_FROM_HOME", "template", "medium", "links",
   "{n_pages} {template} can't be reached by clicking from the home page",
   "Other pages link to them, but no path of links starts at the home page, so visitors and crawlers browsing the site never get there.",
   "Link to these pages, or to the pages that link to them, from a page that is reachable from the home page.",
   "The next check finds a path of links from the home page to each of them.")
_r("CANONICAL_TO_BROKEN", "template", "high", "technical",
   "{n_pages} {template} name a broken page as the main version",
   "The canonical tells search engines which address to show. Pointing it at an error page can drop these pages from search.",
   "Point the canonical at the working address of the page, usually the page itself, or fix {subject}.",
   "The next check finds every canonical pointing at a page that loads.")
_r("CANONICAL_TO_REDIRECT", "template", "medium", "technical",
   "{n_pages} {template} name an address that redirects as the main version",
   "Search engines have to follow the redirect to find the real page and may ignore the canonical.",
   "Point the canonical at the final address the redirect lands on, not at {subject}.")
_r("CANONICAL_TO_NOINDEX", "template", "high", "technical",
   "{n_pages} {template} name a page that asks not to be indexed as the main version",
   "The signals contradict each other: keep this one out of search, but use that one instead. Search engines may drop both.",
   "Point the canonical at an indexable page, or remove noindex from {subject} if it should be found.")
_r("CANONICAL_CHAIN", "template", "medium", "technical",
   "{n_pages} {template} name a main version that points somewhere else again",
   "A chain of canonicals is easy for search engines to ignore, so the page you meant may not be the one shown.",
   "Point the canonical straight at the final main version, not at {subject}.")
_r("NEAR_DUPLICATE", "subject", "medium", "content",
   "{value} pages have almost the same main text",
   "Search engines pick one of them to show and may ignore the rest, and visitors can't tell them apart.",
   "Make each page's text specific to what it's about, or merge them and point the others at one main version (for example {subject}).",
   "The next check finds the main text of these pages clearly different.")
_r("LINKS_ONLY_AFTER_JS", "template", "low", "experience",
   "{template} add {value} links only after JavaScript runs",
   "Search engines may not follow links that are not in the server HTML.",
   "Put important navigation links in the server HTML.")
_r("LAYOUT_SHIFT", "template", "medium", "experience",
   "{template} jump around while loading (layout shift {value})",
   "Content moving under a visitor's finger causes mis-taps; Google counts it in page experience.",
   "Reserve space for images, ads and banners in the {template} template (width/height or aspect-ratio).",
   "Real-visitor checks show layout shift below 0.1.")
_r("SLOW_MAIN_CONTENT", "template", "medium", "performance",
   "The main content of {template} takes {value} to appear",
   "Visitors look at a blank or half-built page; above 2.5 s many leave.",
   "Make the largest image or heading load first: preload it, compress it, and avoid render-blocking scripts.",
   "Real-visitor checks show the largest content under 2.5 s.")
_r("SLOW_RESPONSE_TO_TAP", "template", "medium", "experience",
   "{template} react slowly to taps ({value})",
   "The page feels frozen; visitors tap again or give up.",
   "Break up long JavaScript tasks that run when the page loads.")
_r("CONSOLE_ERRORS", "template", "low", "experience",
   "{template} show JavaScript errors in the browser",
   "Errors often mean a widget or tracking script is broken for visitors.",
   "Open one page in the browser console and fix the first error: {value}")
_r("A11Y_SERIOUS", "template", "high", "experience",
   "{template}: {value}",
   "People using screen readers or keyboards can't use this part of the page.",
   "Fix it in the {template} template; the check shows the exact element.",
   "Real-visitor checks show no serious accessibility problems.")
_r("CONSENT_SHIFTS_PAGE", "template", "medium", "experience",
   "The cookie banner shifts the page on {template}",
   "The page jumps when the banner appears or closes.",
   "Show the banner as an overlay that doesn't push content.")

# ---- journeys --------------------------------------------------------------------------------------------------
_r("JOURNEY_FAILED", "subject", "critical", "experience",
   "The journey \"{subject}\" fails at step {value}",
   "Customers taking this path get stuck.",
   "Open the failed step: it shows what happened, the screenshot and the browser errors.",
   "The journey passes on its next scheduled run.")

# ---- extra free checks (self-hosted Nu HTML checker, LanguageTool, local Lighthouse) ----------------------------
_r("HTML_INVALID", "template", "low", "technical",
   "{template} have {value} markup errors",
   "Broken markup can make browsers, screen readers and search engines read the page differently from what you intended.",
   "Fix the first errors in the {template} template; the checker lists the line and the problem: {subject}")
_r("SPELLING", "template", "low", "content",
   "{template} have spelling or grammar mistakes ({value})",
   "Mistakes in headings and key text make the brand look careless and can confuse readers.",
   "Correct the text in the CMS or the {template} template. First ones found: {subject}")
_r("LAB_PERFORMANCE", "template", "medium", "performance",
   "{template} score {value} out of 100 for speed in a lab test",
   "A slow lab score usually means visitors on mid-range phones wait too long for the page.",
   "Open the Lighthouse report for one page of this type and start with the largest savings: {subject}",
   "The lab score reaches 90 or more.")
_r("LAB_ACCESSIBILITY", "template", "medium", "experience",
   "{template} score {value} out of 100 for accessibility in a lab test",
   "Parts of the page are hard or impossible to use with a screen reader, keyboard or low vision.",
   "Fix the failed checks listed in the Lighthouse report: {subject}",
   "The lab score reaches 90 or more.")

# ---- images (qc6.page_checks) -----------------------------------------------------------------------------------
_r("IMAGE_DIMENSIONS_MISSING", "template", "medium", "performance",
   "{n_pages} {template} have images without width and height",
   "The browser can't reserve the space before the image loads, so the page jumps (layout shift): {value}.",
   "Give every content image width and height attributes (its real size; CSS can still scale it), or a CSS aspect-ratio.",
   "The next check finds width and height on these pages' images.")
_r("IMAGE_NOT_RESPONSIVE", "template", "low", "performance",
   "{n_pages} {template} send phones desktop-size images",
   "Large images have no srcset (and no <picture>), so a phone downloads the full-size file: {value}.",
   "Add srcset with a few widths (for example 480, 960, 1600 px) and a sizes attribute, or serve them through <picture>.",
   "The next check finds srcset on these pages' large images.")

# ---- page weight (qc6.page_weight) -------------------------------------------------------------------------------
_r("PAGE_WEIGHT_HEAVY", "template", "medium", "performance",
   "{n_pages} {template} weigh {value}",
   "Every visit downloads this much; on a phone network the page is slow to show and costs data.",
   "Shrink the biggest items listed for these pages: compress and resize images, drop unused JavaScript and CSS.",
   "The next check finds these pages under the page-weight budget.")
_r("PAGE_JS_HEAVY", "template", "medium", "performance",
   "{n_pages} {template} load {value} of JavaScript",
   "The browser must download, parse and run all of it, which delays the page responding to taps.",
   "Remove unused scripts, split the bundle so each page loads only what it needs, defer third-party tags.",
   "The next check finds less JavaScript on these pages.")
_r("HEAVY_ASSET", "subject", "low", "performance",
   "A file used on {n_pages} pages is {value}: {subject}",
   "One file this large slows every page that uses it.",
   "Make it smaller: resize / recompress images (WebP or AVIF), minify and split scripts and stylesheets, subset fonts.",
   "The next check finds the file under its size budget.")
_r("ASSET_NOT_COMPRESSED", "subject", "medium", "performance",
   "A {value} script or stylesheet is sent without compression: {subject}",
   "Text files shrink by about 70% with gzip or Brotli; sent uncompressed, every visitor downloads the full size.",
   "Turn on gzip or Brotli for CSS and JavaScript on the server or CDN.",
   "The next check finds the file compressed.")

# ---- pagination (qc6.page_checks) ---------------------------------------------------------------------------------
_r("PAGINATION_CANONICAL_TO_FIRST", "template", "high", "technical",
   "{n_pages} {template} (page 2 and later) point their canonical at page 1",
   "Search engines then drop pages 2+ and may never find the items listed only on them (canonical {value}).",
   "Give each page of the series a self-referencing canonical (page 2 points at page 2).",
   "The next check finds a self-referencing canonical on these pages.")
_r("PAGINATION_NOINDEX", "template", "medium", "technical",
   "{n_pages} {template} (page 2 and later) are noindex",
   "Over time search engines stop following links on noindex pages, so items listed only there get lost.",
   "Remove noindex from the paginated pages (keep them indexable with a self-referencing canonical).",
   "The next check finds these pages indexable.")
_r("PAGINATION_REL_NOT_RECIPROCAL", "template", "low", "technical",
   "{n_pages} {template} have prev / next links that don't match",
   "The series is inconsistent: {value}.",
   "Make each page's rel=next point to the page whose rel=prev points back (page 2 next = page 3, page 3 prev = page 2).",
   "The next check finds matching prev / next links.")
_r("PAGINATION_REL_INVALID", "template", "low", "technical",
   "{n_pages} {template} have a broken prev / next link",
   "{value}.",
   "Point rel=next / rel=prev at the real next and previous page URLs, or remove them on the first and last page.",
   "The next check finds valid prev / next links.")

# ---- the site's robots.txt (qc6.robots_check) --------------------------------------------------------------------
_r("ROBOTS_TXT_UNAVAILABLE", "subject", "critical", "technical",
   "robots.txt {value}",
   "While robots.txt answers with a server error or not at all, Google stops crawling the whole site.",
   "Make /robots.txt answer 200 (or 404 if you have no rules) from every server and CDN edge.",
   "The next check reads robots.txt.")
_r("ROBOTS_TXT_SYNTAX", "subject", "medium", "technical",
   "robots.txt has lines crawlers can't read: {value}",
   "Lines crawlers don't understand are skipped, so rules you meant to apply may not.",
   "Fix the lines listed (each rule needs 'Directive: value' inside a User-agent group).",
   "The next check finds no unreadable lines.")
_r("ROBOTS_TXT_TOO_BIG", "subject", "high", "technical",
   "robots.txt is {value}, over the 500 KiB limit",
   "Google ignores everything after the first 500 KiB, so later rules don't apply.",
   "Shorten robots.txt: merge rules with wildcards and remove ones you no longer need.",
   "The next check finds robots.txt under 500 KiB.")
_r("ROBOTS_TXT_BLOCKS_SITE", "subject", "critical", "technical",
   "robots.txt blocks the whole site for every crawler",
   "{value} under User-agent: * keeps search engines out of every page.",
   "Remove 'Disallow: /' for User-agent: * on production (it's meant for staging sites only).",
   "The next check finds the home page allowed.")
_r("ROBOTS_TXT_BLOCKS_ASSETS", "subject", "high", "technical",
   "robots.txt blocks CSS or JavaScript the pages need",
   "Google can't render the pages as visitors see them: {value}.",
   "Allow the CSS and JavaScript folders in robots.txt (for example 'Allow: /assets/').",
   "The next check finds the pages' CSS and JavaScript allowed.")
_r("ROBOTS_TXT_SITEMAP", "subject", "low", "technical",
   "robots.txt sitemap line: {value}",
   "Crawlers find the sitemap through robots.txt; a missing or relative Sitemap line means they may not.",
   "Add 'Sitemap: https://your-site/sitemap.xml' (a full URL) to robots.txt.",
   "The next check finds a valid Sitemap line.")

# ---- checks carried over from the V5 page check without a dedicated V6 text yet ------------------------------------
_r("PAGE_CHECK", "template", "medium", "content",
   "{n_pages} {template}: {value}",
   "Found by the page check on every page of this type.",
   "{subject}")
_r("LINK_CHECK", "subject", "medium", "links",
   "{n_pages} pages: {value}",
   "Found by the link check.",
   "{subject}")

# ---- access ---------------------------------------------------------------------------------------------------
_r("ACCESS_CHALLENGED", "subject", "high", "technical",
   "{subject} challenged our visitors as bots",
   "Real-visitor checks on this host stopped, so experience results are missing.",
   "Ask your CDN team to allow QC with its allow rule (New check, Show the allow rule).",
   "The next check gets through with no challenge.")


_CODEY = re.compile(r"\b[A-Z]{2,}_[A-Z_]{2,}\b")


class _Default(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def render(code: str, **fields) -> Dict[str, str]:
    """Format a rule's four texts. Missing fields stay visible as {name} so tests catch them."""
    r = RULES[code]
    f = _Default(fields)
    if "n_pages" in f and isinstance(f["n_pages"], int):
        f["n_pages"] = format_count(f["n_pages"])
    if "template" in f and f["template"] and not str(f["template"]).endswith("pages"):
        f["template"] = f"{f['template']} pages"
    if fields.get("n_pages") == 1 and str(f.get("template", "")).endswith(" pages"):
        f["template"] = str(f["template"])[:-1]                     # "1 Product page", not "1 Product pages"
    title = r.title.format_map(f)
    if fields.get("n_pages") == 1:
        title = _singular_verb(title)
    return {"title": title, "why": r.why.format_map(f), "fix": r.fix.format_map(f), "verify": r.verify.format_map(f)}


_IRREGULAR = {"are": "is", "have": "has", "do": "does", "go": "goes"}
_AFTER_PAGE = re.compile(r"^(1 .*?\bpage) (can't |don't )?([a-z]+)\b")


def _singular_verb(title: str) -> str:
    """'1 Product page have no main heading' -> '1 Product page has no main heading'."""
    m = _AFTER_PAGE.match(title)
    if not m:
        return title
    aux, verb = m.group(2), m.group(3)
    if aux:                                          # "can't be reached" stays; "don't" -> "doesn't"
        new = m.group(1) + " " + ("doesn't " if aux == "don't " else aux) + verb
    else:
        v = _IRREGULAR.get(verb) or (verb + "es" if verb.endswith(("s", "sh", "ch", "x")) else verb + "s")
        new = m.group(1) + " " + v
    return new + title[m.end():]


def format_count(n: int, system: str = "in") -> str:
    """Indian grouping by default (3,00,000), international on request (300,000)."""
    if system != "in" or n < 1000:
        return f"{n:,}"
    s = str(n)
    head, tail = s[:-3], s[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail])


def lint_copy() -> list[str]:
    """Style rules for every rule text (design spec §2). Returns problems; empty list = clean."""
    problems = []
    for code, r in RULES.items():
        for field_name in ("title", "why", "fix", "verify"):
            text = getattr(r, field_name)
            if _CODEY.search(text):
                problems.append(f"{code}.{field_name}: internal code in text")
            if "!" in text:
                problems.append(f"{code}.{field_name}: exclamation mark")
        sample = render(code, n_pages=41200, template="Product", subject="https://www.example.com/a",
                        example="https://www.example.com/p/1", value="2.8 s")["title"]
        if len(sample) > 140:
            problems.append(f"{code}.title: longer than 140 characters")
        if r.scope not in ("template", "subject", "page") or r.severity not in SEVERITIES or r.dimension not in DIMENSIONS:
            problems.append(f"{code}: bad scope/severity/dimension")
    return problems
