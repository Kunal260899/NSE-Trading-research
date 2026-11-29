# Nifty 200 universe file

`nifty200.csv` is a point-in-time snapshot of the Nifty 200 constituent symbols.

- Constituents snapshot: 6 November 2026
- Exchange: NSE
- Rows: 200
- Columns: `symbol`, `exchange`, `enabled`

The list was checked against the NSE constituent listing. NSE's official Nifty 200
index page provides the downloadable constituent CSV and identifies the index
composition and latest page update. Constituents can change at index reviews, so
refresh this snapshot from the official NSE Indices download before using the
universe for live market monitoring.

Official source:
https://www.nseindia.com/static/products-services/indices-nifty200-index

The `enabled` field lets you temporarily exclude a symbol without deleting it.
Use lowercase `true` or `false`.
