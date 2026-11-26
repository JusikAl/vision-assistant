"""Render recorded before/after measurements; does not re-run or alter the baseline."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    folder = ROOT / "docs" / "screenshots" / "tz19"
    before = json.loads((folder / "before" / "checks.json").read_text(encoding="utf-8"))["measurements"]
    after = json.loads((folder / "after" / "checks.json").read_text(encoding="utf-8"))["measurements"]
    lines = ["# ТЗ №19 — измерения производительности", "", "## Методика", "",
             "Windows, локальный PostgreSQL 18, существующий Django test client, DEBUG=True. Один повторяемый изолированный dataset: реальный schema 1 fixture + 24 schema 2 QA-отчёта, одно устройство, две сборки QA-1. Одинаковые права, маршруты и данные до/после; 2 прогрева, 7 измерений, медиана. Время HTML включает Django ORM и рендер, не браузерную сеть или inference. SQL timings имеют разрешение драйвера и не заменяют EXPLAIN/нагрузочный профиль.", "",
             "Baseline сохранён до изменения прежних страниц. Его режим не запускался повторно. Сопоставимый итоговый after получен отдельным запуском того же класса, как и before. Дополнительно сохранён замер внутри полного regression-прогона. Это microbenchmarks с шумом ОС, не гарантии production-производительности и не доказательство причинного ускорения.", "",
             "## Прежние маршруты", "", "| Route | Before ms | After ms | Δ ms | Δ % | SQL before → after | HTML before → after, bytes |", "| --- | ---: | ---: | ---: | ---: | --- | --- |"]
    for name, old in before.items():
        new = after[name]
        delta = new["median_ms"] - old["median_ms"]
        lines.append(f'| {name} | {old["median_ms"]:.2f} | {new["median_ms"]:.2f} | {delta:+.2f} | {delta / old["median_ms"] * 100:+.1f}% | {old["queries"]} → {new["queries"]} | {old["html_bytes"]} → {new["html_bytes"]} |')
    lines += ["", "Overview добавляет два постоянных запроса: выбранные счётчики компонентов и отдельные нормализованные показатели для смешанных схем. На одном выбранном schema второй запрос не нужен. Свойства всех семи разделов не вычисляются: используются уже полученные mean-агрегаты, шесть счётчиков и явные missing-состояния. YOLO/Devices при смешанных схемах добавляют только запрос раздельной сводки. Это ограниченная цена дополнительного содержания и корректной семантики, без N+1.", "",
              "## Новые маршруты", "", "| Route | Median ms | SQL queries | SQL ms | HTML bytes |", "| --- | ---: | ---: | ---: | ---: |"]
    for name, row in after.items():
        if name not in before:
            lines.append(f'| {name} | {row["median_ms"]:.2f} | {row["queries"]} | {row["sql_ms"]:.2f} | {row["html_bytes"]} |')
    full_path = folder / "after" / "checks-full-suite.json"
    if full_path.exists():
        full = json.loads(full_path.read_text(encoding="utf-8"))["measurements"]
        lines += ["", "## Контроль внутри полного прогона", "", "| Route | Standalone after ms | Full suite after ms | SQL queries |", "| --- | ---: | ---: | ---: |"]
        for name in before:
            lines.append(f'| {name} | {after[name]["median_ms"]:.2f} | {full[name]["median_ms"]:.2f} | {full[name]["queries"]} |')
        lines += ["", "Разброс между запусками значителен даже у sessions с неизменным числом запросов; относительные проценты на малых временах не следует выдавать за стабильное ускорение или регрессию. Контрольный полный прогон сохранён отдельно, а не скрыт при замене after: [checks-full-suite.json](screenshots/tz19/after/checks-full-suite.json)."]
    lines += ["", "Это размеры HTML, а не полного сетевого transfer. Bootstrap, HTMX и Chart.js переиспользованы без изменения vendor-кода; новых зависимостей нет. CSS дополнен переключателем разделов при 200% текста. Chart.js по-прежнему загружается лениво только при наличии canvas.", "",
              "## Ограничение работы", "",
              "- SQL aggregate/annotate/GROUP BY по разрешённому QuerySet; в Python не передаются целые JSONB payload.",
              "- Таблица задержек — 20 строк, сравнение — 30 строк на страницу. Полный список нормализованных latency samples не загружается для одной страницы; значений p95 не усредняем.",
              "- Списки сборок ограничены 200; выбор 2–5; число cohort ограничено перед построением сравнения. Графики сравнения — до 6 показателей, до 10 групп на показатель; полные разрешённые результаты остаются в пагинированной таблице/ограниченном экспорте.",
              "- Daily графики ограничены 366 группами; это отображение, не полный экспорт всех дат/метрик. Полные агрегаты выбранного периода остаются в таблицах.",
              "- Экспорт: предварительный LIMIT 1001 ID; максимум 1000 снимков, 5000 строк, 2 МиБ; до 200 device groups. SQL statement timeout 5000 ms действует только в локальной транзакции экспорта; timeout не раскрывает SQL пользователю.",
              "- Нормализованные таблицы используют прежние индексы; новых миграций или индексов без измеренной потребности не вводилось. Отдельный кэш с опасностью смешения прав не добавлялся.",
              "- Тест с 22 снимками проверяет пагинацию и постоянное число запросов, не растущее по строкам таблицы.", "",
              "Источники: [before/checks.json](screenshots/tz19/before/checks.json), [after/checks.json](screenshots/tz19/after/checks.json). Производительность на больших пользовательских объёмах, конкуренция запросов и production SLA требуют отдельного нагрузочного испытания.", ""]
    (ROOT / "docs" / "TZ19_PERFORMANCE.md").write_text("\n".join(lines), encoding="utf-8")
    print("Performance routes:", len(after))


if __name__ == "__main__":
    main()
