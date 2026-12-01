# InfluxDB monitoring: dashboard

The dashboard shows what bots and account monitors write to InfluxDB 3. It never talks to InfluxDB or the bots
itself: it reads everything through the api-server's `/metrics` endpoints. The api-server repo's
`INFLUXDB_MONITORING.md` covers the server side, and hummingbot's `docs/INFLUXDB_MONITORING.md` covers what is
written.

## Why InfluxDB

Before, the api-server kept only each bot's latest values, so the dashboard couldn't show history: uptime, hangs and
crashes, orders against the price, or market data second by second. In November 2026 the team adopted InfluxDB 3
Core, after a proof of concept showed fast queries (23–65 ms over days of data) on little memory (about 0.5 GB).
Bots write to it, the api-server serves it, and this dashboard draws the charts, so no Grafana is needed. The team
chose to monitor exchange accounts first, so the account page is the one in the menu.

## Pages

- **Account Monitoring** (Trading Bots → Account Monitoring): one exchange account's balances, open orders (now and
  on the price over time), fills, market data, and a chart comparing up to three of them. It doesn't matter which bot
  or person acts on the account.
- **Bot Monitoring** (hidden for now): per-bot health (running, hung, down, stopped), uptime and incidents, each order
  against the price, active orders, and PnL. Its code is in `frontend/pages/orchestration/bot_monitoring/`. To show it
  again, add its `st.Page` back to `frontend/pages/permissions.py`.

## What it needs

- An api-server with monitoring on (`INFLUXDB_ENABLED=true`), recent enough to have the account endpoints
  (`/metrics/accounts`, and `/metrics/account-order-history` for the orders chart and Compare).
- `servers.yml` (or `BACKEND_API_*` in `CONFIG.py`) pointing at that api-server.
- For Account Monitoring: hummingbot's `account_monitor` script running for each account. For Bot Monitoring: bots
  running with the `INFLUXDB_*` settings.
- **Streamlit 1.62 or newer.** The pages use lazy tabs (`tab.open`) and `persist_state`, and were tested on 1.62.0.
  `requirements.txt` and `environment_conda.yml` ask for `streamlit>=1.62.0`, so an older environment gets upgraded.

## Using Account Monitoring

1. Pick the account at the top. Each account monitor shows up as `<account name> · <exchange>`.
2. Read the status line under it: how the monitor reads the account ("following the account's stream" with the
   messages in the last minute and any reconnects, or "read over REST"), when it last checked over REST, and anything
   it couldn't read. A warning means the monitor stopped (nothing new for over a minute over REST, over 150 s with the
   stream, which checks every 60 s) or the exchange refused a read.
3. Pick the time range, from 15 minutes to 3 days, and how often the open tab reads again: **Refresh** 2, 5 (the
   default) or 10 seconds, or Off to read a table without it moving, or to zoom into a chart.
4. The tabs:
   - **Balances**: per asset, total, available, and the part held by open orders; below, one asset's total and
     available over time as steps, with the part held by open orders shaded between them.
   - **Open orders**: first a chart of one pair: best bid and best ask with the spread shaded between them, each
     order as a see-through line at its price from when it was seen open until it was filled or cancelled (a step
     where its price changed), and fills as triangles. Hovering lists the orders open at that moment, nearest first,
     with each one's distance from the best bid or ask and its amount. Below it, every open order on the account now:
     pair, side, price, distance from mid, amount, filled, value, how long it has been open, and its order ids. The
     client order id hints at who placed it: on CoinDCX, our hummingbot bots' ids start with `haveli-`.
   - **Fills**: the account's trades in the range, newest first, with a summary per pair (bought, spent, sold,
     received, fees).
   - **Market data**: the watched pairs' best bid, best ask and mid over time, spread, depth within 1% of mid, and
     how long ago the order book last changed.
   - **Compare**: pick up to three series of one pair to see on one time axis. Prices (best bid, best ask, mid, buy
     order prices, sell order prices, fill prices) share the top chart. Every other series (spread %, bid or ask
     depth, seconds since the book changed, or an asset's total, available or in-orders balance) gets its own short
     chart below it, on the same time axis, and one hover lists them all. No chart has two scales: two scales on one
     chart make lines look related when they aren't.
5. Reading the charts:
   - Colours mean the same on every chart: bids and buys teal, asks and sells red, the account's own orders
     see-through so the market reads first; balances blue (total), orange (available) and aqua (in orders).
   - Prices and balances are steps: a value holds until it changes. Price ticks are round numbers; the hover gives the
     pair's own decimals.
   - The price axis fits the market and the orders within 2% of it. Orders further away are named under the chart,
     and a double-click shows them (another brings the view back).
   - To zoom, drag a box on the chart with Refresh set to Off: each refresh draws the charts anew and resets the view.

Times are IST. Values are in each pair's quote currency (INR, USDT, …).

## How it reads the data

- `api_client/routers/metrics.py` (`MetricsRouter`) has one method per `/metrics` endpoint. Every call only reads.
- Only the open tab calls the api-server, so the other tabs cost nothing.
- Each tab redraws on its own: one failing view shows its error without blanking the page.

## Limits

- **3 days per window**, the most InfluxDB 3 Core reads in one query.
- **Open orders need exchange support.** Only exchanges whose connector can list an account's open orders fill that
  tab; today that's CoinDCX. Balances, fills and market data have wider support.
- **Short-lived orders can be missed over REST.** Without an account stream, an order that lives shorter than the
  monitor's update interval (5 s by default) may never show under Open orders. Its fills still show. With the stream
  (CoinDCX), every order change is written as it arrives.
- **Orders chart and Compare cover the watched pairs.** The account monitor writes order rows and market data only
  for the pairs in its config.
- **Colours** were checked for colour-blind readers on the dark theme (each chart's colours against each other).
- **A refresh resets a zoom.** Streamlit 1.62 identifies a chart by its whole figure, so new data means a new chart,
  and plotly's way of keeping a zoom (`uirevision`) has nothing to keep. Zoom with Refresh off.
- **Long ranges show sampled orders.** From 1 hour up, the api-server sends each order once per step (10 s for an
  hour, 1 minute for 6 hours, 4 minutes for 24 hours, 12 minutes for 3 days) instead of every change: the CoinDCX
  account we watch writes about 25,000 order rows an hour, far too many to send and draw on every refresh. An order
  that lives shorter than one step may not show; 15 minutes shows every change. The chart's caption says the step.

## Files

- `frontend/pages/orchestration/account_monitoring/` (`app.py`, `README.md`): the Account Monitoring page.
- `frontend/pages/orchestration/bot_monitoring/` (`app.py`, `README.md`): the hidden Bot Monitoring page.
- `frontend/pages/permissions.py`: which pages are in the menu.
- `api_client/routers/metrics.py`: the API client for `/metrics`.

## Troubleshooting

| The page says | Why, and what to do |
|---|---|
| "Monitoring is off on this api-server" | Turn it on in the api-server (`make monitoring`, add the printed lines to `.env`, restart) |
| "The api-server can't reach InfluxDB" | InfluxDB is down or `INFLUXDB_URL` is wrong on the api-server |
| "No account monitor has written in the last day" | Start hummingbot's `account_monitor` script for the account |
| "This api-server has no account monitoring endpoints" | The api-server is older than the account endpoints; update it |
| "Reload this browser tab" | The browser session started before these pages existed; reload it |
| "The account monitor hasn't written for …" | The monitor stopped, or can't reach InfluxDB; check its terminal or `status` |
