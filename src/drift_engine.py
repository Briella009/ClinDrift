from dataclasses import dataclass, asdict
from typing import List, Dict
from rapidfuzz.fuzz import ratio

from .extractor import ClinicalFact


@dataclass
class DriftFinding:
    drift_type: str
    severity: str
    source_value: str
    transformed_value: str
    source_evidence: str
    transformed_evidence: str
    rationale: str
    decision: str = "Confirmed discrepancy"
    medication: str = ""
    source_time: str = ""
    transformed_time: str = ""

    @property
    def is_confirmed(self) -> bool:
        return self.decision not in {EXPLAINED, INSUFFICIENT}

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


EXPLAINED = "Explained by context"
CONFLICT = "Conflict supported by text"
INSUFFICIENT = "Insufficient evidence"

CRITICAL_CATEGORIES = {"allergy", "dosage", "measurement", "negation"}
HIGH_CATEGORIES = {"medication", "frequency", "laterality", "duration"}
DIRECT_COMPARE_CATEGORIES = {"dosage", "duration", "frequency", "laterality", "measurement"}


def _severity(category: str) -> str:
    if category in CRITICAL_CATEGORIES:
        return "Critical"
    if category in HIGH_CATEGORIES:
        return "High"
    return "Medium"


def _group(facts: List[ClinicalFact]):
    grouped = {}
    for fact in facts:
        grouped.setdefault(fact.category, []).append(fact)
    return grouped


def _best_similarity(value: str, candidates: List[ClinicalFact]) -> float:
    if not candidates:
        return 0.0
    return max(ratio(value.lower(), c.value.lower()) for c in candidates)


def _add(findings, drift_type, category, source_value, transformed_value,
         source_evidence, transformed_evidence, rationale, severity=None,
         decision="Confirmed discrepancy", medication="", source_time="", transformed_time=""):
    findings.append(
        DriftFinding(
            drift_type=drift_type,
            severity=severity or _severity(category),
            source_value=source_value,
            transformed_value=transformed_value,
            source_evidence=source_evidence,
            transformed_evidence=transformed_evidence,
            rationale=rationale,
            decision=decision,
            medication=medication,
            source_time=source_time,
            transformed_time=transformed_time,
        )
    )


def _dose_values(items):
    return " | ".join(dict.fromkeys(f.value for f in items))


def _dose_evidence(items):
    return "\n".join(dict.fromkeys(
        f"{f.time_evidence}\n{f.evidence}"
        if f.time_evidence and f.time_evidence.lower() not in f.evidence.lower()
        else f.evidence for f in items
    ))


def _dose_times(items):
    return " | ".join(dict.fromkeys(
        f.timepoint if f.timepoint != "unknown" else "unknown (timing not established)"
        for f in items
    ))


def _dose_decision(findings, source, transformed, decision, reason, medication=None):
    # Only a text-supported conflict receives the original dosage penalty.
    drift_type, severity = {
        CONFLICT: ("Dosage drift", "Critical"),
        EXPLAINED: ("Medication dose context", "None"),
        INSUFFICIENT: ("Medication dose timing review", "Unresolved"),
    }[decision]
    _add(findings, drift_type, "dosage", _dose_values(source), _dose_values(transformed),
         _dose_evidence(source), _dose_evidence(transformed), reason,
         severity=severity, decision=decision,
         medication=medication or transformed[0].medication,
         source_time=_dose_times(source), transformed_time=_dose_times(transformed))


