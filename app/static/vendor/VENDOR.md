# Vendored front-end libraries (no CDN, no build toolchain; served only through fixed routes in app/server.py)

| File | Package | Version | Licence | Size (bytes) | Checksums |
|---|---|---|---|---|---|
| lightweight-charts.standalone.production.js | lightweight-charts (TradingView) | 5.3.0 | Apache-2.0 (lightweight-charts.LICENSE) | 198600 | sha256 338a625ece52c5b85fb026e222dad5d0f365f745060afbfae96bda91636142e9 |
| lightweight-charts-drawing-0.9.0.umd.js | lightweight-charts-drawing (github.com/deepentropy/lightweight-charts-drawing) | 0.9.0, published to npm 2026-11-10 (15 days before vendoring on 2026-11-25) | MIT (lightweight-charts-drawing.LICENSE) | 226723 (file), 767866 (npm tarball) | file sha256 292dd5bfd709d6c1ecb48c32a91962458f1192442a15f3745ae44ec66a55473e; file sha512 (base64) S8w7sD3BozUWOazfHscCkqm8BpLKwxEUKeM8s7nI4jJtHCqjByfXPd24WnDl6tqveHIWWuq9LaRhUFDqluQzwA==; npm tarball sha512 (matches the registry integrity) DaUoZg3wqh6o5ZXRuTQ2RSwRmggr2r6bQw5ztLn6EV0ZCCXwR2sBDq38RFrrMsioihYYmRwqZ8G65HFgIrfsNA== |

The drawing library file is the package's `dist/lightweight-charts-drawing.umd.cjs`, byte for byte (renamed .js so it is served as a script). It is a plain UMD script that defines the global `LightweightChartsDrawing`; it needs no bundler. Checked by string search: no eval, no new Function, no innerHTML, no fetch, no XMLHttpRequest, no dynamic import, no localStorage, no style attribute; its only element creation is canvas. The package has no install scripts (fetched with `npm pack`, nothing installed or run). Source map not vendored.

Lightweight Charts 5.3.0 sets innerHTML in one place, to a constant TradingView attribution SVG (no user or network data). Our own code never uses innerHTML (tested). The drawing library has no innerHTML at all.
