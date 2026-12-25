"""Domain data models for CloudVault."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class ValidationResult:
    """Result of validating an uploaded file before storage."""

    is_valid: bool
    sanitized_name: str
    extension: str
    category: str
    mime_type: str
    file_size: int
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


@dataclass
class ProcessingResult:
    """Structured output returned by automated file processing (Lambda or local)."""

    file_id: str
    status: str  # PENDING | PROCESSING | COMPLETED | FAILED
    metadata: Dict[str, Any] = field(default_factory=dict)
    error_message: Optional[str] = None
    duration_ms: float = 0.0
    processor_mode: str = "local"  # local | aws_lambda
    request_id: str = ""
    processed_at: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FileRecord:
    """Represents a stored file and its metadata in DynamoDB / SQLite."""

    file_id: str
    file_name: str
    original_name: str
    file_extension: str
    file_category: str
    mime_type: str
    file_size: int
    s3_key: str
    s3_bucket: str
    upload_timestamp: str = field(default_factory=utc_now_iso)
    updated_timestamp: str = field(default_factory=utc_now_iso)
    processing_status: str = "PENDING"
    processing_metadata: Dict[str, Any] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    description: str = ""
    checksum_sha256: str = ""
    storage_mode: str = "local"
    download_count: int = 0
    folder: str = "uploads"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "FileRecord":
        return cls(
            file_id=str(data.get("file_id", "")),
            file_name=str(data.get("file_name", "")),
            original_name=str(data.get("original_name", data.get("file_name", ""))),
            file_extension=str(data.get("file_extension", "")).lower(),
            file_category=str(data.get("file_category", "Other")),
            mime_type=str(data.get("mime_type", "application/octet-stream")),
            file_size=int(data.get("file_size", 0)),
            s3_key=str(data.get("s3_key", "")),
            s3_bucket=str(data.get("s3_bucket", "")),
            upload_timestamp=str(data.get("upload_timestamp", utc_now_iso())),
            updated_timestamp=str(data.get("updated_timestamp", utc_now_iso())),
            processing_status=str(data.get("processing_status", "PENDING")),
            processing_metadata=dict(data.get("processing_metadata") or {}),
            tags=list(data.get("tags") or []),
            description=str(data.get("description", "")),
            checksum_sha256=str(data.get("checksum_sha256", "")),
            storage_mode=str(data.get("storage_mode", "local")),
            download_count=int(data.get("download_count", 0)),
            folder=str(data.get("folder", "uploads")),
        )


@dataclass
class ActivityLog:
    """Audit event recorded for uploads, downloads, processing, shares, and deletions."""

    activity_id: str
    file_id: str
    file_name: str
    action: str  # UPLOAD | DOWNLOAD | PROCESS | SHARE | UPDATE | DELETE | ERROR
    status: str  # SUCCESS | FAILED | SIMULATED
    details: str
    timestamp: str = field(default_factory=utc_now_iso)
    mode: str = "local"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ShareLink:
    """Represents a temporary presigned URL share record."""

    share_id: str
    file_id: str
    file_name: str
    url: str
    token: str
    created_at: str
    expires_at: str
    expiry_seconds: int
    mode: str = "local"
    revoked: bool = False

    def is_expired(self, now: Optional[datetime] = None) -> bool:
        current = now or datetime.now(timezone.utc)
        try:
            exp = datetime.fromisoformat(self.expires_at)
            if exp.tzinfo is None:
                exp = exp.replace(tzinfo=timezone.utc)
            return current >= exp
        except ValueError:
            return True

    @property
    def status_label(self) -> str:
        if self.revoked:
            return "REVOKED"
        if self.is_expired():
            return "EXPIRED"
        return "ACTIVE"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
