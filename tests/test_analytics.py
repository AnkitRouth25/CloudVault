"""Unit tests for analytics KPI computations and Plotly chart builders."""

from __future__ import annotations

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
from modules.local_storage import LocalStorageEngine


def test_analytics_summary_and_charts_with_seeded_data(local_engine: LocalStorageEngine) -> None:
    count = local_engine.seed_demo_data()
    assert count == 6
    files = local_engine.list_files()
    shares = local_engine.list_share_links()

    summary = compute_storage_summary(files, shares, quota_bytes=50 * 1024 * 1024)
    assert summary["total_files"] == 6
    assert summary["completed_count"] == 6
    assert summary["success_rate"] == 100.0
    assert summary["total_bytes"] > 0

    df = build_category_breakdown_df(files)
    assert not df.empty
    assert set(df["Category"]).issuperset({"Documents", "Images", "Data", "Archives"})

    # Ensure every Plotly figure builds cleanly without exceptions
    for fig in (
        build_file_type_donut(files),
        build_storage_by_category_chart(files),
        build_storage_gauge(summary["total_bytes"], summary["quota_bytes"]),
        build_upload_timeline_chart(files),
        build_file_size_distribution_chart(files),
        build_largest_files_chart(files),
    ):
        assert fig is not None
        assert hasattr(fig, "to_dict")


def test_analytics_handles_empty_workspace() -> None:
    summary = compute_storage_summary([], [], quota_bytes=1024)
    assert summary["total_files"] == 0
    assert summary["success_rate"] == 0.0
    assert build_file_type_donut([]) is not None
    assert build_upload_timeline_chart([]) is not None
