"""Turn an uploaded CV (PDF, DOCX or plain text) into clean text."""

import io
import re

from docx import Document
from pypdf import PdfReader

MAX_CV_CHARS = 20_000


class CVError(ValueError):
    pass


def _clean(text: str) -> str:
    text = text.replace("\x00", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_text(filename: str, data: bytes) -> str:
    name = filename.lower()
    if name.endswith(".pdf"):
        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join(page.extract_text() or "" for page in reader.pages)
        except Exception as exc:  # pypdf raises several exception types
            raise CVError("This PDF could not be read. Try exporting it again or paste the text.") from exc
    elif name.endswith(".docx"):
        try:
            doc = Document(io.BytesIO(data))
            text = "\n".join(p.text for p in doc.paragraphs)
        except Exception as exc:
            raise CVError("This Word file could not be read. Save it as .docx or paste the text.") from exc
    elif name.endswith((".txt", ".md")):
        text = data.decode("utf-8", errors="ignore")
    else:
        raise CVError("Upload a PDF, DOCX or TXT file.")

    text = _clean(text)
    if len(text) < 200:
        raise CVError(
            "Very little text was found in this file. If it is a scanned image, paste the text instead."
        )
    return text[:MAX_CV_CHARS]
