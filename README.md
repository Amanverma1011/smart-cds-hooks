# SMART on FHIR + CDS Hooks

[![CI](https://github.com/Amanverma1011/smart-cds-hooks/actions/workflows/ci.yml/badge.svg)](https://github.com/Amanverma1011/smart-cds-hooks/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![FHIR](https://img.shields.io/badge/FHIR-R4-orange)
![CDS Hooks](https://img.shields.io/badge/CDS%20Hooks-2.0-purple)
![License](https://img.shields.io/badge/license-MIT-green)

**Clinical decision support that plugs into an EHR, built on the two standards Epic, Oracle Health and other
EHR vendors use for third-party apps: [CDS Hooks](https://cds-hooks.hl7.org/) and
[SMART App Launch](https://hl7.org/fhir/smart-app-launch/).**

**Live demo → https://smart-cds-hooks.onrender.com/** (API docs at `/docs`). Made-up patients only. The first visit can
take a minute, because the free server sleeps when nobody uses it. To see the app with a test patient, open the
[SMART launcher](https://launch.smarthealthit.org/?launch_url=https%3A%2F%2Fsmart-cds-hooks.onrender.com%2Fapp%2Flaunch&fhir_version=r4)
and press **Launch**.

- **CDS Hooks service.** When a clinician opens a chart (`patient-view`) or signs an order (`order-sign`),
  the EHR calls this service. The service returns cards such as "Allergy: amoxicillin ordered for patient
  allergic to penicillin", with one-click suggestions like removing the order.
- **SMART on FHIR app.** It launches from inside the EHR with OAuth 2.0 + PKCE, reads the patient's record
  over FHIR, and shows a summary with the same decision support cards.

> Not a medical device and not medical advice. The rules have not been reviewed by clinicians, and must be before any
> use with real patients. See [Clinical limits](docs/ARCHITECTURE.md#clinical-limits).

**No silent failures.** An empty answer means "checked, nothing found". If the allergy list cannot be loaded, is
incomplete or belongs to another patient, the clinician gets a *check not completed* card.

Design, failure handling and security: **[Architecture](docs/ARCHITECTURE.md)**.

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
| `drug-allergy-check` | `order-sign` | Each drafted `MedicationRequest` against active, non-refuted allergies: same drug (RxNorm), same ingredient by name, same class (10 classes, from penicillins to NSAIDs), and cross-reactivity (penicillins with cephalosporins; aspirin, NSAIDs and COX-2 inhibitors). | **Critical** for a same-class match, **warning** for cross-reactivity. Includes a **"Remove order"** suggestion (`delete` action) and override reasons |
| `renal-dosing-check` | `order-sign` | Metformin and NSAID orders against the latest eGFR (from the last 90 days). | Metformin: **critical** below 30 (contraindicated), **warning** at 30–44. NSAID: **warning** below 30. **Info** if there is no recent eGFR. Sources: FDA metformin labeling, KDIGO |

How the rules handle real-world data:
- ICD-10 codes win over text, so "pulmonary hypertension" (I27) never counts as hypertension. The name decides for
  uncoded records and for SNOMED CT codes that are not on the short built-in lists.
- History counts where the score says it should. A resolved stroke still scores for CHA₂DS₂-VASc. Refuted
  and entered-in-error records never count.
- Medication orders often carry product-level RxNorm codes, so drugs are matched by ingredient code or by
  name.

## CDS Hooks features

- Discovery (`GET /cds-services`) with **prefetch templates** for every service.
- **Prefetch with fallback.** Data the EHR prefetched is used as-is. Missing or incomplete keys are fetched from
  `fhirServer` with the EHR's `fhirAuthorization` token (following paging links). If there is nothing to fetch
  from, the service returns **412**.
- **JWT authentication** (CDS Hooks security model). The EHR signs a JWT, and the service verifies:
  - the signature against the issuer's **JWKS** (ES384/RS384), with keys cached and refreshed on rotation;
  - that `iss` is on an allowlist;
  - `aud` = the exact service URL;
  - `exp`/`iat`;
  - **`jti` replay protection**.
- **Feedback endpoint** (`POST /cds-services/{id}/feedback`, CDS Hooks 2.0) stores accepted and overridden cards. `smartcds report` shows the share per service.
- **CORS**, so browser-based clients such as the CDS Hooks sandbox can call it.
- **Safety**:
  - Prefetch tokens are validated as FHIR ids before they go into a URL, which blocks query injection.
  - The `fhirServer` allowlist prevents requests to arbitrary hosts (SSRF).
  - Paging links are only followed on the same server.
  - Logs contain the route, service id and outcome, never patient data.

## SMART app features

- **EHR launch** (`iss` + `launch`) and **standalone launch** (`iss` only).
- Discovery via `.well-known/smart-configuration`. The app refuses servers that don't support **PKCE S256**.
- **Authorization code flow with PKCE**, plus `state` checking (constant-time compare, single use).
- Public client by default. Optional client secret for confidential clients.
- Tokens are stored **server-side only** and encrypted. Each launch gets its own view and `HttpOnly` cookie, so two
  patients in two tabs stay apart.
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

### With Redis and PostgreSQL

```bash
docker compose up --build
```

### Production

The image runs with `ENVIRONMENT=production` and refuses to start until the settings are safe: https, an FHIR server
allow-list, signed calls, a session key, Redis and PostgreSQL. It lists what is missing.

```bash
docker build -t smart-cds-hooks .
docker run --env-file production.env smart-cds-hooks smartcds migrate
docker run --env-file production.env -p 8000:8000 smart-cds-hooks
```

---

## Configuration

Copy [.env.example](.env.example) to `.env`. It explains every setting. Nothing is required for local use.

| Command | |
|---|---|
| `smartcds` | Start the server |
| `smartcds migrate` | Create or update the tables |
| `smartcds new-key` | Print a key for `SESSION_KEYS` |
| `smartcds report` | How often each service is overridden |

`/livez` and `/readyz` are for the orchestrator. Prometheus metrics are on their own port (`METRICS_PORT`).

## Project structure

```
smartcds/
├── services/           The four CDS services (pure functions: data in, cards out)
├── clinical.py         FHIR helpers: statuses, dates, observations, complete search results
├── terminology.py      Value sets (SNOMED/ICD-10), drug classes (RxNorm), LOINC codes
├── cards.py            CDS Hooks card, suggestion and link builders
├── engine.py           Collects data, runs a service, reports what could not be done
├── fhir.py             Async FHIR reader that never returns part of a result as if it were all
├── security.py         JWT verification with JWKS caching and replay protection
├── smart.py            SMART discovery, PKCE, token exchange
├── storage.py          Redis or memory; encrypted sessions
├── feedback.py         Feedback table and report
├── migrations/         Database changes (Alembic)
├── observability.py    Metrics, JSON logs, request middleware
├── routes_cds.py       CDS Hooks endpoints
├── routes_app.py       SMART app endpoints
├── views.py            Escaped server-rendered HTML
├── config.py           Settings and the production safety check
└── app.py              Puts it together
```

## Testing

```bash
pytest
ruff check . && mypy
```

Set `TEST_REDIS_URL` and `TEST_DATABASE_URL` to run the storage tests on real Redis and PostgreSQL as well (the
database's tables are dropped).

A mock transport plays the FHIR server, the OAuth server and the EHR's JWKS endpoint, so everything runs offline.
`tests/test_safety.py` holds the cases where a check could wrongly look like "nothing found".

An earlier version was also run against the public SMART Health IT FHIR server. That run caught a paging-link bug
(HAPI's `?_getpages=` links), which now has a regression test.

## Limitations and roadmap

- [ ] Clinical review of all rules
- [ ] Load value sets from VSAC and drug classes from RxClass instead of the built-in lists
- [ ] `order-select` and `encounter-start` hooks, and `systemActions`
- [ ] SMART v2 scopes (`.rs`), refresh tokens, and `id_token` / `fhirUser` validation

## Standards

- [CDS Hooks 2.0](https://cds-hooks.hl7.org/2.0/)
- [SMART App Launch 2.x](https://hl7.org/fhir/smart-app-launch/)
- [HL7 FHIR R4](https://hl7.org/fhir/R4/)
- [RFC 7636 (PKCE)](https://datatracker.ietf.org/doc/html/rfc7636) and [RFC 7519 (JWT)](https://datatracker.ietf.org/doc/html/rfc7519)

## License

[MIT](LICENSE) © 2026 Aman Verma ([@Amanverma1011](https://github.com/Amanverma1011))
