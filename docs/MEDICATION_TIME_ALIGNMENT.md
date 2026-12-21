# Medication dose time alignment (issue #12)

ClinDrift checks preservation of the source text, not the clinical correctness
of any medication or amount. This is a deterministic, synthetic-data-only
extension; it does not add a model, telemetry, or clinical-text logging.

## Decision contract

| Decision | Rule | Confirmed discrepancy? | Review |
| --- | --- | --- | --- |
| Explained by context | A transformed amount agrees with the same drug and stated source care time; another source time has a different amount. | No | No new automated review requirement |
| Conflict supported by text | A comparable source amount differs at the same named care time (or the preserved single-value untimed legacy rule applies). | Yes | Required; existing Critical dosage penalty of 18 |
| Insufficient evidence | Timing or medication identity is absent or unaligned, or the source contains competing amounts at that time. | No | Required; no confirmed-discrepancy penalty |

An unresolved review can coexist with an integrity score of 100. This is
not a clearance. Clinical verification remains necessary in all cases.

## How it works

- The existing medication vocabulary is retained. Dosage facts record the
  preceding named drug, care time and explicit cue or section heading. The
  recognized care times are admission and discharge. Heading context is
  inherited within a section; another heading clears it.
- Compare each transformed named-drug dose against all source doses for the
  same drug, prioritizing the same explicit care time rather than matching
  an amount anywhere in the record. A different historical amount is not
  treated as a contradiction of a specifically timed discharge claim.
- Explicitly worded increased/decreased/reduced/changed **from ... to ...**
  pairs with a named care time distinguish the former amount from the
  amount at that time. The former amount is not assumed to be an admission
  dose. Differing amounts alone do not establish a change.
- A single unique dose on each side with no time markers retains the
  original same-tense behavior. Other unsupported timing is unresolved.
  Generic, unlinked dosage checks and non-dose rules remain available.
- The evidence view, JSON and PDF expose the decision, medication, source
  and transformed spans, known/unknown time, and rule reason.

`compare_facts` still returns a list of `DriftFinding` objects, but that list can
now include non-penalized decisions. Use `finding.is_confirmed` for confirmed
discrepancy counts, and `finding.decision == INSUFFICIENT` for unresolved
dose review workload; do not treat list truthiness as a confirmed discrepancy.
`decision_counts` exposes all three counts. The historical synthetic benchmark's
binary prediction is still a confirmed-discrepancy flag; unresolved review cases
are separately counted, never an assertion of clinical correctness.

## Reproduce

```sh
python -m pip install -r requirements.txt -r tests/requirements.txt
python -m pytest -v tests/test_medication_time.py
python -m pytest -q
python -m py_compile app.py src/*.py
```

The fixtures are synthetic, including the three exact issue #12 pairs.
The historical 140-case benchmark can be checked with `build_cases()` and
`evaluate()` without regenerating published result files.

## Limits

This is closed-vocabulary, rule-based extraction, not general temporal
reasoning or clinical validation. Dates, complex medication histories,
abbreviations, brand/generic equivalence, unit conversion, negated or
conditional orders, complex multi-drug syntax, and clinical appropriateness
remain outside the validated scope. The prior untimed single-value rule
does not establish an actual care time. Frequency and other extraction
categories are unchanged. The dose check is claim-centric: it does not
establish that a transformed record includes all clinically necessary
historical medication details.
