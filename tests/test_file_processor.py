"""Unit tests for file validation, sanitization, and automated metadata extraction."""

from __future__ import annotations

from typing import Dict

from modules.file_processor import FileProcessor, format_bytes, sanitize_filename


def test_sanitize_filename_removes_traversal_and_unsafe_chars() -> None:
    assert sanitize_filename("../../etc/passwd.txt") == "passwd.txt"
    assert sanitize_filename("my report (final) #2.pdf") == "my_report__final___2.pdf"
    assert sanitize_filename("   ") == "unnamed_file"


def test_format_bytes_human_readable() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1024) == "1.00 KB"
    assert format_bytes(1024 * 1024) == "1.00 MB"


def test_validate_supported_files(sample_payloads: Dict[str, bytes]) -> None:
    processor = FileProcessor(max_file_size_bytes=5 * 1024 * 1024)
    for ext, payload in sample_payloads.items():
        res = processor.validate_file(f"sample.{ext}", payload)
        assert res.is_valid, f"Expected .{ext} to be valid, got errors: {res.errors}"
        assert res.extension == ext
        assert res.file_size == len(payload)


def test_validate_rejects_unsupported_extension() -> None:
    processor = FileProcessor()
    res = processor.validate_file("malware.exe", b"MZ\x90\x00")
    assert not res.is_valid
    assert any("Unsupported file type" in e for e in res.errors)


def test_validate_rejects_empty_and_oversized_file() -> None:
    processor = FileProcessor(max_file_size_bytes=100)
    empty_res = processor.validate_file("empty.txt", b"")
    assert not empty_res.is_valid
    assert any("empty" in e.lower() for e in empty_res.errors)

    big_res = processor.validate_file("big.txt", b"x" * 200)
    assert not big_res.is_valid
    assert any("exceeds" in e.lower() for e in big_res.errors)


def test_validate_rejects_spoofed_magic_bytes() -> None:
    processor = FileProcessor()
    res = processor.validate_file("fake.pdf", b"not actually a pdf file")
    assert not res.is_valid
    assert any("signature" in e.lower() for e in res.errors)


def test_process_image_extracts_dimensions(sample_payloads: Dict[str, bytes]) -> None:
    processor = FileProcessor()
    res = processor.process_file("f-img", "diagram.png", sample_payloads["png"])
    assert res.status == "COMPLETED"
    assert res.metadata["width"] == 640
    assert res.metadata["height"] == 480
    assert res.metadata["image_format"] == "PNG"
    assert res.metadata["simulated"] is True


def test_process_pdf_extracts_page_count(sample_payloads: Dict[str, bytes]) -> None:
    processor = FileProcessor()
    res = processor.process_file("f-pdf", "spec.pdf", sample_payloads["pdf"])
    assert res.status == "COMPLETED"
    assert res.metadata["page_count"] == 2
    assert res.metadata["sha256_checksum"]


def test_process_text_csv_docx_zip(sample_payloads: Dict[str, bytes]) -> None:
    processor = FileProcessor()

    txt_res = processor.process_file("f-txt", "notes.txt", sample_payloads["txt"])
    assert txt_res.status == "COMPLETED"
    assert txt_res.metadata["line_count"] == 3
    assert txt_res.metadata["word_count"] > 5

    csv_res = processor.process_file("f-csv", "metrics.csv", sample_payloads["csv"])
    assert csv_res.status == "COMPLETED"
    assert csv_res.metadata["row_count"] == 3
    assert csv_res.metadata["column_count"] == 3
    assert csv_res.metadata["columns"] == ["id", "service", "cost"]

    docx_res = processor.process_file("f-docx", "plan.docx", sample_payloads["docx"])
    assert docx_res.status == "COMPLETED"
    assert docx_res.metadata["paragraph_count"] >= 3
    assert docx_res.metadata["word_count"] > 10

    zip_res = processor.process_file("f-zip", "bundle.zip", sample_payloads["zip"])
    assert zip_res.status == "COMPLETED"
    assert zip_res.metadata["archive_file_count"] == 2
    assert zip_res.metadata["uncompressed_size_bytes"] > 0


def test_process_corrupted_zip_marks_failed() -> None:
    processor = FileProcessor()
    res = processor.process_file("f-bad", "corrupt.zip", b"PK\x03\x04broken-bytes")
    assert res.status == "FAILED"
    assert res.error_message
