# NaviSense — AI-ассистент навигации для незрячих

Android-приложение на Flutter, которое через камеру распознаёт препятствия и
озвучивает предупреждения на русском языке. Работает офлайн (YOLO11n на
устройстве, Vosk, wake-word «Эй, Нави») и, при наличии ноутбука в той же
Wi-Fi-сети, подключается к LAN-серверу для YOLO + оценки глубины и описания
сцены через VLM (Qwen3-VL в Ollama).

## Безопасность пользователя

- **Вибрация** дублирует важные предупреждения: одна длинная — препятствие
  по центру, две короткие — слева, три — справа, частая дробь — опасно близко.
  Работает и при выключенном голосе (переключатель «Вибрация»).
- **«Слепая» камера**: если объектив закрыт, темно или кадр однородный дольше
  1,5 с, приложение говорит «Камера ничего не видит» (иначе пустой кадр выглядел
  бы как свободный путь).
- **Зависание детекции**: нет результатов дольше 4 с — голосовое предупреждение.
- **Нагрев и батарея**: при нагреве и низком заряде частота анализа снижается
  (не останавливается); на экране — оценка оставшегося времени работы.
- **Полевые метрики**: кнопки «Пропущено препятствие» / «Ложная тревога» и
  журнал событий маршрута попадают в отчёт беты (без фото, звука и геопозиции).

## Структура

```
lib/
  main.dart            точка входа
  core/                конфигурация, словарь классов
  pages/               экраны (тонкий UI; логика — services/live_detection_controller.dart)
  widgets/             переиспользуемые виджеты и painter'ы
  services/            детекция, safety, голос, TTS, LAN, VLM
assets/models/         yolo11n_rod.tflite, openwakeword/
android/               нативные мосты (OpenWakeWord, Vosk, NV21)
backend/
  server.py            FastAPI: /health, /detect, /ws/detect, /vlm/*
  tests/               pytest (VLM-маршрут, сглаживание глубины)
  scripts/             ручные пробы и бенчмарки (не тесты)
  experiments/         обучение и сравнение моделей
web/                   сайт NaviSense (Django), см. web/README.md
tool/                  сборка релиза, проверки APK, device-смоуки
docs/                  отчёты по этапам (ТЗ)
release/               материалы бета-релиза
```

## Запуск

**Приложение**

```powershell
flutter pub get
flutter run
```

Офлайн-сборка беты: `tool/build_beta.ps1`; сборка с LAN-сервером: `tool/build_lan.ps1`.

**Поиск мест и пешеходная навигация (2GIS)**

Голосовые команды (после «Эй, Нави» или кнопки микрофона), распознаются офлайн:

| Фраза | Действие |
|---|---|
| «найди ближайший магнум» / «где ближайший магнум» | ближайший Magnum: расстояние по прямой, адрес |
| «найди ближайшую аптеку», «…остановку», «…магазин» (или «где ближайшая …») | то же для аптеки, остановки, магазина |
| «веди» | пешеходный маршрут и голосовые подсказки поворотов по GPS |
| «отмени маршрут» / «закончи маршрут» | остановить ведение |

