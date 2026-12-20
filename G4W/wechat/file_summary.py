from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Any


SUPPORTED_TEXT_SUFFIXES = {".txt", ".text", ".md", ".markdown"}
DEFAULT_MAX_BYTES = 8 * 1024 * 1024
DEFAULT_MAX_CHARS = 12_000
DEFAULT_MAX_PDF_PAGES = 100


def extract_attachment_text(
    path: str | Path,
    inbox_root: str | Path,
    *,
    max_bytes: int = DEFAULT_MAX_BYTES,
    max_chars: int = DEFAULT_MAX_CHARS,
    max_pdf_pages: int = DEFAULT_MAX_PDF_PAGES,
) -> dict[str, Any]:
    """Extract bounded text from a supported file saved in the WeChat inbox."""
    source = Path(path).expanduser()
    root = Path(inbox_root).expanduser().resolve()
    try:
        resolved = source.resolve(strict=True)
    except (OSError, RuntimeError):
        return _result("failed", reason="Saved attachment could not be opened.")
    if resolved != root and root not in resolved.parents:
        return _result("unsafe_path", reason="Saved attachment is outside the inbox.")
    if not resolved.is_file():
        return _result("failed", reason="Saved attachment is not a regular file.")

    suffix = resolved.suffix.lower()
    if suffix != ".pdf" and suffix not in SUPPORTED_TEXT_SUFFIXES:
        return _result("unsupported", reason="Only PDF, Markdown, and plain-text files can be summarized.")
    if max_bytes <= 0 or max_chars <= 0 or max_pdf_pages <= 0:
        return _result("failed", reason="Extraction limits are invalid.")
    try:
        if resolved.stat().st_size > max_bytes:
            return _result("too_large", reason=f"File exceeds the {max_bytes}-byte extraction limit.")
        with resolved.open("rb") as file:
            data = file.read(max_bytes + 1)
    except OSError:
        return _result("failed", reason="Saved attachment could not be read.")
    if len(data) > max_bytes:
        return _result("too_large", reason=f"File exceeds the {max_bytes}-byte extraction limit.")

    if suffix == ".pdf":
        extracted = _extract_pdf(data, max_chars, max_pdf_pages)
        if extracted.get("status") != "extracted":
            return extracted
        text = str(extracted.get("text") or "")
        truncated = bool(extracted.get("truncated"))
    else:
        text = _decode_text(data)
        truncated = len(text) > max_chars
        if truncated:
            text = text[:max_chars]

    text = text.strip()
    if not text:
        return _result("empty", reason="No extractable text was found.")
    return _result("extracted", text=text, chars=len(text), truncated=truncated)


def _extract_pdf(data: bytes, max_chars: int, max_pages: int) -> dict[str, Any]:
    try:
        from pypdf import PdfReader  # type: ignore
    except Exception:
        try:
            from PyPDF2 import PdfReader  # type: ignore
        except Exception:
            return _result("failed", reason="PDF extraction requires pypdf or PyPDF2 to be installed.")

    try:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted:
            try:
                if not reader.decrypt(""):
                    return _result("failed", reason="Password-protected PDFs cannot be summarized.")
            except Exception:
                return _result("failed", reason="Password-protected PDFs cannot be summarized.")
        page_count = len(reader.pages)
        parts = []
        chars = 0
        truncated = page_count > max_pages
        for page in reader.pages[:max_pages]:
            page_text = page.extract_text() or ""
            if not page_text:
                continue
            separator = "\n\n" if parts else ""
            remaining = max_chars - chars - len(separator)
            if remaining <= 0:
                truncated = True
                break
            page_text_truncated = len(page_text) > remaining
            if page_text_truncated:
                page_text = page_text[:remaining]
                truncated = True
            parts.append(f"{separator}{page_text}")
            chars += len(separator) + len(page_text)
            if page_text_truncated:
                break
        return _result("extracted", text="".join(parts), truncated=truncated)
    except Exception:
        return _result("failed", reason="PDF text extraction failed.")


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _result(status: str, **values: Any) -> dict[str, Any]:
    return {"status": status, **values}
