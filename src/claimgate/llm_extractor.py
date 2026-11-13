"""LLM extraction over any OpenAI-compatible chat API (NVIDIA NIM, Groq, OpenAI, vLLM…).

The model is asked for JSON matching `Extraction`'s schema. The reply is validated
with pydantic; if validation fails, the model gets one retry with the validation
errors. The model never chooses the route.
"""
from __future__ import annotations

import json
import os
import re
import time

import httpx
from pydantic import ValidationError

from .models import Extraction

PROVIDERS = {
    "nim": {"base_url": "https://integrate.api.nvidia.com/v1", "model": "meta/llama-3.3-70b-instruct", "key_env": "NVIDIA_API_KEY"},
    "groq": {"base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile", "key_env": "GROQ_API_KEY"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini", "key_env": "OPENAI_API_KEY"},
}

SYSTEM = """You read First Notice of Loss (FNOL) insurance documents and extract facts into JSON.
Rules:
- Copy values as written. Do not invent, infer or normalise data that is not in the document. Use null when absent.
- parties[].role must be one of: "Insured Driver", "Claimant", "Third Party", "Witness".
- Record each person's injuries exactly as described; null if the document says none or says nothing.
- estimatedDamage and initialEstimate are plain numbers in dollars (no symbols), or null.
- incident.description is the loss narrative, verbatim or lightly trimmed.
- missingFields lists mandatory items that are absent: policy number, policyholder name, date of loss,
  location of loss, description of loss, and for vehicle claims the VIN or plate.
Return a single JSON object and nothing else."""


class ExtractionFailed(RuntimeError):
    pass


def config() -> dict:
    mode = (os.getenv("CLAIMGATE_EXTRACTOR") or "auto").lower()
    provider = os.getenv("CLAIMGATE_LLM_PROVIDER", "").lower()
    if not provider:
        provider = next((p for p, c in PROVIDERS.items() if os.getenv(c["key_env"])), "nim")
    base = PROVIDERS.get(provider, PROVIDERS["nim"])
    key = os.getenv("CLAIMGATE_LLM_API_KEY") or os.getenv(base["key_env"])
    return {
        "mode": mode, "provider": provider,
        "base_url": os.getenv("CLAIMGATE_LLM_BASE_URL") or base["base_url"],
        "model": os.getenv("CLAIMGATE_LLM_MODEL") or base["model"],
        "api_key": key, "timeout": float(os.getenv("CLAIMGATE_LLM_TIMEOUT") or "60"),
    }


def describe() -> dict:
    c = config()
    llm_ready = bool(c["api_key"])
    active = "form" if c["mode"] == "form" or (c["mode"] == "auto" and not llm_ready) else "llm"
    return {"active": active, "mode": c["mode"], "provider": c["provider"], "model": c["model"] if active == "llm" else None,
            "llmConfigured": llm_ready, "keyEnv": PROVIDERS.get(c["provider"], PROVIDERS["nim"])["key_env"]}


def _json_from(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"<think>.*?</think>", "", t, flags=re.S).strip()  # reasoning models
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", t, re.S)
        if m:
            return json.loads(m.group(0))
        raise


def extract_llm(text: str) -> tuple[Extraction, dict]:
    c = config()
    if not c["api_key"]:
        raise ExtractionFailed(f"No LLM key configured. Set {PROVIDERS.get(c['provider'], PROVIDERS['nim'])['key_env']} or CLAIMGATE_LLM_API_KEY.")
    schema = json.dumps(Extraction.model_json_schema())
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"JSON schema:\n{schema}\n\nDocument:\n\"\"\"\n{text[:24000]}\n\"\"\""}]
    t0 = time.monotonic()
    attempts = 0
    last_err = ""
    while attempts < 2:
        attempts += 1
        try:
            r = httpx.post(f"{c['base_url'].rstrip('/')}/chat/completions", timeout=c["timeout"],
                           headers={"Authorization": f"Bearer {c['api_key']}"},
                           json={"model": c["model"], "temperature": 0, "max_tokens": 4096, "messages": messages})
        except httpx.HTTPError as e:
            raise ExtractionFailed(f"Could not reach the model ({type(e).__name__}).") from e
        if r.status_code in (401, 403):
            raise ExtractionFailed("The model API rejected the key (HTTP %d). Check or renew it." % r.status_code)
        if r.status_code == 429:
            raise ExtractionFailed("The model API is rate-limiting this key (HTTP 429). Try again shortly.")
        if r.status_code >= 400:
            raise ExtractionFailed(f"The model API returned HTTP {r.status_code}: {r.text[:200]}")
        content = r.json()["choices"][0]["message"]["content"] or ""
        try:
            data = _json_from(content)
            x = Extraction.model_validate(data)
            return x, {"provider": c["provider"], "model": c["model"], "attempts": attempts, "ms": int((time.monotonic() - t0) * 1000)}
        except (json.JSONDecodeError, ValidationError) as e:
            last_err = str(e)[:1500]
            messages += [{"role": "assistant", "content": content[:6000]},
                         {"role": "user", "content": f"That reply was not valid for the schema:\n{last_err}\nReturn only the corrected JSON object."}]
    raise ExtractionFailed(f"The model's reply did not match the claim schema after {attempts} attempts: {last_err[:300]}")
