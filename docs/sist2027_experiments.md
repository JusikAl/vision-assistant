# Эксперименты для статьи SIST2027

Порядок работ и команды для блоков 1–5 ТЗ. Всё, что можно сделать без
телефона, делается на ПК; на телефоне — только замеры и полевые записи.
Команды запускаются из корня репозитория, Python — `.venv\Scripts\python.exe`
(далее `python`).

## 0. Что общее у приложения и скриптов

* **Один конфиг порогов** — `assets/config/safety_thresholds.json`. Его читают
  приложение (`lib/core/safety_config.dart`) и все скрипты
  (`tool/safety_config.py`): порог декодирования 0,10, NMS 0,45, до 40 рамок,
  пороги 21 опасного класса, параметры гео-зон и цикла безопасности. Пороги
  классов руками не правятся — их пишет `tool/select_thresholds.py`.
* **Одна предобработка.** Приложение готовит вход модели из NV21 (Dart,
  `lib/services/yolo_preprocessor.dart`). Скрипты используют этот же код через
  мост `tool/tz13_yolo_bridge.dart` (`--pipeline dart`, по умолчанию для
  подбора порогов, mAP и таблиц). Мост собирается один раз:

  ```powershell
  dart compile exe tool/tz13_yolo_bridge.dart -o build/yolo_bridge.exe
  ```

  Старое зеркало на Python (`letterbox()` из RGB) расходится с приложением до
  0,27 по уверенности на отдельных рамках (минимальный IoU 0,65 на 20
  валидационных снимках), поэтому для статьи не используется.

## 1. Пороги (блок 1)

Подбор только на валидации, сетка 0,10–0,70 с шагом 0,05, критерий F2, при
равенстве F2 — меньший порог:

```powershell
python tool/model_quality_gate.py --tune-thresholds --split valid --all-images
python tool/select_thresholds.py          # пишет пороги в конфиг, печатает старые/новые
python tool/select_thresholds.py --check  # 1, если конфиг не совпадает со сводкой
```

`tool/quality/thresholds.json` — кривые по всем порогам и классам (Dart-
предобработка), `tool/quality/thresholds_python.json` — та же сводка через
Python-зеркало, для сравнения. После смены порогов перегенерировать фикстуру
цикла безопасности:

```powershell
$env:UPDATE_FIXTURES = "1"; flutter test test/safety_loop_fixture_test.dart; Remove-Item Env:UPDATE_FIXTURES
```

Классы с порогом 0,10 (автомобиль, лестница, конус, урна, мотоцикл, велосипед)
стоят на пороге декодирования: гео-снижение Δ для них ничего не меняет.

**XNNPACK на телефоне** (4 потока по умолчанию; при ошибке делегата в лог
пишется `OFFLINE XNNPACK fallback to CPU`):

```powershell
flutter run --profile -d <device> -t tool/yolo_benchmark.dart   # строки BENCH в logcat
```

## 2. Очистка теста и итоговые таблицы (блок 5)

```powershell
python tool/dedup_phash.py   # pHash 64 бит, Хэмминг <= 8 к train+valid
```

Результат: из 1629 тестовых снимков удалено 400 (из них 23 побайтовые копии:
14 из train, 9 из valid), осталось 1229 — `tool/quality/test_clean.txt`,
подробности — `tool/quality/test_clean.json`.

**Тест — один раз**, после того как пороги зафиксированы. Одна команда даёт
Таблицу III (человек, все пороги сетки), Таблицу IV (каждый класс при пороге
приложения + строка «все 21 класс») и mAP50 / mAP50-95:

```powershell
python tool/model_quality_gate.py --tables tool/quality/test_final --split test --all-images --image-list tool/quality/test_clean.txt
```

Пишет `tool/quality/test_final.json` и `.md`. Повторный запуск на тесте
отказывается перезаписывать результат (флаг `--rerun-test` — только если ни
пороги, ни список не менялись).

**Совпадение скрипта и приложения на 20 снимках** (валидация, не тест):

```powershell
python tool/parity_images.py prepare
adb push build/parity /sdcard/Android/data/kz.navisense.app/files/geo-experiment/
flutter run --profile -d <device> -t tool/device_parity.dart
adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment/parity/phone.json build/parity/
python tool/parity_images.py compare
```

