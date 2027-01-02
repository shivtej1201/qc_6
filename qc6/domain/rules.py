"""Rule catalogue: every finding the product can report, written for people (blueprint §10.7, design spec §2).

Each rule has a scope that decides how findings group into fixes:
  template -> caused by the layout (one fix per page type)
  subject  -> one broken target referenced from many pages (one fix per target)
  page     -> genuinely page-specific
Message fields are str.format templates. Available fields: n_pages, template, subject, example, value.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Dict, Tuple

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
    # V5 codes this rule absorbs (Phase 2). Optional and last, so every
    # existing positional or keyword construction stays valid.
    source_codes: Tuple[str, ...] = ()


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
# SEO-1c cross-page canonical relationships (qc6.seo_relations). New rules: shown, not scored (score_scope).
_r("CANONICAL_TARGET_MISMATCH", "template", "high", "technical",
   "{n_pages} {template} name a different page as their main version",
   "The canonical points to a working page with other content ({value}), so search engines may show that page instead "
   "of this one, or ignore the canonical altogether.",
   "Point the canonical of these pages at their own address (or at a true duplicate of them), not at {subject}.",
   "The next check finds canonicals that point to the same page, or a true duplicate of it.")
_r("CANONICAL_LOOP", "template", "medium", "technical",
   "{n_pages} {template} are in a loop of canonicals that never reaches a main version",
   "The canonicals point around in a circle ({value}), so there is no main version for search engines to pick.",
   "Make one page of the loop canonical to itself and point the others straight at it, not at {subject}.",
   "The next check finds the loop gone.")
_r("CANONICAL_SHARED", "subject", "low", "technical",
   "{value} pages, not all variants of it, name {subject} as their main version",
   "When unrelated pages share one canonical, search engines may drop them from results in favour of that one page.",
   "Check which of these pages are really versions of {subject}; give the others a canonical to their own address.",
   "The next check finds only true variants pointing at {subject}.")
# SEO-1c.2 mobile pairs and hreflang language (qc6.seo_relations). New rules: shown, not scored (score_scope).
_r("MOBILE_ALTERNATE_NOT_RECIPROCAL", "template", "medium", "technical",
   "{n_pages} {template} name a mobile version whose canonical doesn't point back",
   "The page names a separate mobile page (rel=alternate with media), but that mobile page doesn't name this page as "
   "its canonical, so search engines may not treat the two as one page ({value}).",
   "Give the mobile page {subject} a canonical pointing to this desktop page, or remove the alternate link.",
   "The next check finds each named mobile page's canonical pointing back.")
_r("MOBILE_PAIR_MISMATCH", "template", "low", "technical",
   "{n_pages} {template} have a mobile version with different content",
   "The desktop page and its mobile version ({subject}) differ: {value}. Search engines index the mobile version, so "
   "what they see may not be this page.",
   "Make the mobile page show the same product, title, heading and structured data as the desktop page.",
   "The next check finds matching desktop and mobile pages.")
_r("HREFLANG_LANG_MISMATCH", "template", "low", "technical",
   "{n_pages} {template} name a language version whose page declares another language",
   "An hreflang link names a page for one language, but that page's own lang attribute says another ({value}).",
   "Correct the hreflang code, or the lang attribute of {subject}, so they name the same language.",
   "The next check finds every hreflang target declaring the language it is named for.")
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
_r("FIELD_EXPERIENCE_POOR", "template", "high", "performance",
   "Real visitors find {template} slow",
   "Chrome users' own measurements (PageSpeed Insights field data, the numbers search uses for page experience): {value}.",
   "Start with the worst measure: a slow main content usually means a heavy hero image or slow server; slow taps mean long scripts.",
   "Field data updates over 28 days; the 75th percentile reaches 'good' for every measure.")
_r("LAB_ACCESSIBILITY", "template", "medium", "experience",
   "{template} score {value} out of 100 for accessibility in a lab test",
   "Parts of the page are hard or impossible to use with a screen reader, keyboard or low vision.",
   "Fix the failed checks listed in the Lighthouse report: {subject}",
   "The lab score reaches 90 or more.")

# ---- search snippet, head, headings, links, content, URL (qc6.seo_checks) ----------------------------------------
_r("TITLE_OVER_PIXELS", "page", "low", "content",
   "{n_pages} {template} have titles cut off in search results",
   "Google shows about 561 px of a title (20 px Arial); the rest becomes '...': {value}.",
   "Shorten the title so the main words come first and it fits in about 50-60 characters.",
   "The next check finds these titles under 561 px.")
_r("DESCRIPTION_OVER_PIXELS", "page", "low", "content",
   "{n_pages} {template} have meta descriptions cut off in search results",
   "Google shows about 985 px of a description; the rest is cut: {value}.",
   "Shorten the description to about 150 characters, with the offer and a reason to click first.",
   "The next check finds these descriptions under 985 px.")
_r("TITLE_SAME_AS_H1", "page", "low", "content",
   "{n_pages} {template} use the same text for the title and the H1",
   "The title and the main heading say the same thing, so a second phrasing people search for isn't used: {value}.",
   "Keep the H1 for the page's visitors and write the title for search results (a close variant, with the brand).",
   "The next check finds a title different from the H1.")
_r("TITLE_OUTSIDE_HEAD", "template", "high", "technical",
   "{n_pages} {template} have the <title> outside <head>",
   "Browsers move it and search engines may ignore it, so the page can show without its title: {value}.",
   "Put the <title> inside <head>, before any element that only belongs in <body> (images, divs, iframes).",
   "The next check finds the title inside <head>.")
_r("DESCRIPTION_OUTSIDE_HEAD", "template", "medium", "technical",
   "{n_pages} {template} have the meta description outside <head>",
   "Search engines may ignore it and write their own snippet: {value}.",
   "Move the meta description into <head>.",
   "The next check finds it inside <head>.")
_r("ROBOTS_OUTSIDE_HEAD", "template", "high", "technical",
   "{n_pages} {template} have the meta robots tag outside <head>",
   "A noindex / nofollow outside <head> may or may not be obeyed, so indexing becomes unpredictable: {value}.",
   "Move the meta robots tag into <head> (or send an X-Robots-Tag header).",
   "The next check finds it inside <head>.")
_r("SNIPPET_BLOCKED", "template", "medium", "content",
   "{n_pages} {template} forbid a search snippet",
   "nosnippet / max-snippet:0 means search results show no description under the title, which lowers clicks: {value}.",
   "Remove nosnippet / max-snippet:0 unless the text really must not appear in results.",
   "The next check finds no nosnippet on these pages.")
_r("H1_TOO_LONG", "page", "low", "content",
   "{n_pages} {template} have an H1 over 70 characters",
   "A long main heading is hard to scan and dilutes the main phrase: {value}.",
   "Keep the H1 short (under 70 characters) and move the rest into the first paragraph.",
   "The next check finds a shorter H1.")
_r("H2_MISSING", "template", "low", "content",
   "{n_pages} {template} have no H2 subheadings",
   "Without subheadings the page is harder to scan and search engines see less of its structure.",
   "Break the content into sections with H2 subheadings that describe each one.",
   "The next check finds H2s on these pages.")
_r("H2_TOO_LONG", "page", "low", "content",
   "{n_pages} {template} have H2s over 70 characters",
   "Long subheadings are hard to scan: {value}.",
   "Shorten the subheadings to a few words each.",
   "The next check finds these H2s under 70 characters.")
_r("CANONICAL_RELATIVE", "template", "medium", "technical",
   "{n_pages} {template} have a relative canonical URL",
   "A relative canonical is easy to get wrong (on a copy or staging host it points at that host): {value}.",
   "Use the full address in the canonical, https:// and the host included.",
   "The next check finds absolute canonicals.")
_r("CANONICAL_HAS_FRAGMENT", "template", "medium", "technical",
   "{n_pages} {template} have a canonical with a #part",
   "Search engines ignore everything after #, so the canonical may not say what was meant: {value}.",
   "Remove the #part from the canonical URL.",
   "The next check finds canonicals without #.")
_r("CANONICAL_INVALID", "template", "high", "technical",
   "{n_pages} {template} have a canonical that isn't a web address",
   "Search engines ignore it, so they pick the main version of the page themselves: {value}.",
   "Set the canonical to the page's full https:// address.",
   "The next check finds a valid canonical.")
_r("IMAGE_ALT_TOO_LONG", "page", "low", "experience",
   "{n_pages} {template} have image alt text over 100 characters",
   "Screen readers read all of it, and long alt text often means keyword stuffing: {value}.",
   "Describe each image in one short sentence (under 100 characters).",
   "The next check finds shorter alt text.")
_r("UNSAFE_CROSS_ORIGIN_LINK", "template", "low", "security",
   "{n_pages} {template} open other sites in a new tab without rel=noopener",
   "In older browsers the other site can change this page (reverse tabnabbing): {value}.",
   "Add rel=\"noopener\" (or \"noopener noreferrer\") to links with target=\"_blank\".",
   "The next check finds rel=noopener on these links.")
_r("PROTOCOL_RELATIVE_URL", "template", "low", "security",
   "{n_pages} {template} load files with //-addresses",
   "Addresses starting with // follow the page's protocol; on http they load insecurely, and they're an old pattern: {value}.",
   "Use full https:// addresses for scripts, styles, images and frames.",
   "The next check finds https:// addresses instead.")
_r("FORM_INSECURE", "template", "high", "security",
   "{n_pages} {template} send form data without encryption",
   "What people type (names, phone numbers, passwords) travels unencrypted and browsers warn them: {value}.",
   "Post forms to https:// addresses and serve pages with forms over https.",
   "The next check finds these forms on https.")
_r("LINK_TO_LOCALHOST", "template", "high", "links",
   "{n_pages} {template} link to a development address",
   "Links to localhost / 127.0.0.1 work only on a developer's computer, so visitors get an error: {value}.",
   "Replace them with the live address (or a relative link).",
   "The next check finds no localhost links.")
_r("LINK_NO_ANCHOR_TEXT", "template", "medium", "links",
   "{n_pages} {template} have internal links with no text",
   "Search engines and screen readers can't tell where these links go: {value}.",
   "Give each link visible text, or an alt on its image, or an aria-label.",
   "The next check finds text on these links.")
_r("ANCHOR_NOT_DESCRIPTIVE", "template", "low", "links",
   "{n_pages} {template} have links like 'click here' or 'read more'",
   "The link text says nothing about the page it opens, which wastes the strongest internal-linking signal: {value}.",
   "Use link text that names the destination, e.g. 'personal loan interest rates' instead of 'click here'.",
   "The next check finds descriptive link text.")
_r("BROKEN_BOOKMARK", "page", "low", "links",
   "{n_pages} {template} link to a part of the page that doesn't exist",
   "Clicking jumps nowhere: nothing on the page has that id: {value}.",
   "Fix the #part to match an element's id, or add the id to the section.",
   "The next check finds the ids present.")
_r("HIGH_INTERNAL_OUTLINKS", "template", "low", "links",
   "{n_pages} {template} have over 500 internal links",
   "So many links split the page's value thinly and make important links harder to find: {value}.",
   "Trim mega-menus and footers to the links people use; link to hub pages instead of every page.",
   "The next check finds fewer links on these pages.")
_r("HIGH_EXTERNAL_OUTLINKS", "template", "low", "links",
   "{n_pages} {template} have over 100 links to other sites",
   "Many outgoing links can look like a link farm and send visitors away: {value}.",
   "Keep the external links that help visitors; mark paid or user links rel=\"sponsored\" / \"ugc\".",
   "The next check finds fewer external links.")
_r("PLACEHOLDER_TEXT", "page", "high", "content",
   "{n_pages} {template} show 'lorem ipsum' placeholder text",
   "Placeholder text left on a live page looks unfinished to visitors and search engines: {value}.",
   "Replace the placeholder with the real content.",
   "The next check finds no lorem ipsum.")
_r("HEAD_VALUE_UNFILLED", "template", "high", "content",
   "{n_pages} {template} show a template value left empty in the title or meta tags",
   "Search results and shared links show text like 'starting at .' or '{{{{price}}}}' instead of the real value: {value}.",
   "Fill the value in the server HTML (title, meta description, og: and twitter: tags), or leave the words out when "
   "there is no value.",
   "The next check finds every head text filled in.")
_r("IMAGE_ALT_IS_FILENAME", "page", "low", "experience",
   "{n_pages} {template} use an image's file name as its alt text",
   "Screen readers read out the file name, and search engines learn nothing about the image: {value}.",
   "Describe what each image shows in a few words, instead of its file name or camera code.",
   "The next check finds descriptive alt text.")
_r("OG_IMAGE_SHARED", "subject", "low", "content",
   "{n_pages} product pages share one og:image",
   "When these pages are shared, every one shows the same picture ({subject}) instead of its own product: {value} "
   "different products use it.",
   "Set og:image on each product page to that product's main photo.",
   "The next whole-site check finds fewer than 10 products sharing it.")
# the site's organisation compared across its pages (qc6.ruleset_cross_checks, whole-site checks)
_r("CONTACT_DETAILS_INCONSISTENT", "subject", "low", "content",
   "{n_pages} pages give different contact details for {subject}",
   "Visitors, search engines and AI answers can't tell which telephone, e-mail or address is right: {value}.",
   "Give the same contact details on every page: one shared block of structured data, filled from one place.",
   "The next whole-site check finds the same contact details on every page.")
_r("BRAND_DETAILS_INCONSISTENT", "subject", "low", "content",
   "{n_pages} pages describe {subject} differently",
   "A brand described one way here and another way there is harder to recognise as one: {value}.",
   "Use the same name, logo, web address and description for the organisation on every page.",
   "The next whole-site check finds the organisation described the same way on every page.")
_r("ENTITY_ID_UNSTABLE", "subject", "low", "technical",
   "{n_pages} pages give {subject} different @id values",
   "An @id names one thing across the whole site; with a different one on each page, search engines see several "
   "organisations: {value}.",
   "Give the organisation one absolute @id (https://www.example.test/#organization) and use it on every page.",
   "The next whole-site check finds one @id for the organisation.")
_r("READABILITY_DIFFICULT", "page", "low", "content",
   "{n_pages} {template} are very hard to read",
   "Long sentences and long words make the text hard for most readers: {value}.",
   "Use shorter sentences (under 20 words) and everyday words; break up long paragraphs.",
   "The next check finds a reading ease of 30 or more.")
_r("URL_NON_ASCII", "page", "low", "technical",
   "{n_pages} {template} have characters outside A-Z and 0-9 in their address",
   "They're encoded as %XX in links and shares, which is error-prone and hard to read: {value}.",
   "Use lowercase a-z, 0-9 and hyphens in addresses; redirect the old ones.",
   "The next check finds plain addresses.")
_r("URL_HAS_SPACE", "page", "medium", "technical",
   "{n_pages} {template} have a space in their address",
   "Spaces become %20 or +, and links copied by people often break: {value}.",
   "Use hyphens instead of spaces; redirect the old addresses.",
   "The next check finds no spaces.")
_r("URL_REPETITIVE_PATH", "page", "medium", "technical",
   "{n_pages} {template} repeat a folder in their address",
   "/shop/shop/ usually comes from a relative link gone wrong and can make endless duplicate addresses: {value}.",
   "Fix the link that makes these addresses (usually a relative href missing a leading /) and redirect them.",
   "The next check finds no repeated folders.")
_r("CUSTOM_SEARCH", "subject", "medium", "content",
   "Custom search '{subject}': {n_pages} pages",
   "Your own rule '{subject}' matched these pages: {value}.",
   "Fix what the rule looks for, or change the rule on the Custom search screen.",
   "The next check finds no pages for this rule.")

_r("SEMANTIC_SIMILAR", "template", "low", "content",
   "{n_pages} {template} cover the same topic as another page",
   "Their main text points the same way as another page's ({value}); search engines then pick one and the other "
   "competes with it.",
   "Merge the two, make each page answer a different question, or point the weaker one's canonical at the stronger.",
   "The next check finds no closely similar pages.")
_r("LOW_RELEVANCE", "template", "low", "content",
   "{n_pages} {template} are off-topic for the rest of the site",
   "Their main text is far from what the rest of the site is about ({value}): misplaced, thin or spam content dilutes "
   "what search engines think the site covers.",
   "Check each page: remove or move what doesn't belong, or write it for the site's topic.",
   "The next check finds no off-topic pages.")
_r("CUSTOM_JS_FLAG", "subject", "medium", "content",
   "Custom JavaScript '{subject}': {n_pages} pages",
   "Your own snippet '{subject}' flagged these pages in a real browser: {value}.",
   "Fix what the snippet looks for, or change it on the Custom search screen (JavaScript tab).",
   "The next full check flags no pages for this snippet.")

# ---- Visual image QC: the decoded image itself (qc6.image_qc; not scored until severity is approved, D4) --------
_r("IMG_DECODE_FAILED", "subject", "medium", "content",
   "An image used on {n_pages} pages can't be decoded: {subject}",
   "The file starts as a real image but its pixels are truncated or corrupt, so visitors see a broken or partly drawn "
   "picture ({value}).",
   "Re-export and upload the image again at {subject}, or replace it in the {template} template.",
   "The next check decodes the image, or the pages no longer use it.")
_r("IMG_BLANK", "subject", "medium", "content",
   "An image used on {n_pages} pages shows nothing: {subject}",
   "The decoded image is fully transparent ({value}), so the space it takes on the page stays empty.",
   "Replace it with the intended picture, or remove it if it is only a spacer (use CSS for spacing).",
   "The next check finds visible pixels in the image, or the pages no longer use it.")
_r("IMG_ORIENTATION_INVALID", "subject", "low", "content",
   "An image used on {n_pages} pages relies on its EXIF orientation: {subject}",
   "The stored pixels are rotated or mirrored and only the file's orientation tag says how to show them ({value}); "
   "browsers follow it, but some apps, email clients and older software show the picture sideways or mirrored.",
   "Save the image upright (apply the rotation to the pixels and reset the orientation tag to 1).",
   "The next check finds the image stored upright, or the pages no longer use it.")
_r("IMG_DIMENSION_TOO_SMALL", "subject", "low", "content",
   "A social preview image used on {n_pages} pages is too small: {subject}",
   "Sharing platforms skip or shrink preview images below their minimum size ({value}), so shared links show no "
   "picture or a poor one.",
   "Use a larger image for og:image / twitter:image (at least 1200x630 is the common recommendation).",
   "The next check finds the preview image at or above the minimum, or the pages no longer use it.")

_r("IMG_DEFAULT_PLACEHOLDER", "subject", "medium", "content",
   "A placeholder image is shown on {n_pages} pages: {subject}",
   "Visitors see a default or \"no image\" picture instead of the real one ({value}).",
   "Upload the real image for these pages, or fix the template so it doesn't fall back to {subject}. If the picture is "
   "intended, mark it as not a placeholder in the image placeholder list.",
   "The next check finds the pages showing their own image.")
_r("IMG_REPEATED_PLACEHOLDER", "subject", "medium", "content",
   "The same picture is the main image of {n_pages} different pages: {subject}",
   "Different pages of one template show one identical picture where each would normally have its own ({value}); "
   "it is often a fallback shown when the real image is missing. Needs a person's review: it can be intended.",
   "Check a few of these pages. If it is a placeholder, confirm it in the image placeholder list and upload the real "
   "images; if it is intended, mark it as not a placeholder.",
   "The next whole-site check no longer finds the picture repeated on these pages.")

# ---- Image QC part 3: each image as the browser draws it (qc6.image_rendered; not scored until approved, D4) ------
_r("IMG_DISTORTED", "subject", "medium", "content",
   "An image is shown stretched on {n_pages} pages: {subject}",
   "The browser stretches the picture to a box of a different shape ({value}), so people, products or text in it "
   "look squashed.",
   "Keep the box at the picture's shape (set only the width, or use aspect-ratio), or use object-fit: cover or "
   "contain; if the file itself has the wrong shape, export it at the shape the layout needs.",
   "The next check visits these pages on the same device and finds the image drawn at its own shape.")
_r("IMG_EXCESSIVE_CROP", "subject", "low", "content",
   "Most of an image is cut off on {n_pages} pages: {subject}",
   "The box shows only part of the picture ({value}); the part people need (a face, a product, text) may be cut off. "
   "Needs a person's review: cropping is often intended.",
   "Look at the page: if the important part is cut, give the box the picture's shape, move object-position to the "
   "subject, or use a picture cropped for this box.",
   "The next check visits these pages on the same device and finds most of the picture inside its box.")
_r("IMG_UPSCALE_BLUR", "subject", "medium", "content",
   "An image is shown larger than its real size on {n_pages} pages: {subject}",
   "The browser enlarges the picture ({value}), so it looks soft or blurry.",
   "Upload a larger file (at least the size it is shown at, twice that for high-density screens), or add larger "
   "srcset candidates; otherwise show it smaller.",
   "The next check visits these pages on the same device and finds the image drawn at or below its real size.")
_r("IMG_ASPECT_RATIO_MISMATCH", "subject", "low", "experience",
   "An image's width and height attributes don't match its shape on {n_pages} pages: {subject}",
   "The attributes tell the browser a different shape from the real picture ({value}), so it reserves the wrong "
   "space and the page moves when the picture arrives, or the picture is drawn at the wrong shape.",
   "Set width and height to the picture's real size (or any pair with the same ratio).",
   "The next check visits these pages on the same device and finds attributes with the picture's shape.")
_r("IMG_REPLACED_BY_PLACEHOLDER", "subject", "medium", "content",
   "A script replaces an image with a placeholder on {n_pages} pages: {subject}",
   "The page gives this image, but a script on the page swaps it for a default picture in the browser ({value}), "
   "usually because the image didn't load. Visitors see the placeholder; the page's HTML doesn't show it.",
   "Make the image load (check the address, the file and its access), or give these pages their own image. If the "
   "swap is intended, mark it as intended in Image QC.",
   "The next check visits these pages on the same device and finds the image drawn without the swap.")

# ---- Image QC part 5: an optional vision model (qc6.image_vision; off by default, always needs review; not scored, D4)
_r("IMG_CONTEXT_MISMATCH", "subject", "medium", "content",
   "The main picture may not show what the page is about on {n_pages} pages: {subject}",
   "A vision model looked at the page's main picture with its title and heading and judged that it shows something "
   "else ({value}). Needs a person's review: a model's impression is not proof.",
   "Look at the page: if the picture is wrong, upload the right one or fix the template that chooses it; if it is "
   "right, mark the finding as a false positive.",
   "The next check with the vision model on judges the page's main picture as matching, or the page shows another one.")
_r("IMG_WRONG_VARIANT", "subject", "medium", "content",
   "The main picture may show another variant on {n_pages} pages: {subject}",
   "The page names a specific colour, size, pattern or model, and a vision model judged that the picture shows a "
   "different one ({value}). Needs a person's review: a model's impression is not proof.",
   "Look at the page: if the picture shows the wrong variant, link the variant's own picture; if it is right, mark "
   "the finding as a false positive.",
   "The next check with the vision model on judges the picture as showing the page's variant, or the page shows another one.")

# ---- Website Intelligence: the site's own component definitions (qc6.wi; not scored, owner decision D4) ---------
_r("WI_COMPONENT_MISSING", "subject", "medium", "experience",
   "Component '{subject}' is missing (pages: {n_pages})",
   "A page part your team expects on these pages was not found in the server HTML or, where checked, in the "
   "browser: {value}.",
   "Restore the component on these pages, or narrow where the definition expects it.",
   "The next check finds the component on every page where it is expected (pages it could not verify stay open).")
_r("WI_COMPONENT_BROKEN", "subject", "high", "experience",
   "Component '{subject}' is broken (pages: {n_pages})",
   "The component is on these pages but does not work as defined: {value}.",
   "Fix the component's behaviour (or remove the component that should not be there).",
   "The next check runs the same interaction on these pages and it works.")
_r("WI_DATA_MISMATCH", "subject", "high", "content",
   "Component '{subject}' shows different values (pages: {n_pages})",
   "The amount differs between the places that show it (server HTML, page after scripts, structured data, the "
   "page's API): {value}.",
   "Make every source give the same value, usually by fixing the one that is out of date.",
   "The next check compares at least two sources on these pages and they agree.")
_r("WI_DATA_MISSING", "subject", "medium", "content",
   "Component '{subject}' doesn't show a required value (pages: {n_pages})",
   "The component is on these pages, but a value your team marked required (for example the EMI amount or the "
   "tenure) is not shown in it: {value}.",
   "Show the value in the component on these pages, or stop marking it required in the definition.",
   "The next check reads every required value in the component on these pages.")

# ---- hreflang targets, mobile viewport (qc6.site_checks) -------------------------------------------------------
_r("HREFLANG_TO_BROKEN", "template", "high", "technical",
   "{n_pages} {template} name a broken page as a language version",
   "Search engines ignore a language version that doesn't load, so visitors in that country may get the wrong page.",
   "Point the hreflang link at the working address of that language version, or fix {subject}.",
   "The next check finds every hreflang link pointing at a page that loads.")
_r("HREFLANG_TO_REDIRECT", "template", "medium", "technical",
   "{n_pages} {template} name a redirecting address as a language version",
   "hreflang links must point at the final address; a redirect can make search engines drop the pairing.",
   "Use the address {subject} redirects to in the hreflang link.",
   "The next check finds no hreflang link that redirects.")
_r("HREFLANG_TO_NOINDEX", "template", "high", "technical",
   "{n_pages} {template} name a noindex page as a language version",
   "A language version that asks not to be indexed can't be shown in search, so the hreflang set breaks.",
   "Remove noindex from {subject}, or drop it from the hreflang set.",
   "The next check finds every language version indexable.")
_r("HREFLANG_TO_NON_CANONICAL", "template", "medium", "technical",
   "{n_pages} {template} name a non-canonical page as a language version",
   "hreflang and canonical disagree: {subject} says another address is the main version, so search engines may ignore the pairing.",
   "Point the hreflang link at the canonical address of that language version.",
   "The next check finds hreflang links pointing at canonical pages only.")
_r("HREFLANG_RELATIVE", "template", "medium", "technical",
   "{n_pages} {template} use relative addresses in hreflang links",
   "Search engines expect full addresses (with https:// and the host) in hreflang links: {value}.",
   "Write each hreflang href as a full address.",
   "The next check finds full addresses in every hreflang link.")
_r("VIEWPORT_NOT_RESPONSIVE", "template", "high", "experience",
   "{n_pages} {template} have a fixed-width viewport",
   "Phones show the page zoomed out instead of fitting the screen, and search engines rate it as not mobile friendly: {value}.",
   "Use <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"> and a layout that fits narrow screens.",
   "The next check finds width=device-width on these pages.")
_r("VIEWPORT_BLOCKS_ZOOM", "template", "medium", "experience",
   "{n_pages} {template} stop visitors from zooming",
   "People with low vision zoom to read; the viewport turns that off (accessibility rule WCAG 1.4.4): {value}.",
   "Remove user-scalable=no and any maximum-scale below 2 from the viewport.",
   "The next check finds zoom allowed on these pages.")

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

# ---- SEO / GEO / AEO ruleset (docs/implementation/SEO_GEO_AEO_GAP_ANALYSIS.md): new, so not scored (D4) -------------
# crawler access (qc6.robots_check, the check's own robots.txt)
_r("SEARCH_ENGINE_BLOCKED", "subject", "high", "technical",
   "robots.txt keeps {subject} out of the site",
   "{value}: that search engine can't read the home page, so the site can drop out of its results.",
   "Remove the Disallow for this crawler's own group in robots.txt, unless keeping it out is intended.",
   "The next check finds the home page allowed for this crawler.")
_r("AI_CRAWLER_BLOCKED", "subject", "low", "technical",
   "robots.txt keeps the AI crawler {subject} out of the site",
   "{value}. This can be intended: each of these crawlers serves a different use, and the site owner decides which "
   "may read the site.",
   "Confirm the choice. If this crawler should read the site, remove its Disallow; if not, mark the problem "
   "won't fix.",
   "The next check finds the home page allowed for this crawler, or the problem stays marked won't fix.")
# answers and articles (qc6.answer_checks, the page's server HTML)
_r("QUESTION_HEADING_NO_ANSWER", "page", "low", "content",
   "A question heading has no answer under it",
   "Answer engines and readers look for the answer right after a question: {value}.",
   "Put a short, direct answer (a sentence or two) straight after each question heading, or make the heading a "
   "label instead of a question.",
   "The next check finds text under every question heading.")
_r("FAQ_SCHEMA_NOT_VISIBLE", "page", "medium", "content",
   "FAQ structured data the page doesn't show",
   "Questions and answers in structured data must also be visible on the page, or search engines may ignore the "
   "markup: {value}.",
   "Show the same questions and answers on the page (in its server HTML), or remove the ones that aren't shown from "
   "the FAQPage markup.",
   "The next check finds every FAQPage question and answer in the page text.")
_r("ARTICLE_AUTHOR_MISSING", "template", "low", "content",
   "{n_pages} {template} are articles with no author",
   "Readers, search engines and AI answers can't tell who wrote the article: {value}.",
   "Name the author: an author in the Article structured data, and a visible byline or a link with rel=\"author\".",
   "The next check finds an author on each article.")
_r("ARTICLE_DATE_MISSING", "template", "low", "content",
   "{n_pages} {template} are articles with no publication date",
   "Nobody can tell how current the article is: {value}.",
   "Add datePublished (and dateModified when it changes) to the Article structured data, and show the date on the "
   "page, for example in a <time datetime> element.",
   "The next check finds a publication date on each article.")
_r("SCHEMA_DATE_INVALID", "template", "medium", "content",
   "{n_pages} {template} have an invalid date in their structured data ({subject})",
   "Search engines ignore or distrust dates they can't read or that make no sense: {value}.",
   "Write dates in ISO 8601 (2026-05-01 or 2026-05-01T09:30:00+05:30), never in the future, with dateModified on or "
   "after datePublished.",
   "The next check finds valid dates.")
_r("SCHEMA_SAMEAS_INVALID", "template", "low", "content",
   "{n_pages} {template} have a sameAs entry that isn't a full address ({subject})",
   "sameAs links an entity to its official profiles; an entry that isn't a full http(s) address links to nothing: "
   "{value}.",
   "List the full addresses of the official profiles (https://...) in sameAs.",
   "The next check finds only full addresses in sameAs.")
_r("ENTITY_NAME_MISMATCH", "template", "low", "content",
   "{n_pages} {template} give the site two different names",
   "Search engines and AI answers rely on one consistent name for the business or site: {value}.",
   "Use the same name in og:site_name, the WebSite structured data and the Organization structured data.",
   "The next check finds one name.")
# accessibility and machine readability (qc6.answer_checks)
_r("MAIN_LANDMARK_MISSING", "template", "low", "experience",
   "{n_pages} {template} have no main content area",
   "Screen readers and machines use the main landmark to find the page's content: {value}.",
   "Wrap the page's main content in one <main> element.",
   "The next check finds a <main> element.")
_r("FORM_FIELD_NO_LABEL", "template", "low", "experience",
   "{n_pages} {template} have form fields with no label",
   "Screen readers can't say what to type in these fields: {value}.",
   "Give each field a <label for=\"...\">, or an aria-label when there is no visible label.",
   "The next check finds a label for every form field.")
_r("BUTTON_NO_NAME", "template", "low", "experience",
   "{n_pages} {template} have buttons with no name",
   "Screen readers announce these only as \"button\": {value}.",
   "Give each icon-only button an aria-label (or visible text) that says what it does.",
   "The next check finds a name for every button.")
# more of the ruleset's backlog (qc6.ruleset_page_checks, the page's server HTML; nothing is requested)
_r("SCHEMA_TYPE_UNKNOWN", "template", "medium", "content",
   "{n_pages} {template} use a structured data type that isn't in schema.org ({subject})",
   "Search engines ignore structured data of a type they don't know: {value}.",
   "Use the schema.org type's exact name (names are case-sensitive: Product, not product), or an extension type "
   "written as a full address.",
   "The next check finds only schema.org types.")
_r("SCHEMA_PROPERTY_UNKNOWN", "template", "low", "content",
   "{n_pages} {template} use structured data property names that aren't in schema.org",
   "Search engines skip properties they don't know, so the value is lost: {value}.",
   "Use the schema.org property's exact name (names are case-sensitive: priceCurrency, not pricecurrency).",
   "The next check finds only schema.org property names.")
_r("SCHEMA_IMAGE_URL_INVALID", "template", "medium", "content",
   "{n_pages} {template} give an image address in their structured data that can't be fetched",
   "Rich results need an image search engines can fetch; this one can't be: {value}. (The address itself wasn't "
   "requested.)",
   "Give the full web address (https://...) of a real image in image, logo and thumbnailUrl.",
   "The next check finds a web address in every image property.")
_r("LOCAL_BUSINESS_ADDRESS_MISSING", "template", "medium", "content",
   "{n_pages} {template} describe a local business without a full address",
   "Local results and maps need the business's street address and town: {value}.",
   "Add address as a PostalAddress with streetAddress, addressLocality, postalCode and addressCountry, matching "
   "the address shown on the page.",
   "The next check finds a street address and town for every local business.")
_r("VIDEO_THUMBNAIL_MISSING", "template", "medium", "content",
   "{n_pages} {template} have video structured data with no thumbnail",
   "A video can't be shown as a video result without a thumbnail image: {value}.",
   "Add thumbnailUrl with the full address of an image of the video.",
   "The next check finds a thumbnailUrl for every VideoObject.")
_r("VIDEO_SCHEMA_INCOMPLETE", "template", "medium", "content",
   "{n_pages} {template} have video structured data without a name or upload date",
   "Search engines need the video's name and upload date to show it as a video result: {value}.",
   "Add name (the video's title) and uploadDate (ISO 8601, e.g. 2026-05-01) to each VideoObject.",
   "The next check finds a name and uploadDate for every VideoObject.")
_r("SECRET_IN_PAGE", "page", "high", "security",
   "A page's HTML contains a credential",
   "Anyone who opens the page's source can copy it and use it: {value}.",
   "Remove the credential from the page and its scripts, revoke it and issue a new one, and keep secrets on the "
   "server only.",
   "The next check finds no credential in the page's HTML.")
_r("PRIVACY_LINK_MISSING", "template", "medium", "content",
   "{n_pages} {template} ask for personal details without a link to a privacy policy",
   "People are asked for their details without being told how they will be used: {value}.",
   "Link to the privacy policy from the page, next to the form or in the footer.",
   "The next check finds a privacy policy link on every page with such a form.")
# commerce, local business, video and audio (qc6.ruleset_schema_checks, the page's server HTML)
_r("OFFER_SHIPPING_MISSING", "template", "low", "content",
   "{n_pages} {template} could add shipping details to their product offers",
   "Shipping details are recommended (not required): with them shopping results can show delivery cost and time. "
   "{value}.",
   "Add shippingDetails (an OfferShippingDetails with shippingRate and shippingDestination) to each offer, or "
   "hasShippingService on the Organization.",
   "The next check finds shipping details for every priced offer.")
_r("OFFER_RETURN_POLICY_MISSING", "template", "low", "content",
   "{n_pages} {template} could add a return policy to their product offers",
   "A return policy is recommended (not required): with it shopping results can show the returns terms. {value}.",
   "Add hasMerchantReturnPolicy (a MerchantReturnPolicy) to each offer, or once on the Organization.",
   "The next check finds a return policy for every priced offer.")
_r("MERCHANT_POLICY_INCOMPLETE", "template", "medium", "content",
   "{n_pages} {template} have a return policy or shipping details missing a required field",
   "Search engines ignore a return policy or shipping details without their required fields: {value}.",
   "Give MerchantReturnPolicy applicableCountry and a returnPolicyCategory (with merchantReturnDays for a finite "
   "window), and OfferShippingDetails shippingDestination and shippingRate.",
   "The next check finds the required fields.")
_r("LOCAL_BUSINESS_PHONE_MISSING", "template", "low", "content",
   "{n_pages} {template} describe a local business without a telephone number",
   "Local results and maps show a number to call when the business gives one: {value}.",
   "Add telephone, in international form (+91 20 1234 5678), matching the number shown on the page.",
   "The next check finds a telephone for every local business.")
_r("LOCAL_BUSINESS_HOURS_MISSING", "template", "low", "content",
   "{n_pages} {template} describe a local business without opening hours",
   "Local results show whether the business is open when it gives its hours: {value}.",
   "Add openingHoursSpecification (dayOfWeek, opens, closes) matching the hours shown on the page.",
   "The next check finds opening hours for every local business.")
_r("OPENING_HOURS_INVALID", "template", "medium", "content",
   "{n_pages} {template} give opening hours search engines can't read",
   "Opening hours in the wrong form are ignored, so the business may show as closed or without hours: {value}.",
   "Write openingHours as \"Mo-Fr 09:00-17:00\", or use openingHoursSpecification with dayOfWeek (Monday ...) and "
   "opens / closes as hh:mm.",
   "The next check finds readable opening hours.")
_r("SCHEMA_DUPLICATE_CONFLICT", "template", "medium", "content",
   "{n_pages} {template} describe the same thing twice with different values",
   "Search engines can't tell which description is right, and may use neither: {value}.",
   "Describe each entity once, or give every description of it the same values (one @id, one price).",
   "The next check finds one set of values for each entity.")
_r("VIDEO_NOT_MARKED_UP", "template", "low", "content",
   "{n_pages} {template} have a video with no video structured data",
   "Search engines find and show videos more readily with VideoObject markup: {value}.",
   "Add a VideoObject for each video: name, description, thumbnailUrl, uploadDate, and contentUrl or embedUrl.",
   "The next check finds a VideoObject on every page with a video.")
_r("VIDEO_DESCRIPTION_MISSING", "template", "low", "content",
   "{n_pages} {template} have video structured data without a description",
   "The description helps search engines understand and show the video: {value}.",
   "Add description: a sentence or two on what the video shows.",
   "The next check finds a description for every VideoObject.")
_r("VIDEO_DURATION_INVALID", "template", "low", "content",
   "{n_pages} {template} give a video duration search engines can't read",
   "A duration in the wrong form is ignored: {value}.",
   "Write duration as an ISO 8601 duration: PT1M30S for 1 minute 30 seconds.",
   "The next check finds readable durations.")
_r("VIDEO_CONTENT_URL_MISSING", "template", "low", "content",
   "{n_pages} {template} have video structured data that doesn't say where the video is",
   "Without contentUrl or embedUrl, search engines can't fetch the video itself: {value}.",
   "Add contentUrl (the video file) or embedUrl (the player) to each VideoObject.",
   "The next check finds contentUrl or embedUrl for every VideoObject.")
_r("AUDIO_METADATA_MISSING", "template", "low", "content",
   "{n_pages} {template} have audio with no audio structured data",
   "Search engines and assistants find audio more readily when it is described: {value}.",
   "Add an AudioObject (or PodcastEpisode) for each audio player, with name, description and contentUrl.",
   "The next check finds a named AudioObject for the page's audio.")
# trust, accessibility, security and content (qc6.ruleset_trust_checks, the page's server HTML)
_r("ABOUT_LINK_MISSING", "page", "low", "content",
   "The home page doesn't link to an About page",
   "Visitors, search engines and AI answers look for who is behind a site: {value}.",
   "Link to an About page (who you are, where you are, since when) from the home page, in the menu or the footer.",
   "The next check finds a link to an About page on the home page.")
_r("CONTACT_ROUTE_MISSING", "page", "low", "content",
   "The home page gives no way to get in touch",
   "A way to reach the business is a basic trust signal for visitors and search engines: {value}.",
   "Link to a contact page from the home page, or give a phone (tel:) or e-mail (mailto:) link.",
   "The next check finds a contact link on the home page.")
_r("FAVICON_MISSING", "page", "low", "technical",
   "The home page declares no site icon",
   "Search engines show the icon declared on the home page next to the site's results: {value}.",
   "Add <link rel=\"icon\" href=\"/favicon.ico\"> (a square image, 48 px or larger) to the home page's head.",
   "The next check finds a <link rel=\"icon\"> on the home page.")
_r("TERMS_LINK_MISSING", "template", "low", "content",
   "{n_pages} {template} sell without a link to terms and conditions",
   "Buyers look for the terms of sale before paying: {value}.",
   "Link to the terms and conditions from pages that sell, next to the price or in the footer.",
   "The next check finds a terms link on every page that sells.")
_r("NAV_LANDMARK_MISSING", "template", "low", "experience",
   "{n_pages} {template} have no navigation landmark",
   "Screen readers use the navigation landmark to find and skip the menu: {value}.",
   "Wrap the menu's links in a <nav> element (with an aria-label when there are several).",
   "The next check finds a <nav> element.")
_r("TABLE_HEADERS_MISSING", "template", "low", "experience",
   "{n_pages} {template} have data tables with no header cells",
   "Screen readers can't say which column or row a value belongs to: {value}.",
   "Mark the header row or column with <th> cells (scope=\"col\" or \"row\"); give layout tables role=\"presentation\".",
   "The next check finds a <th> in every data table.")
_r("SCRIPT_INTEGRITY_MISSING", "template", "low", "security",
   "{n_pages} {template} load files from a public CDN without an integrity check",
   "If the CDN's copy were changed, the page would run it unchecked: {value}.",
   "Add integrity=\"sha384-...\" and crossorigin=\"anonymous\" to the tag (the CDN shows the hash for each version).",
   "The next check finds an integrity attribute on each fixed-version CDN file.")
_r("TERM_REPEATED", "page", "low", "content",
   "A word is repeated far more than any other on a page",
   "Text written around one repeated word reads badly and can look like keyword stuffing; a person should read the "
   "page to judge: {value}.",
   "Read the page: if the repetition isn't natural, rewrite it for readers, with synonyms and the words people use.",
   "The next check finds no word repeated far beyond the others.")
_r("IMAGE_FILENAME_UNINFORMATIVE", "template", "low", "content",
   "{n_pages} {template} have images with a camera's or tool's default file name",
   "A file name that says what the picture shows helps image search a little; these say nothing: {value}.",
   "Rename the files to say what they show (steel-kettle-1-5-litre.jpg), and update the pages.",
   "The next check finds descriptive file names.")

# ---- Phase 2: checks the V5 engine makes that used to arrive as generic page / link checks ------------------------
# Severity, scope and dimension: docs/implementation/PHASE_2_RULE_COVERAGE_AUDIT.md section 5. {value} is the detail
# V5 wrote for the finding (never invented); {subject} is the address or file the problem is about.

# links and resources whose status QC could not confirm or that are not usable
_r("LINK_ACCESS_DENIED", "subject", "medium", "links",
   "{n_pages} pages link to an address that refuses access",
   "The address answers 401 or 403, so visitors without access hit a wall and search engines can't follow the link.",
   "Check {subject}: link to a public page instead, or remove the link if the target is meant to be private.",
   "The next check finds the address open, or no longer linked.")
_r("LINK_NOT_VERIFIED", "subject", "medium", "links",
   "{n_pages} pages link to an address QC could not verify",
   "The address was rate-limited, blocked by a firewall or failed on the network, so QC can't say whether it works ({value}).",
   "Open {subject} yourself. If it works, allow QC's checker (New check, Show the allow rule); if not, fix or remove the link.",
   "The next check gets an answer from the address.")
_r("LINK_BLOCKED_BY_ROBOTS", "subject", "low", "links",
   "{n_pages} pages link to an address robots.txt keeps QC away from",
   "QC respects robots.txt, so it did not check this address. Search engines are kept away from it too.",
   "If {subject} should be found in search, allow it in robots.txt; otherwise there is nothing to fix.",
   "The next check is allowed to check the address, or it is no longer linked.")
_r("LINK_TO_PRIVATE_ADDRESS", "subject", "medium", "security",
   "{n_pages} pages link to a private or internal network address",
   "Visitors can't reach a private address, and the link exposes how the internal network is set up.",
   "Replace the link to {subject} with its public address, or remove it.",
   "The next check finds no link to a private address.")
_r("LINK_REDIRECT_UNRESOLVED", "subject", "medium", "links",
   "{n_pages} pages link to an address whose redirect couldn't be followed to the end",
   "QC stopped following the redirects before reaching a page, so visitors may not reach one either ({value}).",
   "Link straight to the final page, and make {subject} redirect there in one step.",
   "The next check follows the address to a working page.")
_r("LINK_MALFORMED", "subject", "medium", "links",
   "{n_pages} pages contain a malformed link",
   "The address can't be opened as written (spaces, a bad port or a broken scheme), so the link goes nowhere.",
   "Correct the address {subject} in the page or template it comes from.",
   "The next check finds no malformed link.")
_r("LINK_INSECURE_HTTP", "subject", "low", "security",
   "{n_pages} pages link to an insecure http address",
   "Visitors leave the secure site through this link, and browsers may warn them about it.",
   "Change the link to the https version of {subject}.",
   "The next check finds the link on https.")
_r("SIGNAL_URL_INSECURE_HTTP", "subject", "medium", "technical",
   "{n_pages} pages point their canonical or hreflang at an insecure http address",
   "Search engines are told the preferred version of the page is the http one, which is usually not what you want.",
   "Point the canonical or hreflang tag at the https version of {subject}.",
   "The next check finds these tags pointing at https addresses.")

# pages QC was asked to check that could not be read
_r("PAGE_CLIENT_ERROR", "page", "high", "technical",
   "A page QC was asked to check answers with a client error",
   "The page refused the request ({value}), so visitors and search engines arriving here see an error instead.",
   "Make the page public, or remove it from the sitemap or list if it is not meant to be visited.",
   "The next check gets the page.")
_r("PAGE_UNREACHABLE", "page", "high", "technical",
   "A page QC was asked to check could not be loaded",
   "The request timed out, failed or ended in a broken redirect ({value}), so the page may be down for visitors too.",
   "Check that the page loads quickly and that any redirect from it ends on a working page.",
   "The next check loads the page.")
_r("SITEMAP_URL_BLOCKED_BY_ROBOTS", "page", "medium", "technical",
   "A sitemap page is blocked by robots.txt",
   "The sitemap asks search engines to visit the page while robots.txt forbids it, so the page can't be crawled.",
   "Allow the page in robots.txt, or remove it from the sitemap if it shouldn't be in search.",
   "The next check finds the page allowed, or no longer in the sitemap.")
_r("SITEMAP_URL_PRIVATE", "page", "medium", "security",
   "A sitemap lists a private or internal network address",
   "Search engines and visitors can't reach it, and the sitemap exposes an internal address.",
   "Remove the address from the sitemap or replace it with the public one.",
   "The next check finds no private address in the sitemap.")
_r("SITEMAP_URL_REDIRECTS", "page", "medium", "technical",
   "A sitemap page redirects",
   "Sitemaps should list final addresses; listing one that redirects wastes crawl time ({value}).",
   "List the final address in the sitemap instead.",
   "The next check finds the sitemap listing the final address.")
_r("SITEMAP_URL_NOT_HTML", "page", "low", "technical",
   "A sitemap lists an address that isn't a web page",
   "The sitemap is for pages; a file or document there is not audited as a page ({value}).",
   "Remove it from the page sitemap (files can go in their own sitemap if they should be found).",
   "The next check finds only web pages in the sitemap.")
_r("PAGE_TOO_LARGE_TO_AUDIT", "page", "high", "technical",
   "A page is so large that QC audited only part of it",
   "Very large pages load slowly and search engines may also read only the first part ({value}).",
   "Make the page smaller: split long lists into pages and remove inline data that isn't needed.",
   "The next check reads the whole page.")
_r("PAGE_NO_LINKS", "template", "medium", "links",
   "{n_pages} {template} have no links QC could find",
   "Without links visitors reach a dead end and search engines can't discover other pages from here.",
   "Check that the {template} template's navigation and content links are plain <a href> links in the HTML.",
   "The next check finds links on these pages.")
_r("SOFT_404", "page", "high", "technical",
   "A page says it was not found but answers as if it exists",
   "Search engines may keep an error page in results, or drop a real page that looks like one ({value}).",
   "Return a real 404 or 410 for missing pages, or fix the content if the page should exist.",
   "The next check finds a proper status for this page.")

# head tags and indexing signals
_r("CANONICAL_MISSING", "template", "low", "technical",
   "{n_pages} {template} have no canonical tag",
   "Without one, search engines guess which address is the main one when the same page is reachable in several ways.",
   "Add <link rel=\"canonical\" href=\"...\"> with the page's own full address to the {template} template.",
   "The next check finds a canonical tag on these pages.")
_r("CANONICAL_MULTIPLE", "template", "medium", "technical",
   "{n_pages} {template} have more than one canonical tag",
   "Conflicting canonical tags make search engines ignore all of them ({value}).",
   "Keep one canonical tag in the {template} template and remove the others (often one comes from a plugin).",
   "The next check finds one canonical tag per page.")
_r("CANONICAL_OUTSIDE_HEAD", "template", "medium", "technical",
   "{n_pages} {template} have their canonical tag outside the head",
   "Search engines only read canonical tags inside <head>, so this one is ignored.",
   "Move the canonical tag into the <head> of the {template} template.",
   "The next check finds the canonical tag in the head.")
_r("CANONICAL_CROSS_DOMAIN", "template", "medium", "technical",
   "{n_pages} {template} point their canonical at another domain",
   "Search engines may show the other domain's page instead of yours ({value}).",
   "If the content belongs to this site, point the canonical at this site's own address.",
   "The next check finds canonicals on this domain, or you confirm the other domain is intended.")
_r("INDEX_SIGNALS_CONFLICT", "page", "medium", "technical",
   "A page sends conflicting indexing signals",
   "Its canonical, noindex and robots settings disagree, so search engines pick one and may not pick yours ({value}).",
   "Decide whether the page should be in search, then make the canonical, robots meta and headers say the same.",
   "The next check finds consistent signals.")
_r("PAGE_NOFOLLOW", "template", "medium", "links",
   "{n_pages} {template} tell search engines not to follow their links",
   "A page-wide nofollow stops search engines discovering and valuing the pages these link to.",
   "Remove nofollow from the robots meta tag (or X-Robots-Tag header) of the {template} template unless it is intended.",
   "The next check finds no page-wide nofollow.")
_r("INTERNAL_NOFOLLOW", "template", "low", "links",
   "{n_pages} {template} mark links to your own pages as nofollow",
   "Search engines may not follow or value these internal links, which weakens the pages they point to.",
   "Remove rel=\"nofollow\" from internal links in the {template} template.",
   "The next check finds internal links without nofollow.")
_r("META_REFRESH", "template", "medium", "technical",
   "{n_pages} {template} redirect with a meta refresh",
   "A timed refresh is slow for visitors and a weaker signal than a real redirect for search engines.",
   "Replace the meta refresh with a server redirect (301 for permanent moves).",
   "The next check finds no meta refresh.")
_r("TITLE_MULTIPLE", "template", "medium", "technical",
   "{n_pages} {template} have more than one title tag",
   "Search engines pick one of them, and it may not be the one you wrote ({value}).",
   "Keep one <title> in the {template} template and remove the others.",
   "The next check finds one title per page.")
_r("TITLE_TOO_LONG", "template", "low", "content",
   "{n_pages} {template} have a title that is too long",
   "Search results cut long titles off, so the end of the title isn't seen ({value}).",
   "Keep titles to about 60 characters with the most important words first.",
   "The next check finds shorter titles.")
_r("DESCRIPTION_TOO_LONG", "template", "low", "content",
   "{n_pages} {template} have a meta description that is too long",
   "Search results cut long descriptions off, so part of the message is lost ({value}).",
   "Keep descriptions to about 155 characters and put the key point first.",
   "The next check finds shorter descriptions.")
_r("DESCRIPTION_MULTIPLE", "template", "low", "technical",
   "{n_pages} {template} have more than one meta description",
   "Search engines pick one, or neither, so the text shown in results is unpredictable.",
   "Keep one meta description in the {template} template and remove the others.",
   "The next check finds one meta description per page.")
_r("H1_EMPTY", "template", "low", "content",
   "{n_pages} {template} have an empty main heading",
   "The H1 tag is there but has no text, so it tells visitors and search engines nothing.",
   "Fill the H1 of the {template} template with the page's main topic.",
   "The next check finds text in the H1.")
_r("HEADING_LEVEL_SKIPPED", "template", "low", "content",
   "{n_pages} {template} skip heading levels",
   "Screen reader users navigate by headings; jumping levels makes the structure hard to follow ({value}).",
   "Use headings in order (H2 under H1, H3 under H2) in the {template} template; style them with CSS instead.",
   "The next check finds headings in order.")
_r("OPEN_GRAPH_INCOMPLETE", "template", "low", "content",
   "{n_pages} {template} have incomplete social sharing tags",
   "When the page is shared, social networks show a poor preview or guess the image and title ({value}).",
   "Add og:title, og:description, og:image and og:url to the {template} template.",
   "The next check finds complete sharing tags.")
_r("HTML_LANG_MISSING", "template", "low", "experience",
   "{n_pages} {template} don't declare their language",
   "Screen readers may read the page in the wrong accent, and browsers can't offer translation correctly.",
   "Add lang=\"...\" (for example lang=\"en\") to the <html> tag of the {template} template.",
   "The next check finds a language on these pages.")
_r("VIEWPORT_MISSING", "template", "medium", "experience",
   "{n_pages} {template} have no viewport tag",
   "Phones show the desktop layout zoomed out, which is hard to read and use.",
   "Add <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"> to the {template} template.",
   "The next check finds a viewport tag.")
_r("CHARSET_MISSING", "template", "low", "technical",
   "{n_pages} {template} don't declare their character set",
   "Browsers may show accented letters and symbols as garbage when they guess the encoding wrong.",
   "Add <meta charset=\"utf-8\"> near the top of the <head> of the {template} template.",
   "The next check finds a character set.")
_r("HTML_STRUCTURE_INCOMPLETE", "template", "low", "technical",
   "{n_pages} {template} are missing basic HTML structure",
   "Without <html>, <head> or <body> browsers and search engines have to guess where things belong ({value}).",
   "Make the {template} template output a complete HTML document.",
   "The next check finds the full structure.")
_r("PAGE_EMPTY", "template", "high", "content",
   "{n_pages} {template} are empty",
   "The page answered but sent no content, so visitors see a blank page and search engines have nothing to index.",
   "Check what the {template} template returns: a server or template error is often sending an empty page.",
   "The next check finds content on these pages.")
_r("JS_SHELL_SUSPECTED", "template", "medium", "experience",
   "{n_pages} {template} seem to need JavaScript to show their content",
   "The HTML holds almost no text, so search engines that don't run scripts, and slow devices, may see an empty page ({value}).",
   "Render the main content on the server (or pre-render it) for the {template} template.",
   "The next check finds the content in the HTML.")
_r("THIN_CONTENT", "template", "low", "content",
   "{n_pages} {template} have very little text",
   "Pages with little to read rarely rank and may be seen as low quality ({value}).",
   "Add useful text that answers what visitors come for, or merge these pages into stronger ones.",
   "The next check finds more text on these pages.")
_r("CONTENT_DUPLICATE", "template", "medium", "content",
   "{n_pages} {template} have the same text as other pages",
   "Search engines pick one copy to show and may ignore the others ({value}).",
   "Make each page's text different, or point the copies' canonical at the main one.",
   "The next check finds the text unique, or the copies pointing at the main page.")
_r("URL_DOUBLE_SLASH", "template", "low", "technical",
   "{n_pages} {template} have a double slash in their address",
   "Addresses with // can be a second copy of the page and usually come from a link-building bug.",
   "Fix the template or link that builds the address, and redirect the // version.",
   "The next check finds no double slashes.")
_r("SITEMAP_URL_PARAMETERS", "page", "low", "technical",
   "A sitemap page has query parameters in its address",
   "Parameters often mark filtered, tracked or duplicate versions; sitemaps should list the clean address.",
   "List the address without parameters in the sitemap, if that is the real page.",
   "The next check finds a clean address in the sitemap.")

# structured data
_r("SCHEMA_JSON_INVALID", "template", "medium", "content",
   "{n_pages} {template} have structured data that can't be read",
   "A JSON-LD block has a syntax error, so search engines ignore all of it ({value}).",
   "Fix the JSON-LD in the {template} template (a validator shows the exact error).",
   "The next check reads all structured data on these pages.")
_r("SCHEMA_MISSING", "template", "low", "content",
   "{n_pages} {template} have no structured data",
   "Structured data helps search engines understand the page and can earn richer results.",
   "Add JSON-LD (schema.org) that fits the page type, filled from the page's own data.",
   "The next check finds structured data on these pages.")

# international
_r("HREFLANG_INVALID_CODE", "template", "medium", "technical",
   "{n_pages} {template} use an invalid hreflang language code",
   "Search engines ignore hreflang tags with codes they don't recognise ({value}).",
   "Use ISO language codes, with an optional region (en, en-GB, pt-BR), in the {template} template.",
   "The next check finds valid codes.")
_r("HREFLANG_NO_SELF", "template", "low", "technical",
   "{n_pages} {template} don't list themselves in their hreflang tags",
   "Each language version should name itself too; without it search engines may ignore the set.",
   "Add an hreflang tag pointing at the page itself to the {template} template.",
   "The next check finds the self reference.")
_r("HREFLANG_NO_X_DEFAULT", "template", "low", "technical",
   "{n_pages} {template} have no x-default hreflang",
   "Visitors whose language isn't listed get no default page from search engines.",
   "Add hreflang=\"x-default\" pointing at the page for everyone else.",
   "The next check finds an x-default.")
_r("HREFLANG_CONFLICT", "template", "medium", "technical",
   "{n_pages} {template} give one language several addresses",
   "Search engines can't tell which address is meant for that language ({value}).",
   "Keep one address per language in the {template} template's hreflang tags.",
   "The next check finds one address per language.")
_r("HREFLANG_NO_RETURN_LINK", "template", "medium", "technical",
   "{n_pages} {template} name language versions that don't link back",
   "Hreflang only counts when both pages point at each other ({value}).",
   "Add the matching hreflang tag on the other language version.",
   "The next check finds the return links.")

# site structure and sitemaps
_r("SITEMAP_SLASH_DUPLICATE", "template", "medium", "technical",
   "{n_pages} {template} are listed with and without a trailing slash",
   "Two addresses for one page split its signals and waste crawl time ({value}).",
   "Pick one form, redirect the other, and list only that one in the sitemap.",
   "The next check finds one address per page.")
_r("ORPHAN_PAGE", "template", "low", "links",
   "{n_pages} {template} have no links from the other checked pages",
   "Visitors can't find these pages by browsing, and search engines treat them as less important.",
   "Link to these pages from relevant pages, menus or category pages.",
   "The next check finds links to these pages.")
_r("NOT_IN_SITEMAP", "template", "low", "technical",
   "{n_pages} linked pages are missing from the sitemap",
   "Pages that should be in search are found faster when the sitemap lists them.",
   "Add these pages to the sitemap, or noindex or redirect them if they shouldn't be in search.",
   "The next check finds them in the sitemap.")
_r("SITEMAP_LASTMOD_INVALID", "subject", "low", "technical",
   "{n_pages} pages in a sitemap have an unreadable last-modified date",
   "Search engines ignore dates they can't read, so they can't tell what changed ({value}).",
   "Write dates in {subject} in W3C format, for example 2026-12-13 or 2026-12-13T10:00:00+05:30.",
   "The next check finds valid dates.")
_r("SITEMAP_LASTMOD_FUTURE", "subject", "low", "technical",
   "{n_pages} pages in a sitemap have a last-modified date in the future",
   "Future dates are wrong, and search engines may stop trusting the sitemap's dates ({value}).",
   "Set the dates in {subject} from each page's real last change.",
   "The next check finds no future dates.")
_r("SITEMAP_LASTMOD_MISSING", "subject", "low", "technical",
   "A sitemap gives no last-modified dates",
   "Without dates search engines can't tell which pages changed and recrawl them less efficiently ({value}).",
   "Add a <lastmod> for each page in {subject}, from the page's real last change.",
   "The next check finds dates in the sitemap.")
_r("SITEMAP_UNAVAILABLE", "subject", "high", "technical",
   "A sitemap could not be fetched",
   "Search engines can't read it either, so the pages it lists are found more slowly ({value}).",
   "Make {subject} load (check its address, server errors and robots.txt).",
   "The next check fetches the sitemap.")
_r("SITEMAP_TOO_LARGE", "subject", "high", "technical",
   "A sitemap is over the size limit",
   "Search engines stop at 50,000 addresses or 50 MB per file, so the rest are ignored ({value}).",
   "Split {subject} into several sitemaps listed in a sitemap index.",
   "The next check finds each sitemap within the limits.")
_r("SITEMAP_DUPLICATE_URLS", "subject", "low", "technical",
   "A sitemap lists the same address more than once",
   "Repeats waste the sitemap's limit and suggest the file is built incorrectly ({value}).",
   "List each address once in {subject}.",
   "The next check finds no repeats.")
_r("SITEMAP_FORMAT_INVALID", "subject", "medium", "technical",
   "A sitemap doesn't follow the sitemap format",
   "Search engines may skip entries, or the whole file, when it breaks the sitemaps.org protocol ({value}).",
   "Fix {subject}: the sitemap namespace on the root, an absolute http(s) <loc> in every entry, W3C dates in "
   "<lastmod>, and only the elements the protocol allows.",
   "The next check reads the sitemap without format problems.")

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



# ---- named checks the V5 engine makes, redirects, security headers, CO2 (batch 5) ------------------------------
_r("H1_MULTIPLE", "template", "low", "content",
   "{n_pages} {template} have more than one H1",
   "Several main headings make it unclear what the page is about ({value}).",
   "Keep one H1 for the page's main topic in the {template} template and make the others H2 or H3.",
   "The next check finds one H1 per page.")
_r("TITLE_TOO_SHORT", "template", "low", "content",
   "{n_pages} {template} have a very short title",
   "A short title wastes the space search results give it and often misses the words people search for ({value}).",
   "Write titles of about 30 to 60 characters that say what the page offers.")
_r("DESCRIPTION_TOO_SHORT", "template", "low", "content",
   "{n_pages} {template} have a very short meta description",
   "A short description gives searchers little reason to click, and search engines may replace it ({value}).",
   "Write descriptions of about 70 to 155 characters that sum up the page.")
_r("IMAGE_ALT_MISSING", "template", "medium", "experience",
   "{n_pages} {template} have images with no alt attribute",
   "Screen readers read out the file name instead, and image search can't tell what the picture shows.",
   "Give each image an alt text that says what it shows, or alt=\"\" when it is decoration.")
_r("URL_UPPERCASE", "template", "low", "technical",
   "{n_pages} {template} have capital letters in their address",
   "Web addresses are case-sensitive on most servers, so /Shoes and /shoes can become two copies of one page.",
   "Use lower-case addresses and redirect the capitalised ones.")
_r("URL_TOO_LONG", "template", "low", "technical",
   "{n_pages} {template} have a very long address",
   "Long addresses are hard to share and read, and are cut off in search results ({value}).",
   "Keep addresses short: a few meaningful words, no repeated folders or session values.")
_r("URL_UNDERSCORES", "template", "low", "technical",
   "{n_pages} {template} use underscores in their address",
   "Search engines treat hyphens as word breaks but may read words joined by underscores as one word.",
   "Use hyphens between words in new addresses. Change existing ones only with redirects.")
_r("DESCRIPTION_DUPLICATE", "subject", "low", "content",
   "{n_pages} pages share the meta description \"{subject}\"",
   "Search results show the same text for different pages, so people can't tell which one they want.",
   "Write a meta description for each page that says what makes it different.")
_r("H1_DUPLICATE", "subject", "low", "content",
   "{n_pages} pages share the H1 \"{subject}\"",
   "Pages with the same main heading look like the same page to visitors and search engines.",
   "Give each page an H1 that names what is specific to it.")
_r("REDIRECT_CHAIN", "subject", "medium", "links",
   "{n_pages} pages link to an address that redirects more than once",
   "Each extra redirect adds a delay, and search engines may stop following after a few hops ({value}).",
   "Link straight to {subject}, and make the old address redirect there in one step.")
_r("REDIRECT_LOOP", "subject", "high", "links",
   "{n_pages} pages link to an address that redirects in a loop",
   "The address never reaches a page: browsers show an error and search engines give up ({value}).",
   "Fix the redirect rules for {subject} so it ends on a real page, then update the links.")
_r("PAGE_NOT_HTTPS", "template", "high", "security",
   "{n_pages} {template} are served over plain http://",
   "Browsers mark these pages Not secure, anything typed in them can be read on the way, and HTTPS is a ranking signal.",
   "Serve the pages over https:// and redirect the http:// addresses there.")
# response headers the crawl received (qc6.ruleset_header_checks)
_r("COOKIE_FLAGS_MISSING", "template", "low", "security",
   "{n_pages} {template} set cookies without the flags they need",
   "A cookie without Secure can travel over plain http, and a sign-in cookie without HttpOnly can be read by any "
   "script on the page: {value}.",
   "Set Secure on every cookie of an https site, HttpOnly on session and sign-in cookies, and SameSite=Lax (or Strict) "
   "unless the cookie must be sent from other sites (then SameSite=None; Secure).",
   "The next check finds the flags on every cookie.")
_r("STATIC_FILES_NOT_CACHED", "subject", "low", "performance",
   "Images of {subject} are served without a cache lifetime",
   "Browsers download these images again on every visit instead of keeping them: {value}.",
   "Serve images (and other static files) with Cache-Control: public, max-age=31536000 when their address changes with "
   "the file, or a shorter max-age when it doesn't.",
   "The next whole-site check finds a cache lifetime on the images.")
# the sitemaps' extensions (qc6.ruleset_sitemap_checks; subject and page: the sitemap's address)
_r("SITEMAP_IMAGE_ENTRY_INVALID", "subject", "low", "technical",
   "The sitemap {subject} has image entries without an image address",
   "Search engines can't use an image entry without its <image:loc>: {value}.",
   "Give every <image:image> an absolute http(s) <image:loc> (the image's own address).",
   "The next whole-site check finds every image entry complete.")
_r("SITEMAP_VIDEO_ENTRY_INVALID", "subject", "low", "technical",
   "The sitemap {subject} has incomplete video entries",
   "Search engines ignore a video entry without its thumbnail, title, description and video address: {value}.",
   "Give every <video:video> a <video:thumbnail_loc>, <video:title>, <video:description> and a <video:content_loc> "
   "or <video:player_loc>.",
   "The next whole-site check finds every video entry complete.")
_r("SITEMAP_NEWS_ENTRY_INVALID", "subject", "low", "technical",
   "The sitemap {subject} has incomplete news entries",
   "A news entry needs its publication, date and title to be used: {value}.",
   "Give every <news:news> a <news:publication> with <news:name> and <news:language>, a W3C <news:publication_date> "
   "and a <news:title>.",
   "The next whole-site check finds every news entry complete.")
_r("SITEMAP_HREFLANG_INVALID", "subject", "low", "technical",
   "The sitemap {subject} has invalid hreflang alternates",
   "Search engines ignore alternates with an invalid language code, two addresses for one code, or without the "
   "entry's own address: {value}.",
   "Use ISO language codes (en, en-GB, x-default), one address per code, and list each entry's own address among its "
   "alternates.",
   "The next whole-site check finds every entry's alternates valid.")
_r("IMAGE_SITEMAP_MISSING", "subject", "low", "content",
   "The sitemaps of {subject} could list its images",
   "Image entries in a sitemap help search engines find images, above all ones loaded by scripts: {value}.",
   "Add <image:image> entries (the image sitemap extension) to the sitemap entries of the pages that show the images.",
   "The next whole-site check finds images listed in a sitemap.")
# the site's /llms.txt (qc6.ruleset_llms_checks; subject and page: the llms.txt address)
_r("LLMS_TXT_LINK_BROKEN", "subject", "low", "content",
   "The llms.txt of {subject} links to pages that don't work",
   "AI tools that read llms.txt are sent to pages that are broken, moved or kept out of search: {value}.",
   "Point each link in llms.txt at the page's current, indexable address, or remove the link.",
   "The next whole-site check finds every llms.txt link to the site's pages answering.")
_r("LLMS_TXT_INVALID", "subject", "low", "content",
   "The llms.txt of {subject} has no title",
   "An llms.txt needs at least an H1 title naming the site or project: {value}.",
   "Start llms.txt with a line '# <site or project name>', then a short summary and the links.",
   "The next whole-site check finds an H1 title in llms.txt.")
_r("HTTP_NOT_REDIRECTED", "subject", "high", "security",
   "The http:// address of {subject} doesn't move visitors to https://",
   "People who type the address or follow old links stay on an insecure copy of the site ({value}).",
   "Redirect every http:// address to the same https:// address with a 301.")
_r("SECURITY_NO_HSTS", "template", "medium", "security",
   "{n_pages} {template} don't tell browsers to always use https",
   "Without Strict-Transport-Security a visitor's first request can go over http://, where it can be intercepted ({value}).",
   "Send Strict-Transport-Security: max-age=31536000 (add includeSubDomains once every subdomain is on https).")
_r("SECURITY_NO_CSP", "template", "low", "security",
   "{n_pages} {template} have no Content-Security-Policy",
   "A Content-Security-Policy limits which scripts can run, so an injected script does far less harm.",
   "Add a Content-Security-Policy header. Start in report-only mode, then enforce it.")
_r("SECURITY_NO_NOSNIFF", "template", "low", "security",
   "{n_pages} {template} let browsers guess file types",
   "Without X-Content-Type-Options: nosniff a browser may run an uploaded file as a script.",
   "Send X-Content-Type-Options: nosniff on every response.")
_r("SECURITY_NO_FRAME_PROTECTION", "template", "medium", "security",
   "{n_pages} {template} can be shown inside another site",
   "Another site can load these pages in a hidden frame and trick visitors into clicking (clickjacking).",
   "Send X-Frame-Options: SAMEORIGIN, or frame-ancestors 'self' in the Content-Security-Policy.")
_r("SECURITY_NO_REFERRER_POLICY", "template", "low", "security",
   "{n_pages} {template} share full page addresses with other sites",
   "Full addresses, with any search terms or IDs in them, go to every site the page links to or loads from ({value}).",
   "Send Referrer-Policy: strict-origin-when-cross-origin.")
_r("PAGE_CO2_HIGH", "template", "low", "performance",
   "{n_pages} {template} have a high carbon footprint per view",
   "Heavy pages take more energy to send and show: an estimated {value}, rated E or F on the Sustainable Web Design scale.",
   "Make the {template} pages lighter: compress and resize images, drop unused scripts and fonts.",
   "The next check rates these pages D or better.")

# ---- technical SEO gaps: link targets, LCP image, parameter URLs, Search Console vs the crawl (qc6.tech_checks) ----
_r("LINK_TO_NON_CANONICAL", "subject", "medium", "links",
   "{n_pages} pages link to a page whose canonical is another address",
   "Each link points search engines at a copy ({subject}) that says the main version is {value}, so link value and crawl time go to the copy.",
   "Change the links to point straight at {value}, the canonical address.",
   "The next check finds the links pointing at the canonical address.")
_r("LINK_TO_NOINDEX", "subject", "low", "links",
   "{n_pages} pages link to a page that asks not to be indexed",
   "Internal links to {subject} send visitors and search engines to a page kept out of search. Fine for a basket or login page; a mistake for content.",
   "If the page should be found in search, remove its noindex; if not, link to it less (for example only where it is needed).",
   "The next check finds the target indexable, or fewer links to it.")
_r("LCP_IMAGE_LAZY", "template", "high", "performance",
   "The main image of {template} is lazy-loaded",
   "The largest image on screen ({value}) is the page's main content, and loading=\"lazy\" makes the browser wait before fetching it.",
   "Remove loading=\"lazy\" from the main (above the fold) image and add fetchpriority=\"high\". Keep lazy loading for images further down.",
   "Real-visitor checks find the main image loaded eagerly.")
# what the real-browser visit sees of the page's loading (qc6.visit_page_checks; the ruleset backlog)
_r("IMAGES_EAGER_BELOW_FOLD", "template", "low", "performance",
   "Images far down {template} load before anyone scrolls",
   "The browser fetches images the visitor may never reach, competing with the first screen: {value}.",
   "Add loading=\"lazy\" to images below the first screen (keep the main, above the fold image eager).",
   "Real-visitor checks find the images further down loaded only when scrolled to.")
_r("MOBILE_HORIZONTAL_OVERFLOW", "template", "medium", "experience",
   "{template} is wider than a phone screen",
   "On a phone the page scrolls sideways, which makes it hard to read and use: {value}.",
   "Find the element that is too wide (fixed widths, wide tables or images, negative margins) and let it shrink "
   "to the screen (max-width: 100%, responsive tables, overflow-wrap).",
   "Real-visitor checks on a phone find the page no wider than the screen.")
_r("MOBILE_STRUCTURED_DATA_MISSING", "template", "medium", "technical",
   "Structured data of {template} is missing on phones",
   "Search engines index the phone version of a page, and it lacks structured data the page's HTML has: {value}.",
   "Serve the same structured data to phones as to desktop browsers (dynamic serving and separate mobile pages "
   "often leave it out).",
   "Real-visitor checks on a phone find the same structured data as the page's HTML.")
_r("THIRD_PARTY_SCRIPTS_MANY", "template", "low", "performance",
   "{template} loads many scripts from other sites",
   "Each other site's script costs a connection and main-thread time, and its owner can change it at any time: "
   "{value}.",
   "Remove the scripts you no longer use, load the rest after the page (async / defer, or on interaction), and "
   "host the ones you can yourself.",
   "Real-visitor checks find fewer scripts from other sites.")
_r("STATIC_FILE_REQUESTED_TWICE", "template", "low", "performance",
   "{template} requests the same file more than once",
   "The browser downloads the same script, stylesheet, image or font again during one visit: {value}.",
   "Include each file once, and serve files with a cache lifetime so a second reference is read from the cache.",
   "Real-visitor checks find each file requested once.")
_r("PRELOAD_UNUSED", "template", "low", "performance",
   "{template} preloads files it doesn't use",
   "The browser reports preloaded files not used within a few seconds of the load; they compete with what the page "
   "needs: {value}.",
   "Remove the <link rel=\"preload\"> of files the page doesn't use early, or match its as= and crossorigin to "
   "how the file is used.",
   "Real-visitor checks find every preloaded file used.")
_r("PARAMETER_URL_INDEXABLE", "template", "medium", "technical",
   "{n_pages} {template} with URL parameters can be indexed",
   "Addresses with parameters ({value}) multiply the same content into many URLs, which splits ranking signals and wastes crawl time.",
   "Point each one's canonical at the address without the parameters (or the clean version), or stop linking to the parameter versions.",
   "The next check finds these addresses canonical to a clean URL, or noindex.")
_r("SEARCH_PAGE_NOT_OK", "page", "high", "technical",
   "A page Google shows in search is {value}",
   "Search Console reports impressions for this address, but the check found it {value}. Searchers land on a problem, and the page will drop out.",
   "Bring the page back (answer 200, indexable, canonical to itself), or redirect it to the closest live page.",
   "The next check finds the page answering 200, indexable and canonical to itself.")
_r("SITEMAP_PAGE_NO_IMPRESSIONS", "template", "low", "content",
   "{n_pages} {template} in the sitemap got no search impressions",
   "These pages are indexable and listed in the sitemap, yet Search Console recorded no impressions for them in the synced days ({value}).",
   "Check they are indexed (Growth, All URLs, Ask Google), then improve, merge or remove the weakest of them.",
   "A later sync shows impressions for these pages.")
_r("GOOGLE_NOT_INDEXED", "page", "high", "technical",
   "Google hasn't indexed a page you want indexed: {value}",
   "The page is indexable and canonical to itself, but Google's URL Inspection says it is not in the index ({value}).",
   "Fix what the reason names (for example thin or duplicate content, a robots block, or no internal links), then ask for indexing in Search Console.",
   "A later inspection says the page is indexed.")
_r("GOOGLE_OTHER_CANONICAL", "page", "medium", "technical",
   "Google picked a different canonical for this page: {value}",
   "You name this page as the main version, but Google chose {value}. Google ranks its choice, not yours.",
   "Make the pages clearly different, or accept Google's choice: point the canonical and internal links at it.",
   "A later inspection shows Google using your canonical.")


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
        if title.startswith("1 pages "):                            # "1 pages link to ..." -> "1 page links to ..."
            title = "1 page " + title[len("1 pages "):]
        title = _singular_verb(title)
    return {"title": title, "why": r.why.format_map(f), "fix": r.fix.format_map(f), "verify": r.verify.format_map(f)}


_IRREGULAR = {"are": "is", "have": "has", "do": "does", "go": "goes"}
_AFTER_PAGE = re.compile(r"^(1 .*?\bpage) (can't |don't )?([a-z]+)\b")


_MODAL = {"can", "could", "may", "might", "must", "shall", "should", "will", "would"}
_PREPOSITION = {"in", "with", "without", "on", "from", "at", "for", "of", "under", "over"}


def _singular_verb(title: str) -> str:
    """'1 Product page have no main heading' -> '1 Product page has no main heading'. A modal stays ('1 Product page
    can be shown'); after a preposition the verb comes later ('1 page in a sitemap have' -> '1 page in a sitemap has')."""
    m = _AFTER_PAGE.match(title)
    if not m:
        return title
    aux, verb = m.group(2), m.group(3)
    if not aux and verb in _MODAL:
        return title
    if not aux and verb in _PREPOSITION:
        rest = re.sub(r"\b(" + "|".join(_IRREGULAR) + r")\b", lambda w: _IRREGULAR[w.group(1)], title[m.end():], count=1)
        return title[:m.end()] + rest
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


def _attach_source_codes() -> None:
    """Rule.source_codes from the Phase 2 V5 mapping table (qc6.domain.v5_map), so the table stays the one source."""
    from qc6.domain.v5_map import source_codes
    for rule, codes in source_codes().items():
        RULES[rule] = replace(RULES[rule], source_codes=codes)


_attach_source_codes()
