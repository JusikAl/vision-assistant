"""Text volume of two .docx versions: words and characters of the body (title to
the reference list) and of the reference list, and the citation order check.

    python results/review_fixes_v3/text_volume.py <v2.docx> <v3.docx> --out results/review_fixes_v3/text_volume.json
"""
import argparse
import json
import re
import sys
import zipfile
from pathlib import Path


def paragraphs(path: Path) -> list[str]:
    x = zipfile.ZipFile(path).read('word/document.xml').decode('utf-8')
    texts = [''.join(re.findall(r'<w:t(?: [^>]*)?>([^<]*)</w:t>', p)) for p in re.findall(r'<w:p[ >].*?</w:p>', x, re.S)]
    return [t for t in texts if t.strip()]


def measure(path: Path) -> dict:
    paras = paragraphs(path)
    k = paras.index('Список литературы')
    body, refs = paras[:k], paras[k + 1:]
    first = {}
    for i, t in enumerate(body):
        for m in re.finditer(r'\[(\d+)\](?:\s*[–-]\s*\[(\d+)\])?', t):
            a, b = int(m.group(1)), int(m.group(2) or m.group(1))
            for n in range(a, b + 1):
                first.setdefault(n, (i, m.start()))
    order = [n for n, _ in sorted(first.items(), key=lambda kv: kv[1])]
    return {"file": path.name, "body_words": sum(len(t.split()) for t in body), "body_chars": sum(len(t) for t in body),
            "body_chars_no_spaces": sum(len(t.replace(' ', '')) for t in body),
            "references": len(refs), "reference_chars": sum(len(t) for t in refs),
            "cited": len(first), "citation_order_ok": order == list(range(1, len(refs) + 1))}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    old, new = measure(args.old), measure(args.new)
    report = {"old": old, "new": new,
              "delta": {k: new[k] - old[k] for k in ("body_words", "body_chars", "body_chars_no_spaces",
                                                     "reference_chars")}}
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
