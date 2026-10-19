import pandas as pd
import plotly.express as px
import streamlit as st

from common import BENCH_COLORS, SUB_COLORS, dq_summary, pct, weekly

st.set_page_config(page_title="Tech Investment DSS", page_icon="📈", layout="wide")
st.title("📈 S&P 500 Tech Investment DSS — Market overview")
st.caption("Decision: which of 20 S&P 500 tech companies to hold this quarter to return the most to our clients. "
           "Flow: **Overview → Screener → Compare → Shortlist → Backtest**.")

wk = weekly()
st.caption(f" Prices through **{wk.week.max():%d %b %Y}** · {dq_summary()}")
subs =sorted(wk.sub_industry.unique())
chosen = st.sidebar.multiselect("Sub-industries", subs, subs)
years = st.sidebar.slider("Period", 2016, int(wk.week.dt.year.max()), (2021, int(wk.week.dt.year.max())))
wk = wk[wk.sub_industry.isin(chosen) & wk.week.dt.year.between(*years)]
if wk.empty:
    st.warning("No data for this selection.")
    st.stop()

latest = wk[wk.week == wk.week.max()]
bench = wk.drop_duplicates("week")[["week", "qqq_return", "spy_return"]].set_index("week")
qqq_52w = (1 + bench.qqq_return.tail(52)).prod() - 1
best = latest.loc[latest.return_52w.idxmax()]

c = st.columns(4)
c[0].metric("Companies", latest.ticker.nunique())
c[1].metric("Latest week", latest.week.max().strftime("%d %b %Y"))
c[2].metric("QQQ, last 52 weeks", pct(qqq_52w))
c[3].metric("Best 52-week performer", best.ticker, pct(best.return_52w))

st.subheader("Growth of $100")
mode = st.radio("Show", ["Sub-industry average", "Individual companies"], horizontal=True)
if mode == "Sub-industry average":
    lines = wk.groupby(["week", "sub_industry"]).weekly_return.mean().unstack()
else:
    lines = wk.pivot_table(index="week", columns="ticker", values="weekly_return")
lines["QQQ (benchmark)"] = bench.qqq_return
lines["SPY (benchmark)"] = bench.spy_return
growth = 100 * (1 + lines.fillna(0)).cumprod()
fig = px.line(growth, labels={"value": "Value of $100", "week": "", "variable": ""},
              color_discrete_map={**SUB_COLORS, **BENCH_COLORS})
for name in ["QQQ (benchmark)", "SPY (benchmark)"]:
    fig.update_traces(selector={"name": name}, line={"dash": "dash", "width": 3})
st.plotly_chart(fig, width="stretch")

left, right = st.columns(2)
with left:
    st.subheader("Risk vs return (last 52 weeks)")
    fig = px.scatter(latest, x="volatility_52w", y="return_52w", color="sub_industry", text="ticker",
                     color_discrete_map=SUB_COLORS,
                     labels={"volatility_52w": "Annualised volatility", "return_52w": "52-week return"})
    fig.update_traces(textposition="top center")
    fig.update_layout(xaxis_tickformat=".0%", yaxis_tickformat=".0%")
    fig.add_hline(y=qqq_52w, line_dash="dash", annotation_text="QQQ")
    st.plotly_chart(fig, width="stretch")
with right:
    st.subheader("Latest snapshot")
    table = latest[["ticker", "sub_industry", "adj_close", "return_52w", "excess_return_52w_vs_qqq",
                    "volatility_52w"]].sort_values("return_52w", ascending=False)
    st.dataframe(table, hide_index=True, width="stretch", column_config={
        "adj_close": st.column_config.NumberColumn("Price", format="$%.2f"),
        "return_52w": st.column_config.NumberColumn("52w return", format="percent"),
        "excess_return_52w_vs_qqq": st.column_config.NumberColumn("vs QQQ", format="percent"),
        "volatility_52w": st.column_config.NumberColumn("Volatility", format="percent")})
