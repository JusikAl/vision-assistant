"""Code-only metric definitions. Unsupported sources are requirements, never invented data."""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Metric:
    key: str
    label: str
    section: str
    unit: str
    aggregation: str
    source: str
    schemas: tuple = (1, 2)
    description: str = ""
    limitation: str = "Снимки отчётов могут перекрываться; это не число уникальных событий."
    direction: str = "neutral"

    def definition(self):
        value = asdict(self)
        value["required_source_fields"] = ([f"metrics.{self.source}.n", f"metrics.{self.source}.sum"]
                                            if self.aggregation == "weighted_mean" else
                                            [f"counters.{self.source}"] if self.aggregation == "counter" else
                                            ["counters.commands_recognized", "counters.commands_unknown"] if self.aggregation == "paired_ratio" else [self.source])
        value["supported_report_schemas"] = list(self.schemas)
        return value


METRICS = {}


def add(key, label, section, unit, aggregation, source, **kwargs):
    kwargs["description"] = kwargs.get("description") or label
    METRICS[key] = Metric(key, label, section, unit, aggregation, source, **kwargs)


def latency(key, label, section, description=""):
    add(key, label, section, "мс", "weighted_mean", key, description=description,
        direction="lower", limitation="Среднее требует суммы и n. p50/p95/p99 принадлежат отдельной сессии; окна ограничены.")


for key, label, section, description in [
    ("yolo_inference_ms", "Обработка моделью YOLO", "yolo", "Время inference, без подмены полной длительностью сессии."),
    ("camera_to_yolo_ms", "От кадра до результата YOLO", "yolo", "Отдельная end-to-end задержка до результата детекции."),
    ("preprocessing_ms", "Подготовка изображения", "yolo", ""),
    ("postprocessing_ms", "Обработка результатов", "yolo", ""),
    ("total_processing_ms", "Полная обработка кадра", "yolo", ""),
    ("yolo_to_confirmation_ms", "От детекции до подтверждения", "safety", "Не объединяется с временем формирования предупреждения."),
    ("safety_confirmation_ms", "Подтверждение Safety Engine", "safety", "Отдельный показатель расширенного веб-адаптера."),
    ("tts_native_start_ms", "Начало синтеза речи", "tts", "Не является временем в очереди или длительностью речи."),
    ("confirmation_to_tts_ms", "От подтверждения до речи", "tts", ""),
    ("camera_to_tts_ms", "От кадра до речи", "tts", "End-to-end задержка; не суммируется с вложенными этапами."),
    ("command_to_tts_ms", "От команды до речи", "tts", ""),
    ("oww_inference_ms", "Обработка wake-word моделью", "wake-word", "Это время inference, не акустическая задержка активации."),
    ("vosk_load_ms", "Загрузка распознавания речи", "asr", "Имя метрики Vosk сохранено; фактический движок/версия в отчёте не указаны."),
    ("vosk_audio_ms", "Длительность аудио для ASR", "asr", "Длительность входа, не вычислительная задержка."),
    ("vosk_after_speech_ms", "Результат после окончания речи", "asr", ""),
    ("vosk_compute_ms", "Обработка распознавания речи", "asr", ""),
    ("vlm_response_ms", "Время ответа VLM", "vlm", "Нет признака cold/warm; это не оценка качества описания."),
]:
    latency(key, label, section, description)

add("oww_score_peak", "Оценка wake-word модели", "wake-word", "доля", "weighted_mean", "oww_score_peak",
    limitation="Число 0…1 является score модели, а не доказанной точностью.")
add("microphone_rms", "Уровень сигнала микрофона", "asr", "RMS", "weighted_mean", "microphone_rms",
    limitation="Технический агрегат без аудио/расшифровок; не точность ASR.")
add("confidence", "Уверенность детектора", "yolo", "доля", "weighted_mean", "confidence",
    limitation="Не Precision/Recall/mAP без эталонной разметки.")
add("ram_mb", "Использование памяти", "application", "МБ", "weighted_mean", "ram_mb")