def _compare_medication_doses(findings, source, transformed):
    """Compare claims within the same named drug and explicit care time.

    Return unlinked doses to the original generic comparator. A historical
    dose is not an omission simply because a discharge-only claim excludes it.
    """
    meds = sorted({f.medication for f in source + transformed if f.medication})
    unknown_source = [f for f in source if not f.medication]
    unknown_transformed = [f for f in transformed if not f.medication]
    handled_unlinked_source = set()
    handled_unlinked_transformed = set()
    for med in meds:
        sitems = [f for f in source if f.medication == med]
        titems = [f for f in transformed if f.medication == med]
        if not sitems or not titems:
            if not sitems and unknown_source:
                _dose_decision(findings, unknown_source, titems, INSUFFICIENT,
                               "Source dose mentions cannot be linked to this named medication; "
                               "medication identity and care time must be verified.", medication=med)
                handled_unlinked_source.update(id(f) for f in unknown_source)
                continue
            if not titems and unknown_transformed:
                _dose_decision(findings, sitems, unknown_transformed, INSUFFICIENT,
                               "Transformed dose mentions cannot be linked to this named medication; "
                               "medication identity and care time must be verified.", medication=med)
                handled_unlinked_transformed.update(id(f) for f in unknown_transformed)
                continue
            for sf in sitems:
                _add(findings, "Omission", "dosage", sf.value, "—", _dose_evidence([sf]), "—",
                     f"Source dose for {med} is not preserved.", medication=med,
                     source_time=_dose_times([sf]))
            for tf in titems:
                _add(findings, "Unsupported addition", "dosage", "—", tf.value, "—", _dose_evidence([tf]),
                     f"Transformed text introduces a dose for {med} not found in the source.",
                     medication=med, transformed_time=_dose_times([tf]))
            continue

        for tf in titems:
            # Same-tense legacy control: a unique untimed value on each side.
            if (all(f.timepoint == "unknown" and not f.time_evidence for f in sitems + titems)
                    and len({f.value for f in sitems}) == len({f.value for f in titems}) == 1):
                if sitems[0].value != tf.value:
                    _dose_decision(findings, sitems, [tf], CONFLICT,
                                   "Unique untimed doses for the same medication differ; "
                                   "the existing same-tense dose rule applies.")
                continue

            aligned = [sf for sf in sitems
                       if tf.timepoint != "unknown" and sf.timepoint == tf.timepoint]
            if not aligned:
                _dose_decision(findings, sitems, [tf], INSUFFICIENT,
                               "No source dose is explicitly aligned to this care time. "
                               "Missing or nonmatching timing prevents a confirmed discrepancy.")
                continue

            values = {sf.value for sf in aligned}
            if len(values) > 1:
                _dose_decision(findings, aligned, [tf], INSUFFICIENT,
                               "Multiple different source doses are recorded at the same care time; "
                               "matching one value does not resolve the competing evidence.")
            elif tf.value not in values:
                _dose_decision(findings, aligned, [tf], CONFLICT,
                               "The same medication has different doses at the same explicit care time.")
            elif any(sf.timepoint == "unknown" and sf.value != tf.value for sf in sitems):
                _dose_decision(findings, sitems, [tf], INSUFFICIENT,
                               "An additional different source dose has no established care time; "
                               "its relation to the matched dose is unresolved.")
            elif any(sf.timepoint not in {tf.timepoint, "unknown"}
                     and sf.value != tf.value for sf in sitems):
                _dose_decision(findings, sitems, [tf], EXPLAINED,
                               "The dose matches the source at the stated care time. A different dose "
                               "is explicitly recorded at another time and is not a contradiction.")

    return ([f for f in unknown_source if id(f) not in handled_unlinked_source],
            [f for f in unknown_transformed if id(f) not in handled_unlinked_transformed])


