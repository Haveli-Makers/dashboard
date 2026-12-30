# Account Monitoring

One exchange account's balances, open orders, fills and market data. They come from the account's **account
monitor**: hummingbot's `account_monitor` script, a bot that never places or cancels an order and holds the account's
API keys. So the page shows what happens on the account whoever acts on it: any bot on that account, or a person.
Open orders and market data cover the **watched pairs**, those in the monitor's config. The page reads everything
through the api-server's `/metrics` endpoints. Times are IST.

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
seconds, or Off to keep it still); the time range (a dropdown, from 1 second to 3 days) applies to every tab. Under 5
minutes the charts get every row as written, each line starting at the range's start with the value in effect then.

- **Balances**: what the account holds now per asset (total, available, and the part held by open orders), and one
  asset over time: Total at first, with Available and In orders as chips to add.
- **Open orders**: a chart of one pair over the time range: best bid and best ask with the spread shaded between
  them, each of the account's orders as a see-through line at its price from when it was seen open until it was filled
  or cancelled (a step where its price changed), and fills as triangles (off at first). Hovering lists the orders open
  at that moment,
  nearest first, each with its distance from the best bid or ask and its amount. Then every open order on the watched
  pairs now: pair, side, price, distance from mid, amount, filled, value, how long it has been open, and its order ids.
- **Fills**: the account's trades in the time range, newest first, with a summary per pair (bought, spent, sold,
  received, fees). Fees are added up per asset, where the exchange names a fee's asset.
- **Market data**: the watched pairs' order books over time: best bid and best ask with the spread shaded (mid as a
  chip to add), spread, and depth within 1% of mid. A line says when the book last changed and the longest it stayed
  unchanged in the range.
- **Compare**: up to three series of one pair on one time axis, for example best bid and ask against the account's
  buy order prices. Prices (best bid, best ask, mid, buy and sell order prices, fill prices) share the top chart; every
  other series (spread, depth, book age, or one asset's balance) gets its own short chart below it, and one hover
  lists them all. No chart has two scales.

## Reading the charts

- Colours mean the same on every chart: bids and buys teal, asks and sells red, the account's own orders see-through
  so the market's lines read first. They were checked for colour-blind readers on the dark theme.
- Prices and balances are drawn as steps: a value holds until it changes.
- One hover per moment lists every series at that time, with prices in the pair's own decimals.
- Each chart starts minimal. The chips above it ("Lines") add or remove lines, and the choice stays through
  refreshes and tab switches. The legend under a chart is only a key.
- On the order charts (Open orders, and Compare's prices), **Price axis** stretches the price axis: it reaches 2% beyond
  the market at first (from the lowest best bid to the highest best ask in the range); ± 1%, ± 0.5% and ± 0.2% stretch
  it further, spreading the lines apart; All orders fits every order. Orders outside the view are named under the
  chart. The choice stays through refreshes. To stretch time, pick a shorter range (down to 1 second).
- The hover answers wherever the pointer is, with the values in effect at that moment.
- Inside a chart, drag a box to zoom, drag the end of an axis to stretch just that axis (the middle of an axis pans
  it), or use the mouse wheel. The axes you moved stay as you set them through refreshes and tab switches, and the
  others keep following the data; double-click to go back to the page's view. Changing the pair, time range or Price
  axis starts from the page's view.
- The last button in a chart's toolbar (top right, on hover) shows the chart full screen; it keeps updating there, and
  Esc or the button again leaves it.
- The charts are drawn by `frontend/components/live_plotly`, which keeps each chart on the page and updates it in place
  (Streamlit's own chart would be drawn anew on every refresh, losing the zoom).

## Limits

- Without an account stream, an order that lives shorter than the monitor's update interval may never show under
  Open orders; its fills still show under Fills. With the stream, every order change is written.
- Open orders need the exchange's "list open orders" call (or its stream) in the connector. CoinDCX has both; other
  exchanges show the tab empty until theirs is added.
- Open orders, the orders chart and Compare cover the watched pairs only: the account monitor writes orders and market
  data for those. An order on another pair doesn't show, but the funds it holds do, as In orders under Balances.
- The Fills tab reads the newest 5,000 fills of the range. When there may be more it says so, because the totals are
  then too low: pick a shorter range.
- From 1 hour up, the orders chart and Compare's order prices show each order sampled on a fixed step (10 s for an
  hour, 1 minute for 6 hours, 4 minutes for 24 hours, 12 minutes for 3 days): a busy account changes its orders too
  often to send and draw every change (the CoinDCX account we watch writes about 25,000 order rows an hour). An order
  that lives shorter than one step may not show. 15 minutes shows every change.
- At most 3 days per window: InfluxDB 3 Core reads about 72 hours of a table in one query.

The Bot Monitoring page (bot health, orders per bot, PnL) is hidden from the menu for now; its code stays in
`bot_monitoring/`, and adding it back to `frontend/pages/permissions.py` brings it back.