for key, label, section in [
    ("warnings", "Предупреждения", "safety"), ("critical_alerts", "Критические предупреждения", "safety"),
    ("cancelled_warnings", "Отменённые предупреждения", "safety"), ("cooldown_skips", "Подавлено по cooldown", "safety"),
    ("stale_detections", "Устаревшие детекции", "safety"), ("tts_cancelled", "Отменённые сообщения", "tts"),
    ("tts_interrupted", "Прерванные сообщения", "tts"), ("wake_activations", "Активации wake word", "wake-word"),
    ("wake_errors", "Счётчик ошибок wake word", "wake-word"), ("commands_recognized", "Распознанные команды", "asr"),
    ("commands_unknown", "Нераспознанные команды", "asr"), ("voice_errors", "Счётчик голосовых ошибок", "asr"),
    ("no_command", "Результат «нет команды»", "asr"), ("vosk_primary_unknown", "Неизвестный основной результат", "asr"),
    ("vosk_alternatives_conflict", "Конфликт альтернатив ASR", "asr"),
    ("vosk_rejected_describe", "Отклонённая команда описания", "asr"),
    ("vosk_rejected_describe_environment", "Отклонённое описание окружения", "asr"),
]:
    add(key, label, section, "шт.", "counter", key)

add("asr_operational_share", "Доля распознанных результатов", "asr", "%", "paired_ratio",
    "counters.commands_recognized + counters.commands_unknown",
    limitation="Только отчёты с обоими явными счётчиками. Это operational share зарегистрированных результатов, не точность ASR и не доля всех попыток.")

for section in ("tts", "asr", "wake-word"):
    add(section + "_error_types", "Типы ошибок в сохранённом окне", section, "шт.", "distribution", "errors[].component + errors[].code",
        limitation="Только разрешённые коды; окно schema 1 до 30 записей. Не error rate и не счётчик всех ошибок.")
add("asr_trial_commands", "Команды в сохранённых ручных попытках", "asr", "шт.", "distribution", "voice_trials[].recognized_command",
    limitation="До 100 последних ручных попыток; не распределение всех команд ASR.")
add("safety_priorities", "Приоритеты предупреждений", "safety", "шт.", "distribution", "session.priority_counts",
    schemas=(2,), limitation="Фактические P0/P1/P2/P3. Классы YOLO не используются как классы предупреждений.")
add("yolo_classes", "Классы детекций", "yolo", "шт.", "distribution", "session.class_counts", schemas=(2,),
    limitation="Число детекций не равно числу уникальных объектов или предупреждений.")

