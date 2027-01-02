"""Measured / Rule-based / Heuristic per rule (qc6.rule_basis): a label, one per rule, never a change to a rule."""
import pytest

from qc6 import rule_basis as RB
from qc6.domain.rule_checkers import CHECKERS, RULE_CHECKER
from qc6.domain.rules import RULES


def test_every_rule_has_exactly_one_basis():
    got = RB.all_bases()
    assert set(got) == set(RULES) and set(got.values()) <= set(RB.BASES)
    assert all(b in got.values() for b in RB.BASES)                      # each label is used


def test_named_exceptions_and_checkers_are_real():
    for name in RB.MEASURED_RULES | RB.HEURISTIC_RULES | RB.RULE_BASED_RULES:
        assert name in RULES, name
    assert not (RB.MEASURED_RULES & RB.HEURISTIC_RULES) and not (RB.RULE_BASED_RULES & (RB.MEASURED_RULES | RB.HEURISTIC_RULES))
    for chk in RB.MEASURED_CHECKERS | RB.HEURISTIC_CHECKERS:
        assert chk in CHECKERS, chk
    assert not (RB.MEASURED_CHECKERS & RB.HEURISTIC_CHECKERS)


@pytest.mark.parametrize("rule,want", [
    ("TITLE_MISSING", RB.RULE_BASED), ("PAGE_NOT_FOUND", RB.RULE_BASED), ("ASSET_NOT_COMPRESSED", RB.RULE_BASED),
    ("SLOW_SERVER", RB.MEASURED), ("LAB_PERFORMANCE", RB.MEASURED), ("PAGE_WEIGHT_HEAVY", RB.MEASURED),
    ("LAYOUT_SHIFT", RB.MEASURED), ("IMG_DISTORTED", RB.MEASURED),
    ("SEMANTIC_SIMILAR", RB.HEURISTIC), ("SPELLING", RB.HEURISTIC), ("PAGE_CO2_HIGH", RB.HEURISTIC),
    ("JS_SHELL_SUSPECTED", RB.HEURISTIC), ("IMG_CONTEXT_MISMATCH", RB.HEURISTIC), ("READABILITY_DIFFICULT", RB.HEURISTIC),
])
def test_basis_of_known_rules(rule, want):
    assert RB.basis(rule) == want


def test_a_rule_of_a_heuristic_checker_is_never_measured():
    for r, chk in RULE_CHECKER.items():
        if chk in RB.HEURISTIC_CHECKERS and r not in RB.MEASURED_RULES:
            assert RB.basis(r) == RB.HEURISTIC, r
