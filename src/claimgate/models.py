"""Claim data model. The extractor (LLM or offline) must produce `Extraction`;
routing only ever reads these validated fields."""
from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, Field, field_validator


class Role(str, Enum):
    INSURED_DRIVER = "Insured Driver"
    CLAIMANT = "Claimant"
    THIRD_PARTY = "Third Party"
    WITNESS = "Witness"


class Route(str, Enum):
    FAST_TRACK = "FAST_TRACK"
    MANUAL_REVIEW = "MANUAL_REVIEW"
    INVESTIGATION = "INVESTIGATION"
    SPECIALIST = "SPECIALIST"


class Policy(BaseModel):
    number: str | None = Field(None, description="Policy number exactly as printed")
    holder: str | None = Field(None, description="Full name of the insured / policyholder")
    carrier: str | None = Field(None, description="Insurance company")
    effectiveFrom: str | None = Field(None, description="Policy start date")
    effectiveTo: str | None = Field(None, description="Policy end date")


class Incident(BaseModel):
    lossType: str | None = Field(None, description="Auto, Property, Liability, ...")
    date: str | None = Field(None, description="Date of loss")
    time: str | None = Field(None, description="Time of loss")
    location: str | None = Field(None, description="Where it happened")
    description: str | None = Field(None, description="Narrative of what happened, as written")
    authority: str | None = Field(None, description="Police / fire department contacted")
    reportNumber: str | None = Field(None, description="Police or fire report number")


class Party(BaseModel):
    name: str
    role: Role
    contact: str | None = None
    injuries: str | None = Field(None, description="Injury description, or null if none")

    @field_validator("role", mode="before")
    @classmethod
    def _role(cls, v):
        if isinstance(v, str):
            low = v.strip().lower()
            for r in Role:
                if r.value.lower() == low or r.name.lower() == low.replace(" ", "_"):
                    return r
            if "witness" in low: return Role.WITNESS
            if "third" in low or "other driver" in low: return Role.THIRD_PARTY
            if "insured" in low or "driver" in low: return Role.INSURED_DRIVER
            return Role.CLAIMANT
        return v


class Asset(BaseModel):
    kind: str = Field(description="Vehicle, Property, Equipment, ...")
    identifier: str | None = Field(None, description="VIN, plate or serial number")
    make: str | None = None
    model: str | None = None
    year: str | None = None
    damage: str | None = Field(None, description="What is damaged")
    estimatedDamage: float | None = Field(None, description="Amount in dollars, if stated")


class Extraction(BaseModel):
    policy: Policy = Field(default_factory=Policy)
    incident: Incident = Field(default_factory=Incident)
    parties: list[Party] = Field(default_factory=list)
    assets: list[Asset] = Field(default_factory=list)
    initialEstimate: float | None = Field(None, description="Total estimate of loss in dollars, if stated")
    missingFields: list[str] = Field(default_factory=list, description="Mandatory fields not found in the document")

    @field_validator("initialEstimate", mode="before")
    @classmethod
    def _money(cls, v):
        return parse_money(v)


def parse_money(v):
    if v is None or isinstance(v, (int, float)):
        return v
    import re
    s = str(v).replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)\s*([kKmM])?", s)
    if not m:
        return None
    n = float(m.group(1))
    if m.group(2):
        n *= 1000 if m.group(2).lower() == "k" else 1_000_000
    return n


class RuleCheck(BaseModel):
    rule: str
    matched: bool
    detail: str


class Decision(BaseModel):
    route: Route
    reason: str
    ruleTrace: list[RuleCheck]
    missingFields: list[str]
    estimate: float | None
    flags: list[str] = Field(default_factory=list)


class ClaimResult(BaseModel):
    extraction: Extraction
    decision: Decision
    extractor: dict
    document: dict
    timings: dict
