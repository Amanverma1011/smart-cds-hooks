# Changelog

## 0.2.0

**Changes for callers**
- A failed or incomplete data lookup now returns 200 with a "check not completed" card. It was 502, or an empty answer.
- `care-gaps` prefetch keys are now `conditions`, `hba1c` and `blood_pressure`.
- `order-sign` without `draftOrders` returns 400.
- Feedback needs `card`, `outcome` and `outcomeTimestamp`.
- `/metrics` moved to its own port. The SMART app lives at `/app/view/<id>`.
- Production mode needs Redis, PostgreSQL and the settings marked (P) in `.env.example`.

**Fixed**
- No warning for an allergic patient when the FHIR server answered 404, an error document or too many pages.
- Allergies missed between ingredient and product codes, for uncoded names, contained medications and more drug classes.
- "Low stroke risk" for a patient without a date of birth; paused anticoagulants counted as treatment.
- HbA1c in mmol/mol read as percent; HbA1c pushed off the page by blood pressures.
- Patient ids and login codes in logs.
- FHIR server allow-list could be left with `/../`.
- A second launch replaced the patient shown in the first tab.
- `.env` was documented but never read.
- The home page was wider than a small phone, and card details showed `**`.
