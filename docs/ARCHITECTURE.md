# Architecture

## The one rule

**An empty answer means "checked, nothing found". Everything else must be visible.**

A clinician who sees no card assumes the order is fine. So a failed lookup, a missing page of results, another patient's record or an unreadable drug name produces a card that says *check not completed*. Most of the design follows from this.

## Overview

```mermaid
flowchart LR
    EHR -->|"CDS Hooks call + signed JWT"| API
    Browser -->|"SMART launch, OAuth + PKCE"| API
    subgraph API["smartcds, any number of copies"]
        R[routes] --> E[engine] --> S["rules: pure functions"]
        E --> F[FHIR reader]
    end
    F -->|"allow-listed servers only"| FHIR[(FHIR server)]
    API -->|"sessions, used tokens"| Redis[(Redis)]
    API -->|feedback| PG[(PostgreSQL)]
```

No patient record is stored. Patient data is in memory for the length of a request.

## Layers

| Layer | Modules | May use |
|---|---|---|
| Rules | `services/`, `clinical`, `terminology`, `cards` | nothing else |
| Orchestration | `engine` | rules, FHIR reader |
| Outside world | `fhir`, `smart`, `security`, `storage`, `feedback` | network, Redis, PostgreSQL |
| Web | `routes_cds`, `routes_app`, `views`, `app`, `observability` | all of the above |

Rules take data and return cards. They can be tested, and reviewed by a clinician, without a server. A test fails if a rule imports the network or storage.

## What happens to a CDS call

1. Size limit, request id.
2. JWT: signature, issuer, audience, expiry, and not used before (Redis `SET NX`, so two copies cannot both accept it).
3. Does the service have an opinion on this order? If not, the answer is empty and nothing is loaded.
4. Use the data the EHR sent. If it is missing, partial or broken, load it from the FHIR server.
5. Check that every record belongs to this patient.
6. Run the rule.

Steps 4 to 6 have one deadline (`CDS_DEADLINE_SECONDS`).

| If this fails | Then |
|---|---|
| FHIR server: any error, timeout, more than 10 pages | "Not completed" card |
| Record of a different patient, or in an unexpected shape | "Not completed" card |
| Prefetch missing and no FHIR server given | HTTP 412, as CDS Hooks requires |
| Redis | HTTP 503. A used token could not be recognised, so none is accepted. `/readyz` fails |
| PostgreSQL | Checks go on. Feedback gets 503 and the EHR can send it again |
| EHR's key server | Known keys are used for up to an hour |

An EHR may hide HTTP errors from the clinician. Agree with each EHR on what it shows for 401 and 503.

## SMART sessions

Every launch gets its own address (`/app/view/<id>`) and cookie. With one shared cookie, opening patient B in a second tab and reloading the first would show B where A was.

Access tokens stay on the server, encrypted (Fernet), under a hash of the cookie. A copy of Redis alone opens nothing. A session ends when the token does.

## Security

| Risk | Answer |
|---|---|
| Unsafe setting in production | The service does not start, and lists what is wrong |
| Requests to internal addresses | FHIR servers are allow-listed; dot segments, escapes and credentials in URLs are refused; redirects are not followed |
| Stolen or repeated token | Audience, expiry, one hour maximum, single use |
| Patient data in logs | Logs have routes, not addresses; error types, not messages. `httpx` logging is off, because it writes FHIR addresses |
| Login code in logs | The server's own access log is off |
| Script in patient data | Everything is escaped; the page allows no scripts |

Left to the platform in front: TLS, rate limiting, network rules, backups of PostgreSQL.

## Decisions

- **Redis and PostgreSQL, not one of them.** Sessions and used tokens expire by themselves and are read on every call. Feedback must last.
- **Redis with `noeviction`.** Evicting a used token would allow it to be used again. A full Redis refuses instead.
- **Comments in feedback are dropped.** Free text tends to contain patient data.
- **One search per kind of result.** With HbA1c and blood pressure in one search, a patient with many readings lost the HbA1c off the page and was reported as overdue.
- **Names as well as codes.** Allergies are usually coded by ingredient, orders by product. Comparing codes alone misses most matches.

## Clinical limits

Engineering tests do not make rules clinically right. **Before use with real patients, a pharmacist and a physician must review them, and local medical device rules may apply.**

- Drug classes and value sets are short, hand-picked lists. A brand name that contains neither the ingredient nor a listed name is not recognised: an allergy to "penicillin" does not match an unlisted penicillin brand. Load RxNorm, RxClass and VSAC to close this.
- Only medication orders in `MedicationRequest` are checked.
- CHA₂DS₂-VASc does not look at mechanical valves, mitral stenosis or bleeding risk.
- Searches marked newest-first rely on the server to honour `_sort`.
- Thresholds do not differ by age or pregnancy.

## Running it

- Migrate first (`smartcds migrate`), then start the new version. Migrations take a lock, so several copies may run them.
- Alert on: `smartcds_checks_total{result="not_completed"}` rising, `smartcds_auth_failures_total` rising, `/readyz` failing.
- `smartcds report` shows how often each service is overridden. A rule that is nearly always overridden trains people to ignore cards.
