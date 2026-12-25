"""Page 2: File Manager — Search, Filter, Sort, Preview, Edit Metadata, Download & Delete."""

from __future__ import annotations

import io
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
    title="Files",
    subtitle="Search objects, inspect extracted metadata, edit tags, download, or delete.",
    icon=":material/folder:",
)

try:
    all_files = services.db.list_files()
except Exception as exc:
    render_aws_connection_fallback(services, exc)
    st.stop()

if not all_files:
    st.info("No files stored yet.")
    if st.button("Upload Files", icon=":material/cloud_upload:", type="primary"):
        st.switch_page("pages/3_Upload_Files.py")
    st.stop()

# Filter & Search Toolbar
f1, f2, f3, f4 = st.columns([2.2, 1.1, 1.1, 1.2])
with f1:
    search_query = st.text_input(
        "Search",
        placeholder="Filter by file name, description, tag, or ID...",
    ).strip().lower()
with f2:
    type_options = ["All Types"] + sorted({f.file_extension.upper() for f in all_files})
    selected_type = st.selectbox("File Type", options=type_options)
with f3:
    status_options = ["All Statuses", "COMPLETED", "PENDING", "PROCESSING", "FAILED"]
    selected_status = st.selectbox("Processing Status", options=status_options)
with f4:
    sort_option = st.selectbox(
        "Sort By",
        options=[
            "Upload Date (Newest)",
            "Upload Date (Oldest)",
            "Size (Largest)",
            "Size (Smallest)",
            "Name (A-Z)",
        ],
    )

filtered = list(all_files)
if search_query:
    filtered = [
        f
        for f in filtered
        if search_query in f.file_name.lower()
        or search_query in f.description.lower()
        or any(search_query in t.lower() for t in f.tags)
        or search_query in f.file_id.lower()
    ]
if selected_type != "All Types":
    filtered = [f for f in filtered if f.file_extension.upper() == selected_type]
if selected_status != "All Statuses":
    filtered = [f for f in filtered if f.processing_status == selected_status]

if sort_option == "Upload Date (Newest)":
    filtered.sort(key=lambda f: f.upload_timestamp, reverse=True)
elif sort_option == "Upload Date (Oldest)":
    filtered.sort(key=lambda f: f.upload_timestamp)
elif sort_option == "Size (Largest)":
    filtered.sort(key=lambda f: f.file_size, reverse=True)
elif sort_option == "Size (Smallest)":
    filtered.sort(key=lambda f: f.file_size)
elif sort_option == "Name (A-Z)":
    filtered.sort(key=lambda f: f.file_name.lower())

st.caption(f"Showing {len(filtered)} of {len(all_files)} objects")

if not filtered:
    st.warning("No files match the current filter criteria.")
    st.stop()

table_data = [
    {
        "File ID": f.file_id,
        "File Name": f.file_name,
        "Type": f.file_extension.upper(),
        "Category": f.file_category,
        "Size": format_bytes(f.file_size),
        "Status": f.processing_status,
        "Tags": ", ".join(f.tags) if f.tags else "—",
        "Downloads": f.download_count,
        "Uploaded": format_timestamp(f.upload_timestamp),
    }
    for f in filtered
]
st.dataframe(pd.DataFrame(table_data), width="stretch", hide_index=True)

st.markdown("---")
st.markdown("### Object Inspector")

file_lookup = {f"{f.file_name} ({f.file_id})": f for f in filtered}
selected_label = st.selectbox("Selected Object", options=list(file_lookup.keys()))
selected_file = file_lookup[selected_label]

detail_col, action_col = st.columns([1.45, 1.0])

