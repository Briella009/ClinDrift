import re
from dataclasses import dataclass, asdict
from typing import List, Dict


@dataclass
class ClinicalFact:
    category: str
    value: str
    evidence: str
    medication: str = ""
    timepoint: str = "unknown"
    time_evidence: str = ""

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)


NUMBER_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12",
}
NUM_TOKEN = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"

DOSAGE_RE = re.compile(r"\b\d+(?:\.\d+)?\s?(?:mg|mcg|g|ml|units?)\b", re.I)
BP_RE = re.compile(r"\b(?:[89]\d|1\d\d|2[0-4]\d)\s*/\s*(?:[4-9]\d|1\d\d)\b")
DURATION_RE = re.compile(rf"\b({NUM_TOKEN})\s+(hours?|days?|weeks?|months?|years?)\b", re.I)
FREQUENCY_RE = re.compile(
    r"\b(?:once|twice|three times|four times)\s+(?:a|per)\s+day\b|"
    r"\b(?:once|twice|three times|four times)\s+daily\b|"
    r"\bonce\s+a\s+week\b|"
    r"\beach\s+(?:night|morning|evening)\b|"
    r"\b(?:daily|weekly|nightly|morning|evening)\b",
    re.I,
)
LATERALITY_RE = re.compile(r"\b(?:left|right|bilateral)\b", re.I)

MEDICATION_HINTS = {
    "metformin", "penicillin", "amoxicillin", "aspirin", "ibuprofen",
    "paracetamol", "acetaminophen", "lisinopril", "amlodipine", "warfarin",
    "insulin", "atorvastatin", "omeprazole",
}

MEDICATION_RE = re.compile(
    r"\b(?:" + "|".join(sorted(MEDICATION_HINTS)) + r")\b", re.I
)
# Closed vocabulary: only explicit admission/discharge markers establish time.
TIME_RE = re.compile(
    r"\b(?:(?:on|at)\s+admission|(?:on|at)\s+discharge|"
    r"admission\s+medications?|discharge\s+medications?)\b", re.I
)
SECTION_RE = re.compile(
    r"^(?:(?:on|at)\s+)?(admission|discharge)(?:\s+medications?)?\s*(?::|$)", re.I
)
OTHER_SECTION_RE = re.compile(r"^[A-Za-z][A-Za-z /_-]{0,50}:")


def _dose_clauses(sentence: str):
    # A conjunction can introduce another care time, but two cues preceding
    # a single dose ("on admission and at discharge") are ambiguous together.
    separator = re.compile(
        r",\s*(?=(?:on|at)\s+(?:admission|discharge)\b)|"
        r"\s+(?:and|but|then)\s+(?=(?:on|at)\s+(?:admission|discharge)\b)",
        re.I,
    )
    for segment in re.split(r";\s*", sentence):
        start = 0
        for split in separator.finditer(segment):
            if DOSAGE_RE.search(segment[start:split.start()]):
                yield segment[start:split.start()]
                start = split.end()
        yield segment[start:]


def _medication_doses(clause: str, section: str, section_evidence: str):
    """Associate each dose with its preceding named medication and explicit time."""
    cues = list(TIME_RE.finditer(clause))
    points = {"admission" if "admission" in cue.group().lower() else "discharge"
              for cue in cues}
    if len(points) == 1:
        timepoint, time_evidence = points.pop(), cues[0].group()
    elif len(points) > 1:
        timepoint, time_evidence = "unknown", clause
    else:
        timepoint, time_evidence = section, section_evidence

    medications = list(MEDICATION_RE.finditer(clause)) if "allerg" not in clause.lower() else []
    doses = list(DOSAGE_RE.finditer(clause))
    prior_dose = None
    if (timepoint != "unknown" and len(medications) == 1 and len(doses) == 2
            and medications[0].end() <= doses[0].start()
            and re.search(r"\b(?:increased|decreased|reduced|changed)\s+from\s*$",
                          clause[medications[0].end():doses[0].start()], re.I)
            and re.fullmatch(r"\s+to\s+", clause[doses[0].end():doses[1].start()], re.I)):
        prior_dose = doses[0]
    previous_dose_end = 0
    current_med = ""
    for dose in doses:
        preceding = [m for m in medications if previous_dose_end <= m.start() < dose.start()]
        if len(preceding) == 1:
            current_med = preceding[0].group().lower()
        elif len(preceding) > 1:
            current_med = ""
        # Competing values associated with one drug remain separate mentions.
        yield ClinicalFact(
            "dosage", dose.group().lower().replace(" ", ""), clause,
            medication=current_med,
            timepoint=f"before {timepoint}" if dose is prior_dose else timepoint,
            time_evidence=time_evidence,
        )
        previous_dose_end = dose.end()


