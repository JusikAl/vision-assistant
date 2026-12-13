"""SIST2027_статья_RU_v9_6стр.docx from SIST2027_статья_RU_v8_6стр.docx (re-runnable; v8 is not changed).

    python results/review_fixes_v9/article_v9_edits.py <v8.docx> <v9.docx>

One number (the user's go-ahead 2026-12-13): warnings that the lowered threshold
gave earlier, counted per object. Source: per_object.json,
three_walks_crossing_everywhere.B.earlier.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'review_fixes_v8'))
import article_v8_edits  # noqa: E402

article_v8_edits.EDITS = [
    ('снижение порога ускорило предупреждение для 7 из 70 объектов',
     'снижение порога ускорило предупреждение для 5 из 70 объектов'),
]

if __name__ == '__main__':
    article_v8_edits.main(sys.argv[1], sys.argv[2])
