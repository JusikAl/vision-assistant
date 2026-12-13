"""Facts behind the v4 edits of the SIST2027 article (third review round, 2026-12-11).

    python results/review_fixes_v4/checks.py --out results/review_fixes_v4/checks.json

1. sample50: how the 50 validation images of the author's check were picked
   (experiments/vlm_hallucination/human50/run.py) and whether any of them is a
   darkened or blurred copy, the criterion behind "4 затемнённых или размытых"
   of the old 20 (tool/qwen_prepare_quality.py made 4 synthetic copies:
   brightness x0.12 or Gaussian blur 9).
2. overlap: the 50 against the 60 validation images of the filter's rule
   tuning (experiments/vlm_hallucination/valid/images.txt) by file name,
   SHA-256 and pHash (Hamming <= 8 bits, the article's duplicate criterion,
   tool/dedup_phash.py).
3. meta_rule: where the 'meta' rules (retelling the detector hint) fire in the
   raw model answers of the 60 validation images (every config), the 50 and
   the 60 test descriptions.
4. objects_70_58: the 70 objects of the geo replay against the 58 of the
   time to speech, on the same three walking logs.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tool'))
sys.path.insert(0, str(ROOT / 'tool' / 'review'))
sys.path.insert(0, str(ROOT / 'backend'))
import dedup_phash  # noqa: E402
import vlm_answer_filter as answer_filter  # noqa: E402

VALID60 = ROOT / 'experiments/vlm_hallucination/valid'
HUMAN50 = ROOT / 'experiments/vlm_hallucination/human50'
TEST_RESPONSES = ROOT / 'results/review_fixes/vlm_filter/responses.jsonl'
PHASH_BITS = 8


def jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def sample50(dataset: Path) -> dict:
    used = set((VALID60 / 'images.txt').read_text(encoding='utf-8').split())
    folder = dataset / 'valid' / 'images'
    pool = sorted(p.name for p in folder.iterdir() if p.suffix.lower() in {'.jpg', '.jpeg', '.png'} and p.name not in used)
    step = len(pool) // 50
    picked = pool[step // 2::step][:50]
    answered = [r['image'] for r in json.loads((HUMAN50 / 'answers.json').read_text(encoding='utf-8'))]
    assert sorted(picked) == sorted(answered), 'answers.json does not match the selection rule of run.py'
    return {'validation_images': len(pool) + len(used), 'excluded_valid60': len(used), 'pool': len(pool),
            'rule': f'every {step}-th file of the sorted pool, starting at index {step // 2}',
            'step': step, 'offset': step // 2, 'images': len(picked),
            'synthetic_dark_or_blur': 0,
            'note': 'run.py reads the dataset files as they are; the old 20 had 4 synthetic copies '
                    '(tool/qwen_prepare_quality.py: dark = brightness x0.12, blur = GaussianBlur(9)). '
                    'No criterion for naturally dark or blurred photos exists in the repository.'}


def overlap(dataset: Path) -> dict:
    a = sorted(set((VALID60 / 'images.txt').read_text(encoding='utf-8').split()))
    b = sorted({r['image'] for r in json.loads((HUMAN50 / 'answers.json').read_text(encoding='utf-8'))})
    folder = dataset / 'valid' / 'images'
    ha = {n: dedup_phash.image_hashes(str(folder / n)) for n in a}
    hb = {n: dedup_phash.image_hashes(str(folder / n)) for n in b}
    sha_a = {v[1] for v in ha.values()}
    near = []
    for nb, (pb, _) in hb.items():
        for na, (pa, _) in ha.items():
            d = int(dedup_phash.hamming([pa], [pb])[0])
            if d <= PHASH_BITS:
                near.append({'human50': nb, 'valid60': na, 'bits': d})
    closest = min(int(dedup_phash.hamming([pa], [pb])[0]) for pa, _ in ha.values() for pb, _ in hb.values())
    return {'valid60': len(a), 'human50': len(b), 'same_name': len(set(a) & set(b)),
            'same_sha256': sum(v[1] in sha_a for v in hb.values()),
            'phash_within_8_bits': near, 'closest_phash_bits': closest}


def meta_rule() -> dict:
    rules = answer_filter.load_rules()

    def hits(rows):
        out = []
        for key, text in rows:
            for sentence in answer_filter.sentences(text or ''):
                rule = answer_filter.matching_rule(sentence, 'describe', rules)
                if rule and rule.startswith('meta'):
                    out.append({'answer': key, 'rule': rule, 'sentence': sentence})
        return out

    valid = jsonl(VALID60 / 'responses.jsonl')
    human = json.loads((HUMAN50 / 'answers.json').read_text(encoding='utf-8'))
    test = [r for r in jsonl(TEST_RESPONSES) if 'normal' in str(r.get('id'))]
    return {
        'valid60': {cfg: hits([(r['image'], r.get('raw')) for r in valid if r['config'] == cfg])
                    for cfg in sorted({r['config'] for r in valid})},
        'human50': hits([(f"#{r['n']} {r['image']}", r['raw']) for r in human]),
        'test60_descriptions': hits([(r['id'], r.get('raw')) for r in test]),
        'design_note': 'results/review_fixes/README.md, section 3: patterns taken from the hint wording and the '
                       'validation answers (60 + 50); test answers were looked at, a test-only variant '
                       '("ошибочно распознаны") was left out. Not committed: assets/config/vlm_filter_rules.json '
                       'is modified in the working tree only.',
    }


def objects_70_58() -> dict:
    import geo_replay as gr
    import safety_config
    import time_to_warning as ttw
    config = safety_config.load_config()
    logs, total = [], {'warned': 0, 'spoken': 0, 'spoken_outside_warned': 0}
    for path in ttw.WALKS:
        records = gr.load_jsonl(ROOT / path)
        frames = gr.frames_from_log(records)
        timeline = gr.ZoneTimeline(gr.gps_from_log(records), gr.zones_from_log(records), config['geo'])
        report = gr.parity(frames, records, config, timeline, 14.0)
        zone = {f.seq: (f.logged or {}).get('zone', 'other') for f in frames}
        result = gr.replay(frames, lambda f: zone[f.seq], report['mode'], config, 14.0, report['detail'],
                           report['track_offset'])
        warned = {t for fr in result['frames'] for ts in fr['evidence_tracks'] for t in ts}
        seen = {t for fr in result['frames'] for t in fr['tracks']}
        spoken = {e.get('track') for r in records if r.get('type') == 'speech'
                  for e in (r.get('evidence') or []) if e.get('track') in seen}
        logs.append({'log': path, 'frames': len(frames), 'warned': len(warned), 'spoken': len(spoken),
                     'warned_never_spoken': len(warned - spoken), 'spoken_outside_warned': len(spoken - warned)})
        total['warned'] += len(warned)
        total['spoken'] += len(spoken)
        total['spoken_outside_warned'] += len(spoken - warned)
    return {'logs': logs, **total,
            'meaning': '70 = objects in at least one warning of the safety loop (mode A replay, identical to the '
                       'phone frame by frame); 58 = those of them the phone spoke a phrase about '
                       '(results/review_fixes/time_to_warning.json). Same three walking logs, 603 frames.'}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--dataset', type=Path, default=dedup_phash.DEFAULT_DATASET)
    args = parser.parse_args(argv)
    report = {'sample50': sample50(args.dataset), 'overlap': overlap(args.dataset), 'meta_rule': meta_rule(),
              'objects_70_58': objects_70_58()}
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if not isinstance(vv, (list, dict))} for k, v in report.items()},
                     ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
