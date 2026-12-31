# WI-9: values inside components

Until WI-8, a finance, EMI or price component was checked for being **on the page**. Only one number was read from
it: the first amount in its text. WI-9 reads **what the component says** and checks that the values hold together.

## What is read

| Value | Kind | Found in the text by itself when it reads like |
|---|---|---|
| `price` | amount | "Price ₹12,000", "MRP ₹1,05,500", "on purchase of ₹20,000" |
| `emi_amount` | amount | "EMI ₹4,167", "₹999/month", "₹999 per month", "₹8,792 x 12", "6 EMIs of ₹7,750", "instalments of Rs 2,499" |
| `tenure_months` | months | "12 months", "24 EMIs", "x 12", "for 2 years" (24). A warranty ("1 year warranty") is not a tenure. |
| `interest_rate` | percent a year | "10.5% p.a.", "interest rate 12%", "No cost EMI" / "zero interest" (0). A discount ("10% off") is not a rate. |
| `down_payment` | amount | "Down payment ₹5,000", "₹5,000 down" |
| `loan_amount` | amount | "Loan amount ₹45,000", "amount financed ₹45,000" |
| `processing_fee` | amount | "Processing fee ₹499" |

* **Finance and EMI components** get all seven values read from their text, with nothing to set up. These
  patterns are generic, so they hold no site's names, products, prices or selectors.
* **Any component** can list its own fields, with a name, a CSS `selector` inside the component, an
  `attribute`, a `pattern` (a regular expression with one group) and an allowlisted `api_field`. Custom field
  names are allowed too (kind `amount`, `months`, `percent`, `number` or `text`).
* **EMI tables:** a `plan_selector` reads the component one row at a time, giving one plan per row (up to 12).
* **Where values are read:** in the server HTML (every crawled page), in the page after scripts (the browser
  sample) and in the component's API (`api_field`). Both page views read text the same way, with a space
  between elements, so `<span>₹4,167</span><span>12 months</span>` is two numbers, never `416712`.
* A value that is not on the page is left out. It is **never filled in**, and no EMI option is ever invented. A
  component that only says "EMI available" gives no values, no checks and no problem.

```yaml
- key: emi_table
  type: finance
  selectors: [".emi-table"]
  finance: {plans_field: "data.plans[].months"}
  api: {url_pattern: "^/api/plans", fields: ["data.plans[].months"]}
  data:
    plan_selector: ".row"
    tolerance_percent: 1            # default 1 % (at least 1 unit of money)
    fields:
      - {name: emi_amount, selector: ".emi", required: true}
      - {name: tenure_months, selector: ".months", required: true}
      - {name: interest_rate, selector: ".rate"}
```

## What is checked

| Check | Passes when | A mismatch looks like |
|---|---|---|
| Sources agree | every source that shows a value gives the same number | "EMI amount: Server HTML 999 vs Page after scripts 1099" |
| EMI fits | EMI = what the price (less the down payment, or the loan amount), the tenure and the rate give, by the reducing-balance **or** the flat-rate method, within the tolerance. A rate of 0 means price ÷ tenure. | "EMI 3000 doesn't fit price 30000, 12 months, 0% a year: calculated 2500 (no interest)" |
| Price matches | a price shown in the component is the page's price (the amount its price blocks agree on) | "Price in the component 21000 vs the page's price 20000" |
| Tenure offered | a tenure shown is one of the plans the component's API returned | "The page shows 9 months; the finance API's plans are 3, 6 months" |
| Required | every field marked `required` was read | "not shown: EMI amount" |

* Each result is **passed**, **mismatch** or **not checked**. Not checked means the inputs were not all on
  the page, and it is never counted as passed.
* **Without a rate the EMI is not checked**, because a rate is never assumed. The one exception: an EMI that
  is the whole price or more over several months is a mismatch.
* **The expected EMI is calculated** from the values the page showed, only to make the check. It is labelled
  "calculated for the check" wherever it appears, and it is never shown as a value of the page.
* **The arithmetic uses what visitors see:** the page after scripts first, then the server HTML, then the API.

## Statuses and problems (not scored, decision D4)

* **Data mismatch.** A value that disagrees, or a check that fails, makes the component **Data mismatch** and
  opens `WI_DATA_MISMATCH` for that component (the existing rule; its text now names the value and the check).
* **Broken.** A required value that is not shown makes the component **Broken** and opens the new rule
  `WI_DATA_MISSING` (medium). It is confirmed fixed only from a check in which the component was found and every
  required value was read.
* **Two problems at once.** A status is one word, but a component can be broken and show wrong values at the
  same time. The problems come from the evidence behind the status, so both are opened.
* **Phone view.** It stays evidence only (WI-8). Values are read on the computer screen.

## Where to see it

* **API:** `GET /api/v2/sites/{id}/wi/data`. It gives, per component:
  * the pages read and the pages each value was read on;
  * the check results (per plan);
  * the pages with a mismatch, and the pages missing a value.

  It then lists the pages: only those with a problem by default, or all with `problems_only=false`, each with
  every value, where it was read, and the checks.
* **Components screen:** the panel "Values inside components" shows the same summary, and a table of the pages
  with a problem, with their values and the problem in words.
* **Component workbook:** a new sheet, **Component values**, has one row per page, component and plan:
  * every value, as a number;
  * where it was read, and whether the sources agree;
  * the EMI check and the expected EMI (calculated for the check);
  * price against the page, and tenure against the API;
  * required values not shown, the problems, and whether the values were read from the text by themselves.
* **Problems:** `WI_DATA_MISMATCH` and `WI_DATA_MISSING`, with the usual lifecycle.

## Limits

* The text patterns are for English labels with ₹, Rs, INR, $, € or £ amounts written as 1,299, 1,00,000 or
  1299.50. Other wordings need a `selector` or a `pattern`.
* European formats with a decimal comma (1.299,00) are not read.
* The interest rate is taken as a yearly rate. A monthly rate shown on the page needs a custom field.
* A processing fee is read and reported. It is not added to the EMI check, because lenders charge it apart from
  the instalments.
