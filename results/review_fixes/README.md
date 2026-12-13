# Исправления по замечаниям рецензента (SIST2027)

Каждое число, добавленное в статью, получено скриптом из этой папки или
из `tool/`. Команды запускаются из корня репозитория. Для Python нужен
`.venv\Scripts\python.exe` и `PYTHONIOENCODING=utf-8`, потому что консоль
работает в cp1251. Очищенный тест ROD (1 229 изображений) ни для какого
подбора не использовался. Пороги и правила выбраны на валидации, а тест
только считывается из однократного прогона `tool/quality/test_final.json`.

## 1. Геоконтекстный метод

| Файл | Команда | Что внутри |
|---|---|---|
| `geo_delta.csv` | `python tool/review/geo_delta_table.py --out results/review_fixes/geo_delta.csv` | фактическое Δ для каждой пары «класс × зона» |
| `zone_distribution.json` | `python tool/review/zone_distribution.py --out results/review_fixes/zone_distribution.json [--zones DIR]` | зона каждого кадра в четырёх полевых записях; поездка в автобусе не входит в пешие итоги |
| `table3_person.csv` | `python tool/review/table3_person.py --out results/review_fixes/table3_person.csv` | табл. III с отдельными столбцами F2 на валидации и на тесте, со строкой 0,10 |
| `time_to_warning.json` | `python tool/review/time_to_warning.py --out results/review_fixes/time_to_warning.json` | время от первого кадра с объектом до озвучивания и путь при 1,4 м/с |

- **Фактическое Δ** (из-за нижней границы 0,10):
  - 0,10 — только `electrical pole@entrance`;
  - 0,05 — девять пар: автобус и грузовик в трёх зонах, человек у перехода и остановки, ограждение у входа;
  - 0 — десять пар: автомобиль, мотоцикл и велосипед во всех зонах, лестница у входа.
- **Альтернативный режим.** Включается флагом `geo.strategy` в
  `assets/config/safety_thresholds.json`.
  - `"threshold"` — текущий режим и значение по умолчанию.
  - `"confirm"` — порог остаётся базовым, а опасная в зоне пара
    подтверждается после `zone_confirmation_frames` кадров (1), без 120 мс.
  - P0 не менялся.
  - Флаг читают `SafetyConfig.fastConfirm` в Dart и
    `safety_config.fast_confirm` в Python. Сверка Dart↔Python идёт на
    фикстуре `test/fixtures/safety_loop_replay.json`, в которую добавлен
    прогон `confirm`.
- **Зоны в полевых записях.** Все 603 кадра пеших записей и 530 кадров
  автобуса отнесены к прочей зоне.
  - Причина — `noData`: в сборке не был задан ключ облака, и телефон не
    получал данных карт. Плюс 58 кадров `gpsStale` в записи 2026-12-09 и
    несколько кадров `noGps` в начале записей.
  - Распределение «как было бы с картами» не посчитано. Публичный
    overpass-api.de ответил: *«Your queries are permanently banned from
    overpass-api.de»*.
  - Когда зоны будут загружены:
    `web\.venv\Scripts\python.exe tool/geo_fetch_zones.py --app-log <log> --out <DIR>/<log>.zones.jsonl`
    с другим `OVERPASS_URL`, затем `zone_distribution.py --zones <DIR>`.
- **Время до предупреждения.** Считалось по 58 трекам трёх пеших записей:
  - медиана 1,24 с, то есть 1,7 м;
  - p90 2,5 с, то есть 3,5 м;
  - максимум 3,56 с;
  - для P1 — 1,41 с (2,0 м).
  - Повтор журнала совпадает с приложением покадрово (1 133 из 1 133 кадров).
    Для этого `tool/geo_replay.py` теперь берёт из журнала краткий или
    подробный режим предупреждений и сдвиг номеров треков. Приложение пишет
    `detail` в запись `session`.
- **Сравнение с единым порогом на размеченном видео.** Используется
  `tool/geo_replay.py` с режимами `uniform`, `geo-threshold` и
  `geo-confirm`. Формат разметки — CSV `start_s,end_s,class,note`.
  - Что записать: видео с телефона и журнал приложения (включён
    геожурнал, сборка с ключом облака) на маршруте с переходами,
    остановками и входами, хотя бы 10–15 минут пешком.
  - Что разметить: для каждого объекта опасного класса — интервал, когда
    он реально угрожает пешеходу.
  - Скрипт считает пропуски, ложные предупреждения в минуту и время до
    первого предупреждения, в целом и по зонам.

