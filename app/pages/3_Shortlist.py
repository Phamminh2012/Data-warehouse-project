import pandas as pd
import plotly.express as px
import streamlit as st

from common import PILLARS, composite, month_picker, monthly, weight_sliders

st.set_page_config(page_title="Shortlist", page_icon="🏆", layout="wide")
st.title("🏆 Investment shortlist")
st.caption("Rank the universe by a weighted score of five pillars. Each pillar is a 0–100 percentile **within "
           "the company's sub-industry**, so chipmakers are judged against chipmakers. Move the weights to "
           "match your investment view.")

df = monthly()
month = month_picker(df)
w = weight_sliders()
top_n = st.sidebar.slider("Shortlist size", 3, 10, 5)
max_per_sub = st.sidebar.slider("Max per sub-industry (diversification)", 1, 5, 2)

snap = df[df.month_end == month].copy()
snap["score"] = composite(snap, w)
ranked = snap.dropna(subset=["score"]).sort_values("score", ascending=False)
ranked["rank"] = range(1, len(ranked) + 1)
shortlist = ranked.groupby("sub_industry", group_keys=False).head(max_per_sub).head(top_n)

# --- macro context -------------------------------------------------------------
st.subheader(f"Macro backdrop — {pd.Timestamp(month):%B %Y}")
year_ago = df[df.month_end == pd.Timestamp(month) - pd.offsets.MonthEnd(12)]
now, then = snap.iloc[0], (year_ago.iloc[0] if len(year_ago) else None)
c = st.columns(5)
for col, (label, field, fmt) in zip(c, [
        ("Fed funds rate", "fed_funds_rate", "{:.2f}%"), ("10Y Treasury", "treasury_10y", "{:.2f}%"),
        ("CPI inflation YoY", "cpi_yoy", "{:.1%}"), ("VIX", "vix", "{:.1f}"),
        ("Semiconductor output YoY", "semis_production_yoy", "{:.1%}")]):
    v = now[field]
    delta = None if then is None or pd.isna(then[field]) or pd.isna(v) else v - then[field]
    col.metric(label, "–" if pd.isna(v) else fmt.format(v),
               None if delta is None else (fmt.format(delta) + " vs 1y ago"), delta_color="off")

# --- shortlist -----------------------------------------------------------------
st.subheader(f"Top {len(shortlist)} picks")
contrib = shortlist.melt(id_vars=["ticker"], value_vars=[f"score_{p}" for p in PILLARS], var_name="pillar")
contrib["pillar"] = contrib.pillar.str.removeprefix("score_")
total_w = sum(w.values())
contrib["points"] = contrib.value.fillna(0) * contrib.pillar.map(w) / total_w
fig = px.bar(contrib, y="ticker", x="points", color="pillar", orientation="h",
             category_orders={"ticker": shortlist.ticker.tolist(), "pillar": PILLARS},
             labels={"points": "Contribution to score (0–100)", "ticker": ""},
             title="Why each company made the list")
st.plotly_chart(fig, width="stretch")

st.dataframe(ranked[["rank", "ticker", "name", "sub_industry", "score"] + [f"score_{p}" for p in PILLARS]
                    + ["revenue_growth_yoy", "net_margin_ttm", "volatility_52w"]],
             hide_index=True, width="stretch", column_config={
                 "score": st.column_config.ProgressColumn("Score", min_value=0, max_value=100, format="%.0f"),
                 **{f"score_{p}": st.column_config.NumberColumn(p.title(), format="%.0f") for p in PILLARS},
                 "revenue_growth_yoy": st.column_config.NumberColumn("Rev growth", format="percent"),
                 "net_margin_ttm": st.column_config.NumberColumn("Net margin", format="percent"),
                 "volatility_52w": st.column_config.NumberColumn("Volatility", format="percent")})
st.caption("Diversification rule: at most "
           f"{max_per_sub} per sub-industry. Full ranking shown above for transparency.")

# --- sensitivity -------------------------------------------------------------------
st.subheader("How robust is the ranking?")
pillar = st.selectbox("Vary the weight of", PILLARS, format_func=str.title)
rows = []
for x in range(0, 101, 10):
    trial = dict(w, **{pillar: x})
    if not sum(trial.values()):
        continue
    s = composite(snap, trial).rank(ascending=False, method="min")
    rows += [{"weight": x, "ticker": t, "rank": r} for t, r in zip(snap.ticker, s) if pd.notna(r)]
sens = pd.DataFrame(rows)
sens = sens[sens.ticker.isin(ranked.ticker.head(10))]
fig = px.line(sens, x="weight", y="rank", color="ticker", markers=True,
              labels={"weight": f"{pillar.title()} weight (others unchanged)", "rank": "Rank"})
fig.update_yaxes(autorange="reversed", dtick=1)
st.plotly_chart(fig, width="stretch")
st.caption("Lines that stay flat are picks that hold regardless of this pillar's weight — those are the most "
           "defensible choices to bring to the Investment Committee.")
