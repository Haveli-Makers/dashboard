"""
A plotly chart that stays on the page across reruns.

st.plotly_chart (Streamlit 1.62) identifies a chart by its whole figure, so whenever the data changes, as it does on
every refresh, the browser gets a brand-new chart and the reader's zoom, stretched axes and panning are gone. This
component has a fixed identity (its key): each rerun sends the new figure to the same chart, which updates in place
(Plotly.react), and plotly keeps what the reader changed while `revision` stays the same. Change the revision (another
pair, time range or price view) to start again from the figure's own view.

The reader's axis ranges also come back to the page and are kept in st.session_state, so a chart drawn anew (after a
tab switch) starts from them while the revision is unchanged. A button in the chart's toolbar shows it full screen.

plotly.js comes from the installed plotly package, the version plotly.py writes figures for: it is copied next to
index.html into a new private folder when this module loads. Nothing is loaded from the internet.
"""
import atexit
import json
import os
import shutil
import tempfile
from typing import Any, Dict, Optional

import plotly
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

_SOURCE = os.path.dirname(os.path.abspath(__file__))


def _build_dir() -> str:
    """
    The folder Streamlit serves the component from: index.html, and plotly.js from the plotly package. It is new each
    time, and only this user can open it: in a folder with a known name, another user of the machine could put their
    own script first. It is removed when the server stops.
    """
    target = tempfile.mkdtemp(prefix="live_plotly_")
    atexit.register(shutil.rmtree, target, ignore_errors=True)
    shutil.copyfile(os.path.join(_SOURCE, "index.html"), os.path.join(target, "index.html"))
    shutil.copyfile(os.path.join(os.path.dirname(plotly.__file__), "package_data", "plotly.min.js"),
                    os.path.join(target, "plotly.min.js"))
    return target


_component = components.declare_component("live_plotly", path=_build_dir())


def live_plotly_chart(figure: go.Figure, key: str, revision: str,
                      config: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """
    Draws the figure under this key (keep the key the same from run to run). While `revision` stays the same, the
    reader's zoom and axes stay. Returns the reader's last view: {"revision", "ranges": {axis: range or None}}.
    """
    view_key = f"{key}__view"
    saved = st.session_state.get(view_key)
    restore = saved if isinstance(saved, dict) and saved.get("revision") == revision else None
    spec = json.loads(figure.to_json())
    spec.get("layout", {}).pop("template", None)  # the chart takes the page's theme instead (and each refresh is smaller)
    value = _component(spec=spec, revision=revision, restore=restore, config=config or {},
                       height=int(figure.layout.height or 450), key=key, default=None)
    if isinstance(value, dict) and value.get("revision") == revision:
        st.session_state[view_key] = value
    return value
