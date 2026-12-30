"""Look and feel: the design's styles, HTML templates, sidebar navigation and filters.

Page content is rendered from Jinja templates in dqm/templates with st.html, so the layout
matches the agreed design. Interactive parts (filters, the review table, buttons,
downloads, the map) are ordinary Streamlit widgets styled to fit.
"""

from __future__ import annotations

import os
from datetime import datetime

import streamlit as st
from jinja2 import Environment, FileSystemLoader, select_autoescape

from dqm.store import ALL

_TPL_DIR = os.path.join(os.path.dirname(__file__), "templates")
_env = Environment(
    loader=FileSystemLoader(_TPL_DIR), autoescape=select_autoescape(["html"]), trim_blocks=True, lstrip_blocks=True
)

# colours used throughout the design
PASS = {"bg": "rgba(33,195,84,.1)", "fg": "#177233"}
FAIL = {"bg": "rgba(255,43,43,.12)", "fg": "#B3261E"}
HOLD = {"bg": "rgba(255,193,7,.18)", "fg": "#7A5A00"}
NEU = {"bg": "#F3F3F5", "fg": "rgba(49,51,63,.6)"}

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Assistant:wght@400;600;700&family=Roboto+Condensed:wght@500;600;700&family=Source+Code+Pro:wght@400;500&display=swap');
:root{--dqm-text:#31333F;--dqm-muted:rgba(49,51,63,.6);--dqm-line:rgba(49,51,63,.12);--dqm-green:#2E7D32}
.stApp, .stApp p, .stApp label, .stApp input, .stApp textarea, .stApp select, .stApp button, .stApp li,
[data-testid="stSidebar"] p, [data-testid="stSidebar"] span:not([data-testid="stIconMaterial"]){font-family:'Assistant',sans-serif}
.stApp{color:var(--dqm-text)}
/* page frame as in the design: 272px sidebar, roomy main column */
[data-testid="stSidebar"]{background:#F0F2F6;min-width:272px!important;max-width:272px!important}
[data-testid="stSidebarContent"]{padding:0 4px}
[data-testid="stSidebarUserContent"]{padding:24px 16px 24px}
[data-testid="stMainBlockContainer"], .block-container{padding:48px 40px 96px!important;max-width:none!important}
header[data-testid="stHeader"]{background:transparent;height:2.5rem}
[data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"]{gap:0}
.dqm-gap{height:44px}
/* sidebar navigation */
.dqm-brand{display:flex;align-items:center;gap:10px;margin:0 0 20px}
.dqm-brand .logo{width:28px;height:28px;border-radius:6px;background:#2E7D32;color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;font-size:15px}
.dqm-brand b{font-weight:700;font-size:16px;line-height:1.1;display:block}
.dqm-brand small{font-size:12px;color:var(--dqm-muted)}
.dqm-navhead{padding:14px 10px 4px;font-size:12px;font-weight:600;letter-spacing:.06em;text-transform:uppercase;color:var(--dqm-muted)}
[data-testid="stSidebar"] [data-testid="stPageLink"]{margin:0}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]{padding:6px 10px;border-radius:6px;width:100%;margin:1px 0}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] > span{width:100%}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p{font-size:15px;display:flex;justify-content:space-between;width:100%;color:var(--dqm-text)}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"] p span{font-size:12px}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]:hover{background:rgba(151,166,195,.15)}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"],
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][data-active="true"]{background:rgba(151,166,195,.28)}
[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"][aria-current="page"] p{font-weight:600}
.dqm-rule{height:1px;background:var(--dqm-line);margin:20px 0}
.dqm-side-title{font-size:14px;font-weight:600;margin:0 0 10px}
[data-testid="stSidebar"] [data-baseweb="select"] > div, [data-testid="stSidebar"] [data-baseweb="input"]{background:#fff;border:none;border-radius:8px}
[data-testid="stSidebar"] [data-testid="stWidgetLabel"] p{font-size:14px}
.dqm-foot{font-size:12px;line-height:1.5;color:var(--dqm-muted);margin-top:28px}
/* page structure */
.dqm-page-head{display:flex;flex-direction:column;gap:6px}
.dqm-h1{font-family:'Roboto Condensed',sans-serif!important;margin:0!important;padding:0!important;font-size:36px!important;font-weight:700!important;letter-spacing:-.01em;line-height:1.2;color:#31333F}
.dqm-intro{font-size:15px;color:rgba(49,51,63,.6);text-wrap:pretty;line-height:1.35}
.dqm-copytip{font-size:12px;font-weight:700;color:#2E7D32}
.dqm-sec{display:flex;flex-direction:column;gap:16px}
.dqm-sec-head{display:flex;flex-direction:column;gap:4px}
.dqm-h3{font-family:'Roboto Condensed',sans-serif!important;margin:0!important;padding:0!important;font-size:22px!important;font-weight:600!important;line-height:1.25;color:#31333F}
.dqm-sub{font-size:14px;color:rgba(49,51,63,.6);text-wrap:pretty;line-height:1.35}
.dqm-grid{display:grid;gap:16px}
.dqm-card{display:flex;flex-direction:column;border:1px solid rgba(49,51,63,.12);border-radius:8px}
.dqm-chip{padding:2px 8px;border-radius:10px;font-size:12px;font-weight:600;white-space:nowrap}
.dqm-box{border:1px solid rgba(49,51,63,.12);border-radius:8px;overflow-x:auto;font-size:14px}
.dqm-table{width:100%;border-collapse:collapse;font-size:14px}
.dqm-table th{text-align:left;padding:9px 12px;font-weight:400;color:rgba(49,51,63,.6);border-bottom:1px solid rgba(49,51,63,.1);background:#FAFAFA}
.dqm-table td{padding:9px 12px;border-bottom:1px solid rgba(49,51,63,.07)}
.dqm-table .r, .dqm-row .r{text-align:right}
.dqm-row{display:grid;align-items:center;border-bottom:1px solid rgba(49,51,63,.07)}
.dqm-row > *{padding:9px 12px;min-width:0}
.dqm-row.dqm-sm > *{padding:7px 10px}
.dqm-row.dqm-xs > *{padding:6px 8px}
.dqm-head{background:#FAFAFA;color:rgba(49,51,63,.6);border-bottom:1px solid rgba(49,51,63,.1)}
.dqm-chev{width:12px;color:rgba(49,51,63,.5);font-size:12px;display:inline-block}
details.dqm[data-empty] > summary{cursor:default}
.dqm-table.dqm-t13{font-size:13px}
.dqm-table.dqm-t13 th, .dqm-table.dqm-t13 td{padding:7px 10px}
.dqm-table.dqm-t13 td{border-bottom-color:rgba(49,51,63,.06)}
.dqm-table .bl{border-left:1px solid rgba(49,51,63,.12)}
.dqm-dqgrid > div > div > span, .dqm-dqgrid summary > span{min-width:0;overflow-wrap:anywhere}
.dqm-table.dqm-bt th, .dqm-table.dqm-bt td{padding:7px 8px}
.dqm-panel{border:1px solid rgba(49,51,63,.2);border-radius:8px}
.dqm-panel-head{display:flex;align-items:center;gap:10px;padding:12px 16px;font-size:15px;border-radius:8px}
.dqm-panel-body{padding:0 16px 16px;display:flex;flex-direction:column}
.dqm-count{font-size:12px;padding:2px 8px;border-radius:10px;white-space:nowrap}
.dqm-code{font-family:'Source Code Pro',monospace;font-size:11px;padding:2px 6px;border-radius:4px;background:#F0F2F6;color:rgba(49,51,63,.8)}
[data-testid="stHtml"]{line-height:normal}
[data-testid="stHtml"] li{font-size:inherit!important;margin:0!important;padding:0!important;line-height:1.35!important}
[data-testid="stHtml"] ul{margin-bottom:0}
.stDownloadButton{display:flex;justify-content:flex-end}
.stDownloadButton button p, .dqm-primary button p, .st-key-tr_mark button p{white-space:nowrap}
.st-key-map_q input{font-family:'Source Code Pro',monospace;font-size:13px}
[data-testid="stSidebarUserContent"] [data-testid="stVerticalBlock"]{gap:0}
/* data connection panel: room between the inputs, buttons and messages */
[data-testid="stSidebarUserContent"] [data-testid="stExpander"] [data-testid="stVerticalBlock"]{gap:12px}
[data-testid="stSidebarUserContent"] [data-testid="stExpander"] hr{margin:6px 0}
[data-testid="stSidebarUserContent"] [data-testid="stExpander"] [data-testid="stAlert"] p{font-size:14px}
[data-testid="stSidebarUserContent"] [data-testid="stExpander"] h3{font-size:16px;padding:4px 0 0}
[data-testid="stSidebarUserContent"] [data-testid="stElementContainer"]:has([data-baseweb="select"]),
[data-testid="stSidebarUserContent"] [data-testid="stElementContainer"]:has([data-testid="stDateInput"]){margin-bottom:14px}
[data-testid="stSidebarHeader"]{height:2.25rem;min-height:2.25rem;padding:8px 12px 0}
/* bordered Streamlit containers used as panels */
.st-key-trees_panel{border-color:rgba(49,51,63,.2)!important;border-radius:8px!important;padding:12px 16px 16px!important}
.st-key-trees_panel [data-testid="stVerticalBlock"]{gap:12px}
.st-key-tr_progress{border-color:rgba(46,125,50,.25)!important;background:rgba(46,125,50,.04);padding:12px 14px!important}
.st-key-todo [data-testid="stVerticalBlock"]{gap:16px}
.st-key-corr_panel{border-color:rgba(49,51,63,.2)!important;border-radius:8px!important;padding:12px 16px 16px!important}
.st-key-corr_panel [data-testid="stVerticalBlock"]{gap:12px}
.st-key-tr_mark{gap:8px;flex-wrap:wrap}
/* expandable rows and tooltips used by the templates */
details.dqm > summary{list-style:none;cursor:pointer}
details.dqm > summary::-webkit-details-marker{display:none}
details.dqm > summary .chev-open{display:none}
details.dqm[open] > summary .chev-open{display:inline}
details.dqm[open] > summary .chev-closed{display:none}
details.dqm > summary:hover{background:#F7FAF6}
.dqm-key{font-family:'Source Code Pro',monospace;font-size:12px;user-select:all;cursor:cell;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;display:block}
.dqm-key:focus, .dqm-key:active{outline:2px solid #1C83E1;outline-offset:-2px}
.dqm-tip{position:relative}
.dqm-tip > .dqm-tt{display:none;position:absolute;right:0;top:calc(100% + 6px);z-index:20;flex-direction:column;gap:2px;padding:8px 10px;border-radius:6px;background:#31333F;color:#fff;font-size:12px;font-weight:400;line-height:1.4;text-align:left;white-space:normal;width:max-content;max-width:340px;box-shadow:0 4px 12px rgba(0,0,0,.18);pointer-events:none}
.dqm-tip:hover > .dqm-tt{display:flex}
/* Streamlit widgets placed inside the design */
.stDownloadButton button, .dqm-primary button{background:#2E7D32!important;color:#fff!important;border:none!important;border-radius:8px!important;height:38px;padding:0 14px;font-size:14px}
.stDownloadButton button:hover, .dqm-primary button:hover{background:#1B5E20!important}
[data-testid="stMainBlockContainer"] [data-baseweb="select"] > div{background:#F0F2F6;border:none;border-radius:8px}
[data-testid="stMainBlockContainer"] [data-testid="stWidgetLabel"] p{font-size:14px}
[data-testid="stDataFrame"], [data-testid="stDataEditor"]{border:1px solid rgba(49,51,63,.12);border-radius:8px}
/* "What to fix first" cards are page links */
.st-key-todo [data-testid="stPageLink-NavLink"]{display:block;height:100%;padding:16px;border:1px solid rgba(49,51,63,.12);border-radius:8px;background:#fff}
.st-key-todo [data-testid="stPageLink-NavLink"]:hover{background:#F7FAF6;border-color:#2E7D32}
.st-key-todo [data-testid="stPageLink-NavLink"] p{display:flex;flex-direction:column;gap:8px;font-size:14px;color:var(--dqm-text);white-space:normal;align-items:flex-start}
.st-key-todo [data-testid="stPageLink-NavLink"] p strong{font-size:32px;line-height:1;font-weight:400}
.st-key-todo [data-testid="stPageLink-NavLink"] p em{font-style:normal;font-size:13px;color:var(--dqm-muted);line-height:1.35}
.st-key-todo [data-testid="stHorizontalBlock"]{gap:16px;flex-wrap:wrap}
.st-key-todo [data-testid="stColumn"]{min-width:220px}
</style>
"""


def inject_css() -> None:
    st.html(CSS)


def render(template: str, **ctx) -> str:
    return _env.get_template(template).render(**ctx)


def html(template: str, **ctx) -> None:
    """Render a template from dqm/templates into the page."""
    st.html(render(template, **ctx))


def gap(px: int = 44) -> None:
    st.html(f'<div style="height:{px}px"></div>')


def pc(x, d: int = 1) -> str:
    if x is None:
        return "n/a"
    try:
        return f"{x * 100:.{d}f}%"
    except (TypeError, ValueError):
        return "n/a"


def f1(x, d: int = 1) -> str:
    return "—" if x is None else f"{float(x):.{d}f}"


def chip(text: str, style: dict) -> dict:
    return {"t": text, **style}


# ------------------------------------------------------------------------------ sidebar
def sidebar_brand(case_name: str) -> None:
    st.html(
        f'<div class="dqm-brand"><div class="logo">A</div><div><b>Acorn DQM</b><small>{_esc(case_name)}</small></div></div>'
    )


def sidebar_nav(sections: list, badges: dict) -> None:
    """sections: [(heading or None, [(page, key)])]; badges: {key: str}."""
    for head, items in sections:
        if head:
            st.html(f'<div class="dqm-navhead">{_esc(head)}</div>')
        for page, key in items:
            b = badges.get(key) or ""
            label = page.title + (f" :gray[{b}]" if b else "")
            st.page_link(page, label=label)


def sidebar_filters(model: dict) -> None:
    st.html('<div class="dqm-rule"></div><div class="dqm-side-title">Filters</div>')
    st.selectbox("Enumerator", [ALL] + list(model["enums"]), key="f_enum")
    dates = sorted({p["iso"] for p in model["plots"]})
    if dates:
        lo, hi = (datetime.strptime(dates[0], "%Y-%m-%d").date(), datetime.strptime(dates[-1], "%Y-%m-%d").date())
        if "f_dates" not in st.session_state or not isinstance(st.session_state["f_dates"], (list, tuple)):
            st.session_state["f_dates"] = (lo, hi)
        st.date_input("Collection dates", key="f_dates", min_value=lo, max_value=hi, format="DD/MM/YYYY")


def sidebar_footer(model: dict | None) -> None:
    extra = f"<br>Checked {model['computed_at']}." if model else ""
    st.html(
        f'<div class="dqm-foot">Built on the quality report script (v2.3) and the vegetation QC report per enumerator.{extra}</div>'
    )


def _esc(s) -> str:
    from markupsafe import escape

    return str(escape(s))


def page_header(title: str, intro: str, copy_tip: bool = True, chip_: dict | None = None) -> None:
    html("_header.html", title=title, intro=intro, copy_tip=copy_tip, chip=chip_)
