# PERF-FU-06 — Request-rate policy: what QC does now, and a proposal (no production change)

Base: `main` @ bb4a2b7. **This is a proposal.** Nothing here changes how QC crawls; each item marked *proposed* needs
its own approval and its own PR. Code references are to `main`.

## 1. What QC does now (read from the code)

### 1.1 The site being checked (its own host and its subdomains)

| Control | Now | Where |
|---|---|---|
| Rate | One pace for all of the site's requests (pages, link checks, images on the site's hosts): strict spacing of 1 / rate, no bursts | `_acquire_primary_pace`, engine `:1440` |
| Choice of rate | Presets: Careful 8 (→ 10), Standard 12 (default), Fast 14, Large site 16 (→ 18); a typed rate (≤ 200 req/s, API check) is a hard limit; ≥ 50,000 pages starts at Large site unless another is picked | `qc6/presets.py`, `app.py:385` |
| Rising | An untouched preset rises by 0.25 req/s after 2,000 answers in a row without a WAF / rate-limit answer, up to its ceiling; a typed rate never rises | `_note_primary_ok`, `engine_options` |
| robots.txt `Crawl-delay` | A floor on the spacing (the slower of the two wins) | engine `:1457`, `coverage.py:409` |
| 429 / 403 WAF answers | After 5 in a row: rate × 0.85 (not below the minimum, rate ÷ 3), all requests pause, then the site is probed (`robots.txt`, every 45 s, up to 11 times) before the crawl goes on | `_note_primary_waf`, `_trigger_primary_cooldown`, engine `:1520` |
| Retries | Transport errors (DNS, connect, reset, timeout) at least 2 retries; 429 and 502–504 retried with back-off 0.5 s → 8 s (+ 0–25 % jitter); a numeric `Retry-After` honoured up to 30 s; other 4xx, robots and SSRF refusals never retried | `retry_delay`, engine `:86–96` |
| In flight | At least the preset's page concurrency (10 / 20 / 20 / 35, capped at 20 by `PER_DOMAIN_CONCURRENCY`), growing with the answer time up to 128 — the rate still decides how many start each second | `_get_host_sem`, `_note_latency` |
| Second check | Network failures checked again at the end of the crawl with longer timeouts (8 at a time on main; per host with PERF-FU-02, [#125](https://github.com/shivtej1201/qc_6/pull/125)) | `_recheck_transient` |

### 1.2 Every other host (links and images to other sites and CDNs)

| Control | Now |
|---|---|
| Rate | **No requests-per-second limit.** QC6 passes no per-host budgets (`host_budgets` is empty), so another host is limited only by requests in flight. |
| In flight | `per_host_concurrency` (6) at first, following the host's answer time up to 24 |
| Failures | Circuit breaker: after 8 transport failures in a row, links to that host are not tried for 60 s and are checked again at the end |
| WAF answers | Counted as results; no per-host slow-down unless a budget is configured (`HostRateBudget` exists in the engine, unused by QC6) |

Each unique link is checked once per check (de-duplicated), so the load on another host is the number of unique
addresses on it, not the number of links to it.

## 2. Findings

1. **Other hosts have no rate limit (gap).** With fast answers (≈ 20 ms), 6 requests in flight can mean ≈ 300 requests
   a second to a single external host for as long as there are unique addresses on it (**estimate**, from the in-flight
   limit and answer time; not measured against a real host). Sites with thousands of unique links to one CDN or partner
   site are where this matters.
2. **The site's rate is per check, not per site.** Two checks of the same site at once would each use the full rate.
   QC prevents this today (one check per site at a time, `claim_next`; PR #121 adds an advisory lock that keeps it true
   with several worker processes).
3. **A 403 with a challenge page and a 429 count the same.** Both feed the 5-in-a-row cool-down. This is the safe
   reading.
4. **`Retry-After` above 30 s is cut to 30 s.** A site asking for a longer pause gets requests sooner than it asked for.
5. **The rise is slow and bounded.** +0.25 req/s per 2,000 clean answers, only up to the preset's ceiling; a typed rate
   never rises. This is conservative and needs no change.

## 3. Proposal (each item needs separate approval)

| # | Proposed | Default | Why | Risk |
|---|---|---|---|---|
| P1 | A requests-per-second budget for every other host, using the engine's existing `HostRateBudget`: 4 req/s per host, rising to 8 while it answers cleanly, 5 WAF answers in a row → × 0.85 and a 60 s pause for that host only | 4 → 8 req/s | closes finding 1 with code that already exists and is tested in the engine | link checks of sites with many unique external links take longer (e.g. 5,000 unique links on one CDN: ≥ 10 min at 8 req/s instead of seconds) |
| P2 | Honour `Retry-After` up to 120 s (instead of 30 s), for the host that sent it | 120 s | do what the site asked | a check can pause longer |
| P3 | Show the rate in force on the Live screen when it differs from the chosen one (after a cool-down, or a `Crawl-delay` floor) | on | the user sees why a check is slower than its estimate | none (display only) |
| P4 | A per-site setting for other-host budgets (e.g. the site's own CDN on another domain at the site's rate) | none | some sites serve images from a CDN they own | needs a settings field and validation |
| P5 | Single-domain vs multi-domain: keep "the site's subdomains share the site's rate"; treat other registrable domains as other hosts (P1) | as now | matches what a site owner agrees to | none |

**Safe defaults if P1 is approved:** 4 req/s start, 8 req/s ceiling, per host; never above the site's own rate; the
circuit breaker and second check unchanged.

## 4. How a change would be proven (for any item approved)

- Unit tests of the budget arithmetic (spacing, rise, step-down, pause) — the engine's `HostRateBudget` tests extend
  to the QC6 configuration.
- A fixture run with one external host that answers 429 after N requests: the requests per second to that host,
  measured server-side, never above the budget; the check still completes; no link reported as permanently broken
  because of a 429.
- The 10K mixed benchmark before / after: findings, fixes and score digests equal; crawl time difference reported.

## 5. Not proposed

- No change to the site's default rate (12 req/s) or the presets.
- No higher concurrency anywhere. PERF-FU-02 ([#125](https://github.com/shivtej1201/qc_6/pull/125)) changes only how the end-of-crawl second check is scheduled; every request
  there still waits for the same pace, budgets and cool-downs.
