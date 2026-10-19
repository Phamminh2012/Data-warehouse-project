"""Shared helpers for the DSS app. The app only filters, weights and plots;
every metric and pillar score is precomputed in the Gold layer."""
import os

import pandas as pd
import streamlit as st
import trino

PILLARS = ["growth", "profitability", "health", "risk", "momentum"]
PILLAR_HELP = {
    "growth": "Revenue growth YoY vs sub-industry peers",
    "profitability": "TTM net margin and ROE vs peers",
    "health": "Debt-to-equity and liabilities/assets (lower is better)",
    "risk": "52-week volatility (lower is better)",
    "momentum": "26-week price return vs peers",
}
DEFAULT_WEIGHTS = {"growth": 30, "profitability": 25, "health": 15, "risk": 10, "momentum": 20}
# One fixed color per sub-industry and benchmark on every chart (Okabe-Ito, colorblind-safe).
SUB_COLORS = {"Semiconductors": "#0072B2", "Software": "#E69F00", "Hardware & Networking": "#009E73",
              "Internet & IT Services": "#CC79A7"}
BENCH_COLORS = {"QQQ (benchmark)": "#333333", "SPY (benchmark)": "#999999"}


@st.cache_data(ttl=600, show_spinner="Querying the lakehouse…")
def q(sql: str) -> pd.DataFrame:
    with trino.dbapi.connect(host=os.getenv("TRINO_HOST", "localhost"), port=int(os.getenv("TRINO_PORT", "8080")),
                             user="dss-app", catalog="iceberg", schema="gold") as conn:
        cur = conn.cursor()
        cur.execute(sql)
        return pd.DataFrame(cur.fetchall(), columns=[c[0] for c in cur.description])


def monthly() -> pd.DataFrame:
    df = q("""
        SELECT m.*, c.ticker, c.name, c.sub_industry, d.full_date AS month_end
        FROM fact_company_monthly m
        JOIN dim_company c ON c.company_key = m.company_key
        JOIN dim_date d ON d.date_key = m.month_key""")
    df["month_end"] = pd.to_datetime(df.month_end)
    return df


def weekly() -> pd.DataFrame:
    df = q("""
        SELECT c.ticker, c.sub_industry, d.full_date AS week, f.*
        FROM fact_stock_weekly f
        JOIN dim_company c ON c.company_key = f.company_key
        JOIN dim_date d ON d.date_key = f.date_key
        ORDER BY week""")
    df["week"] = pd.to_datetime(df.week)
    return df


def weight_sliders() -> dict[str, int]:
    """Pillar weights in the sidebar, shared across pages via session_state."""
    w = st.session_state.setdefault("weights", dict(DEFAULT_WEIGHTS))
    st.sidebar.subheader("Investment score weights")
    for p in PILLARS:
        w[p] = st.sidebar.slider(p.title(), 0, 100, w[p], 5, help=PILLAR_HELP[p])
    if st.sidebar.button("Reset weights"):
        st.session_state.weights = dict(DEFAULT_WEIGHTS)
        st.rerun()
    if not sum(w.values()):
        st.sidebar.error("Set at least one weight above 0.")
        st.stop()
    return w


def composite(df: pd.DataFrame, w: dict[str, int]) -> pd.Series:
    """Weighted average of available pillar scores (missing pillars don't drag a company to 0)."""
    num = sum(df[f"score_{p}"].fillna(0) * w[p] for p in PILLARS)
    den = sum(df[f"score_{p}"].notna() * w[p] for p in PILLARS)
    return num / den.where(den > 0)


def month_picker(df: pd.DataFrame, label="As of month end", key="month") -> pd.Timestamp:
    months = sorted(df.dropna(subset=["revenue_ttm"]).month_end.unique(), reverse=True)
    today = pd.Timestamp.today().normalize()

    def fmt(m):
        m = pd.Timestamp(m)
        return f"{m:%b %Y}" + (" (month to date)" if m > today else "")
    return st.sidebar.selectbox(label, months, format_func=fmt, key=key)


def dq_summary() -> str:
    """Latest run of each check group: how many checks failed. Never breaks the page."""
    try:
        r = q("""
            WITH l AS (SELECT check_group, max(run_ts) AS ts FROM iceberg.ops.dq_results GROUP BY 1)
            SELECT count(*) AS checks, count_if(NOT passed) AS failed, max(ts) AS last_run
            FROM iceberg.ops.dq_results d JOIN l ON d.check_group = l.check_group AND d.run_ts = l.ts""").iloc[0]
        icon = "✅" if r.failed == 0 else "⚠️"
        return f"{icon} {int(r.checks - r.failed)}/{int(r.checks)} quality checks passed (last run {r.last_run:%d %b %Y %H:%M})"
    except Exception:
        return "Quality status unavailable"


def pct(x) -> str:
    return "–" if pd.isna(x) else f"{x:+.1%}"