with detail_col:
    st.markdown(
        f"""
        <div class="cv-panel">
            <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px;">
                <span style="font-size:1.02rem;font-weight:700;color:#0F172A;">{selected_file.file_name}</span>
                {status_badge_html(selected_file.processing_status)}
            </div>
            <div style="font-size:0.83rem;color:#334155;line-height:1.75;">
                <b>Object ID:</b> <code>{selected_file.file_id}</code><br/>
                <b>Storage Key:</b> <code>{selected_file.s3_bucket}/{selected_file.s3_key}</code><br/>
                <b>Content-Type:</b> <code>{selected_file.mime_type}</code> &middot; <b>Size:</b> {format_bytes(selected_file.file_size)}<br/>
                <b>SHA-256:</b> <code>{selected_file.checksum_sha256[:28]}...</code><br/>
                <b>Uploaded:</b> {format_timestamp(selected_file.upload_timestamp)} &middot; <b>Downloads:</b> {selected_file.download_count}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    with st.expander("Preview & Extracted Metadata", expanded=True):
        tab_meta, tab_preview = st.tabs(["Metadata JSON", "Content Preview"])
        with tab_meta:
            if selected_file.processing_metadata:
                st.json(selected_file.processing_metadata)
            else:
                st.info("Metadata has not been extracted yet. Run Re-process on the right.")
        with tab_preview:
            try:
                raw_bytes = services.s3.download_file(selected_file.s3_key)
                ext = selected_file.file_extension.lower()
                if ext in {"png", "jpg", "jpeg"}:
                    st.image(raw_bytes, caption=selected_file.file_name, width="stretch")
                elif ext == "txt":
                    st.code(raw_bytes.decode("utf-8", errors="replace")[:5000], language="text")
                elif ext == "csv":
                    st.dataframe(pd.read_csv(io.BytesIO(raw_bytes)).head(25), width="stretch", hide_index=True)
                else:
                    summary_txt = selected_file.processing_metadata.get(
                        "summary", "Binary object available for download."
                    )
                    st.info(f"Inline preview supports Images, TXT, and CSV. Extracted summary: {summary_txt}")
            except Exception as exc:
                st.warning(f"Preview unavailable: {exc}")

with action_col:
    st.markdown("#### Actions")
    try:
        file_data = services.s3.download_file(selected_file.s3_key)
        downloaded = st.download_button(
            label="Download Object",
            icon=":material/download:",
            data=file_data,
            file_name=selected_file.file_name,
            mime=selected_file.mime_type,
            width="stretch",
            type="primary",
            key=f"dl_{selected_file.file_id}",
        )
        if downloaded:
            services.db.increment_download_count(selected_file.file_id)
            prefix = "[LOCAL SIMULATION] " if services.config.is_local_mode else ""
            services.db.log_activity(
                file_id=selected_file.file_id,
                file_name=selected_file.file_name,
                action="DOWNLOAD",
                status="SIMULATED" if services.config.is_local_mode else "SUCCESS",
                details=f"{prefix}Downloaded {selected_file.file_name}.",
            )
    except Exception as exc:
        st.error(f"Could not read object bytes: {exc}")

    b_share, b_reproc = st.columns(2)
    with b_share:
        if st.button("Share Link (1h)", icon=":material/link:", width="stretch"):
            try:
                share = services.create_share_link_workflow(selected_file.file_id, expiry_seconds=3600)
                st.session_state["last_quick_share"] = share.url
                st.success("Presigned URL created.")
            except Exception as exc:
                st.error(f"Share generation failed: {exc}")
    with b_reproc:
        if st.button("Re-process", icon=":material/refresh:", width="stretch"):
            try:
                res = services.lambda_svc.trigger_file_processing(selected_file)
                st.success(f"Status: {res.status} ({res.duration_ms} ms)")
                st.rerun()
            except Exception as exc:
                st.error(f"Processing failed: {exc}")

    if st.session_state.get("last_quick_share"):
        st.code(st.session_state["last_quick_share"], language="text")

    st.markdown("#### Edit Metadata")
    with st.form(key=f"edit_meta_{selected_file.file_id}"):
        new_desc = st.text_area("Description", value=selected_file.description, height=80)
        new_tags_str = st.text_input("Tags (comma-separated)", value=", ".join(selected_file.tags))
        save_clicked = st.form_submit_button("Save Changes", width="stretch")
        if save_clicked:
            parsed_tags = [t.strip() for t in new_tags_str.split(",") if t.strip()]
            services.db.update_file_metadata(
                file_id=selected_file.file_id,
                description=new_desc.strip(),
                tags=parsed_tags,
            )
            prefix = "[LOCAL SIMULATION] " if services.config.is_local_mode else ""
            services.db.log_activity(
                file_id=selected_file.file_id,
                file_name=selected_file.file_name,
                action="UPDATE",
                status="SIMULATED" if services.config.is_local_mode else "SUCCESS",
                details=f"{prefix}Updated metadata tags/description.",
            )
            st.success("Metadata saved.")
            st.rerun()

    st.markdown("#### Delete Object")
    confirm_del = st.checkbox(
        f"Confirm deletion of {selected_file.file_name}",
        key=f"confirm_del_{selected_file.file_id}",
    )
    if st.button(
        "Delete Permanently",
        icon=":material/delete:",
        width="stretch",
        disabled=not confirm_del,
    ):
        try:
            services.delete_file_workflow(selected_file.file_id)
            st.session_state.pop("last_quick_share", None)
            st.success(f"Removed {selected_file.file_name} from storage and metadata index.")
            st.rerun()
        except Exception as exc:
            st.error(f"Deletion failed: {exc}")
