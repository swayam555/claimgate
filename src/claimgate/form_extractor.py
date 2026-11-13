"""Offline extractor for labelled FNOL forms ("POLICY NUMBER: ...", sections in caps).

It handles the common ACORD-style layouts without any model: several "KEY: value"
pairs on one line, section headings, multi-line narratives, injured/witness lists.
Free-form letters need the LLM extractor.
"""
from __future__ import annotations

import re

from .models import Asset, Extraction, Incident, Party, Policy, Role, parse_money

_PAIR = re.compile(r"([A-Z][A-Z0-9 .,'/()&-]{1,48}?)\s*:\s*(.*?)(?=\s{2,}[A-Z][A-Z0-9 .,'/()&-]{1,48}?\s*:|$)")  # keys like "CITY, STATE, ZIP"
_HEADING = re.compile(r"^[A-Z][A-Z0-9 /&()'-]{2,60}$")
_NULLISH = {"", "none", "n/a", "na", "nil", "-", "unknown", "not applicable", "same as insured"}
_NARRATIVE_KEYS = {"DESCRIPTION OF LOSS", "DESCRIPTION OF ACCIDENT", "DESCRIPTION OF INCIDENT", "DESCRIPTION OF OCCURRENCE", "NARRATIVE", "LOSS DESCRIPTION"}
_MULTILINE_KEYS = _NARRATIVE_KEYS | {"DESCRIBE DAMAGE", "DAMAGE DESCRIPTION", "DESCRIPTION OF DAMAGE", "REMARKS"}
_NUMBERED = re.compile(r"^(INJURED PARTY|INJURED PERSON|INJURED|WITNESS|CLAIMANT) ?\d+$")
_INJURY_WORDS = re.compile(r"\b(injur\w*|pain|hospital\w*|ambulance|fractur\w*|bleed\w*|concussion|whiplash|laceration|bruis\w*|hurt|wound\w*)\b", re.I)
_NEGATION = re.compile(r"\b(no one|nobody|without|not|no injur\w*|unhurt|uninjured|denied)\b", re.I)


