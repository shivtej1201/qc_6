# CANONICAL_CROSS_DOMAIN: evidence and proposal (SEO-1c.2, decision D5)

Status: **proposal only. Nothing in this document is implemented.** SEO-1c.2 leaves the rule's behaviour,
severity and scoring exactly as they were. Any change needs the owner's approval as a separate item.

## Current behaviour (unchanged)

- Source: V5 `OnPageAuditEngine`, `engine/qcv5/audit/seo_audit.py` (the `canon` block after `INDEX_SIGNALS_CONFLICT`).
- It fires when the canonical is an absolute `http(s)` URL whose host differs from the page's host.
  - Only a leading `www.` is ignored, so `www.example.com` and `example.com` count as the same host.
  - `m.example.com` and `example.com` count as different hosts.
- Registry (`qc6/domain/rules.py`): template-level, severity **medium**, category technical, **scored**.

## Evidence

1. **Real check, cross-host confirmed pair.** Test:
   `tests/test_seo_relations.py::test_cross_host_mobile_pair_keeps_the_existing_cross_domain_finding`.
   - Desktop `http://127.0.0.1:<port>/d/shoe` declares
     `<link rel="alternate" media="only screen and (max-width: 640px)">` pointing at `http://localhost:<port>/m/shoe`.
   - That mobile page's canonical points back to the desktop page.
   - The check fetches both hosts.
   - SEO-1c.2 records a confirmed pair (`pair_ok`), and both new mobile rules pass.
   - The existing rule still raises **`CANONICAL_CROSS_DOMAIN`** on the mobile page, as does `CANONICAL_ELSEWHERE`.
   - The same result came from a separate probe run (scratch script, not committed).
2. **This is the setup search engines document for separate mobile URLs.**
   - The desktop page names the mobile page with `rel=alternate media`.
   - The mobile page names the desktop page with `rel=canonical`.
   - So the finding on the mobile page is a false positive for a valid configuration. Because the rule is
     scored and medium, it also lowers the score.
3. **Scope of impact.**
   - It applies only to sites that use separate mobile URLs on another host (`m.` sites) and whose mobile pages
     are crawled. This happens when they are discovered through the alternate link or listed in the sitemap.
   - The benchmark site has no such pages, so the 10K benchmark shows no change either way.

## Proposal (needs approval; not applied)

Suppress `CANONICAL_CROSS_DOMAIN` on a page that is the mobile half of a pair confirmed by SEO-1c.2. Confirmed means
both of these hold:
- a crawled desktop page names this page with `rel=alternate media`;
- this page's canonical is exactly that desktop page.

How:
- Apply the suppression after the coverage analysis, using the `qc_seo_relations` rows with `kind = 'mobile'` and
  verdict `pair_ok` / `pair_mismatch`.
- Do not change the V5 engine.
- Keep the evidence. Record "confirmed separate mobile URL" on the page's SEO status, so the rule reads as
  Not applicable with that reason, not as PASS.
- Every other cross-domain canonical keeps firing, with the same severity and scoring.

What approval would mean:
- **It changes existing rule behaviour and the score.** Sites with `m.` pages would lose those findings and
  their score would rise.
- Fixes for these pages would close as verified on the next complete check. A failed, partial or resumed check
  closes nothing, as today.
- Alternatives:
  - (a) keep the rule as it is (the current state);
  - (b) keep the finding but lower it to info and leave it unscored, which is a severity and scoring change;
  - (c) the suppression above (recommended).
