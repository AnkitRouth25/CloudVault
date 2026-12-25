"""Page 5: Secure File Sharing via Temporary Presigned S3 URLs."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from modules.file_processor import format_bytes
from modules.ui_components import (
    format_timestamp,
    init_page,
    render_aws_connection_fallback,
    status_badge_html,
)

services = init_page(
    title="Shared Links",
    subtitle="Generate time-limited S3 presigned URLs without exposing credentials or public bucket access.",
    icon=":material/link:",
)

cfg = services.config

st.markdown(
    """
    <div class="cv-panel">
        <div class="cv-panel-title">Private Bucket Sharing Model</div>
        <div style="font-size:0.84rem;color:#475569;line-height:1.55;">
            Buckets remain private with <code>BlockPublicAccess</code> enabled. Each share link signs a scoped
            <code>GetObject</code> request with an explicit expiration timestamp so recipients can download
            only the specified object until expiry.
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

try:
    files = services.db.list_files()
    shares = services.db.list_share_links()
except Exception as exc:
    render_aws_connection_fallback(services, exc)
    st.stop()

st.markdown("### Create Temporary Share Link")

if not files:
    st.info("Upload at least one file before generating a share link.")
else:
    col_file, col_exp, col_btn = st.columns([2.2, 1.4, 1.0])
    file_map = {f"{f.file_name} ({format_bytes(f.file_size)} · {f.file_id})": f for f in files}
    with col_file:
        selected_label = st.selectbox("Object to Share", options=list(file_map.keys()))
    with col_exp:
        expiry_preset = st.selectbox(
            "Expiration TTL",
            options=[
                ("5 Minutes", 300),
                ("15 Minutes", 900),
                ("1 Hour", 3600),
                ("6 Hours", 21600),
                ("24 Hours", 86400),
                ("Custom (seconds)", -1),
            ],
            index=2,
            format_func=lambda opt: opt[0],
        )
    custom_seconds = 3600
    if expiry_preset[1] == -1:
        custom_seconds = st.number_input(
            "Custom TTL in seconds (60 to 604800)",
            min_value=60,
            max_value=604800,
            value=1800,
            step=60,
        )
    final_expiry = custom_seconds if expiry_preset[1] == -1 else expiry_preset[1]

    with col_btn:
        st.markdown("<div style='height:28px'></div>", unsafe_allow_html=True)
        generate_clicked = st.button("Generate URL", icon=":material/link:", type="primary", width="stretch")

    if generate_clicked:
        chosen_file = file_map[selected_label]
        try:
            share = services.create_share_link_workflow(
                file_id=chosen_file.file_id,
                expiry_seconds=int(final_expiry),
            )
            mode_txt = " (Local Simulation)" if cfg.is_local_mode else " (AWS S3)"
            st.success(f"Presigned link created{mode_txt}. Expires at {format_timestamp(share.expires_at)}.")
            st.code(share.url, language="text")
            shares = services.db.list_share_links()
        except Exception as exc:
            st.error(f"Could not generate share link: {exc}")

st.markdown("---")
st.markdown("### Issued Share Links")

if not shares:
    st.caption("No share links have been issued yet.")
else:
    active_count = sum(1 for s in shares if s.status_label == "ACTIVE")
    st.caption(f"Total issued: {len(shares)} · Active: {active_count}")

    rows = [
        {
            "Share ID": s.share_id,
            "File Name": s.file_name,
            "Status": s.status_label,
            "Mode": "Local Simulation" if s.mode == "local" else "AWS S3",
            "TTL (sec)": s.expiry_seconds,
            "Created": format_timestamp(s.created_at),
            "Expires": format_timestamp(s.expires_at),
        }
        for s in shares
    ]
    st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

    st.markdown("### Inspect or Revoke Link")
    share_map = {f"{s.file_name} — {s.share_id} [{s.status_label}]": s for s in shares}
    chosen_share_key = st.selectbox("Selected Share Record", options=list(share_map.keys()))
    chosen_share = share_map[chosen_share_key]

    st.markdown(
        f"**Status:** {status_badge_html(chosen_share.status_label)} &nbsp;&middot;&nbsp; "
        f"**Expires:** {format_timestamp(chosen_share.expires_at)} &nbsp;&middot;&nbsp; "
        f"**Mode:** `{'LOCAL SIMULATION' if chosen_share.mode == 'local' else 'AWS S3'}`",
        unsafe_allow_html=True,
    )
    st.code(chosen_share.url, language="text")

    t1, t2 = st.columns([1.2, 1.0])
    with t1:
        if chosen_share.status_label == "ACTIVE":
            if chosen_share.mode == "aws":
                st.link_button("Open Presigned S3 URL", chosen_share.url, width="stretch")
            else:
                rec = services.db.get_file_metadata(chosen_share.file_id)
                if rec:
                    try:
                        blob = services.s3.download_file(rec.s3_key)
                        st.download_button(
                            "Test Simulated Download",
                            icon=":material/download:",
                            data=blob,
                            file_name=rec.file_name,
                            mime=rec.mime_type,
                            width="stretch",
                        )
                    except Exception as exc:
                        st.warning(f"Source object unavailable: {exc}")
        else:
            st.warning(f"This link is {chosen_share.status_label} and cannot be used.")

    with t2:
        if st.button(
            "Revoke Share Record",
            icon=":material/block:",
            disabled=chosen_share.revoked,
            width="stretch",
        ):
            services.db.revoke_share_link(chosen_share.share_id)
            st.success(f"Marked {chosen_share.share_id} as revoked.")
            if cfg.is_aws_mode:
                st.caption(
                    "Note: Native S3 presigned URLs remain valid until TTL expiration unless permissions or object keys change."
                )
            st.rerun()
