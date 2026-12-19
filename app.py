"""
Ground Truth DQM - Overview Dashboard
Main landing page with data loading and overview analytics
"""

from dotenv import load_dotenv

load_dotenv()  # Load .env file for dev mode

import streamlit as st
import config
import requests
from utils.cache_utils import (
    is_dev_mode,
    load_from_cache,
    save_to_cache,
    cache_exists,
)
from utils.session_manager import (
    save_data,
    load_data,
    has_data,
    get_data_timestamp,
)
from utils.data_processor import (
    process_json_data,
    process_excel_file,
)
import re as regex_module
from datetime import datetime


def format_time_ago(timestamp: datetime) -> str:
    """Format a timestamp as human-readable time ago string."""
    if timestamp is None:
        return "unknown"
    delta = datetime.now() - timestamp
    minutes = int(delta.total_seconds() / 60)
    if minutes < 1:
        return "just now"
    elif minutes < 60:
        return f"{minutes} min ago"
    else:
        hours = minutes // 60
        return f"{hours}h ago"


def validate_credentials(server_name: str, username: str, password: str, form_id: str) -> tuple:
    """
    Validate credentials against SurveyCTO API.
    Uses the form data endpoint with a recent timestamp to get minimal/empty response.

    Args:
        server_name: SurveyCTO server name (e.g., "akvofoundation")
        username: SurveyCTO username
        password: SurveyCTO password
        form_id: Form ID to validate against (gtID from config)

    Returns:
        tuple: (is_valid: bool, error_message: str or None)
    """
    import time
    from utils.logging_utils import get_audit_logger

    audit_logger = get_audit_logger("validate_credentials")
    url = f"https://{server_name}.surveycto.com/api/v2/forms/data/wide/json/{form_id}"

    audit_logger.info(
        "Starting validation...",
        extra={"action": "auth_started", "url": url, "username": username},
    )

    try:
        # Use current timestamp (in milliseconds) to get empty/minimal response
        # This returns only submissions after "now", which should be none
        current_timestamp = str(int(time.time() * 1000))
        audit_logger.info(
            "Making GET request",
            extra={
                "action": "auth_request_sent",
                "date_param": current_timestamp,
            },
        )

        response = requests.get(
            url,
            auth=(username, password),
            params={"date": current_timestamp},
            timeout=15,
        )

        audit_logger.info(
            "Received response",
            extra={
                "action": "auth_response_received",
                "response_status": response.status_code,
                "response_length": len(response.content),
                "response_body": response.text,
            },
        )

        if response.status_code == 200:
            audit_logger.info(
                "Validation SUCCESS",
                extra={"action": "auth_success", "username": username},
            )
            return True, None
        elif response.status_code == 401:
            audit_logger.warning(
                "Validation FAILED - 401 Unauthorized",
                extra={
                    "action": "auth_failed",
                    "status_code": 401,
                    "username": username,
                },
            )
            return False, "Invalid username or password"
        elif response.status_code == 403:
            audit_logger.warning(
                "Validation FAILED - 403 Forbidden",
                extra={
                    "action": "auth_failed",
                    "status_code": 403,
                    "username": username,
                },
            )
            return False, "Access denied - check account permissions"
        elif response.status_code == 404:
            audit_logger.warning(
                "Validation FAILED - 404 Not Found",
                extra={
                    "action": "auth_failed",
                    "status_code": 404,
                    "username": username,
                    "form_id": form_id,
                },
            )
            return False, f"Form '{form_id}' not found"
        else:
            audit_logger.warning(
                f"Validation FAILED - HTTP {response.status_code}",
                extra={
                    "action": "auth_failed",
                    "status_code": response.status_code,
                    "username": username,
                },
            )
            return False, f"Validation failed (HTTP {response.status_code})"

    except requests.exceptions.Timeout:
        audit_logger.error(
            "EXCEPTION - Timeout",
            extra={"action": "auth_timeout", "username": username},
        )
        return False, "Connection timeout - check network"
    except requests.exceptions.RequestException as e:
        audit_logger.error(
            f"EXCEPTION - {type(e).__name__}: {str(e)}",
            extra={
                "action": "auth_exception",
                "exception_type": type(e).__name__,
                "username": username,
            },
        )
        return False, f"Connection error: {str(e)}"


