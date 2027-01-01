"""Format-specific parsing; no network, storage, or LLM calls."""
from __future__ import annotations

import io
import math
import subprocess
import unicodedata
import warnings
import zipfile
from dataclasses import asdict, dataclass
from pathlib import PurePosixPath

from PIL import Image, ImageOps

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PAGES = 25
MAX_OCR_PAGES = 8
MAX_PIXELS = 12_000_000
MAX_TEXT_CHARS = 200_000
MAX_DOCX_UNCOMPRESSED = 32 * 1024 * 1024
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".png", ".jpg", ".jpeg"}


class ExtractionError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class SourceSection:
    text: str
    page: int | None
    method: str


def validate_filename(filename: str) -> str:
    if (
        not filename
        or len(filename) > 255
        or "/" in filename
        or "\\" in filename
        or any(unicodedata.category(c).startswith("C") for c in filename)
    ):
        raise ExtractionError("invalid_filename", "Provide a plain filename without a path.")
    extension = PurePosixPath(filename).suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise ExtractionError("unsupported_format", "Supported formats: PDF, DOCX, TXT, MD, PNG, JPG, JPEG.")
    return extension


def normalise(text: str) -> str:
    text = unicodedata.normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    # Retain line structure and Markdown; strip unsafe control characters.
    text = "".join(c for c in text if not unicodedata.category(c).startswith("C") or c in "\n\t")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()


def _ocr(image: Image.Image) -> str:
    if not (0 < image.width * image.height <= MAX_PIXELS):
        raise ExtractionError("image_too_large", "Image pixel limit exceeded.")
    out = io.BytesIO()
    image.convert("RGB").save(out, format="PNG")
    try:
        proc = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "3"],
            input=out.getvalue(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=12,
            check=True,
        )
    except FileNotFoundError as exc:
        raise ExtractionError("ocr_unavailable", "OCR is not installed on the server.") from exc
    except subprocess.TimeoutExpired as exc:
        raise ExtractionError("ocr_timeout", "OCR exceeded its processing time limit.") from exc
    except subprocess.CalledProcessError as exc:
        raise ExtractionError("ocr_failed", "OCR could not process this image.") from exc
    return normalise(proc.stdout.decode("utf-8", errors="replace"))


def _plain(data: bytes, extension: str) -> list[SourceSection]:
    try:
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            text = data.decode("utf-8-sig")
    except UnicodeError as exc:
        raise ExtractionError("invalid_text", "Text and Markdown must use UTF-8 or BOM-marked UTF-16.") from exc
    if any(unicodedata.category(c) == "Cc" and c not in "\r\n\t" for c in text):
        raise ExtractionError("invalid_text", "Text file contains binary control characters.")
    return [SourceSection(normalise(text), None, "markdown" if extension == ".md" else "text")]


def _docx(data: bytes) -> list[SourceSection]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    # DOCX is a ZIP package: preflight before invoking the XML parser.
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            info = archive.infolist()
            names = {i.filename for i in info}
            if len(info) > 1000 or sum(i.file_size for i in info) > MAX_DOCX_UNCOMPRESSED:
                raise ExtractionError("docx_too_large", "Expanded Word file exceeds processing limits.")
            if len(names) != len(info) or any(i.flag_bits & 1 for i in info):
                raise ExtractionError("invalid_docx", "Duplicate or encrypted ZIP members are unsupported.")
            if "[Content_Types].xml" not in names or "word/document.xml" not in names:
                raise ExtractionError("invalid_docx", "This is not a supported DOCX document.")
            if any(name.lower().endswith("vbaproject.bin") for name in names):
                raise ExtractionError("invalid_docx", "Macro-containing Word files are not supported.")
        doc = Document(io.BytesIO(data))
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("invalid_docx", "Unable to read this Word document.") from exc

    lines = []
    for block in doc.iter_inner_content():
        if isinstance(block, Paragraph):
            lines.append(block.text)
        elif isinstance(block, Table):
            for row in block.rows:
                lines.append(" | ".join(cell.text for cell in row.cells))
    return [SourceSection(normalise("\n".join(lines)), None, "docx")]


