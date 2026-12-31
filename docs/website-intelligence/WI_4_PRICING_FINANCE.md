# Website Intelligence — WI-4: prices and finance

Building on the views (WI-2) and the page's API calls (WI-3), QC now:

* compares a price or EMI component's amount across the places the same value lives;
* reads a finance component's auto-lead flag and plans, only from what the site's definition names.

**Nothing is invented or calculated.** An amount is only ever read from the page, its structured data or its API.
EMI and instalment values are never computed from a price, a rate or a tenure.

## Price and EMI components (`type: price` or `emi`)

| Source | Where it comes from |
|---|---|
| Server HTML | the component's text in the HTML the crawl read (every page) |
| Page after scripts | the component's text in the browser, after load (sampled pages) |
| Structured data (Offer) | the JSON-LD `Offer.price` read by the existing schema check (`price` components only) |
| Page API | the definition's `api.value_field`, from the page's own call (WI-3; sampled pages) |

`qc6.wi.pricing.parse_amount` reads amounts such as:

* `Rs 1,299`
* `₹ 1,00,000.50`
* `EMI ₹999/month`
* `2 499`

It reads nothing from text like `Call for a price`. A text with several numbers and no money word is ambiguous and is
skipped, for example `Pack of 2, 3 sizes`.

How the sources are compared:

* With **two or more readable sources**, amounts are compared to the paisa or cent.
* When they disagree, the component's status on that page is **Data mismatch**. The evidence shows each source's
  amount.
* With fewer than two readable sources, the price is **not compared**. That is not counted as consistent.

```yaml
- key: price_block
  type: price
  selectors: [".price-box"]
  api: {url_pattern: "^/api/price/", fields: ["data.price"], value_field: "data.price"}
```

## Finance components (`type: finance`)

### The auto-lead flag

The flag is `YES` or `NO` only from the configured signal (owner decision D6). There are three kinds of signal:

* an **attribute** on the component's element;
* a **dataLayer key**: only that key's latest value is read;
* an **API field**: it must be one of the definition's allowlisted fields.

Otherwise the flag is `UNKNOWN`, and the reason says why:

* "No auto-lead signal is configured for this component";
* "The configured signal was not observed on this page".

A visible EMI amount never sets it, and a test checks that. The flag is only given on pages where the component was
found.

### Plans

`finance.plans_field` names one of the API fields (for example `data.plans[].months`). The plans the API returned are
shown as returned: their count and the first 20 values. Pages without that call show no plans; nothing is filled in.

```yaml
- key: finance_offer
  type: finance
  selectors: [".finance"]
  finance:
    auto_lead_signal: {kind: attribute, name: data-auto-lead}
    plans_field: data.plans[].months
  api: {url_pattern: "^/api/fin/", fields: ["data.plans[].months"]}
```

## API

| Method | Path | What |
|---|---|---|
| GET | `/api/v2/sites/{id}/wi/pricing?run=&offset=&limit=` | Per component, pages that are consistent, mismatched or not compared; the mismatched pages with each source's amount |
| GET | `/api/v2/sites/{id}/wi/finance?run=` | Per finance component: YES / NO / UNKNOWN counts, why the unknown ones are unknown, pages with plans, up to 200 pages |

The per-page evidence is also in `GET /api/v2/sites/{id}/wi/observations`.

## Not in this step

* `WI_` problems with fix tracking for mismatches, the next step (unscored).
* Currency comparison (the amount is compared, not the currency sign).
* Strike-through or MRP prices, which need a definition of their own.
