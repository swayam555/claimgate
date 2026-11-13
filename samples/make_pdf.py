"""Write samples/property-burst-pipe.pdf: a text PDF built by hand (no PDF library),
so the PDF upload path has a real sample to test against."""
from pathlib import Path

TEXT = """FIRST NOTICE OF LOSS - PROPERTY                         REPORTED: 2026-11-02

CARRIER: Northgate Home Insurance
POLICY NUMBER: NHI-HO3-6620915
POLICY PERIOD: 2026-04-01 TO 2027-03-31

INSURED
NAME OF INSURED: Mei Tanaka
PHONE: (503) 555-0166

LOSS
LINE OF BUSINESS: Property
DATE OF LOSS: 2026-11-01
TIME OF LOSS: 6:30 AM
LOCATION OF LOSS: 77 SE Ankeny St, Unit 3, Portland, OR 97214
POLICE OR FIRE DEPARTMENT CONTACTED: None
REPORT NUMBER: N/A

DESCRIPTION OF LOSS:
A supply line under the bathroom sink split overnight during a cold snap.
Water ran across the bathroom and hallway floors before the insured shut
off the main valve in the morning. A plumber replaced the line the same day.
No one was hurt.

PROPERTY
DESCRIPTION: Two-bedroom condominium
DAMAGE: Bathroom vanity, hallway laminate flooring, lower drywall
ESTIMATED DAMAGE: $6,725.00

INJURED
NAME: None
INJURY: None

TOTAL ESTIMATE OF LOSS: $6,725.00"""


def pdf(lines: list[str]) -> bytes:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    body = ["BT", "/F1 9.5 Tf", "12 TL", "54 760 Td"] + [f"({esc(line)}) Tj T*" for line in lines] + ["ET"]
    stream = "\n".join(body).encode("latin-1")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{off:010d} 00000 n \n".encode() for off in offsets)
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)


if __name__ == "__main__":
    p = Path(__file__).with_name("property-burst-pipe.pdf")
    p.write_bytes(pdf(TEXT.splitlines()))
    print("wrote", p)
