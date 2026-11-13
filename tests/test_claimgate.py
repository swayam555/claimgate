import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ["CLAIMGATE_EXTRACTOR"] = "auto"
for k in ("NVIDIA_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY", "CLAIMGATE_LLM_API_KEY"):
    os.environ.pop(k, None)

import pytest
from fastapi.testclient import TestClient

from claimgate.documents import DocumentError, read_document
from claimgate.form_extractor import extract_form
from claimgate.models import Extraction, Incident, Party, Policy, Route
from claimgate.ratelimit import SlidingWindowLimiter
from claimgate.routing import decide

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def route_of(name):
    return decide(extract_form((SAMPLES / name).read_text())).route


@pytest.mark.parametrize("name,route", [
    ("auto-fender-bender.txt", Route.FAST_TRACK),
    ("auto-intersection-injury.txt", Route.SPECIALIST),
    ("home-kitchen-fire-flagged.txt", Route.INVESTIGATION),
    ("auto-total-loss.txt", Route.MANUAL_REVIEW),
    ("auto-incomplete.txt", Route.MANUAL_REVIEW),
    ("blank-form.txt", Route.MANUAL_REVIEW),
])
def test_samples_route(name, route):
    assert route_of(name) == route


def test_form_reader_fields():
    x = extract_form((SAMPLES / "auto-intersection-injury.txt").read_text())
    assert x.policy.number == "LMI-AU-2025-310977" and x.policy.holder == "Daniel Okafor"
    assert (x.policy.effectiveFrom, x.policy.effectiveTo) == ("2025-11-01", "2026-10-31")
    assert x.incident.reportNumber == "CPD-26-118804" and x.incident.time == "5:42 PM"
    assert x.incident.description.startswith("The insured was proceeding") and x.incident.description.endswith("at the scene.")
    roles = {p.name: (p.role.value, p.injuries) for p in x.parties}
    assert roles["Daniel Okafor"][0] == "Insured Driver" and "neck" in roles["Daniel Okafor"][1]
    assert roles["Kyle Brandt"] == ("Third Party", "Laceration to forehead, treated at scene")
    assert roles["Ana Ruiz"] == ("Witness", None)
    assert [a.identifier for a in x.assets] == ["4T1G11AK6LU901234", "OH HTR 5530"]
    assert x.initialEstimate == 20500


def test_location_from_a_city_line_with_commas():
    ex = extract_form("PROPERTY LOSS NOTICE\n\nLOCATION OF LOSS\nSTREET: \nCITY, STATE, ZIP: Austin, TX\n")
    assert ex.incident.location == "Austin, TX"
    ex = extract_form("LOCATION OF LOSS\nSTREET: 12 Elm St\nCITY, STATE, ZIP: Austin, TX 78701\n")
    assert ex.incident.location == "12 Elm St, Austin, TX 78701"


def test_numbered_injured_layout():
    text = """AUTOMOBILE LOSS NOTICE
POLICY NUMBER: P-1
INSURED
NAME OF INSURED: Ann Lee
DATE OF LOSS: 01/02/2026
LOCATION OF LOSS: Main St
DESCRIPTION OF ACCIDENT:
Hit from behind at a light.

INSURED VEHICLE
V.I.N.: 1ABC
DESCRIBE DAMAGE:
Rear bumper. Estimated repair cost: $1,200.

INJURIES
INJURED PARTY 1: Ann Lee (Insured Driver)
    INJURY DESCRIPTION: Whiplash
WITNESSES
WITNESS 1: Bo Chen
    PHONE: 555
TOTAL ESTIMATED DAMAGES: $1,200
"""
    x = extract_form(text)
    assert x.parties[0].injuries == "Whiplash"
    assert any(p.name == "Bo Chen" and p.role.value == "Witness" for p in x.parties)
    assert x.assets[0].estimatedDamage == 1200 and x.initialEstimate == 1200
    assert decide(x).route == Route.SPECIALIST


def test_narrative_injury_with_negation():
    base = "POLICY NUMBER: P\nNAME OF INSURED: A\nLINE OF BUSINESS: Property\nDATE OF LOSS: d\nLOCATION OF LOSS: l\nDESCRIPTION OF LOSS:\n{}\n\nTOTAL ESTIMATE OF LOSS: $100"
    assert decide(extract_form(base.format("A tree fell on the shed. No one was hurt."))).route == Route.FAST_TRACK
    x = extract_form(base.format("A tree fell on the shed and the insured was taken to hospital with a fractured arm."))
    assert x.parties[0].injuries.startswith("Mentioned in narrative") and decide(x).route == Route.SPECIALIST


def _x(**kw):
    base = dict(policy=Policy(number="P", holder="H"), incident=Incident(date="d", location="l", description="Rear-ended at a light."),
                parties=[], assets=[], initialEstimate=1000)
    base.update(kw)
    return Extraction(**base)


