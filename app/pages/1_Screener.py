import plotly.express as px
import streamlit as st

from common import SUB_COLORS, month_picker, monthly

st.set_page_config(page_title="Screener", page_icon="🔎", layout="wide")
st.title("🔎 Fundamentals screener")
st.caption("Fundamentals are the latest quarter **already filed with the SEC** at the selected month end — "
           "no lookahead.")

df = monthly()
month = month_picker(df)
snap = df[df.month_end == month].copy()

st.sidebar.subheader("Filters")
subs = st.sidebar.multiselect("Sub-industries", sorted(snap.sub_industry.unique()), sorted(snap.sub_industry.unique()))
min_growth = st.sidebar.slider("Min revenue growth YoY (%)", -50, 100, -50, 5)
min_margin = st.sidebar.slider("Min net margin TTM (%)", -50, 60, -50, 5)
max_de = st.sidebar.slider("Max debt / equity", 0.0, 5.0, 5.0, 0.1)
max_vol = st.sidebar.slider("Max volatility (%)", 10, 120, 120, 5)

passes = (snap.sub_industry.isin(subs)
          & (snap.revenue_growth_yoy.fillna(-9) * 100 >= min_growth)
          & (snap.net_margin_ttm.fillna(-9) * 100 >= min_margin)
          & ((snap.debt_to_equity.fillna(0) <= max_de) | (max_de >= 5.0))
          & (snap.volatility_52w.fillna(9) * 100 <= max_vol))
snap["status"] = passes.map({True: "Passes", False: "Filtered out"})

st.metric("Companies passing", f"{passes.sum()} of {len(snap)}")

fig = px.scatter(snap, x="revenue_growth_yoy", y="net_margin_ttm", size=snap.revenue_ttm.fillna(0) / 1e9 + 1,
                 color="sub_industry", color_discrete_map=SUB_COLORS, symbol="status", text="ticker", hover_name="name",
                 symbol_map={"Passes": "circle", "Filtered out": "x"},
                 labels={"revenue_growth_yoy": "Revenue growth YoY", "net_margin_ttm": "Net margin (TTM)"},
                 title="Growth vs profitability (bubble size = TTM revenue)")
fig.update_traces(textposition="top center")
fig.update_layout(xaxis_tickformat=".0%", yaxis_tickformat=".0%", height=550)
st.plotly_chart(fig, width="stretch")

cols = ["ticker", "name", "sub_industry", "calendar_quarter", "revenue_ttm", "revenue_growth_yoy",
        "net_margin_ttm", "roe_ttm", "debt_to_equity", "debt_ratio", "volatility_52w", "return_52w"]
st.dataframe(snap[passes][cols].sort_values("revenue_growth_yoy", ascending=False), hide_index=True,
             width="stretch", column_config={
                 "calendar_quarter": "Latest filed quarter",
                 "revenue_ttm": st.column_config.NumberColumn("Revenue TTM", format="compact"),
                 "revenue_growth_yoy": st.column_config.NumberColumn("Rev growth", format="percent"),
                 "net_margin_ttm": st.column_config.NumberColumn("Net margin", format="percent"),
                 "roe_ttm": st.column_config.NumberColumn("ROE", format="percent"),
                 "debt_to_equity": st.column_config.NumberColumn("Debt/Equity", format="%.2f"),
                 "debt_ratio": st.column_config.NumberColumn("Liab/Assets", format="percent"),
                 "volatility_52w": st.column_config.NumberColumn("Volatility", format="percent"),
                 "return_52w": st.column_config.NumberColumn("52w return", format="percent")})
st.caption("ROE and debt/equity are blank for companies with negative equity (e.g. heavy buybacks), "
           "where those ratios are meaningless.")
