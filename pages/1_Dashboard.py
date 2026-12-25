"""Page 1: Storage & Operations Dashboard."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.analytics import (
    build_file_type_donut,
    build_storage_by_category_chart,
    build_storage_gauge,
    compute_storage_summary,
)
from modules.file_processor import format_bytes
from modules.ui_components import (
    format_timestamp,
    init_page,
    render_aws_connection_fallback,
    render_kpi_card,
    status_badge_html,
)

services = init_page(
    title="Dashboard",
    subtitle="Storage capacity, file type breakdown, processing latency, and recent audit logs.",
    icon=":material/dashboard:",
)

cfg = services.config

try:
    files = services.db.list_files()
    shares = services.db.list_share_links()
    activities = services.db.get_recent_activities(limit=12)
except Exception as exc:
    render_aws_connection_fallback(services, exc)
    st.stop()

summary = compute_storage_summary(files, shares, cfg.storage_quota_bytes)

if cfg.is_local_mode and not files:
    st.info("Local storage is empty. Upload files or load sample records to populate the dashboard.")
    b1, b2 = st.columns([1.2, 3])
    with b1:
        if st.button("Load Sample Files", type="primary"):
            st.session_state["cv_user_cleared_demo"] = False
            services.local_engine.seed_demo_data()
            st.rerun()
    with b2:
        if st.button("Go to Upload"):
            st.switch_page("pages/3_Upload_Files.py")

k1, k2, k3, k4 = st.columns(4)
with k1:
    render_kpi_card("Uploaded Files", str(summary["total_files"]), f"Average size: {summary['avg_bytes_human']}")
with k2:
    render_kpi_card(
        "Storage Consumed",
        summary["total_bytes_human"],
        f"Quota: {summary['quota_bytes_human']} ({summary['raw_quota_pct']:.2f}%)",
    )
with k3:
    render_kpi_card(
        "Processing Completed",
        f"{summary['completed_count']}/{summary['total_files']}",
        f"Average duration: {summary['avg_processing_ms']} ms",
    )
with k4:
    render_kpi_card(
        "Active Share Links",
        str(summary["active_shares"]),
        f"Total downloads: {summary['total_downloads']}",
    )

st.markdown("")

v1, v2, v3 = st.columns([1.15, 1.25, 1.0])
with v1:
    st.plotly_chart(build_file_type_donut(files), width="stretch")
with v2:
    st.plotly_chart(build_storage_by_category_chart(files), width="stretch")
with v3:
    st.plotly_chart(
        build_storage_gauge(summary["total_bytes"], summary["quota_bytes"]),
        width="stretch",
    )

left_col, right_col = st.columns([1.35, 1.0])

with left_col:
    st.markdown("### Recent Uploads")
    if not files:
        st.caption("No uploaded files to display.")
    else:
        recent_rows = [
            {
                "File Name": f.file_name,
                "Type": f.file_extension.upper(),
                "Category": f.file_category,
                "Size": format_bytes(f.file_size),
                "Status": f.processing_status,
                "Uploaded": format_timestamp(f.upload_timestamp),
                "Summary": f.processing_metadata.get("summary", "Pending"),
            }
            for f in files[:8]
        ]
        st.dataframe(pd.DataFrame(recent_rows), width="stretch", hide_index=True)
        if st.button("Open File Manager", key="dash_to_files"):
            st.switch_page("pages/2_My_Files.py")

with right_col:
    st.markdown("### Activity Log")
    if not activities:
        st.caption("No activity events recorded yet.")
    else:
        for act in activities[:8]:
            badge = status_badge_html(act.status)
            st.markdown(
                f"""
                <div class="cv-log-item">
                    <div>
                        <div style="font-size:0.83rem;font-weight:600;color:#0F172A;">
                            {act.action} &middot; <span class="cv-mono" style="color:#2563EB;font-weight:500;">{act.file_name}</span>
                        </div>
                        <div style="font-size:0.76rem;color:#475569;margin-top:2px;">{act.details}</div>
                        <div style="font-size:0.71rem;color:#94A3B8;margin-top:3px;">{format_timestamp(act.timestamp)}</div>
                    </div>
                    <div>{badge}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
