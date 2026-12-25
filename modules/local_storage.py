"""Local Demo Mode persistence engine (SQLite + local filesystem bucket).

Simulates AWS S3 object storage and AWS DynamoDB tables so users can run,
test, and demonstrate CloudVault end-to-end without requiring AWS credentials.
All records explicitly tag `mode = 'local'` so simulated operations are never
misrepresented as live AWS cloud operations.
"""

from __future__ import annotations

import io
import json
import shutil
import sqlite3
import uuid
import zipfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from PIL import Image, ImageDraw

from modules.file_processor import FileProcessor, compute_sha256
from modules.logger import get_logger
from modules.models import ActivityLog, FileRecord, ShareLink, utc_now_iso

logger = get_logger("local_storage")


class LocalStorageEngine:
    """Manages local SQLite metadata tables and local S3 bucket directory."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.bucket_dir = self.base_dir / "s3_bucket"
        self.db_path = self.base_dir / "cloudvault.db"
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.bucket_dir.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS files (
                    file_id TEXT PRIMARY KEY,
                    file_name TEXT NOT NULL,
                    original_name TEXT NOT NULL,
                    file_extension TEXT NOT NULL,
                    file_category TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    s3_key TEXT NOT NULL,
                    s3_bucket TEXT NOT NULL,
                    upload_timestamp TEXT NOT NULL,
                    updated_timestamp TEXT NOT NULL,
                    processing_status TEXT NOT NULL,
                    processing_metadata TEXT NOT NULL,
                    tags TEXT NOT NULL,
                    description TEXT NOT NULL,
                    checksum_sha256 TEXT NOT NULL,
                    storage_mode TEXT NOT NULL,
                    download_count INTEGER NOT NULL DEFAULT 0,
                    folder TEXT NOT NULL DEFAULT 'uploads'
                );

                CREATE TABLE IF NOT EXISTS activities (
                    activity_id TEXT PRIMARY KEY,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    action TEXT NOT NULL,
                    status TEXT NOT NULL,
                    details TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    mode TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS share_links (
                    share_id TEXT PRIMARY KEY,
                    file_id TEXT NOT NULL,
                    file_name TEXT NOT NULL,
                    url TEXT NOT NULL,
                    token TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    expiry_seconds INTEGER NOT NULL,
                    mode TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0
                );
                """
            )

    # ------------------------------------------------------------------
    # Object storage operations (Simulated S3)
    # ------------------------------------------------------------------
    def _resolve_object_path(self, s3_key: str) -> Path:
        normalized = Path(s3_key.lstrip("/"))
        resolved = (self.bucket_dir / normalized).resolve()
        bucket_root = self.bucket_dir.resolve()
        if bucket_root not in resolved.parents and resolved != bucket_root:
            raise ValueError("Invalid S3 object key path traversal detected.")
        return resolved

    def put_object(self, s3_key: str, data: bytes) -> Path:
        target = self._resolve_object_path(s3_key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def get_object(self, s3_key: str) -> bytes:
        target = self._resolve_object_path(s3_key)
        if not target.exists():
            raise FileNotFoundError(f"Simulated S3 object not found: {s3_key}")
        return target.read_bytes()

    def delete_object(self, s3_key: str) -> bool:
        target = self._resolve_object_path(s3_key)
        if target.exists():
            target.unlink()
            return True
        return False

    def object_exists(self, s3_key: str) -> bool:
        return self._resolve_object_path(s3_key).exists()

    def list_objects(self, prefix: str = "") -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if not self.bucket_dir.exists():
            return results
        for path in self.bucket_dir.rglob("*"):
            if path.is_file():
                rel = path.relative_to(self.bucket_dir).as_posix()
                if prefix and not rel.startswith(prefix):
                    continue
                stat = path.stat()
                results.append(
                    {
                        "Key": rel,
                        "Size": stat.st_size,
                        "LastModified": datetime.fromtimestamp(
                            stat.st_mtime, tz=timezone.utc
                        ).isoformat(),
                    }
                )
        return results

    # ------------------------------------------------------------------
    # Metadata table operations (Simulated DynamoDB)
    # ------------------------------------------------------------------
    def put_file(self, record: FileRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO files (
                    file_id, file_name, original_name, file_extension, file_category,
                    mime_type, file_size, s3_key, s3_bucket, upload_timestamp,
                    updated_timestamp, processing_status, processing_metadata,
                    tags, description, checksum_sha256, storage_mode,
                    download_count, folder
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.file_id,
                    record.file_name,
                    record.original_name,
                    record.file_extension,
                    record.file_category,
                    record.mime_type,
                    record.file_size,
                    record.s3_key,
                    record.s3_bucket,
                    record.upload_timestamp,
                    record.updated_timestamp,
                    record.processing_status,
                    json.dumps(record.processing_metadata),
                    json.dumps(record.tags),
                    record.description,
                    record.checksum_sha256,
                    record.storage_mode,
                    record.download_count,
                    record.folder,
                ),
            )

    def get_file(self, file_id: str) -> Optional[FileRecord]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM files WHERE file_id = ?", (file_id,)
            ).fetchone()
        return self._row_to_file(row) if row else None

    def list_files(self) -> List[FileRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM files ORDER BY upload_timestamp DESC"
            ).fetchall()
        return [self._row_to_file(r) for r in rows]

    def update_file(self, file_id: str, updates: Dict[str, Any]) -> Optional[FileRecord]:
        existing = self.get_file(file_id)
        if not existing:
            return None
        data = existing.to_dict()
        data.update(updates)
        data["updated_timestamp"] = utc_now_iso()
        updated = FileRecord.from_dict(data)
        self.put_file(updated)
        return updated

    def delete_file(self, file_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute("DELETE FROM files WHERE file_id = ?", (file_id,))
            conn.execute("UPDATE share_links SET revoked = 1 WHERE file_id = ?", (file_id,))
            return cursor.rowcount > 0

    def increment_download_count(self, file_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE files SET download_count = download_count + 1, updated_timestamp = ? WHERE file_id = ?",
                (utc_now_iso(), file_id),
            )

    # ------------------------------------------------------------------
    # Activity log operations
    # ------------------------------------------------------------------
    def add_activity(self, activity: ActivityLog) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO activities (
                    activity_id, file_id, file_name, action, status, details, timestamp, mode
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    activity.activity_id,
                    activity.file_id,
                    activity.file_name,
                    activity.action,
                    activity.status,
                    activity.details,
                    activity.timestamp,
                    activity.mode,
                ),
            )

    def list_activities(self, limit: int = 50) -> List[ActivityLog]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM activities ORDER BY timestamp DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            ActivityLog(
                activity_id=r["activity_id"],
                file_id=r["file_id"],
                file_name=r["file_name"],
                action=r["action"],
                status=r["status"],
                details=r["details"],
                timestamp=r["timestamp"],
                mode=r["mode"],
            )
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Share link operations
    # ------------------------------------------------------------------
    def put_share_link(self, share: ShareLink) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO share_links (
                    share_id, file_id, file_name, url, token,
                    created_at, expires_at, expiry_seconds, mode, revoked
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    share.share_id,
                    share.file_id,
                    share.file_name,
                    share.url,
                    share.token,
                    share.created_at,
                    share.expires_at,
                    share.expiry_seconds,
                    share.mode,
                    1 if share.revoked else 0,
                ),
            )

    def list_share_links(self) -> List[ShareLink]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM share_links ORDER BY created_at DESC"
            ).fetchall()
        return [
            ShareLink(
                share_id=r["share_id"],
                file_id=r["file_id"],
                file_name=r["file_name"],
                url=r["url"],
                token=r["token"],
                created_at=r["created_at"],
                expires_at=r["expires_at"],
                expiry_seconds=int(r["expiry_seconds"]),
                mode=r["mode"],
                revoked=bool(r["revoked"]),
            )
            for r in rows
        ]

    def revoke_share_link(self, share_id: str) -> bool:
        with self._connect() as conn:
            cursor = conn.execute(
                "UPDATE share_links SET revoked = 1 WHERE share_id = ?", (share_id,)
            )
            return cursor.rowcount > 0

    def reset_all(self) -> None:
        """Clear all local simulated files, metadata, shares, and activities."""
        if self.bucket_dir.exists():
            shutil.rmtree(self.bucket_dir)
        self.bucket_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(
                """
                DELETE FROM files;
                DELETE FROM activities;
                DELETE FROM share_links;
                """
            )
        logger.info("Cleared all local demo storage data.")

    def seed_demo_data(self) -> int:
        """Populate realistic demo files across supported types for instant evaluation."""
        processor = FileProcessor()
        now = datetime.now(timezone.utc)
        samples = self._build_sample_files()
        created = 0

        for idx, sample in enumerate(samples):
            file_id = f"demo-{uuid.uuid4().hex[:10]}"
            s3_key = f"uploads/{file_id}/{sample['name']}"
            ts = (now - timedelta(days=len(samples) - idx, hours=idx * 3)).replace(
                microsecond=0
            ).isoformat()
            file_bytes: bytes = sample["bytes"]
            self.put_object(s3_key, file_bytes)

            validation = processor.validate_file(sample["name"], file_bytes)
            proc_result = processor.process_file(
                file_id=file_id,
                filename=validation.sanitized_name,
                file_bytes=file_bytes,
                processor_mode="local",
            )

            record = FileRecord(
                file_id=file_id,
                file_name=validation.sanitized_name,
                original_name=sample["name"],
                file_extension=validation.extension,
                file_category=validation.category,
                mime_type=validation.mime_type,
                file_size=len(file_bytes),
                s3_key=s3_key,
                s3_bucket="local-simulated-s3-bucket",
                upload_timestamp=ts,
                updated_timestamp=ts,
                processing_status=proc_result.status,
                processing_metadata=proc_result.metadata,
                tags=sample["tags"],
                description=sample["description"],
                checksum_sha256=compute_sha256(file_bytes),
                storage_mode="local",
                download_count=sample["downloads"],
                folder="uploads",
            )
            self.put_file(record)
            self.add_activity(
                ActivityLog(
                    activity_id=f"act-{uuid.uuid4().hex[:10]}",
                    file_id=file_id,
                    file_name=record.file_name,
                    action="UPLOAD",
                    status="SIMULATED",
                    details="[LOCAL SIMULATION] Uploaded to local S3 store and processed via simulated Lambda.",
                    timestamp=ts,
                    mode="local",
                )
            )
            created += 1

        logger.info("Seeded %d realistic demo files into local storage.", created)
        return created

    @staticmethod
    def _build_sample_files() -> List[Dict[str, Any]]:
        """Generate genuine valid binary payloads for PDF, PNG, CSV, TXT, DOCX, ZIP."""
        samples: List[Dict[str, Any]] = []

        # 1. Valid PNG image (network diagram)
        img = Image.new("RGB", (1280, 720), color=(248, 250, 252))
        draw = ImageDraw.Draw(img)
        draw.rectangle([56, 56, 1224, 664], outline=(203, 213, 225), width=4)
        draw.rectangle([120, 210, 410, 430], fill=(255, 255, 255), outline=(37, 99, 235), width=3)
        draw.rectangle([490, 210, 780, 430], fill=(255, 255, 255), outline=(13, 148, 136), width=3)
        draw.rectangle([860, 210, 1150, 430], fill=(255, 255, 255), outline=(71, 85, 105), width=3)
        img_buf = io.BytesIO()
        img.save(img_buf, format="PNG")
        samples.append(
            {
                "name": "campus_network_topology.png",
                "bytes": img_buf.getvalue(),
                "tags": ["networking", "diagram", "lab"],
                "description": "Subnet and routing diagram for lab assignment.",
                "downloads": 5,
            }
        )

        # 2. Valid CSV dataset
        csv_content = (
            "month,service,region,requests,storage_gb,cost_usd\n"
            "2026-10,S3,us-east-1,12500,2.4,0.00\n"
            "2026-10,Lambda,us-east-1,18400,0.0,0.00\n"
            "2026-10,DynamoDB,us-east-1,45200,0.8,0.00\n"
            "2026-11,S3,us-east-1,14100,2.9,0.00\n"
            "2026-11,API Gateway,us-east-1,9800,0.0,0.00\n"
            "2026-11,CloudWatch,us-east-1,6200,0.3,0.00\n"
        ).encode("utf-8")
        samples.append(
            {
                "name": "aws_billing_summary_q4.csv",
                "bytes": csv_content,
                "tags": ["billing", "aws", "csv"],
                "description": "Monthly AWS Free Tier usage and billing export.",
                "downloads": 8,
            }
        )

        # 3. Valid TXT notes
        txt_content = (
            "BACKEND DEPLOYMENT NOTES\n"
            "========================\n\n"
            "1. S3 Configuration:\n"
            "   - Keep Block Public Access enabled on all buckets.\n"
            "   - Enforce AES-256 server-side encryption on uploads.\n"
            "   - Issue temporary presigned URLs for downloads.\n\n"
            "2. IAM Permissions:\n"
            "   - Scope Lambda role strictly to project bucket and DynamoDB ARNs.\n"
            "   - Never commit .env files or static AWS access keys.\n"
        ).encode("utf-8")
        samples.append(
            {
                "name": "backend_deployment_notes.txt",
                "bytes": txt_content,
                "tags": ["notes", "iam", "ops"],
                "description": "Deployment checklist and IAM policy notes.",
                "downloads": 3,
            }
        )

        # 4. Valid minimal multi-page PDF
        pdf_bytes = _generate_sample_pdf()
        samples.append(
            {
                "name": "dbms_project_report.pdf",
                "bytes": pdf_bytes,
                "tags": ["report", "academic", "pdf"],
                "description": "Final semester project documentation and schema notes.",
                "downloads": 11,
            }
        )

        # 5. Valid DOCX (OpenXML ZIP structure)
        docx_bytes = _generate_sample_docx()
        samples.append(
            {
                "name": "release_checklist.docx",
                "bytes": docx_bytes,
                "tags": ["release", "docs"],
                "description": "Pre-release verification checklist for stack deployment.",
                "downloads": 4,
            }
        )

        # 6. Valid ZIP archive
        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("README.txt", "Lambda deployment package scripts.\n" * 20)
            zf.writestr("config/policy.json", json.dumps({"Version": "2012-10-17", "Statement": []}, indent=2))
            zf.writestr("scripts/healthcheck.py", "print('OK')\n")
        samples.append(
            {
                "name": "deployment_scripts_v2.zip",
                "bytes": zip_buf.getvalue(),
                "tags": ["scripts", "archive"],
                "description": "Packaged deployment scripts and IAM policy templates.",
                "downloads": 2,
            }
        )

        return samples

    @staticmethod
    def _row_to_file(row: sqlite3.Row) -> FileRecord:
        return FileRecord(
            file_id=row["file_id"],
            file_name=row["file_name"],
            original_name=row["original_name"],
            file_extension=row["file_extension"],
            file_category=row["file_category"],
            mime_type=row["mime_type"],
            file_size=int(row["file_size"]),
            s3_key=row["s3_key"],
            s3_bucket=row["s3_bucket"],
            upload_timestamp=row["upload_timestamp"],
            updated_timestamp=row["updated_timestamp"],
            processing_status=row["processing_status"],
            processing_metadata=json.loads(row["processing_metadata"] or "{}"),
            tags=json.loads(row["tags"] or "[]"),
            description=row["description"],
            checksum_sha256=row["checksum_sha256"],
            storage_mode=row["storage_mode"],
            download_count=int(row["download_count"]),
            folder=row["folder"],
        )


