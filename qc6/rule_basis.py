"""How each rule reaches its verdict: Measured, Rule-based or Heuristic. A label for readers, not a change to any rule.

  Measured     a quantity measured in this check (time, bytes, layout shift, rendered pixels, a lab or field score, or
               a status Google reports), compared with a stated threshold
  Rule-based   a deterministic check of what the page or file contains (a tag present or missing, a value's length,
               a status code, an attribute, an exact duplicate, a header)
  Heuristic    an estimate or a similarity judgement (topic similarity, readability, spelling suggestions, image
               content, a carbon estimate, "seems to need JavaScript"): a signal to review, not a proof

"Not measurable" and "Not checked" aren't properties of a rule: they are per page, in 23 Rule Coverage.

The label follows the rule's checker (qc6.domain.rule_checkers), with the exceptions listed here by name.
"""
from __future__ import annotations

from typing import Dict

MEASURED, RULE_BASED, HEURISTIC = "Measured", "Rule-based", "Heuristic"
BASES = (MEASURED, RULE_BASED, HEURISTIC)

MEASURED_CHECKERS = {"lighthouse", "pagespeed", "image_rendered", "search_console", "url_inspection"}
HEURISTIC_CHECKERS = {"semantic", "image_vision", "image_placeholders", "languagetool"}

MEASURED_RULES = {
    "SLOW_SERVER",                                     # response time of the fetch
    "HEAVY_ASSET", "PAGE_WEIGHT_HEAVY", "PAGE_JS_HEAVY",   # transfer sizes
    "SLOW_MAIN_CONTENT", "LAYOUT_SHIFT", "SLOW_RESPONSE_TO_TAP", "CONSENT_SHIFTS_PAGE",   # browser visit timings
}
HEURISTIC_RULES = {
    "PAGE_CO2_HIGH",                                   # an estimate from bytes with a published model
    "READABILITY_DIFFICULT",                           # a readability formula: a proxy for how hard the text is
    "JS_SHELL_SUSPECTED",                              # little text in the HTML: suspected, not observed
    "QUESTION_HEADING_NO_ANSWER", "FAQ_SCHEMA_NOT_VISIBLE", "ENTITY_NAME_MISMATCH",   # text matching (GEO / AEO)
}
RULE_BASED_RULES = {"ASSET_NOT_COMPRESSED"}            # a header, on a checker that otherwise measures sizes

WHY = {
    MEASURED: "A quantity measured in this check, compared with a stated threshold.",
    RULE_BASED: "A deterministic check of what the page or file contains.",
    HEURISTIC: "An estimate or a similarity judgement: a signal to review, not a proof.",
}


def basis(rule: str) -> str:
    from qc6.domain.rule_checkers import RULE_CHECKER
    if rule in HEURISTIC_RULES:
        return HEURISTIC
    if rule in MEASURED_RULES:
        return MEASURED
    if rule in RULE_BASED_RULES:
        return RULE_BASED
    chk = RULE_CHECKER.get(rule, "")
    if chk in MEASURED_CHECKERS:
        return MEASURED
    if chk in HEURISTIC_CHECKERS:
        return HEURISTIC
    return RULE_BASED


def all_bases() -> Dict[str, str]:
    from qc6.domain.rules import RULES
    return {r: basis(r) for r in RULES}
