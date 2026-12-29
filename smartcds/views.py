"""Server-rendered HTML for the SMART app. Every value from FHIR is HTML-escaped.

Created On 6 November 2026
"""

from __future__ import annotations

from html import escape

from . import terminology as vs
from .cards import Card
from .clinical import (
    Resource,
    component_value,
    concept_text,
    has_code,
    is_active,
    is_active_medication,
    medication_concept,
    numeric_value,
    observation_time,
    unit,
)

STYLE = """
:root{--bg:#f6f7f9;--panel:#fff;--text:#1d2330;--muted:#5d6676;--line:#e2e5ea;--accent:#2457c5;
--info:#2457c5;--warning:#b26a00;--critical:#c0262d}
@media (prefers-color-scheme:dark){:root{--bg:#12151b;--panel:#1b2029;--text:#e6e9ef;--muted:#9aa3b2;
--line:#2c3340;--accent:#7ea6ff;--info:#7ea6ff;--warning:#f0b14a;--critical:#ff6b70}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;
background:var(--bg);color:var(--text)}main{max-width:1000px;margin:0 auto;padding:24px 16px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:16px;margin:0 0 12px}.muted{color:var(--muted)}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:16px;margin:16px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:16px}
.grid .panel{margin:0}ul{margin:0;padding-left:18px}table{width:100%;border-collapse:collapse}
td,th{text-align:left;padding:6px 4px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--muted);font-weight:500}.card{border-left:4px solid var(--info);padding:10px 12px;
margin:10px 0;background:var(--bg);border-radius:6px}.card.warning{border-color:var(--warning)}
.card.critical{border-color:var(--critical)}.badge{font-size:12px;text-transform:uppercase;
letter-spacing:.04em;font-weight:600}.info .badge{color:var(--info)}.warning .badge{color:var(--warning)}
.critical .badge{color:var(--critical)}.detail{white-space:pre-wrap;margin:6px 0 0}
a{color:var(--accent)}.date{white-space:nowrap}
code{overflow-wrap:anywhere;background:var(--bg);padding:1px 5px;border-radius:4px}
header{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
"""


def page(title: str, body: str) -> str:
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>{body}</main></body></html>"
    )


def error_page(message: str) -> str:
    return page("Error", f"<h1>Something went wrong</h1><p>{escape(message)}</p><p><a href='/'>Home</a></p>")


def home(base_url: str, docs: bool) -> str:
    docs_link = "<p><a href=\"/docs\">API docs</a></p>" if docs else ""
    discovery = f"{base_url}/cds-services"
    launch = f"{base_url}/app/launch"
    return page("SMART CDS Hooks", f"""
<h1>SMART on FHIR + CDS Hooks</h1>
<p class="muted">Clinical decision support service and SMART app launch demo. Synthetic data only.</p>
<div class="panel"><h2>CDS Hooks service</h2>
<p>Discovery endpoint: <a href="/cds-services"><code>{escape(discovery)}</code></a></p>
<p>Add it to an EHR or the CDS Hooks sandbox to receive cards on <code>patient-view</code> and
<code>order-sign</code>.</p></div>
<div class="panel"><h2>SMART app</h2>
<p>App launch URL: <code>{escape(launch)}</code></p>
<p>Use it from an EHR or a SMART launcher. The app shows the patient summary with live CDS cards.</p></div>
{docs_link}""")


def patient_name(patient: Resource | None) -> str:
    for name in (patient or {}).get("name") or []:
        if name.get("text"):
            return str(name["text"])
        parts = [*name.get("given", []), name.get("family", "")]
        if any(parts):
            return " ".join(str(p) for p in parts if p)
    return "Unknown patient"


def _mrn(patient: Resource) -> str:
    identifiers = patient.get("identifier") or []
    for ident in identifiers:
        if any(c.get("code") == "MR" for c in (ident.get("type") or {}).get("coding", [])):
            return str(ident.get("value", ""))
    return str(identifiers[0].get("value", "")) if identifiers else ""


def _date(resource: Resource) -> str:
    moment = observation_time(resource)
    return moment.date().isoformat() if moment else ""


