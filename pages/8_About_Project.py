"""Page 8: System Architecture, AWS Service Roles & Security Model."""

from __future__ import annotations

from pathlib import Path
import streamlit as st

from modules.config import PROJECT_ROOT
from modules.ui_components import init_page

init_page(
    title="Architecture",
    subtitle="AWS infrastructure layout, service responsibilities, security controls, and Free Tier breakdown.",
    icon=":material/architecture:",
)

svg_path: Path = PROJECT_ROOT / "assets" / "architecture.svg"
if svg_path.exists():
    st.markdown("### System Diagram")
    st.image(str(svg_path), width="stretch")

st.markdown("### AWS Service Responsibilities")

services_info = [
    (
        "Amazon S3",
        "Private object storage for uploaded files (PDF, DOCX, TXT, JPG, PNG, CSV, ZIP). "
        "Enforces Block All Public Access, AES-256 server-side encryption (SSE-S3), TLS-only transport, "
        "and S3 Event Notifications (`s3:ObjectCreated:*`) on the `uploads/` prefix.",
    ),
    (
        "AWS Lambda",
        "Runs `lambda_functions/file_processor/lambda_function.py` automatically on S3 uploads or on-demand via Boto3 / API Gateway. "
        "Extracts image dimensions, PDF page counts, TXT/CSV/DOCX statistics, ZIP metrics, and SHA-256 checksums.",
    ),
    (
        "Amazon DynamoDB",
        "Stores structured file metadata (`CloudVaultFiles` with `CategoryUploadIndex` GSI), audit events (`CloudVaultActivities`), "
        "and time-expiring share records (`CloudVaultShares` with TTL enabled).",
    ),
    (
        "Amazon API Gateway",
        "Exposes rate-throttled, API-key-protected REST endpoints (`/health`, `/files`, `/files/{file_id}`, "
        "`/files/{file_id}/presign`, `/files/{file_id}/process`) via Lambda Proxy Integration.",
    ),
    (
        "AWS IAM",
        "Applies least-privilege permissions through a scoped Lambda execution role and a reusable client policy "
        "(`StreamlitAppLeastPrivilegePolicy`). No AWS keys are hardcoded in the repository.",
    ),
    (
        "AWS CloudFormation",
        "Defines all resources declaratively in `infrastructure/cloudformation.yaml`, including `SourceAccount` and "
        "`SourceArn` conditions on S3-to-Lambda invoke permissions and 14-day CloudWatch log retention.",
    ),
]

col_a, col_b = st.columns(2)
for idx, (svc_title, svc_desc) in enumerate(services_info):
    target_col = col_a if idx % 2 == 0 else col_b
    with target_col:
        st.markdown(
            f"""
            <div class="cv-panel">
                <div class="cv-panel-title">{svc_title}</div>
                <div style="font-size:0.84rem;color:#475569;line-height:1.6;">{svc_desc}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

st.markdown("### Security Controls")
s1, s2 = st.columns(2)
with s1:
    st.markdown(
        """
        - **Credential Hygiene:** Credentials are loaded strictly from `AWS_PROFILE`, environment variables, or IAM roles.
        - **Private S3 Bucket:** All four `PublicAccessBlock` controls enabled plus an explicit HTTPS-only bucket policy.
        - **Encryption at Rest:** `AES256` SSE-S3 on uploaded objects and SSE on all DynamoDB tables.
        """
    )
with s2:
    st.markdown(
        """
        - **Scoped Presigned URLs:** Temporary `GetObject` links with configurable TTLs (60 seconds to 7 days).
        - **Upload Validation:** Extension allowlist, size limit enforcement, path-traversal sanitization, and magic-byte verification.
        - **Honest Local Simulation:** Local Demo Mode operations are clearly marked as simulated rather than live AWS calls.
        """
    )

st.markdown("### AWS Free Tier Notes")
st.info(
    "The CloudFormation template defaults to Free Tier-compatible settings: DynamoDB Provisioned capacity "
    "(5 RCU / 5 WCU per table within the 25 RCU/WCU Always Free tier), AWS Lambda (1M requests and 400,000 GB-s/month Always Free), "
    "S3 (5 GB / 20k GET / 2k PUT under the 12-month Free Tier), and 14-day CloudWatch Logs retention. "
    "Usage beyond Free Tier limits or after the 12-month window may incur standard AWS charges."
)
