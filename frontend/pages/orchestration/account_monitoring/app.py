"""
Account Monitoring: one exchange account's balances, open orders, fills and market data, from its account monitor (a
hummingbot bot that never trades and holds the account's keys), read through the api-server's /metrics endpoints.

  Balances      what the account holds now per asset (total, available, in orders), and each asset over time
  Open orders   every open order on the pairs the monitor watches, whoever placed it (any bot, or a person), and each
                order on the price chart: a line at its price for as long as it was open, with the fills
  Fills         the account's trades in the time range
  Market data   the watched pairs' order books over time: best bid and ask, mid, spread, depth, book age
  Compare       up to three series on one time axis: prices (best bid and ask, mid, order and fill prices) together,
                every other series (spread, depth, book age, a balance) in its own chart below

Where the exchange has an account stream (CoinDCX), the monitor writes every change as it happens; the page shows it
at the next refresh (every 2, 5 or 10 s). Time ranges go from 1 second to 3 days. Times are IST. Needs an api-server
with monitoring on (INFLUXDB_ENABLED) and an account monitor running.
"""
import asyncio
import math
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import aiohttp
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend.components.live_plotly import live_plotly_chart
from frontend.st_utils import get_backend_api_client, initialize_st_page

TZ = "Asia/Kolkata"
REFRESH = {"Off": None, "2 s": 2, "5 s": 5, "10 s": 10}
# Time ranges in seconds. Under 5 minutes the api-server sends every row as written, and each line starts at the range's
# start with the value in effect then, so even a 1-second range draws the book and the orders across it.
RANGES = {"1 sec": 1, "5 sec": 5, "30 sec": 30, "1 min": 60, "5 min": 300, "15 min": 900, "1 hour": 3600,
          "6 hours": 6 * 3600, "24 hours": 24 * 3600, "3 days": 3 * 24 * 3600}
SHORT_RANGE_S = 300
FILLS_LIMIT = 5000  # the most fills the api-server sends at once
# The monitor checks the account over REST every 60 s when it follows the stream, and every 5 s otherwise (the
# defaults): this long without an update means it isn't running.
STALE_S = {"stream": 150, "rest": 60}
# The Compare tab: prices share one chart; every other series gets its own chart underneath, on the same time axis.
PRICE_SERIES = ["Best bid", "Best ask", "Mid price", "Buy order prices", "Sell order prices", "Fill prices"]
OTHER_SERIES = ["Spread %", "Bid depth within 1% (quote)", "Ask depth within 1% (quote)",
                "Seconds since the order book changed", "Balance: total", "Balance: available", "Balance: in orders"]
# Colours follow what a line shows, the same on every chart, checked for colour-blind readers on the dark theme:
# bids and buys teal, asks and sells red; the account's own orders see-through, so the market's lines read first.
SIDE_COLORS = {"BUY": "#26a69a", "SELL": "#ef5350"}
ORDER_COLORS = {"BUY": "rgba(38, 166, 154, 0.6)", "SELL": "rgba(239, 83, 80, 0.6)"}
MID_COLOR = "#c3c2b7"
SPREAD_FILL = "rgba(195, 194, 183, 0.12)"
BALANCE_COLORS = {"total": "#3987e5", "available": "#d95926", "in_orders": "#199e70"}
SERIES_COLORS = {"Spread %": "#3987e5", "Seconds since the order book changed": MID_COLOR,
                 "Bid depth within 1% (quote)": SIDE_COLORS["BUY"], "Ask depth within 1% (quote)": SIDE_COLORS["SELL"],
                 "Balance: total": BALANCE_COLORS["total"], "Balance: available": BALANCE_COLORS["available"],
                 "Balance: in orders": BALANCE_COLORS["in_orders"]}
SURFACE = "#0e1117"  # the dark theme's background: the ring around fill markers
CROSSHAIR = "rgba(250, 250, 250, 0.4)"
# "Price axis" on the order charts: how far the axis reaches beyond the market (best bid to best ask over the range),
# in % of the mid. A smaller reach stretches the axis, spreading the lines apart; orders beyond it are named under the
# chart. "All orders" fits every order and fill, however far.
PRICE_VIEWS = {"All orders": None, "± 2%": 2.0, "± 1%": 1.0, "± 0.5%": 0.5, "± 0.2%": 0.2}
# Mouse-wheel zoom on top of plotly's drag zoom (drag an axis's end to stretch that axis only).
CHART_CONFIG = {"scrollZoom": True, "displaylogo": False}
# Points a balance chart is laid on, so the hover finds the balance in effect wherever the pointer is.
BALANCE_GRID_POINTS = 400
ORDER_LINES = ["best bid", "best ask", "buy orders", "sell orders", "buy fills", "sell fills"]
HOVER_ORDERS = 5  # orders listed per side in the hover, nearest first


class MonitoringError(Exception):
    """A /metrics call failed. The message says why, in plain words."""


def call(method: Callable, *args, **kwargs):
    """Calls a metrics endpoint. Any failure becomes a MonitoringError with a readable message."""
    try:
        return method(*args, **kwargs)
    except aiohttp.ClientResponseError as e:
        raise MonitoringError(explain(e.status, e.message)) from e
    except (aiohttp.ClientError, asyncio.TimeoutError, OSError) as e:
        raise MonitoringError(f"The api-server did not answer: {str(e) or type(e).__name__}") from e


def explain(status: int, message: str) -> str:
    if status == 401:
        return "The api-server refused the login. Check this server's username and password in servers.yml."
    if status == 404:
        return "This api-server has no account monitoring endpoints (/metrics/accounts). It needs a newer version."
    return f"The api-server refused the request ({status}): {message}"


