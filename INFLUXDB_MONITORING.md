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
3. Pick the time range from the dropdown, from 1 second to 3 days (1, 5 and 30 seconds, 1, 5 and 15 minutes, 1, 6
   and 24 hours, 3 days), and how often the open tab reads again: **Refresh** 2, 5 (the default) or 10 seconds, or
   Off to read a table without it moving. Under 5 minutes the charts get every row as written, each line starting at
   the range's start with the value in effect then, so even 1 second shows the book and the orders across it.
4. The tabs:
   - **Balances**: per asset, total, available, and the part held by open orders; below, one asset over time as
     steps: Total at first, with Available and In orders as chips to add. The axis fits the lines shown.
   - **Open orders**: first a chart of one pair: best bid and best ask with the spread shaded between them, each
     order as a see-through line at its price from when it was seen open until it was filled or cancelled (a step
     where its price changed), and fills as triangles (off at first). Hovering lists the orders open at that moment,
     nearest first,
     with each one's distance from the best bid or ask and its amount. Below it, every open order on the watched pairs
     now: pair, side, price, distance from mid, amount, filled, value, how long it has been open, and its order ids. The
     client order id hints at who placed it: on CoinDCX, our hummingbot bots' ids start with `haveli-`.
   - **Fills**: the account's trades in the range, newest first, with a summary per pair (bought, spent, sold,
     received, and fees per asset).
   - **Market data**: the watched pairs' best bid and best ask over time (mid as a chip to add), spread, and depth
     within 1% of mid; a line says when the order book last changed and the longest it stayed unchanged in the range.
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
   - Each chart starts minimal; the chips above it ("Lines") add or remove lines, and the choice stays through
     refreshes and tab switches. The legend is only a key.
   - **Price axis** (Open orders, Compare) stretches the price axis: 2% beyond the market at first, then ± 1%, ± 0.5%
     and ± 0.2% spread the lines further apart; All orders fits every order. Orders outside the view are named under
     the chart. To stretch time, pick a shorter range (down to 1 second).
   - The hover answers wherever the pointer is, with the values in effect at that moment.
   - Inside a chart: drag a box to zoom, drag an axis's end to stretch that axis, or use the mouse wheel. The axes you
     moved stay as you set them through refreshes and tab switches, and the others keep following the data;
     double-click goes back to the page's view.
   - **Full screen**: the last button in a chart's toolbar (top right, on hover) shows the chart on the whole screen.
     It keeps updating there; Esc or the button again leaves it. Tables have Streamlit's own full-screen button.

Times are IST. Values are in each pair's quote currency (INR, USDT, …). A fee names its asset where the exchange gives
it; CoinDCX doesn't, and charges its fees in the quote currency.

## How it reads the data

- `api_client/routers/metrics.py` (`MetricsRouter`) has one method per `/metrics` endpoint. Every call only reads.
- Only the open tab calls the api-server, so the other tabs cost nothing.
- Each tab redraws on its own: one failing view shows its error without blanking the page.

## Limits

- **3 days per window**, the most InfluxDB 3 Core reads in one query.
- **Open orders need exchange support.** Only exchanges whose connector can list an account's open orders fill that
  tab; today that's CoinDCX and WazirX. Balances, fills and market data have wider support.
- **Fees and TDS.** Where the exchange names a fee's asset (WazirX), the Fills tab shows it next to the fee. Where it
  withholds TDS (WazirX: 1% of each sale), a TDS column appears and the summary's Received is after TDS.
- **Short-lived orders can be missed over REST.** Without an account stream, an order that lives shorter than the
  monitor's update interval (5 s by default) may never show under Open orders. Its fills still show. With the stream
  (CoinDCX), every order change is written as it arrives.
- **Open orders, the orders chart and Compare cover the watched pairs.** The account monitor writes order rows and
  market data only for the pairs in its config. An order on another pair doesn't show, but the funds it holds do, as
  In orders under Balances.
- **5,000 fills at once.** The Fills tab reads the newest 5,000 fills of the range, the most the api-server sends, and
  warns when there may be more, because the totals are then too low.
- **Colours** were checked for colour-blind readers on the dark theme (each chart's colours against each other).
- **Charts are drawn by our own component** (`frontend/components/live_plotly`). Streamlit 1.62's `st.plotly_chart`
  identifies a chart by its whole figure, so new data means a brand-new chart and the reader's zoom is lost on every
  refresh. The component keeps the chart and updates it in place (Plotly.react), and lays the reader's view over each
  update, for the axes they moved. It uses plotly.js from the installed plotly package, copied into a private temporary
  folder at each start, so nothing loads from the internet.
- **Long ranges show sampled orders.** From 1 hour up, the api-server sends each order once per step (10 s for an
  hour, 1 minute for 6 hours, 4 minutes for 24 hours, 12 minutes for 3 days) instead of every change: the CoinDCX
  account we watch writes about 25,000 order rows an hour, far too many to send and draw on every refresh. An order
  that lives shorter than one step may not show; 15 minutes shows every change. The chart's caption says the step.

## Files

- `frontend/pages/orchestration/account_monitoring/` (`app.py`, `README.md`): the Account Monitoring page.
- `frontend/components/live_plotly/` (`__init__.py`, `index.html`): the chart component that keeps the reader's view.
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
| "The account monitor hasn't written for …" | The monitor stopped, or can't reach InfluxDB; check its terminal or `status` |