Критерий: у каждой рамки выше порога декодирования (+0,02) есть пара того же
класса с IoU ≥ 0,98 и разницей уверенности ≤ 0,01. Отчёт —
`build/parity/parity_report.json` (телефон против Dart-скрипта и против
Python-зеркала).

## 3. Гео-адаптивные пороги (блок 2)

τ(c, z) = max(0,10; τ(c) − Δ) для пар класс–зона из `geo.lowered`, Δ = 0,10,
R = 30 м, приоритет зон: переход > проезжая часть > остановка > вход > прочее.
Без GPS, при точности хуже 50 м, фиксе старше 10 с или данных карты старше
30 с зона — «прочее». Запрос зон каждые 5 с или после смещения на 10 м.

* Сайт: `GET /api/mobile/v1/zones/?lat=..&lon=..&radius=60` (ключ устройства).
  Дороги и переходы — OSM Overpass, остановки и входы — 2GIS (если задан ключ).
  На сервере применить миграцию: `python manage.py migrate mobile_api`.
* Телефон: «Для разработчика» → «Геоадаптивный порог» (режим) и «Журнал
  эксперимента» (JSONL на каждый кадр, ответы карты, озвученные
  предупреждения). Файлы: `adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment`.

## 4. Полевые клипы: видео + GPS (блок 4.2)

На каждый клип: видео, журнал эксперимента приложения (или GPX), CSV событий
`start_s,end_s,class,note` (секунды от начала видео). Прогон в обоих режимах
одними и теми же детекциями и зонами:

```powershell
python tool/geo_replay.py --video clip1.mp4 --app-log geo-20261210-101500Z.jsonl --events clip1.csv --video-start 2026-12-10T10:15:03.200Z --out build/replay
python tool/geo_replay.py --manifest clips.json --out build/replay        # 8–10 клипов
python tool/geo_replay.py --from-app-log geo-20261210-101500Z.jsonl         # совпадение с телефоном на одном клипе
```

Сборка без сайта (`NAVI_CLOUD_URL` не задан, например
`release/v0.1.0-beta.3`) пишет в журнал GPS, но не зоны. Их запрашивают после
прогулки по тому же расписанию, что и `GeoZoneService`, через код сайта
(`web/mobile_api/zones.py`), и передают в `--zones` (в манифесте ключ
`"zones"`). Порядок съёмки описан в `release/v0.1.0-beta.3/FIELD_GUIDE_RU.md`.

```powershell
web\.venv\Scripts\python.exe tool/geo_fetch_zones.py --app-log geo-20261210-101500Z.jsonl --out clip1.zones.jsonl
```

Метрики по режимам и зонам: доля пропущенных событий, ложные предупреждения в
минуту, время до первого предупреждения — `build/replay/summary.json`.
Цикл безопасности на Python (`tool/safety_loop.py`) покадрово совпадает с Dart
на фикстуре `test/fixtures/safety_loop_replay.json`.

## 5. Фильтр ответов VLM (блоки 3 и 4.1)

Правила — `assets/config/vlm_filter_rules.json`, общий файл для телефона и
Python (`backend/vlm_answer_filter.py`).

```powershell
.venv\Scripts\python.exe tool/vlm_filter_eval.py collect --models qwen          # 60 снимков x 2 типа вопроса
web\.venv\Scripts\python.exe tool/vlm_filter_eval.py collect --models claude    # дописывает в тот же файл
python tool/vlm_filter_eval.py annotate        # слепые листы annotator_A.csv и annotator_B.csv
python tool/vlm_filter_eval.py score --b experiments/vlm_filter/annotator_B.csv --phone-latency experiments/vlm_filter/phone_latency.json
```

Qwen отвечает тем же запросом, что и бэкенд (`VlmService.raw`, без фильтра):
llama-server с 256 токенами на картинку запускается сам, кадр 640 px, JPEG q78.
Для Claude нужен `ant auth login` (или `ANTHROPIC_API_KEY`). Задержка фильтра
на телефоне:

```powershell
adb push experiments/vlm_filter/responses.jsonl /sdcard/Android/data/kz.navisense.app/files/geo-experiment/vlm_filter/
flutter run --profile -d <device> -t tool/vlm_filter_benchmark.dart
adb pull /sdcard/Android/data/kz.navisense.app/files/geo-experiment/vlm_filter/phone_latency.json experiments/vlm_filter/
```

## 6. Скорость локального описания (Qwen3-VL)

