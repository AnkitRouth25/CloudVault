"""AWS API Gateway client with Local Demo Mode REST simulation."""

from __future__ import annotations

import time
from typing import Any, Dict, Optional

import requests

from modules.config import AppConfig
from modules.dynamodb_service import DynamoDBService
from modules.lambda_service import LambdaService
from modules.logger import get_logger
from modules.s3_service import S3Service

logger = get_logger("api_service")


class APIService:
    """Interacts with CloudVault's API Gateway endpoints or local REST simulator."""

    def __init__(
        self,
        config: AppConfig,
        s3_service: S3Service,
        db_service: DynamoDBService,
        lambda_service: LambdaService,
    ) -> None:
        self.config = config
        self.s3_service = s3_service
        self.db_service = db_service
        self.lambda_service = lambda_service

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.config.api_gateway_api_key:
            headers["x-api-key"] = self.config.api_gateway_api_key
        return headers

    def call_endpoint(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        timeout: int = 15,
    ) -> Dict[str, Any]:
        """Call a live API Gateway route (AWS mode) or simulate it (Local mode)."""
        method_upper = method.upper()
        normalized_path = "/" + path.lstrip("/")
        start = time.perf_counter()

        if self.config.is_local_mode:
            return self._simulate_api_call(method_upper, normalized_path, payload, start)

        if not self.config.api_gateway_url:
            return {
                "ok": False,
                "status_code": 0,
                "simulated": False,
                "endpoint": normalized_path,
                "latency_ms": 0.0,
                "body": {"error": "API_GATEWAY_URL is not configured in AWS Cloud Mode."},
            }

        url = f"{self.config.api_gateway_url}{normalized_path}"
        try:
            resp = requests.request(
                method=method_upper,
                url=url,
                headers=self._headers(),
                json=payload,
                timeout=timeout,
            )
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            try:
                body = resp.json()
            except ValueError:
                body = {"raw": resp.text}
            return {
                "ok": 200 <= resp.status_code < 300,
                "status_code": resp.status_code,
                "simulated": False,
                "endpoint": url,
                "latency_ms": latency_ms,
                "body": body,
            }
        except requests.RequestException as exc:
            latency_ms = round((time.perf_counter() - start) * 1000, 2)
            logger.error("API Gateway request failed (%s %s): %s", method_upper, url, exc)
            return {
                "ok": False,
                "status_code": 502,
                "simulated": False,
                "endpoint": url,
                "latency_ms": latency_ms,
                "body": {"error": str(exc)},
            }

    def _simulate_api_call(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]],
        start: float,
    ) -> Dict[str, Any]:
        """Simulate API Gateway REST responses against local SQLite/S3 store."""
        payload = payload or {}
        status_code = 200
        body: Dict[str, Any]

        try:
            if method == "GET" and path == "/health":
                files = self.db_service.list_files()
                body = {
                    "service": "CloudVault API Gateway",
                    "status": "healthy",
                    "mode": "LOCAL_DEMO_SIMULATION",
                    "tracked_files": len(files),
                }
            elif method == "GET" and path == "/files":
                files = self.db_service.list_files()
                body = {
                    "count": len(files),
                    "files": [f.to_dict() for f in files],
                    "simulated": True,
                }
            elif path.startswith("/files/"):
                parts = [p for p in path.split("/") if p]
                file_id = parts[1] if len(parts) >= 2 else ""
                sub_action = parts[2] if len(parts) >= 3 else ""
                record = self.db_service.get_file_metadata(file_id)

                if not record:
                    status_code = 404
                    body = {"error": f"File '{file_id}' not found.", "simulated": True}
                elif method == "GET" and not sub_action:
                    body = {"file": record.to_dict(), "simulated": True}
                elif method == "POST" and sub_action == "process":
                    result = self.lambda_service.trigger_file_processing(record)
                    body = {"processing_result": result.to_dict(), "simulated": True}
                elif method == "POST" and sub_action == "presign":
                    expiry = int(payload.get("expiry_seconds", self.config.default_presigned_expiry))
                    url, token, expires_at = self.s3_service.generate_presigned_url(
                        record.s3_key, record.file_name, expiration_seconds=expiry
                    )
                    body = {
                        "file_id": file_id,
                        "presigned_url": url,
                        "token": token,
                        "expires_at": expires_at,
                        "simulated": True,
                    }
                elif method == "DELETE" and not sub_action:
                    self.s3_service.delete_file(record.s3_key)
                    self.db_service.delete_file_metadata(file_id)
                    body = {"deleted": True, "file_id": file_id, "simulated": True}
                else:
                    status_code = 405
                    body = {"error": f"Unsupported route: {method} {path}", "simulated": True}
            else:
                status_code = 404
                body = {"error": f"Route not found: {method} {path}", "simulated": True}
        except Exception as exc:
            status_code = 500
            body = {"error": str(exc), "simulated": True}

        latency_ms = round((time.perf_counter() - start) * 1000, 2)
        return {
            "ok": 200 <= status_code < 300,
            "status_code": status_code,
            "simulated": True,
            "endpoint": f"local-api-gateway://prod{path}",
            "latency_ms": latency_ms,
            "body": body,
        }

    def check_connection(self) -> Dict[str, Any]:
        if self.config.is_local_mode:
            return {
                "ok": True,
                "simulated": True,
                "service": "Amazon API Gateway (Local REST Simulator)",
                "message": "Simulated REST endpoints (/health, /files, /files/{id}/process) active.",
            }
        if not self.config.api_gateway_url:
            return {
                "ok": False,
                "simulated": False,
                "service": "Amazon API Gateway",
                "message": "API_GATEWAY_URL not configured (optional when using direct Boto3).",
            }
        res = self.call_endpoint("GET", "/health")
        return {
            "ok": res["ok"],
            "simulated": False,
            "service": "Amazon API Gateway",
            "message": (
                f"GET /health returned {res['status_code']} in {res['latency_ms']} ms."
                if res["ok"]
                else f"Health check failed: {res['body'].get('error', res['status_code'])}"
            ),
        }