def _generate_sample_pdf() -> bytes:
    """Create a valid 2-page PDF using PyMuPDF if available, else minimal raw PDF."""
    try:
        import pymupdf  # type: ignore

        doc = pymupdf.open()
        page1 = doc.new_page()
        page1.insert_text(
            (72, 72),
            "CloudVault System Architecture Specification\n\n"
            "Page 1: Serverless Event-Driven Storage Pipeline\n"
            "Files uploaded to Amazon S3 trigger AWS Lambda via S3 Event Notifications.\n"
            "Extracted metadata is persisted to Amazon DynamoDB for instant search.",
            fontsize=12,
        )
        page2 = doc.new_page()
        page2.insert_text(
            (72, 72),
            "Page 2: Security & Presigned URL Sharing\n\n"
            "All S3 objects remain strictly private with AES-256 encryption.\n"
            "Temporary downloads are granted using time-limited presigned URLs.",
            fontsize=12,
        )
        doc.set_metadata({"title": "CloudVault Design Spec", "author": "CloudVault Architect"})
        return doc.tobytes()
    except Exception:
        return (
            b"%PDF-1.4\n"
            b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
            b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n"
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >> endobj\n"
            b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >> endobj\n"
            b"trailer << /Root 1 0 R >>\n%%EOF\n"
        )


def _generate_sample_docx() -> bytes:
    """Create a valid DOCX file using stdlib zipfile + OpenXML."""
    buf = io.BytesIO()
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        "<w:p><w:r><w:t>CloudVault AWS Deployment Checklist</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>1. Validate CloudFormation template syntax using aws cloudformation validate-template.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>2. Confirm S3 BlockPublicAccess is enabled and SSE-S3 encryption is active.</w:t></w:r></w:p>"
        "<w:p><w:r><w:t>3. Verify IAM least-privilege roles and test Lambda S3 event triggers.</w:t></w:r></w:p>"
        "</w:body>"
        "</w:document>"
    )
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)
    return buf.getvalue()