def _image(data: bytes, extension: str) -> list[SourceSection]:
    formats = ["PNG"] if extension == ".png" else ["JPEG"]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=formats) as source:
                if not (0 < source.width * source.height <= MAX_PIXELS):
                    raise ExtractionError("image_too_large", "Image pixel limit exceeded.")
                oriented = ImageOps.exif_transpose(source)
                return [SourceSection(_ocr(oriented), 1, "ocr")]
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("invalid_image", "Unable to read the declared image format.") from exc


def _pdf(data: bytes) -> list[SourceSection]:
    from pypdf import PdfReader

    # Strict format detection: don't treat a renamed text file as a PDF.
    if not data.startswith(b"%PDF-"):
        raise ExtractionError("invalid_pdf", "File is not a PDF.")
    sections: list[SourceSection] = []
    renderer = None
    ocr_pages = 0
    total_chars = 0
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExtractionError("encrypted_pdf", "Password-protected PDFs are unsupported.")
        if not (1 <= len(reader.pages) <= MAX_PAGES):
            raise ExtractionError("page_limit", f"PDF must contain 1–{MAX_PAGES} pages.")
        for index, page in enumerate(reader.pages):
            # Per-page fallback preserves page provenance on mixed documents.
            try:
                text = normalise(page.extract_text() or "")
            except Exception:
                text = ""
            if sum(c.isalnum() for c in text) >= 20:
                section = SourceSection(text, index + 1, "pdf_text")
            else:
                ocr_pages += 1
                if ocr_pages > MAX_OCR_PAGES:
                    raise ExtractionError("ocr_page_limit", f"At most {MAX_OCR_PAGES} sparse/scanned PDF pages per request.")
                if renderer is None:
                    import pypdfium2 as pdfium
                    renderer = pdfium.PdfDocument(data)
                render_page = renderer[index]
                bitmap = None
                try:
                    width, height = render_page.get_size()
                    if not all(math.isfinite(n) and n > 0 for n in (width, height)):
                        raise ExtractionError("invalid_pdf", "Invalid PDF page dimensions.")
                    scale = min(200 / 72, math.sqrt((MAX_PIXELS * 0.98) / (width * height)))
                    if not math.isfinite(scale) or scale < 0.1:
                        raise ExtractionError("page_too_large", "PDF page exceeds rendering limits.")
                    bitmap = render_page.render(scale=scale, may_draw_forms=False)
                    ocr_text = _ocr(bitmap.to_pil())
                    section = SourceSection(ocr_text or text, index + 1, "ocr" if ocr_text else "pdf_text")
                finally:
                    if bitmap is not None:
                        bitmap.close()
                    render_page.close()
            total_chars += len(section.text)
            if total_chars > MAX_TEXT_CHARS:
                raise ExtractionError("text_limit", "Extracted text exceeds processing limits.")
            if section.text:
                sections.append(section)
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError("invalid_pdf", "Unable to read this PDF.") from exc
    finally:
        if renderer is not None:
            renderer.close()
    return sections


def extract_bytes(data: bytes, extension: str) -> dict:
    """Return only structured text sections and provenance; no durable writes."""
    if not data:
        raise ExtractionError("empty_file", "The document is empty.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ExtractionError("file_too_large", "Document exceeds the 10 MiB limit.")
    if extension in {".txt", ".md"}:
        sections = _plain(data, extension)
    elif extension == ".docx":
        sections = _docx(data)
    elif extension == ".pdf":
        sections = _pdf(data)
    elif extension in {".png", ".jpg", ".jpeg"}:
        sections = _image(data, extension)
    else:
        raise ExtractionError("unsupported_format", "Unsupported file type.")
    sections = [section for section in sections if section.text]
    total = sum(len(section.text) for section in sections)
    if not total:
        raise ExtractionError("no_text", "No readable text found.")
    if total > MAX_TEXT_CHARS:
        raise ExtractionError("text_limit", "Extracted text exceeds processing limits.")
    return {
        "sections": [asdict(section) for section in sections],
        "text_characters": total,
        "ocr_used": any(section.method == "ocr" for section in sections),
    }
