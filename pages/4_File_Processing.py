"""Page 4: Automated File Processing (Lambda Pipeline & API Gateway Test Console)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.analytics import compute_storage_summary
from modules.file_processor import format_bytes
from modules.ui_components import (
    format_timestamp,
    init_page,
    render_aws_connection_fallback,
    render_kpi_card,
    status_badge_html,
)

services = init_page(
    title="File Processing",
    subtitle="Inspect Lambda metadata extraction results, trigger reprocessing, and test API Gateway routes.",
    icon=":material/memory:",
)

cfg = services.config

try:
    files = services.db.list_files()
    shares = services.db.list_share_links()
except Exception as exc:
    render_aws_connection_fallback(services, exc)
    st.stop()

summary = compute_storage_summary(files, shares, cfg.storage_quota_bytes)

c1, c2, c3, c4 = st.columns(4)
with c1:
    render_kpi_card("Completed", str(summary["completed_count"]), f"{summary['success_rate']}% success rate")
with c2:
    render_kpi_card("Pending / Active", str(summary["pending_count"]), "Queued or running")
with c3:
    render_kpi_card("Failed", str(summary["failed_count"]), "Eligible for retry")
with c4:
    render_kpi_card(
        "Average Duration",
        f"{summary['avg_processing_ms']} ms",
        "AWS Lambda" if cfg.is_aws_mode else "Local Simulator",
    )

st.markdown("")

act1, act2, _ = st.columns([1.3, 1.3, 1.4])
with act1:
    pending_or_failed = [f for f in files if f.processing_status in {"PENDING", "FAILED"}]
    if st.button(
        f"Retry Pending / Failed ({len(pending_or_failed)})",
        icon=":material/refresh:",
        type="primary",
        disabled=len(pending_or_failed) == 0,
        width="stretch",
    ):
        ok_count = 0
        for rec in pending_or_failed:
            res = services.lambda_svc.trigger_file_processing(rec)
            if res.status == "COMPLETED":
                ok_count += 1
        st.success(f"Processed {ok_count}/{len(pending_or_failed)} queued file(s).")
        st.rerun()

with act2:
    if st.button("Re-process All Objects", icon=":material/play_arrow:", disabled=len(files) == 0, width="stretch"):
        prog = st.progress(0.0, text="Running extraction...")
        for idx, rec in enumerate(files, start=1):
            services.lambda_svc.trigger_file_processing(rec)
            prog.progress(idx / len(files), text=f"Processed {idx}/{len(files)}: {rec.file_name}")
        st.success(f"Refreshed metadata for {len(files)} object(s).")
        st.rerun()

st.markdown("### Extraction Results")

if not files:
    st.info("No processed objects yet. Upload files to observe automated metadata extraction.")
else:
    rows = []
    for f in files:
        pm = f.processing_metadata or {}
        rows.append(
            {
                "File Name": f.file_name,
                "Type": f.file_extension.upper(),
                "Size": format_bytes(f.file_size),
                "Status": f.processing_status,
                "Extracted Summary": pm.get("summary", "—"),
                "Duration (ms)": pm.get("processing_duration_ms", "—"),
                "Trigger": pm.get("trigger_source", "S3_EVENT" if cfg.is_aws_mode else "S3_EVENT_SIMULATED"),
                "Processed At": format_timestamp(pm.get("processed_at", f.updated_timestamp)),
            }
        )
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    st.markdown("### Execution & Metadata Inspector")
    lookup = {f"{f.file_name} [{f.processing_status}] ({f.file_id})": f for f in files}
    chosen_key = st.selectbox("Select Object", options=list(lookup.keys()))
    chosen = lookup[chosen_key]
    pm = chosen.processing_metadata or {}

    left, right = st.columns([1.15, 1.35])
    with left:
        st.markdown(
            f"""
            <div class="cv-panel">
                <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:8px;">
                    <b style="color:#0F172A;">{chosen.file_name}</b>
                    {status_badge_html(chosen.processing_status)}
                </div>
                <div style="font-size:0.83rem;color:#334155;line-height:1.75;">
                    <b>Runtime:</b> {pm.get('processor_runtime', 'Unknown')}<br/>
                    <b>Request ID:</b> <code>{pm.get('lambda_request_id', 'N/A')}</code><br/>
                    <b>Trigger:</b> <code>{pm.get('trigger_source', 'N/A')}</code><br/>
                    <b>Simulated:</b> <code>{pm.get('simulated', cfg.is_local_mode)}</code><br/>
                    <b>Summary:</b> {pm.get('summary', 'Not processed')}
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )
        if st.button("Invoke Processor for Object", icon=":material/play_arrow:", type="primary"):
            try:
                res = services.lambda_svc.trigger_file_processing(chosen)
                st.success(f"Completed with status {res.status} in {res.duration_ms} ms.")
                st.rerun()
            except Exception as exc:
                st.error(f"Invocation failed: {exc}")

    with right:
        st.markdown("**DynamoDB `processing_metadata` Payload**")
        st.json(pm if pm else {"info": "No metadata extracted yet."})

st.markdown("---")
st.markdown("### API Gateway Route Tester")
st.caption(
    "Send test requests to REST routes (`/health`, `/files`, `/files/{id}/process`). "
    + (
        "Currently routed to the Local REST Simulator."
        if cfg.is_local_mode
        else f"Target base URL: `{cfg.api_gateway_url or 'Not Configured'}`."
    )
)

api_c1, api_c2, api_c3 = st.columns([1.0, 2.2, 1.0])
with api_c1:
    api_method = st.selectbox("Method", ["GET", "POST"])
with api_c2:
    default_id = files[0].file_id if files else "cv-sample-id"
    route_presets = [
        "/health",
        "/files",
        f"/files/{default_id}",
        f"/files/{default_id}/process",
        f"/files/{default_id}/presign",
    ]
    api_path = st.selectbox("Route", options=route_presets)
with api_c3:
    st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
    send_req = st.button("Send Request", width="stretch")

if send_req:
    api_res = services.api.call_endpoint(api_method, api_path)
    st.markdown(
        f"**HTTP {api_res['status_code']}** &middot; "
        f"`{api_res['latency_ms']} ms` &middot; "
        f"`{api_res['endpoint']}` &middot; "
        f"Simulated: `{api_res['simulated']}`"
    )
    st.json(api_res["body"])
