"""Amazon S3 storage service with dual-mode support (AWS Cloud & Local Demo)."""

from __future__ import annotations

import hashlib
import hmac
import io
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import quote

from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from modules.config import AppConfig
from modules.local_storage import LocalStorageEngine
from modules.logger import get_logger

logger = get_logger("s3_service")


class S3ServiceError(Exception):
    """Raised when an S3 storage operation fails."""


class S3Service:
    """Manages private object uploads, downloads, deletions, and presigned URLs."""

    def __init__(
        self,
        config: AppConfig,
        local_engine: Optional[LocalStorageEngine] = None,
        s3_client: Optional[Any] = None,
    ) -> None:
        self.config = config
        self.local_engine = local_engine or LocalStorageEngine(config.local_data_path)
        self._s3_client = s3_client

    @property
    def client(self) -> Any:
        if self._s3_client is None:
            session = self.config.create_boto3_session()
            self._s3_client = session.client("s3")
        return self._s3_client

    @property
    def bucket_name(self) -> str:
        if self.config.is_aws_mode:
            return self.config.s3_bucket_name
        return "local-simulated-s3-bucket"

    def upload_file(
        self,
        file_bytes: bytes,
        s3_key: str,
        content_type: str,
        metadata: Optional[Dict[str, str]] = None,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        """Upload file bytes privately with AES-256 server-side encryption."""
        total_bytes = len(file_bytes)

        if self.config.is_local_mode:
            # Simulate chunked upload progress for realistic UI feedback
            chunk_size = max(1, total_bytes // 4) if total_bytes > 0 else 1
            uploaded = 0
            while uploaded < total_bytes:
                uploaded = min(total_bytes, uploaded + chunk_size)
                if progress_callback:
                    progress_callback(uploaded, total_bytes)
            path = self.local_engine.put_object(s3_key, file_bytes)
            logger.info("[LOCAL SIMULATION] Stored object at %s (%d bytes)", s3_key, total_bytes)
            return {
                "bucket": self.bucket_name,
                "key": s3_key,
                "size": total_bytes,
                "encryption": "LOCAL_DISK_SIMULATED",
                "simulated": True,
                "local_path": str(path),
            }

        if not self.config.s3_bucket_name:
            raise S3ServiceError("S3_BUCKET_NAME is not configured for AWS Cloud Mode.")

        extra_args: Dict[str, Any] = {
            "ContentType": content_type,
            "ServerSideEncryption": "AES256",
        }
        if metadata:
            # S3 metadata values must be ASCII strings
            extra_args["Metadata"] = {
                str(k): str(v).encode("ascii", "ignore").decode("ascii")[:256]
                for k, v in metadata.items()
            }

        uploaded_so_far = 0

        def _boto_callback(bytes_transferred: int) -> None:
            nonlocal uploaded_so_far
            uploaded_so_far += bytes_transferred
            if progress_callback:
                progress_callback(min(uploaded_so_far, total_bytes), total_bytes)

        try:
            stream = io.BytesIO(file_bytes)
            self.client.upload_fileobj(
                Fileobj=stream,
                Bucket=self.config.s3_bucket_name,
                Key=s3_key,
                ExtraArgs=extra_args,
                Callback=_boto_callback if progress_callback else None,
            )
            if progress_callback:
                progress_callback(total_bytes, total_bytes)
            logger.info(
                "Uploaded s3://%s/%s (%d bytes, AES256)",
                self.config.s3_bucket_name,
                s3_key,
                total_bytes,
            )
            return {
                "bucket": self.config.s3_bucket_name,
                "key": s3_key,
                "size": total_bytes,
                "encryption": "AES256",
                "simulated": False,
            }
        except NoCredentialsError as exc:
            raise S3ServiceError(
                "AWS credentials not found. Configure AWS_PROFILE or environment variables."
            ) from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("S3 upload failed for key %s: %s", s3_key, exc)
            raise S3ServiceError(f"Failed to upload to S3: {exc}") from exc

    def download_file(self, s3_key: str) -> bytes:
        """Download raw bytes for a stored object."""
        if self.config.is_local_mode:
            try:
                return self.local_engine.get_object(s3_key)
            except FileNotFoundError as exc:
                raise S3ServiceError(str(exc)) from exc

        try:
            response = self.client.get_object(Bucket=self.config.s3_bucket_name, Key=s3_key)
            data = response["Body"].read()
            logger.info("Downloaded s3://%s/%s (%d bytes)", self.config.s3_bucket_name, s3_key, len(data))
            return data
        except NoCredentialsError as exc:
            raise S3ServiceError("AWS credentials not found.") from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("S3 download failed for key %s: %s", s3_key, exc)
            raise S3ServiceError(f"Failed to download from S3: {exc}") from exc

    def delete_file(self, s3_key: str) -> bool:
        """Delete an object from S3 (or local simulated store)."""
        if self.config.is_local_mode:
            deleted = self.local_engine.delete_object(s3_key)
            logger.info("[LOCAL SIMULATION] Deleted object %s (existed=%s)", s3_key, deleted)
            return deleted

        try:
            self.client.delete_object(Bucket=self.config.s3_bucket_name, Key=s3_key)
            logger.info("Deleted s3://%s/%s", self.config.s3_bucket_name, s3_key)
            return True
        except NoCredentialsError as exc:
            raise S3ServiceError("AWS credentials not found.") from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("S3 delete failed for key %s: %s", s3_key, exc)
            raise S3ServiceError(f"Failed to delete object from S3: {exc}") from exc

    def generate_presigned_url(
        self,
        s3_key: str,
        file_name: str,
        expiration_seconds: int = 3600,
    ) -> Tuple[str, str, str]:
        """Generate a temporary download URL without exposing credentials.

        Returns:
            Tuple of (url, token_or_signature, expires_at_iso)
        """
        expiry = max(60, min(int(expiration_seconds), 604800))
        expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expiry)).replace(
            microsecond=0
        )
        expires_iso = expires_at.isoformat()

        if self.config.is_local_mode:
            if not self.local_engine.object_exists(s3_key):
                raise S3ServiceError(f"Cannot share missing local object: {s3_key}")
            nonce = secrets.token_hex(8)
            payload = f"{s3_key}:{int(expires_at.timestamp())}:{nonce}".encode("utf-8")
            sig = hmac.new(b"cloudvault-local-demo-key", payload, hashlib.sha256).hexdigest()[:32]
            token = f"{nonce}.{sig}"
            encoded_key = quote(s3_key, safe="/")
            url = (
                f"local-demo://cloudvault/presigned/{encoded_key}"
                f"?X-CloudVault-Simulated=true"
                f"&X-CloudVault-Expires={int(expires_at.timestamp())}"
                f"&X-CloudVault-Token={token}"
            )
            logger.info("[LOCAL SIMULATION] Generated simulated presigned URL for %s (TTL=%ds)", s3_key, expiry)
            return url, token, expires_iso

        try:
            disposition = f'attachment; filename="{file_name}"'
            url = self.client.generate_presigned_url(
                ClientMethod="get_object",
                Params={
                    "Bucket": self.config.s3_bucket_name,
                    "Key": s3_key,
                    "ResponseContentDisposition": disposition,
                },
                ExpiresIn=expiry,
            )
            token = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
            logger.info(
                "Generated AWS S3 presigned URL for s3://%s/%s (TTL=%ds)",
                self.config.s3_bucket_name,
                s3_key,
                expiry,
            )
            return url, token, expires_iso
        except NoCredentialsError as exc:
            raise S3ServiceError("AWS credentials not found.") from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("Failed generating presigned URL for %s: %s", s3_key, exc)
            raise S3ServiceError(f"Failed to generate presigned URL: {exc}") from exc

    def list_objects(self, prefix: str = "uploads/") -> List[Dict[str, Any]]:
        """List objects under a prefix."""
        if self.config.is_local_mode:
            return self.local_engine.list_objects(prefix=prefix)

        try:
            paginator = self.client.get_paginator("list_objects_v2")
            items: List[Dict[str, Any]] = []
            for page in paginator.paginate(Bucket=self.config.s3_bucket_name, Prefix=prefix):
                for obj in page.get("Contents", []):
                    items.append(
                        {
                            "Key": obj["Key"],
                            "Size": obj["Size"],
                            "LastModified": obj["LastModified"].isoformat(),
                        }
                    )
            return items
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            raise S3ServiceError(f"Failed to list S3 objects: {exc}") from exc

    def check_connection(self) -> Dict[str, Any]:
        """Verify S3 bucket accessibility (or local store health)."""
        if self.config.is_local_mode:
            return {
                "ok": True,
                "simulated": True,
                "service": "Amazon S3 (Local Simulation)",
                "message": f"Local bucket ready at {self.local_engine.bucket_dir}",
            }

        if not self.config.s3_bucket_name:
            return {
                "ok": False,
                "simulated": False,
                "service": "Amazon S3",
                "message": "S3_BUCKET_NAME is not configured.",
            }
        try:
            self.client.head_bucket(Bucket=self.config.s3_bucket_name)
            return {
                "ok": True,
                "simulated": False,
                "service": "Amazon S3",
                "message": f"Connected to private bucket '{self.config.s3_bucket_name}'.",
            }
        except NoCredentialsError:
            return {
                "ok": False,
                "simulated": False,
                "service": "Amazon S3",
                "message": "No AWS credentials detected in environment or AWS profile.",
            }
        except (ClientError, BotoCoreError) as exc:
            return {
                "ok": False,
                "simulated": False,
                "service": "Amazon S3",
                "message": f"S3 connectivity check failed: {exc}",
            }