def _key(k: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[.,'()]", "", k.upper())).strip()


def _val(v: str | None) -> str | None:
    if v is None:
        return None
    v = re.sub(r"\s+", " ", v).strip()
    return None if v.lower().rstrip(".") in _NULLISH else v


def _blocks(text: str):
    """Yield (section, key, value) triples; narratives are joined across lines."""
    section = "HEADER"
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        raw = lines[i].rstrip()
        line = raw.strip()
        i += 1
        if not line:
            continue
        pairs = _PAIR.findall(line) if ":" in line else []
        if not pairs:
            if _HEADING.match(line):
                section = _key(line)
            continue
        for k, v in pairs:
            k = _key(k)
            if k in _MULTILINE_KEYS and not v.strip():
                para = []
                while i < len(lines) and lines[i].strip() and not (_HEADING.match(lines[i].strip()) and len(lines[i].strip()) < 40 and ":" not in lines[i]):
                    para.append(lines[i].strip())
                    i += 1
                v = " ".join(para)
            yield section, k, v


def _first(d: dict, *keys: str) -> str | None:
    for k in keys:
        if d.get(k):
            return d[k]
    return None


def extract_form(text: str) -> Extraction:
    flat: dict[str, str | None] = {}
    sections: dict[str, list[dict]] = {}
    title = text.strip().splitlines()[0].upper() if text.strip() else ""
    for section, k, v in _blocks(text):
        v = _val(v)
        if k not in flat or (flat[k] is None and v):
            flat[k] = v
        rows = sections.setdefault(section, [])
        if _NUMBERED.match(k):  # "INJURED PARTY 1: Jane Doe (Insured Driver)"
            m = re.match(r"(.*?)\s*\(([^)]*)\)\s*$", v or "")
            rows.append({"NAME": _val(m.group(1)) if m else v, "ROLE": m.group(2) if m else None})
            continue
        # NAME starts a new row in list-like sections (injured, witnesses)
        if not rows or (k == "NAME" and "NAME" in rows[-1]):
            rows.append({})
        rows[-1][k] = v

    pol = Policy(number=_first(flat, "POLICY NUMBER", "POLICY NO", "POLICY #", "POLICY"),
                 holder=_first(flat, "NAME OF INSURED", "INSURED NAME", "POLICYHOLDER", "INSURED"),
                 carrier=_first(flat, "CARRIER", "INSURER", "INSURANCE COMPANY", "COMPANY"))
    period = _first(flat, "POLICY PERIOD", "POLICY TERM")
    if period and re.search(r"\bto\b|–|-{1,2}>", period, re.I):
        a, b = re.split(r"\s+(?:to|TO|–|-->|->)\s+", period, maxsplit=1) if re.search(r"\s(?:to|TO|–|-->|->)\s", period) else (period, None)
        pol.effectiveFrom, pol.effectiveTo = _val(a), _val(b)
    pol.effectiveFrom = pol.effectiveFrom or _first(flat, "EFFECTIVE DATE", "POLICY START")
    pol.effectiveTo = pol.effectiveTo or _first(flat, "EXPIRATION DATE", "POLICY END")

    loss_type = _first(flat, "LINE OF BUSINESS", "LOSS TYPE", "TYPE OF LOSS", "CLAIM TYPE")
    if not loss_type:
        loss_type = "Auto" if re.search(r"AUTO|VEHICLE", title) or any("VEHICLE" in s for s in sections) else "Property" if re.search(r"PROPERTY|HOME|DWELLING", title) else None
    location = _first(flat, "LOCATION OF LOSS", "LOSS LOCATION", "LOCATION", "PLACE OF LOSS")
    if not location and (flat.get("STREET") or flat.get("CITY STATE ZIP")):
        location = ", ".join(x for x in (flat.get("STREET"), flat.get("CITY STATE ZIP")) if x)
    inc = Incident(lossType=loss_type, date=_first(flat, "DATE OF LOSS", "LOSS DATE", "INCIDENT DATE", "DATE OF INCIDENT", "DATE OF ACCIDENT"),
                   time=_first(flat, "TIME OF LOSS", "TIME OF INCIDENT", "TIME"), location=location,
                   description=_first(flat, *_NARRATIVE_KEYS),
                   authority=_first(flat, "POLICE OR FIRE DEPARTMENT CONTACTED", "AUTHORITY CONTACTED", "POLICE DEPARTMENT", "REPORTED TO"),
                   reportNumber=_first(flat, "REPORT NUMBER", "POLICE REPORT NUMBER", "REPORT NO"))

    assets: list[Asset] = []
    parties: list[Party] = []
    is_auto = (loss_type or "").lower().startswith("auto")
    if pol.holder:
        parties.append(Party(name=pol.holder, role=Role.INSURED_DRIVER if is_auto else Role.CLAIMANT, contact=_first(flat, "PHONE", "PRIMARY PHONE", "EMAIL")))
    for sec, rows in sections.items():
        for r in rows:
            if "VEHICLE" in sec and "OTHER" not in sec:
                ident = _first(r, "VIN", "V I N", "PLATE NUMBER", "PLATE", "LICENSE PLATE")
                damage = _first(r, "DAMAGE", "DESCRIBE DAMAGE", "DAMAGE DESCRIPTION", "DESCRIPTION OF DAMAGE")
                if any(r.get(k) for k in ("VIN", "PLATE NUMBER", "MAKE", "MODEL")) or damage:
                    assets.append(Asset(kind="Insured vehicle", identifier=ident.split(",")[0].strip() if ident else None, make=r.get("MAKE"), model=r.get("MODEL"), year=r.get("YEAR"),
                                        damage=damage, estimatedDamage=parse_money(r.get("ESTIMATED DAMAGE")) or _money_in(damage)))
            elif "OTHER" in sec:
                if r.get("DESCRIPTION") or r.get("DAMAGE") or r.get("VEHICLE"):
                    desc = r.get("DESCRIPTION") or r.get("VEHICLE") or ""
                    plate = re.search(r"plate\s+([A-Z0-9 -]{3,14})", desc, re.I)
                    ident = _first(r, "VIN", "PLATE NUMBER") or (plate.group(1).strip() if plate else None)
                    assets.append(Asset(kind="Third-party vehicle/property", identifier=ident.split(",")[0].strip() if ident else None, model=desc or None,
                                        damage=r.get("DAMAGE"), estimatedDamage=parse_money(r.get("ESTIMATED DAMAGE"))))
                if r.get("OWNER"):
                    parties.append(Party(name=r["OWNER"], role=Role.THIRD_PARTY))
            elif sec in ("PROPERTY", "INSURED PROPERTY", "DWELLING"):
                if r.get("DESCRIPTION") or r.get("DAMAGE"):
                    assets.append(Asset(kind="Property", identifier=location, model=r.get("DESCRIPTION"), damage=r.get("DAMAGE"),
                                        estimatedDamage=parse_money(r.get("ESTIMATED DAMAGE"))))
            elif "INJUR" in sec:
                name, injury = r.get("NAME"), _val(r.get("INJURY") or r.get("INJURIES") or r.get("NATURE OF INJURY") or r.get("INJURY DESCRIPTION"))
                if not name:
                    continue
                hit = next((p for p in parties if p.name.lower() == name.lower()), None)
                if hit is None and r.get("ROLE") and re.search(r"other|third", r["ROLE"], re.I):
                    hit = next((p for p in parties if p.role == Role.THIRD_PARTY and name.lower().startswith(p.name.lower()[:6])), None)
                if hit:
                    hit.injuries = injury
                else:
                    parties.append(Party(name=name, role=r.get("ROLE") or Role.CLAIMANT, injuries=injury))
            elif "WITNESS" in sec and r.get("NAME"):
                parties.append(Party(name=r["NAME"], role=Role.WITNESS, contact=r.get("PHONE")))

    # injuries mentioned only in the narrative (no injured section on the form)
    if not any("INJUR" in s for s in sections) and inc.description:
        hits = [s.strip() for s in re.split(r"(?<=[.!?])\s+", inc.description) if _INJURY_WORDS.search(s) and not _NEGATION.search(s)]
        if hits and parties:
            parties[0].injuries = "Mentioned in narrative: " + " ".join(hits)[:300]

    est = parse_money(_first(flat, "TOTAL ESTIMATE OF LOSS", "TOTAL ESTIMATE", "TOTAL ESTIMATED DAMAGES", "TOTAL ESTIMATED DAMAGE", "TOTAL DAMAGES", "ESTIMATE OF LOSS", "INITIAL ESTIMATE", "TOTAL LOSS ESTIMATE"))
    return Extraction(policy=pol, incident=inc, parties=parties, assets=assets, initialEstimate=est)


def _money_in(text: str | None) -> float | None:
    m = re.search(r"(?:estimate[d]?|repair cost|cost)[^$\d]{0,30}\$\s?([\d,]+(?:\.\d+)?)", text or "", re.I)
    return parse_money(m.group(1)) if m else None