def window(seconds: int) -> Dict[str, int]:
    """A time range as the api-server takes it: minutes from 5 minutes up, seconds under that."""
    return {"minutes": seconds // 60} if seconds >= SHORT_RANGE_S else {"seconds": seconds}


def one_per_trade(fills: pd.DataFrame) -> pd.DataFrame:
    """Each trade once. The api-server already sends each trade once; an older one could send a trade twice for a few
    minutes after an account monitor restarted (it writes the last day's trades again)."""
    keys = [column for column in ("pair", "side", "trade_id") if column in fills]
    return fills.drop_duplicates(subset=keys).reset_index(drop=True) if keys and not fills.empty else fills


# ------------------------------------------------------------------------------------------- formatting helpers

def frame(rows) -> pd.DataFrame:
    return pd.DataFrame(rows or [])


def local(values) -> pd.Series:
    """API times (UTC) in IST, without the zone, so plotly draws them as they are."""
    times = pd.to_datetime(pd.Series(values), utc=True, format="ISO8601")
    return times.dt.tz_convert(TZ).dt.tz_localize(None)


def now_local() -> pd.Timestamp:
    return pd.Timestamp.now(tz=TZ).tz_localize(None)


def clock(times: pd.Series) -> pd.Series:
    """IST times as text: the time of day, with the date when it isn't today."""
    today = now_local().normalize()
    return times.map(lambda t: "" if pd.isna(t) else t.strftime("%H:%M:%S" if t.normalize() == today else "%d %b %H:%M:%S"))


def num(value) -> Optional[float]:
    """A finite float, or None (InfluxDB leaves missing fields out as null)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def text(value) -> str:
    """A label, or "" when missing (pandas turns a missing string into NaN, which would print as "nan")."""
    return "" if value is None or (isinstance(value, float) and math.isnan(value)) else str(value)


def duration(seconds) -> str:
    seconds = int(max(num(seconds) or 0, 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours >= 24:
        return f"{hours // 24} d {hours % 24} h"
    if hours:
        return f"{hours} h {minutes} min"
    return f"{minutes} min {secs} s" if minutes else f"{secs} s"


def price_digits(values: Iterable) -> int:
    """Decimals that show about five significant digits of a typical price: 2 for 3,000.00, 5 for 0.35000."""
    prices = sorted(abs(number) for number in map(num, values) if number)
    if not prices:
        return 2
    return min(10, max(2, 4 - math.floor(math.log10(prices[len(prices) // 2]))))


def fmt_price(value, digits: int) -> str:
    number = num(value)
    return "–" if number is None else f"{number:,.{digits}f}"


def fmt_prices_by_pair(rows: pd.DataFrame) -> List[str]:
    """A table's prices, each with the decimals that suit its own pair: 9,000,000.00 next to 0.00072000."""
    digits = {pair: price_digits(prices) for pair, prices in rows.groupby("pair", dropna=False)["price"]}
    return [fmt_price(price, digits.get(pair) or price_digits([price])) for price, pair in zip(rows["price"], rows["pair"])]


def fmt_amount(value) -> str:
    number = num(value)
    return "–" if number is None else (f"{number:,.8f}".rstrip("0").rstrip(".") or "0")


def fmt_quote(value, digits: int = 2) -> str:
    number = num(value)
    return "–" if number is None else f"{number:,.{digits}f}"


def fmt_asset_amount(value, asset) -> str:
    """An amount with its asset when the exchange names one: "0.58926 INR"."""
    shown, asset = fmt_amount(value), text(asset)
    return f"{shown} {asset}" if asset and shown != "–" else shown


def sum_per_asset(values: pd.Series, assets: pd.Series) -> str:
    """A sum, with its asset when the exchange names one; one sum per asset when there are several."""
    sums = values.groupby(assets).sum(min_count=1).dropna()
    return " + ".join(fmt_asset_amount(total, asset) for asset, total in sums.items()) or "–"


def legend_below(height: int) -> Dict[str, Any]:
    """A horizontal legend under the x axis: at the top it collides with the chart's toolbar."""
    return dict(orientation="h", yanchor="top", y=-70 / max(height - 100, 100), x=0, traceorder="normal", title_text="")


def pct(value: float) -> str:
    """A signed distance in %, with a third decimal under 0.1%."""
    return f"{value:+.3f}%" if abs(value) < 0.1 else f"{value:+.2f}%"


def quoted_decimals(values: Iterable, fallback: int) -> int:
    """The decimals a pair's prices are quoted in, read from order and fill prices (171290.1 -> 1)."""
    found = None
    for value in list(values)[:2000]:
        number = num(value)
        if number is not None:
            found = max(found or 0, len(f"{abs(number):.8f}".rstrip("0").partition(".")[2]))
    return fallback if found is None else found


def price_frame(rows) -> pd.DataFrame:
    """Market samples with local times, and numbers (a missing value is NaN)."""
    price = frame(rows)
    if not price.empty:
        price["time"] = local(price["time"])
        for column in ("best_bid", "best_ask", "mid_price", "spread_pct", "bid_depth_1pct", "ask_depth_1pct",
                       "book_age_s"):
            if column in price:
                price[column] = pd.to_numeric(price[column], errors="coerce")
    return price


def segment_frame(rows) -> pd.DataFrame:
    """Order segments (one per order and price) with local times; segments without a price are left out."""
    segments = frame(rows)
    if segments.empty:
        return segments
    segments["start"], segments["end"] = local(segments["start"]), local(segments["end"])
    for column in ("price", "amount", "filled"):
        if column in segments:
            segments[column] = pd.to_numeric(segments[column], errors="coerce")
    return segments.dropna(subset=["price"]).reset_index(drop=True)


def local_epoch(values) -> pd.Series:
    """Epoch seconds in IST, without the zone, like local()."""
    times = pd.to_datetime(pd.Series(values, dtype="float64"), unit="s", utc=True)
    return times.dt.tz_convert(TZ).dt.tz_localize(None)


def sampled_segment_frame(orders, every: int, until: Optional[str]) -> pd.DataFrame:
    """
    Orders the api-server sampled (one point per time step while open, for long windows) as segments, so the chart
    draws them as it draws exact ones: a price holds until the order's next point with another price. An order with
    no point in the next step closed within it, unless that step reaches the window's end, where it is still open.
    """
    end_of_window = pd.Timestamp(until).timestamp() if until else None
    rows = []
    for order in orders or []:
        points = [point for point in order.get("points") or [] if len(point) >= 2 and num(point[1]) is not None]
        start = None
        for index, (when, price, *rest) in enumerate(points):
            start = when if start is None else start
            following = points[index + 1] if index + 1 < len(points) else None
            joined = following is not None and following[0] - when <= every
            if joined and following[1] == price:
                continue  # the same price goes on into the next step
            if joined:
                end, outcome = following[0], "repriced"
            elif end_of_window is not None and when + every >= end_of_window:
                end, outcome = end_of_window, "open"
            else:
                end, outcome = when + every, "closed"
            rows.append({"order_id": order.get("order_id"), "side": order.get("side"), "price": price,
                         "amount": rest[0] if rest else None, "start": start, "end": end, "outcome": outcome})
            start = None
    segments = pd.DataFrame(rows)
    if not segments.empty:
        segments["start"], segments["end"] = local_epoch(segments["start"]), local_epoch(segments["end"])
        for column in ("price", "amount"):
            segments[column] = pd.to_numeric(segments[column], errors="coerce")
    return segments


def history_segments(history: Dict[str, Any]) -> Tuple[pd.DataFrame, Optional[int]]:
    """An order history's orders as segments, and the sampling step when the api-server sampled them."""
    every = history.get("sampled_every_s")
    if not every:
        return segment_frame(history.get("segments")), None
    return sampled_segment_frame(history.get("orders"), int(every), history.get("until")), int(every)


def sampling_note(every: Optional[int]) -> str:
    """Says that the orders are drawn from samples, on long ranges."""
    if not every:
        return ""
    step = f"{every // 60} min" if every >= 60 and every % 60 == 0 else f"{every} s"
    return (f" Orders are sampled every {step} on this range (each order's price at the end of every {step}): the "
            "account changes its orders too often to draw every change over hours.")


def fill_frame(rows) -> pd.DataFrame:
    fills = one_per_trade(frame(rows))
    if not fills.empty:
        fills["time"] = local(fills["time"])
        for column in ("price", "amount"):
            if column in fills:
                fills[column] = pd.to_numeric(fills[column], errors="coerce")
    return fills


# ------------------------------------------------------------------------------------------------------- charts
# One look for every chart: 2 px lines, steps where a value holds until it changes, prices on round ticks with the
# pair's decimals in the hover, and one hover per moment listing every series, wherever the pointer is. Charts are
# drawn with live_plotly_chart, which keeps the reader's zoom through refreshes; lines are picked with the chips above
# each chart, so the legend is only a key.

def style(figure: go.Figure, height: int, revision: str, title: Optional[str] = None) -> go.Figure:
    figure.update_layout(height=height, margin=dict(l=0, r=0, t=40 if title else 26, b=0),
                         legend=dict(**legend_below(height), itemclick=False, itemdoubleclick=False),
                         hovermode="x unified", hoverdistance=-1, spikedistance=-1, hoverlabel=dict(namelength=-1),
                         uirevision=revision)
    if title:  # a title left unset, not empty: the page would print "undefined"
        figure.update_layout(title=title)
    figure.update_xaxes(showspikes=True, spikemode="across", spikedash="solid", spikethickness=1,
                        spikecolor=CROSSHAIR, hoverformat="%d %b %H:%M:%S")
    return figure


def draw(figure: go.Figure, key: str, revision: str, seconds: int):
    """Draws a chart that keeps the reader's view through refreshes. Under 5 minutes the hover gives the time to the
    millisecond."""
    if seconds < SHORT_RANGE_S:
        figure.update_xaxes(hoverformat="%H:%M:%S.%L")
    live_plotly_chart(figure, key, revision, CHART_CONFIG)


def price_axis(decimals: int, focus: Optional[List[float]] = None) -> Dict[str, Any]:
    """Round ticks (172,000, not 172,000.00); the hover keeps the pair's decimals. A focus fixes the range."""
    settings: Dict[str, Any] = dict(tickformat=",", hoverformat=f",.{decimals}f")
    if focus:
        settings.update(range=focus, autorange=False)
    return settings


def line_picker(options: Sequence[str], default: Sequence[str], key: str, label: str = "Lines") -> List[str]:
    """Chips above a chart for the lines it draws. The choice stays through refreshes and tab switches."""
    return list(st.pills(label, list(options), selection_mode="multi", default=list(default), key=key,
                         persist_state="page") or [])


def price_view_picker(key: str) -> Optional[float]:
    """How far the price axis reaches beyond the market, in % of the mid (None: every order). It stays through
    refreshes."""
    choice = st.segmented_control(
        "Price axis", list(PRICE_VIEWS), default="± 2%", required=True, key=key, persist_state="page",
        help="How far the price axis reaches beyond the market (best bid to best ask). A smaller reach stretches the "
             "axis; orders beyond it are named under the chart. All orders: every order, however far.")
    return PRICE_VIEWS.get(choice, 2.0)


def series_chart(times: pd.Series, lines: Sequence[Tuple[str, pd.Series, str, str, str]], title: str,
                 revision: str, height: int = 260) -> go.Figure:
    """Lines over time, each given as (name, values, colour, line shape, hover template)."""
    figure = go.Figure()
    for name, values, color, shape, template in lines:
        figure.add_trace(go.Scatter(x=times, y=values, mode="lines", name=name, hovertemplate=template,
                                    line=dict(color=color, width=2, shape=shape)))
    style(figure, height, revision, title)
    figure.update_layout(showlegend=len(lines) > 1)
    return figure


def add_market(figure: go.Figure, price: pd.DataFrame, decimals: int, show: Sequence[str] = ("bid", "ask"),
               names: Optional[Dict[str, str]] = None):
    """Best bid and best ask as steps (a price holds until the book changes) with the spread shaded between them,
    and the mid dotted, its hover giving the spread."""
    names = {"bid": "best bid", "ask": "best ask", "mid": "mid", **(names or {})}
    form = f",.{decimals}f"
    drawn = []
    for key, column, color in (("bid", "best_bid", SIDE_COLORS["BUY"]), ("ask", "best_ask", SIDE_COLORS["SELL"])):
        if key not in show or column not in price or not price[column].notna().any():
            continue
        band = key == "ask" and "bid" in drawn  # filled down to the bid line, drawn just before
        figure.add_trace(go.Scatter(x=price["time"], y=price[column], mode="lines", name=names[key],
                                    line=dict(color=color, width=2, shape="hv"), hovertemplate=f"%{{y:{form}}}",
                                    fill="tonexty" if band else None, fillcolor=SPREAD_FILL if band else None))
        drawn.append(key)
    if "mid" in show and "mid_price" in price and price["mid_price"].notna().any():
        spread = ((price["best_ask"] - price["best_bid"]) / price["mid_price"] * 100
                  if {"best_bid", "best_ask"} <= set(price.columns) else pd.Series([None] * len(price)))
        figure.add_trace(go.Scatter(x=price["time"], y=price["mid_price"], mode="lines", name=names["mid"],
                                    line=dict(color=MID_COLOR, width=1, dash="dot", shape="hv"),
                                    customdata=[f" · spread {value:.3f}%" if num(value) is not None else ""
                                                for value in spread],
                                    hovertemplate=f"%{{y:{form}}}%{{customdata}}"))


def order_lines(segments: pd.DataFrame, side: str) -> Tuple[list, list]:
    """One side's orders as stepped lines: each order from when it was seen open until it closed, stepping where its
    price changed, with None between orders so they aren't joined."""
    xs: list = []
    ys: list = []
    rows = segments[segments["side"] == side].sort_values(["order_id", "start"])
    for _, order in rows.groupby("order_id", sort=False):
        end = price = None
        for start, stop, value in zip(order["start"], order["end"], order["price"]):
            if end is not None and start > end:  # not open in between: end the earlier run
                xs += [end, None]
                ys += [price, None]
            xs.append(start)
            ys.append(value)
            end, price = stop, value
        xs += [end, None]
        ys += [price, None]
    return xs, ys


def add_orders(figure: go.Figure, segments: pd.DataFrame, names: Dict[str, str]):
    """The account's orders, one line per order (see-through, under the hover readout instead of their own)."""
    if segments.empty:
        return
    for side in ("BUY", "SELL"):
        xs, ys = order_lines(segments, side) if side in names else ([], [])
        if xs:
            figure.add_trace(go.Scatter(x=xs, y=ys, mode="lines", name=names[side], hoverinfo="skip",
                                        connectgaps=False, line=dict(color=ORDER_COLORS[side], width=2, shape="hv")))


def orders_open_at(grid: np.ndarray, rows: pd.DataFrame) -> List[List[int]]:
    """For each time of a sorted grid, the positions (in rows) of the orders open at that moment."""
    first = np.searchsorted(grid, rows["start"].values.astype("datetime64[ns]"), side="left")
    last = np.searchsorted(grid, rows["end"].values.astype("datetime64[ns]"), side="left")
    if "outcome" in rows:
        last[(rows["outcome"] == "open").values] = len(grid)  # still open at the window's end
    open_at: List[List[int]] = [[] for _ in range(len(grid))]
    for position in np.nonzero(last > first)[0]:
        for index in range(first[position], last[position]):
            open_at[index].append(position)
    return open_at


def add_order_readout(figure: go.Figure, segments: pd.DataFrame, price: pd.DataFrame, decimals: int, base: str,
                      sides: Sequence[str] = ("BUY", "SELL")):
    """Invisible points at the market samples' times: the hover at any moment lists the orders open then, nearest
    first, with each one's distance from the best bid (buys) or best ask (sells) and its amount."""
    if segments.empty:
        return
    times = (price["time"].reset_index(drop=True) if not price.empty
             else pd.Series(sorted(set(segments["start"]) | set(segments["end"]))))
    grid = times.values.astype("datetime64[ns]")
    for side in sides:
        rows = segments[segments["side"] == side].reset_index(drop=True)
        if rows.empty:
            continue
        word, quote_side = ("Buy", "bid") if side == "BUY" else ("Sell", "ask")
        reference = (price[f"best_{quote_side}"].reset_index(drop=True)
                     if not price.empty and f"best_{quote_side}" in price else None)
        prices = rows["price"].to_numpy()
        amounts = rows["amount"].to_numpy() if "amount" in rows else [None] * len(rows)
        seen_from, seen_to = rows["start"].min(), rows["end"].max()
        ys, texts = [], []
        for index, positions in enumerate(orders_open_at(grid, rows)):
            ref = num(reference.iloc[index]) if reference is not None else None
            if not positions:  # "none open" only while the monitor was watching
                watched = seen_from <= times.iloc[index] <= seen_to
                ys.append(ref if watched else None)
                texts.append(f"{word} orders: none open")
                continue
            positions.sort(key=lambda position: prices[position], reverse=side == "BUY")
            lines = [fmt_price(prices[position], decimals)
                     + (f" · {pct((prices[position] / ref - 1) * 100)}" if ref else "")
                     + (f" · {fmt_amount(amounts[position])} {base}" if num(amounts[position]) is not None else "")
                     for position in positions[:HOVER_ORDERS]]
            if len(positions) > HOVER_ORDERS:
                lines.append(f"and {len(positions) - HOVER_ORDERS} more")
            texts.append(f"{word} orders ({len(positions)})" + (f", from the {quote_side}" if ref else "") + ":<br>"
                         + "<br>".join(lines))
            ys.append(prices[positions[0]])
        figure.add_trace(go.Scatter(x=times, y=ys, mode="lines", name=f"{word} orders", showlegend=False,
                                    line=dict(width=0, color=ORDER_COLORS[side]), customdata=texts,
                                    hovertemplate="%{customdata}<extra></extra>"))


def add_fills(figure: go.Figure, fills: pd.DataFrame, decimals: int, base: str, names: Dict[str, str]):
    """Fills as triangles, up for buys and down for sells, ringed in the background colour."""
    if fills.empty or "side" not in fills:
        return
    for side, symbol in (("BUY", "triangle-up"), ("SELL", "triangle-down")):
        rows = fills[fills["side"] == side]
        if rows.empty or side not in names:
            continue
        figure.add_trace(go.Scatter(
            x=rows["time"], y=rows["price"], mode="markers", name=names[side],
            marker=dict(color=SIDE_COLORS[side], size=11, symbol=symbol, line=dict(color=SURFACE, width=2)),
            customdata=rows["amount"].map(fmt_amount) if "amount" in rows else None,
            hovertemplate=f"%{{customdata}} {base} at %{{y:,.{decimals}f}}"))


def price_view(price: pd.DataFrame, segments: pd.DataFrame, fills: pd.DataFrame,
               reach: Optional[float]) -> Tuple[Optional[List[float]], pd.DataFrame]:
    """The price axis's range for a view: the market (best bid to best ask over the range) widened by `reach` % of the
    mid at most, fitted to the orders and fills inside that; and the orders left outside. With reach None ("All
    orders"), or no market, it is (None, no orders): plotly fits everything."""
    market = (pd.concat([price[column] for column in ("best_bid", "best_ask", "mid_price") if column in price])
              if not price.empty else pd.Series(dtype=float)).dropna()
    nothing = segments.iloc[0:0]
    if reach is None or market.empty:
        return None, nothing
    low, high, reference = market.min(), market.max(), market.median()
    lowest, highest = low - reference * reach / 100, high + reference * reach / 100
    prices = segments["price"] if not segments.empty else pd.Series(dtype=float)
    near = (prices >= lowest) & (prices <= highest)
    far = segments[~near] if not segments.empty else nothing
    fill_prices = fills["price"].dropna() if not fills.empty and "price" in fills else pd.Series(dtype=float)
    inside = pd.concat([market, prices[near], fill_prices[(fill_prices >= lowest) & (fill_prices <= highest)]])
    bottom, top = inside.min(), inside.max()
    pad = max((top - bottom) * 0.06, reference * 0.0005)
    return [float(max(bottom - pad, lowest)), float(min(top + pad, highest))], far


def far_note(far: pd.DataFrame, price: pd.DataFrame, decimals: int) -> str:
    """Names the orders outside the price axis's view, nearest first."""
    if far.empty:
        return ""
    latest = far.sort_values("start").groupby("order_id").tail(1)  # each order's latest price
    mids = price["mid_price"].dropna() if "mid_price" in price else pd.Series(dtype=float)
    mid = mids.iloc[-1] if not mids.empty else None
    parts = []
    for side, word, direction in (("BUY", "buy", "under"), ("SELL", "sell", "over")):
        values = sorted(latest.loc[latest["side"] == side, "price"], reverse=side == "BUY")
        if not values:
            continue
        shown = ", ".join(fmt_price(value, decimals) for value in values[:3]) + (", …" if len(values) > 3 else "")
        away = (f" ({'' if len(values) == 1 else 'the nearest '}{abs(values[0] / mid - 1) * 100:.1f}% {direction} mid)"
                if mid else "")
        parts.append(f"{len(values)} {word} order{'s' if len(values) > 1 else ''} at {shown}{away}")
    return "Outside the view: " + "; ".join(parts) + ". Pick \"All orders\" under Price axis to see them."


# ------------------------------------------------------------------------------------------------------ views

def status_line(metrics: Any, account: str, exchange: str):
    """When the account monitor last wrote, what it could read, and its last error."""
    try:
        rows = call(metrics.get_accounts)
    except MonitoringError as e:
        st.error(str(e))
        return
    row = next((row for row in rows if row.get("account") == account and row.get("exchange") == exchange), None)
    if row is None:
        st.warning("This account's monitor hasn't written in the last day.")
        return
    age, mode = num(row.get("age_s")), text(row.get("mode")) or "rest"
    if age is not None and age > STALE_S.get(mode, 60):
        st.warning(f"The account monitor hasn't written for {duration(age)}: is it running?")
    if text(row.get("error")):
        st.warning(f"Its last update had a problem: {row['error']}")
    unread = [what for what, key in (("balances", "balances_ok"), ("open orders", "orders_ok"), ("fills", "fills_ok"))
              if row.get(key) is False]
    how = (f"following the account's stream ({int(num(row.get('stream_messages')) or 0)} messages in the last minute"
           + (f", {int(num(row.get('stream_gaps')) or 0)} reconnects" if num(row.get("stream_gaps")) else "")
           + "), checked over REST" if mode == "stream" else "read over REST")
    st.caption(f"Account monitor: {how} {duration(age)} ago · {int(num(row.get('assets')) or 0)} assets with a balance"
               + (f" · {int(num(row.get('open_orders')) or 0)} open orders on the watched pairs" if row.get("orders_ok")
                  else "")
               + (f" · couldn't read {', '.join(unread)}" if unread else ""))


def balances_view(metrics: Any, account: str, exchange: str, seconds: int):
    try:
        data = call(metrics.get_balances, account=account, exchange=exchange, **window(seconds))
    except MonitoringError as e:
        st.error(str(e))
        return
    latest, history = frame(data.get("latest")), frame(data.get("history"))
    if latest.empty and history.empty:
        st.info("No balances in this window.")
        return
    if not latest.empty:
        total = latest["total"].map(num)
        available = latest["available"].map(num)
        st.dataframe(pd.DataFrame({
            "Asset": latest["asset"],
            "Total": total.map(fmt_amount),
            "Available": available.map(fmt_amount),
            "In orders": (total - available).map(lambda value: fmt_amount(max(value, 0)) if num(value) is not None else "–"),
        }), hide_index=True, width="stretch")
        st.caption(f"As of {clock(local(latest['time'])).max()}. Assets at zero are left out. \"In orders\" is the part "
                   "held by open orders.")
    if history.empty:
        return
    assets = sorted(history["asset"].unique())
    asset = st.selectbox("Asset over time", assets, key="am_balance_asset", persist_state="page")
    series = history[history["asset"] == asset].copy()
    series["time"] = local(series["time"])
    lines = line_picker(["Total", "Available", "In orders"], ["Total"], "am_balance_lines")
    if not lines:
        st.caption("Pick a line to draw.")
        return
    revision = f"balance-{account}-{exchange}-{asset}-{seconds}"
    draw(balance_figure(series, asset, lines, seconds, revision), "am_balance_chart", revision, seconds)
    st.caption("Steps: a balance holds until it changes (the last value in each time step). Hover anywhere for the "
               "balances at that moment; the axis fits the lines shown. \"In orders\" is the part held by open orders.")


def balance_figure(series: pd.DataFrame, asset: str, lines: Sequence[str], seconds: int, revision: str) -> go.Figure:
    """The picked balances as steps, laid on a time grid so the hover gives the balance in effect at any moment.
    The axis fits the lines shown; it isn't pulled down to 0."""
    data = pd.DataFrame({"time": series["time"].astype("datetime64[ns]"), "total": series["total"].map(num),
                         "available": series["available"].map(num)}).dropna(subset=["time"]).sort_values("time")
    data["in_orders"] = (data["total"] - data["available"]).clip(lower=0)
    end = now_local()
    start = max(data["time"].min(), end - pd.Timedelta(seconds=seconds))
    grid = pd.DataFrame({"time": pd.date_range(start, end, periods=BALANCE_GRID_POINTS).astype("datetime64[ns]")})
    times = pd.concat([data[["time"]], grid]).drop_duplicates().sort_values("time")
    filled = pd.merge_asof(times, data, on="time", direction="backward")
    figure = go.Figure()
    for name, column in (("Total", "total"), ("Available", "available"), ("In orders", "in_orders")):
        if name in lines:
            figure.add_trace(go.Scatter(x=filled["time"], y=filled[column], mode="lines", name=name,
                                        line=dict(color=BALANCE_COLORS[column], width=2, shape="hv"),
                                        customdata=filled[column].map(fmt_amount),
                                        hovertemplate=f"%{{customdata}} {asset}"))
    style(figure, 300, revision, f"{asset} balance")
    figure.update_layout(showlegend=len(lines) > 1)
    return figure


def latest_mids(metrics: Any, exchange: str) -> Dict[str, float]:
    """The latest mid price per pair of this exchange, from the market samples; empty if there are none."""
    try:
        feeds = call(metrics.get_feeds)
    except MonitoringError:
        return {}
    return {row["pair"]: num(row.get("mid_price")) for row in feeds or []
            if row.get("exchange") == exchange and num(row.get("mid_price"))}


def account_pairs(metrics: Any, exchange: str) -> List[str]:
    """The pairs the account monitor watches: those it wrote market data for in the last day."""
    try:
        return sorted(market["pair"] for market in call(metrics.get_markets) or [] if market.get("exchange") == exchange)
    except MonitoringError:
        return []


def orders_figure(price: pd.DataFrame, segments: pd.DataFrame, fills: pd.DataFrame, pair: str, revision: str,
                  lines: Sequence[str] = tuple(ORDER_LINES), reach: Optional[float] = 2.0) -> Tuple[go.Figure, str]:
    """The picked lines: best bid and ask with the spread between them, each order as a line at its price for as long
    as it was open, the fills, and a hover listing the orders open at each moment. The price axis reaches `reach` %
    beyond the market (None: everything). Returns the note about orders outside the view."""
    base = pair.split("-")[0]
    fallback = price_digits(price["mid_price"]) if "mid_price" in price else 2
    decimals = quoted_decimals(list(segments.get("price", [])) + list(fills.get("price", [])), fallback)
    sides = {side: f"{word} orders" for side, word in (("BUY", "buy"), ("SELL", "sell")) if f"{word} orders" in lines}
    fill_sides = {side: f"{word} fills" for side, word in (("BUY", "buy"), ("SELL", "sell")) if f"{word} fills" in lines}
    shown = segments[segments["side"].isin(list(sides))] if not segments.empty else segments
    shown_fills = fills[fills["side"].isin(list(fill_sides))] if not fills.empty and "side" in fills else fills.iloc[0:0]
    figure = go.Figure()
    add_market(figure, price, decimals, [key for key, name in (("bid", "best bid"), ("ask", "best ask")) if name in lines])
    add_orders(figure, shown, sides)
    add_order_readout(figure, shown, price, decimals, base, sides=list(sides))
    add_fills(figure, shown_fills, decimals, base, fill_sides)
    focus, far = price_view(price, shown, shown_fills, reach)
    style(figure, 440, revision, f"{pair}: the account's orders on the price")
    figure.update_layout(yaxis=price_axis(decimals, focus))
    return figure, far_note(far, price, decimals)


def orders_view(metrics: Any, account: str, exchange: str, seconds: int):
    try:
        data = call(metrics.get_account_orders, account=account, exchange=exchange)
    except MonitoringError as e:
        st.error(str(e))
        return
    age, orders, mode = data.get("checked_age_s"), frame(data.get("orders")), data.get("mode")
    if age is None:
        st.info("The account monitor hasn't read the open orders yet."
                + (f" Its last update said: {data['error']}" if data.get("error") else ""))
        return
    read = (f"live from the account's stream (checked against REST {duration(age)} ago)" if mode == "stream"
            else f"read from the exchange {duration(age)} ago")
    orders_chart(metrics, account, exchange, seconds)
    if orders.empty:
        st.markdown("**Open orders:** none right now on the watched pairs.")
        st.caption(f"The account's open orders on the pairs in its monitor's config, {read}.")
        return
    mids = latest_mids(metrics, exchange)
    now_ms = pd.Timestamp.now(tz="UTC").timestamp() * 1000
    created = orders["created_ms"] if "created_ms" in orders else pd.Series([None] * len(orders))
    st.markdown(f"**Open orders ({len(orders)})**")
    st.dataframe(pd.DataFrame({
        "Pair": orders["pair"],
        "Side": orders["side"],
        "Price": fmt_prices_by_pair(orders),
        "From mid": [f"{(num(price) / mids[pair] - 1) * 100:+.3f}%" if pair in mids and num(price) else "–"
                     for price, pair in zip(orders["price"], orders["pair"])],
        "Amount": orders["amount"].map(fmt_amount),
        "Filled": orders["filled"].map(fmt_amount) if "filled" in orders else "–",
        "Value (quote)": [fmt_quote((num(price) or 0) * (num(amount) or 0)) for price, amount
                          in zip(orders["price"], orders["amount"])],
        "Open for": [duration((now_ms - num(ms)) / 1000) if num(ms) else "–" for ms in created],
        "Order id": orders["order_id"].map(text),
        "Client order id": orders["client_order_id"].map(text) if "client_order_id" in orders else "",
    }), hide_index=True, width="stretch")
    short_lived = ("" if mode == "stream" else " An order that lives shorter than the monitor's update interval may "
                   "never show here; its fills do show under Fills.")
    st.caption(f"Every open order on the watched pairs (those in the monitor's config), {read}, whoever placed it: any "
               "bot, or a person. Highest price first." + short_lived)


def orders_chart(metrics: Any, account: str, exchange: str, seconds: int):
    """One pair's orders over the time range, on its price."""
    pairs = account_pairs(metrics, exchange)
    if not pairs:
        return
    pair = st.selectbox("Pair", pairs, key="am_orders_pair", persist_state="page")
    left, right = st.columns([3, 2])
    with left:
        lines = line_picker(ORDER_LINES, ORDER_LINES[:4], "am_orders_lines")
    with right:
        reach = price_view_picker("am_orders_view")
    if not lines:
        st.caption("Pick a line to draw.")
        return
    try:
        history = call(metrics.get_account_order_history, account=account, exchange=exchange, pair=pair,
                       **window(seconds))
    except MonitoringError as e:
        st.error(str(e))
        return
    price, (segments, every) = price_frame(history.get("price")), history_segments(history)
    if price.empty and segments.empty:
        st.caption(f"No prices or orders for {pair} in this time range.")
        return
    revision = f"orders-{account}-{exchange}-{pair}-{seconds}-{reach}"
    figure, note = orders_figure(price, segments, fill_frame(history.get("fills")), pair, revision, lines, reach)
    draw(figure, "am_orders_chart", revision, seconds)
    st.caption("Each line is an order at its price, from when it was seen open until it was filled or cancelled; a "
               "step is a price change. Triangles are fills. Hover anywhere for the orders open at that moment and "
               "how far each is from the best bid or ask. Price axis stretches the price axis; so does dragging an "
               "axis's end, a box or the mouse wheel, and your view stays through refreshes (double-click to go "
               "back)." + sampling_note(every))
    if note:
        st.caption(note)


def fills_view(metrics: Any, account: str, exchange: str, seconds: int):
    try:
        rows = call(metrics.get_fills, account=account, exchange=exchange, limit=FILLS_LIMIT, **window(seconds)) or []
    except MonitoringError as e:
        st.error(str(e))
        return
    fills = one_per_trade(frame(rows))
    if fills.empty:
        st.info("No fills in this window.")
        return
    if len(rows) >= FILLS_LIMIT:
        st.warning(f"Only the newest {FILLS_LIMIT:,} fills are read, and this window may have more, so the totals can be "
                   "too low. Pick a shorter time range for full totals.")
    fills["time"] = local(fills["time"])
    for column in ("price", "amount", "quote_amount", "fee", "tds"):
        fills[column] = pd.to_numeric(fills[column].map(num), errors="coerce") if column in fills else np.nan
    for column in ("fee_asset", "tds_asset"):  # where the exchange names them (WazirX)
        fills[column] = fills[column].map(text) if column in fills else ""
    has_tds = bool(fills["tds"].notna().any())  # the tax WazirX withholds on sales
    received = "Received after TDS (quote)" if has_tds else "Received (quote)"
    summary = []
    for pair, rows in fills.groupby("pair"):
        buys, sells = rows[rows["side"] == "BUY"], rows[rows["side"] == "SELL"]
        withheld = sells.loc[sells["tds_asset"].isin(["", pair.rsplit("-", 1)[-1]]), "tds"].sum()  # in the quote
        row = {"Pair": pair, "Fills": len(rows), "Bought": fmt_amount(buys["amount"].sum()),
               "Spent (quote)": fmt_quote(buys["quote_amount"].sum()), "Sold": fmt_amount(sells["amount"].sum()),
               received: fmt_quote(sells["quote_amount"].sum() - withheld)}
        if has_tds:
            row["TDS"] = sum_per_asset(rows["tds"], rows["tds_asset"])
        row["Fees"] = sum_per_asset(rows["fee"], rows["fee_asset"])
        summary.append(row)
    st.dataframe(pd.DataFrame(summary), hide_index=True, width="stretch")
    table = {
        "Time": clock(fills["time"]),
        "Pair": fills["pair"],
        "Side": fills["side"],
        "Price": fmt_prices_by_pair(fills),
        "Amount": fills["amount"].map(fmt_amount),
        "Value (quote)": fills["quote_amount"].map(fmt_quote),
        "Fee": [fmt_asset_amount(fee, asset) for fee, asset in zip(fills["fee"], fills["fee_asset"])],
    }
    if has_tds:
        table["TDS"] = [fmt_asset_amount(tds, asset) for tds, asset in zip(fills["tds"], fills["tds_asset"])]
    table["Order id"] = fills["order_id"].map(text) if "order_id" in fills else ""
    table["Trade id"] = fills["trade_id"].map(text)
    st.dataframe(pd.DataFrame(table), hide_index=True, width="stretch")
    note = (f"{len(fills):,} fills in this window, newest first, from the exchange's trade history. Values are in each "
            "pair's quote currency. A fee names its asset where the exchange gives it, and fees are added up per asset "
            "(CoinDCX doesn't name it: its fees are in the quote currency).")
    if has_tds:
        note += (" TDS is the tax the exchange withheld (WazirX: 1% of each sale); Received is what the sales brought "
                 "in after it.")
    st.caption(note)


def feed_status(book_age: Any, sample_age: Any) -> str:
    book_age, sample_age = num(book_age), num(sample_age)
    if sample_age is not None and sample_age >= 10:
        return f"🔴 no new samples for {duration(sample_age)}"
    if book_age is not None and book_age >= 30:
        return f"🟠 order book unchanged for {duration(book_age)}"
    return "🟢 OK"


def market_view(metrics: Any, account: str, exchange: str, seconds: int):
    try:
        feeds = frame(call(metrics.get_feeds))
        markets = [market for market in call(metrics.get_markets) or [] if market.get("exchange") == exchange]
    except MonitoringError as e:
        st.error(str(e))
        return
    if not markets:
        st.info(f"No market data from {exchange} in the last day. The account monitor samples the order books of the "
                "pairs in its config every second.")
        return
    feeds = feeds[feeds["exchange"] == exchange] if not feeds.empty else feeds
    if not feeds.empty:
        feeds = feeds.sort_values("pair")
        sample_ages = feeds["sample_age_s"] if "sample_age_s" in feeds else [None] * len(feeds)
        st.dataframe(pd.DataFrame({
            "Pair": feeds["pair"],
            "Mid": [fmt_price(value, price_digits([value])) for value in feeds["mid_price"]],
            "Spread": feeds["spread_pct"].map(lambda value: "–" if num(value) is None else f"{num(value):.4f}%"),
            "Order book last changed": feeds["book_age_s"].map(lambda age: f"{duration(age)} ago"),
            "Feed": [feed_status(book, sample) for book, sample in zip(feeds["book_age_s"], sample_ages)],
        }), hide_index=True, width="stretch")
    pairs = [market["pair"] for market in markets]
    pair = st.selectbox("Pair", pairs, key="am_market_pair", persist_state="page")
    try:
        series = price_frame(call(metrics.get_market, exchange=exchange, pair=pair, **window(seconds)))
    except MonitoringError as e:
        st.error(str(e))
        return
    if series.empty:
        st.caption("No samples of this pair in this window.")
        return
    digits = price_digits(series["mid_price"])
    revision = f"market-{exchange}-{pair}-{seconds}"
    lines = line_picker(["best bid", "best ask", "mid"], ["best bid", "best ask"], "am_market_lines")
    if lines:
        figure = go.Figure()
        add_market(figure, series, digits, [key for key, name in (("bid", "best bid"), ("ask", "best ask"), ("mid", "mid"))
                                            if name in lines])
        style(figure, 320, revision, "Best bid, best ask and mid")
        figure.update_layout(yaxis=price_axis(digits), showlegend=len(lines) > 1)
        draw(figure, "am_price_chart", f"{revision}-price", seconds)
    quote = pair.split("-")[-1]

    def column(name: str) -> pd.Series:
        return series[name] if name in series else pd.Series([None] * len(series))

    depth = line_picker(["bids within 1%", "asks within 1%"], ["bids within 1%", "asks within 1%"], "am_depth_lines",
                        label="Depth lines")
    left, right = st.columns(2)
    with left:
        spread = [("spread", column("spread_pct"), SERIES_COLORS["Spread %"], "hv", "%{y:.4f}%")]
        draw(series_chart(series["time"], spread, "Spread %", f"{revision}-spread"), "am_spread_chart",
             f"{revision}-spread", seconds)
    with right:
        depth_lines = [line for line in (
            ("bids within 1%", column("bid_depth_1pct"), SIDE_COLORS["BUY"], "hv", f"%{{y:,.0f}} {quote}"),
            ("asks within 1%", column("ask_depth_1pct"), SIDE_COLORS["SELL"], "hv", f"%{{y:,.0f}} {quote}"))
            if line[0] in depth]
        if depth_lines:
            draw(series_chart(series["time"], depth_lines, "Depth within 1% of mid (quote)", f"{revision}-depth"),
                 "am_depth_chart", f"{revision}-depth", seconds)
    ages = column("book_age_s").map(num).dropna()
    book = (f" The order book last changed {duration(ages.iloc[-1])} ago; the longest it stayed unchanged in this "
            f"range: {duration(ages.max())}." if not ages.empty else "")
    st.caption("From the live order book the account monitor keeps for each watched pair: written whenever it changes, "
               "and at least every 10 s. How often a book changes depends on the exchange's feed." + book)


MARKET_COLUMNS = {"Best bid": "best_bid", "Best ask": "best_ask", "Mid price": "mid_price", "Spread %": "spread_pct",
                  "Bid depth within 1% (quote)": "bid_depth_1pct", "Ask depth within 1% (quote)": "ask_depth_1pct",
                  "Seconds since the order book changed": "book_age_s"}
BALANCE_COLUMNS = {"Balance: total": "total", "Balance: available": "available", "Balance: in orders": "in_orders"}


def compare_view(metrics: Any, account: str, exchange: str, seconds: int):
    """Up to three series on one time axis: the prices together on one chart, every other kind of value in its own
    short chart underneath (one scale per chart, so two lines never look related only because two scales line up)."""
    pairs = account_pairs(metrics, exchange)
    left, right = st.columns([3, 1])
    picked = left.multiselect("Series to compare (up to 3)", PRICE_SERIES + OTHER_SERIES, max_selections=3,
                              default=["Best bid", "Best ask", "Buy order prices"], key="am_compare_series")
    pair = right.selectbox("Pair", pairs, key="am_compare_pair", persist_state="page") if pairs else None
    if not picked:
        st.info("Pick one to three series.")
        return
    needs_market = any(name in MARKET_COLUMNS for name in picked)
    needs_orders = any(name in ("Buy order prices", "Sell order prices", "Fill prices") for name in picked)
    needs_balances = any(name in BALANCE_COLUMNS for name in picked)
    if (needs_market or needs_orders) and pair is None:
        st.info(f"No market data from {exchange} in the last day, so there is no pair to show.")
        return
    try:
        market = price_frame(call(metrics.get_market, exchange=exchange, pair=pair, **window(seconds))
                             if needs_market else [])
        history = (call(metrics.get_account_order_history, account=account, exchange=exchange, pair=pair,
                        **window(seconds)) if needs_orders else {})
        balances = frame((call(metrics.get_balances, account=account, exchange=exchange, **window(seconds)) or {})
                         .get("history") if needs_balances else [])
    except MonitoringError as e:
        st.error(str(e))
        return
    asset = None
    if needs_balances:
        assets = sorted(balances["asset"].unique()) if not balances.empty else []
        if assets:
            asset = st.selectbox("Asset", assets, key="am_compare_asset", persist_state="page")
    reach = price_view_picker("am_compare_view") if any(name in PRICE_SERIES for name in picked) else None
    revision = f"compare-{account}-{exchange}-{pair}-{asset}-{seconds}-{reach}-{'|'.join(picked)}"
    figure, note = compare_figure(picked, pair or "", market, history, balances, asset, revision, reach)
    if not figure.data:
        st.info("Nothing to draw for these series in this time range.")
        return
    draw(figure, "am_compare_chart", revision, seconds)
    st.caption(f"{pair or ''} over the time range. Prices share the top chart; every other series has its own chart "
               "below it, on the same time axis. Hover anywhere for every series at that moment."
               + sampling_note(history.get("sampled_every_s") if needs_orders else None))
    if note:
        st.caption(note)


def compare_figure(picked: List[str], pair: str, market: pd.DataFrame, history: Dict[str, Any],
                   balances: pd.DataFrame, asset: Optional[str], revision: str,
                   reach: Optional[float] = 2.0) -> Tuple[go.Figure, str]:
    """The Compare chart: a panel of prices, then one short panel per other series, stacked on one time axis."""
    base, quote = (pair.split("-") + ["", ""])[:2]
    price = market if not market.empty else price_frame(history.get("price"))
    (segments, _), fills = history_segments(history), fill_frame(history.get("fills"))
    fallback = price_digits(price["mid_price"]) if "mid_price" in price else 2
    decimals = quoted_decimals(list(segments.get("price", [])) + list(fills.get("price", [])), fallback)
    panels: List[Tuple[str, List[Any], bool]] = []  # (title, traces, whether it is the price panel)
    note, focus = "", None

    prices = [name for name in PRICE_SERIES if name in picked]  # bid before ask: the spread is shaded between them
    if prices:
        sides = {side: f"{word} order prices" for side, word in (("BUY", "Buy"), ("SELL", "Sell"))
                 if f"{word} order prices" in prices}
        shown = segments[segments["side"].isin(list(sides))] if not segments.empty else segments
        panel = go.Figure()
        add_market(panel, price, decimals, [key for key, name in (("bid", "Best bid"), ("ask", "Best ask"),
                                                                  ("mid", "Mid price")) if name in prices],
                   names={"bid": "Best bid", "ask": "Best ask", "mid": "Mid price"})
        add_orders(panel, shown, sides)
        add_order_readout(panel, shown, price, decimals, base, sides=list(sides))
        if "Fill prices" in prices:
            add_fills(panel, fills, decimals, base, {"BUY": "Fill prices (buy)", "SELL": "Fill prices (sell)"})
        focus, far = price_view(price, shown, fills if "Fill prices" in prices else fills.iloc[0:0], reach)
        note = far_note(far, price, decimals)
        if panel.data:
            panels.append((f"{pair} prices", list(panel.data), True))

    for name in (name for name in picked if name in OTHER_SERIES):
        if name in MARKET_COLUMNS:
            column = MARKET_COLUMNS[name]
            if market.empty or column not in market or not market[column].notna().any():
                continue
            template = {"spread_pct": "%{y:.4f}%", "book_age_s": "%{y:.1f} s"}.get(column, f"%{{y:,.0f}} {quote}")
            trace = go.Scatter(x=market["time"], y=market[column], mode="lines", name=name, showlegend=False,
                               hovertemplate=template, line=dict(color=SERIES_COLORS[name], width=2,
                                                                 shape="linear" if column == "book_age_s" else "hv"))
            panels.append((name, [trace], False))
        elif asset is not None:
            rows = balances[balances["asset"] == asset]
            total, available = rows["total"].map(num), rows["available"].map(num)
            values = {"total": total, "available": available,
                      "in_orders": (total - available).clip(lower=0)}[BALANCE_COLUMNS[name]]
            title = f"{asset} {name.split(': ')[1]}"
            trace = go.Scatter(x=local(rows["time"]), y=values, mode="lines", name=title, showlegend=False,
                               customdata=values.map(fmt_amount), hovertemplate=f"%{{customdata}} {asset}",
                               line=dict(color=SERIES_COLORS[name], width=2, shape="hv"))
            panels.append((title, [trace], False))

    figure = go.Figure()
    if not panels:
        return figure, note
    weights = [3.0 if is_price else 1.3 for _, _, is_price in panels]
    gap = 0.1 if len(panels) > 1 else 0.0  # room for the next panel's title
    usable, top, annotations = 1.0 - gap * (len(panels) - 1), 1.0, []
    for index, ((title, traces, is_price), weight) in enumerate(zip(panels, weights)):
        axis = "y" if index == 0 else f"y{index + 1}"
        for trace in traces:
            trace.update(yaxis=axis)
            figure.add_trace(trace)
        domain = [max(0.0, top - usable * weight / sum(weights)), top]
        settings = dict(domain=domain, anchor="x", **(price_axis(decimals, focus) if is_price else {}))
        figure.update_layout({"yaxis" if index == 0 else f"yaxis{index + 1}": settings})
        annotations.append(dict(text=f"<b>{title}</b>", x=0, xref="paper", xanchor="left", y=domain[1], yref="paper",
                                yanchor="bottom", showarrow=False, font=dict(size=12)))
        top = domain[0] - gap
    height = sum(320 if is_price else 150 for _, _, is_price in panels) + 60
    style(figure, height, revision)
    figure.update_layout(annotations=annotations, xaxis=dict(anchor=f"y{len(panels)}" if len(panels) > 1 else "y"))
    if len(panels) > 1:  # one hover box for every panel on the time axis
        figure.update_layout(hoversubplots="axis")
    return figure, note


# ---------------------------------------------------------------------------------------------------------- page

def monitoring_ready(metrics: Any) -> bool:
    """False, after saying why on the page, when this api-server can't serve monitoring."""
    try:
        health = call(metrics.get_health)
    except MonitoringError as e:
        st.error(str(e))
        return False
    if not health.get("enabled"):
        st.warning("Monitoring is off on this api-server. In the api-server folder run `make monitoring`, add the lines "
                   "it prints to `.env`, and restart the API.")
        return False
    if not health.get("influxdb_reachable"):
        st.error(f"The api-server can't reach InfluxDB: {health.get('influxdb_error')}")
        return False
    return True


def load_accounts(metrics: Any) -> Optional[List[Dict[str, Any]]]:
    try:
        return call(metrics.get_accounts) or []
    except MonitoringError as e:
        st.error(str(e))
        return None


initialize_st_page(icon="🏦", show_readme=False)
backend_api_client = get_backend_api_client()

st.title("🏦 Account Monitoring")
st.caption("Balances, open orders, fills and market data of an exchange account, from its account monitor: a bot that "
           "never trades, holding the account's keys. Times are IST.")

metrics_router = backend_api_client.metrics
if not monitoring_ready(metrics_router):
    st.button("Try again")
    st.stop()
accounts = load_accounts(metrics_router)
if accounts is None:
    st.stop()
if not accounts:
    st.info("No account monitor has written in the last day. Start hummingbot's `account_monitor` script with the "
            "account's keys and the INFLUXDB_* settings; the account shows up here a few seconds later.")
    st.button("Check again")
    st.stop()

names = [f"{account['account']} · {account['exchange']}" for account in accounts]
picked = st.selectbox("Account", names, key="am_account")
account = accounts[names.index(picked)]
range_column, refresh_column, _ = st.columns([2, 2, 3])
range_label = range_column.selectbox("Time range", list(RANGES), index=list(RANGES).index("1 hour"), key="am_range",
                                     help="How far back the charts and the Fills tab go, from 1 second to 3 days.")
refresh_label = refresh_column.segmented_control("Refresh", list(REFRESH), default="5 s", required=True,
                                                 key="am_refresh",
                                                 help="How often the page reads again. Off keeps it still, for reading "
                                                      "and for zooming into a chart: a refresh redraws the charts.")
range_s = RANGES[range_label]
refresh = REFRESH[refresh_label]
st.fragment(status_line, run_every=refresh)(metrics_router, account["account"], account["exchange"])

tabs = st.tabs(["Balances", "Open orders", "Fills", "Market data", "Compare"], key="am_tab", on_change="rerun")
for tab, view in zip(tabs, (balances_view, orders_view, fills_view, market_view, compare_view)):
    if tab.open is False:  # only the open tab runs, so only it polls the api-server
        continue
    with tab:
        try:  # one broken view must not blank the page
            st.fragment(view, run_every=refresh)(metrics_router, account["account"], account["exchange"], range_s)
        except Exception as e:
            st.exception(e)
