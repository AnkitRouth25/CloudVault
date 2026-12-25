"""Configuration management for CloudVault (Local Demo Mode & AWS Cloud Mode)."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Set

import boto3
from dotenv import load_dotenv

# Load .env file if present without overriding explicit system env vars
load_dotenv(override=False)

ALLOWED_EXTENSIONS: Set[str] = {
    "pdf",
    "docx",
    "txt",
    "jpg",
    "jpeg",
    "png",
    "csv",
    "zip",
}

EXTENSION_TO_CATEGORY: Dict[str, str] = {
    "pdf": "Documents",
    "docx": "Documents",
    "txt": "Documents",
    "jpg": "Images",
    "jpeg": "Images",
    "png": "Images",
    "csv": "Data",
    "zip": "Archives",
}

EXTENSION_TO_MIME: Dict[str, str] = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
    "csv": "text/csv",
    "zip": "application/zip",
}

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass
class AppConfig:
    """Runtime configuration for CloudVault.

    AWS credentials are NEVER stored as hardcoded defaults. They are read
    exclusively from the environment or standard AWS credential providers
    (AWS_PROFILE, ~/.aws/credentials, IAM role).
    """

    app_mode: str = field(default_factory=lambda: os.getenv("APP_MODE", "local").strip().lower())
    aws_region: str = field(default_factory=lambda: os.getenv("AWS_REGION", "us-east-1").strip())
    aws_profile: Optional[str] = field(
        default_factory=lambda: os.getenv("AWS_PROFILE", "").strip() or None
    )
    s3_bucket_name: str = field(
        default_factory=lambda: os.getenv("S3_BUCKET_NAME", "").strip()
    )
    dynamodb_table_name: str = field(
        default_factory=lambda: os.getenv("DYNAMODB_TABLE_NAME", "CloudVaultFiles").strip()
    )
    dynamodb_activities_table: str = field(
        default_factory=lambda: os.getenv(
            "DYNAMODB_ACTIVITIES_TABLE", "CloudVaultActivities"
        ).strip()
    )
    dynamodb_shares_table: str = field(
        default_factory=lambda: os.getenv("DYNAMODB_SHARES_TABLE", "CloudVaultShares").strip()
    )
    lambda_function_name: str = field(
        default_factory=lambda: os.getenv(
            "LAMBDA_FUNCTION_NAME", "cloudvault-file-processor"
        ).strip()
    )
    api_gateway_url: str = field(
        default_factory=lambda: os.getenv("API_GATEWAY_URL", "").strip().rstrip("/")
    )
    api_gateway_api_key: str = field(
        default_factory=lambda: os.getenv("API_GATEWAY_API_KEY", "").strip()
    )
    max_file_size_mb: int = field(
        default_factory=lambda: _safe_int(os.getenv("MAX_FILE_SIZE_MB", "25"), 25)
    )
    storage_quota_mb: int = field(
        default_factory=lambda: _safe_int(os.getenv("STORAGE_QUOTA_MB", "500"), 500)
    )
    default_presigned_expiry: int = field(
        default_factory=lambda: _safe_int(
            os.getenv("DEFAULT_PRESIGNED_EXPIRY_SECONDS", "3600"), 3600
        )
    )
    local_data_dir: str = field(
        default_factory=lambda: os.getenv("LOCAL_DATA_DIR", str(PROJECT_ROOT / "local_data"))
    )
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").strip())

    def __post_init__(self) -> None:
        if self.app_mode not in {"local", "aws"}:
            self.app_mode = "local"
        self.max_file_size_mb = max(1, min(self.max_file_size_mb, 500))
        self.storage_quota_mb = max(10, self.storage_quota_mb)
        self.default_presigned_expiry = max(60, min(self.default_presigned_expiry, 604800))

    @property
    def is_aws_mode(self) -> bool:
        return self.app_mode == "aws"

    @property
    def is_local_mode(self) -> bool:
        return self.app_mode == "local"

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024

    @property
    def storage_quota_bytes(self) -> int:
        return self.storage_quota_mb * 1024 * 1024

    @property
    def local_data_path(self) -> Path:
        path = Path(self.local_data_dir)
        if not path.is_absolute():
            path = PROJECT_ROOT / path
        return path

    @property
    def mode_label(self) -> str:
        return "AWS Cloud Mode" if self.is_aws_mode else "Local Demo Mode (Simulated AWS)"

    def create_boto3_session(self) -> boto3.Session:
        """Create a boto3 Session using standard AWS credential resolution."""
        kwargs: Dict[str, str] = {"region_name": self.aws_region}
        if self.aws_profile:
            kwargs["profile_name"] = self.aws_profile
        return boto3.Session(**kwargs)

    def aws_configuration_issues(self) -> list[str]:
        """Return missing configuration fields needed for AWS Cloud Mode."""
        issues: list[str] = []
        if not self.aws_region:
            issues.append("AWS_REGION is not set.")
        if not self.s3_bucket_name:
            issues.append("S3_BUCKET_NAME is not set.")
        if not self.dynamodb_table_name:
            issues.append("DYNAMODB_TABLE_NAME is not set.")
        if not self.lambda_function_name:
            issues.append("LAMBDA_FUNCTION_NAME is not set.")
        return issues

    def to_env_snippet(self) -> str:
        """Generate a safe `.env` snippet excluding any secret keys."""
        lines = [
            f"APP_MODE={self.app_mode}",
            f"AWS_REGION={self.aws_region}",
            f"# AWS_PROFILE={self.aws_profile or 'default'}",
            f"S3_BUCKET_NAME={self.s3_bucket_name or 'your-cloudvault-bucket'}",
            f"DYNAMODB_TABLE_NAME={self.dynamodb_table_name}",
            f"DYNAMODB_ACTIVITIES_TABLE={self.dynamodb_activities_table}",
            f"DYNAMODB_SHARES_TABLE={self.dynamodb_shares_table}",
            f"LAMBDA_FUNCTION_NAME={self.lambda_function_name}",
            f"API_GATEWAY_URL={self.api_gateway_url}",
            f"MAX_FILE_SIZE_MB={self.max_file_size_mb}",
            f"STORAGE_QUOTA_MB={self.storage_quota_mb}",
            f"DEFAULT_PRESIGNED_EXPIRY_SECONDS={self.default_presigned_expiry}",
        ]
        return "\n".join(lines)


def _safe_int(value: str, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
