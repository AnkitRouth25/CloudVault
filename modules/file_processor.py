"""Automated file validation and metadata extraction engine.

Used in Local Demo Mode (simulating AWS Lambda processing) and shared with
unit tests. Mirrors the exact extraction logic deployed in AWS Lambda.
"""

from __future__ import annotations

import csv
import hashlib
import io
import mimetypes
import re
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from PIL import Image

from modules.config import (
    ALLOWED_EXTENSIONS,
    EXTENSION_TO_CATEGORY,
    EXTENSION_TO_MIME,
)
from modules.logger import get_logger
from modules.models import ProcessingResult, ValidationResult, utc_now_iso

logger = get_logger("file_processor")

# Magic byte prefixes used for lightweight content verification
MAGIC_SIGNATURES: Dict[str, Tuple[bytes, ...]] = {
    "pdf": (b"%PDF-",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "zip": (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"),
    "docx": (b"PK\x03\x04",),
}


def format_bytes(size_bytes: int) -> str:
    """Convert raw byte count into human-readable string."""
    if size_bytes < 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    value = float(size_bytes)
    for unit in units:
        if value < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.2f} {unit}"
        value /= 1024.0
    return f"{size_bytes} B"


def sanitize_filename(filename: str) -> str:
    """Sanitize a filename to prevent path traversal and invalid S3 key characters."""
    base = Path(filename).name.strip()
    if not base:
        return "unnamed_file"
    # Replace unsafe characters while keeping dots, hyphens, underscores, spaces
    cleaned = re.sub(r"[^A-Za-z0-9._\-\s]", "_", base)
    cleaned = re.sub(r"\s+", "_", cleaned)
    cleaned = cleaned.strip("._")
    if not cleaned:
        return "unnamed_file"
    return cleaned[:180]


def compute_sha256(file_bytes: bytes) -> str:
    """Compute SHA-256 hex digest of raw file bytes."""
    return hashlib.sha256(file_bytes).hexdigest()


class FileProcessor:
    """Validates uploaded files and extracts type-specific metadata."""

    def __init__(self, max_file_size_bytes: int = 25 * 1024 * 1024) -> None:
        self.max_file_size_bytes = max_file_size_bytes

    def validate_file(
        self,
        filename: str,
        file_bytes: bytes,
        max_size_bytes: Optional[int] = None,
    ) -> ValidationResult:
        """Validate extension, size, filename safety, and magic bytes."""
        limit = max_size_bytes if max_size_bytes is not None else self.max_file_size_bytes
        errors: List[str] = []
        warnings: List[str] = []

        sanitized = sanitize_filename(filename)
        ext = Path(sanitized).suffix.lower().lstrip(".")
        size = len(file_bytes)

        if not ext:
            errors.append("File must include a valid file extension.")
        elif ext not in ALLOWED_EXTENSIONS:
            allowed_str = ", ".join(sorted(e.upper() for e in ALLOWED_EXTENSIONS))
            errors.append(
                f"Unsupported file type '.{ext}'. Supported formats: {allowed_str}."
            )

        if size <= 0:
            errors.append("File is empty (0 bytes) and cannot be uploaded.")
        elif size > limit:
            errors.append(
                f"File size ({format_bytes(size)}) exceeds the maximum limit "
                f"of {format_bytes(limit)}."
            )

        # Verify magic bytes for binary formats
        if ext in MAGIC_SIGNATURES and size > 0:
            expected_prefixes = MAGIC_SIGNATURES[ext]
            if not any(file_bytes.startswith(prefix) for prefix in expected_prefixes):
                errors.append(
                    f"File content signature does not match declared '.{ext}' format."
                )

        if sanitized != Path(filename).name:
            warnings.append(f"Filename sanitized to '{sanitized}' for safe cloud storage.")

        category = EXTENSION_TO_CATEGORY.get(ext, "Other")
        mime_type = EXTENSION_TO_MIME.get(
            ext, mimetypes.guess_type(sanitized)[0] or "application/octet-stream"
        )

        return ValidationResult(
            is_valid=len(errors) == 0,
            sanitized_name=sanitized,
            extension=ext,
            category=category,
            mime_type=mime_type,
            file_size=size,
            errors=errors,
            warnings=warnings,
        )

    def process_file(
        self,
        file_id: str,
        filename: str,
        file_bytes: bytes,
        processor_mode: str = "local",
        request_id: Optional[str] = None,
    ) -> ProcessingResult:
        """Run full automated metadata extraction on file bytes."""
        start = time.perf_counter()
        req_id = request_id or f"sim-req-{uuid.uuid4().hex[:12]}"
        ext = Path(filename).suffix.lower().lstrip(".")
        category = EXTENSION_TO_CATEGORY.get(ext, "Other")
        mime_type = EXTENSION_TO_MIME.get(
            ext, mimetypes.guess_type(filename)[0] or "application/octet-stream"
        )

        base_meta: Dict[str, Any] = {
            "file_name": filename,
            "extension": ext,
            "category": category,
            "detected_mime_type": mime_type,
            "file_size_bytes": len(file_bytes),
            "file_size_human": format_bytes(len(file_bytes)),
            "sha256_checksum": compute_sha256(file_bytes),
            "processor_runtime": (
                "AWS Lambda (Python 3.11)"
                if processor_mode == "aws_lambda"
                else "Local Demo Simulator (Python 3.11)"
            ),
            "simulated": processor_mode != "aws_lambda",
        }

        try:
            if ext in {"jpg", "jpeg", "png"}:
                specific = self._extract_image_metadata(file_bytes)
            elif ext == "pdf":
                specific = self._extract_pdf_metadata(file_bytes)
            elif ext == "txt":
                specific = self._extract_text_metadata(file_bytes)
            elif ext == "csv":
                specific = self._extract_csv_metadata(file_bytes)
            elif ext == "docx":
                specific = self._extract_docx_metadata(file_bytes)
            elif ext == "zip":
                specific = self._extract_zip_metadata(file_bytes)
            else:
                specific = {"summary": f"Binary file ({format_bytes(len(file_bytes))})"}

            base_meta.update(specific)
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            base_meta["processing_duration_ms"] = duration_ms
            base_meta["processed_at"] = utc_now_iso()

            logger.info(
                "Processed file %s (%s) in %.2f ms [%s]",
                file_id,
                filename,
                duration_ms,
                processor_mode,
            )
            return ProcessingResult(
                file_id=file_id,
                status="COMPLETED",
                metadata=base_meta,
                duration_ms=duration_ms,
                processor_mode=processor_mode,
                request_id=req_id,
            )
        except Exception as exc:
            duration_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.error("Failed processing file %s (%s): %s", file_id, filename, exc)
            base_meta["processing_duration_ms"] = duration_ms
            base_meta["error"] = str(exc)
            return ProcessingResult(
                file_id=file_id,
                status="FAILED",
                metadata=base_meta,
                error_message=str(exc),
                duration_ms=duration_ms,
                processor_mode=processor_mode,
                request_id=req_id,
            )

    @staticmethod
    def _extract_image_metadata(file_bytes: bytes) -> Dict[str, Any]:
        with Image.open(io.BytesIO(file_bytes)) as img:
            width, height = img.size
            dpi = img.info.get("dpi")
            dpi_str = f"{int(dpi[0])}x{int(dpi[1])}" if isinstance(dpi, tuple) and len(dpi) >= 2 else "N/A"
            aspect_ratio = round(width / height, 2) if height else 0.0
            megapixels = round((width * height) / 1_000_000, 3)
            has_exif = bool(img.getexif())
            return {
                "width": width,
                "height": height,
                "dimensions": f"{width} x {height} px",
                "aspect_ratio": aspect_ratio,
                "megapixels": megapixels,
                "color_mode": img.mode,
                "image_format": img.format or "UNKNOWN",
                "dpi": dpi_str,
                "has_exif": has_exif,
                "summary": f"{width}x{height} px ({img.mode}, {img.format})",
            }

    @staticmethod
    def _extract_pdf_metadata(file_bytes: bytes) -> Dict[str, Any]:
        # Prefer PyMuPDF if installed, then pypdf, then lightweight regex fallback
        try:
            import pymupdf  # type: ignore

            with pymupdf.open(stream=file_bytes, filetype="pdf") as doc:
                page_count = doc.page_count
                is_encrypted = bool(doc.is_encrypted)
                meta = doc.metadata or {}
                word_count = 0
                image_count = 0
                for page_idx in range(min(page_count, 20)):
                    page = doc.load_page(page_idx)
                    text = page.get_text("text") or ""
                    word_count += len(text.split())
                    image_count += len(page.get_images())
                return {
                    "page_count": page_count,
                    "is_encrypted": is_encrypted,
                    "pdf_title": meta.get("title") or "",
                    "pdf_author": meta.get("author") or "",
                    "pdf_creator": meta.get("creator") or "",
                    "estimated_word_count": word_count,
                    "embedded_images_sampled": image_count,
                    "parser": "PyMuPDF",
                    "summary": f"{page_count} page(s), ~{word_count} words",
                }
        except ImportError:
            pass

        try:
            from pypdf import PdfReader  # type: ignore

            reader = PdfReader(io.BytesIO(file_bytes))
            page_count = len(reader.pages)
            info = reader.metadata or {}
            word_count = 0
            for page in reader.pages[:20]:
                text = page.extract_text() or ""
                word_count += len(text.split())
            return {
                "page_count": page_count,
                "is_encrypted": bool(reader.is_encrypted),
                "pdf_title": str(info.get("/Title", "") or ""),
                "pdf_author": str(info.get("/Author", "") or ""),
                "pdf_creator": str(info.get("/Creator", "") or ""),
                "estimated_word_count": word_count,
                "parser": "pypdf",
                "summary": f"{page_count} page(s), ~{word_count} words",
            }
        except ImportError:
            # Pure-Python PDF page count fallback
            matches = re.findall(rb"/Type\s*/Page\b", file_bytes)
            page_count = max(1, len(matches))
            return {
                "page_count": page_count,
                "is_encrypted": b"/Encrypt" in file_bytes,
                "parser": "regex_fallback",
                "summary": f"{page_count} page(s) (estimated)",
            }

    @staticmethod
    def _extract_text_metadata(file_bytes: bytes) -> Dict[str, Any]:
        encoding = "utf-8"
        try:
            text = file_bytes.decode("utf-8")
        except UnicodeDecodeError:
            encoding = "latin-1"
            text = file_bytes.decode("latin-1", errors="replace")

        lines = text.splitlines()
        words = text.split()
        non_empty_lines = [ln for ln in lines if ln.strip()]
        line_count = len(lines) if lines else (1 if text else 0)
        word_count = len(words)
        char_count = len(text)
        avg_words = round(word_count / len(non_empty_lines), 2) if non_empty_lines else 0.0

        return {
            "line_count": line_count,
            "non_empty_line_count": len(non_empty_lines),
            "word_count": word_count,
            "character_count": char_count,
            "encoding": encoding,
            "avg_words_per_line": avg_words,
            "preview_snippet": text[:280].strip(),
            "summary": f"{line_count} lines, {word_count} words, {char_count} chars",
        }

    @staticmethod
    def _extract_csv_metadata(file_bytes: bytes) -> Dict[str, Any]:
        try:
            text = file_bytes.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = file_bytes.decode("latin-1", errors="replace")

        sample = text[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
            delimiter = dialect.delimiter
        except csv.Error:
            delimiter = ","

        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        rows = list(reader)
        if not rows:
            return {
                "row_count": 0,
                "column_count": 0,
                "columns": [],
                "delimiter": delimiter,
                "null_cell_count": 0,
                "summary": "Empty CSV (0 rows)",
            }

        headers = [h.strip() for h in rows[0]]
        data_rows = rows[1:]
        null_cells = sum(1 for row in data_rows for cell in row if cell.strip() == "")

        return {
            "row_count": len(data_rows),
            "column_count": len(headers),
            "columns": headers[:30],
            "delimiter": delimiter,
            "null_cell_count": null_cells,
            "summary": f"{len(data_rows)} rows x {len(headers)} columns",
        }

    @staticmethod
    def _extract_docx_metadata(file_bytes: bytes) -> Dict[str, Any]:
        # Try python-docx first; fall back seamlessly to standard library XML parsing
        try:
            import docx  # type: ignore

            document = docx.Document(io.BytesIO(file_bytes))
            paragraphs = [p.text for p in document.paragraphs if p.text.strip()]
            full_text = "\n".join(paragraphs)
            word_count = len(full_text.split())
            table_count = len(document.tables)
            props = document.core_properties
            return {
                "paragraph_count": len(paragraphs),
                "word_count": word_count,
                "character_count": len(full_text),
                "table_count": table_count,
                "author": props.author or "",
                "title": props.title or "",
                "parser": "python-docx",
                "summary": f"{len(paragraphs)} paragraphs, {word_count} words, {table_count} table(s)",
            }
        except ImportError:
            pass

        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            if "word/document.xml" not in zf.namelist():
                raise ValueError("Invalid DOCX archive: missing word/document.xml")
            xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
            paragraphs: List[str] = []
            for p_elem in root.findall(".//w:p", ns):
                texts = [t.text for t in p_elem.findall(".//w:t", ns) if t.text]
                joined = "".join(texts).strip()
                if joined:
                    paragraphs.append(joined)
            table_count = len(root.findall(".//w:tbl", ns))
            full_text = "\n".join(paragraphs)
            word_count = len(full_text.split())
            return {
                "paragraph_count": len(paragraphs),
                "word_count": word_count,
                "character_count": len(full_text),
                "table_count": table_count,
                "parser": "stdlib_xml",
                "summary": f"{len(paragraphs)} paragraphs, {word_count} words, {table_count} table(s)",
            }

    @staticmethod
    def _extract_zip_metadata(file_bytes: bytes) -> Dict[str, Any]:
        with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
            infos = [info for info in zf.infolist() if not info.is_dir()]
            uncompressed = sum(info.file_size for info in infos)
            compressed = sum(info.compress_size for info in infos)
            ratio = (
                round((1 - (compressed / uncompressed)) * 100, 1)
                if uncompressed > 0
                else 0.0
            )
            nested_exts = sorted(
                {
                    Path(info.filename).suffix.lower().lstrip(".")
                    for info in infos
                    if Path(info.filename).suffix
                }
            )
            return {
                "archive_file_count": len(infos),
                "uncompressed_size_bytes": uncompressed,
                "uncompressed_size_human": format_bytes(uncompressed),
                "compression_ratio_pct": ratio,
                "nested_extensions": nested_exts[:15],
                "file_list": [info.filename for info in infos[:25]],
                "summary": f"{len(infos)} file(s), {format_bytes(uncompressed)} uncompressed ({ratio}% saved)",
            }
