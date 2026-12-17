import pandas as pd
import streamlit as st
import yaml

from frontend.components.config_loader import get_default_config_loader
from frontend.components.save_config import render_save_config
from frontend.pages.config.cross_arb.user_inputs import break_even_gross_pct, user_inputs
from frontend.st_utils import initialize_st_page

initialize_st_page(title="Cross Arb", icon="⚖️")
st.text("Create a config for cross-exchange arbitrage (cross_arb): buy where the coin is cheap, sell where it is dear.")

get_default_config_loader("cross_arb")

inputs, errors = user_inputs()
st.session_state["default_config"].update(inputs)

with st.expander("Trade Economics", expanded=True):
    fees = inputs["taker_fee_pct"]
    a, b = inputs["exchange_a"], inputs["exchange_b"]
    rows = []
    for buy, sell in ((a, b), (b, a)):
        be = break_even_gross_pct(fees.get(buy, 0.0), fees.get(sell, 0.0), inputs["gst_pct"], inputs["tds_pct"])
        rows.append({"Direction": f"buy {buy} → sell {sell}", "Break-even gross gap (%)": round(be, 4)})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    worst_break_even = max(r["Break-even gross gap (%)"] for r in rows)
    threshold_pct = inputs["min_profitability"] * 100
    if inputs["trigger_on"] == "gross" and threshold_pct < worst_break_even:
        st.warning(f"Min Profitability ({threshold_pct:.3f}% gross) is below break-even ({worst_break_even:.3f}%): "
                   f"trades at the threshold lose cash today until the TDS is refunded.")
    else:
        st.caption("Break-even includes both taker fees (with GST) and the TDS withheld on the sale.")

with st.expander("Config Preview (YAML)", expanded=False):
    st.code(yaml.safe_dump(dict(st.session_state["default_config"]), sort_keys=False), language="yaml")

st.write("---")
if errors:
    st.error(f"Fix {len(errors)} error(s) above before saving: " + " ".join(errors))
else:
    render_save_config(
        st.session_state["default_config"]["id"],
        st.session_state["default_config"],
    )
