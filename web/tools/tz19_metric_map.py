"""Generate source availability documentation from registry and four existing real exports."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from analytics.registry import METRICS

REPORTS = ["tz11_initial_voice_report.json", "tz11_live_voice_code4.json", "tz11_live_voice_code5.json", "tz11_bare_wake_code8.json"]


def presence(spec, data):
    if spec.aggregation == "weighted_mean":
        value = data.get("metrics", {}).get(spec.source)
        if not value:
            return "нет"
        return "n + sum" if "sum" in value else "n / процентили; без среднего"
    if spec.aggregation == "counter":
        return "да (включая явный 0)" if spec.source in data.get("counters", {}) else "нет"
    if spec.aggregation == "paired_ratio":
        return "пара счётчиков" if {"commands_recognized", "commands_unknown"} <= data.get("counters", {}).keys() else "нет"
    if spec.aggregation == "distribution":
        key = "errors" if spec.key.endswith("_error_types") else "voice_trials" if spec.key == "asr_trial_commands" else "session"
        return "окно есть; не полный журнал" if key in data else "нет"
    return "нет"


def main():
    data = [json.loads((ROOT.parent / "docs" / name).read_text(encoding="utf-8-sig")) for name in REPORTS]
    lines = ["# ТЗ №19 — карта источников метрик", "", "Сформировано `tools/tz19_metric_map.py` из реестра кода и четырёх реальных JSON-экспортов. Источники не копируются и не импортируются в рабочую БД.", "",
             "**Schema 1/2 в таблице — поддержка действующим веб-импортёром, а не гарантия наличия поля в мобильном экспорте.** Реальные четыре файла имеют schema 1 и одну version_name, но разные version_code (2/4/5/8). Реального schema 2 в репозитории нет; его контракт покрыт изолированными тестами.", "",
             "Снимки мобильных метрик содержат n/last/p50/p95 без sum; из них нельзя получить глобальное среднее, p99 или общий p95. Явный 0 счётчика отличается от отсутствующего ключа. Дедупликация одинаковых импортов сохранена; пересечение изменённых schema 1 снимков без идентичности сессии устранить нельзя.", "",
             "## Контракт и агрегирование", "", "| Metric / название | Schema 1 | Schema 2 | Source | Unit | Type / values | Aggregation / ограничения |", "| --- | --- | --- | --- | --- | --- | --- |"]
    for spec in METRICS.values():
        source = ", ".join(spec.definition()["required_source_fields"])
        kind = "finite number ≥0; n: integer 0…10^9; значения ≤10^12; score/confidence 0…1" if spec.aggregation == "weighted_mean" else "integer 0…10^12" if spec.aggregation == "counter" else "0…100; обе исходные величины явные" if spec.aggregation == "paired_ratio" else "enum → неотрицательный count" if spec.aggregation == "distribution" else "Будущий контракт не определён"
        lines.append(f"| `{spec.key}` — {spec.label} | {'да' if 1 in spec.schemas else 'нет'} | {'да' if 2 in spec.schemas else 'нет'} | `{source}` | {spec.unit or '—'} | {kind} | {spec.aggregation}. {spec.limitation} |")
    lines += ["", "## Фактическое присутствие в четырёх реальных экспортах", "", "| Metric | initial (code 2) | live (code 4) | live (code 5) | bare wake (code 8) |", "| --- | --- | --- | --- | --- |"]
    for spec in METRICS.values():
        lines.append("| `" + spec.key + "` | " + " | ".join(presence(spec, item) for item in data) + " |")
    lines += ["", "## Дополнительные нормализованные поля", "", "| Source | Schema 1 | Schema 2 | Смысл |", "| --- | --- | --- | --- |",
              "| session.frames + session.active_detection_ms | нет | да | FPS = 1000 × сумма кадров / сумма активного времени, только парные измерения |",
              "| session.id / tested_at / model_version / device.model | мобильный экспорт не содержит | веб-контракт поддерживает | Независимость сессии / дата теста / известные условия; imported_at не подменяет tested_at |",
              "| app.version_code | да, 2/4/5/8 | да | Различение сборок с одной version_name; проекция JSONB на SQL, без загрузки payload |",
              "| errors[].component / code | да, ограниченное окно | да, разрешённый enum | Ноль в явном массиве не является доказательством отсутствия всех ошибок |",
              "| voice_trials.* | ручные enum/числовые попытки | веб-контракт поддерживает | До 100 ручных попыток в мобильном снимке; recognized_command — распределение сохранённых попыток, не всех команд |", "",
              "Импортёр допускает более крупные ограниченные массивы (errors ≤10 000, trials ≤1 000), но это не снимает ограничения фактического мобильного окна. ms/s/us нормализуются в миллисекунды существующим импортёром.", "",
              "Метки expected_wake/activated и expected_command/recognized_command отдельных ручных попыток не доказывают репрезентативность, полный набор событий или известную экспозицию. Акустическая задержка отсутствует: attempt_to_activation_ms измеряется от ручного старта попытки. Контролируемые размеченные исследования и протоколы точности относятся к ТЗ №20. WER без эталонной транскрипции недоступен; аудио и произвольный распознанный текст не импортируются.", "",
              "Depth, Smart Scene, очередь TTS, исходы/cold-warm VLM и эталонные оценки остаются **недоступными**, а не реализованными численными метриками. Подробные требования: [TZ19_FUTURE_REPORTS.md](TZ19_FUTURE_REPORTS.md).", ""]
    (ROOT / "docs" / "TZ19_METRIC_MAP.md").write_text("\n".join(lines), encoding="utf-8")
    print("Metric definitions:", len(METRICS), "real reports:", len(data))


if __name__ == "__main__":
    main()
