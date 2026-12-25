"""Shared Streamlit UI components, clean console navigation, and session helpers."""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path
from typing import Optional

import streamlit as st

from modules.config import AppConfig, PROJECT_ROOT
from modules.file_processor import format_bytes
from modules.service_factory import CloudVaultServices, build_services

LOGO_SVG = """
<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round">
  <path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>
</svg>
"""


def get_app_config() -> AppConfig:
    """Return active session AppConfig, initialized from environment on first load."""
    if "cloudvault_config" not in st.session_state:
        st.session_state["cloudvault_config"] = AppConfig()
    return st.session_state["cloudvault_config"]


def set_app_config(config: AppConfig) -> None:
    """Update session AppConfig and rebuild service bindings."""
    st.session_state["cloudvault_config"] = config
    st.session_state["cloudvault_services"] = build_services(config)


def get_services() -> CloudVaultServices:
    """Return initialized CloudVaultServices bound to active AppConfig."""
    cfg = get_app_config()
    services: Optional[CloudVaultServices] = st.session_state.get("cloudvault_services")
    if services is None or services.config is not cfg:
        services = build_services(cfg)
        st.session_state["cloudvault_services"] = services
    return services


def ensure_demo_data_if_first_visit(services: CloudVaultServices) -> None:
    """Seed realistic sample files on first Local Demo visit unless cleared manually."""
    if not services.config.is_local_mode:
        return
    if st.session_state.get("cv_user_cleared_demo", False):
        return
    try:
        if not services.db.list_files():
            services.local_engine.seed_demo_data()
    except Exception:
        pass


def inject_custom_css() -> None:
    """Load the developer console stylesheet."""
    css_path: Path = PROJECT_ROOT / "assets" / "styles.css"
    if css_path.exists():
        css = css_path.read_text(encoding="utf-8")
        st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)


def init_page(
    title: str,
    subtitle: str,
    icon: str = ":material/cloud:",
    show_header: bool = True,
) -> CloudVaultServices:
    """Initialize page config, stylesheet, sidebar nav, environment bar, and header."""
    st.set_page_config(
        page_title=f"{title} — CloudVault",
        page_icon=icon,
        layout="wide",
        initial_sidebar_state="expanded",
    )
    inject_custom_css()
    services = get_services()
    ensure_demo_data_if_first_visit(services)
    render_sidebar(services)
    render_mode_banner(services.config)
    if show_header:
        render_page_header(title, subtitle)
    return services


def _safe_page_link(page_path: str, label: str, icon: str) -> None:
    """Render native st.page_link with Material icon, falling back safely in isolated tests."""
    try:
        st.page_link(page_path, label=label, icon=icon)
    except Exception:
        if st.button(label, key=f"nav_fallback_{page_path}", width="stretch"):
            st.switch_page(page_path)