def test_priority_order():
    # missing data beats fraud beats injury beats value
    x = _x(policy=Policy(holder="H"), incident=Incident(date="d", location="l", description="staged collision"),
           parties=[Party(name="A", role="Claimant", injuries="broken leg")])
    d = decide(x)
    assert d.route == Route.MANUAL_REVIEW and [c.matched for c in d.ruleTrace][:3] == [True, True, True]
    x.policy.number = "P"
    assert decide(x).route == Route.INVESTIGATION
    x.incident.description = "collision"
    assert decide(x).route == Route.SPECIALIST
    x.parties[0].injuries = "None"
    assert decide(x).route == Route.FAST_TRACK


def test_value_threshold_and_fallbacks(monkeypatch):
    assert decide(_x(initialEstimate=24999.99)).route == Route.FAST_TRACK
    assert decide(_x(initialEstimate=25000)).route == Route.MANUAL_REVIEW
    d = decide(_x(initialEstimate=None))
    assert d.route == Route.MANUAL_REVIEW and "no damage estimate" in d.reason
    from claimgate.models import Asset
    assert decide(_x(initialEstimate=None, assets=[Asset(kind="v", estimatedDamage=900), Asset(kind="p", estimatedDamage=400)])).estimate == 1300
    monkeypatch.setenv("CLAIMGATE_FAST_TRACK_LIMIT", "500")
    assert decide(_x()).route == Route.MANUAL_REVIEW


def test_fraud_terms_are_whole_words():
    assert decide(_x(incident=Incident(date="d", location="l", description="The claimant was unclear about the time"))).route == Route.INVESTIGATION
    assert decide(_x(incident=Incident(date="d", location="l", description="Nuclear plant parking lot, fraudster-free"))).route == Route.FAST_TRACK


def test_money_and_roles():
    assert Extraction(initialEstimate="$12,500.50").initialEstimate == 12500.5
    assert Extraction(initialEstimate="approx 4k").initialEstimate == 4000
    assert Party(name="x", role="other driver").role.value == "Third Party"
    assert Party(name="x", role="INSURED_DRIVER").role.value == "Insured Driver"


def test_documents():
    pdf = read_document("a.pdf", (SAMPLES / "property-burst-pipe.pdf").read_bytes(), 1 << 20)
    assert pdf["type"] == "pdf" and "NHI-HO3-6620915" in pdf["text"]
    for name, data, status in [("a.docx", b"x", 400), ("a.txt", b"", 400), ("a.pdf", b"hello", 400),
                               ("a.pdf", b"%PDF-1.4 junk", 422), ("a.txt", b"x" * 2000, 413), ("a.txt", b"\x00\x01bin", 400)]:
        with pytest.raises(DocumentError) as e:
            read_document(name, data, 1000)
        assert e.value.status == status, name
    with pytest.raises(DocumentError, match="larger than 1000 bytes"):
        read_document("a.txt", b"x" * 2000, 1000)


# ---------------------------------------------------------------- rate limiter
def test_sliding_window():
    now = [0.0]
    lim = SlidingWindowLimiter(None, [], clock=lambda: now[0])
    for _ in range(5):
        assert lim.check("1.1.1.1", "p", 5, 60)[0]
    ok, _, retry = lim.check("1.1.1.1", "p", 5, 60)
    assert not ok and retry == 60
    assert lim.check("2.2.2.2", "p", 5, 60)[0], "limits are per IP"
    now[0] = 59.9
    assert not lim.check("1.1.1.1", "p", 5, 60)[0], "no reset at a window boundary"
    now[0] = 60.01
    assert lim.check("1.1.1.1", "p", 5, 60)[0]


# ---------------------------------------------------------------- API + LLM
class FakeLLM(BaseHTTPRequestHandler):
    replies: list = []
    calls: list = []
    status = 200

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeLLM.calls.append({"auth": self.headers.get("Authorization"), "body": body})
        if FakeLLM.status != 200:
            self.send_response(FakeLLM.status); self.end_headers(); self.wfile.write(b'{"error":"x"}'); return
        content = FakeLLM.replies.pop(0) if FakeLLM.replies else "{}"
        out = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(out))); self.end_headers()
        self.wfile.write(out)


