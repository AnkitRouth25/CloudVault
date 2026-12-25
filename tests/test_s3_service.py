"""Unit tests for S3Service in both Local Demo Mode and mocked AWS Cloud Mode."""

from __future__ import annotations

import io
from unittest.mock import MagicMock

import pytest
from botocore.exceptions import ClientError

from modules.config import AppConfig
from modules.local_storage import LocalStorageEngine
from modules.s3_service import S3Service, S3ServiceError


def test_local_s3_upload_download_presign_delete(
    temp_local_config: AppConfig, local_engine: LocalStorageEngine
) -> None:
    svc = S3Service(config=temp_local_config, local_engine=local_engine)
    progress_events = []

    res = svc.upload_file(
        file_bytes=b"hello cloudvault",
        s3_key="uploads/cv-1/hello.txt",
        content_type="text/plain",
        progress_callback=lambda done, total: progress_events.append((done, total)),
    )
    assert res["simulated"] is True
    assert progress_events[-1] == (16, 16)

    downloaded = svc.download_file("uploads/cv-1/hello.txt")
    assert downloaded == b"hello cloudvault"

    url, token, expires_at = svc.generate_presigned_url(
        "uploads/cv-1/hello.txt", "hello.txt", expiration_seconds=600
    )
    assert "X-CloudVault-Simulated=true" in url
    assert token
    assert expires_at

    assert svc.delete_file("uploads/cv-1/hello.txt") is True
    with pytest.raises(S3ServiceError):
        svc.download_file("uploads/cv-1/hello.txt")


def test_aws_s3_upload_uses_aes256_and_handles_download_delete_presign(
    aws_config: AppConfig, local_engine: LocalStorageEngine
) -> None:
    mock_client = MagicMock()
    mock_client.get_object.return_value = {"Body": io.BytesIO(b"aws-secret-bytes")}
    mock_client.generate_presigned_url.return_value = "https://bucket.s3.amazonaws.com/uploads/f1/a.txt?X-Amz-Signature=abc"

    svc = S3Service(config=aws_config, local_engine=local_engine, s3_client=mock_client)

    meta = svc.upload_file(
        file_bytes=b"aws-secret-bytes",
        s3_key="uploads/f1/a.txt",
        content_type="text/plain",
        metadata={"file_id": "f1"},
    )
    assert meta["simulated"] is False
    assert meta["encryption"] == "AES256"
    mock_client.upload_fileobj.assert_called_once()
    call_kwargs = mock_client.upload_fileobj.call_args.kwargs
    assert call_kwargs["ExtraArgs"]["ServerSideEncryption"] == "AES256"

    data = svc.download_file("uploads/f1/a.txt")
    assert data == b"aws-secret-bytes"

    url, token, _ = svc.generate_presigned_url("uploads/f1/a.txt", "a.txt", expiration_seconds=900)
    assert url.startswith("https://bucket.s3.amazonaws.com/")
    assert token
    mock_client.generate_presigned_url.assert_called_once()

    assert svc.delete_file("uploads/f1/a.txt") is True
    mock_client.delete_object.assert_called_once_with(
        Bucket="cloudvault-unit-test-bucket", Key="uploads/f1/a.txt"
    )


def test_aws_s3_client_error_raises_s3_service_error(
    aws_config: AppConfig, local_engine: LocalStorageEngine
) -> None:
    mock_client = MagicMock()
    mock_client.upload_fileobj.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}},
        "PutObject",
    )
    svc = S3Service(config=aws_config, local_engine=local_engine, s3_client=mock_client)
    with pytest.raises(S3ServiceError, match="Failed to upload to S3"):
        svc.upload_file(b"data", "uploads/x/test.txt", "text/plain")
