"""Page 3: Multi-File Upload with Validation, Progress Tracking & Automated Processing."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.config import ALLOWED_EXTENSIONS
from modules.file_processor import format_bytes
from modules.ui_components import init_page

services = init_page(
    title="Upload Files",
    subtitle="Validate file extensions, sizes, and binary signatures before uploading with AES-256 encryption.",
    icon=":material/cloud_upload:",
)

cfg = services.config
allowed_sorted = sorted(ALLOWED_EXTENSIONS)

destination_str = (
    f"s3://{cfg.s3_bucket_name or 'NOT_CONFIGURED'}"
    if cfg.is_aws_mode
    else "local_data/s3_bucket (Local Demo)"
)

st.markdown(
    f"""
    <div class="cv-panel" style="font-size:0.84rem;color:#334155;">
        <b>Allowed Formats:</b> {', '.join(e.upper() for e in allowed_sorted)} &nbsp;&middot;&nbsp;
        <b>Max Size:</b> {cfg.max_file_size_mb} MB &nbsp;&middot;&nbsp;
        <b>Destination:</b> <code>{destination_str}</code>
    </div>
    """,
    unsafe_allow_html=True,
)

uploaded_files = st.file_uploader(
    "Select or drag files to upload",
    accept_multiple_files=True,
    help="Supported: PDF, DOCX, TXT, JPG, PNG, CSV, ZIP. Magic-byte and size checks run prior to upload.",
)

opt1, opt2, opt3 = st.columns([1.2, 1.5, 1.1])
with opt1:
    folder_prefix = st.text_input(
        "Key Prefix",
        value="uploads",
        help="S3 key prefix (keep 'uploads' to match S3 event notification filter).",
    )
with opt2:
    tags_input = st.text_input("Tags (comma-separated)", placeholder="e.g. report, finance, q4")
with opt3:
    st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
    auto_process = st.checkbox(
        "Run metadata extraction after upload",
        value=True,
    )

description_input = st.text_area(
    "Description (optional)",
    placeholder="Notes about this upload batch...",
    height=72,
)

if uploaded_files:
    st.markdown("### Pre-Upload Validation")
    validation_rows = []
    valid_items = []
    invalid_items = []

    for uf in uploaded_files:
        raw_bytes = uf.getvalue()
        val = services.processor.validate_file(
            filename=uf.name,
            file_bytes=raw_bytes,
            max_size_bytes=cfg.max_file_size_bytes,
        )
        validation_rows.append(
            {
                "Original Name": uf.name,
                "Sanitized Key Name": val.sanitized_name,
                "Type": val.extension.upper() or "NONE",
                "Category": val.category,
                "Size": format_bytes(val.file_size),
                "Status": "Valid" if val.is_valid else "Rejected",
                "Details": "; ".join(val.errors or val.warnings) or "Passed extension, size, and signature checks",
            }
        )
        if val.is_valid:
            valid_items.append((uf.name, raw_bytes))
        else:
            invalid_items.append((uf.name, val.errors))

    st.dataframe(pd.DataFrame(validation_rows), width="stretch", hide_index=True)

    if invalid_items:
        st.warning(
            f"{len(invalid_items)} file(s) failed validation and will be skipped. "
            f"{len(valid_items)} valid file(s) ready."
        )

    if st.button(
        f"Upload {len(valid_items)} Valid File(s)",
        icon=":material/cloud_upload:",
        type="primary",
        disabled=len(valid_items) == 0,
        width="stretch",
    ):
        tags = [t.strip() for t in tags_input.split(",") if t.strip()]
        overall_bar = st.progress(0.0, text="Starting upload...")
        status_container = st.container()
        succeeded = []
        failed = []

        for idx, (fname, fbytes) in enumerate(valid_items, start=1):
            file_bar = status_container.progress(0.0, text=f"Uploading {fname}...")

            def _progress_cb(transferred: int, total: int, bar=file_bar, name=fname) -> None:
                ratio = min(1.0, transferred / total) if total > 0 else 1.0
                bar.progress(ratio, text=f"Uploading {name}: {int(ratio * 100)}%")

            try:
                record, proc_result = services.upload_file_workflow(
                    filename=fname,
                    file_bytes=fbytes,
                    tags=tags,
                    description=description_input,
                    folder=folder_prefix,
                    auto_process=auto_process,
                    progress_callback=_progress_cb,
                )
                file_bar.progress(1.0, text=f"Uploaded {record.file_name} (ID: {record.file_id})")
                succeeded.append((record, proc_result))
            except Exception as exc:
                file_bar.progress(1.0, text=f"Failed {fname}: {exc}")
                failed.append((fname, str(exc)))
                services.db.log_activity(
                    file_id="N/A",
                    file_name=fname,
                    action="ERROR",
                    status="FAILED",
                    details=f"Upload failed: {exc}",
                )

            overall_bar.progress(
                idx / len(valid_items),
                text=f"Finished {idx} of {len(valid_items)} file(s)",
            )

        if succeeded:
            mode_note = " (Local Demo Simulation)" if cfg.is_local_mode else " to AWS S3 & DynamoDB"
            st.success(f"Uploaded {len(succeeded)} file(s){mode_note}.")
            result_rows = [
                {
                    "File ID": rec.file_id,
                    "File Name": rec.file_name,
                    "S3 Key": rec.s3_key,
                    "Size": format_bytes(rec.file_size),
                    "Processing": rec.processing_status,
                    "Extracted Summary": rec.processing_metadata.get("summary", "Queued"),
                }
                for rec, _ in succeeded
            ]
            st.dataframe(pd.DataFrame(result_rows), width="stretch", hide_index=True)

        if failed:
            for fname, err in failed:
                st.error(f"Upload failed for {fname}: {err}")
else:
    st.caption("Choose one or more files above to run validation and upload.")