ALLERGY_PATTERNS = [
    re.compile(r"\ballergic to\s+([a-zA-Z0-9\- ]+)", re.I),
    re.compile(r"\b([a-zA-Z0-9\-]+)\s+allergy\b", re.I),
]

NEGATION_PATTERNS = [
    re.compile(r"\bno known (?:drug )?allerg(?:y|ies)\b", re.I),
    re.compile(r"\bdenies\s+([^.,;]+)", re.I),
    re.compile(r"\bno history of\s+([^.,;]+)", re.I),
    re.compile(r"\bnot taking\s+([^.,;]+)", re.I),
]


def _sentences(text: str) -> List[str]:
    chunks = re.split(r"(?<=[.!?])\s+|\n+", text.strip())
    return [c.strip() for c in chunks if c.strip()]


def _canonical_duration(match: re.Match) -> str:
    number = match.group(1).lower()
    unit = match.group(2).lower()
    number = NUMBER_WORDS.get(number, number)
    if number == "1" and unit.endswith("s"):
        unit = unit[:-1]
    elif number != "1" and not unit.endswith("s"):
        unit += "s"
    return f"{number} {unit}"


def _canonical_frequency(raw: str) -> str:
    value = re.sub(r"\s+", " ", raw.strip().lower())
    mapping = {
        "once a day": "once a day",
        "once per day": "once a day",
        "daily": "once a day",
        "once daily": "once a day",
        "twice a day": "twice a day",
        "twice per day": "twice a day",
        "twice daily": "twice a day",
        "three times a day": "three times a day",
        "three times per day": "three times a day",
        "three times daily": "three times a day",
        "four times a day": "four times a day",
        "four times per day": "four times a day",
        "four times daily": "four times a day",
        "weekly": "weekly",
        "once a week": "weekly",
        "nightly": "nightly",
        "each night": "nightly",
        "morning": "morning",
        "each morning": "morning",
        "evening": "evening",
        "each evening": "evening",
    }
    return mapping.get(value, value)


def extract_facts(text: str) -> List[ClinicalFact]:
    facts: List[ClinicalFact] = []

    section, section_evidence = "unknown", ""
    for sentence in _sentences(text):
        lower = sentence.lower()

        allergy_context = "allerg" in lower
        for med in sorted(MEDICATION_HINTS):
            if re.search(rf"\b{re.escape(med)}\b", lower):
                # Do not treat a drug named only as an allergen as an active medication.
                if allergy_context:
                    continue
                facts.append(ClinicalFact("medication", med, sentence))

        for pattern in ALLERGY_PATTERNS:
            match = pattern.search(sentence)
            if match:
                value = match.group(1).strip(" .,:;")
                facts.append(ClinicalFact("allergy", value.lower(), sentence))

        for pattern in NEGATION_PATTERNS:
            match = pattern.search(sentence)
            if match:
                value = match.group(0).strip()
                facts.append(ClinicalFact("negation", value.lower(), sentence))

        for clause in _dose_clauses(sentence):
            clause = clause.strip()
            heading = SECTION_RE.match(clause)
            if heading:
                section, section_evidence = heading.group(1).lower(), heading.group(0)
            elif OTHER_SECTION_RE.match(clause) and not MEDICATION_RE.match(clause):
                section, section_evidence = "unknown", ""
            facts.extend(_medication_doses(clause, section, section_evidence))

        for match in BP_RE.finditer(sentence):
            facts.append(ClinicalFact("measurement", match.group(0).replace(" ", ""), sentence))

        for match in DURATION_RE.finditer(sentence):
            facts.append(ClinicalFact("duration", _canonical_duration(match), sentence))

        for match in FREQUENCY_RE.finditer(sentence):
            facts.append(ClinicalFact("frequency", _canonical_frequency(match.group(0)), sentence))

        for match in LATERALITY_RE.finditer(sentence):
            facts.append(ClinicalFact("laterality", match.group(0).lower(), sentence))

    # Deduplicate identical facts (including medication/time context) in order.
    seen = set()
    deduped = []
    for fact in facts:
        key = (fact.category, fact.value, fact.evidence, fact.medication, fact.timepoint, fact.time_evidence)
        if key not in seen:
            seen.add(key)
            deduped.append(fact)
    return deduped