# Future requirements: deliberately not added to the report import allowlist.
for section, items in {
    "depth": [("depth_model", "Модель и версия Depth", ""), ("depth_measurements", "Измерения глубины", "шт."),
              ("depth_success", "Успешные измерения", "шт."), ("depth_errors", "Ошибки Depth", "шт."),
              ("depth_unavailable", "Недоступные измерения", "шт."), ("depth_inference_ms", "Обработка Depth", "мс"),
              ("depth_distance_m", "Оценённое расстояние", "м"), ("depth_mae_m", "MAE расстояния", "м"),
              ("depth_rmse_m", "RMSE расстояния", "м"), ("depth_relative_error", "Относительная ошибка", "%"),
              ("depth_calibration", "Результаты калибровки", "")],
    "safety": [("confirmed_objects", "Подтверждённые объекты", "шт."), ("safety_errors", "Ошибки Safety Engine", "шт."),
               ("alert_generation_ms", "Формирование предупреждения", "мс"), ("alert_classes", "Классы предупреждений", ""),
               ("alert_directions", "Направления предупреждений", "")],
    "scene": [("scenes_processed", "Обработанные сцены", "шт."), ("single_alerts", "Одиночные предупреждения", "шт."),
              ("group_alerts", "Групповые предупреждения", "шт."), ("scene_descriptions", "Обобщённые описания", "шт."),
              ("crowd_alerts", "Предупреждения о скоплениях людей", "шт."), ("merged_detections", "Объединённые детекции", "шт."),
              ("scene_directions", "Направления в сцене", ""), ("scene_suppressed", "Подавленные повторы", "шт."),
              ("priority_changes", "Изменения приоритета", "шт."), ("stale_messages", "Отменённые устаревшие сообщения", "шт.")],
    "tts": [("spoken_messages", "Озвученные сообщения", "шт."), ("critical_spoken", "Озвученные критические предупреждения", "шт."),
            ("tts_queue_size", "Размер очереди", "шт."), ("tts_queue_wait_ms", "Ожидание в очереди", "мс"),
            ("tts_evidence_age_ms", "Возраст доказательства при речи", "мс"), ("speech_duration_ms", "Длительность речи", "мс"),
            ("vlm_speech_interruptions", "Прерывания VLM-описаний", "шт."), ("critical_interruptions", "Прерывания критическими предупреждениями", "шт."),
            ("tts_stale_cancelled", "Отмена устаревшей речи", "шт.")],
    "wake-word": [("wake_model", "Модель и версия wake word", ""), ("wake_activation_ms", "Акустическая задержка активации", "мс"),
                  ("wake_listening_ms", "Время прослушивания", "мс"), ("wake_far", "False Acceptance Rate", ""), ("wake_frr", "False Rejection Rate", "")],
    "asr": [("asr_model", "Движок и версия ASR", ""), ("asr_attempts", "Все попытки ASR", "шт."),
            ("commands_executed", "Выполненные команды", "шт."), ("all_command_distribution", "Все команды по типам", ""),
            ("asr_error_rate", "Доля ошибок ASR", "%"), ("asr_wer", "Word Error Rate", "%")],
    "vlm": [("vlm_model", "Модель и версия VLM", ""), ("vlm_requests", "Запросы VLM", "шт."),
            ("vlm_success", "Успешные запросы VLM", "шт."), ("vlm_failures", "Ошибки VLM", "шт."),
            ("vlm_timeouts", "Тайм-ауты VLM", "шт."), ("vlm_connection_errors", "Ошибки подключения", "шт."),
            ("vlm_generation_errors", "Ошибки генерации", "шт."), ("vlm_cold_ms", "Cold start", "мс"),
            ("vlm_warm_ms", "Warm start", "мс"), ("vlm_e2e_ms", "VLM end-to-end", "мс"),
            ("vlm_operational_rate", "Operational success rate VLM", "%"), ("vlm_quality", "Ручная оценка качества", "")],
}.items():
    for key, label, unit in items:
        add(key, label, section, unit, "unavailable", key, schemas=(),
            limitation="Не экспортируется действующими schema 1/2. Требуется отдельное обновление отчётов в ТЗ №21; эталонные оценки — ТЗ №20.")


SECTIONS = {
    "depth": ("Depth Analytics", "Оценка глубины и расстояний: производительность отдельно от точности."),
    "safety": ("Safety Analytics", "Подтверждение объектов, предупреждения и доступные этапы обработки."),
    "scene": ("Smart Scene Analyzer", "Обработка сцен и групповых предупреждений без выдуманных событий."),
    "tts": ("TTS Analytics", "Озвучивание: отдельные задержки, отмены и прерывания."),
    "wake-word": ("Wake Word Analytics", "Активации и обработка ключевой фразы; без предположений о точности."),
    "asr": ("ASR Analytics", "Распознавание команд по экспортируемым числовым агрегатам."),
    "vlm": ("VLM Analytics", "Производительность запросов; успешный HTTP-ответ не является оценкой качества."),
}

LIMITATIONS = [
    "Данные — экспортированные снимки. Schema 1 не содержит ID и даты сессии; изменённые снимки могут перекрываться.",
    "Схемы и типы тестов не объединяются. Окна метрик schema 1 ограничены 120 измерениями, ошибок — 30 записями.",
    "Среднее требует sum и n; общие процентили из p50/p95 сессий не вычисляются.",
    "Неизвестное значение, явный ноль, неподдерживаемый источник и недостаточная выборка различаются.",
]


def definitions(section):
    return [metric for metric in METRICS.values() if metric.section == section]