Поиск — [2GIS Places API](https://docs.2gis.com/en/api/search/places/overview),
маршрут — [2GIS Routing API](https://docs.2gis.com/en/api/navigation/routing/overview).
Нужен ключ 2GIS (бесплатный демо-ключ: 1000 запросов на месяц); без него
приложение отвечает «Поиск мест не настроен». Ключ передаётся при сборке и не
хранится в репозитории:

```powershell
flutter run --dart-define=DGIS_API_KEY=ваш_ключ
```

Значение `transport` для пешеходного маршрута в документации 2GIS явно не
указано: по умолчанию отправляется `walking`, при ошибке маршрута попробуйте
`--dart-define=DGIS_WALK_TRANSPORT=pedestrian`. GPS ошибается на 5–15 м,
поэтому у цели приложение предлагает включить обнаружение камерой, чтобы найти
вход. Маршрут — только подсказка и не заменяет трость.

**Расстояние до объекта и облачное описание сцены**

| Фраза | Действие |
|---|---|
| «сколько до препятствия» / «как далеко» / «какое расстояние» | примерное расстояние до ближайшего объекта впереди |
| «опиши окружение» / «опиши обстановку» | описание снимка через Claude API (если задан ключ) |
| «прочитай» / «прочти» / «что написано» | дословно прочитать вывески и надписи (кнопка «Прочитать текст») |
| «какой автобус» / «номер автобуса» | номер маршрута; кадр обрезается по рамке автобуса от YOLO |

Чтение текста идёт по цепочке: Claude (интернет) → Qwen3-VL (ПК-сервер) →
офлайн-OCR на телефоне. Офлайн-OCR — PaddleOCR PP-OCRv5 (детектор
`PP-OCRv5_mobile_det` + кириллический распознаватель с казахскими буквами,
Apache-2.0), сконвертированный в ONNX и запущенный через уже подключённый
ONNX Runtime (`android/app/src/main/assets/ocr/`, `OcrEngine.kt`). Он читает
текст дословно, без пояснений, где он; описать сцену офлайн не может.

Расстояние считается без модели глубины: по низу рамки YOLO, наклону телефона
(датчик ориентации) и углу обзора камеры, для телефона на высоте
`CAMERA_HEIGHT_M` (по умолчанию 1,3 м). Только по запросу, в автоматические
предупреждения не попадает.

Облачное описание включается ключом `--dart-define=CLAUDE_API_KEY=...`
(модель `claude-opus-5-5`, effort `low`; меняется через `CLOUD_VLM_MODEL` и
`CLOUD_VLM_EFFORT`). Снимок отправляется в Anthropic, нужен интернет; ПК-сервер
не нужен. Qwen3-VL 2B на LAN-сервере остаётся: без ключа описание идёт через
него, а с ключом он подхватывает запрос, если Claude не ответил за 20 с или нет
интернета (только в сборке с `OFFLINE_ONLY=false`, например `tool/build_lan.ps1`).

**LAN-сервер** (Windows, из корня проекта)

```powershell
python -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt
.\start_server.ps1
```

Скрипт находит LAN-адрес, ограничивает доступ доверенными сетями и включает
UDP-обнаружение, после чего телефон находит сервер сам. Модель по умолчанию
лежит в `backend/models/yolo11n_rod.pt` (её нет в git, путь можно переопределить
переменной `YOLO_MODEL`).

Связь шифруется TLS: при первом запуске создаётся самоподписанный сертификат
(`backend/certs/`, не коммитится), его SHA-256 сообщается телефону через
обнаружение, и приложение принимает только этот сертификат. Адрес, введённый
вручную (`https://IP:порт`), закрепляется при первом подключении. `-NoTls`
возвращает старый режим без шифрования.

Основные переменные окружения сервера:

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `YOLO_MODEL` | `models/yolo11n_rod.pt` | веса детектора |
| `YOLO_IMGSZ` / `YOLO_CONF` | `640` / `0.25` | размер входа и порог |
| `DEPTH_ENABLED` | `auto` | Depth Anything V2 для расстояний (`auto` — только при наличии CUDA) |
| `DEPTH_MODEL` | `…Metric-Indoor-Small-hf` | модель глубины (Indoor точнее Outdoor в 0–5 м, см. ниже) |
| `DEPTH_ASYNC` | `true` | глубина не задерживает ответ YOLO (WebSocket) |
| `DEPTH_MAX_AGE_MS` | `400` | глубина старше этого не прикрепляется к новым кадрам |
| `DEPTH_FAST_PROCESSOR` | `true` | быстрый препроцессор (`false` — прежний PIL) |
| `SAFETY_MIN_CONF` | `0.50` | минимальная уверенность для предупреждений |
| `DETECT_MAX_IMAGE_BYTES` | `4194304` | максимальный размер кадра |
| `VLM_ALLOWED_NETWORKS` | `127.0.0.0/8,::1/128` | кому разрешён доступ к серверу |

## Тесты

```powershell
flutter analyze
flutter test
cd backend; ..\.venv\Scripts\python -m pytest
```

В CI (`.github/workflows/ci.yml`) эти же проверки запускаются на каждый push и PR.

**Качество модели.** Перед заменой `assets/models/yolo11n_rod.tflite`:

```powershell
python tool/model_quality_gate.py              # сравнить с tool/quality/baseline.json
python tool/model_quality_gate.py --update-baseline   # принять новую модель как эталон
```

Гейт прогоняет 300 фиксированных изображений тестовой части ROD тем же
пайплайном, что и приложение, и падает, если recall снизился (для людей, машин,
лестниц и столбов — более чем на 3 п.п.). В CI это делает
`.github/workflows/model-quality.yml` при изменении модели (нужны секреты
`KAGGLE_USERNAME` и `KAGGLE_KEY` для загрузки датасета).

**Оценка глубины без телефона** (из `backend/`, модель берётся из локального кэша):

```powershell
..\.venv\Scripts\python scripts\depth_offline_eval.py measured            # MAE/RMSE на кадрах с измеренным расстоянием
..\.venv\Scripts\python scripts\depth_offline_eval.py benchmark --limit 100   # латентность, память, качественные проверки
```

Отчёты пишутся в `backend/experiments/results/`. Расстояния сервера пока
экспериментальные: приложение их не озвучивает (нет `distance_reliable`).

**Датасет глубины и исследование моделей.** `backend/depth_dataset/manifest.csv`
— по строке на объект с измеренным расстоянием (рулетка, Kinect NYUv2, лазер
DIODE); изображения лежат в `depth_dataset/data/` (не в git). Новые замеры
с телефона добавляются так:

```powershell
..\.venv\Scripts\python scripts\depth_dataset.py import-photos photos\*.jpg --distance 2.5 --scene-id street_3 --scene-type outdoor --object-class pole --yolo-class "Electrical Pole" --camera phone_main --lighting daylight
..\.venv\Scripts\python scripts\depth_dataset.py split          # целые сцены -> calibration / validation
..\.venv\Scripts\python scripts\depth_research.py extract       # все модели, один прогон
..\.venv\Scripts\python scripts\depth_research.py analyze       # модели, методы рамки, калибровки, диапазоны
..\.venv\Scripts\python scripts\depth_async_benchmark.py        # синхронная vs асинхронная глубина
```

**Голос, озвучка и YOLO без телефона.** Синтетическая речь — голос Windows
«Irina» (ru-RU), офлайн; это прокси для сравнения настроек, а не точность на
живых голосах.

```powershell
powershell -ExecutionPolicy Bypass -File tool\vosk_bench\synthesize.ps1   # команды, отрицания, «Эй, Нави»
python tool/vosk_bench/vosk_bench.py     # Vosk: та же модель, грамматика, N-best, роутер; шум, потеря аудио, паузы
python tool/vosk_bench/wake_bench.py     # openWakeWord: стоимость шага 80 мс, срабатывания
flutter test test/speech_soak_test.dart  # 10 и 30 мин озвучки в виртуальном времени: до/после
dart compile exe tool/bench/yolo_cpu_bench.dart -o build/yolo_cpu_bench.exe; build\yolo_cpu_bench.exe
```

Для Vosk и openWakeWord нужны `pip install vosk onnxruntime`. Результаты:
`tool/vosk_bench/results/`, `tool/bench/results/`.

## Модели и данные

Веса (`*.pt`), датасеты, прогоны обучения и бенчмарков не хранятся в git
(см. `.gitignore`). Релизные модели публикуйте через Git LFS или GitHub
Releases.
