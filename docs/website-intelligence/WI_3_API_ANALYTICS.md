# Website Intelligence — WI-3: the page's own API calls and its dataLayer

On the browser sample (WI-2), QC now also watches:

* the API calls a component depends on;
* the analytics dataLayer.

This is **observe only** (owner decision D3). QC never sends, replays or changes a request; it records what the page
did by itself while it loaded. No findings or score changes come from this step.

## Which calls

A call is watched only when a component definition has an `api` setting and the call's address matches its
`url_pattern`. The pattern is a regular expression, searched in the path, then in the address without its query
string. For example:

```yaml
- key: price_block
  type: price
  selectors: [".price-box"]
  api: {url_pattern: "^/api/price/", fields: ["data.price", "data.currency", "data.plans[].months"]}
```

Up to 50 watched calls are kept per page.

## What is kept (`wi_api_calls`)

| Kept | Never kept |
|---|---|
| method, endpoint (`scheme://host/path`) | the query string (often carries session ids or tokens) |
| status, time taken (ms) | request bodies, cookies |
| outcome: `ok`, `http_error`, `empty`, `slow` (over 3 s), `failed`, `not_json`, `too_large` (over 1 MB) | response header values |
| the allowlisted fields, after `qc6.wi.redact.pick` and `redact` | any other part of the response |
| the allowlisted fields that did not come back (`_missing`) | |
| the response header names | |
| for a failed call, the browser's failure text (`_failure`) | |

The outcome is `empty` when none of the fields the definition needs came back, even if the body itself isn't empty.

Field paths that name credentials or personal data are refused when a definition is saved (WI-1). Values inside the
allowlist still go through redaction.

## dataLayer

After the page settles, QC reads `window.dataLayer` and keeps:

* whether it is there, and its length;
* the event names (`event`), at most 50;
* the names of the keys pushed, at most 100.

**Values are never read into QC's storage.** Names that look like an e-mail address, a token or a number are dropped
too.

## API

| Method | Path | What |
|---|---|---|
| GET | `/api/v2/sites/{id}/wi/api?run=` | Per component and endpoint: calls, pages, calls by outcome and by status, median and maximum time, how often each field came back or was missing, one example of a good call's fields |
| GET | `/api/v2/sites/{id}/wi/analytics?run=` | Pages read, pages with a dataLayer (and the first 200 without one), event and key names with page counts |

A paused check that resumes reads each page's calls again, replacing that page's earlier rows, so there are no
duplicates.

## Not in this step

* Comparing API values with what the page shows (price shown against price returned): WI-4, with pricing and
  finance.
* Expected analytics events per page type, and tag manager container checks across pages: WI-6, with the reports.
