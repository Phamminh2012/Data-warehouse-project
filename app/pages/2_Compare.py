import pandas as pd
import plotly.express as px
import streamlit as st

from common import PILLARS, monthly, q

st.set_page_config(page_title="Compare", page_icon="⚖️", layout="wide")
st.title("⚖️ Head-to-head comparison")

df = monthly()
tickers = sorted(df.ticker.unique())
picked = st.multiselect("Companies (2–4)", tickers, [t for t in ["NVDA", "AMD", "MSFT", "AAPL"] if t in tickers],
                        max_selections=4)
if len(picked) < 2:
    st.info("Pick at least two companies.")
    st.stop()
in_list = ", ".join(f"'{t}'" for t in picked)  # tickers come from our own dimension table

fin = q(f"""
    SELECT c.ticker, f.calendar_quarter, f.fiscal_year, f.fiscal_quarter, f.revenue, f.revenue_growth_yoy,
           f.net_margin_ttm, f.roe_ttm, f.debt_ratio, f.is_restated
    FROM fact_financials f JOIN dim_company c ON c.company_key = f.company_key
    WHERE c.ticker IN ({in_list}) AND f.calendar_quarter >= '2018'
    ORDER BY f.calendar_quarter""")
st.caption("Quarters are aligned on the **calendar quarter** each fiscal quarter mostly covers, so companies "
           "with different fiscal years (NVDA ends in January, AAPL in September) are comparable.")

a, b = st.columns(2)
with a:
    fig = px.bar(fin, x="calendar_quarter", y="revenue", color="ticker", barmode="group",
                 title="Quarterly revenue", labels={"calendar_quarter": "", "revenue": "USD"})
    st.plotly_chart(fig, width="stretch")
with b:
    fig = px.line(fin, x="calendar_quarter", y="revenue_growth_yoy", color="ticker", markers=True,
                  title="Revenue growth YoY", labels={"calendar_quarter": "", "revenue_growth_yoy": ""})
    fig.update_layout(yaxis_tickformat=".0%")
    st.plotly_chart(fig, width="stretch")

a, b = st.columns(2)
with a:
    fig = px.line(fin, x="calendar_quarter", y="net_margin_ttm", color="ticker", markers=True,
                  title="Net margin (TTM)", labels={"calendar_quarter": "", "net_margin_ttm": ""})
    fig.update_layout(yaxis_tickformat=".0%")
    st.plotly_chart(fig, width="stretch")
with b:
    sub = df[df.ticker.isin(picked) & (df.month_end >= "2018-01-01")].sort_values("month_end")
    sub["growth"] = 100 * (1 + sub.return_1m.fillna(0)).groupby(sub.ticker).cumprod()
    fig = px.line(sub, x="month_end", y="growth", color="ticker", title="Growth of $100 since 2018",
                  labels={"month_end": "", "growth": "USD"})
    st.plotly_chart(fig, width="stretch")

latest = df[df.ticker.isin(picked)].dropna(subset=["revenue_ttm"])
latest = latest[latest.month_end == latest.month_end.max()]
radar = latest.melt(id_vars="ticker", value_vars=[f"score_{p}" for p in PILLARS], var_name="pillar")
radar["pillar"] = radar.pillar.str.removeprefix("score_").str.title()
a, b = st.columns([1, 1])
with a:
    fig = px.line_polar(radar, r="value", theta="pillar", color="ticker", line_close=True, range_r=[0, 100],
                        title=f"Pillar scores vs sub-industry peers ({pd.Timestamp(latest.month_end.max()):%b %Y})")
    fig.update_traces(fill="toself", opacity=0.6)
    st.plotly_chart(fig, width="stretch")
with b:
    st.subheader("Key numbers")
    show = latest.set_index("ticker")[["sub_industry", "revenue_ttm", "revenue_growth_yoy", "net_margin_ttm",
                                       "roe_ttm", "debt_to_equity", "volatility_52w", "return_52w"]].T
    st.dataframe(show, width="stretch")
if fin.is_restated.any():
    st.caption("ℹ️ Some quarters were restated in a later filing; values shown are the latest filed.")
