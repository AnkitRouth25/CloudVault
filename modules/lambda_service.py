"""AWS Lambda serverless file-processing integration (AWS Cloud & Local Simulation)."""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Optional

from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from modules.config import AppConfig
from modules.dynamodb_service import DynamoDBService
from modules.file_processor import FileProcessor
from modules.logger import get_logger
from modules.models import FileRecord, ProcessingResult
from modules.s3_service import S3Service

logger = get_logger("lambda_service")


class LambdaServiceError(Exception):
    """Raised when invoking or simulating Lambda processing fails."""


class LambdaService:
    """Triggers automated file processing via AWS Lambda or Local Simulator."""

    def __init__(
        self,
        config: AppConfig,
        s3_service: S3Service,
        db_service: DynamoDBService,
        processor: Optional[FileProcessor] = None,
        lambda_client: Optional[Any] = None,
    ) -> None:
        self.config = config
        self.s3_service = s3_service
        self.db_service = db_service
        self.processor = processor or FileProcessor(config.max_file_size_bytes)
        self._lambda_client = lambda_client

    @property
    def client(self) -> Any:
        if self._lambda_client is None:
            session = self.config.create_boto3_session()
            self._lambda_client = session.client("lambda")
        return self._lambda_client

    def trigger_file_processing(
        self,
        record: FileRecord,
        invocation_type: str = "RequestResponse",
    ) -> ProcessingResult:
        """Process a file through AWS Lambda (cloud) or local simulator."""
        if self.config.is_local_mode:
            return self._simulate_lambda_processing(record)

        return self._invoke_aws_lambda(record, invocation_type=invocation_type)

    def _simulate_lambda_processing(self, record: FileRecord) -> ProcessingResult:
        """Simulate S3 Event Notification -> Lambda -> DynamoDB update locally."""
        request_id = f"local-lambda-{uuid.uuid4().hex[:12]}"
        self.db_service.update_processing_result(
            record.file_id,
            status="PROCESSING",
            processing_metadata={"request_id": request_id, "simulated": True},
        )

        try:
            file_bytes = self.s3_service.download_file(record.s3_key)
            result = self.processor.process_file(
                file_id=record.file_id,
                filename=record.file_name,
                file_bytes=file_bytes,
                processor_mode="local",
                request_id=request_id,
            )
            result.metadata["trigger_source"] = "S3_EVENT_SIMULATED"
            result.metadata["lambda_request_id"] = request_id
            result.metadata["lambda_function"] = f"{self.config.lambda_function_name} (LOCAL SIMULATION)"

            self.db_service.update_processing_result(
                record.file_id,
                status=result.status,
                processing_metadata=result.metadata,
            )
            self.db_service.log_activity(
                file_id=record.file_id,
                file_name=record.file_name,
                action="PROCESS",
                status="SIMULATED" if result.status == "COMPLETED" else "FAILED",
                details=(
                    f"[LOCAL SIMULATION] Lambda extracted metadata in {result.duration_ms} ms: "
                    f"{result.metadata.get('summary', 'Done')}."
                ),
            )
            return result
        except Exception as exc:
            logger.error("Local simulated Lambda processing failed for %s: %s", record.file_id, exc)
            err_meta = {
                "error": str(exc),
                "simulated": True,
                "lambda_request_id": request_id,
            }
            self.db_service.update_processing_result(
                record.file_id,
                status="FAILED",
                processing_metadata=err_meta,
            )
            self.db_service.log_activity(
                file_id=record.file_id,
                file_name=record.file_name,
                action="PROCESS",
                status="FAILED",
                details=f"[LOCAL SIMULATION] Processing error: {exc}",
            )
            return ProcessingResult(
                file_id=record.file_id,
                status="FAILED",
                metadata=err_meta,
                error_message=str(exc),
                processor_mode="local",
                request_id=request_id,
            )

    def _invoke_aws_lambda(
        self,
        record: FileRecord,
        invocation_type: str = "RequestResponse",
    ) -> ProcessingResult:
        """Invoke the real AWS Lambda function via Boto3."""
        payload = {
            "action": "process_file",
            "file_id": record.file_id,
            "bucket": record.s3_bucket or self.config.s3_bucket_name,
            "key": record.s3_key,
            "file_name": record.file_name,
        }
        try:
            response = self.client.invoke(
                FunctionName=self.config.lambda_function_name,
                InvocationType=invocation_type,
                Payload=json.dumps(payload).encode("utf-8"),
            )
            req_id = response.get("ResponseMetadata", {}).get("RequestId", "")
            status_code = response.get("StatusCode", 500)

            if invocation_type == "Event":
                return ProcessingResult(
                    file_id=record.file_id,
                    status="PROCESSING",
                    metadata={
                        "lambda_request_id": req_id,
                        "invocation_type": "Event",
                        "simulated": False,
                    },
                    processor_mode="aws_lambda",
                    request_id=req_id,
                )

            raw_body = response["Payload"].read().decode("utf-8")
            parsed = json.loads(raw_body) if raw_body else {}
            if "FunctionError" in response or status_code >= 400:
                err_msg = parsed.get("errorMessage") or raw_body or f"Lambda returned HTTP {status_code}"
                raise LambdaServiceError(err_msg)

            body = parsed.get("body", parsed)
            if isinstance(body, str):
                body = json.loads(body)

            proc_status = body.get("status", "COMPLETED")
            metadata = body.get("metadata", {})
            metadata["lambda_request_id"] = req_id
            metadata["simulated"] = False

            logger.info(
                "AWS Lambda %s processed %s with status %s (RequestId=%s)",
                self.config.lambda_function_name,
                record.file_id,
                proc_status,
                req_id,
            )
            return ProcessingResult(
                file_id=record.file_id,
                status=proc_status,
                metadata=metadata,
                duration_ms=float(metadata.get("processing_duration_ms", 0.0)),
                processor_mode="aws_lambda",
                request_id=req_id,
            )
        except NoCredentialsError as exc:
            raise LambdaServiceError("AWS credentials not found.") from exc
        except (ClientError, BotoCoreError) as exc:
            logger.error("AWS Lambda invocation failed for %s: %s", record.file_id, exc)
            raise LambdaServiceError(f"Failed to invoke AWS Lambda: {exc}") from exc

    def check_connection(self) -> Dict[str, Any]:
        if self.config.is_local_mode:
            return {
                "ok": True,
                "simulated": True,
                "service": "AWS Lambda (Local Processor Simulator)",
                "message": "Local FileProcessor ready to simulate S3->Lambda triggers.",
            }

        try:
            resp = self.client.get_function_configuration(
                FunctionName=self.config.lambda_function_name
            )
            runtime = resp.get("Runtime", "unknown")
            state = resp.get("State", "Active")
            return {
                "ok": state == "Active",
                "simulated": False,
                "service": "AWS Lambda",
                "message": f"Function '{self.config.lambda_function_name}' ({runtime}) state: {state}.",
            }
        except NoCredentialsError:
            return {
                "ok": False,
                "simulated": False,
                "service": "AWS Lambda",
                "message": "No AWS credentials detected.",
            }
        except (ClientError, BotoCoreError) as exc:
            return {
                "ok": False,
                "simulated": False,
                "service": "AWS Lambda",
                "message": f"Lambda check failed: {exc}",
            }
