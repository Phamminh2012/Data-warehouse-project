import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from common import composite, monthly, weight_sliders

st.set_page_config(page_title="Backtest", page_icon="🧪", layout="wide")
st.title("🧪 Would this strategy have returned more to clients?")
st.caption("Every quarter end, pick the top-N companies by your weighted score using only data public at that "
           "date, hold them equally weighted for 3 months, then repeat. Compared with simply holding QQQ or SPY. "
           "Ignores trading costs and taxes; past performance does not guarantee future results.")

df = monthly()
w = weight_sliders()
top_n = st.sidebar.slider("Holdings per quarter", 3, 10, 5)
max_per_sub = st.sidebar.slider("Max per sub-industry", 1, 5, 2)
start = st.sidebar.slider("Start year", 2017, 2024, 2018)

df = df[(df.month_end.dt.month % 3 == 0) & (df.month_end.dt.year >= start) & df.fwd_return_3m.notna()].copy()
df["score"] = composite(df, w)
df = df.dropna(subset=["score"])

rows, picks = [], []
for month, snap in df.groupby("month_end"):
    chosen = (snap.sort_values("score", ascending=False)
              .groupby("sub_industry", group_keys=False).head(max_per_sub).head(top_n))
    rows.append({"month_end": month, "Strategy": chosen.fwd_return_3m.mean(),
                 "Equal-weight universe": snap.fwd_return_3m.mean(),
                 "QQQ": snap.qqq_fwd_return_3m.iloc[0], "SPY": snap.spy_fwd_return_3m.iloc[0]})
    picks.append({"Rebalance": f"{month:%b %Y}", "Holdings": ", ".join(chosen.ticker),
                  "Next 3m return": chosen.fwd_return_3m.mean()})
if not rows:
    st.warning("Not enough history for this selection.")
    st.stop()

r = pd.DataFrame(rows).set_index("month_end").dropna()
growth = 10_000 * (1 + r).cumprod()
growth.loc[r.index[0] - pd.offsets.QuarterEnd()] = 10_000
growth = growth.sort_index()


def stats(s: pd.Series) -> dict:
    years = len(s) / 4
    value = (1 + s).cumprod()
    return {"Final value of $10,000": 10_000 * value.iloc[-1],
            "Annualised return": value.iloc[-1] ** (1 / years) - 1,
            "Annualised volatility": s.std() * np.sqrt(4),
            "Max drawdown": (value / value.cummax() - 1).min(),
            "Quarters beating QQQ": (s > r.QQQ).mean()}


st.subheader("Growth of $10,000")
fig = px.line(growth, labels={"value": "Portfolio value (USD)", "month_end": "", "variable": ""})
fig.update_traces(selector={"name": "Strategy"}, line={"width": 4})
st.plotly_chart(fig, width="stretch")

table = pd.DataFrame({c: stats(r[c]) for c in r.columns}).T
st.dataframe(table, width="stretch", column_config={
    "Final value of $10,000": st.column_config.NumberColumn(format="$%.0f"),
    "Annualised return": st.column_config.NumberColumn(format="percent"),
    "Annualised volatility": st.column_config.NumberColumn(format="percent"),
    "Max drawdown": st.column_config.NumberColumn(format="percent"),
    "Quarters beating QQQ": st.column_config.NumberColumn(format="percent")})

edge = table.loc["Strategy", "Annualised return"] - table.loc["QQQ", "Annualised return"]
(st.success if edge > 0 else st.warning)(
    f"With these weights the strategy returned **{edge:+.1%} per year** vs QQQ over {len(r)} quarters.")

with st.expander("Holdings at each rebalance"):
    st.dataframe(pd.DataFrame(picks), hide_index=True, width="stretch", column_config={
        "Next 3m return": st.column_config.NumberColumn(format="percent")})
