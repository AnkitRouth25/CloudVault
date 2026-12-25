"""Storage analytics calculations and clean interactive Plotly visualizations."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime
from typing import Any, Dict, List

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

from modules.file_processor import format_bytes
from modules.models import FileRecord, ShareLink

# Restrained corporate palette (no neon gradients)
PALETTE = ["#2563EB", "#0D9488", "#475569", "#D97706", "#4F46E5", "#64748B", "#0284C7"]

CATEGORY_COLORS = {
    "Documents": "#2563EB",
    "Images": "#0D9488",
    "Data": "#4F46E5",
    "Archives": "#D97706",
    "Other": "#64748B",
}

BASE_LAYOUT: Dict[str, Any] = dict(
    paper_bgcolor="#FFFFFF",
    plot_bgcolor="#FFFFFF",
    font=dict(family="Inter, -apple-system, BlinkMacSystemFont, sans-serif", color="#334155", size=12),
    title_font=dict(size=14, color="#0F172A"),
    margin=dict(l=20, r=20, t=46, b=20),
    legend=dict(orientation="h", yanchor="bottom", y=-0.22, xanchor="center", x=0.5),
)


def compute_storage_summary(
    files: List[FileRecord],
    shares: List[ShareLink],
    quota_bytes: int,
) -> Dict[str, Any]:
    """Compute top-level storage, processing, and sharing KPIs."""
    total_files = len(files)
    total_bytes = sum(f.file_size for f in files)
    avg_bytes = int(total_bytes / total_files) if total_files else 0
    quota_pct = round((total_bytes / quota_bytes) * 100, 2) if quota_bytes > 0 else 0.0

    status_counts = Counter(f.processing_status for f in files)
    completed = status_counts.get("COMPLETED", 0)
    failed = status_counts.get("FAILED", 0)
    pending = status_counts.get("PENDING", 0) + status_counts.get("PROCESSING", 0)
    success_rate = round((completed / total_files) * 100, 1) if total_files else 0.0

    durations = [
        float(f.processing_metadata["processing_duration_ms"])
        for f in files
        if isinstance(f.processing_metadata, dict)
        and "processing_duration_ms" in f.processing_metadata
    ]
    avg_proc_ms = round(sum(durations) / len(durations), 2) if durations else 0.0

    active_shares = sum(1 for s in shares if s.status_label == "ACTIVE")
    total_downloads = sum(f.download_count for f in files)

    return {
        "total_files": total_files,
        "total_bytes": total_bytes,
        "total_bytes_human": format_bytes(total_bytes),
        "avg_bytes": avg_bytes,
        "avg_bytes_human": format_bytes(avg_bytes),
        "quota_bytes": quota_bytes,
        "quota_bytes_human": format_bytes(quota_bytes),
        "quota_pct": min(quota_pct, 100.0),
        "raw_quota_pct": quota_pct,
        "completed_count": completed,
        "pending_count": pending,
        "failed_count": failed,
        "success_rate": success_rate,
        "avg_processing_ms": avg_proc_ms,
        "active_shares": active_shares,
        "total_shares": len(shares),
        "total_downloads": total_downloads,
    }


def build_category_breakdown_df(files: List[FileRecord]) -> pd.DataFrame:
    """Aggregate count and storage by file category."""
    if not files:
        return pd.DataFrame(columns=["Category", "File Count", "Total Bytes", "Storage (MB)", "Avg Size (KB)"])

    buckets: Dict[str, List[int]] = defaultdict(list)
    for f in files:
        buckets[f.file_category].append(f.file_size)

    rows = []
    for cat, sizes in sorted(buckets.items(), key=lambda kv: sum(kv[1]), reverse=True):
        total = sum(sizes)
        rows.append(
            {
                "Category": cat,
                "File Count": len(sizes),
                "Total Bytes": total,
                "Storage (MB)": round(total / (1024 * 1024), 4),
                "Storage Human": format_bytes(total),
                "Avg Size (KB)": round((total / len(sizes)) / 1024, 2),
            }
        )
    return pd.DataFrame(rows)


def build_file_type_donut(files: List[FileRecord]) -> go.Figure:
    """Create donut chart of file extensions."""
    fig = go.Figure()
    if not files:
        fig.add_annotation(text="No files uploaded yet", showarrow=False, font=dict(size=13, color="#64748B"))
        fig.update_layout(**BASE_LAYOUT, title="File Types", height=320)
        return fig

    counts = Counter(f.file_extension.upper() for f in files)
    labels = list(counts.keys())
    values = list(counts.values())

    fig = go.Figure(
        data=[
            go.Pie(
                labels=labels,
                values=values,
                hole=0.64,
                marker=dict(colors=PALETTE[: len(labels)], line=dict(color="#FFFFFF", width=2)),
                textinfo="label+percent",
                hovertemplate="<b>.%{label}</b><br>Files: %{value}<br>Share: %{percent}<extra></extra>",
            )
        ]
    )
    fig.add_annotation(
        text=f"<b>{len(files)}</b><br><span style='font-size:11px;color:#64748B'>Objects</span>",
        showarrow=False,
        font=dict(size=18, color="#0F172A"),
    )
    fig.update_layout(**BASE_LAYOUT, title="File Type Distribution", height=320)
    return fig


def build_storage_by_category_chart(files: List[FileRecord]) -> go.Figure:
    """Create bar chart of storage consumed per file category."""
    df = build_category_breakdown_df(files)
    if df.empty:
        fig = go.Figure()
        fig.add_annotation(text="No storage data yet", showarrow=False, font=dict(color="#64748B"))
        fig.update_layout(**BASE_LAYOUT, title="Storage by Category", height=320)
        return fig

    df["Storage (KB)"] = (df["Total Bytes"] / 1024.0).round(2)
    colors = [CATEGORY_COLORS.get(cat, "#2563EB") for cat in df["Category"]]

    fig = go.Figure(
        data=[
            go.Bar(
                x=df["Category"],
                y=df["Storage (KB)"],
                marker=dict(color=colors, cornerradius=4),
                text=df["Storage Human"],
                textposition="outside",
                hovertemplate="<b>%{x}</b><br>Storage: %{text}<br>Files: %{customdata}<extra></extra>",
                customdata=df["File Count"],
            )
        ]
    )
    fig.update_layout(
        **BASE_LAYOUT,
        title="Storage by Category",
        yaxis_title="Size (KB)",
        xaxis_title="",
        height=320,
        showlegend=False,
    )
    fig.update_yaxes(gridcolor="#F1F5F9", zerolinecolor="#E2E8F0")
    fig.update_xaxes(linecolor="#E2E8F0")
    return fig


def build_storage_gauge(used_bytes: int, quota_bytes: int) -> go.Figure:
    """Build a restrained quota gauge indicator."""
    pct = round((used_bytes / quota_bytes) * 100, 2) if quota_bytes > 0 else 0.0
    bar_color = "#2563EB" if pct < 75 else ("#D97706" if pct < 90 else "#DC2626")

    fig = go.Figure(
        go.Indicator(
            mode="gauge+number",
            value=min(pct, 100.0),
            number={"suffix": "%", "font": {"size": 26, "color": "#0F172A"}},
            title={
                "text": f"Quota Used ({format_bytes(used_bytes)} / {format_bytes(quota_bytes)})",
                "font": {"size": 12.5, "color": "#475569"},
            },
            gauge={
                "axis": {"range": [0, 100], "tickcolor": "#94A3B8"},
                "bar": {"color": bar_color},
                "bgcolor": "#F1F5F9",
                "borderwidth": 0,
                "steps": [
                    {"range": [0, 75], "color": "#EFF6FF"},
                    {"range": [75, 90], "color": "#FFFBEB"},
                    {"range": [90, 100], "color": "#FEF2F2"},
                ],
            },
        )
    )
    fig.update_layout(
        paper_bgcolor="#FFFFFF",
        font=dict(family="Inter, sans-serif", color="#334155"),
        margin=dict(l=24, r=24, t=48, b=16),
        height=320,
    )
    return fig


def build_upload_timeline_chart(files: List[FileRecord]) -> go.Figure:
    """Create daily upload count and storage volume timeline."""
    if not files:
        fig = go.Figure()
        fig.add_annotation(text="No upload history yet", showarrow=False, font=dict(color="#64748B"))
        fig.update_layout(**BASE_LAYOUT, title="Upload Activity Over Time", height=320)
        return fig

    daily_counts: Dict[str, int] = defaultdict(int)
    daily_kb: Dict[str, float] = defaultdict(float)

    for f in files:
        try:
            day = datetime.fromisoformat(f.upload_timestamp).strftime("%Y-%m-%d")
        except ValueError:
            day = f.upload_timestamp[:10]
        daily_counts[day] += 1
        daily_kb[day] += f.file_size / 1024.0

    days = sorted(daily_counts.keys())
    counts = [daily_counts[d] for d in days]
    kbs = [round(daily_kb[d], 2) for d in days]

    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=days,
            y=counts,
            name="Uploads",
            marker=dict(color="#2563EB", cornerradius=4),
            hovertemplate="<b>%{x}</b><br>Uploads: %{y}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=days,
            y=kbs,
            name="Volume (KB)",
            yaxis="y2",
            mode="lines+markers",
            line=dict(color="#0D9488", width=2),
            marker=dict(size=6),
            hovertemplate="<b>%{x}</b><br>Volume: %{y:.2f} KB<extra></extra>",
        )
    )
    fig.update_layout(
        **BASE_LAYOUT,
        title="Upload Activity Over Time",
        xaxis_title="Date (UTC)",
        yaxis=dict(title="Files", gridcolor="#F1F5F9", zerolinecolor="#E2E8F0"),
        yaxis2=dict(title="Volume (KB)", overlaying="y", side="right", showgrid=False),
        height=330,
    )
    return fig


def build_file_size_distribution_chart(files: List[FileRecord]) -> go.Figure:
    """Create file size distribution histogram by category."""
    if not files:
        fig = go.Figure()
        fig.add_annotation(text="No files available", showarrow=False, font=dict(color="#64748B"))
        fig.update_layout(**BASE_LAYOUT, title="File Size Distribution", height=320)
        return fig

    df = pd.DataFrame(
        [
            {
                "File": f.file_name,
                "Size (KB)": round(f.file_size / 1024.0, 2),
                "Category": f.file_category,
            }
            for f in files
        ]
    )
    fig = px.histogram(
        df,
        x="Size (KB)",
        color="Category",
        nbins=min(12, max(4, len(files))),
        color_discrete_map=CATEGORY_COLORS,
        title="File Size Distribution (KB)",
    )
    fig.update_layout(**BASE_LAYOUT, height=330, bargap=0.15)
    fig.update_yaxes(title="File Count", gridcolor="#F1F5F9")
    return fig


def build_largest_files_chart(files: List[FileRecord], top_n: int = 8) -> go.Figure:
    """Horizontal bar chart showing top largest stored files."""
    if not files:
        fig = go.Figure()
        fig.add_annotation(text="No files available", showarrow=False, font=dict(color="#64748B"))
        fig.update_layout(**BASE_LAYOUT, title="Largest Objects", height=320)
        return fig

    top_files = sorted(files, key=lambda f: f.file_size, reverse=True)[:top_n]
    top_files.reverse()

    names = [f.file_name if len(f.file_name) <= 28 else f.file_name[:25] + "..." for f in top_files]
    sizes_kb = [round(f.file_size / 1024.0, 2) for f in top_files]
    labels = [format_bytes(f.file_size) for f in top_files]
    colors = [CATEGORY_COLORS.get(f.file_category, "#2563EB") for f in top_files]

    fig = go.Figure(
        go.Bar(
            x=sizes_kb,
            y=names,
            orientation="h",
            marker=dict(color=colors, cornerradius=4),
            text=labels,
            textposition="outside",
            hovertemplate="<b>%{y}</b><br>Size: %{text}<extra></extra>",
        )
    )
    fig.update_layout(
        **BASE_LAYOUT,
        title=f"Top {len(top_files)} Largest Objects",
        xaxis_title="Size (KB)",
        height=330,
        showlegend=False,
    )
    fig.update_xaxes(gridcolor="#F1F5F9")
    return fig