@pytest.fixture
def fake_llm(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeLLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    FakeLLM.replies, FakeLLM.calls, FakeLLM.status = [], [], 200
    monkeypatch.setenv("NVIDIA_API_KEY", "nv-test")
    monkeypatch.setenv("CLAIMGATE_LLM_BASE_URL", f"http://127.0.0.1:{srv.server_address[1]}/v1")
    yield FakeLLM
    srv.shutdown()


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CLAIMGATE_RATE_PROCESS", "1000")
    import importlib
    import claimgate.app as appmod
    importlib.reload(appmod)
    return TestClient(appmod.app)


GOOD = {"policy": {"number": "LMI-1", "holder": "Priya Raman"}, "incident": {"lossType": "Auto", "date": "2026-10-03", "location": "Chicago",
        "description": "Backed into a van."}, "parties": [{"name": "Priya Raman", "role": "Insured Driver", "injuries": None}],
        "assets": [{"kind": "Vehicle", "identifier": "4S4BT", "estimatedDamage": 2940}], "initialEstimate": 3850, "missingFields": []}


def test_api_form_reader(client):
    h = client.get("/api/health").json()
    assert h["extractor"]["active"] == "form" and h["fastTrackLimit"] == 25000
    r = client.post("/api/process", files={"file": ("x.txt", (SAMPLES / "auto-fender-bender.txt").read_bytes())})
    assert r.status_code == 200
    j = r.json()
    assert j["decision"]["route"] == "FAST_TRACK" and j["extractor"]["kind"] == "form"
    assert len(j["decision"]["ruleTrace"]) == 4 and j["document"]["type"] == "txt"
    r = client.post("/api/process", files={"file": ("p.pdf", (SAMPLES / "property-burst-pipe.pdf").read_bytes(), "application/pdf")})
    assert r.json()["decision"]["route"] == "FAST_TRACK" and r.json()["document"]["pages"] == 1
    assert client.post("/api/process", files={"file": ("x.png", b"\x89PNG")}).status_code == 400
    assert client.post("/api/process").status_code == 422
    assert client.get("/api/samples").json()[0]["name"]
    assert client.get("/api/samples/..%2F..%2Fpyproject.toml").status_code == 404
    assert "Daniel Okafor" in client.get("/api/samples/auto-intersection-injury.txt").text
    assert client.get("/").status_code == 200 and "Claimgate" in client.get("/").text


def test_api_llm_extraction(client, fake_llm):
    fake_llm.replies = ["<think>reading…</think>\n```json\n" + json.dumps(GOOD) + "\n```"]
    r = client.post("/api/process", files={"file": ("x.txt", b"some free text letter about a claim")})
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["extractor"] == {**j["extractor"], "kind": "llm", "provider": "nim", "attempts": 1}
    assert j["decision"]["route"] == "FAST_TRACK"
    call = fake_llm.calls[0]
    assert call["auth"] == "Bearer nv-test" and call["body"]["temperature"] == 0
    assert "some free text letter" in call["body"]["messages"][1]["content"]


def test_llm_retry_on_schema_error_then_routing_overrides_model(client, fake_llm):
    bad = {**GOOD, "parties": [{"name": "X", "role": "Insured Driver"}, {"role": "Witness"}]}  # missing name
    lying = {**GOOD, "policy": {"number": None, "holder": "Priya"}, "missingFields": []}  # model says nothing missing
    fake_llm.replies = [json.dumps(bad), json.dumps(lying)]
    j = client.post("/api/process", files={"file": ("x.txt", b"letter")}).json()
    assert j["extractor"]["attempts"] == 2
    assert "not valid for the schema" in fake_llm.calls[1]["body"]["messages"][-1]["content"]
    assert j["decision"]["route"] == "MANUAL_REVIEW" and "Policy number" in j["decision"]["missingFields"]


def test_llm_failures_are_502(client, fake_llm):
    fake_llm.replies = ["not json", "still not json"]
    r = client.post("/api/process", files={"file": ("x.txt", b"letter")})
    assert r.status_code == 502 and "after 2 attempts" in r.json()["detail"]
    fake_llm.status = 401
    r = client.post("/api/process", files={"file": ("x.txt", b"letter")})
    assert r.status_code == 502 and "rejected the key" in r.json()["detail"]


def test_api_rate_limit(monkeypatch):
    monkeypatch.setenv("CLAIMGATE_RATE_PROCESS", "2")
    import importlib
    import claimgate.app as appmod
    importlib.reload(appmod)
    c = TestClient(appmod.app)
    data = (SAMPLES / "auto-fender-bender.txt").read_bytes()
    codes = [c.post("/api/process", files={"file": ("x.txt", data)}).status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    r = c.post("/api/process", files={"file": ("x.txt", data)})
    assert int(r.headers["retry-after"]) > 0 and "Too many requests" in r.json()["detail"]
    assert c.get("/static/app.js").status_code == 200, "static files are not limited"


def test_empty_env_vars_fall_back_to_defaults(monkeypatch):
    from claimgate import llm_extractor
    for k in ("CLAIMGATE_LLM_MODEL", "CLAIMGATE_LLM_BASE_URL", "CLAIMGATE_LLM_PROVIDER", "CLAIMGATE_EXTRACTOR", "CLAIMGATE_LLM_TIMEOUT"):
        monkeypatch.setenv(k, "")  # what docker compose passes for ${X:-}
    monkeypatch.setenv("GROQ_API_KEY", "g")
    c = llm_extractor.config()
    assert c["provider"] == "groq" and c["model"] == "llama-3.3-70b-versatile" and c["base_url"].startswith("https://api.groq.com")
    assert c["mode"] == "auto" and c["timeout"] == 60
