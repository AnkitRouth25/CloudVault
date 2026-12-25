"""Unit tests for LambdaService, APIService, end-to-end workflows, and Lambda handler."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Dict
from unittest.mock import MagicMock, patch

import yaml

from lambda_functions.file_processor import lambda_function as lf
from modules.service_factory import CloudVaultServices


def test_end_to_end_local_upload_process_share_delete(
    local_services: CloudVaultServices, sample_payloads: Dict[str, bytes]
) -> None:
    record, proc = local_services.upload_file_workflow(
        filename="architecture.png",
        file_bytes=sample_payloads["png"],
        tags=["aws", "portfolio"],
        description="End-to-end test image",
        auto_process=True,
    )
    assert record.processing_status == "COMPLETED"
    assert proc is not None
    assert proc.metadata["width"] == 640
    assert proc.metadata["height"] == 480

    # Test API Gateway simulator endpoints
    health = local_services.api.call_endpoint("GET", "/health")
    assert health["ok"] is True
    assert health["simulated"] is True
    assert health["body"]["tracked_files"] == 1

    get_file = local_services.api.call_endpoint("GET", f"/files/{record.file_id}")
    assert get_file["status_code"] == 200
    assert get_file["body"]["file"]["file_name"] == "architecture.png"

    # Share link workflow
    share = local_services.create_share_link_workflow(record.file_id, expiry_seconds=1200)
    assert share.status_label == "ACTIVE"
    assert "X-CloudVault-Simulated=true" in share.url

    # Delete workflow cleans S3 & DB
    assert local_services.delete_file_workflow(record.file_id) is True
    assert local_services.db.get_file_metadata(record.file_id) is None


def test_aws_lambda_function_s3_event_and_api_gateway(sample_payloads: Dict[str, bytes]) -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {
        "Body": io.BytesIO(sample_payloads["pdf"]),
        "Metadata": {"file_id": "cv-lambda-pdf"},
    }
    mock_files_table = MagicMock()
    mock_acts_table = MagicMock()
    mock_ddb = MagicMock()
    mock_ddb.Table.side_effect = lambda name: (
        mock_files_table if "Files" in name or "files" in name else mock_acts_table
    )

    s3_event = {
        "Records": [
            {
                "s3": {
                    "bucket": {"name": "cloudvault-prod-bucket"},
                    "object": {"key": "uploads/cv-lambda-pdf/design_spec.pdf"},
                }
            }
        ]
    }
    ctx = MagicMock(aws_request_id="aws-req-999")

    with patch.object(lf, "get_s3_client", return_value=mock_s3), patch.object(
        lf, "get_dynamodb", return_value=mock_ddb
    ):
        resp = lf.lambda_handler(s3_event, ctx)
        assert resp["statusCode"] == 200
        assert resp["processed_count"] == 1
        assert resp["results"][0]["status"] == "COMPLETED"
        assert resp["results"][0]["metadata"]["page_count"] == 2
        mock_files_table.update_item.assert_called_once()

        # Test API Gateway GET /health route through same Lambda handler
        health_resp = lf.lambda_handler({"httpMethod": "GET", "path": "/health"}, ctx)
        assert health_resp["statusCode"] == 200
        body = json.loads(health_resp["body"])
        assert body["status"] == "healthy"
        assert body["mode"] == "AWS_CLOUD"


def test_cloudformation_template_is_valid_yaml_and_has_required_resources() -> None:
    cfn_path = Path(__file__).resolve().parent.parent / "infrastructure" / "cloudformation.yaml"
    assert cfn_path.exists()

    # Register CloudFormation intrinsic tags so PyYAML parses !Sub, !Ref, !GetAtt, !If, !Equals
    class _CfnLoader(yaml.SafeLoader):
        pass

    def _cfn_constructor(loader: yaml.SafeLoader, node: yaml.Node, tag_name: str):
        if isinstance(node, yaml.ScalarNode):
            return {tag_name: loader.construct_scalar(node)}
        if isinstance(node, yaml.SequenceNode):
            return {tag_name: loader.construct_sequence(node, deep=True)}
        if isinstance(node, yaml.MappingNode):
            return {tag_name: loader.construct_mapping(node, deep=True)}
        return {tag_name: None}

    for tag in ("!Ref", "!Sub", "!GetAtt", "!If", "!Equals", "!Join", "!Select"):
        _CfnLoader.add_constructor(tag, lambda loader, node, t=tag: _cfn_constructor(loader, node, t))

    template = yaml.load(cfn_path.read_text(encoding="utf-8"), Loader=_CfnLoader)
    resources = template["Resources"]
    for required in (
        "StorageBucket",
        "StorageBucketPolicy",
        "FilesMetadataTable",
        "ActivitiesTable",
        "ShareLinksTable",
        "LambdaExecutionRole",
        "StreamlitAppLeastPrivilegePolicy",
        "FileProcessorFunction",
        "S3InvokeLambdaPermission",
        "CloudVaultApi",
    ):
        assert required in resources, f"Missing CloudFormation resource: {required}"

    # Verify private bucket & encryption are enforced in IaC
    bucket_props = resources["StorageBucket"]["Properties"]
    pab = bucket_props["PublicAccessBlockConfiguration"]
    assert all(pab[k] is True for k in ("BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets"))
    sse = bucket_props["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]
    assert sse["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
