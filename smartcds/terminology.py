"""Demo value sets and drug classes.

These are small, hand-picked code lists so the rules are easy to read and test. A production
system would load curated value sets (for example from NLM VSAC) and drug classes from RxClass.
"""

from __future__ import annotations

from .clinical import DrugClass, ValueSet

# ----------------------------------------------------------------------------- conditions

ATRIAL_FIBRILLATION = ValueSet(
    "Atrial fibrillation", frozenset({"49436004", "282825002", "426749004"}), ("I48",), ("atrial fibrillation",)
)
HEART_FAILURE = ValueSet(
    "Congestive heart failure", frozenset({"42343007", "84114007", "88805009"}),
    ("I50", "I11.0", "I13.0", "I13.2"), ("heart failure",),
)
HYPERTENSION = ValueSet(
    "Hypertension", frozenset({"38341003", "59621000", "1201005"}),
    ("I10", "I11", "I12", "I13", "I15", "I16"), ("hypertension",), text_excludes=("pulmonary",),
)
DIABETES = ValueSet(
    "Diabetes mellitus", frozenset({"44054006", "46635009", "73211009"}), ("E10", "E11", "E13"), ("diabetes",)
)
STROKE_TIA_THROMBOEMBOLISM = ValueSet(
    "Stroke, TIA or thromboembolism", frozenset({"230690007", "266257000", "432504007", "422504002"}),
    ("I63", "I64", "G45", "I74", "Z86.73"), ("stroke", "transient ischemic", "cerebral infarction"),
)
VASCULAR_DISEASE = ValueSet(
    "Vascular disease (MI, PAD, aortic plaque)", frozenset({"22298006", "399211009", "399957001"}),
    ("I21", "I22", "I25.2", "I70", "I73.9"), ("myocardial infarction", "peripheral arterial disease"),
)

# ----------------------------------------------------------------------------- drugs

PENICILLINS = DrugClass(
    "penicillin",
    frozenset({"723", "733", "7980", "7984", "8339", "7773", "3356", "7233", "19711"}),
    r"\b(penicillin|amoxicillin|ampicillin|piperacillin|oxacillin|dicloxacillin|nafcillin|augmentin)",
)
CEPHALOSPORINS = DrugClass(
    "cephalosporin", frozenset({"2231", "2180", "2193"}), r"\b(cephalosporin|ceph\w*|cef\w*)"
)
NSAIDS = DrugClass(
    "NSAID", frozenset({"5640", "7258", "3355"}), r"\b(nsaid|ibuprofen|naproxen|diclofenac|ketorolac|indomethacin)"
)
METFORMIN = DrugClass("metformin", frozenset({"6809"}), r"\bmetformin")
ANTICOAGULANTS = DrugClass(
    "oral anticoagulant", frozenset({"11289", "1364430", "1114195", "1599538"}),
    r"\b(warfarin|apixaban|rivaroxaban|dabigatran|edoxaban)",
)

# ----------------------------------------------------------------------------- lab codes (LOINC)

HBA1C = frozenset({"4548-4", "17856-6"})
BP_PANEL = "85354-9"
SYSTOLIC = "8480-6"
DIASTOLIC = "8462-4"
EGFR = frozenset({"33914-3", "48642-3", "48643-1", "62238-1", "98979-8", "69405-9"})
