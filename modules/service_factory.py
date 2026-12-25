"""Service container and high-level CloudVault workflow orchestration."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from modules.api_service import APIService
from modules.config import AppConfig
from modules.dynamodb_service import DynamoDBService
from modules.file_processor import FileProcessor, compute_sha256
from modules.lambda_service import LambdaService
from modules.local_storage import LocalStorageEngine
from modules.logger import get_logger
from modules.models import FileRecord, ProcessingResult, ShareLink, utc_now_iso
from modules.s3_service import S3Service

logger = get_logger("service_factory")


@dataclass
class CloudVaultServices:
    """Bundled application services sharing one configuration."""

    config: AppConfig
    local_engine: LocalStorageEngine
    processor: FileProcessor
    s3: S3Service
    db: DynamoDBService
    lambda_svc: LambdaService
    api: APIService

    def upload_file_workflow(
        self,
        filename: str,
        file_bytes: bytes,
        tags: Optional[List[str]] = None,
        description: str = "",
        folder: str = "uploads",
        auto_process: bool = True,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Tuple[FileRecord, Optional[ProcessingResult]]:
        """Validate, upload to S3, persist metadata in DynamoDB, and trigger processing."""
        validation = self.processor.validate_file(
            filename=filename,
            file_bytes=file_bytes,
            max_size_bytes=self.config.max_file_size_bytes,
        )
        if not validation.is_valid:
            raise ValueError(" ".join(validation.errors))

        file_id = f"cv-{uuid.uuid4().hex[:12]}"
        clean_folder = folder.strip("/ ") or "uploads"
        s3_key = f"{clean_folder}/{file_id}/{validation.sanitized_name}"
        checksum = compute_sha256(file_bytes)

        # 1. Upload to S3 (or Local Simulated S3)
        upload_meta = self.s3.upload_file(
            file_bytes=file_bytes,
            s3_key=s3_key,
            content_type=validation.mime_type,
            metadata={"file_id": file_id, "original_name": validation.sanitized_name},
            progress_callback=progress_callback,
        )

        # 2. Store metadata record in DynamoDB (or Local SQLite)
        now = utc_now_iso()
        record = FileRecord(
            file_id=file_id,
            file_name=validation.sanitized_name,
            original_name=filename,
            file_extension=validation.extension,
            file_category=validation.category,
            mime_type=validation.mime_type,
            file_size=validation.file_size,
            s3_key=s3_key,
            s3_bucket=upload_meta["bucket"],
            upload_timestamp=now,
            updated_timestamp=now,
            processing_status="PENDING",
            processing_metadata={},
            tags=[t.strip() for t in (tags or []) if t.strip()],
            description=description.strip(),
            checksum_sha256=checksum,
            storage_mode=self.config.app_mode,
            download_count=0,
            folder=clean_folder,
        )
        self.db.put_file_metadata(record)

        mode_prefix = "[LOCAL SIMULATION] " if self.config.is_local_mode else ""
        self.db.log_activity(
            file_id=file_id,
            file_name=record.file_name,
            action="UPLOAD",
            status="SIMULATED" if self.config.is_local_mode else "SUCCESS",
            details=f"{mode_prefix}Uploaded to {record.s3_bucket}/{s3_key} ({validation.file_size} bytes).",
        )

        # 3. Trigger Automated File Processing
        proc_result: Optional[ProcessingResult] = None
        if auto_process:
            if self.config.is_local_mode:
                proc_result = self.lambda_svc.trigger_file_processing(record)
                refreshed = self.db.get_file_metadata(file_id)
                if refreshed:
                    record = refreshed
            else:
                # In AWS Cloud Mode, S3 Event Notification automatically invokes Lambda.
                # We also optionally allow explicit sync invocation if requested.
                try:
                    proc_result = self.lambda_svc.trigger_file_processing(
                        record, invocation_type="RequestResponse"
                    )
                    refreshed = self.db.get_file_metadata(file_id)
                    if refreshed:
                        record = refreshed
                except Exception as exc:
                    logger.warning(
                        "Direct Lambda invocation skipped/failed (S3 event trigger may still process asynchronously): %s",
                        exc,
                    )

        return record, proc_result

    def delete_file_workflow(self, file_id: str) -> bool:
        """Delete file object from S3 and metadata from DynamoDB."""
        record = self.db.get_file_metadata(file_id)
        if not record:
            return False

        self.s3.delete_file(record.s3_key)
        self.db.delete_file_metadata(file_id)

        mode_prefix = "[LOCAL SIMULATION] " if self.config.is_local_mode else ""
        self.db.log_activity(
            file_id=file_id,
            file_name=record.file_name,
            action="DELETE",
            status="SIMULATED" if self.config.is_local_mode else "SUCCESS",
            details=f"{mode_prefix}Deleted object {record.s3_key} and removed metadata record.",
        )
        return True

    def create_share_link_workflow(
        self,
        file_id: str,
        expiry_seconds: int = 3600,
    ) -> ShareLink:
        """Generate a temporary presigned URL and store share audit record."""
        record = self.db.get_file_metadata(file_id)
        if not record:
            raise ValueError(f"File '{file_id}' does not exist.")

        url, token, expires_at = self.s3.generate_presigned_url(
            s3_key=record.s3_key,
            file_name=record.file_name,
            expiration_seconds=expiry_seconds,
        )
        share = ShareLink(
            share_id=f"shr-{uuid.uuid4().hex[:10]}",
            file_id=record.file_id,
            file_name=record.file_name,
            url=url,
            token=token,
            created_at=utc_now_iso(),
            expires_at=expires_at,
            expiry_seconds=expiry_seconds,
            mode=self.config.app_mode,
            revoked=False,
        )
        self.db.save_share_link(share)

        mode_prefix = "[LOCAL SIMULATION] " if self.config.is_local_mode else ""
        self.db.log_activity(
            file_id=record.file_id,
            file_name=record.file_name,
            action="SHARE",
            status="SIMULATED" if self.config.is_local_mode else "SUCCESS",
            details=f"{mode_prefix}Created presigned share link valid for {expiry_seconds}s.",
        )
        return share

    def check_all_services(self) -> List[Dict[str, Any]]:
        """Run health checks across IAM/STS, S3, DynamoDB, Lambda, and API Gateway."""
        results: List[Dict[str, Any]] = []

        if self.config.is_local_mode:
            results.append(
                {
                    "ok": True,
                    "simulated": True,
                    "service": "AWS IAM / STS (Local Simulation)",
                    "message": "Running offline in Local Demo Mode. No AWS credentials required.",
                }
            )
        else:
            results.append(self._check_sts_identity())

        results.append(self.s3.check_connection())
        results.append(self.db.check_connection())
        results.append(self.lambda_svc.check_connection())
        results.append(self.api.check_connection())
        return results

    def _check_sts_identity(self) -> Dict[str, Any]:
        try:
            session = self.config.create_boto3_session()
            sts = session.client("sts")
            ident = sts.get_caller_identity()
            arn = ident.get("Arn", "unknown")
            account = ident.get("Account", "unknown")
            return {
                "ok": True,
                "simulated": False,
                "service": "AWS IAM / STS",
                "message": f"Authenticated as {arn} (Account: {account}).",
            }
        except NoCredentialsError:
            return {
                "ok": False,
                "simulated": False,
                "service": "AWS IAM / STS",
                "message": "No AWS credentials found. Set AWS_PROFILE or AWS env vars.",
            }
        except (ClientError, BotoCoreError) as exc:
            return {
                "ok": False,
                "simulated": False,
                "service": "AWS IAM / STS",
                "message": f"STS verification failed: {exc}",
            }


def build_services(config: AppConfig) -> CloudVaultServices:
    """Instantiate all CloudVault services wired to the given AppConfig."""
    local_engine = LocalStorageEngine(config.local_data_path)
    processor = FileProcessor(max_file_size_bytes=config.max_file_size_bytes)
    s3 = S3Service(config=config, local_engine=local_engine)
    db = DynamoDBService(config=config, local_engine=local_engine)
    lambda_svc = LambdaService(
        config=config,
        s3_service=s3,
        db_service=db,
        processor=processor,
    )
    api = APIService(
        config=config,
        s3_service=s3,
        db_service=db,
        lambda_service=lambda_svc,
    )
    return CloudVaultServices(
        config=config,
        local_engine=local_engine,
        processor=processor,
        s3=s3,
        db=db,
        lambda_svc=lambda_svc,
        api=api,
    )
