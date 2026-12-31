"""Website Intelligence: component inventory, business data, pricing / finance, API and analytics observation, and
interaction checks, on top of the existing crawl and browser stage (docs/website-intelligence/).

Modules:
  status       the component status model (PRESENT, NOT_PRESENT, BROKEN, DATA_MISMATCH, NOT_VERIFIED, ...)
  components   per-site component definitions: validation, the built-in types, YAML / JSON import and export
  redact       what may be kept from an observed API payload or page value, and what is always removed
  weights      the Website Intelligence weights and score, kept apart from the health score
  plans        remediation planning fields for a fix (priority, owner team, sprint, effort, verification gate)

Nothing here changes the health score, its weights, rule semantics or fix identity.
"""
