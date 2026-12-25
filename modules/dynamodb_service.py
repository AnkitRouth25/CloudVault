"""Amazon DynamoDB metadata service with dual-mode support (AWS Cloud & Local SQLite)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional

from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from modules.config import AppConfig
from modules.local_storage import LocalStorageEngine
from modules.logger import get_logger
from modules.models import ActivityLog, FileRecord, ShareLink, utc_now_iso

logger = get_logger("dynamodb_service")


class DynamoDBServiceError(Exception):
    """Raised when a DynamoDB metadata operation fails."""


def _to_dynamodb(value: Any) -> Any:
    """Recursively convert floats to Decimal for DynamoDB compatibility."""
    if isinstance(value, bool):
        return value
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {str(k): _to_dynamodb(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_to_dynamodb(v) for v in value]
    return value


def _from_dynamodb(value: Any) -> Any:
    """Recursively convert DynamoDB Decimal values back to int/float."""
    if isinstance(value, Decimal):
        if value % 1 == 0:
            return int(value)
        return float(value)
    if isinstance(value, dict):
        return {k: _from_dynamodb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_dynamodb(v) for v in value]
    return value


class DynamoDBService:
    """Handles file metadata, activity audit logs, and share links."""

    def __init__(
        self,
        config: AppConfig,
        local_engine: Optional[LocalStorageEngine] = None,
        dynamodb_resource: Optional[Any] = None,
    ) -> None:
        self.config = config
        self.local_engine = local_engine or LocalStorageEngine(config.local_data_path)
        self._resource = dynamodb_resource

    @property
    def resource(self) -> Any:
        if self._resource is None:
            session = self.config.create_boto3_session()
            self._resource = session.resource("dynamodb")
        return self._resource

    @property
    def files_table(self) -> Any:
        return self.resource.Table(self.config.dynamodb_table_name)

    @property
    def activities_table(self) -> Any:
        return self.resource.Table(self.config.dynamodb_activities_table)

    @property
    def shares_table(self) -> Any:
        return self.resource.Table(self.config.dynamodb_shares_table)

    # ------------------------------------------------------------------
    # File Metadata CRUD
    # ------------------------------------------------------------------
    def put_file_metadata(self, record: FileRecord) -> FileRecord:
        if self.config.is_local_mode:
            self.local_engine.put_file(record)
            logger.info("[LOCAL SIMULATION] Saved file metadata %s", record.file_id)
            return record

        try:
            self.files_table.put_item(Item=_to_dynamodb(record.to_dict()))
            logger.info("Saved file metadata %s to DynamoDB table %s", record.file_id, self.config.dynamodb_table_name)
            return record
        except NoCredentialsError as exc:
            raise DynamoDBServiceError("AWS credentials not found.") from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("DynamoDB put_item failed for %s: %s", record.file_id, exc)
            raise DynamoDBServiceError(f"Failed to save metadata to DynamoDB: {exc}") from exc

    def get_file_metadata(self, file_id: str) -> Optional[FileRecord]:
        if self.config.is_local_mode:
            return self.local_engine.get_file(file_id)

        try:
            response = self.files_table.get_item(Key={"file_id": file_id})
            item = response.get("Item")
            if not item:
                return None
            return FileRecord.from_dict(_from_dynamodb(item))
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.error("DynamoDB get_item failed for %s: %s", file_id, exc)
            raise DynamoDBServiceError(f"Failed to fetch file metadata: {exc}") from exc

    def list_files(self) -> List[FileRecord]:
        if self.config.is_local_mode:
            return self.local_engine.list_files()

        try:
            items: List[Dict[str, Any]] = []
            response = self.files_table.scan()
            items.extend(response.get("Items", []))
            while "LastEvaluatedKey" in response:
                response = self.files_table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
                items.extend(response.get("Items", []))
            records = [FileRecord.from_dict(_from_dynamodb(item)) for item in items]
            records.sort(key=lambda r: r.upload_timestamp, reverse=True)
            return records
        except NoCredentialsError as exc:
            raise DynamoDBServiceError("AWS credentials not found.") from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("DynamoDB scan failed: %s", exc)
            raise DynamoDBServiceError(f"Failed to list files from DynamoDB: {exc}") from exc

    def update_file_metadata(
        self,
        file_id: str,
        description: Optional[str] = None,
        tags: Optional[List[str]] = None,
        file_name: Optional[str] = None,
    ) -> Optional[FileRecord]:
        updates: Dict[str, Any] = {}
        if description is not None:
            updates["description"] = description
        if tags is not None:
            updates["tags"] = tags
        if file_name is not None:
            updates["file_name"] = file_name
        if not updates:
            return self.get_file_metadata(file_id)

        if self.config.is_local_mode:
            return self.local_engine.update_file(file_id, updates)

        updates["updated_timestamp"] = utc_now_iso()
        expr_parts: List[str] = []
        attr_names: Dict[str, str] = {}
        attr_values: Dict[str, Any] = {}
        for idx, (key, val) in enumerate(updates.items()):
            name_placeholder = f"#k{idx}"
            val_placeholder = f":v{idx}"
            attr_names[name_placeholder] = key
            attr_values[val_placeholder] = _to_dynamodb(val)
            expr_parts.append(f"{name_placeholder} = {val_placeholder}")

        try:
            response = self.files_table.update_item(
                Key={"file_id": file_id},
                UpdateExpression="SET " + ", ".join(expr_parts),
                ExpressionAttributeNames=attr_names,
                ExpressionAttributeValues=attr_values,
                ReturnValues="ALL_NEW",
            )
            attrs = response.get("Attributes")
            return FileRecord.from_dict(_from_dynamodb(attrs)) if attrs else None
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.error("DynamoDB update_item failed for %s: %s", file_id, exc)
            raise DynamoDBServiceError(f"Failed to update file metadata: {exc}") from exc

    def update_processing_result(
        self,
        file_id: str,
        status: str,
        processing_metadata: Dict[str, Any],
    ) -> Optional[FileRecord]:
        if self.config.is_local_mode:
            return self.local_engine.update_file(
                file_id,
                {
                    "processing_status": status,
                    "processing_metadata": processing_metadata,
                },
            )

        try:
            response = self.files_table.update_item(
                Key={"file_id": file_id},
                UpdateExpression=(
                    "SET processing_status = :st, "
                    "processing_metadata = :pm, "
                    "updated_timestamp = :ts"
                ),
                ExpressionAttributeValues={
                    ":st": status,
                    ":pm": _to_dynamodb(processing_metadata),
                    ":ts": utc_now_iso(),
                },
                ReturnValues="ALL_NEW",
            )
            attrs = response.get("Attributes")
            return FileRecord.from_dict(_from_dynamodb(attrs)) if attrs else None
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.error("DynamoDB processing update failed for %s: %s", file_id, exc)
            raise DynamoDBServiceError(f"Failed to update processing status: {exc}") from exc

    def increment_download_count(self, file_id: str) -> None:
        if self.config.is_local_mode:
            self.local_engine.increment_download_count(file_id)
            return

        try:
            self.files_table.update_item(
                Key={"file_id": file_id},
                UpdateExpression="SET download_count = if_not_exists(download_count, :zero) + :inc, updated_timestamp = :ts",
                ExpressionAttributeValues={
                    ":zero": 0,
                    ":inc": 1,
                    ":ts": utc_now_iso(),
                },
            )
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.warning("Failed to increment download count for %s: %s", file_id, exc)

    def delete_file_metadata(self, file_id: str) -> bool:
        if self.config.is_local_mode:
            return self.local_engine.delete_file(file_id)

        try:
            self.files_table.delete_item(Key={"file_id": file_id})
            logger.info("Deleted metadata %s from DynamoDB", file_id)
            return True
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.error("DynamoDB delete_item failed for %s: %s", file_id, exc)
            raise DynamoDBServiceError(f"Failed to delete file metadata: {exc}") from exc

    # ------------------------------------------------------------------
    # Activity Logs
    # ------------------------------------------------------------------
    def log_activity(
        self,
        file_id: str,
        file_name: str,
        action: str,
        status: str,
        details: str,
    ) -> ActivityLog:
        activity = ActivityLog(
            activity_id=f"act-{uuid.uuid4().hex[:12]}",
            file_id=file_id,
            file_name=file_name,
            action=action,
            status=status,
            details=details,
            mode=self.config.app_mode,
        )
        if self.config.is_local_mode:
            self.local_engine.add_activity(activity)
            return activity

        try:
            self.activities_table.put_item(Item=_to_dynamodb(activity.to_dict()))
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            # Activity logging should not crash primary workflows
            logger.warning("Failed to persist activity to DynamoDB: %s", exc)
        return activity

    def get_recent_activities(self, limit: int = 30) -> List[ActivityLog]:
        if self.config.is_local_mode:
            return self.local_engine.list_activities(limit=limit)

        try:
            response = self.activities_table.scan()
            items = [_from_dynamodb(i) for i in response.get("Items", [])]
            logs = [
                ActivityLog(
                    activity_id=str(i.get("activity_id", "")),
                    file_id=str(i.get("file_id", "")),
                    file_name=str(i.get("file_name", "")),
                    action=str(i.get("action", "")),
                    status=str(i.get("status", "")),
                    details=str(i.get("details", "")),
                    timestamp=str(i.get("timestamp", "")),
                    mode=str(i.get("mode", "aws")),
                )
                for i in items
            ]
            logs.sort(key=lambda a: a.timestamp, reverse=True)
            return logs[:limit]
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.warning("Failed to fetch DynamoDB activities: %s", exc)
            return []

    # ------------------------------------------------------------------
    # Share Links
    # ------------------------------------------------------------------
    def save_share_link(self, share: ShareLink) -> ShareLink:
        if self.config.is_local_mode:
            self.local_engine.put_share_link(share)
            return share

        try:
            item = share.to_dict()
            try:
                item["expires_at_epoch"] = int(datetime.fromisoformat(share.expires_at).timestamp())
            except ValueError:
                pass
            self.shares_table.put_item(Item=_to_dynamodb(item))
            return share
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.warning("Failed to save share link in DynamoDB: %s", exc)
            return share

    def list_share_links(self) -> List[ShareLink]:
        if self.config.is_local_mode:
            return self.local_engine.list_share_links()

        try:
            response = self.shares_table.scan()
            items = [_from_dynamodb(i) for i in response.get("Items", [])]
            links = [
                ShareLink(
                    share_id=str(i.get("share_id", "")),
                    file_id=str(i.get("file_id", "")),
                    file_name=str(i.get("file_name", "")),
                    url=str(i.get("url", "")),
                    token=str(i.get("token", "")),
                    created_at=str(i.get("created_at", "")),
                    expires_at=str(i.get("expires_at", "")),
                    expiry_seconds=int(i.get("expiry_seconds", 3600)),
                    mode=str(i.get("mode", "aws")),
                    revoked=bool(i.get("revoked", False)),
                )
                for i in items
            ]
            links.sort(key=lambda s: s.created_at, reverse=True)
            return links
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.warning("Failed to list DynamoDB share links: %s", exc)
            return []

    def revoke_share_link(self, share_id: str) -> bool:
        if self.config.is_local_mode:
            return self.local_engine.revoke_share_link(share_id)

        try:
            self.shares_table.update_item(
                Key={"share_id": share_id},
                UpdateExpression="SET revoked = :r",
                ExpressionAttributeValues={":r": True},
            )
            return True
        except (ClientError, BotoCoreError, NoCredentialsError) as exc:
            logger.warning("Failed to revoke share link %s: %s", share_id, exc)
            return False

    def check_connection(self) -> Dict[str, Any]:
        if self.config.is_local_mode:
            return {
                "ok": True,
                "simulated": True,
                "service": "Amazon DynamoDB (SQLite Simulation)",
                "message": f"Local SQLite database active at {self.local_engine.db_path}",
            }

        try:
            status = self.files_table.table_status
            return {
                "ok": status == "ACTIVE",
                "simulated": False,
                "service": "Amazon DynamoDB",
                "message": f"Table '{self.config.dynamodb_table_name}' status: {status}.",
            }
        except NoCredentialsError:
            return {
                "ok": False,
                "simulated": False,
                "service": "Amazon DynamoDB",
                "message": "No AWS credentials detected.",
            }
        except (ClientError, BotoCoreError) as exc:
            return {
                "ok": False,
                "simulated": False,
                "service": "Amazon DynamoDB",
                "message": f"DynamoDB check failed: {exc}",
            }
