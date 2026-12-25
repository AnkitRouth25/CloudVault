"""CloudVault — Main Application Entrypoint.

Run with:
    streamlit run app.py
"""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.analytics import (
    build_file_type_donut,
    build_storage_by_category_chart,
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
    title="Overview",
    subtitle="Object storage summary, recent uploads, and connected AWS service status.",
    icon=":material/cloud:",
)

cfg = services.config

try:
    files = services.db.list_files()
    shares = services.db.list_share_links()
    activities = services.db.get_recent_activities(limit=6)
except Exception as exc:
    render_aws_connection_fallback(services, exc)
    st.stop()

summary = compute_storage_summary(files, shares, cfg.storage_quota_bytes)

# Action Toolbar
q1, q2, q3, q4 = st.columns(4)
with q1:
    if st.button("Upload Files", icon=":material/cloud_upload:", width="stretch", type="primary"):
        st.switch_page("pages/3_Upload_Files.py")
with q2:
    if st.button("Browse Files", icon=":material/folder:", width="stretch"):
        st.switch_page("pages/2_My_Files.py")
with q3:
    if st.button("Processing Queue", icon=":material/memory:", width="stretch"):
        st.switch_page("pages/4_File_Processing.py")
with q4:
    if st.button("Storage Analytics", icon=":material/bar_chart:", width="stretch"):
        st.switch_page("pages/6_Analytics.py")

st.markdown("")

# KPI Metrics Row
c1, c2, c3, c4 = st.columns(4)
with c1:
    render_kpi_card(
        "Stored Objects",
        str(summary["total_files"]),
        f"{summary['total_downloads']} downloads recorded",
    )
with c2:
    render_kpi_card(
        "Storage Used",
        summary["total_bytes_human"],
        f"{summary['raw_quota_pct']:.2f}% of {summary['quota_bytes_human']} quota",
    )
with c3:
    render_kpi_card(
        "Metadata Processed",
        f"{summary['completed_count']}/{summary['total_files']}",
        f"{summary['success_rate']}% success · {summary['avg_processing_ms']} ms avg",
    )
with c4:
    render_kpi_card(
        "Active Share Links",
        str(summary["active_shares"]),
        f"{summary['total_shares']} total presigned URLs issued",
    )

st.markdown("")

# Charts Row
col_left, col_right = st.columns(2)
with col_left:
    st.plotly_chart(build_file_type_donut(files), width="stretch")
with col_right:
    st.plotly_chart(build_storage_by_category_chart(files), width="stretch")

# Recent Objects + Audit Activity
r_left, r_right = st.columns([1.35, 1.0])
with r_left:
    st.markdown("### Recent Objects")
    if files:
        rows = [
            {
                "File Name": f.file_name,
                "Type": f.file_extension.upper(),
                "Size": format_bytes(f.file_size),
                "Status": f.processing_status,
                "Extracted Summary": f.processing_metadata.get("summary", "Pending"),
            }
            for f in files[:6]
        ]
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    else:
        st.info("No objects stored yet. Open Upload to add files.")

with r_right:
    st.markdown("### Recent Activity")
    if activities:
        for act in activities[:5]:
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
    else:
        st.caption("No activity events recorded.")

st.markdown("---")
st.markdown("### Connected Services")
health_items = services.check_all_services()
h_cols = st.columns(len(health_items))
for col, item in zip(h_cols, health_items):
    badge = status_badge_html("SIMULATED" if item["simulated"] else ("ACTIVE" if item["ok"] else "ERROR"))
    with col:
        st.markdown(
            f"""
            <div class="cv-panel" style="min-height:112px;">
                <div style="font-weight:600;font-size:0.82rem;color:#0F172A;margin-bottom:6px;">{item['service']}</div>
                <div style="margin-bottom:6px;">{badge}</div>
                <div style="font-size:0.75rem;color:#64748B;line-height:1.4;">{item['message']}</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
