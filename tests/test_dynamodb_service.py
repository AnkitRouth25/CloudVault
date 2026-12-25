"""Unit tests for DynamoDBService (Local SQLite and mocked AWS DynamoDB)."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock

from modules.config import AppConfig
from modules.dynamodb_service import DynamoDBService, _from_dynamodb, _to_dynamodb
from modules.local_storage import LocalStorageEngine
from modules.models import FileRecord, ShareLink


def test_decimal_roundtrip_conversion() -> None:
    payload = {"size": 100, "ratio": 42.5, "nested": [{"score": 0.99, "flag": True}]}
    ddb_ready = _to_dynamodb(payload)
    assert isinstance(ddb_ready["ratio"], Decimal)
    assert ddb_ready["nested"][0]["flag"] is True

    restored = _from_dynamodb(ddb_ready)
    assert restored["size"] == 100
    assert restored["ratio"] == 42.5
    assert restored["nested"][0]["score"] == 0.99


def test_local_dynamodb_full_crud_and_shares(
    temp_local_config: AppConfig, local_engine: LocalStorageEngine
) -> None:
    db = DynamoDBService(config=temp_local_config, local_engine=local_engine)
    rec = FileRecord(
        file_id="cv-test-001",
        file_name="report.pdf",
        original_name="report.pdf",
        file_extension="pdf",
        file_category="Documents",
        mime_type="application/pdf",
        file_size=2048,
        s3_key="uploads/cv-test-001/report.pdf",
        s3_bucket="local-simulated-s3-bucket",
        tags=["finance"],
        description="Quarterly report",
    )
    db.put_file_metadata(rec)

    fetched = db.get_file_metadata("cv-test-001")
    assert fetched is not None
    assert fetched.file_name == "report.pdf"

    updated = db.update_file_metadata("cv-test-001", description="Updated report", tags=["finance", "q4"])
    assert updated is not None
    assert updated.description == "Updated report"
    assert updated.tags == ["finance", "q4"]

    proc = db.update_processing_result("cv-test-001", "COMPLETED", {"page_count": 4, "summary": "4 pages"})
    assert proc is not None
    assert proc.processing_status == "COMPLETED"
    assert proc.processing_metadata["page_count"] == 4

    db.log_activity("cv-test-001", "report.pdf", "UPLOAD", "SIMULATED", "Test upload")
    acts = db.get_recent_activities(limit=10)
    assert len(acts) == 1
    assert acts[0].action == "UPLOAD"

    share = ShareLink(
        share_id="shr-1",
        file_id="cv-test-001",
        file_name="report.pdf",
        url="local-demo://test",
        token="tok",
        created_at="2026-12-10T00:00:00+00:00",
        expires_at="2099-12-10T00:00:00+00:00",
        expiry_seconds=3600,
        mode="local",
    )
    db.save_share_link(share)
    assert len(db.list_share_links()) == 1
    assert db.revoke_share_link("shr-1") is True
    assert db.list_share_links()[0].status_label == "REVOKED"

    assert db.delete_file_metadata("cv-test-001") is True
    assert db.get_file_metadata("cv-test-001") is None


def test_aws_dynamodb_mocked_put_get_list_delete(
    aws_config: AppConfig, local_engine: LocalStorageEngine
) -> None:
    mock_table = MagicMock()
    mock_resource = MagicMock()
    mock_resource.Table.return_value = mock_table

    sample_item = {
        "file_id": "cv-aws-1",
        "file_name": "image.png",
        "original_name": "image.png",
        "file_extension": "png",
        "file_category": "Images",
        "mime_type": "image/png",
        "file_size": Decimal("4096"),
        "s3_key": "uploads/cv-aws-1/image.png",
        "s3_bucket": "cloudvault-unit-test-bucket",
        "upload_timestamp": "2026-12-10T10:00:00+00:00",
        "updated_timestamp": "2026-12-10T10:00:00+00:00",
        "processing_status": "COMPLETED",
        "processing_metadata": {"width": Decimal("800"), "megapixels": Decimal("0.48")},
        "tags": ["aws"],
        "description": "Cloud asset",
        "checksum_sha256": "abc123",
        "storage_mode": "aws",
        "download_count": Decimal("2"),
    }
    mock_table.get_item.return_value = {"Item": sample_item}
    mock_table.scan.return_value = {"Items": [sample_item]}

    db = DynamoDBService(config=aws_config, local_engine=local_engine, dynamodb_resource=mock_resource)

    rec = FileRecord.from_dict(_from_dynamodb(sample_item))
    db.put_file_metadata(rec)
    mock_table.put_item.assert_called_once()

    fetched = db.get_file_metadata("cv-aws-1")
    assert fetched is not None
    assert fetched.file_size == 4096
    assert fetched.processing_metadata["megapixels"] == 0.48

    listed = db.list_files()
    assert len(listed) == 1
    assert listed[0].file_id == "cv-aws-1"

    assert db.delete_file_metadata("cv-aws-1") is True
    mock_table.delete_item.assert_called_once_with(Key={"file_id": "cv-aws-1"})
