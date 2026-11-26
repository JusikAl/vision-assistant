# Недоступные метрики и требования к ТЗ №21

Это предложения к будущему контракту, **не изменение формата мобильных отчётов**.
Импортёр, allowlist, schema 1/2 и Flutter в ТЗ №19 не изменены.
До согласования и реализации источников показатели отображаются как недоступные.

## Общий контракт

- Стабильный случайный ID сессии/снимка, интервал начала/окончания с часовым поясом,
  номер формата и семантики события, признак кумулятивного/интервального счётчика.
  Нужны правила перекрытия окон и дедупликации изменённых снимков.
- Модель устройства без серийного номера, Android, version_name и version_code,
  отдельные идентификаторы/версии моделей каждого компонента, конфигурация,
  режим работы, тип теста (телеметрия / контролируемый).
- Для метрики: единица, число наблюдений, sum, min/max; документированные границы
  окна, dropped/unavailable counts. P50/P95/P99 имеют область одного окна.
  Для объединяемых процентилей нужен согласованный histogram/sketch либо
  отдельные обезличенные измерения; набор p95 не является таким представлением.
- Для доли ошибок/успеха: явные связанные attempts, success, failure, timeout,
  cancellation, правила взаимоисключения исходов и согласованные интервалы.
  Нельзя смешивать произвольный error_count с числом кадров или команд.
- Монотонные временные отметки / измеренные интервалы для этапов, известные
  условия нагрузки, разрешение входа и конфигурация. Не восстанавливать этапы
  вычитанием независимых средних или несовпадающих окон.
- Явные null/unsupported/unavailable и единицы; ноль означает измеренный ноль.
  Новые поля принимаются только после проверки приватности и строгой валидации.
  Никаких аудиозаписей, кадров камеры, геолокации, serial/advertising ID, свободных
  расшифровок, пользовательских VLM-запросов или ответов в агрегированной телеметрии.

## Компоненты

| Раздел | Требуемые источники | Что нельзя вывести из текущих данных |
| --- | --- | --- |
| Depth | component model/version/config, input resolution, measured/success/error/unavailable counts, inference summary, estimated distance histogram | Ни latency, ни расстояния, ни сравнение конфигураций сейчас не экспортируются |
| Depth accuracy | Пары estimated/ground-truth с единицей, протоколом калибровки, ID контролируемого испытания и качеством эталона | MAE, RMSE, absolute/relative error по предсказаниям без эталона не вычисляются; исследовательский реестр — ТЗ №20 |
| Safety | Confirmed objects, decision/error counts, measured decision/generation latency, warning class/direction counts, версии семантики P0/P1/P2/P3 | ClassCount YOLO не заменяет распределение предупреждений; detections не равны confirmed objects |
| Scene | Processed scenes, single/group/general/crowd alerts, merged detections, direction counts, suppressed repeats, priority changes, stale cancelled messages | Общий счётчик warnings не раскрывает ни один из этих исходов |
| TTS | Spoken/critical spoken counts; queue size/max; queue waiting summary; speech duration; evidence age at speech start; stale cancellations; priority messages | Native-start, confirmation-to-TTS и camera-to-TTS не определяют очередь, число произнесённых сообщений или возраст доказательства |
| TTS / VLM / Safety | Enum причины и источника interruption, priority conflicts, VLM speech waiting/cancellation summaries | Общий tts_interrupted не раскрывает источник/приоритет; алгоритмы SafetyTtsService не изменяются |
| Wake word | model/version/config, listening time, activation timestamps/events, initialization/runtime attempt counts | OWW inference не акустическая задержка; зарегистрированная активация не означает правильное распознавание |
| Wake accuracy | Контролируемые независимые размеченные positive/negative trials, экспозиция, interrupted/invalid flags, определения FAR/FRR/precision/recall | Последние ручные voice_trials без стандартизованного протокола и экспозиции не дают характеристику модели; attempt_to_activation_ms начинается с ручного запуска |
| ASR | Фактический engine/model/version, attempt outcomes, latency boundaries, executed commands, полная enum-гистограмма команд, timeout/error по команде | Метрики с префиксом vosk не подтверждают движок; recognized не равно executed; recognized/(recognized+unknown) — только operational share зарегистрированных результатов |
| ASR accuracy | Отдельный контролируемый протокол с эталоном; хранение/доступ к эталонным данным — в пределах ТЗ №20 | WER недоступен без эталонной транскрипции; accuracy не выводится из operational share |
| VLM | model/version/backend, attempts/outcomes/types of errors, explicit cold/warm flag, load/generation/end-to-end latency summaries | vlm_response_ms без исходов не даёт success/error rate; без флага нельзя отделить холодный старт |
| VLM quality | Отдельные контролируемые ручные оценки: correct/partial/hallucination/omission/direction/distance/unsafe, протокол и количество оценок | Успешный HTTP-запрос и скорость ответа не оценивают содержание; новая LLM-оценка не вводится |

## Порядок дальнейшего внедрения

Сначала утвердить семантику/приватность/единицы и контрольные примеры schema нового
мобильного отчёта. Затем реализовать экспорт в отдельном ТЗ №21, после этого —
версионированный allowlist и тесты веб-импорта. На каждом шаге сохранить обратную
совместимость, атомарность, дедупликацию и разграничение доступа.

ТЗ №20 отвечает за исследования, ground truth, датасеты и протоколы, а не за
выдачу исторических экспериментов за текущую пользовательскую телеметрию.
