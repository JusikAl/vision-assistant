Pinned, locally served upstream assets (no build tools or runtime CDN):

- Bootstrap 5.3.8: https://github.com/twbs/bootstrap/tree/v5.3.8/dist
- HTMX 2.0.8: https://github.com/bigskysoftware/htmx/tree/v2.0.8/dist
- Chart.js 4.5.1 (MIT): https://github.com/chartjs/Chart.js/releases/tag/v4.5.1
  Local UMD bundle from the pinned npm distribution; runtime does not use a CDN.

Upstream license files and SHA-256 checksums accompany the assets. To download
these exact releases again: `python tools/fetch_vendor.py` from `web/`.
Source map comments refer to optional upstream development maps; maps are not
needed to serve the platform.
