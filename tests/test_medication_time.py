"""Synthetic regression fixtures for issue #12; no patient data."""

import pytest

from src.drift_engine import CONFLICT, EXPLAINED, INSUFFICIENT, compare_facts
from src.extractor import extract_facts
from src.scoring import decision_counts, integrity_score, review_status


TIMELINE = (
    "On admission: metformin 500 mg daily. "
    "At discharge: metformin increased to 1000 mg daily."
)
DISCHARGE = "Discharge medication: metformin 1000 mg daily."
CASES = [
    pytest.param(TIMELINE, DISCHARGE, EXPLAINED, 100, (0, 0, 1),
                 "admission | discharge", "discharge", id="documented-change"),
    pytest.param("Discharge medication: metformin 500 mg daily.", DISCHARGE,
                 CONFLICT, 82, (1, 0, 0), "discharge", "discharge",
                 id="same-time-discrepancy"),
    pytest.param(TIMELINE, "Metformin 500 mg daily.", INSUFFICIENT, 100,
                 (0, 1, 0), "admission | discharge", "unknown (timing not established)",
                 id="timing-omitted"),
]


def compare(source, transformed):
    return compare_facts(extract_facts(source), extract_facts(transformed))


@pytest.mark.parametrize("source,transformed,decision,score,counts,source_time,target_time", CASES)
def test_issue_12_acceptance(source, transformed, decision, score, counts, source_time, target_time):
    findings = compare(source, transformed)
    assert len(findings) == 1
    finding = findings[0]
    assert finding.decision == decision
    assert finding.medication == "metformin"
    assert finding.source_time == source_time
    assert finding.transformed_time == target_time
    assert all(span in source for span in finding.source_evidence.splitlines())
    assert finding.transformed_evidence == transformed
    assert finding.rationale
    assert integrity_score(findings) == score
    assert decision_counts(findings) == dict(zip(
        ("confirmed_discrepancies", "unresolved_reviews", "explained_by_context"), counts
    ))
    assert (review_status(score, findings) == "Human review required") == (decision != EXPLAINED)


def test_wrong_discharge_dose_cannot_match_admission_value():
    findings = compare(TIMELINE, "Discharge medication: metformin 500 mg daily.")
    assert len(findings) == 1
    assert findings[0].decision == CONFLICT
    assert findings[0].source_value == "1000mg"
    assert findings[0].source_time == "discharge"
    assert "increased to 1000 mg" in findings[0].source_evidence


def test_competing_same_time_doses_are_not_cleared_by_matching_one():
    source = "Discharge: metformin 500 mg daily. Discharge: metformin 1000 mg daily."
    findings = compare(source, DISCHARGE)
    assert len(findings) == 1
    assert findings[0].decision == INSUFFICIENT
    assert findings[0].source_value == "500mg | 1000mg"
    assert not findings[0].is_confirmed


def test_all_transformed_mentions_checked_not_just_first():
    findings = compare(DISCHARGE, DISCHARGE + " Discharge: metformin 500 mg daily.")
    assert len(findings) == 1
    assert findings[0].decision == CONFLICT
    assert findings[0].transformed_value == "500mg"


def test_different_medications_cannot_supply_matching_dose():
    source = "Discharge: metformin 500 mg daily, aspirin 1000 mg daily."
    target = "Discharge: metformin 1000 mg daily, aspirin 500 mg daily."
    findings = compare(source, target)
    assert {(f.medication, f.source_value, f.transformed_value, f.decision)
            for f in findings} == {
        ("metformin", "500mg", "1000mg", CONFLICT),
        ("aspirin", "1000mg", "500mg", CONFLICT),
    }


def test_multiline_sections_and_semicolon_sections():
    source = "Admission medications:\nMetformin: 500 mg daily; Discharge medications:\nMetformin: 1000 mg daily."
    findings = compare(source, DISCHARGE)
    assert len(findings) == 1 and findings[0].decision == EXPLAINED
    assert "Admission medications:" in findings[0].source_evidence
    assert "Discharge medications:" in findings[0].source_evidence
    assert findings[0].source_time == "admission | discharge"


def test_unrelated_section_does_not_inherit_discharge_time():
    target = "Discharge medications:\nOther history:\nMetformin 500 mg daily."
    findings = compare(TIMELINE, target)
    assert len(findings) == 1 and findings[0].decision == INSUFFICIENT
    assert findings[0].transformed_time.startswith("unknown")


def test_two_doses_without_timing_are_not_inferred_to_be_a_change():
    findings = compare("Metformin 500 mg daily. Metformin 1000 mg daily.",
                       "Metformin 1000 mg daily.")
    assert len(findings) == 1 and findings[0].decision == INSUFFICIENT


def test_explicit_but_unaligned_care_time_requires_review():
    findings = compare("On admission: metformin 500 mg daily.", DISCHARGE)
    assert len(findings) == 1 and findings[0].decision == INSUFFICIENT


def test_unchanged_explicit_single_dose_remains_clean():
    assert not compare(DISCHARGE, "At discharge: metformin 1000mg once a day.")


def test_unknown_timing_review_does_not_hide_unrelated_drift():
    findings = compare(TIMELINE + " Blood pressure is 122/78.",
                       "Metformin 500 mg daily. Blood pressure is 180/100.")
    counts = decision_counts(findings)
    assert counts == {"confirmed_discrepancies": 1, "unresolved_reviews": 1, "explained_by_context": 0}
    assert integrity_score(findings) == 82


def test_explicit_from_to_change_does_not_assign_prior_dose_to_discharge():
    source = "At discharge: metformin increased from 500 mg to 1000 mg daily."
    findings = compare(source, DISCHARGE)
    assert len(findings) == 1 and findings[0].decision == EXPLAINED
    assert findings[0].source_time == "before discharge | discharge"
    conflict = compare(source, "Discharge: metformin 500 mg daily.")
    assert len(conflict) == 1 and conflict[0].decision == CONFLICT
    assert conflict[0].source_value == "1000mg"


def test_unlabelled_amount_is_not_compared_as_named_medication():
    source = "Discharge medication: metformin 500 mg daily."
    findings = compare(source, "Discharge medication: 1000 mg daily.")
    dose = [f for f in findings if f.medication == "metformin"]
    assert len(dose) == 1 and dose[0].decision == INSUFFICIENT
    assert not any(f.drift_type == "Dosage drift" for f in findings)


def test_colonless_section_headers():
    source = "Admission medications\nMetformin 500 mg daily.\nDischarge medications\nMetformin 1000 mg daily."
    findings = compare(source, DISCHARGE)
    assert len(findings) == 1 and findings[0].decision == EXPLAINED


def test_ambiguous_time_cues_not_treated_as_missing_but_unique_legacy():
    source = "On admission and at discharge: metformin 500 mg daily."
    target = "On admission and at discharge: metformin 1000 mg daily."
    # Both care times in a single unresolved clause cannot align uniquely.
    # The rule must not silently compare them using the untimed legacy path.
    findings = compare(source, target)
    assert len(findings) == 1
    assert findings[0].decision == INSUFFICIENT