def _observation_value(obs: Resource) -> str:
    if has_code(obs.get("code"), {vs.BP_PANEL}):
        systolic, diastolic = component_value(obs, vs.SYSTOLIC), component_value(obs, vs.DIASTOLIC)
        if systolic is not None and diastolic is not None:
            return f"{systolic:g}/{diastolic:g} mmHg"
    value = numeric_value(obs)
    if value is not None:
        return f"{value:g} {unit(obs)}".strip()
    if obs.get("valueString"):
        return str(obs["valueString"])
    if obs.get("valueCodeableConcept"):
        return concept_text(obs["valueCodeableConcept"])
    return ""


def _render_card(card: Card) -> str:
    indicator = card.get("indicator", "info")
    links = "".join(
        f"<a href='{escape(link['url'])}' target='_blank' rel='noopener noreferrer'>{escape(link['label'])}</a> "
        for link in card.get("links") or []
        if str(link.get("url", "")).startswith(("https://", "http://"))
    )
    detail = f"<p class='detail'>{escape(card['detail'].replace('**', ''))}</p>" if card.get("detail") else ""
    return (
        f"<div class='card {escape(indicator)}'><span class='badge'>{escape(indicator)}</span>"
        f"<div><strong>{escape(card['summary'])}</strong></div>{detail}"
        f"<div class='muted'>Source: {escape(card['source']['label'])} {links}</div></div>"
    )


def _list(items: list[str], empty: str) -> str:
    if not items:
        return f"<p class='muted'>{escape(empty)}</p>"
    return "<ul>" + "".join(f"<li>{escape(i)}</li>" for i in items) + "</ul>"


def dashboard(patient: Resource, conditions: list[Resource], medications: list[Resource],
              allergies: list[Resource], observations: list[Resource], cards: list[Card],
              fhir_server: str, view: str) -> str:
    name = patient_name(patient)
    mrn = _mrn(patient)
    facts = " · ".join(
        escape(str(p)) for p in (patient.get("gender"), patient.get("birthDate"), mrn and f"MRN {mrn}") if p
    )
    condition_items = [concept_text(c.get("code")) for c in conditions if is_active(c)]
    medication_items = [concept_text(medication_concept(m)) for m in medications if is_active_medication(m)]
    allergy_items = [
        concept_text(a.get("code")) + (f" ({a['criticality']} criticality)" if a.get("criticality") else "")
        for a in allergies if is_active(a)
    ]

    latest: dict[str, Resource] = {}
    for obs in sorted(observations, key=lambda o: _date(o), reverse=True):
        latest.setdefault(concept_text(obs.get("code")), obs)
    rows = "".join(
        f"<tr><td>{escape(label)}</td><td>{escape(_observation_value(obs))}</td>"
        f"<td class='date'>{escape(_date(obs))}</td></tr>"
        for label, obs in list(latest.items())[:15]
    ) or "<tr><td colspan='3' class='muted'>No observations</td></tr>"

    order = {"critical": 0, "warning": 1, "info": 2}
    card_html = "".join(_render_card(c) for c in sorted(cards, key=lambda c: order.get(c["indicator"], 3)))
    card_html = card_html or "<p class='muted'>No decision support alerts for this patient.</p>"

    body = f"""
<header><div><h1>{escape(name)}</h1><div class="muted">{facts}</div></div>
<div class="muted">FHIR: {escape(fhir_server)} 
<form method="post" action="/app/view/{escape(view)}/logout"><button>Sign out</button></form></div></header>
<div class="panel"><h2>Clinical decision support</h2>{card_html}</div>
<div class="grid">
<div class="panel"><h2>Active conditions</h2>{_list(condition_items, "None recorded")}</div>
<div class="panel"><h2>Active medications</h2>{_list(medication_items, "None recorded")}</div>
<div class="panel"><h2>Allergies</h2>{_list(allergy_items, "No allergies on record. Confirm with the patient.")}</div>
</div>
<div class="panel"><h2>Latest observations</h2>
<table><thead><tr><th>Observation</th><th>Value</th><th>Date</th></tr></thead><tbody>{rows}</tbody></table></div>
<p class="muted">Decision support is for demonstration with synthetic data and is not medical advice.</p>"""
    return page(f"{name} - SMART CDS", body)
