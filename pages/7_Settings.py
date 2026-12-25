"""Page 7: Settings, AWS Connectivity Health Check, Mode Switcher & Logs."""

from __future__ import annotations

import streamlit as st

from modules.config import AppConfig
from modules.logger import get_recent_logs
from modules.ui_components import (
    get_app_config,
    init_page,
    set_app_config,
    status_badge_html,
)

services = init_page(
    title="Settings",
    subtitle="Configure Local Demo or AWS Cloud runtime, run connectivity diagnostics, and inspect logs.",
    icon=":material/settings:",
)

cfg = get_app_config()

tab_mode, tab_health, tab_demo, tab_logs = st.tabs(
    ["Environment & AWS", "Health Check", "Local Demo Data", "Application Logs"]
)

with tab_mode:
    st.markdown("### Runtime Configuration")
    st.info(
        "AWS access keys are never accepted in UI forms or stored in code. "
        "Configure credentials through `aws configure` (`AWS_PROFILE`), environment variables, or an IAM Role."
    )

    with st.form("cloudvault_settings_form"):
        c1, c2 = st.columns(2)
        with c1:
            app_mode = st.selectbox(
                "Operating Mode",
                options=["local", "aws"],
                index=0 if cfg.is_local_mode else 1,
                format_func=lambda m: (
                    "Local Demo Mode (SQLite + Local Storage)"
                    if m == "local"
                    else "AWS Cloud Mode (Live Boto3 S3 / DynamoDB / Lambda)"
                ),
            )
            aws_region = st.text_input("AWS Region", value=cfg.aws_region)
            aws_profile = st.text_input(
                "AWS CLI Profile (Optional)",
                value=cfg.aws_profile or "",
                placeholder="Blank uses default AWS credential chain",
            )
            s3_bucket = st.text_input(
                "S3 Bucket Name",
                value=cfg.s3_bucket_name,
                placeholder="cloudvault-storage-dev-<account-id>-us-east-1",
            )
            lambda_name = st.text_input(
                "Lambda Function Name",
                value=cfg.lambda_function_name,
            )

        with c2:
            ddb_files = st.text_input("DynamoDB Files Table", value=cfg.dynamodb_table_name)
            ddb_acts = st.text_input("DynamoDB Activities Table", value=cfg.dynamodb_activities_table)
            ddb_shares = st.text_input("DynamoDB Shares Table", value=cfg.dynamodb_shares_table)
            api_url = st.text_input(
                "API Gateway Base URL (Optional)",
                value=cfg.api_gateway_url,
                placeholder="https://xxxxxxxx.execute-api.us-east-1.amazonaws.com/dev",
            )
            q1, q2 = st.columns(2)
            with q1:
                max_mb = st.number_input("Max File Size (MB)", min_value=1, max_value=200, value=cfg.max_file_size_mb)
            with q2:
                quota_mb = st.number_input("Storage Quota (MB)", min_value=10, max_value=50000, value=cfg.storage_quota_mb)

        submitted = st.form_submit_button("Apply Configuration", type="primary")
        if submitted:
            updated = AppConfig(
                app_mode=app_mode,
                aws_region=aws_region.strip() or "us-east-1",
                aws_profile=aws_profile.strip() or None,
                s3_bucket_name=s3_bucket.strip(),
                dynamodb_table_name=ddb_files.strip() or "CloudVaultFiles",
                dynamodb_activities_table=ddb_acts.strip() or "CloudVaultActivities",
                dynamodb_shares_table=ddb_shares.strip() or "CloudVaultShares",
                lambda_function_name=lambda_name.strip() or "cloudvault-file-processor",
                api_gateway_url=api_url.strip().rstrip("/"),
                api_gateway_api_key=cfg.api_gateway_api_key,
                max_file_size_mb=int(max_mb),
                storage_quota_mb=int(quota_mb),
                default_presigned_expiry=cfg.default_presigned_expiry,
                local_data_dir=cfg.local_data_dir,
                log_level=cfg.log_level,
            )
            set_app_config(updated)
            st.success(f"Configuration saved. Active mode: {updated.mode_label}.")
            st.rerun()

    st.markdown("### Generated `.env` Snippet (No Secrets)")
    st.code(cfg.to_env_snippet(), language="bash")

with tab_health:
    st.markdown("### Connectivity & IAM Diagnostics")
    st.caption("Verifies STS caller identity, S3 bucket access, DynamoDB table status, Lambda state, and API Gateway `/health`.")
    if st.button("Run Health Check", icon=":material/health_and_safety:", type="primary"):
        checks = services.check_all_services()
        for item in checks:
            badge = status_badge_html(
                "SIMULATED" if item["simulated"] else ("ACTIVE" if item["ok"] else "ERROR")
            )
            st.markdown(
                f"""
                <div class="cv-panel" style="padding:13px 16px;margin-bottom:8px;">
                    <div style="display:flex;justify-content:space-between;align-items:center;">
                        <b style="color:#0F172A;font-size:0.88rem;">{item['service']}</b>
                        {badge}
                    </div>
                    <div style="font-size:0.82rem;color:#475569;margin-top:5px;">{item['message']}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )

with tab_demo:
    st.markdown("### Local Sandbox Storage")
    st.caption(f"Local storage directory: `{cfg.local_data_path}`")
    d1, d2 = st.columns(2)
    with d1:
        if st.button("Load Sample Dataset (6 Files)", width="stretch", type="primary"):
            st.session_state["cv_user_cleared_demo"] = False
            count = services.local_engine.seed_demo_data()
            st.success(f"Loaded {count} sample files and ran local metadata extraction.")
            st.rerun()
    with d2:
        confirm_reset = st.checkbox("Confirm clearing all local files and SQLite records")
        if st.button(
            "Reset Local Storage",
            icon=":material/delete:",
            width="stretch",
            disabled=not confirm_reset,
        ):
            st.session_state["cv_user_cleared_demo"] = True
            services.local_engine.reset_all()
            st.success("Cleared local storage, metadata, shares, and activity logs.")
            st.rerun()

with tab_logs:
    st.markdown("### Application Logs (`cloudvault`)")
    log_limit = st.slider("Lines to display", min_value=20, max_value=200, value=60, step=20)
    logs = get_recent_logs(limit=log_limit)
    if logs:
        st.code("\n".join(logs), language="text")
    else:
        st.caption("No log entries recorded in this session yet.")