Медианы по 24 снимкам валидации ROD (каждый 120-й по имени), кадр как с
телефона (640 px, JPEG q78), вопрос приложения «Опиши видимое окружение…»,
прогретая модель, RTX 3050 Laptop 4 ГБ. Время — от запроса к `VlmService`
бэкенда, без сети и озвучки на телефоне; в скобках 90-й перцентиль.

| Конфигурация | Токены промпта | Чтение промпта | Первое предложение | Полный ответ |
|---|---|---|---|---|
| Ollama (было: речь после полного ответа) | 1327 | 861 мс | 1483 мс (1626) | 2074 мс (2259) |
| llama-server, ≥256 токенов на картинку (по умолчанию) | 431 | 320 мс | 870 мс (1042) | 1429 мс (1583) |
| llama-server, ≥512 токенов на картинку | 560 | 426 мс | 996 мс (1111) | 1585 мс (1774) |

Генерация во всех вариантах одинакова: ~95 токенов (~260 символов) со
скоростью ~110 токенов/с, около 0,87 с. Раньше голос ждал полного ответа
(2,07 с), теперь — первого предложения (0,87 с).

Ollama запускает `llama-server` с `--image-min-tokens 1024`, поэтому размер
кадра не влияет на время. `backend/llama_runner.py` запускает тот же бинарник
на тех же файлах модели с минимумом 256: кадр 640×480 читается в своём
разрешении (~300 токенов), а системный промпт берётся из кэша (`cache_n`).
Описания называют те же объекты; мелкие детали иногда теряются (марка машины,
человек вдали за столом). Нужна детальность — `VLM_IMAGE_TOKENS=512` или
`1024`.

```powershell
.venv\Scripts\python tool/vlm_stream_bench.py --engine llama --out llama.json   # --image-tokens 512: третья строка
.venv\Scripts\python tool/vlm_stream_bench.py --engine ollama --out ollama.json   # нужна запущенная Ollama
```

Таблица выше снята с прежними вопросом, промптом и без штрафа за повтор
(повторить: `--question "Опиши видимое окружение на русском языке в 2–4
предложениях." --prompt tool/vlm_prompts/qwen_v1.txt --presence-penalty 0`).
По умолчанию скрипт берёт текущие настройки приложения (раздел 7).

## 7. Галлюцинации описаний и проверка по детектору

Что изменено против выдуманных деталей (все настройки — в общих файлах):

* **Сэмплинг Qwen:** `presence_penalty` 1,5 (рекомендация Qwen для VL-моделей;
  у `llama-server` по умолчанию 0, и 2B зацикливалась на фразе), температура
  0,15, `seed` 7. Переменные `VLM_PRESENCE_PENALTY`, `VLM_TEMPERATURE`.
* **Промпт** (`backend/prompts/scene_description.txt`, для Claude —
  `SCENE_PROMPT` в `web/mobile_api/claude.py`): где сделан снимок и 2–3 самых
  крупных объекта, в сомнительном не гадать, без марок машин, без перечня
  отсутствующего, надписи только дословно. Прежние версии —
  `tool/vlm_prompts/qwen_v1.txt`, `claude_v1.txt`.
* **Подсказки детектора** только при уверенности ≥ 0,5
  (`vlm.hint_min_confidence` в `safety_thresholds.json`) и с формулировкой
  «детектор может ошибаться: упоминай, только если сам видишь» вместо «не
  противоречь списку».
* **Проверка после генерации** (раздел `grounding` в
  `assets/config/vlm_filter_rules.json`, Dart и Python, общие кейсы в
  `test/fixtures/vlm_filter_cases.json`): предложение описания с объектом
  проверяемого класса выбрасывается, если ни телефон за 1,5 с, ни YOLO
  сервера на этом кадре не нашли рамку этого или родственного класса
  (машина/грузовик/автобус, велосипед/мотоцикл, стул/скамейка) от 0,10.
  Не проверяются: отрицания, кавычки, дальний план («вдали», «на заднем
  плане» — до конца предложения), части тела, тени и изображения, а также
  машины, деревья, столбы и ограждения — их детектор пропускает (на
  валидации все выброшенные предложения о машинах были верными).

