"""Page 6: Storage Analytics & Interactive Charts."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.analytics import (
    build_category_breakdown_df,
    build_file_size_distribution_chart,
    build_file_type_donut,
    build_largest_files_chart,
    build_storage_by_category_chart,
    build_storage_gauge,
    build_upload_timeline_chart,
    compute_storage_summary,
)
from modules.ui_components import init_page, render_aws_connection_fallback, render_kpi_card

services = init_page(
    title="Storage Analytics",
    subtitle="Quota utilization, file categories, upload volume trends, and size distribution.",
    icon=":material/bar_chart:",
)

cfg = services.config

try:
    all_files = services.db.list_files()
    shares = services.db.list_share_links()
except Exception as exc:
    render_aws_connection_fallback(services, exc)
    st.stop()

if not all_files:
    st.info("No stored objects available for analytics yet.")
    st.stop()

categories = sorted({f.file_category for f in all_files})
selected_cats = st.multiselect(
    "Filter by Category",
    options=categories,
    default=categories,
)
files = [f for f in all_files if f.file_category in selected_cats]

summary = compute_storage_summary(files, shares, cfg.storage_quota_bytes)

k1, k2, k3, k4 = st.columns(4)
with k1:
    render_kpi_card("Objects Analyzed", str(summary["total_files"]), f"Out of {len(all_files)} total")
with k2:
    render_kpi_card("Storage Volume", summary["total_bytes_human"], f"{summary['raw_quota_pct']:.2f}% of quota")
with k3:
    render_kpi_card("Average Object Size", summary["avg_bytes_human"], f"Quota limit: {summary['quota_bytes_human']}")
with k4:
    render_kpi_card("Avg Extraction Time", f"{summary['avg_processing_ms']} ms", f"{summary['success_rate']}% success rate")

st.markdown("")

r1c1, r1c2, r1c3 = st.columns([1.0, 1.3, 1.1])
with r1c1:
    st.plotly_chart(
        build_storage_gauge(summary["total_bytes"], summary["quota_bytes"]),
        width="stretch",
    )
with r1c2:
    st.plotly_chart(build_storage_by_category_chart(files), width="stretch")
with r1c3:
    st.plotly_chart(build_file_type_donut(files), width="stretch")

st.plotly_chart(build_upload_timeline_chart(files), width="stretch")

r3c1, r3c2 = st.columns(2)
with r3c1:
    st.plotly_chart(build_file_size_distribution_chart(files), width="stretch")
with r3c2:
    st.plotly_chart(build_largest_files_chart(files), width="stretch")

st.markdown("### Category Breakdown")
cat_df = build_category_breakdown_df(files)
st.dataframe(cat_df, width="stretch", hide_index=True)

export_rows = [
    {
        "file_id": f.file_id,
        "file_name": f.file_name,
        "extension": f.file_extension,
        "category": f.file_category,
        "file_size_bytes": f.file_size,
        "processing_status": f.processing_status,
        "download_count": f.download_count,
        "upload_timestamp": f.upload_timestamp,
        "storage_mode": f.storage_mode,
    }
    for f in files
]
csv_bytes = pd.DataFrame(export_rows).to_csv(index=False).encode("utf-8")
st.download_button(
    "Export Report (CSV)",
    icon=":material/download:",
    data=csv_bytes,
    file_name="cloudvault_storage_analytics.csv",
    mime="text/csv",
)
