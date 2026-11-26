"""Compare the existing session baseline without resetting any user work."""
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent


def main():
    baseline = json.loads((ROOT / "test-artifacts" / "tz19" / "baseline-files.json").read_text(encoding="utf-8"))
    names = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=REPO).decode("utf-8").split("\0")
    current = {}
    for name in set(names):
        if name and (REPO / name).is_file():
            with (REPO / name).open("rb") as source:
                current[name] = hashlib.file_digest(source, "sha256").hexdigest()
    removed = sorted(set(baseline) - set(current))
    changed = sorted(name for name in baseline.keys() & current.keys() if baseline[name] != current[name])
    added = sorted(set(current) - set(baseline))
    outside = [name for name in changed + added + removed if not name.startswith("web/")]
    old_tests = [name for name in changed + removed if name.startswith("web/tests/")]
    migrations = [name for name in changed + added + removed if "/migrations/" in name]
    data = {"baseline_files": len(baseline), "outside_web_changed": outside, "existing_tests_changed": old_tests,
            "migrations_changed": migrations, "removed": removed, "changed": changed, "added": added}
    (ROOT / "docs" / "TZ19_FILE_CHECK.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# ТЗ №19 — файлы относительно начала задачи", "", "Сравнение SHA-256 с локальным снимком 2740 файлов; состояние незакоммиченных изменений предыдущих ТЗ учитывается как исходное.", "",
             "## Изменённые файлы", "", *[f"- `{name}`" for name in changed], "", "## Новые файлы", "", *[f"- `{name}`" for name in added], "",
             "## Удаления и границы", "", f"Удалено: {len(removed)}. Вне web: {len(outside)}. Исходные тесты изменены: {len(old_tests)}. Миграции изменены: {len(migrations)}.", ""]
    (ROOT / "docs" / "TZ19_FILES.md").write_text("\n".join(lines), encoding="utf-8")
    print("Changed:", len(changed), "added:", len(added), "removed:", len(removed), "outside web:", len(outside), "existing tests:", len(old_tests), "migrations:", len(migrations))
    if outside or old_tests or migrations or removed:
        raise SystemExit("Inspect workspace audit differences; no files were reset.")


if __name__ == "__main__":
    main()