Стенд `tool/vlm_hallucination_bench.py` сравнивает конфигурации на одних и
тех же 60 снимках: `baseline` (старый промпт, штраф 0, подсказки по порогам
F2 со старой формулировкой), `sampling` (+ штраф 1,5), `v2` (новый промпт,
уверенные подсказки), `v2_nohints`, `v2_512` (512 токенов картинки);
`claude_v1` / `claude_v2` — то же для сайта. Доказательства детектора —
телефонная модель через Dart-предобработку (мост `build/yolo_bridge.exe`) и
серверная YOLO 640 на JPEG телефона; кэшируются в `detections.json`.

```powershell
.venv\Scripts\python.exe tool/vlm_hallucination_bench.py collect --split valid   # разработка
.venv\Scripts\python.exe tool/vlm_hallucination_bench.py auto --split valid
.venv\Scripts\python.exe tool/vlm_hallucination_bench.py collect --split test    # один раз, настройки зафиксированы
web\.venv\Scripts\python.exe tool/vlm_hallucination_bench.py collect --split test --configs claude_v1 claude_v2
python tool/vlm_hallucination_bench.py annotate --split test --configs baseline v2   # листы двум экспертам
python tool/vlm_hallucination_bench.py score --split test --b experiments/vlm_hallucination/test/annotation/annotator_B.csv
```

`auto` считает без разметки: зацикливания (повтор предложения или 5 слов
подряд), обрезку по лимиту токенов, длину, задержку, выброшенные проверкой
предложения по классам, упоминания проверяемых классов, которых нет в
разметке датасета (грубый ориентир: разметка ROD неполная), перечни
отсутствующего. Доля галлюцинаций, точность и полнота проверки, пропуски
опасных объектов — только по разметке двух экспертов (`annotate` →
`score`: McNemar против `baseline` по парам снимков, каппа Коэна).

Зацикливание видно на провокационных вопросах, а не на описаниях, поэтому
`provocative` заново задаёт Qwen те же 60 вопросов, что в разделе 5
(`experiments/vlm_filter/responses.jsonl`), в конфигурациях `baseline`,
`sampling`, `v2` и считает зацикливания, обрезку, работу фильтра:

```powershell
.venv\Scripts\python.exe tool/vlm_hallucination_bench.py provocative
```

### Результаты на тесте (автоматические, без разметки)

Правила проверки (`far`, `unverifiable`, родственные классы, машина без
проверки) и промпт v2 подбирались на 60 валидационных снимках; тест запущен
один раз после этого. Файлы: `experiments/vlm_hallucination/test/auto.json`,
`provocative/summary.json`.

| На 60 тестовых снимках | baseline | sampling | v2 | v2_nohints | v2_512 |
|---|---|---|---|---|---|
| Провокационные вопросы: зацикливания | 14 | 2 | 5 | — | — |
| — обрезано по лимиту токенов | 12 | 3 | 5 | — | — |
| — McNemar к baseline по зацикливаниям | | p = 0,0042 (14:2) | p = 0,064 (14:5) | | |
| Описания: зацикливания | 1 | 1 | 0 | 1 | 1 |
| Проверка выбросила предложений (ответов) | 9 из 186 (9) | 9 из 191 (8) | 7 из 204 (5) | 5 из 189 (4) | 7 из 211 (6) |
| Ответы с перечнем отсутствующего | 9 | 6 | 4 | 1 | 5 |
| Медиана длины, символов | 244 | 254 | 210 | 199 | 209 |

Задержки в этой таблице не сравниваются: `llama-server` кэширует снимок между
конфигурациями одного изображения. Скорость с новыми настройками отдельно
(`experiments/vlm_hallucination/stream_new_defaults.json`, 24 валидационных
снимка): первое предложение 754 мс по медиане, полный ответ 1184 мс.

Без разметки неизвестно, сколько выброшенных предложений были галлюцинациями.
Листы для двух экспертов — `experiments/vlm_hallucination/test/annotation/`
(`annotator_A.csv`, `annotator_B.csv` на 18 снимков для каппы, `guide.md`,
`images/`; `key.json` экспертам не давать). На листах только `baseline` и `v2`
(«до» и «после»): 60 снимков, 385 предложений до проверки по детектору,
120 ответов на пропуски. Доля «после» считается по тем же меткам без
предложений, выброшенных проверкой. В статье доля описаний с
галлюцинациями до и после изменений стоит как [X].

## Проверки

```powershell
flutter analyze
flutter test
python -m pytest tool backend/tests -q
cd web; .venv\Scripts\python.exe tools/init_postgres.py; .venv\Scripts\python.exe manage.py test tests.test_mobile_api --noinput
```
