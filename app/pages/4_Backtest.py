import pandas as pd
import plotly.express as px
import streamlit as st

import backtest
from common import composite, monthly, weight_sliders

st.set_page_config(page_title="Backtest", layout="wide")
st.title("Would this strategy have returned more to clients?")
st.caption("Every quarter end, pick the top-N companies by your weighted score using only data public at that "
           "date, buy at the first weekly close after the quarter end, hold equally weighted for 3 months, then "
           "repeat. Compared with simply holding QQQ or SPY under the same entry rule. Max drawdown is measured at "
           "quarter ends only (the weekly path of the holdings is not simulated). Ignores trading costs and taxes; "
           "past performance does not guarantee future results.")

df = monthly()
w = weight_sliders()
top_n = st.sidebar.slider("Holdings per quarter", 3, 10, 5)
max_per_sub = st.sidebar.slider("Max per sub-industry", 1, 5, 2)
start = st.sidebar.slider("Start year", 2017, 2024, 2018)
excluded = st.sidebar.multiselect("Exclude from universe", sorted(df.ticker.unique()),
                                  help="Does the result survive without its biggest winners (e.g. NVDA)?")

df = df[(df.month_end.dt.month % 3 == 0) & (df.month_end.dt.year >= start) & ~df.ticker.isin(excluded)].copy()
df["score"] = composite(df, w)
df = df.dropna(subset=["score"])

r, picks, missing = backtest.run(df, top_n, max_per_sub)
if r.empty:
    st.warning("Not enough history for this selection.")
    st.stop()
if missing:
    st.warning("No 3-month return for these picks, so their quarter averages the other holdings: " + ", ".join(missing))
if len(r) != 4 * backtest.years(r.index):
    st.warning("Some quarters are missing, so the returns below skip those periods.")
growth = 10_000 * (1 + r).cumprod()
growth.loc[r.index[0] - pd.offsets.QuarterEnd()] = 10_000
growth = growth.sort_index()

st.subheader("Growth of $10,000")
fig = px.line(growth, labels={"value": "Portfolio value (USD)", "month_end": "", "variable": ""})
fig.update_traces(selector={"name": "Strategy"}, line={"width": 4})
st.plotly_chart(fig, width="stretch")

table = backtest.stats(r)
st.dataframe(table, width="stretch", column_config={
    "Final value of $10,000": st.column_config.NumberColumn(format="$%.0f"),
    "Annualised return": st.column_config.NumberColumn(format="percent"),
    "Annualised volatility": st.column_config.NumberColumn(format="percent"),
    "Max drawdown": st.column_config.NumberColumn(format="percent"),
    "Quarters beating QQQ": st.column_config.NumberColumn(format="percent")})

edge = table.loc["Strategy", "Annualised return"] - table.loc["QQQ", "Annualised return"]
(st.success if edge > 0 else st.warning)(
    f"With these weights the strategy returned **{edge:+.1%} per year** vs QQQ over {len(r)} quarters.")

st.subheader("Is it the scoring, or the universe?")
st.caption("The 20 companies were chosen with today's knowledge (survivorship bias), so even random picks from them "
           "may beat QQQ. Here 500 portfolios are picked at random each quarter under the same rule (same number of "
           "holdings, same sub-industry cap, same quarters, same exclusions). The scoring adds value only if the "
           "strategy sits well to the right of this distribution.")
rand = st.cache_data(show_spinner="Simulating random portfolios…")(backtest.random_cagrs)(
    df, tuple(r.index), top_n, max_per_sub)
strat, qqq = table.loc["Strategy", "Annualised return"], table.loc["QQQ", "Annualised return"]
ew = table.loc["Equal-weight universe", "Annualised return"]
c = st.columns(2) + st.columns(2)
c[0].metric("Universe vs QQQ (per year)", f"{ew - qqq:+.1%}", help="Equal-weight of all companies minus QQQ")
c[1].metric("Scoring vs universe (per year)", f"{strat - ew:+.1%}", help="Strategy minus equal-weight of all companies")
c[2].metric("Random portfolios beating QQQ", f"{(rand > qqq).mean():.0%}")
c[3].metric("Random portfolios beating strategy", f"{(rand >= strat).mean():.1%}",
            help="Below 5% suggests the scoring is better than luck; 34 quarters is still a small sample")
fig = px.histogram(x=rand, nbins=40, labels={"x": "Annualised return of a random portfolio"})
for name, x, dash in [("Strategy", strat, "solid"), ("QQQ", qqq, "dash"), ("Equal-weight", ew, "dot")]:
    fig.add_vline(x=x, line_dash=dash, annotation_text=name)
fig.update_layout(xaxis_tickformat=".0%", yaxis_title="Number of portfolios", bargap=0.05)
st.plotly_chart(fig, width="stretch")

with st.expander("Holdings at each rebalance"):
    st.dataframe(pd.DataFrame(picks), hide_index=True, width="stretch", column_config={
        "Next 3m return": st.column_config.NumberColumn(format="percent")})
