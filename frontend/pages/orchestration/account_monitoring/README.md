# Account Monitoring

One exchange account's balances, open orders, fills and market data. They come from the account's **account
monitor**: hummingbot's `account_monitor` script, a bot that never places or cancels an order and holds the account's
API keys. So the page shows the whole account, whatever acts on it: any bot on that account, or a person. The page
reads everything through the api-server's `/metrics` endpoints. Times are IST.

## What it needs

- An api-server with monitoring on: `make monitoring` in the api-server folder, add the lines it prints to its
  `.env`, and restart it.
- An account monitor per account, run like any bot with the account's keys (`connect <exchange>`) and the
  `INFLUXDB_*` settings. Its config names the account, the exchange and the pairs to watch. On an exchange whose
  connector passes on the account's private stream (CoinDCX today), it writes every order, balance and trade change as
  it arrives and checks the account over REST every `rest_check_interval` (default 60 s). Elsewhere it reads the
  account over REST every `update_interval` (default 5 s).

## Tabs

Pick the account at the top. The line under it says how its monitor reads the account (following its stream, or over
REST), when it last checked, and what it couldn't read. **Refresh** sets how often the open tab reads again (2, 5 or 10
seconds, or Off to keep it still, for reading and for zooming into a chart); the time range (15 minutes to 3 days)
applies to every tab.

- **Balances**: what the account holds now per asset (total, available, and the part held by open orders), and one
  asset's total and available over time, with the part held by open orders shaded between them.
- **Open orders**: a chart of one pair over the time range: best bid and best ask with the spread shaded between
  them, each of the account's orders as a see-through line at its price from when it was seen open until it was filled
  or cancelled (a step where its price changed), and fills as triangles. Hovering lists the orders open at that moment,
  nearest first, each with its distance from the best bid or ask and its amount. Then every open order on the account
  now: pair, side, price, distance from mid, amount, filled, value, how long it has been open, and its order ids.
- **Fills**: the account's trades in the time range, newest first, with a summary per pair (bought, sold, fees).
- **Market data**: the watched pairs' order books over time: best bid, best ask and mid (the spread shaded), spread,
  depth within 1% of mid, and how long ago the book last changed.
- **Compare**: up to three series of one pair on one time axis, for example best bid and ask against the account's
  buy order prices. Prices (best bid, best ask, mid, buy and sell order prices, fill prices) share the top chart; every
  other series (spread, depth, book age, or one asset's balance) gets its own short chart below it, and one hover
  lists them all. No chart has two scales.

## Reading the charts

- Colours mean the same on every chart: bids and buys teal, asks and sells red, the account's own orders see-through
  so the market's lines read first. They were checked for colour-blind readers on the dark theme.
- Prices and balances are drawn as steps: a value holds until it changes.
- One hover per moment lists every series at that time, with prices in the pair's own decimals.
- The price axis fits the market and the orders within 2% of it. Orders further away are named under the chart;
  double-click the chart to see them, and again to come back.
- To zoom (drag a box on the chart), set Refresh to Off first: each refresh redraws the charts and resets the view.

## Limits

- Without an account stream, an order that lives shorter than the monitor's update interval may never show under
  Open orders; its fills still show under Fills. With the stream, every order change is written.
- Open orders need the exchange's "list open orders" call (or its stream) in the connector. CoinDCX has both; other
  exchanges show the tab empty until theirs is added.
- The orders chart and Compare cover the watched pairs only: the account monitor writes orders and market data for
  those.
- From 1 hour up, the orders chart and Compare's order prices show each order sampled on a fixed step (10 s for an
  hour, 1 minute for 6 hours, 4 minutes for 24 hours, 12 minutes for 3 days): a busy account changes its orders too
  often to send and draw every change (the CoinDCX account we watch writes about 25,000 order rows an hour). An order
  that lives shorter than one step may not show. 15 minutes shows every change.
- At most 3 days per window: InfluxDB 3 Core reads about 72 hours of a table in one query.

The Bot Monitoring page (bot health, orders per bot, PnL) is hidden from the menu for now; its code stays in
`bot_monitoring/`, and adding it back to `frontend/pages/permissions.py` brings it back.
