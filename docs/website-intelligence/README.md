# Website Intelligence

QC checks the page parts a site defines (prices, finance offers, galleries, forms, store locators…) in the server
HTML of every page and in a real browser on a sample. It reports what it found without changing the SEO score.

| Step | Doc | What |
|---|---|---|
| WI-0 | the audit docs (branch `docs/website-intelligence-audit`) | architecture audit and capability-gap matrix |
| WI-A | `WI_A_FIRST_RULES.md` (branch `feature/wi-ssr-rules`) | three server-HTML SEO rules (unscored) and the SEO tags sheet |
| WI-1 | `WI_1_FOUNDATION.md` | statuses, component definitions, redaction, WI score, plans, tables |
| WI-2 | `WI_2_COMPONENTS.md` | server-HTML and browser views per component, the components stage |
| WI-3 | `WI_3_API_ANALYTICS.md` | the page's own API calls and dataLayer (observe only) |
| WI-4 | `WI_4_PRICING_FINANCE.md` | prices across sources; finance flags and plans from configured signals |
| WI-5 | `WI_5_INTERACTIONS.md` | opt-in safe clicks; store-locator results |
| WI-6 | `WI_6_SCREEN_AND_WORKBOOK.md` | Components screen; component workbook in the Report Centre |
| WI-7 | `WI_7_PROBLEMS.md` | component problems with fix tracking, not scored |
| WI-8 | `WI_8_EVIDENCE.md` | the browser sample on a phone screen; screenshots with the 500 MB cap |
| WI-9 | `WI_9_COMPONENT_VALUES.md` | values inside components (price, EMI, tenure, rate, down payment...) and the checks on them: sources agree, EMI fits, price matches the page, tenure offered, required values shown |

## Owner decisions applied (2026-12-31)

* **D2:** the browser is used on a sample per template plus a configurable URL list; the server-HTML view is read on
  every page.
* **D3:** API capture is observe-only.
* **D4:** every new rule is unscored.
* **D5:** the evidence cap is 500 MB per check, for the screenshots (WI-8).
* **D6:** auto-lead comes only from a configured per-site signal; otherwise it is UNKNOWN.

## Not done yet

* Problems found only on a phone. The phone view is evidence; problems and the WI score come from the computer
  screen (WI-8).
* Typing into inputs, and multi-step flows (Journeys covers those).
* Opening the component workbook in Microsoft Excel. It was only read back with openpyxl.
