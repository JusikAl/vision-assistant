"""Build the requested report from measured artifacts; never invent metrics."""
import csv
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / 'docs'


def main():
    evaluation = json.loads((DOCS / 'tz13_person_evaluation.json').read_text(encoding='utf-8'))
    regression = json.loads((DOCS / 'tz13_regression.json').read_text(encoding='utf-8'))
    simulation = json.loads((DOCS / 'tz13_confirmation_experiment.json').read_text(encoding='utf-8'))
    integrity = json.loads((DOCS / 'tz13_dataset_integrity.json').read_text(encoding='utf-8'))
    post = (ROOT / 'lib/services/yolo_postprocessor.dart').read_text(encoding='utf-8')
    safety = (ROOT / 'lib/services/safety_service.dart').read_text(encoding='utf-8')
    classes = re.findall(r"'([^']+)'", re.search(r'classNames = \[(.*?)\];', post, re.S)[1])
    assert classes[3] == 'Person' and len(classes) == 25
    audit = {
        'input': evaluation['runtime']['input_shape'],
        'output': evaluation['runtime']['output_shape'],
        'confidence_threshold': float(re.search(r'confidenceThreshold = ([.\d]+)', post)[1]),
        'nms_iou': float(re.search(r'iouThreshold = ([.\d]+)', post)[1]),
        'max_detections': int(re.search(r'maxDetections = (\d+)', post)[1]),
        'person_class_id': classes.index('Person'),
        'person_safety_threshold': float(re.search(r"'person': _Rule\('[^']+',\s*\d+,\s*([.\d]+)", safety)[1]),
        'confirmation_frames': int(re.search(r'confirmationFrames = (\d+)', safety)[1]),
        'minimum_confirmation_ms': int(re.search(r'minConfirmationTime = Duration\(milliseconds: (\d+)\)', safety)[1]),
        'offline_frame_interval_floor_ms': 60, 'connected_frame_interval_floor_ms': 100,
        'classes': classes,
    }
    assert (audit['confidence_threshold'], audit['nms_iou'], audit['max_detections'], audit['person_safety_threshold'], audit['confirmation_frames'], audit['minimum_confirmation_ms']) == (.25, .45, 40, .60, 2, 120)
    dataset = Path(evaluation['dataset']['path'])
    with (dataset / 'class_distribution.csv').open(encoding='utf-8-sig') as f:
        distribution = list(csv.DictReader(f))
    evaluation['audit'] = audit
    evaluation['dataset']['provided_class_distribution'] = distribution
    evaluation['automated_validation'] = regression
    evaluation['temporal_simulation'] = simulation
    evaluation['dataset']['integrity_audit'] = integrity
    evaluation['acceptance'] = {
        'real_labeled_still_image_threshold_comparison': True,
        'unchanged_production_threshold_and_model': True,
        'real_annotated_video_motion_or_warning_accuracy': False,
        'child_or_short_stature_reliability': False,
        'android_acoustic_or_camera_validation': False,
    }
    (DOCS / 'tz13_person_evaluation.json').write_text(json.dumps(evaluation, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    lines = [
        '# ТЗ №13 — проверка обнаружения пешеходов', '',
        'Дата: 23 ноября 2026. Телефон и ADB не использовались. Изображения взяты из локального ROD Dataset v4; модель приложения не изменялась.', '',
        '## Результат', '',
        f"Проведена оценка настоящей TFLite-модели на **{sum(r['images'] for r in evaluation['dataset']['inventory'].values())} размеченных фотографиях**: {evaluation['dataset']['inventory']['valid']['images']} validation и {evaluation['dataset']['inventory']['test']['images']} test. В них соответственно **{evaluation['dataset']['inventory']['valid']['person_objects']} и {evaluation['dataset']['inventory']['test']['person_objects']} Person**. Все изображения обоих разделов обработаны, включая кадры без размеченных людей, необходимые для подсчёта FP.", '',
        f"Validation выбрал порог **{evaluation['validation_selection']['selected_threshold']:.2f}** по заранее установленному ограничению: падение Precision не более 2 п.п. и увеличение FP/image не более 0.01 относительно 0.60. Выбор сохранён в `tz13_validation_lock.json` до начала test. Другие test-пороги приведены для сравнения после фиксации выбора; они не использовались для повторного подбора.", '',
        '**Production-порог Person 0.60 и двухкадровое подтверждение сохранены.** Более низкий порог даёт дополнительные находки и одновременно ложные детекции. Фотографии не позволяют доказать приемлемое число ложных голосовых предупреждений. Адаптивная схема остаётся экспериментом.', '',
        'Ограничение 2 п.п./0.01 FP/image — заранее зафиксированный исследовательский критерий, а не согласованный эксплуатационный бюджет риска. Сохранение порога 0.60 не означает, что существующая полнота обнаружения приемлема для навигации. Таблицы ниже показывают существенные пропуски.', '',
        '## Аудит цепочки', '',
        '| Параметр | Подтверждено по коду / модели |', '|---|---|',
        '| YOLO input | 320×320 FP32, NCHW [1,3,320,320] |',
        '| YOLO output | [1,29,2100], 25 классов |',
        '| Detection threshold | строго >0.25 |', '| NMS IoU | 0.45, только внутри класса |',
        '| Max detections | 40 |', '| Person class_id | 3, соответствует YAML датасета |',
        '| Safety Person threshold | >=0.60 |', '| Confirmation | >=2 наблюдений, >=120 мс |',
        '| Срок доказательств | 1500 мс, один пропуск подтверждённого трека |', '',
        'Расхождений с перечисленными в ТЗ настройками нет; уточнение: нижняя граница YOLO строгая, Safety — включительная. `LocalYoloService` проверяет реальные формы/типы, обрабатывает один кадр за раз и отбрасывает устаревшую сессию. `DetectionModeManager` не фильтрует объекты. Offline/connected используют общие Safety, Smart Scene Analyzer и один владелец TTS.', '',
        '`YoloPreprocessor` поворачивает NV21, сохраняет пропорции, добавляет letterbox 114/255 и использует ближайшее целочисленное семплирование. Обратное преобразование в постпроцессоре использует scale/pad. Боксы ограничиваются границами изображения; ширина/высота меньше одного исходного пикселя отбрасываются. Тесты проверяют края, малые боксы, NMS Person/Person и Person/Car, лимит результатов, rotation/stride и отсутствие изменения вывода при включении диагностики.', '',
        'Добавлен необязательный callback диагностики постпроцессора с `candidate_index`, `class_id`, `confidence`, bbox и причинами SELECTED/NMS/MAX_DETECTIONS/SUBPIXEL_BOX. Он выключен в рабочей цепочке. Модель, пороги, UI и политика предупреждений не менялись.', '',
        'NV21 при оценке восстановлен из реальных RGB-фотографий с full-range BT.601 и усреднением хромы 2×2. Затем выполняются настоящий Dart-препроцессор, настоящий TFLite и настоящий Dart-постпроцессор. Это реальные изображения и реальные детекции, но не доказательство совпадения цвета/ориентации с конкретной Android-камерой. Камерный range/color matrix требуют отдельной проверки.', '',
        '## Методика и воспроизводимость', '',
        'Каждый Person сопоставляется с предсказанием того же класса при IoU >=0.50; предсказания идут по убыванию confidence, GT нельзя использовать дважды. Полигональные YOLO-аннотации преобразуются в их axis-aligned bbox только в оценщике; файлы датасета не меняются. Каждый порог применяется к выходу текущего YOLO/NMS, без переобучения или изменения input size.', '',
        f"SHA-256 модели: `{evaluation['model_sha256']}`. Он совпадает с локальным `backend/experiments/runs/yolo11n_full/weights/best.tflite`. Runtime ПК: LiteRT {evaluation['runtime']['packages']['ai-edge-litert']}, {evaluation['runtime']['threads']} CPU threads. Версии Python/пакетов, хеши исходников и fingerprints обоих разделов записаны в JSON.", '',
        f"Точных дубликатов test-изображений в validation по SHA-256: {evaluation['dataset']['validation_test_duplicate_images']}. Отсутствие точных дубликатов не доказывает отсутствие близких сцен или исходных кадров между разделами. Происхождение train/validation/test сохранено; дополнительного перемешивания или отбора Person-фотографий не было.", '',
        f"Дополнительно прочитаны SHA-256 всех {integrity['train_images_hashed']} train-изображений. Точные пересечения с train: validation — {integrity['exact_train_overlap_evaluation_images']['valid']} изображений, test — {integrity['exact_train_overlap_evaluation_images']['test']}. Утечка между предоставленными разделами ограничивает независимость оценки; называть этот test строго независимым нельзя. Исходные разделы не исправлялись задним числом.", '',
        f"Вспомогательная проверка test без точных train/validation-дубликатов: {integrity['supplemental_test_without_exact_train_or_valid_duplicates']['images']} изображений, {integrity['supplemental_test_without_exact_train_or_valid_duplicates']['person_objects']} Person, Recall при 0.60 — {integrity['supplemental_test_without_exact_train_or_valid_duplicates']['metrics']['recall']:.4f}. Это дополнительный срез, не замена основного неизменённого test и не источник подбора порога. Пересечения исходных имён и список исключённых ID — в `tz13_dataset_integrity.json`.", '',
        '## Сравнение порогов на настоящем YOLO', '',
    ]
    for split, title in [('valid', 'Validation'), ('test', 'Test, выбор уже зафиксирован')]:
        lines += [f'### {title}', '', '| Порог | TP | FP | FN / пропущенные Person | Precision | Recall | F1 |', '|---:|---:|---:|---:|---:|---:|---:|']
        for r in evaluation['threshold_metrics'][split]:
            lines.append(f"| {r['threshold']:.2f} | {r['tp']} | {r['fp']} | {r['fn']} | {r['precision']:.4f} | {r['recall']:.4f} | {r['f1']:.4f} |")
        lines.append('')
    lines += [
        'Это метрики обнаружения объектов, **не метрики предупреждений**. В CSV поле `false_warning_count` пустое, в JSON — null: нет размеченных временных последовательностей для измерения фактических ложных голосовых сообщений. `central_fp_objects` — число ложных объектов с центром в зоне 0.35–0.65, а не число произнесённых фраз. Группировка и подтверждение могут изменить число сообщений.', '',
        '## Причины потерь', '',
        'Для каждого FN и FP при каждом пороге сохранена обезличенная запись в `tz13_missed_detections.json`: split/переименованный ID изображения, индекс GT, confidence, class_id=3, candidate_index при наличии, причина и результат. `track_id=null`, поскольку независимая фотография не задаёт временной трек. Изображения и аудио в диагностические файлы не записываются.', '',
        'Сначала проверяется наличие подходящего Person после постпроцессора, затем фактические удаления NMS/лимитом/геометрией, затем сырые выходы модели около GT. MODEL_MISS_OR_LOCALIZATION означает отсутствие пригодного кандидата, а не установленную физическую причину ошибки. Не делается недоказанный вывод о темноте, возрасте или перекрытии. Причина SAFETY_CONFIDENCE_GATE обозначает потерю при исследуемом пороге; 0.60 соответствует рабочему Safety.', '',
        '| Раздел, порог 0.60 | Причина | FN |', '|---|---|---:|',
    ]
    for split in ('valid', 'test'):
        for reason, n in evaluation['reasons_by_split_threshold'][split]['0.6'].items():
            lines.append(f'| {split} | {reason} | {n} |')
    lines += ['',
        'Для одного объекта возможны несколько препятствий одновременно; запись отражает первую обнаруженную категорию по описанному порядку. Сопоставление по IoU и неполная разметка ограничивают достоверность индивидуальной классификации. NOT_CONFIRMED, COOLDOWN, группировка, очередь и устаревание речи проверяются отдельными синтетическими Safety/TTS-тестами и не приписываются реальным неподвижным фотографиям.', '',
        '## Малые объекты и специальные ситуации', '',
        '| Раздел | Срез, порог 0.60 | Person | TP | FN | Recall |', '|---|---|---:|---:|---:|---:|',
    ]
    for split in ('valid', 'test'):
        for name, row in evaluation['slices'][split]['0.6'].items():
            lines.append(f"| {split} | {name} | {row['persons']} | {row['tp']} | {row['fn']} | {row['recall']:.4f} |")
    lines += ['',
        'small_box: площадь <1% изображения; medium_box: 1–15%; large_box: >=15%; image_edge: край bbox в пределах 2% от левого/правого края; three_or_more_people: >=3 размеченных Person. Полные срезы при всех порогах — в JSON. Срезы пересекаются. Размер бокса не является измерением расстояния или роста.', '',
        'В локальных данных нет атрибутов возраста/роста, окклюзии, сложности фона или метрической дальности. Поэтому надёжность обнаружения детей, людей небольшого роста, близких/далёких и частично перекрытых людей отдельно не установлена. Отдельных размеченных видео не найдено. Низкий confidence можно связать с измеренными размерными срезами, но без дополнительных аннотаций нельзя доказать причину каждого низкого score.', '',
        '## Подтверждение и Safety + TTS', '',
        f"В синтетической последовательности с шагом 100 мс базовое подтверждение наступает через {simulation['high_confidence_baseline_confirmation_ms']} мс: двух наблюдений на 0/100 мс недостаточно для минимума 120 мс. Эксперимент для confidence >=0.85 требует двух стабильных наблюдений и >=60 мс, поэтому подтверждает на {simulation['high_confidence_proposal_confirmation_ms']} мс. Для confidence 0.45–0.60 нужны >=3 наблюдений и >=240 мс. Одиночное срабатывание не подтверждается.", '',
        'Контрпример: устойчивый искусственный ложный бокс с confidence 0.45 подтверждается экспериментом на 240 мс, а текущей схемой не подтверждается. Поэтому быстрее не означает надёжнее. Эксперимент из `tool/person_confirmation_experiment.dart` не импортируется приложением; настоящие temporal precision/recall и ложные предупреждения для него не измерены. При offline-минимуме 60 мс и connected-минимуме 100 мс реальный интервал дополнительно зависит от inference и пропуска занятых кадров.', '',
        'Добавлены все 8 сценариев ТЗ G: центральный Person; .45 в текущей/экспериментальной схеме; большой бокс без метров; группа с отдельной P0; Person во время VLM; движение и один пропуск; второй ID во время cooldown; частое чередование confidence с однокадровыми провалами. Есть сравнение схем и контрпример ложного бокса. Логи — `tz13_safety_simulation.json`; это fake clock/TTS, не реальная YOLO accuracy и не акустика. Существующие тесты ТЗ12 продолжают покрывать timeout, устаревшие кадры/очередь, приоритеты, late completion и ошибки stop.', '',
        '## Производительность ПК и логические задержки', '',
        '| Раздел | Этап | Median, мс | P95, мс |', '|---|---|---:|---:|',
    ]
    for split, stages in evaluation['host_timings'].items():
        for name, row in stages.items():
            lines.append(f"| {split} | {name} | {row['median']:.3f} | {row['p95']:.3f} |")
    lines += ['',
        '5 warm-up inference исключены из выборки. transport_ms — восстановление NV21 на ПК. preprocess_ms включает чтение scratch NV21 и настоящий Dart-препроцессор; inference_ms — invoke без копирования тензора; postprocess_ms — настоящий decoder без диагностического callback, чтение тензора и отдельный tracing-проход исключены. Рабочая частота Android и акустическая задержка не измерены. ПК не был изолирован от фоновой нагрузки; это описательные показатели, не сравнительный benchmark устройств.', '',
        'Inference/production preprocessing не менялись; ускорение не заявляется. Добавление выключенного callback проверено на равенство результатов; отдельного статистического доказательства нулевой стоимости instrumentation нет. Логические задержки подтверждения выше относятся к fake clock. Detection→Decision, Decision→Enqueue, Enqueue→Start и Start→Completion отдельно проверяются существующими тестами ТЗ12. Количество реальных пропущенных голосовых предупреждений остаётся неизвестным.', '',
        '## Автоматические проверки', '',
    ]
    for name, row in regression.items():
        lines.append(f"- {name}: **{row['status']}**, {row.get('passed', row.get('result', ''))}. Команда: `{row['command']}`.")
    lines += ['',
        'Backend test_depth.py/test_yolo_depth.py исключены как ручные скрипты, загружающие реальные модели и test.jpg при импорте; это те же исключения, что в ТЗ12. Существующие 177 Flutter, 15 Kotlin и 29 backend tests не удалялись. Датасет не скачивался. Для host-оценки в `.codex-tmp/tz13-runtime` установлены LiteRT, NumPy, Pillow и flatbuffers; TensorFlow/PyTorch дополнительно не устанавливались. Зависимости приложения не менялись.', '',
        '## Изменённые файлы этого этапа', '',
        '- `lib/services/yolo_postprocessor.dart`: необязательный trace, без изменения выбора объектов.',
        '- `tool/tz13_yolo_bridge.dart`: настоящий препроцессор/постпроцессор для host-оценки.',
        '- `tool/evaluate_person.py`, `tool/test_person_evaluation.py`: воспроизводимая оценка и тесты метрик.',
        '- `tool/person_confirmation_experiment.dart`: отключённый эксперимент.',
        '- `tool/tz13_report.py`: сборка отчёта из фактических результатов.',
        '- `tool/audit_person_dataset.py`: проверка пересечений train/validation/test по содержимому.',
        '- `test/person_reliability_test.dart`, `test/yolo_person_audit_test.dart`: 13 новых Flutter-тестов.',
        '- `docs/tz13_person_evaluation.json`, `tz13_threshold_comparison.csv`, `tz13_missed_detections.json`, `tz13_report.md`: запрошенные результаты.',
        '- `docs/tz13_validation_lock.json`, `tz13_confirmation_experiment.json`, `tz13_safety_simulation.json`, `tz13_regression.json`, `tz13_dataset_integrity.json`: фиксация выбора и доказательства проверок.',
        '', 'Изменения ТЗ12 уже находились в рабочем дереве до начала этого этапа и сохранены.', '',
        '## Повторный запуск', '',
        '```powershell',
        'py -3.12 -m venv .codex-tmp/tz13-runtime',
        '.codex-tmp/tz13-runtime/Scripts/python.exe -m pip install ai-edge-litert==2.4.0 numpy==2.5.5 pillow==13.0.0 flatbuffers==25.12.19',
        'C:/dev/flutter/bin/dart.bat compile exe tool/tz13_yolo_bridge.dart -o .codex-tmp/tz13_yolo_bridge.exe',
        '.codex-tmp/tz13-runtime/Scripts/python.exe -u tool/evaluate_person.py',
        '.venv/Scripts/python.exe tool/audit_person_dataset.py',
        'flutter test --dart-define=TZ13_WRITE_SIMULATION=true',
        '.venv/Scripts/python.exe tool/tz13_report.py',
        '```', '',
        'Путь к датасету можно передать через --dataset. Оценщик проверяет существующие labels, сохраняет хеши и может возобновиться из приватного predictions.jsonl только при совпадении model/code/content/labels. Измерения времени при возобновлении берутся из соответствующих кешированных inference. Scratch NV21/тензоры удаляются после прогона. Регрессионный JSON содержит команды и результаты отдельного запуска тестов.', '',
        '## Что пока не подтверждено', '',
        'Реальные метрики на размеченных фотографиях, аудит, причины статических пропусков, автоматические интеграционные сценарии и отчёт выполнены. Критерии реального движения, стабильности групп во времени, частично перекрытых/маленького роста людей и числа ложных/пропущенных голосовых предупреждений нельзя отметить выполненными без соответствующей разметки. Изменение production-порога или адаптивного подтверждения не обосновано.', '',
        'На телефоне позднее нужны проверка NV21/color range/rotation на реальной камере, производительность и thermal behavior, сохранение треков в движении, offline TTS/audio focus/completion и контролируемые препятствия без риска для людей. Ни метрики ПК, ни синтетические тесты не доказывают безопасность навигации в реальном мире.', '',
    ]
    (DOCS / 'tz13_report.md').write_text('\n'.join(lines), encoding='utf-8')


if __name__ == '__main__':
    main()