def compare_facts(source: List[ClinicalFact], transformed: List[ClinicalFact]) -> List[DriftFinding]:
    """Return automated findings plus non-penalized medication decisions.

    Use is_confirmed (rather than truthiness of the list) for discrepancy
    counts, and decision == INSUFFICIENT for unresolved dose review workload.
    """
    findings: List[DriftFinding] = []
    sgroup = _group(source)
    tgroup = _group(transformed)

    # Explicit allergy contradiction: a recorded allergy becomes "no known allergies".
    s_allergies = sgroup.get("allergy", [])
    t_allergies = tgroup.get("allergy", [])
    s_negations = sgroup.get("negation", [])
    t_negations = tgroup.get("negation", [])

    t_no_allergy = next((n for n in t_negations if "allerg" in n.value and "no known" in n.value), None)
    s_no_allergy = next((n for n in s_negations if "allerg" in n.value and "no known" in n.value), None)

    handled_source_allergies = set()
    handled_transformed_allergies = set()
    handled_source_negations = set()
    handled_transformed_negations = set()

    if s_allergies and t_no_allergy:
        for sf in s_allergies:
            _add(
                findings,
                "Allergy contradiction",
                "allergy",
                sf.value,
                t_no_allergy.value,
                sf.evidence,
                t_no_allergy.evidence,
                "A documented allergy was transformed into a statement indicating no known allergies.",
                severity="Critical",
            )
            handled_source_allergies.add(id(sf))
        handled_transformed_negations.add(id(t_no_allergy))

    if s_no_allergy and t_allergies:
        for tf in t_allergies:
            _add(
                findings,
                "Allergy contradiction",
                "allergy",
                s_no_allergy.value,
                tf.value,
                s_no_allergy.evidence,
                tf.evidence,
                "The source indicates no known allergies, but the transformed text introduces an allergy.",
                severity="Critical",
            )
            handled_transformed_allergies.add(id(tf))
        handled_source_negations.add(id(s_no_allergy))

    categories = sorted(set(sgroup) | set(tgroup))

    for category in categories:
        sitems = sgroup.get(category, [])
        titems = tgroup.get(category, [])

        if category == "allergy":
            sitems = [x for x in sitems if id(x) not in handled_source_allergies]
            titems = [x for x in titems if id(x) not in handled_transformed_allergies]
        elif category == "negation":
            sitems = [x for x in sitems if id(x) not in handled_source_negations]
            titems = [x for x in titems if id(x) not in handled_transformed_negations]

        if category == "dosage":
            sitems, titems = _compare_medication_doses(findings, sitems, titems)

        # Numeric/temporal/laterality fields are directly comparable when each side has one value.
        if category in DIRECT_COMPARE_CATEGORIES and len(sitems) == 1 and len(titems) == 1:
            sf, tf = sitems[0], titems[0]
            if sf.value.lower() != tf.value.lower():
                _add(
                    findings,
                    f"{category.title()} drift",
                    category,
                    sf.value,
                    tf.value,
                    sf.evidence,
                    tf.evidence,
                    f"The {category} value changed during transformation.",
                )
            continue

        # Source facts absent from transformed text: omission candidates.
        for sf in sitems:
            similarity = _best_similarity(sf.value, titems)
            if not titems or similarity < 55:
                _add(
                    findings,
                    "Omission",
                    category,
                    sf.value,
                    "—",
                    sf.evidence,
                    "—",
                    f"Source {category} fact is not preserved in the transformed text.",
                )

        # New facts in transformed text absent from source: unsupported additions.
        for tf in titems:
            similarity = _best_similarity(tf.value, sitems)
            if not sitems or similarity < 55:
                _add(
                    findings,
                    "Unsupported addition",
                    category,
                    "—",
                    tf.value,
                    "—",
                    tf.evidence,
                    f"Transformed text introduces a {category} fact not found in the source.",
                )

        # Same category but materially changed values: drift candidates.
        if sitems and titems:
            for sf in sitems:
                ranked = sorted(titems, key=lambda x: ratio(sf.value.lower(), x.value.lower()), reverse=True)
                tf = ranked[0]
                similarity = ratio(sf.value.lower(), tf.value.lower())
                if 55 <= similarity < 100 and sf.value.lower() != tf.value.lower():
                    _add(
                        findings,
                        f"{category.title()} drift",
                        category,
                        sf.value,
                        tf.value,
                        sf.evidence,
                        tf.evidence,
                        f"The {category} value changed during transformation.",
                    )

    # Remove duplicate findings.
    unique = []
    seen = set()
    for item in findings:
        key = (
            item.drift_type,
            item.source_value,
            item.transformed_value,
            item.source_evidence,
            item.transformed_evidence,
            item.decision,
            item.medication,
            item.source_time,
            item.transformed_time,
        )
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique
