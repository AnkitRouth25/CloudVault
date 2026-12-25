"""Shared pytest fixtures for CloudVault unit tests."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Dict

import pytest
from PIL import Image

from modules.config import AppConfig
from modules.local_storage import LocalStorageEngine, _generate_sample_docx, _generate_sample_pdf
from modules.service_factory import CloudVaultServices, build_services


@pytest.fixture
def temp_local_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        app_mode="local",
        aws_region="us-east-1",
        s3_bucket_name="test-cloudvault-bucket",
        dynamodb_table_name="TestCloudVaultFiles",
        dynamodb_activities_table="TestCloudVaultActivities",
        dynamodb_shares_table="TestCloudVaultShares",
        lambda_function_name="test-cloudvault-processor",
        max_file_size_mb=5,
        storage_quota_mb=100,
        local_data_dir=str(tmp_path / "local_data"),
    )


@pytest.fixture
def aws_config(tmp_path: Path) -> AppConfig:
    return AppConfig(
        app_mode="aws",
        aws_region="us-east-1",
        s3_bucket_name="cloudvault-unit-test-bucket",
        dynamodb_table_name="CloudVaultFiles",
        dynamodb_activities_table="CloudVaultActivities",
        dynamodb_shares_table="CloudVaultShares",
        lambda_function_name="cloudvault-file-processor",
        api_gateway_url="https://mock.execute-api.us-east-1.amazonaws.com/dev",
        max_file_size_mb=5,
        storage_quota_mb=100,
        local_data_dir=str(tmp_path / "local_data"),
    )


@pytest.fixture
def local_engine(tmp_path: Path) -> LocalStorageEngine:
    return LocalStorageEngine(tmp_path / "local_data")


@pytest.fixture
def local_services(temp_local_config: AppConfig) -> CloudVaultServices:
    return build_services(temp_local_config)


@pytest.fixture
def sample_payloads() -> Dict[str, bytes]:
    # PNG
    png_buf = io.BytesIO()
    Image.new("RGB", (640, 480), color=(79, 70, 229)).save(png_buf, format="PNG")

    # JPG
    jpg_buf = io.BytesIO()
    Image.new("RGB", (320, 240), color=(56, 189, 248)).save(jpg_buf, format="JPEG")

    # ZIP
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("notes.txt", "Hello CloudVault!\n" * 10)
        zf.writestr("data/sample.csv", "a,b\n1,2\n")

    return {
        "png": png_buf.getvalue(),
        "jpg": jpg_buf.getvalue(),
        "pdf": _generate_sample_pdf(),
        "docx": _generate_sample_docx(),
        "txt": b"Line 1: CloudVault AWS\nLine 2: Serverless Architecture\nLine 3: S3 + Lambda + DynamoDB",
        "csv": b"id,service,cost\n1,S3,0.00\n2,Lambda,0.00\n3,DynamoDB,0.00\n",
        "zip": zip_buf.getvalue(),
    }
