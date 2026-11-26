"""Read-only split integrity audit. Does not move, relabel or download images."""
import argparse
import csv
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path.home() / '.cache/kagglehub/datasets/abtinzandi/obstacle-detection-dataset/versions/4/ROD-Dataset/dataset')
    parser.add_argument('--cache', type=Path, default=root / '.codex-tmp/tz13_evaluation/predictions.jsonl')
    args = parser.parse_args()
    from evaluate_person import summary
    evaluation = json.loads((root / 'docs/tz13_person_evaluation.json').read_text())
    signature = hashlib.sha256(json.dumps([evaluation['model_sha256'], evaluation['source_sha256'], evaluation['runtime']['threads']], sort_keys=True).encode()).hexdigest()
    records = {}
    for line in args.cache.read_text().splitlines():
        record = json.loads(line)
        if record['signature'] == signature:
            records[record['image_id']] = record
    assert len(records) == sum(s['images'] for s in evaluation['dataset']['inventory'].values())
    by_hash = defaultdict(list)
    for record in records.values():
        by_hash[record['image_sha256']].append(record['image_id'])
    overlaps = {'valid': [], 'test': []}
    train_digest = hashlib.sha256()
    paths = sorted((args.dataset / 'train/images').glob('*'))
    for n, path in enumerate(paths, 1):
        content_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        train_digest.update((path.stem + content_hash).encode())
        for image_id in by_hash.get(content_hash, []):
            split = image_id.split(':')[0]
            overlaps[split].append({'evaluation_image_id': image_id, 'train_image_id': 'train:' + path.stem, 'sha256': content_hash})
        if n % 1000 == 0 or n == len(paths):
            print(f'train content hashes: {n}/{len(paths)}', flush=True)
    families = defaultdict(set)
    with (args.dataset / 'rename_map.csv').open(encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            family = re.sub(r'\.rf\.[0-9a-f]+$', '', row['old_stem'])
            families[family].add(row['split'])
    valid_hashes = {r['image_sha256'] for r in records.values() if r['image_id'].startswith('valid:')}
    train_overlap_ids = {r['evaluation_image_id'] for r in overlaps['test']}
    test_records = [r for r in records.values() if r['image_id'].startswith('test:')]
    excluded = [r for r in test_records if r['image_sha256'] in valid_hashes or r['image_id'] in train_overlap_ids]
    clean = [r for r in test_records if r['image_sha256'] not in valid_hashes and r['image_id'] not in train_overlap_ids]
    result = dict(scope='READ_ONLY_EXACT_PIXEL_FILE_HASH_AND_FILENAME_FAMILY_AUDIT',
                  train_images_hashed=len(paths), train_content_fingerprint=train_digest.hexdigest(),
                  exact_train_overlap_pairs=overlaps,
                  exact_train_overlap_evaluation_images={split: len({r['evaluation_image_id'] for r in rows}) for split, rows in overlaps.items()},
                  original_filename_families_shared_train_test=sum({'train', 'test'} <= splits for splits in families.values()),
                  original_filename_families_shared_valid_test=sum({'valid', 'test'} <= splits for splits in families.values()),
                  warning='Filename families are a leakage indicator, not proof of pixel identity. Hashes do not detect near duplicates.',
                  unchanged_test_primary=True,
                  supplemental_test_without_exact_train_or_valid_duplicates=dict(images=len(clean), excluded_image_ids=[r['image_id'] for r in excluded],
                       person_objects=sum(len(r['person_gt']) for r in clean), threshold=.6, metrics=summary(clean, .6), used_for_threshold_selection=False))
    (root / 'docs/tz13_dataset_integrity.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({k: v for k, v in result.items() if k not in ('exact_train_overlap_pairs', 'supplemental_test_without_exact_train_or_valid_duplicates')}), flush=True)


if __name__ == '__main__':
    main()
