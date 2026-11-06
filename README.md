# SMART on FHIR + CDS Hooks

[![CI](https://github.com/Amanverma1011/smart-cds-hooks/actions/workflows/ci.yml/badge.svg)](https://github.com/Amanverma1011/smart-cds-hooks/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![FHIR](https://img.shields.io/badge/FHIR-R4-orange)
![CDS Hooks](https://img.shields.io/badge/CDS%20Hooks-2.0-purple)
![License](https://img.shields.io/badge/license-MIT-green)

**Clinical decision support that plugs into an EHR, built on the two standards Epic, Oracle Health and other
EHR vendors use for third-party apps: [CDS Hooks](https://cds-hooks.hl7.org/) and
[SMART App Launch](https://hl7.org/fhir/smart-app-launch/).**

- **CDS Hooks service.** When a clinician opens a chart (`patient-view`) or signs an order (`order-sign`),
  the EHR calls this service. The service returns cards such as "Allergy: amoxicillin ordered for patient
  allergic to penicillin", with one-click suggestions like removing the order.
- **SMART on FHIR app.** It launches from inside the EHR with OAuth 2.0 + PKCE, reads the patient's record
  over FHIR, and shows a summary with the same decision support cards.

> Demo rules on synthetic data. Not a medical device and not medical advice.

```
                  ┌───────────────────────── EHR ─────────────────────────┐
 clinician opens  │  patient-view / order-sign hook      SMART launch      │
 chart / signs ──▶│        │                                  │            │
 an order         └────────┼──────────────────────────────────┼────────────┘
                           │ POST /cds-services/{id}          │ /app/launch?iss&launch
                           │ (+ signed JWT, prefetch)         ▼
                  ┌────────▼──────────────────┐     OAuth 2.0 + PKCE ──▶ authorization server
                  │  smart-cds-hooks          │◀── access token
                  │  • 4 CDS services         │
                  │  • prefetch / FHIR fetch  │──── FHIR R4 reads ────▶ FHIR server
                  │  • SMART patient app      │
                  └────────┬──────────────────┘
                           └──▶ cards (info / warning / critical) + suggestions
```

---

## CDS services

| Service | Hook | What it checks | Card |
|---|---|---|---|
| `cha2ds2-vasc` | `patient-view` | Atrial fibrillation patients: calculates **CHA₂DS₂-VASc** (age, sex, heart failure, hypertension, diabetes, stroke/TIA, vascular disease). | **Warning** if anticoagulation is recommended (≥2 men / ≥3 women) and none is prescribed. **Info** if already on warfarin/apixaban/etc., or for lower scores. Source: [2023 ACC/AHA/ACCP/HRS AF guideline](https://www.ahajournals.org/doi/10.1161/CIR.0000000000001193) |
| `care-gaps` | `patient-view` | Diabetes: HbA1c older than 6 months, or ≥ 9%. Hypertension: latest BP ≥ 140/90, or no BP in 12 months. | **Warning** with a one-click **"Order HbA1c"** suggestion (draft `ServiceRequest`). Sources: ADA Standards of Care, ACC/AHA BP guideline |
| `drug-allergy-check` | `order-sign` | Each drafted `MedicationRequest` against active, non-refuted allergies: same drug (RxNorm), same class (penicillins, cephalosporins, NSAIDs), penicillin → cephalosporin cross-reactivity. | **Critical** for a same-class match, **warning** for cross-reactivity. Includes a **"Remove order"** suggestion (`delete` action) and override reasons |
| `renal-dosing-check` | `order-sign` | Metformin and NSAID orders against the latest eGFR (from the last 90 days). | Metformin: **critical** below 30 (contraindicated), **warning** at 30–44. NSAID: **warning** below 30. **Info** if there is no recent eGFR. Sources: FDA metformin labeling, KDIGO |

How the rules handle real-world data:
- Codes win over text. If a condition is coded in SNOMED CT or ICD-10, only the codes are used, so
  "pulmonary hypertension" (I27) never counts as hypertension. Free-text matching is used only for uncoded records.
- History counts where the score says it should. A resolved stroke still scores for CHA₂DS₂-VASc. Refuted
  and entered-in-error records never count.
- Medication orders often carry product-level RxNorm codes, so drugs are matched by ingredient code or by
  name.

## CDS Hooks features

- Discovery (`GET /cds-services`) with **prefetch templates** for every service.
- **Prefetch with fallback.** Data the EHR prefetched is used as-is. Missing keys are fetched from
  `fhirServer` with the EHR's `fhirAuthorization` token (following paging links). If there is nothing to fetch
  from, the service returns **412**.
- **JWT authentication** (CDS Hooks security model). The EHR signs a JWT, and the service verifies:
  - the signature against the issuer's **JWKS** (ES384/RS384), with keys cached and refreshed on rotation;
  - that `iss` is on an allowlist;
  - `aud` = the exact service URL;
  - `exp`/`iat`;
  - **`jti` replay protection**.
- **Feedback endpoint** (`POST /cds-services/{id}/feedback`, CDS Hooks 2.0) records accepted and overridden cards.
- **CORS**, so browser-based clients such as the CDS Hooks sandbox can call it.
- **Safety**:
  - Prefetch tokens are validated as FHIR ids before they go into a URL, which blocks query injection.
  - The `fhirServer` allowlist prevents requests to arbitrary hosts (SSRF).
  - Paging links are only followed on the same server.
  - Logs contain the service id, hook instance and card count, never patient data.

## SMART app features

- **EHR launch** (`iss` + `launch`) and **standalone launch** (`iss` only).
- Discovery via `.well-known/smart-configuration`. The app refuses servers that don't support **PKCE S256**.
- **Authorization code flow with PKCE**, plus `state` checking (constant-time compare, single use).
- Public client by default. Optional client secret for confidential clients.
- Tokens are stored **server-side only**. The browser gets a random `HttpOnly`, `SameSite=Lax` session cookie.
- Least-privilege scopes: `patient/{Patient,Condition,Observation,MedicationRequest,AllergyIntolerance}.read`.
- The dashboard shows conditions, medications, allergies, latest vitals and labs, and runs every `patient-view`
  CDS service on the data it already fetched.
- All FHIR data is **HTML-escaped**, with `Content-Security-Policy`, `no-store` and `nosniff` headers.

---

## Quick start

Requires **Python 3.11+**.

```bash
git clone https://github.com/Amanverma1011/smart-cds-hooks.git
cd smart-cds-hooks
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
smartcds                           # http://localhost:8000  (API docs at /docs)
```

### 1. Call a CDS service with the example requests

```bash
curl http://localhost:8000/cds-services

curl -X POST http://localhost:8000/cds-services/drug-allergy-check \
  -H "Content-Type: application/json" -d @examples/order-sign-drug-allergy.json
```

```json
{
  "cards": [{
    "summary": "Allergy: Amoxicillin 875 MG Oral Tablet ordered for patient allergic to Penicillin G",
    "indicator": "critical",
    "detail": "Ordered: **Amoxicillin 875 MG Oral Tablet**\n\nRecorded allergy: **Penicillin G** (both are penicillins)\n\nReaction: Hives\n\nCriticality: high",
    "source": { "label": "Drug-allergy checker (demo rules)" },
    "suggestions": [{
      "label": "Remove Amoxicillin 875 MG Oral Tablet order",
      "isRecommended": true,
      "actions": [{ "type": "delete", "resourceId": ["MedicationRequest/draft-amox-1"], "description": "..." }]
    }],
    "selectionBehavior": "at-most-one",
    "overrideReasons": [{ "code": "benefit-outweighs-risk", "display": "Benefit outweighs risk", "system": "..." }]
  }]
}
```

The other examples are `patient-view-cha2ds2-vasc.json`, `patient-view-care-gaps.json` and
`order-sign-renal.json` (in [examples/](examples/)).

### 2. Run against a real FHIR server (no prefetch)

Leave out `prefetch` and pass `fhirServer`. The service fetches what it needs. This works against the public
[SMART Health IT](https://smarthealthit.org/) sandbox with synthetic patients:

```bash
curl -X POST http://localhost:8000/cds-services/cha2ds2-vasc -H "Content-Type: application/json" -d '{
  "hook": "patient-view", "hookInstance": "demo-1",
  "fhirServer": "https://r4.smarthealthit.org",
  "context": { "userId": "Practitioner/demo", "patientId": "7e684d3d-37d3-4b96-962d-6a592b051c48" }
}'
# → CHA2DS2-VASc 4: on anticoagulation (Warfarin Sodium 5 MG Oral Tablet)
```

### 3. Launch the SMART app from a simulated EHR

1. Start the server (`smartcds`).
2. Open the [SMART App Launcher](https://launch.smarthealthit.org/) and choose **Provider EHR Launch** with FHIR **R4**.
3. Set **App Launch URL** to `http://localhost:8000/app/launch` and press **Launch**.
4. Pick a patient. The app completes OAuth + PKCE and shows the patient summary with CDS cards.

### 4. Plug into the CDS Hooks sandbox

In the [CDS Hooks sandbox](https://sandbox.cds-hooks.org/), add a CDS service with the discovery URL
`http://localhost:8000/cds-services`. Opening a patient fires `patient-view`, and prescribing a medication
fires `order-sign`.

### Docker

```bash
docker build -t smart-cds-hooks .
docker run -p 8000:8000 -e PUBLIC_BASE_URL=http://localhost:8000 smart-cds-hooks
```

---

## Configuration

Copy [.env.example](.env.example) to `.env`. Nothing is required for local use.

| Variable | Default | Purpose |
|---|---|---|
| `PUBLIC_BASE_URL` | `http://localhost:8000` | Public URL. Sets the redirect URI (`/app/callback`) and the expected JWT `aud` |
| `SMART_CLIENT_ID` | `smart-cds-demo` | OAuth client id registered with the EHR |
| `SMART_CLIENT_SECRET` | (empty) | Only for confidential clients |
| `SMART_SCOPES` | read-only patient scopes | Requested scopes |
| `ALLOWED_FHIR_SERVERS` | (empty = any) | Comma-separated FHIR base URLs the app may call. **Set in production** |
| `CDS_REQUIRE_JWT` | `false` | Require a signed JWT on every CDS call |
| `CDS_TRUSTED_ISSUERS` | (empty) | JSON `{"issuer": "jwks-url"}` |
| `CORS_ORIGINS` | `*` | Allowed browser origins for CDS calls |
| `HTTP_TIMEOUT_SECONDS` | `15` | Outbound HTTP timeout |
| `SESSION_TTL_SECONDS` | `3600` | SMART session lifetime |

## Project structure

```
smartcds/
├── app.py              FastAPI app: routers, CORS, shared HTTP client
├── routes_cds.py       CDS Hooks: discovery, invoke, feedback, JWT check
├── routes_app.py       SMART app: launch, callback, dashboard, logout
├── engine.py           Prefetch template rendering and FHIR fallback
├── services/           The four CDS services (pure functions: data in, cards out)
├── terminology.py      Value sets (SNOMED/ICD-10), drug classes (RxNorm), LOINC codes
├── clinical.py         FHIR helpers: statuses, dates, observations, value set matching
├── cards.py            CDS Hooks card, suggestion and link builders
├── security.py         JWT verification with JWKS caching and jti replay protection
├── smart.py            SMART discovery, PKCE, token exchange, server-side sessions
├── fhir.py             Async FHIR reader with safe paging
└── views.py            Escaped server-rendered HTML
examples/               Ready-to-send CDS Hooks requests
tests/                  123 tests
```

## Testing

```bash
pytest          # 123 tests
ruff check .
```

The tests use a single mock transport that plays the FHIR server, the OAuth server and the EHR's JWKS
endpoint, so the full flows run offline:
- every clinical rule and threshold, including CHA₂DS₂-VASc scoring;
- the CDS API: prefetch vs FHIR fallback, 412, allowlist, injection, feedback, CORS;
- JWTs: valid RS384/ES384, plus wrong audience, untrusted issuer, expired, missing `jti`, unknown key,
  HMAC downgrade and replay;
- the full SMART launch: PKCE challenge/verifier match, state forgery, single-use state, XSS escaping, and the
  token never reaching the HTML.

The service was also run against the public SMART Health IT FHIR server. That run caught a paging-link bug
(HAPI's `?_getpages=` links), which now has a regression test.

## Limitations and roadmap

- [ ] Load value sets from VSAC and drug classes from RxClass instead of the built-in demo lists
- [ ] Redis-backed sessions and JWT replay cache for multi-instance deployments
- [ ] `order-select` and `encounter-start` hooks, and `systemActions`
- [ ] SMART v2 scopes (`.rs`), refresh tokens, and `id_token` / `fhirUser` validation
- [ ] Persist feedback to a database and report override rates per rule

## Standards

- [CDS Hooks 2.0](https://cds-hooks.hl7.org/2.0/)
- [SMART App Launch 2.x](https://hl7.org/fhir/smart-app-launch/)
- [HL7 FHIR R4](https://hl7.org/fhir/R4/)
- [RFC 7636 (PKCE)](https://datatracker.ietf.org/doc/html/rfc7636) and [RFC 7519 (JWT)](https://datatracker.ietf.org/doc/html/rfc7519)

## License

[MIT](LICENSE) © 2026 Aman Verma ([@Amanverma1011](https://github.com/Amanverma1011))
