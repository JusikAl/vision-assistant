# Прогулки с зонами по карте (SIST2027, v8), 2026-12-12

```
web\.venv\Scripts\python.exe tool/geo_fetch_zones.py --app-log experiments/field/2026-12-12/geo-<время>Z.jsonl --area experiments/field/2026-12-12/osm_area.json --out experiments/field/2026-12-12/zones/geo-<время>Z.zones.jsonl
python tool/review/geo_modes_replay.py --real-zones --zones-dir experiments/field/2026-12-12/zones --logs <два журнала 2026-12-12> --out experiments/field/2026-12-12/geo_modes_real
python results/review_fixes_v8/field_zones.py --out results/review_fixes_v8/field_zones.json
python results/review_fixes_v8/article_v8_edits.py <v7.docx> <v8.docx>
```

- Зоны только из OpenStreetMap, 2GIS не использовался.
- Видео и разметки событий нет. «Подтвердился в следующем кадре» — косвенный признак, а не проверка на правде.
- Проверка описаний тремя людьми: `experiments/vlm_hallucination/human50/friends_tally.py` → `friends_summary.json`.
- Правки «было → стало» — в `edits.md`.
