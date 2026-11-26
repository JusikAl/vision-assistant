# ТЗ №15 — Refactoring, Refinement & Project Cleanup

Дата: 24 ноября 2026. Репозиторий: `D:\Dart\flutter\camera`.
Работа выполнена на компьютере; Android не подключался, ADB не использовался.

## Результат

- JPEG-кодировщик и LAN-диалог вынесены из экрана камеры. `live_camera_page.dart`: **2218 → 2021 строка**, без замены приложения и поведения интерфейса.
- Исправлены гонки при завершении isolate, отмене HTTP и работе health в фоне. Уменьшены повторные уведомления UI, записи адреса и служебное логирование release.
- Удалены **43 файла**, **696858 байт** (0,66 MiB): 24 устаревших лога и 19 файлов Python-байткода.
- Хеши **66 защищённых файлов** совпадают с состоянием до работ: модели, результаты ТЗ №12–14, прежние release APK и подписи сохранены.
- Flutter: **223/223**; Python: **54/54**; Kotlin/JUnit: **15/15**; `flutter analyze`: **No issues found**.
- Реальный FastAPI/Ollama/VLM-запрос выполнен успешно. Новый release APK собран отдельно от сохранённого релиза ТЗ №14.

## Аудит и исходное состояние Git

До редактирования сохранены `git status --porcelain=v1 -uall`, бинарный patch отслеживаемых изменений, хеши 58 существовавших изменённых/неотслеживаемых файлов и защищённых артефактов. Материалы аудита находятся в игнорируемой `.codex-tmp/tz15/`. Все исходные 58 файлов продолжают существовать. Существовавшие изменения не откатывались и не коммитились автоматически.

Исходный список незакоммиченных изменений:

```text
 M android/app/src/main/kotlin/com/example/camera/MainActivity.kt
 M backend/server.py
 M backend/test_vlm.py
 M backend/vlm_service.py
 M lib/app_config.dart
 M lib/live_camera_page.dart
 M lib/safety_tts_service.dart
 M lib/services/safety_service.dart
 M lib/services/smart_scene_analyzer.dart
 M lib/services/vlm_service.dart
 M lib/services/yolo_postprocessor.dart
 M pubspec.lock
 M pubspec.yaml
 M test/safety_service_test.dart
 M test/safety_tts_service_test.dart
 M test/smart_scene_analyzer_test.dart
 M test/vlm_safety_integration_test.dart
 M test/vlm_service_test.dart
 M tool/verify_beta_apk.py
?? android/app/src/main/kotlin/com/example/camera/LanBridge.kt
?? backend/lan_discovery.py
?? docs/cleanup_manifest.json
?? docs/cleanup_report.txt
?? docs/tz12_person_replay.json
?? docs/tz12_report.txt
?? docs/tz12_validation.json
?? docs/tz13_confirmation_experiment.json
?? docs/tz13_dataset_integrity.json
?? docs/tz13_missed_detections.json
?? docs/tz13_person_evaluation.json
?? docs/tz13_regression.json
?? docs/tz13_report.md
?? docs/tz13_safety_simulation.json
?? docs/tz13_threshold_comparison.csv
?? docs/tz13_validation_lock.json
?? docs/tz14_local_validation.json
?? docs/tz14_report.txt
?? docs/tz14_test_results.json
?? lib/services/lan_connection_service.dart
?? lib/services/safety_diagnostics.dart
?? release/tz14/BUILD_INFO.json
?? release/tz14/SHA256SUMS.txt
?? release/tz14/badging.txt
?? release/tz14/certificate.txt
?? start_server.ps1
?? test/lan_connection_service_test.dart
?? test/person_reliability_test.dart
?? test/safety_pipeline_regression_test.dart
?? test/yolo_person_audit_test.dart
?? tool/apply_reviewed_cleanup.ps1
?? tool/audit_person_dataset.py
?? tool/build_lan.ps1
?? tool/evaluate_person.py
?? tool/person_confirmation_experiment.dart
?? tool/test_person_evaluation.py
?? tool/tz13_report.py
?? tool/tz13_yolo_bridge.dart
?? tool/tz14_local_probe.py
```

