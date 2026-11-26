# TZ18 performance measurements

Same isolated PostgreSQL fixture, DEBUG=True, 2 warm-up requests, median of 7 requests.
Local development microbenchmarks, not production SLAs.

| Page | Before ms | After ms | Queries before/after | HTML bytes before/after |
| --- | ---: | ---: | --- | --- |
| home | 3.19 | 9.05 | 3 / 5 | 11245 / 22200 |
| community | 14.89 | 13.97 | 4 / 4 | 17054 / 26709 |
| overview | 29.86 | 22.3 | 15 / 13 | 22273 / 33180 |
| devices | 37.12 | 23.7 | 15 / 13 | 24581 / 37445 |
| sessions | 16.18 | 15.07 | 4 / 4 | 14339 / 22944 |
| profile | 17.06 | 9.47 | 10 / 7 | 10979 / 16550 |

| Asset | Before bytes / gzip | After bytes / gzip |
| --- | --- | --- |
| css/app.css | 13052 / 3829 | 28735 / 6713 |
| js/app.js | 2805 / 1001 | 9688 / 3155 |
| js/analytics.js | 2508 / 1152 | 4556 / 1883 |
| js/preferences.js | not measured in baseline | 1570 / 718 |
| vendor/chart.umd.min.js | not measured in baseline | 208522 / 70506 |

Chart.js was loaded on every baseline page; the redesign requests it only on pages with charts.
Public pages avoid that request and approximately 70 KB gzip of Chart.js.
CSS/JS/HTML grew to support navigation, themes and accessibility.
Home adds two SQL queries for real community and release previews.
Some server render timings increased; a blanket latency improvement is not claimed.
The sample is small and host-sensitive; production load testing remains open.

[Before data](screenshots/tz18/before/checks.json) | [After data](screenshots/tz18/after/checks.json)