def fetch_surveycto_data(
    server_name,
    username,
    password,
    form_id,
    progress_bar=None,
    progress_start=0,
    progress_end=100,
    label="",
    start_date=None,
):
    """
    Fetch data from SurveyCTO API with comprehensive error handling.

    Args:
        server_name: SurveyCTO server name
        username: API username
        password: API password
        form_id: Form ID to fetch
        progress_bar: Optional Streamlit progress bar
        progress_start: Start percentage for progress bar
        progress_end: End percentage for progress bar
        label: Label for progress messages (e.g., "GT" or "DQ")
        start_date: Optional start date string (YYYY-MM-DD) to fetch data from

    Returns:
        tuple: (success: bool, data: dict or None, error_message: str or None)
    """
    from datetime import datetime

    try:
        if progress_bar:
            progress_bar.progress(progress_start, text=f"Fetching {label} data from API...")

        url = f"https://{server_name}.surveycto.com/api/v2/forms/data/wide/json/{form_id}"

        # Convert start_date to Unix timestamp (milliseconds) if provided
        if start_date:
            try:
                start_dt = datetime.strptime(start_date, "%Y-%m-%d")
                start_timestamp = int(start_dt.timestamp() * 1000)
                params = {"date": str(start_timestamp)}
            except ValueError:
                params = {"date": "0"}  # Fallback if date parsing fails
        else:
            params = {"date": "0"}

        response = requests.get(url, auth=(username, password), params=params, timeout=300)

        # Check for specific HTTP errors
        if response.status_code == 417:
            try:
                error_data = response.json()
                wait_seconds = error_data.get("error", {}).get("message", "")
                match = regex_module.search(r"(\d+)\s*seconds", wait_seconds)
                if match:
                    wait_time = int(match.group(1))
                    return (
                        False,
                        None,
                        f"Rate limit: Please wait {wait_time} seconds before retrying.",
                    )
                else:
                    return False, None, f"Rate limit: {wait_seconds}"
            except Exception:
                return (
                    False,
                    None,
                    "Rate limit: Please wait approximately 5 minutes before retrying.",
                )

        elif response.status_code == 429:
            return (
                False,
                None,
                "Rate limit exceeded. Please wait 60 seconds before trying again.",
            )

        elif response.status_code == 503:
            return (
                False,
                None,
                "Service temporarily unavailable. Please wait 60-120 seconds.",
            )

        elif response.status_code == 401:
            return (
                False,
                None,
                "Authentication failed. Check your credentials.",
            )

        elif response.status_code == 403:
            return (
                False,
                None,
                "Access denied. You may not have permission to access this form.",
            )

        elif response.status_code == 404:
            return (
                False,
                None,
                f"Form '{form_id}' not found on server '{server_name}'.",
            )

        elif response.status_code == 412:
            try:
                error_response = response.json()
                error_msg = error_response.get("error", {}).get("message", response.text)
            except Exception:
                error_msg = response.text
            return False, None, f"Precondition failed: {error_msg}"

        elif response.status_code >= 500:
            return (
                False,
                None,
                f"Server error (Status: {response.status_code}). Try again later.",
            )

        response.raise_for_status()
        json_data = response.json()
        if not json_data:
            return False, None, f"SurveyCTO returned no {label} submissions for form '{form_id}'"

        if progress_bar:
            mid_progress = progress_start + (progress_end - progress_start) // 2
            progress_bar.progress(mid_progress, text=f"Processing {label} data...")

        # Process the data
        data = process_json_data(json_data)

        if progress_bar:
            progress_bar.progress(progress_end, text=f"{label} data processed!")

        return True, data, None

    except requests.exceptions.Timeout:
        return False, None, "Request timeout. The request took too long."

    except requests.exceptions.ConnectionError:
        return (
            False,
            None,
            "Connection error. Could not connect to SurveyCTO server.",
        )

    except ValueError as e:
        return False, None, f"Invalid response: {str(e)}"

    except Exception as e:
        return False, None, f"Unexpected error: {str(e)}"