Проверены `lib/`, сервисы, backend, Android bridges/JUnit, tests, tool, docs, release и временные каталоги. Legacy CameraPage, STT и Whisper сохранены: они содержат самостоятельные функции и тестируемые альтернативные сценарии. Отсутствие использования на главном экране не считалось достаточным основанием удалить функциональность.

## Найденные ошибки и исправления

| Область | Найдено | Исправлено и проверено |
| --- | --- | --- |
| JPEG encoder | Инициализация могла закончиться после dispose; не обрабатывались аварийный выход worker и зависание handshake/кадра. | FrameEncoder вынесен в сервис. Учитываются error/exit ports, поздний spawn, таймауты, повторный start, закрытие портов, подписок и pending-запроса. По-прежнему один кадр в работе. |
| Передача JPEG | Готовый JPEG возвращался обычным списком байтов между isolate. | Возвращается TransferableTypedData; алгоритм NV21/JPEG, ориентация и размер не изменены. Добавлен тест настоящего worker с декодированием результата. |
| LAN dialog | Контроллер текста освобождался по задержке 300 мс после закрытия диалога. | Диалог владеет контроллером и освобождает его в dispose, без дополнительного таймера; UI и валидация сохранены. |
| UDP discovery | Параллельные вызовы могли создавать несколько сокетов; stream-подписка не управлялась явно. | Одно общее обнаружение, явное завершение подписки и сокета, обработка отмены до окончания bind. Пакеты, nonce, порты и ручной ввод сохранены. |
| Health/UI | Каждый успешный poll повторно записывал тот же адрес и уведомлял экран. | Сохранение только изменившегося проверенного адреса; уведомления только при изменении состояния/адреса/ошибки. 100 повторных проверок дают одну запись и один оставшийся retry timer. |
| Background/reconnect | Health продолжал работать в фоне; ошибки VLM могли обходить backoff немедленными health-запросами. | Poll и discovery приостанавливаются в фоне и при OFFLINE_ONLY; на возврате один probe. Ошибки транспорта используют ограниченный backoff; устаревшие результаты игнорируются. |
| VLM transport | Отмена считалась сетевой ошибкой; записи завершённых запросов оставались в карте отмены. | RequestAbortedException не вызывает reconnect; запись удаляется в finally. Проверены 50 успешных запросов без лишних DELETE. |
| VLM/TTS | Повторный dispose закрывал backend повторно; исключение резервного TTS-ответа могло выйти в UI callback. | Идемпотентное завершение и контролируемая ошибка озвучивания; восстановлением голоса продолжает управлять SafetyTtsService. |
| Backend tasks | Последовательное ожидание inference могло пропустить join disconnect watcher при HTTPException. | Обе задачи отменяются и присоединяются через gather. Stop event предотвращает зависание, если cancellation scope Starlette поглотил отмену. Проверено отсутствие оставшихся asyncio-задач при успехе, ошибке и отмене. |
| Production logs | Подробные Safety/TTS-события, метрики и некоторые старые STT-транскрипты выводились без отдельного разрешения. | Обычная диагностика доступна в debug/profile или с APP_DIAGNOSTICS_ENABLED; Safety имеет SAFETY_DIAGNOSTICS_ENABLED. В release остаются ошибки и фактически озвученные P0/P1. Текст legacy STT требует VOICE_DIAGNOSTICS_ENABLED; VOSK_DIAGNOSTICS_ENABLED сохранён. |
| Scripts | Сборочный скрипт зависел от текущего каталога и по умолчанию перезаписывал исторический tz14 release. | Работа относительно корня скрипта с восстановлением cwd; новый default — release/lan. Проверена сборка из D:\Dart в release/tz15. CheckOnly нельзя совместить с ConfigureFirewall. |
| Cleanup | Старый манифест содержал устаревшие хеши bytecode и кандидаты вне текущего безопасного набора. | Добавлен ManifestPath; применён отдельный проверенный список внутри workspace. До первого удаления проверены все пути, хеши и защищённые файлы. Исторический манифест не перезаписывался. |

