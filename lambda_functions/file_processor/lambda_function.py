"""CloudVault AWS Lambda Serverless File Processor & API Handler.

Supports three invocation sources:
1. Amazon S3 Event Notifications (`s3:ObjectCreated:*`) — automatically extracts
   metadata when a file lands in the private S3 bucket and updates DynamoDB.
2. Direct Lambda Invocation (`{"action": "process_file", ...}`) — used for
   on-demand reprocessing from the Streamlit dashboard.
3. Amazon API Gateway REST Proxy Events — serves `/health`, `/files`,
   `/files/{file_id}`, `/files/{file_id}/presign`, and `/files/{file_id}/process`.

Designed to work reliably on Python 3.11 AWS Lambda runtime with optional
Pillow / pypdf / python-docx Lambda Layers AND zero-dependency stdlib fallbacks.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import struct
import time
import uuid
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote_plus

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(os.getenv("LOG_LEVEL", "INFO"))

S3_BUCKET_ENV = os.getenv("S3_BUCKET_NAME", "")
FILES_TABLE_NAME = os.getenv("DYNAMODB_TABLE_NAME", "CloudVaultFiles")
ACTIVITIES_TABLE_NAME = os.getenv("DYNAMODB_ACTIVITIES_TABLE", "CloudVaultActivities")
DEFAULT_PRESIGN_EXPIRY = int(os.getenv("DEFAULT_PRESIGNED_EXPIRY_SECONDS", "3600"))

_s3_client = None
_dynamodb_resource = None


def get_s3_client():
    global _s3_client
    if _s3_client is None:
        _s3_client = boto3.client("s3")
    return _s3_client


def get_dynamodb():
    global _dynamodb_resource
    if _dynamodb_resource is None:
        _dynamodb_resource = boto3.resource("dynamodb")
    return _dynamodb_resource


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def format_bytes(size_bytes: int) -> str:
    units = ["B", "KB", "MB", "GB", "TB"]
    val = float(max(0, size_bytes))
    for unit in units:
        if val < 1024.0 or unit == units[-1]:
            return f"{int(val)} {unit}" if unit == "B" else f"{val:.2f} {unit}"
        val /= 1024.0
    return f"{size_bytes} B"


def to_dynamodb(obj: Any) -> Any:
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        return Decimal(str(obj))
    if isinstance(obj, dict):
        return {str(k): to_dynamodb(v) for k, v in obj.items() if v is not None}
    if isinstance(obj, list):
        return [to_dynamodb(v) for v in obj]
    return obj


def from_dynamodb(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return int(obj) if obj % 1 == 0 else float(obj)
    if isinstance(obj, dict):
        return {k: from_dynamodb(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [from_dynamodb(v) for v in obj]
    return obj


def api_response(status_code: int, body: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "statusCode": status_code,
        "headers": {
            "Content-Type": "application/json",
            "X-Powered-By": "CloudVault-Lambda",
        },
        "body": json.dumps(body, default=str),
    }


# ----------------------------------------------------------------------
# Metadata Extraction Helpers
# ----------------------------------------------------------------------
def extract_image_metadata(data: bytes, ext: str) -> Dict[str, Any]:
    try:
        from PIL import Image  # type: ignore

        with Image.open(io.BytesIO(data)) as img:
            w, h = img.size
            return {
                "width": w,
                "height": h,
                "dimensions": f"{w} x {h} px",
                "aspect_ratio": round(w / h, 2) if h else 0.0,
                "megapixels": round((w * h) / 1_000_000, 3),
                "color_mode": img.mode,
                "image_format": img.format or ext.upper(),
                "summary": f"{w}x{h} px ({img.mode}, {img.format or ext.upper()})",
            }
    except ImportError:
        # Pure-Python header fallback for PNG & JPEG when Pillow layer is absent
        w, h = _parse_image_dimensions_stdlib(data)
        return {
            "width": w,
            "height": h,
            "dimensions": f"{w} x {h} px" if w and h else "Unknown",
            "image_format": ext.upper(),
            "parser": "stdlib_header",
            "summary": f"{w}x{h} px ({ext.upper()})" if w and h else f"Image ({ext.upper()})",
        }


def _parse_image_dimensions_stdlib(data: bytes) -> Tuple[int, int]:
    # PNG IHDR chunk starts at byte 16
    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        w, h = struct.unpack(">II", data[16:24])
        return int(w), int(h)
    # JPEG SOF markers
    if data[:2] == b"\xff\xd8":
        idx = 2
        while idx + 9 < len(data):
            if data[idx] != 0xFF:
                idx += 1
                continue
            marker = data[idx + 1]
            if marker in (0xC0, 0xC1, 0xC2):
                h, w = struct.unpack(">HH", data[idx + 5 : idx + 9])
                return int(w), int(h)
            seg_len = struct.unpack(">H", data[idx + 2 : idx + 4])[0]
            if seg_len < 2:
                break
            idx += 2 + seg_len
    return 0, 0


def extract_pdf_metadata(data: bytes) -> Dict[str, Any]:
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(io.BytesIO(data))
        pages = len(reader.pages)
        words = sum(len((p.extract_text() or "").split()) for p in reader.pages[:20])
        return {
            "page_count": pages,
            "is_encrypted": bool(reader.is_encrypted),
            "estimated_word_count": words,
            "parser": "pypdf",
            "summary": f"{pages} page(s), ~{words} words",
        }
    except ImportError:
        matches = re.findall(rb"/Type\s*/Page\b", data)
        pages = max(1, len(matches))
        return {
            "page_count": pages,
            "is_encrypted": b"/Encrypt" in data,
            "parser": "stdlib_regex",
            "summary": f"{pages} page(s) (estimated)",
        }


def extract_text_metadata(data: bytes) -> Dict[str, Any]:
    encoding = "utf-8"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        encoding = "latin-1"
        text = data.decode("latin-1", errors="replace")

    lines = text.splitlines()
    words = text.split()
    return {
        "line_count": len(lines) if lines else (1 if text else 0),
        "word_count": len(words),
        "character_count": len(text),
        "encoding": encoding,
        "preview_snippet": text[:280].strip(),
        "summary": f"{len(lines)} lines, {len(words)} words, {len(text)} chars",
    }


def extract_csv_metadata(data: bytes) -> Dict[str, Any]:
    text = data.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(io.StringIO(text)))
    headers = [h.strip() for h in rows[0]] if rows else []
    data_rows = rows[1:] if len(rows) > 1 else []
    return {
        "row_count": len(data_rows),
        "column_count": len(headers),
        "columns": headers[:30],
        "summary": f"{len(data_rows)} rows x {len(headers)} columns",
    }


def extract_docx_metadata(data: bytes) -> Dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paragraphs = []
        for p in root.findall(".//w:p", ns):
            text = "".join(t.text for t in p.findall(".//w:t", ns) if t.text).strip()
            if text:
                paragraphs.append(text)
        tables = len(root.findall(".//w:tbl", ns))
        words = len(" ".join(paragraphs).split())
        return {
            "paragraph_count": len(paragraphs),
            "word_count": words,
            "table_count": tables,
            "summary": f"{len(paragraphs)} paragraphs, {words} words, {tables} table(s)",
        }


def extract_zip_metadata(data: bytes) -> Dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        uncompressed = sum(i.file_size for i in infos)
        compressed = sum(i.compress_size for i in infos)
        ratio = round((1 - (compressed / uncompressed)) * 100, 1) if uncompressed > 0 else 0.0
        return {
            "archive_file_count": len(infos),
            "uncompressed_size_bytes": uncompressed,
            "compression_ratio_pct": ratio,
            "file_list": [i.filename for i in infos[:25]],
            "summary": f"{len(infos)} file(s), {format_bytes(uncompressed)} uncompressed ({ratio}% saved)",
        }


def extract_metadata_for_bytes(filename: str, data: bytes) -> Dict[str, Any]:
    start = time.perf_counter()
    ext = Path(filename).suffix.lower().lstrip(".")
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

    meta: Dict[str, Any] = {
        "file_name": filename,
        "extension": ext,
        "detected_mime_type": mime_type,
        "file_size_bytes": len(data),
        "file_size_human": format_bytes(len(data)),
        "sha256_checksum": hashlib.sha256(data).hexdigest(),
        "processor_runtime": "AWS Lambda (Python 3.11)",
        "simulated": False,
    }

    if ext in {"jpg", "jpeg", "png"}:
        meta.update(extract_image_metadata(data, ext))
    elif ext == "pdf":
        meta.update(extract_pdf_metadata(data))
    elif ext == "txt":
        meta.update(extract_text_metadata(data))
    elif ext == "csv":
        meta.update(extract_csv_metadata(data))
    elif ext == "docx":
        meta.update(extract_docx_metadata(data))
    elif ext == "zip":
        meta.update(extract_zip_metadata(data))
    else:
        meta["summary"] = f"Binary file ({format_bytes(len(data))})"

    meta["processing_duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
    meta["processed_at"] = utc_now_iso()
    return meta


# ----------------------------------------------------------------------
# Core Processing Pipeline (S3 -> Extract -> DynamoDB)
# ----------------------------------------------------------------------
def derive_file_id_from_key(s3_key: str, s3_metadata: Dict[str, str]) -> str:
    if s3_metadata.get("file_id"):
        return s3_metadata["file_id"]
    parts = s3_key.split("/")
    if len(parts) >= 3 and parts[1].startswith("cv-"):
        return parts[1]
    return f"cv-{hashlib.sha1(s3_key.encode('utf-8')).hexdigest()[:12]}"


def process_s3_object(
    bucket: str,
    s3_key: str,
    file_id: Optional[str] = None,
    trigger_source: str = "S3_EVENT_NOTIFICATION",
    request_id: str = "",
) -> Dict[str, Any]:
    s3 = get_s3_client()
    ddb = get_dynamodb()
    files_table = ddb.Table(FILES_TABLE_NAME)
    activities_table = ddb.Table(ACTIVITIES_TABLE_NAME)

    obj = s3.get_object(Bucket=bucket, Key=s3_key)
    raw_bytes = obj["Body"].read()
    s3_meta = obj.get("Metadata", {}) or {}
    resolved_id = file_id or derive_file_id_from_key(s3_key, s3_meta)
    filename = Path(s3_key).name

    try:
        extracted = extract_metadata_for_bytes(filename, raw_bytes)
        extracted["trigger_source"] = trigger_source
        extracted["lambda_request_id"] = request_id
        status = "COMPLETED"
    except Exception as exc:
        logger.exception("Metadata extraction failed for s3://%s/%s", bucket, s3_key)
        extracted = {
            "error": str(exc),
            "trigger_source": trigger_source,
            "lambda_request_id": request_id,
            "processed_at": utc_now_iso(),
            "simulated": False,
        }
        status = "FAILED"

    files_table.update_item(
        Key={"file_id": resolved_id},
        UpdateExpression=(
            "SET processing_status = :st, "
            "processing_metadata = :pm, "
            "updated_timestamp = :ts, "
            "s3_key = if_not_exists(s3_key, :key), "
            "s3_bucket = if_not_exists(s3_bucket, :bkt), "
            "file_name = if_not_exists(file_name, :fn)"
        ),
        ExpressionAttributeValues={
            ":st": status,
            ":pm": to_dynamodb(extracted),
            ":ts": utc_now_iso(),
            ":key": s3_key,
            ":bkt": bucket,
            ":fn": filename,
        },
    )

    try:
        activities_table.put_item(
            Item=to_dynamodb(
                {
                    "activity_id": f"act-{uuid.uuid4().hex[:12]}",
                    "file_id": resolved_id,
                    "file_name": filename,
                    "action": "PROCESS",
                    "status": "SUCCESS" if status == "COMPLETED" else "FAILED",
                    "details": f"AWS Lambda ({trigger_source}) finished with status {status}: {extracted.get('summary', '')}",
                    "timestamp": utc_now_iso(),
                    "mode": "aws",
                }
            )
        )
    except ClientError as exc:
        logger.warning("Activity log write failed: %s", exc)

    return {
        "file_id": resolved_id,
        "status": status,
        "metadata": extracted,
    }


# ----------------------------------------------------------------------
# API Gateway Route Handler
# ----------------------------------------------------------------------
def handle_api_gateway_event(event: Dict[str, Any], request_id: str) -> Dict[str, Any]:
    method = (event.get("httpMethod") or "GET").upper()
    path = event.get("path") or "/"
    path_params = event.get("pathParameters") or {}
    file_id = path_params.get("file_id")

    ddb = get_dynamodb()
    files_table = ddb.Table(FILES_TABLE_NAME)
    s3 = get_s3_client()

    if method == "GET" and path.endswith("/health"):
        return api_response(
            200,
            {
                "service": "CloudVault API Gateway",
                "status": "healthy",
                "mode": "AWS_CLOUD",
                "timestamp": utc_now_iso(),
            },
        )

    if method == "GET" and path.rstrip("/") == "/files":
        resp = files_table.scan()
        items = [from_dynamodb(i) for i in resp.get("Items", [])]
        return api_response(200, {"count": len(items), "files": items})

    if file_id:
        res = files_table.get_item(Key={"file_id": file_id})
        item = res.get("Item")
        if not item:
            return api_response(404, {"error": f"File '{file_id}' not found."})
        item = from_dynamodb(item)

        if method == "GET" and not path.endswith(("/presign", "/process")):
            return api_response(200, {"file": item})

        if method == "POST" and path.endswith("/presign"):
            body = json.loads(event.get("body") or "{}")
            expiry = max(60, min(int(body.get("expiry_seconds", DEFAULT_PRESIGN_EXPIRY)), 604800))
            url = s3.generate_presigned_url(
                ClientMethod="get_object",
                Params={
                    "Bucket": item.get("s3_bucket") or S3_BUCKET_ENV,
                    "Key": item["s3_key"],
                    "ResponseContentDisposition": f'attachment; filename="{item.get("file_name", "file")}"',
                },
                ExpiresIn=expiry,
            )
            return api_response(200, {"file_id": file_id, "presigned_url": url, "expiry_seconds": expiry})

        if method == "POST" and path.endswith("/process"):
            result = process_s3_object(
                bucket=item.get("s3_bucket") or S3_BUCKET_ENV,
                s3_key=item["s3_key"],
                file_id=file_id,
                trigger_source="API_GATEWAY",
                request_id=request_id,
            )
            return api_response(200, {"processing_result": result})

        if method == "DELETE":
            s3.delete_object(Bucket=item.get("s3_bucket") or S3_BUCKET_ENV, Key=item["s3_key"])
            files_table.delete_item(Key={"file_id": file_id})
            return api_response(200, {"deleted": True, "file_id": file_id})

    return api_response(404, {"error": f"Unsupported route: {method} {path}"})


# ----------------------------------------------------------------------
# AWS Lambda Entrypoint
# ----------------------------------------------------------------------
def lambda_handler(event: Dict[str, Any], context: Any) -> Dict[str, Any]:
    request_id = getattr(context, "aws_request_id", f"req-{uuid.uuid4().hex[:10]}")
    logger.info("Received event (request_id=%s): keys=%s", request_id, list(event.keys()))

    # 1. API Gateway Proxy Event
    if "httpMethod" in event:
        return handle_api_gateway_event(event, request_id)

    # 2. Amazon S3 Event Notification
    if "Records" in event:
        processed: List[Dict[str, Any]] = []
        for record in event["Records"]:
            s3_info = record.get("s3")
            if not s3_info:
                continue
            bucket = s3_info["bucket"]["name"]
            s3_key = unquote_plus(s3_info["object"]["key"])
            result = process_s3_object(
                bucket=bucket,
                s3_key=s3_key,
                trigger_source="S3_EVENT_NOTIFICATION",
                request_id=request_id,
            )
            processed.append(result)
        return {"statusCode": 200, "processed_count": len(processed), "results": processed}

    # 3. Direct Lambda Invocation (Reprocess Action)
    if event.get("action") == "process_file":
        bucket = event.get("bucket") or S3_BUCKET_ENV
        s3_key = event["key"]
        file_id = event.get("file_id")
        result = process_s3_object(
            bucket=bucket,
            s3_key=s3_key,
            file_id=file_id,
            trigger_source="DIRECT_INVOKE",
            request_id=request_id,
        )
        return {"statusCode": 200, "body": result}

    return {"statusCode": 400, "body": {"error": "Unrecognized Lambda event payload."}}
