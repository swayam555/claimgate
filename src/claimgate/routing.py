"""Deterministic routing. The model only extracts; it never decides.

Rules run in priority order and the first match wins:
  1. mandatory data missing         -> MANUAL_REVIEW
  2. fraud indicators in narrative  -> INVESTIGATION
  3. anyone injured                 -> SPECIALIST
  4. estimate under the limit       -> FAST_TRACK
  5. everything else                -> MANUAL_REVIEW
Every rule is evaluated and recorded in the trace, so an adjuster can see why
the others did not fire.
"""
from __future__ import annotations

import os
import re

from .models import Decision, Extraction, Route, RuleCheck

FRAUD_TERMS = ["fraud", "fraudulent", "staged", "suspicious", "inconsistent", "deliberate", "deliberately",
               "unclear", "fabricated", "exaggerated", "intentionally", "arson", "contradict", "contradicts", "contradictory"]
_FRAUD_RX = re.compile(r"\b(" + "|".join(FRAUD_TERMS) + r")\b", re.I)
NO_INJURY = {"", "none", "no", "n/a", "na", "nil", "no injuries", "no injury", "none reported", "not injured", "unhurt", "-", "null"}

MANDATORY = {
    "policy.number": "Policy number",
    "policy.holder": "Policyholder name",
    "incident.date": "Date of loss",
    "incident.location": "Location of loss",
    "incident.description": "Description of loss",
}


def fast_track_limit() -> float:
    return float(os.getenv("CLAIMGATE_FAST_TRACK_LIMIT", "25000"))


def missing_fields(x: Extraction) -> list[str]:
    """Union of what the extractor reported missing and what is actually empty."""
    out: list[str] = []
    for path, label in MANDATORY.items():
        obj, key = path.split(".")
        val = getattr(getattr(x, obj), key)
        if val is None or not str(val).strip():
            out.append(label)
    if (x.incident.lossType or "").lower().startswith("auto") and not any(a.identifier for a in x.assets):
        out.append("Vehicle VIN or plate")
    for m in x.missingFields:
        m = str(m).strip()
        if m and not any(_same(m, o) for o in out):
            out.append(m)
    return out


def _same(a: str, b: str) -> bool:
    na, nb = re.sub(r"[^a-z]", "", a.lower()), re.sub(r"[^a-z]", "", b.lower())
    return na == nb or na in nb or nb in na


def estimate(x: Extraction) -> float | None:
    if x.initialEstimate is not None:
        return x.initialEstimate
    vals = [a.estimatedDamage for a in x.assets if a.estimatedDamage]
    return sum(vals) if vals else None


def fraud_terms(x: Extraction) -> list[str]:
    return sorted({m.group(1).lower() for m in _FRAUD_RX.finditer(x.incident.description or "")})


def injured(x: Extraction) -> list[str]:
    return [f"{p.name} ({p.role.value}): {p.injuries}" for p in x.parties
            if p.injuries and p.injuries.strip().lower().rstrip(".") not in NO_INJURY]


def decide(x: Extraction) -> Decision:
    limit = fast_track_limit()
    missing = missing_fields(x)
    terms = fraud_terms(x)
    hurt = injured(x)
    est = estimate(x)
    checks = [
        RuleCheck(rule="Mandatory fields present", matched=bool(missing),
                  detail=("Missing: " + ", ".join(missing)) if missing else "All mandatory fields found"),
        RuleCheck(rule="Fraud indicators", matched=bool(terms),
                  detail=("Narrative contains: " + ", ".join(f"“{t}”" for t in terms)) if terms else "No indicator terms in the description"),
        RuleCheck(rule="Injuries reported", matched=bool(hurt),
                  detail="; ".join(hurt) if hurt else "No party has an injury recorded"),
        RuleCheck(rule=f"Estimate under ${limit:,.0f}", matched=est is not None and est < limit,
                  detail=f"Estimate ${est:,.2f}" if est is not None else "No estimate stated"),
    ]
    if missing:
        route, reason = Route.MANUAL_REVIEW, f"Manual review: mandatory information is missing ({', '.join(missing)})."
    elif terms:
        route, reason = Route.INVESTIGATION, f"Investigation: the loss description contains fraud indicators ({', '.join(terms)})."
    elif hurt:
        route, reason = Route.SPECIALIST, f"Specialist queue: {len(hurt)} injured part{'y' if len(hurt) == 1 else 'ies'} reported."
    elif est is not None and est < limit:
        route, reason = Route.FAST_TRACK, f"Fast track: complete claim, no injuries or fraud indicators, estimate ${est:,.2f} is under ${limit:,.0f}."
    elif est is None:
        route, reason = Route.MANUAL_REVIEW, "Manual review: no damage estimate, so the claim can't be fast-tracked."
    else:
        route, reason = Route.MANUAL_REVIEW, f"Manual review: estimate ${est:,.2f} is at or above the ${limit:,.0f} fast-track limit."
    first = next((i for i, c in enumerate(checks) if c.matched and i < 3), None)
    if route == Route.FAST_TRACK:
        first = 3
    for i, c in enumerate(checks):
        if first is not None and i > first:
            c.detail += " (not needed: an earlier rule decided)"
    flags = []
    if terms: flags.append("fraud-terms")
    if hurt: flags.append("injury")
    if est is not None and est >= limit: flags.append("high-value")
    if missing: flags.append("incomplete")
    return Decision(route=route, reason=reason, ruleTrace=checks, missingFields=missing, estimate=est, flags=flags)