Алгоритмы Safety, приоритеты P0/P1/P2/P3, cooldown/track IDs, подтверждение Person и группировка не менялись. В SafetyTtsService изменены только вызовы диагностического логирования. Препроцессинг/постпроцессинг YOLO, confidence threshold, модель и её веса не менялись. Существующие golden/regression-тесты прошли.

## Удалённые файлы

Удаление выполнено через Remove-Item -LiteralPath только для обычных файлов из проверенного списка. Рекурсивное удаление каталогов не использовалось. Все цели находились внутри workspace и были игнорируемыми файлами; удаления отслеживаемого исходного кода нет.

Причины: routine analyzer success — устаревший успешный вывод анализатора; superseded test run — промежуточный успешный прогон, заменённый текущей полной проверкой; duplicate — побайтовый дубликат с сохранением оригинала; regeneratable bytecode — восстановимый байткод при наличии исходного .py.

| Файл | Основание |
| --- | --- |
| `scene_analyze.log` | routine analyzer success |
| `scene_analyze_final.log` | routine analyzer success |
| `vosk_analyze_final.log` | routine analyzer success |
| `whisper_all_analyze.log` | routine analyzer success |
| `whisper_analyze_complete.log` | routine analyzer success |
| `whisper_analyze_final.log` | routine analyzer success |
| `whisper_final_analyze.log` | routine analyzer success |
| `whisper_final_review_analyze.log` | routine analyzer success |
| `whisper_lint.log` | routine analyzer success |
| `whisper_ready_analyze.log` | routine analyzer success |
| `whisper_unit4.log` | superseded test run |
| `whisper_lint_fix.log` | duplicate; retained: `whisper_fix_final.log` |
| `whisper_unit2.log` | duplicate; retained: `whisper_unit.log` |
| `whisper_unit3.log` | duplicate; retained: `whisper_unit.log` |
| `scene_all_tests.log` | superseded test run |
| `vosk_tests_final.log` | superseded test run |
| `whisper_all_tests.log` | superseded test run |
| `whisper_checks_tests.log` | superseded test run |
| `whisper_final_tests.log` | superseded test run |
| `whisper_ready_tests.log` | superseded test run |
| `whisper_tests2.log` | superseded test run |
| `whisper_tests_complete.log` | superseded test run |
| `whisper_tests_final.log` | superseded test run |
| `whisper_tests_final2.log` | superseded test run |
| `backend/__pycache__/analyze_depth_test.cpython-314-pytest-9.2.0.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/depth_benchmark.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/depth_calibration.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/depth_service.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/depth_stabilizer.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/lan_discovery.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/safety_service.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/server.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/test_depth_stabilizer.cpython-314-pytest-9.2.0.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/test_vlm.cpython-314-pytest-9.2.0.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/vlm_router.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `backend/__pycache__/vlm_service.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/evaluate_person.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/oww_reference.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/test_person_evaluation.cpython-314-pytest-9.2.0.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/test_vosk_recognition_fix_summary.cpython-314-pytest-9.2.0.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/test_vosk_recognition_fix_summary.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/tz14_local_probe.cpython-314.pyc` | regeneratable bytecode (.py source exists) |
| `tool/__pycache__/vosk_recognition_fix_summary.cpython-314.pyc` | regeneratable bytecode (.py source exists) |

Текущий перечень отличается от исторического docs/cleanup_manifest.json: неопределённые кандидаты, результаты экспериментов и файлы web не удалялись. Старый docs/cleanup_report.txt сохранён как снимок предыдущего аудита; фактический результат этой задачи описан здесь.

## Сохранённые материалы и временные каталоги

- Сохранены исходники, тесты, датасеты, конфигурации обучения, модели .pt/.tflite/.onnx/.bin, метрики и документы.
- Сохранены docs/tz12*, docs/tz13*, docs/tz14*, результаты оценки Person, полный inference cache, материалы воспроизводимости и release-подписи. Защищённые хеши проверены до и после очистки.
- Активный whisper_trace.log, диагностические записи реального устройства и неизвестные/уникальные данные не удалялись.
- .venv, SDK, .dart_tool, текущий build cache, .pytest_cache и экспериментальные материалы в .codex-tmp сохранены. Полное удаление build/cache-каталогов не выполнялось: они обслуживают рабочее окружение и воспроизводимость. Неизвестные артефакты не считались мусором только по размеру.
- В .gitignore добавлены __pycache__/ и .pytest_cache/; существующие *.log, .codex-tmp/, build и Dart cache уже исключались.
- Новые временные логи, снимки состояния и манифест очистки находятся только в .codex-tmp/tz15/. В docs создан один итоговый файл — этот отчёт. JSON подписи/сборки в release является метаданными APK.

## Изменённые исходники и тесты этой задачи

Ниже изменения текущего этапа относительно зафиксированного начала работ; старые изменения ТЗ №12–14 не приписываются этому рефакторингу.

- `.gitignore`
- `backend/test_vlm.py`
- `backend/vlm_router.py`
- `lib/live_camera_page.dart`
- `lib/safety_tts_service.dart`
- `lib/services/local_yolo_service.dart`
- `lib/services/performance_report.dart`
- `lib/services/vlm_service.dart`
- `lib/services/whisper_service.dart`
- `lib/voice_command_service.dart`
- `lib/wake_word_service.dart`
- `test/vlm_service_test.dart`
- `lib/lan_settings_dialog.dart`
- `lib/services/diagnostic_log.dart`
- `lib/services/frame_encoder.dart`
- `lib/services/lan_connection_service.dart`
- `lib/services/safety_diagnostics.dart`
- `start_server.ps1`
- `test/frame_encoder_test.dart`
- `test/lan_connection_service_test.dart`
- `test/lan_settings_dialog_test.dart`
- `test/safety_diagnostics_test.dart`
- `tool/apply_reviewed_cleanup.ps1`
- `tool/build_lan.ps1`

Дополнительно создан этот отчёт и комплект release/tz15/. Зависимости pubspec и рабочие окружения не менялись, новые зависимости не устанавливались.

## Проверки после очистки

| Проверка | Команда / результат |
| --- | --- |
| Flutter analyzer | flutter analyze — No issues found |
| Flutter suite | flutter test --reporter expanded — 223 passed; на 19 тестов больше исходных 204 |
| Python | .venv/Scripts/python.exe -B -m pytest -p no:cacheprovider backend/test_vlm.py backend/test_depth_stabilizer.py tool/test_person_evaluation.py tool/test_vosk_recognition_fix_summary.py -q — 54 passed: 39 backend и 15 проверок инструментов |
| Kotlin/JUnit | В android: ./gradlew.bat :app:testDebugUnitTest --offline — BUILD SUCCESSFUL; VoskFinals 5, WakeStream 3, WakeTranscriptBoundary 7; 0 failures/errors |
| PowerShell | Parser для start_server.ps1, build_lan.ps1 и apply_reviewed_cleanup.ps1 — без синтаксических ошибок |
| Diff | git diff --check — без ошибок whitespace |
| Protected files | 66/66 SHA-256 совпали; все исходные изменённые/неотслеживаемые файлы существуют |
| Async/resource regressions | Dispose/spawn/exit/crash/timeout encoder, отсутствие очереди кадров, coalesced UDP и отмена bind, 100 health polls, foreground/background, capped backoff, OFFLINE_ONLY, 50 VLM-запросов и join backend tasks |

Дополнительно проверяются P0/P1, истечение снимка за критическим предупреждением, Person safety pipeline, NV21, buffer reuse, NMS, TTS recovery/audio handoff, Vosk/Whisper/wake-word и маршрутизация команд. Для сети и времени используются mock HTTP и fake_async; для TTS — fake engine. Ручные depth-скрипты с загрузкой моделей не выдаются за unit-тесты и не запускались.

Проверки ресурсов подтверждают ограниченное число worker/pending-запросов/таймеров в тестируемых сценариях. Измерение реального RSS и audio focus на физическом Android не выполнялось; логические тесты его не заменяют.

Временные логи: .codex-tmp/tz15/analyze.log, flutter-tests.log, python-tests.log, junit.log, build.log, local-probe.log. Подробности очистки: cleanup-manifest.json и cleanup-applied.log в том же игнорируемом каталоге.

## Реальный backend и новый release

Сервер запущен скриптом из другого рабочего каталога. Ollama использовала установленную qwen3-vl:2b-instruct на loopback; новый backend и облачные API не создавались.

- Проверены localhost и собственный LAN-интерфейс **192.168.10.3:8000**: health 200 / vlm_available=true.
- UDP 8001 вернул корректные service/nonce/port.
- /vlm/describe вернул **200**, русский ответ, время **7301.42 мс**; /vlm/requests/{id} после завершения — 200 / cancelled=false.
- Это проверка на ноутбуке, не Wi-Fi-соединения Android. Firewall и профиль сети не изменялись. Тестовый FastAPI после проверки остановлен.
- Сборка из D:\Dart: powershell -NoProfile -ExecutionPolicy Bypass -File D:\Dart\flutter\camera\tool\build_lan.ps1 -Destination release/tz15 — успешно.
- APK: [release/tz15/ai-navigation-assistant-lan.apk](../release/tz15/ai-navigation-assistant-lan.apk), 117823000 байт; arm64-v8a; версия 0.1.0-beta.1+9.
- SHA-256: `58c2cd0773e8e01ed0ea06991965a8280f081c1979e3cc83cb2126dada676698`.
- apksigner verify прошёл; тот же постоянный beta-сертификат, что у сохранённого релиза ТЗ №14: `35e2a756b7ba99137a2ab21e33e379fec7d57d52094788b70c732e1b6eb60ef8`. Подпись Android Debug не используется.
- Веса YOLO и OpenWakeWord, manifest Vosk и архитектура проверены существующим APK verifier; старые release/tz14 и документы проверки не перезаписаны.
- Флаги LAN-сборки: OFFLINE_ONLY=false, SERVER_DETECTION=false; принудительная OFFLINE_ONLY-сборка и запрет сети сохранены.

## Ограничения и оставшиеся проверки на Android

- Проверить установку/обновление нового release APK без кабеля, разрешения камеры/микрофона и русский офлайн-голос.
- Проверить UDP broadcast и ручной IPv4:port между телефоном и ноутбуком, сохранение адреса после перезапуска, потерю/возврат Wi-Fi и смену IP.
- Проверить камеру/YOLO во время VLM, FPS/задержки и память при продолжительной работе, background/resume, повторное закрытие экрана и audio focus.
- Проверить приоритеты P0/P1, cooldown/Person/grouping и отсутствие необоснованного обрыва голоса в живой сцене.
- Убедиться сетевым захватом, что OFFLINE_ONLY не отправляет пакеты на физическом устройстве.
- HTTP остаётся незашифрованным и предназначен только для доверенной LAN. Ограничения IPv4/Firewall и отсутствие автоматической публичной публикации сохранены. Фактическая точность VLM не гарантируется отдельным успешным запросом.

Ни одна из этих физических проверок не объявляется выполненной. Модели и confidence не подстраивались под результаты тестов.
