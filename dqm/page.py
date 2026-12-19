"""Shared start of every page: authentication, the case model, and the empty state."""

import streamlit as st

from dqm import ui
from dqm.store import get_model


def start(title: str, intro: str, copy_tip: bool = True, chip=None, download=None) -> dict:
    """Show the page header (with an optional download button on the right) and return the
    case model. Stops the page with guidance if credentials or data are missing.

    download: (label, data_callable, file_name) — the data is built only when shown."""
    model = get_model()
    authed = st.session_state.get("credentials_validated") or st.session_state.get("data_source_mode") == "file"
    if not authed or model is None:
        ui.html("_header.html", title=title, intro=intro, copy_tip=False, chip=None)
        ui.gap(24)
        if not authed:
            ui.html(
                "_empty.html",
                title="Connect to SurveyCTO to start",
                body="Open “Data connection” in the sidebar, enter your SurveyCTO username and password, then click “Validate Credentials”.",
            )
        else:
            ui.html(
                "_empty.html",
                title="No data loaded yet",
                body="Open “Data connection” in the sidebar and click “Fetch GT + DQ Data”. The tool loads the ground truth (GT) and data quality (DQ) forms and runs every check once; this can take a minute.",
            )
        st.stop()
    if download:
        left, right = st.columns([3, 1.3], vertical_alignment="top")
        with left:
            ui.html("_header.html", title=title, intro=intro, copy_tip=copy_tip, chip=chip)
        with right:
            label, data, name = download
            with st.container(key="dl_" + name.split(".")[0][-24:].replace(" ", "_")):
                st.download_button(
                    label,
                    data=data() if callable(data) else data,
                    file_name=name,
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
                    if name.endswith(".xlsx")
                    else "text/csv",
                    type="primary",
                )
    else:
        ui.html("_header.html", title=title, intro=intro, copy_tip=copy_tip, chip=chip)
    ui.gap(44)
    return model
