"""Page count of PDF files (page objects of the page tree; no third-party packages).

    python results/review_fixes_v3/pdf_pages.py <a.pdf> <b.pdf> ... --out results/review_fixes_v3/pdf_pages.json

The PDFs were exported by Microsoft Word (ExportAsFixedFormat, PDF); LibreOffice
is not installed on this machine.
"""
import argparse
import json
import re
import sys
import zlib
from pathlib import Path


def count_pages(path: Path) -> int:
    data = path.read_bytes()
    chunks = [data]
    # object streams may hide the page objects: inflate every Flate stream too
    for m in re.finditer(rb'stream\r?\n', data):
        end = data.find(b'endstream', m.end())
        try:
            chunks.append(zlib.decompress(data[m.end():end]))
        except zlib.error:
            pass
    pages = sum(len(re.findall(rb'/Type\s*/Page(?![a-zA-Z])', c)) for c in chunks)
    counts = [int(v) for c in chunks for v in re.findall(rb'/Type\s*/Pages\b[^>]*?/Count\s+(\d+)', c)]
    return max(counts) if counts else pages


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('pdfs', nargs='+', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    report = {p.name: count_pages(p) for p in args.pdfs}
    if args.out:
        args.out.write_text(json.dumps({"exporter": "Microsoft Word", "pages": report}, indent=2,
                                       ensure_ascii=False) + "\n", encoding="utf-8")
    print(report)
    return 0


if __name__ == '__main__':
    sys.exit(main())
