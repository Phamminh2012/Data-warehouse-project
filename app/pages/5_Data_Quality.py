import plotly.express as px
import streamlit as st

from common import q

st.set_page_config(page_title="Data quality & lineage", page_icon="🛡️", layout="wide")
st.title("🛡️ Data quality, history & lineage")
st.caption("Can the decision makers trust the numbers? Quality checks run after every load; "
           "every table keeps its full version history (Apache Iceberg snapshots).")

dq = q("SELECT * FROM iceberg.ops.dq_results ORDER BY run_ts")
latest = dq.sort_values("run_ts").groupby(["table_name", "check_name"]).tail(1)
c = st.columns(3)
c[0].metric("Checks (latest run)", len(latest))
c[1].metric("Passing", int(latest.passed.sum()))
c[2].metric("Failing", int((~latest.passed).sum()))
st.dataframe(latest[["layer", "table_name", "check_name", "severity", "value", "op", "threshold", "passed",
                     "run_ts"]].sort_values(["passed", "layer"]), hide_index=True, width="stretch")

dq["run_day"] = dq.run_ts.dt.date
trend = dq.groupby(["run_day", "layer"]).passed.mean().reset_index()
fig = px.line(trend, x="run_day", y="passed", color="layer", markers=True, title="Pass rate over time",
              labels={"passed": "Share of checks passing", "run_day": ""})
fig.update_layout(yaxis_tickformat=".0%")
st.plotly_chart(fig, width="stretch")

st.subheader("Time travel: version history of a Gold table")
table = st.selectbox("Table", ["fact_company_monthly", "fact_financials", "fact_stock_weekly", "dim_company"])
snaps = q(f'SELECT committed_at, snapshot_id, operation, summary[\'total-records\'] AS total_records '
          f'FROM "{table}$snapshots" ORDER BY committed_at DESC')
st.dataframe(snaps, hide_index=True, width="stretch")
if len(snaps) >= 2:
    new, old = snaps.snapshot_id.iloc[0], snaps.snapshot_id.iloc[1]
    diff = q(f"""SELECT count(*) AS n FROM (
                 SELECT * FROM {table} FOR VERSION AS OF {new}
                 EXCEPT SELECT * FROM {table} FOR VERSION AS OF {old})""")
    st.info(f"Rows new or changed in the latest version vs the previous one: **{int(diff.n[0])}**")

st.subheader("Lineage")
st.markdown("End-to-end lineage (API → Bronze → Silver → Gold, with run history and column-level lineage) is "
            "in **Marquez**: [open the lineage graph](http://localhost:3000).")
