"""Value sets and drug classes.

These are small, hand-picked lists. They need review by a pharmacist and a physician before the
service is used for real patients. See "Clinical limits" in docs/ARCHITECTURE.md.

Created On 6 November 2026
"""

from __future__ import annotations

from .clinical import DrugClass, ValueSet

# ----------------------------------------------------------------------------- conditions

ATRIAL_FIBRILLATION = ValueSet(
    "Atrial fibrillation", frozenset({"49436004", "282825002", "426749004"}), ("I48",), ("atrial fibrillation",),
    text_excludes=("family history", "no history"),
)
HEART_FAILURE = ValueSet(
    "Congestive heart failure", frozenset({"42343007", "84114007", "88805009"}),
    ("I50", "I11.0", "I13.0", "I13.2"), ("heart failure",),
    text_excludes=("family history", "no history"),
)
HYPERTENSION = ValueSet(
    "Hypertension", frozenset({"38341003", "59621000", "1201005"}),
    ("I10", "I11", "I12", "I13", "I15", "I16"), ("hypertension",),
    text_excludes=("pulmonary", "portal", "ocular", "intracranial", "family history", "no history"),
)
DIABETES = ValueSet(
    "Diabetes mellitus", frozenset({"44054006", "46635009", "73211009"}), ("E10", "E11", "E13"), ("diabetes",),
    text_excludes=("insipidus", "family history", "no history", "prediabetes"),
)
STROKE_TIA_THROMBOEMBOLISM = ValueSet(
    "Stroke, TIA or thromboembolism", frozenset({"230690007", "266257000", "432504007", "422504002"}),
    ("I63", "I64", "G45", "I74", "Z86.73"), ("stroke", "transient ischemic", "cerebral infarction"),
    text_excludes=("family history", "no history", "heat stroke", "risk of"),
)
VASCULAR_DISEASE = ValueSet(
    "Vascular disease (MI, PAD, aortic plaque)", frozenset({"22298006", "399211009", "399957001"}),
    ("I21", "I22", "I25.2", "I70", "I73.9"), ("myocardial infarction", "peripheral arterial disease"),
    text_excludes=("family history", "no history"),
)

# ----------------------------------------------------------------------------- drugs

PENICILLINS = DrugClass(
    "penicillin",
    frozenset({"723", "733", "7980", "7984", "8339", "7773", "3356", "7233", "19711"}),
    r"\w*cillins?\b|amoxiclav|\baugmentin",
)
CEPHALOSPORINS = DrugClass(
    "cephalosporin", frozenset({"2231", "2180", "2193"}), r"\b(cephalosporin|ceph\w*|cef\w*)"
)
SULFONAMIDES = DrugClass(
    "sulfonamide antibiotic", frozenset({"10180"}),
    r"\bsul(f|ph)(as?\b|onamide|amethoxazole|adiazine|isoxazole)|\bco-?trimoxazole|\b(bactrim|septran?)\b",
)
FLUOROQUINOLONES = DrugClass("fluoroquinolone", frozenset({"2551", "82122"}), r"\w*floxacin|quinolones?\b")
MACROLIDES = DrugClass("macrolide", frozenset({"18631", "4053", "21212"}), r"\w*thromycin|\bmacrolides?\b")
TETRACYCLINES = DrugClass("tetracycline", frozenset({"3640"}), r"\w*cyclines?\b")
CARBAPENEMS = DrugClass("carbapenem", frozenset(), r"\w*penems?\b")
NSAIDS = DrugClass(
    "NSAID", frozenset({"5640", "7258", "3355", "41493"}),
    r"\bnsaids?\b|\b(ibuprofen|naproxen|ketorolac|indomet(h)?acin|ketoprofen|flurbiprofen|nimesulide|mefenamic|etodolac)"
    r"|\w*fenac\b|\b(piroxicam|meloxicam|lornoxicam|tenoxicam)",
)
COXIBS = DrugClass("COX-2 inhibitor", frozenset({"140587"}), r"\w*coxib\b")
ASPIRIN = DrugClass("aspirin product", frozenset({"1191"}), r"\b(aspirin|acetylsalicylic|ecosprin)")
METFORMIN = DrugClass("metformin", frozenset({"6809"}), r"\bmetformin")
ANTICOAGULANTS = DrugClass(
    "oral anticoagulant", frozenset({"11289", "1364430", "1114195", "1599538"}),
    r"\b(warfarin|apixaban|rivaroxaban|dabigatran|edoxaban)",
)

# ----------------------------------------------------------------------------- lab codes (loinc)

HBA1C = frozenset({"4548-4", "17856-6"})
BP_PANEL = "85354-9"
SYSTOLIC = "8480-6"
DIASTOLIC = "8462-4"
EGFR = frozenset({
    "33914-3", "48642-3", "48643-1", "50210-4", "62238-1", "69405-9", "77147-7", "88293-6", "88294-4",
    "94677-2", "98979-8", "98980-6",
})
