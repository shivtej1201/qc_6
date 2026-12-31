# Website Intelligence — WI-5: interactions and store locator

## Interactions (opt-in, per component)

A definition can ask QC to click once and check what happens. This runs on the browser sample, after the page's
views, API calls and dataLayer were read, so a click can't change what WI-2 to WI-4 saw.

```yaml
- key: faq_open
  type: accordion
  selectors: [".faq"]
  interaction: {click: ".faq-q", expect: {state: visible, selector: ".faq-a"}}
- key: variant
  type: price
  selectors: [".price-box"]
  interaction: {click: ".swatch", expect: {state: text_changed}}
```

`click` is optional; without it, the component itself is clicked. The expected result (`state`) is one of:

| State | Passes when |
|---|---|
| `visible` | the expected element is shown after the click |
| `hidden` | no expected element is shown (e.g. a modal closed) |
| `expanded` | the expected element has `aria-expanded="true"` or is an open `<details>` |
| `text_changed` | the component's text changed |

How the result changes the component's status:

* The click **ran and the expected result did not happen**: the status on that page is **Broken**.
* **Not run**, because there was nothing to click or it was not safe: the status doesn't change. The reason is kept
  in `evidence.interaction.why`.

### Safety

QC never types, never submits a form and never goes to another page:

* **Before the click**, the element is checked in the page. A link to another address, or a submit button or input
  inside a form, is **not clicked**. The reason is kept: "Not clicked: it is a link to another page" or "Not clicked:
  it would submit a form".
* **While clicking**, every navigation of that page is blocked by the browser's request route. A script that tries
  to go elsewhere fails, and the result is recorded.
* The test records the browser's requests to the fixture. It checks there are none to the link's or the script's
  address, and no POST at all.

## Store locator results

A `store_locator` component's `results_field` names one of its API fields (for example `data.stores[].name`). The
number of results the page's own API returned is kept as `evidence.results`. Nothing else is kept beyond the
allowlisted fields and redaction (WI-1, WI-3).

QC doesn't type a location; the locator is read as the page loads it.

## Not in this step

* Typing into search or locator inputs (that would need test values per site and an owner decision).
* Multi-step journeys (the existing Journeys feature covers those).