def render_sidebar(services: CloudVaultServices) -> None:
    """Render minimal brand mark, Material-icon navigation, mode toggle, and storage usage."""
    cfg = services.config
    with st.sidebar:
        st.markdown(
            f"""
            <div class="cv-brand-row">
                <div class="cv-brand-mark">{LOGO_SVG}</div>
                <div>
                    <div class="cv-brand-name">CloudVault</div>
                    <div class="cv-brand-sub">Object Storage Console</div>
                </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        st.markdown('<div class="cv-nav-label">Storage</div>', unsafe_allow_html=True)
        _safe_page_link("app.py", "Overview", ":material/home:")
        _safe_page_link("pages/1_Dashboard.py", "Dashboard", ":material/dashboard:")
        _safe_page_link("pages/2_My_Files.py", "Files", ":material/folder:")
        _safe_page_link("pages/3_Upload_Files.py", "Upload", ":material/cloud_upload:")

        st.markdown('<div class="cv-nav-label">Pipeline</div>', unsafe_allow_html=True)
        _safe_page_link("pages/4_File_Processing.py", "Processing", ":material/memory:")
        _safe_page_link("pages/5_Shared_Files.py", "Shared Links", ":material/link:")
        _safe_page_link("pages/6_Analytics.py", "Analytics", ":material/bar_chart:")

        st.markdown('<div class="cv-nav-label">System</div>', unsafe_allow_html=True)
        _safe_page_link("pages/7_Settings.py", "Settings", ":material/settings:")
        _safe_page_link("pages/8_About_Project.py", "Architecture", ":material/architecture:")

        st.divider()

        st.markdown('<div class="cv-nav-label" style="margin-top:0;">Environment</div>', unsafe_allow_html=True)
        mode_choice = st.radio(
            "Environment",
            options=["local", "aws"],
            index=0 if cfg.is_local_mode else 1,
            format_func=lambda m: "Local Demo" if m == "local" else "AWS Cloud",
            horizontal=True,
            label_visibility="collapsed",
            key="sidebar_mode_selector",
        )
        if mode_choice != cfg.app_mode:
            cfg.app_mode = mode_choice
            set_app_config(cfg)
            st.rerun()

        if cfg.is_local_mode:
            st.caption("Local SQLite & disk storage (simulated AWS)")
        else:
            st.caption(f"AWS `{cfg.aws_region}` · `{cfg.s3_bucket_name or 'bucket unset'}`")

        st.divider()

        try:
            files = services.db.list_files()
            used_bytes = sum(f.file_size for f in files)
            quota_bytes = cfg.storage_quota_bytes
            pct = min(1.0, used_bytes / quota_bytes) if quota_bytes > 0 else 0.0
            st.markdown(
                f"<div style='font-size:0.76rem;font-weight:600;color:#334155;margin-bottom:4px;'>"
                f"Storage Quota ({pct * 100:.2f}%)</div>",
                unsafe_allow_html=True,
            )
            st.progress(pct)
            st.caption(f"{format_bytes(used_bytes)} of {format_bytes(quota_bytes)} · {len(files)} objects")
        except Exception:
            st.caption("Storage stats unavailable until AWS is configured.")


def render_mode_banner(config: AppConfig) -> None:
    """Display an understated, honest environment strip distinguishing Local vs AWS."""
    if config.is_local_mode:
        st.markdown(
            """
            <div class="cv-env-bar">
                <div>
                    <span class="cv-env-dot cv-dot-local"></span>
                    <strong>Local Demo Mode</strong> &nbsp;·&nbsp;
                    S3, DynamoDB, Lambda, and presigned URLs are running against local SQLite &amp; disk storage (simulated AWS).
                </div>
                <div style="color:#64748B;font-size:0.76rem;">No AWS charges</div>
            </div>
            """,
            unsafe_allow_html=True,
        )
    else:
        issues = config.aws_configuration_issues()
        warn = f" &nbsp;·&nbsp; <span style='color:#B91C1C'>Missing: {', '.join(issues)}</span>" if issues else ""
        st.markdown(
            f"""
            <div class="cv-env-bar">
                <div>
                    <span class="cv-env-dot cv-dot-aws"></span>
                    <strong>AWS Cloud Mode</strong> &nbsp;·&nbsp;
                    Region <code>{html.escape(config.aws_region)}</code> &nbsp;·&nbsp;
                    Bucket <code>{html.escape(config.s3_bucket_name or 'not set')}</code>{warn}
                </div>
                <div style="color:#047857;font-size:0.76rem;font-weight:500;">Live Boto3</div>
            </div>
            """,
            unsafe_allow_html=True,
        )


def render_aws_connection_fallback(services: CloudVaultServices, error: Exception) -> None:
    """Display a clean configuration prompt when AWS Cloud Mode lacks credentials."""
    cfg = services.config
    issues = cfg.aws_configuration_issues()
    issue_items = (
        "".join(f"<li>{html.escape(i)}</li>" for i in issues)
        if issues
        else "<li>Verify your AWS CLI profile (<code>aws configure</code>) or IAM permissions.</li>"
    )
    st.markdown(
        f"""
        <div class="cv-panel" style="border-left: 3px solid #D97706;">
            <div class="cv-panel-title">AWS Credentials Not Configured</div>
            <div style="font-size:0.86rem;color:#475569;margin-bottom:10px;">
                CloudVault is set to <b>AWS Cloud Mode</b>, but Boto3 returned:
                <code>{html.escape(str(error))}</code>
            </div>
            <ul style="font-size:0.83rem;color:#475569;margin:0 0 4px 18px;padding:0;line-height:1.6;">
                {issue_items}
                <li>Configure credentials via <code>aws configure</code> or set <code>AWS_PROFILE</code> in <code>.env</code>.</li>
                <li>Deploy <code>infrastructure/cloudformation.yaml</code> and enter outputs in Settings.</li>
            </ul>
        </div>
        """,
        unsafe_allow_html=True,
    )
    c1, c2, _ = st.columns([1.2, 1.0, 2.0])
    with c1:
        if st.button("Switch to Local Demo Mode", type="primary", width="stretch"):
            cfg.app_mode = "local"
            set_app_config(cfg)
            st.rerun()
    with c2:
        if st.button("Open Settings", width="stretch"):
            st.switch_page("pages/7_Settings.py")


def render_page_header(title: str, subtitle: str) -> None:
    st.markdown(
        f"""
        <div class="cv-header-row">
            <div>
                <h1 class="cv-page-title">{html.escape(title)}</h1>
                <p class="cv-page-desc">{html.escape(subtitle)}</p>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_kpi_card(
    label: str,
    value: str,
    subtext: str = "",
    icon: str = "",
    accent: str = "",
) -> None:
    """Render a clean, restrained developer-console metric card (ignores legacy decorative args)."""
    _ = icon, accent
    st.markdown(
        f"""
        <div class="cv-metric-card">
            <div class="cv-metric-label">{html.escape(label)}</div>
            <div class="cv-metric-value">{html.escape(str(value))}</div>
            <div class="cv-metric-sub">{html.escape(subtext)}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def status_badge_html(status: str) -> str:
    upper = status.upper()
    if upper in {"COMPLETED", "ACTIVE", "SUCCESS"}:
        cls = "cv-pill-green"
    elif upper in {"PROCESSING", "SIMULATED"}:
        cls = "cv-pill-blue"
    elif upper in {"PENDING", "EXPIRED"}:
        cls = "cv-pill-amber"
    elif upper in {"FAILED", "REVOKED", "ERROR"}:
        cls = "cv-pill-red"
    else:
        cls = "cv-pill-gray"
    return f'<span class="cv-pill {cls}">{html.escape(upper)}</span>'


def format_timestamp(iso_str: str) -> str:
    """Format ISO-8601 timestamp into concise UTC display string."""
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_str)
        return dt.strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return iso_str[:19]