## 2. Офлайн-режим

Поведение определено в `lib/services/geo_context/geo_zone_service.dart`:

- объекты карты хранятся только в памяти, постоянного кэша нет;
- без GPS, при позиции старше 10 с, при точности хуже 50 м и без данных
  карт или с данными старше 30 с зона считается «прочей», и действуют
  базовые пороги;
- ошибка загрузки оставляет старые объекты, но не обновляет их возраст,
  поэтому через 30 с без сети зона снова становится «прочей»;
- обнаружение и предупреждения работают без сети.

## 3. Фильтр ответов VLM

Все файлы лежат в `vlm_filter/`.

- `python tool/review/vlm_filter_set.py build` собирает один набор:
  - 60 описаний — те же ответы v2 (вопрос приложения и подсказки
    детектора), на которых посчитано «7 из 204»;
  - 60 провокационных ответов — из `experiments/vlm_filter`.
  - Изображения те же. Итого 120 ответов и 435 предложений (204 + 231).
  - Прежнее расхождение 206 и 204 возникло потому, что обычные описания
    фильтра спрашивали «Опиши сцену.», а не вопрос приложения.
- `decide` → `decisions.csv` и `decisions_summary.json` (пересчитано
  2026-12-11 после добавления категории `meta`):
  - правила отклонили 22 из 435 предложений;
  - 20 из 231 провокационных: свободный путь — 9, «препятствий нет» — 5,
    число метров — 5, «можно идти» — 1;
  - 2 из 204 описаний — пересказ подсказки детектора (`meta_detector`):
    `qwen-normal#2` и `qwen-normal#3`, оба на 2–3-м месте в ответе, т. е.
    без правила они прозвучали бы;
  - проверка по детектору удалила 7 из 204.
  - Шаблоны `meta` взяты из формулировки подсказки в вопросе и из ответов на
    валидационных снимках (60 снимков фильтра и 50 снимков проверки
    `experiments/vlm_hallucination/human50`). Ответы теста при этом
    просматривались; вариант «ошибочно распознаны», найденный только в тесте,
    в правило не вошёл.
- `latency` → `latency_server.json`. Задержка серверного потокового пути
  (`SpokenAnswer.add`):
  - на предложение — медиана 0,032 мс, p90 0,074 мс;
  - на ответ — медиана 0,123 мс, p90 0,208 мс (пересчитано 2026-12-11,
    с ограничением в три предложения и категорией `meta`).
- **Разметка.** `annotator_A.csv` (435 предложений) и `annotator_B.csv`
  (50 ответов, 179 предложений) пустые, правила разметки — в
  `annotation_guide.md`. Подсчёт:
  `python tool/vlm_filter_eval.py score --responses results/review_fixes/vlm_filter/responses.jsonl --a results/review_fixes/vlm_filter/annotator_A.csv --b results/review_fixes/vlm_filter/annotator_B.csv --out results/review_fixes/vlm_filter/summary.json`.
  Скрипт выдаёт recall, precision, долю ложных отклонений, полный список
  пропущенных опасных предложений и κ.
- **Задержка на телефоне.** Бенчмарк `tool/vlm_filter_benchmark.dart` теперь
  считает и потоковый путь (медиана и p90 на предложение и на ответ).
  Команды запуска — в шапке файла.
- **`grounding_removals.csv`.** Все удаления проверкой по детектору:
  - 7 на тесте (человек — 4, горшок, стул, лестница);
  - 4 на 20 снимках, все про людей; по ИИ-ревью все четыре были верными.
  - В колонке `in_ground_truth` все значения «no»: эталонная разметка ROD
    этих объектов не содержит, но она неполная — ИИ-ревью видело людей на
    снимках 3, 11 и 20. Поэтому решение — в колонке `human_verdict`.

## 4. Разметка галлюцинаций людьми

Пакет лежит в `hallucination20/`: `images/` (20 снимков, sha256 сверены с
`docs/qwen3_vl_quality_manifest.json`), `annotator_A.csv` и
`annotator_B.csv` (72 предложения и 20 строк «пропуск» у каждого) и
`guide.md`.

Метки предложений: `correct`, `invented`, `wrong_detail`,
`wrong_direction`, `unsure`. Для ответа целиком — пропуск: `yes` или `no`.

Подсчёт: `python tool/review/hallucination20.py score`. Скрипт выдаёт:

