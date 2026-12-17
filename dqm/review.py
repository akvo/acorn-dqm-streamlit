"""Saved review decisions for flagged trees ("genuine problem" or "checked, fine").

Decisions are stored in a small SQL table, one row per reviewed tree:

    review(case_id, item_key, check_code, genuine, reviewed_by, reviewed_at, value_snapshot)

- item_key is the tree's survey key (uuid:…/sub_plot[n]/new_vegetation[m]/vegetation_measurements[k]),
  which does not change between exports, so decisions survive new data and new sessions;
- check_code records which checks flagged the tree when it was reviewed: if the tree is later
  flagged by a different check, it shows up as "not yet reviewed" again.

Where it is stored: if .streamlit/secrets.toml has a [connections.reviews] section (for example a
Postgres URL), that database is used, so every user shares the same decisions. Otherwise a local
SQLite file (data/reviews.db, or the path in the DQM_REVIEW_DB environment variable) is used,
which persists as long as the app's disk does (e.g. the Docker volume).
"""

from __future__ import annotations

import json
import os
from datetime import datetime

import streamlit as st
from sqlalchemy import text

_DDL = """
CREATE TABLE IF NOT EXISTS review (
    case_id TEXT NOT NULL,
    item_key TEXT NOT NULL,
    check_code TEXT NOT NULL,
    genuine BOOLEAN NOT NULL,
    reviewed_by TEXT,
    reviewed_at TIMESTAMP,
    value_snapshot TEXT,
    PRIMARY KEY (case_id, item_key, check_code)
)
"""
_UPSERT = """
INSERT INTO review (case_id, item_key, check_code, genuine, reviewed_by, reviewed_at, value_snapshot)
VALUES (:case_id, :item_key, :check_code, :genuine, :reviewed_by, :reviewed_at, :value_snapshot)
ON CONFLICT (case_id, item_key, check_code)
DO UPDATE SET genuine = :genuine, reviewed_by = :reviewed_by, reviewed_at = :reviewed_at, value_snapshot = :value_snapshot
"""


def _conn():
    try:
        has_secret = "reviews" in st.secrets.get("connections", {})
    except Exception:
        has_secret = False
    if has_secret:
        conn = st.connection("reviews", type="sql")
    else:
        path = os.environ.get("DQM_REVIEW_DB") or os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "data", "reviews.db"
        )
        os.makedirs(os.path.dirname(path), exist_ok=True)
        conn = st.connection("reviews", type="sql", url=f"sqlite:///{path}")
    if not st.session_state.get("_review_table_ok"):
        with conn.session as s:
            s.execute(text(_DDL))
            s.commit()
        st.session_state["_review_table_ok"] = True
    return conn


def reviewer() -> str:
    """Who is reviewing: the signed-in user if the app uses Streamlit login, else the SurveyCTO username."""
    try:
        if getattr(st, "user", None) is not None and st.user.get("email"):
            return str(st.user.get("email"))
    except Exception:
        pass
    return st.session_state.get("username") or "unknown"


def check_code(codes: list) -> str:
    return "TREE:" + "+".join(sorted(codes))


def load(case_id: str) -> dict:
    """{item_key: {"genuine", "by", "at", "code"}} for this case (always read fresh)."""
    conn = _conn()
    df = conn.query(
        "SELECT item_key, check_code, genuine, reviewed_by, reviewed_at FROM review WHERE case_id = :c",
        params={"c": case_id},
        ttl=0,
    )
    out = {}
    for r in df.itertuples():
        at = r.reviewed_at
        try:
            at = datetime.fromisoformat(str(at)).strftime("%d/%m/%Y")
        except ValueError:
            at = str(at)[:10]
        out.setdefault(r.item_key, {})[r.check_code] = {"genuine": bool(r.genuine), "by": r.reviewed_by, "at": at}
    return out


def save(case_id: str, rows: list) -> None:
    """rows: [{"item_key", "check_code", "genuine", "values"}]. Writes only these rows."""
    if not rows:
        return
    conn = _conn()
    who, now = reviewer(), datetime.now()
    with conn.session as s:
        for r in rows:
            s.execute(
                text(_UPSERT),
                {
                    "case_id": case_id,
                    "item_key": r["item_key"],
                    "check_code": r["check_code"],
                    "genuine": bool(r["genuine"]),
                    "reviewed_by": who,
                    "reviewed_at": now,
                    "value_snapshot": json.dumps(r.get("values") or {}, default=str),
                },
            )
        s.commit()


def clear(case_id: str) -> None:
    conn = _conn()
    with conn.session as s:
        s.execute(text("DELETE FROM review WHERE case_id = :c"), {"c": case_id})
        s.commit()
