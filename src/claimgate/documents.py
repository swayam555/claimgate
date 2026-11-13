"""Turn an uploaded PDF or text file into plain text."""
from __future__ import annotations

import io

ALLOWED = {".pdf", ".txt"}


class DocumentError(ValueError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def read_document(filename: str, data: bytes, max_bytes: int) -> dict:
    name = (filename or "").strip() or "upload"
    ext = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ALLOWED:
        raise DocumentError(400, f"Unsupported file type “{ext or name}”. Upload a .pdf or .txt FNOL document.")
    if not data:
        raise DocumentError(400, "The file is empty.")
    if len(data) > max_bytes:
        limit = f"{max_bytes / 1048576:g} MB" if max_bytes >= 1048576 else f"{max_bytes} bytes"
        raise DocumentError(413, f"File is larger than {limit}.")
    if ext == ".pdf":
        if not data.startswith(b"%PDF"):
            raise DocumentError(400, "This file has a .pdf name but isn't a PDF.")
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
        try:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception as e:
                    raise DocumentError(422, "The PDF is password-protected.") from e
            pages = [p.extract_text() or "" for p in reader.pages]
        except (PdfReadError, ValueError, KeyError) as e:
            raise DocumentError(422, f"Could not read the PDF: {e}") from e
        text = "\n".join(pages).strip()
        if not text:
            raise DocumentError(422, "The PDF has no text layer (probably a scan). Upload a text PDF or a .txt export.")
        return {"name": name, "type": "pdf", "pages": len(pages), "bytes": len(data), "chars": len(text), "text": text}
    if b"\x00" in data[:2048]:
        raise DocumentError(400, "This looks like a binary file, not text.")
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n").strip()
    if not text:
        raise DocumentError(400, "The file is empty.")
    return {"name": name, "type": "txt", "pages": 1, "bytes": len(data), "chars": len(text), "text": text}