# Page config (must be first)
st.set_page_config(
    page_title="Ground Truth DQM",
    page_icon="🌳",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Handle explicit "← All Cases" navigation — clear partner and show tiles
if st.query_params.get("reset") == "1":
    if "partner" in st.session_state:
        del st.session_state["partner"]
    from ui.partner_tiles import render_landing_page

    render_landing_page()
    st.stop()

# Show tiles only when no partner in URL AND none in session state
if not config.has_partner_param() and not st.session_state.get("partner"):
    from ui.partner_tiles import render_landing_page

    render_landing_page()
    st.stop()

# Refresh partner configuration based on URL parameter
config.refresh_partner_config()


from dqm import ui as dqm_ui
from dqm.store import get_model, compute_and_store
from dqm.pages import PAGES, NAV_SECTIONS, nav_badges

dqm_ui.inject_css()

# Initialize session state
if "data" not in st.session_state:
    st.session_state.data = None
if "filename" not in st.session_state:
    st.session_state.filename = None
# Hardcoded server name
st.session_state.server_name = "akvofoundation"
if "username" not in st.session_state:
    st.session_state.username = ""
if "password" not in st.session_state:
    st.session_state.password = ""
if "dq_data" not in st.session_state:
    st.session_state.dq_data = None
if "dq_filename" not in st.session_state:
    st.session_state.dq_filename = None
if "data_source_mode" not in st.session_state:
    st.session_state.data_source_mode = "api"
if "credentials_validated" not in st.session_state:
    st.session_state.credentials_validated = False

# ============================================
# PAGES (the tool's content) AND SIDEBAR
# ============================================
model = get_model()
nav = st.navigation(PAGES, position="hidden")
data_loaded = bool(model) and (st.session_state.credentials_validated or st.session_state.data_source_mode == "file")

with st.sidebar:
    dqm_ui.sidebar_brand(model["case"] if model else config.DESCRIPTION)
    nav_slot = st.container()  # filled after the data connection panel, once the data source is known

with st.sidebar:
    with st.expander("Data connection", expanded=not data_loaded):
        st.markdown(
            '<a href="/?reset=1" target="_self" style="text-decoration:none;">← All Cases</a>',
            unsafe_allow_html=True,
        )

        st.markdown("---")

        # Show active partner
        active_partner = st.session_state.get("partner", config.PARTNER)
        st.info(f"🔗 **Active Partner:** {active_partner}")

        st.markdown("---")

        # Initialize variables
        server_name = "akvofoundation"
        credentials_configured = False
        form_id = config.GT_FORM_ID  # Always use partner's form ID
        uploaded_file = None
        dq_uploaded_file = None

        # Initialize session state for accuracy_zero_valid if not exists
        if "accuracy_zero_valid" not in st.session_state:
            st.session_state.accuracy_zero_valid = False

        # Dev mode: show data source options and file upload
        if is_dev_mode():
            st.warning("🛠️ **Dev Mode Active**")

            st.markdown("## 📊 Data Source")
            data_source = st.radio(
                "Select data source:",
                options=["api", "file"],
                format_func=lambda x: "🌐 SurveyCTO API" if x == "api" else "📁 Excel File Upload",
                horizontal=True,
                help="Use API for live data, or upload an Excel export as fallback",
            )
            st.session_state.data_source_mode = data_source

            if st.session_state.data_source_mode == "file":
                # FILE UPLOAD MODE
                st.markdown("### 📁 Upload Excel File")
                uploaded_file = st.file_uploader(
                    "Upload Ground Truth Excel file:",
                    type=["xlsx", "xls"],
                    key="gt_excel_uploader",
                )
                if uploaded_file:
                    st.success(f"📁 File: `{uploaded_file.name}`")
                dq_uploaded_file = st.file_uploader(
                    "Upload Data Quality (DQ) Excel file:",
                    type=["xlsx", "xls"],
                    key="dq_excel_uploader",
                )
        else:
            # Production mode: always use API
            st.session_state.data_source_mode = "api"

        # API Credentials (shown in both modes when using API)
        if st.session_state.data_source_mode == "api":
            st.markdown("### 🔐 SurveyCTO Credentials")

            # Track previous values to detect changes
            prev_username = st.session_state.username
            prev_password = st.session_state.password

            username = st.text_input(
                "Username",
                value=st.session_state.username,
                key="username_input",
                help="Your SurveyCTO username",
            )

            password = st.text_input(
                "Password",
                value=st.session_state.password,
                key="password_input",
                type="password",
                help="Your SurveyCTO password",
            )

            # Reset validation if credentials changed
            if username != prev_username or password != prev_password:
                st.session_state.credentials_validated = False

            st.session_state.username = username
            st.session_state.password = password

            credentials_configured = bool(username and password)

            # Validate Credentials button
            if credentials_configured:
                if st.button("🔐 Validate Credentials", use_container_width=True):
                    with st.spinner("Validating..."):
                        is_valid, error = validate_credentials(server_name, username, password, config.GT_FORM_ID)
                        if is_valid:
                            st.session_state.credentials_validated = True
                            st.success("✅ Credentials validated")
                            st.rerun()
                        else:
                            st.session_state.credentials_validated = False
                            st.error(f"❌ {error}")

                # Show validation status
                if st.session_state.credentials_validated:
                    st.success(f"✅ Authenticated with: {server_name}")
                else:
                    st.info("👆 Click 'Validate Credentials' to continue")
            else:
                st.warning("⚠️ Enter credentials above")

        st.markdown("---")

        # Process button - only show if credentials are validated (for API mode)
        process_btn = False
        use_cache_btn = False
        if st.session_state.data_source_mode == "api":
            if st.session_state.credentials_validated and form_id:
                # Check if cached data exists for this partner
                cached_data_exists = has_data("gt", config.PARTNER)
                cache_time = get_data_timestamp(config.PARTNER)

                if cached_data_exists and cache_time:
                    # Show both buttons: Use Cached and Fetch Fresh
                    age_str = format_time_ago(cache_time)
                    # stacked, not side by side: the sidebar is too narrow for two buttons in a row
                    process_btn = st.button(
                        "🚀 Fetch fresh data",
                        type="primary",
                        use_container_width=True,
                    )
                    use_cache_btn = st.button(f"📂 Use cached data ({age_str})", use_container_width=True)
                else:
                    # No cache - show single fetch button
                    process_btn = st.button(
                        "🚀 Fetch GT + DQ Data",
                        type="primary",
                        use_container_width=True,
                    )
            elif not st.session_state.credentials_validated:
                # Credentials not validated yet - message shown above
                pass
            else:
                st.warning("⚠️ Configure API credentials")
        else:
            # File upload mode (dev only)
            if uploaded_file is not None:
                process_btn = st.button(
                    "🔄 Process Uploaded File",
                    type="primary",
                    use_container_width=True,
                )
            else:
                process_btn = False
                st.warning("⚠️ Upload an Excel file to continue")

data_loaded = bool(model) and (st.session_state.credentials_validated or st.session_state.data_source_mode == "file")
if data_loaded:
    with nav_slot:
        dqm_ui.sidebar_nav(NAV_SECTIONS, nav_badges(model))
        dqm_ui.sidebar_filters(model)
        st.html('<div class="dqm-rule"></div>')

with st.sidebar:
    dqm_ui.sidebar_footer(model if data_loaded else None)


def _load_dq_and_check(gt_data, progress_bar=None):
    """After GT is loaded: load the DQ form too, then run every check once and keep the result."""
    dq_data = load_data("dq", config.PARTNER)
    if st.session_state.data_source_mode == "api":
        if is_dev_mode() and cache_exists(config.PARTNER, "dq"):
            from utils.data_processor import process_json_data as _pjd

            dq_data = _pjd(load_from_cache(config.PARTNER, "dq"))
        else:
            partner_config = config.PARTNERS.get(config.PARTNER, {})
            ok, dq_data, err = fetch_surveycto_data(
                st.session_state.server_name,
                st.session_state.username,
                st.session_state.password,
                config.DQ_FORM_ID,
                progress_bar,
                55,
                70,
                "DQ",
                partner_config.get("start_date"),
            )
            if not ok:
                st.warning(f"DQ data could not be loaded ({err}). The DQ pages will stay empty until it is.")
                dq_data = None
    if dq_data is not None:
        save_data(dq_data, "dq")
    bar = progress_bar or st.progress(0)
    compute_and_store(gt_data, dq_data, progress=lambda p, t: bar.progress(70 + int(p * 0.3), text=t))
    bar.empty()


# GT data is loaded but the checks have not run yet (e.g. data loaded before this version):
# run them once now.
if (
    get_model() is None
    and load_data("gt", config.PARTNER) is not None
    and (st.session_state.credentials_validated or st.session_state.data_source_mode == "file")
    and not (process_btn or use_cache_btn)
):
    with st.spinner("Running the checks on the loaded data…"):
        _load_dq_and_check(load_data("gt", config.PARTNER))
    st.rerun()

# Handle "Use Cached" button - load data from shared cache
if use_cache_btn:
    data = load_data("gt", config.PARTNER)
    if data:
        st.session_state.data = data
        if get_model() is None:
            _load_dq_and_check(data)
        st.success("📂 Loaded data from cache")
        st.rerun()
    else:
        st.error("Cache data no longer available. Please fetch fresh data.")

# Process data (fetch from API or cache, then process) - API MODE
if st.session_state.data_source_mode == "api" and process_btn and st.session_state.credentials_validated:
    with st.spinner("Fetching and processing data..."):
        try:
            progress_bar = st.progress(0, text="Connecting to SurveyCTO...")

            # Check for cached data in dev mode
            use_cache = is_dev_mode() and cache_exists(config.PARTNER, "gt")

            if use_cache:
                # Load from cache
                progress_bar.progress(25, text="📁 Loading from local cache...")
                json_data = load_from_cache(config.PARTNER, "gt")
                st.info(f"📁 Loaded GT data from local cache (dev mode) - {len(json_data)} records")
            else:
                # Fetch JSON data directly from API
                progress_bar.progress(25, text="📡 Downloading from API...")

                url = f"https://{server_name}.surveycto.com/api/v2/forms/data/wide/json/{form_id}"

                # Use partner's start_date to avoid fetching all historical data (reduces throttling)
                from datetime import datetime

                partner_config = config.PARTNERS.get(config.PARTNER, {})
                start_date_str = partner_config.get("start_date", None)

                if start_date_str:
                    try:
                        start_dt = datetime.strptime(start_date_str, "%Y-%m-%d")
                        start_timestamp = int(start_dt.timestamp() * 1000)  # milliseconds
                        params = {"date": str(start_timestamp)}
                    except ValueError:
                        params = {"date": "0"}
                else:
                    params = {"date": "0"}

                response = requests.get(url, auth=(username, password), params=params, timeout=300)

                # Check for specific HTTP errors
                if response.status_code == 417:
                    # SurveyCTO rate limit response
                    progress_bar.empty()
                    try:
                        error_data = response.json()
                        wait_seconds = error_data.get("error", {}).get("message", "")

                        # Extract wait time from message
                        import re

                        match = re.search(r"(\d+)\s*seconds", wait_seconds)
                        if match:
                            wait_time = int(match.group(1))
                            wait_minutes = wait_time // 60
                            wait_remaining = wait_time % 60

                            st.error("🚫 **SurveyCTO Rate Limit**")
                            st.warning(
                                f"⏱️ **Please wait {wait_minutes} minutes and {wait_remaining} seconds before retrying.**\n\n"
                                f"Exact wait time: {wait_time} seconds"
                            )
                        else:
                            st.error("🚫 **SurveyCTO Rate Limit**")
                            st.warning(f"⏱️ {wait_seconds}\n\nPlease wait before retrying.")
                    except Exception:
                        st.error("🚫 **SurveyCTO Rate Limit**")
                        st.warning("⏱️ Please wait approximately 5 minutes before retrying.")

                    st.info(
                        "📘 **About SurveyCTO Rate Limits**\n\n"
                        "When downloading **all data** (`date=0`), SurveyCTO enforces a **5-minute quiet period** "
                        "between requests to prevent server overload.\n\n"
                        "**Options:**\n"
                        "- ⏰ Wait the specified time and try again\n"
                        "- 📥 Use Excel export for frequent testing\n"
                        "- 📅 Use incremental downloads with a date filter (if supported)"
                    )
                    st.stop()

                elif response.status_code == 429:
                    progress_bar.empty()
                    st.error("🚫 **Rate Limit Exceeded**")
                    st.warning(
                        "⏱️ SurveyCTO API has a rate limit. You can only fetch data once per minute.\n\n"
                        "**Please wait 60 seconds before trying again.**"
                    )
                    st.info(
                        "💡 **Tip:** The API limits are per form and per user. "
                        "If you need to fetch data more frequently, consider:\n"
                        "- Waiting a minute between requests\n"
                        "- Using Excel export for frequent testing\n"
                        "- Contacting SurveyCTO support for higher limits"
                    )
                    st.stop()

                elif response.status_code == 503:
                    progress_bar.empty()
                    st.error("🚫 **Service Temporarily Unavailable**")
                    st.warning(
                        "⏱️ SurveyCTO API is temporarily unavailable (possibly due to rate limiting).\n\n"
                        "**Please wait 60-120 seconds before trying again.**"
                    )
                    st.stop()

                elif response.status_code == 401:
                    progress_bar.empty()
                    st.error("🔐 **Authentication Failed**")
                    st.warning(
                        "❌ Your username or password is incorrect.\n\n**Please check your credentials and try again.**"
                    )
                    st.stop()

                elif response.status_code == 403:
                    progress_bar.empty()
                    st.error("🚫 **Access Denied**")
                    st.warning(
                        "❌ You don't have permission to access this form.\n\n"
                        "**Possible reasons:**\n"
                        "- The form ID is incorrect\n"
                        "- Your account doesn't have access to this form\n"
                        "- The form is archived or deleted"
                    )
                    st.stop()

                elif response.status_code == 404:
                    progress_bar.empty()
                    st.error("📋 **Form Not Found**")
                    st.warning(
                        f"❌ Form ID `{form_id}` does not exist on server `{server_name}`.\n\n"
                        "**Please check:**\n"
                        "- The form ID is correct\n"
                        "- You selected the right partner (which auto-fills the form ID)\n"
                        "- The form exists on your SurveyCTO server"
                    )
                    st.stop()

                elif response.status_code == 412:
                    progress_bar.empty()
                    st.error("🚫 **Precondition Failed**")

                    # Try to get the server's error message
                    try:
                        error_response = response.json()
                        error_msg = error_response.get("error", {}).get("message", response.text)
                    except Exception:
                        error_msg = response.text

                    st.warning(
                        "❌ SurveyCTO rejected the request because a precondition was not met.\n\n"
                        "**This usually happens when:**\n"
                        "- Your authentication session has expired\n"
                        "- The form has been modified since your last request\n"
                        "- Required request headers are missing or incorrect\n"
                        "- Your account permissions have changed\n\n"
                        "**Try these steps:**\n"
                        "1. Re-enter your credentials and try again\n"
                        "2. Check that you still have access to this form\n"
                        "3. If the issue persists, try using Excel export instead"
                    )

                    if error_msg:
                        st.error(f"**Server Error Message:**\n\n{error_msg}")

                    st.info(
                        "💡 **Alternative:** Download the data as Excel from SurveyCTO and upload it here to avoid API issues."
                    )
                    st.stop()

                elif response.status_code >= 500:
                    progress_bar.empty()
                    st.error("⚠️ **Server Error**")
                    st.warning(
                        f"❌ SurveyCTO server returned an error (Status: {response.status_code}).\n\n"
                        "**This is a problem with SurveyCTO's servers, not this app.**\n\n"
                        "Please try again in a few minutes."
                    )
                    st.stop()

                # Raise for any other HTTP errors
                response.raise_for_status()

                json_data = response.json()

                if not json_data:
                    progress_bar.empty()
                    st.error("❌ SurveyCTO returned 0 Ground Truth submissions for this case.")
                    st.markdown(
                        f"- Form ID: `{form_id}`\n"
                        f"- Only submissions from **{start_date_str or 'any date'}** onwards are requested\n\n"
                        "Check in SurveyCTO that this form exists under this ID, that your account can see its "
                        "data, and that it has submissions after that date."
                    )
                    st.stop()

                st.success(f"✅ Fetched {len(json_data)} submissions")

                # Save to cache if dev mode is enabled
                if is_dev_mode():
                    save_to_cache(config.PARTNER, "gt", json_data)
                    st.caption("💾 Saved GT data to local cache")

            # Process using new JSON processor (common path for both cache and API)
            progress_bar.progress(50, text="📖 Processing data...")
            data = process_json_data(json_data)

            progress_bar.progress(100, text="✅ Validation complete!")

            # Store in session state and persistent cache
            save_data(data, "gt")
            st.session_state.filename = f"API: {form_id}"

            st.success(f"✅ Processed {len(data['subplots'])} subplots successfully!")
            _load_dq_and_check(data, progress_bar)
            st.rerun()

        except requests.exceptions.Timeout:
            st.error("⏱️ **Request Timeout**")
            st.warning(
                "❌ The request took too long to complete (>5 minutes).\n\n"
                "**Possible causes:**\n"
                "- Large form with many submissions\n"
                "- Slow internet connection\n"
                "- SurveyCTO server is slow\n\n"
                "**Please try again.**"
            )
            progress_bar.empty()

        except requests.exceptions.ConnectionError:
            st.error("🌐 **Connection Error**")
            st.warning(
                "❌ Could not connect to SurveyCTO server.\n\n"
                "**Possible causes:**\n"
                "- No internet connection\n"
                "- Server name is incorrect\n"
                "- SurveyCTO is down\n\n"
                "**Please check your connection and try again.**"
            )
            progress_bar.empty()

        except ValueError as e:
            st.error("📄 **Invalid Response**")
            st.warning(
                "❌ Could not parse the API response.\n\n"
                "**This might mean:**\n"
                "- The API returned invalid JSON\n"
                "- The form has no data\n\n"
                f"**Error details:** {str(e)}"
            )
            progress_bar.empty()

        except Exception as e:
            st.error("❌ **Unexpected Error**")
            st.warning(f"An unexpected error occurred.\n\n**Error details:** {str(e)}")
            st.exception(e)
            progress_bar.empty()

# Process uploaded file (FILE UPLOAD MODE)
if st.session_state.data_source_mode == "file" and process_btn and uploaded_file is not None:
    with st.spinner("Processing uploaded file..."):
        try:
            progress_bar = st.progress(0, text="Reading Excel file...")
            progress_bar.progress(25, text="Parsing sheets...")

            data = process_excel_file(uploaded_file)

            progress_bar.progress(75, text="Validating geometries...")

            if data.get("subplots") is None or len(data["subplots"]) == 0:
                st.error("❌ No subplot data found in file")
                st.stop()

            progress_bar.progress(100, text="✅ Complete!")

            # Store in session state and persistent cache
            save_data(data, "gt")
            st.session_state.filename = f"File: {uploaded_file.name}"

            st.success(f"✅ Processed {len(data['subplots'])} subplots!")
            if dq_uploaded_file is not None:
                st.session_state.dq_data = process_excel_file(dq_uploaded_file)
            _load_dq_and_check(data, progress_bar)
            st.rerun()

        except Exception as e:
            st.error(f"❌ Error processing file: {str(e)}")
            st.exception(e)

# ============================================
# CONTENT
# ============================================
nav.run()