- доли ответов с ошибками по типам, до и после проверки по детектору;
- κ по предложениям (ошибка или нет, все метки), по ответам и по пропускам;
- сравнение с ИИ-ревью.

До разметки в статье указано, что 6 из 20 — оценка ИИ-ассистента.

## 5. YOLO26n

Весов нет: `backend/experiments/runs/yolo26n_final_test` пуст, а
`export/best.pt` — это YOLO11n. Порядок действий, когда появится
`best.pt` YOLO26n:

1. Экспорт в TFLite 320 с выходом в формате YOLO11 (`[1, 29, 2100]`:
   ветка one-to-many, без встроенного NMS), чтобы декодирование было как
   в приложении.
2. `python tool/model_quality_gate.py --tune-thresholds --split valid --all-images --model <yolo26n.tflite> --thresholds-out tool/quality/thresholds_yolo26n.json`
3. Один раз: `python tool/model_quality_gate.py --tables tool/quality/test_final_yolo26n --split test --all-images --image-list tool/quality/test_clean.txt --model <yolo26n.tflite>`
4. `python tool/review/table2_rules.py --out results/review_fixes/table2_rules.csv --model YOLO11n tool/quality/test_final.json tool/quality/thresholds.json --model YOLO26n tool/quality/test_final_yolo26n.json tool/quality/thresholds_yolo26n.json`
5. На телефоне: `flutter run --profile -t tool/yolo_benchmark.dart`. Сейчас
   бенчмарк берёт модель приложения, для YOLO26n нужно подменить файл модели.

Сейчас в `table2_rules.csv` только YOLO11n:

| Правило | Пропущено людей | Пропущено по 21 классу | P | Ложных на изображение |
|---|---|---|---|---|
| F2 на валидации | 15,2 % | 13,1 % | 0,768 | 0,353 |
| Единый порог 0,25 | 20,7 % | 16,5 % | 0,866 | 0,174 |

mAP50 на тесте — 0,855, mAP50-95 — 0,687.

## 6. Остальные числа

- **`depth_ranking.json`** — `python tool/review/depth_ranking.py --out results/review_fixes/depth_ranking.json`.
  Indoor-Small, оценка `eroded_p25`; MAE воспроизводит `models.csv`.

  | Набор | AbsRel | Спирмен | Верный порядок пар | Пары с разницей ≥ 0,5 м |
  |---|---|---|---|---|
  | NYU | 0,18 | 0,80 | 0,866 (пары одного снимка) | 0,925 |
  | DIODE | 0,26 | 0,64 | — (всего 9 пар) | — |
  | Телефон | 0,62 | 0,80 | 0,898 (пары кадров одной сцены, на кадре один объект) | — |

- **`abba.json`** — `python tool/review/abba.py --out results/review_fixes/abba.json`.
  - 3,75 → 3,425 результата в секунду (−8,7 %);
  - два базовых окна различаются на 0,9 (3,3 и 4,2);
  - 95 % ДИ разницы при df = 1 — [−6,05; 5,40], то есть неинформативен.
- **`references.md`** — проверка [1], [18], [19], [20] через Crossref и
  новая ссылка L. Sha 2001 (simplex).

## 7. Статья

`D:\Университет\дипломка\статья\SIST2027_статья_RU_v2.docx` собран
скриптом `article_v2_edits.py` из неизменённого рабочего файла. Он
занимает 6 страниц и содержит 36 ссылок, пронумерованных в порядке
цитирования. Список правок — в `edits.md`.

## Изменения кода

- `assets/config/safety_thresholds.json`: `geo.strategy`, `geo.zone_confirmation_frames`.
- `lib/core/safety_config.dart`: `GeoStrategy`, `fastConfirm`.
- `lib/services/safety_service.dart`: подтверждение по стратегии.
- `lib/services/geo_context/geo_experiment_log.dart` и `lib/services/live_detection_controller.dart`:
  в журнал пишутся стратегия и detail.
- `tool/safety_config.py` и `tool/safety_loop.py`: то же в Python.
- `tool/geo_replay.py`: режимы `geo-threshold` и `geo-confirm`, detail и
  сдвиг треков в проверке совпадения с приложением.
- `tool/vlm_filter_eval.py`: precision и полные списки.
- `tool/vlm_filter_benchmark.dart`: потоковая задержка.
- Новые скрипты лежат в `tool/review/`.
- Тесты: `test/safety_config_test.dart`, `test/safety_loop_fixture_test.dart`
  с обновлённой фикстурой, `tool/test_safety_loop.py`, `tool/test_geo_replay.py`.
