"""English article from the Russian v14: text, tables, captions, figures.

    python results/article_en/figures.py
    python results/article_en/build.py <RU_v14.docx> <EN.docx>

Layout, styles and references stay. Stops if Cyrillic is left or if the numbers
of any paragraph differ from the Russian text.
"""
import re
import sys
import zipfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / 'review_fixes_v3'))
from article_v3_edits import P_RE, T_RE, escape, para_text, unescape  # noqa: E402
from translation import EN  # noqa: E402

CYR = re.compile('[А-Яа-яЁё]')
REFERENCES = 187  # index of the heading; the entries below it are already in English


def numbers(text, ru):
    if ru:
        text = re.sub(r'(?<=\d)[   ](?=\d{3}(?!\d))', '', text)
        text = re.sub(r'(?<=\d),(?=\d)', '.', text)
    else:
        text = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', text)
    return Counter(re.findall(r'\d+(?:\.\d+)?', text))


def rewrite(p, texts):
    nodes = list(T_RE.finditer(p))
    assert len(nodes) == len(texts), (len(nodes), len(texts), para_text(p)[:60])
    out, pos = [], 0
    for m, new in zip(nodes, texts):
        new = unescape(m.group(2)) if new is None else new
        tag = m.group(1)
        if new != new.strip() and 'xml:space' not in tag:
            tag = tag[:-1] + ' xml:space="preserve">'
        out.append(p[pos:m.start()] + tag + escape(new) + m.group(3))
        pos = m.end()
    return ''.join(out) + p[pos:]


UNITS = re.compile(r'(?<=\d) (?=(?:ms|s|m|m/s|kg|GB)(?![A-Za-z]))')


def keep_next(p):
    if '<w:keepNext/>' in p:
        return p
    if '<w:pStyle' in p:
        return re.sub(r'(<w:pStyle [^>]*/>)', r'\1<w:keepNext/>', p, count=1)
    if '<w:pPr>' in p:
        return p.replace('<w:pPr>', '<w:pPr><w:keepNext/>', 1)
    return re.sub(r'(<w:p(?: [^>]*)?>)', r'\1<w:pPr><w:keepNext/></w:pPr>', p, count=1)


def layout(x):
    """Figures stay with their captions, Table III stays in one column."""
    x = P_RE.sub(lambda m: keep_next(m.group()) if '<w:drawing>' in m.group() else m.group(), x)
    tables = re.findall(r'<w:tbl>.*?</w:tbl>', x, re.S)
    old = next(t for t in tables if 'FP/image' in t)
    rows = re.findall(r'<w:tr[ >].*?</w:tr>', old, re.S)
    new = old
    for row in rows[:-1]:
        new = new.replace(row, P_RE.sub(lambda m: keep_next(m.group()), row), 1)
    widths = [int(v) for v in re.findall(r'<w:gridCol w:w="(\d+)"/>', old)]
    total, want = sum(widths), [800, 530, 530, 630, 640, 780]
    want.append(total - sum(want))
    it = iter(want * (len(rows) + 1))
    new = re.sub(r'(<w:(?:gridCol|tcW) w:w=")\d+(")', lambda m: f'{m.group(1)}{next(it)}{m.group(2)}', new)
    print('table III widths', widths, want)
    return x.replace(old, new, 1)


def main(src, dst):
    z = zipfile.ZipFile(src)
    x = z.read('word/document.xml').decode('utf-8')
    count, bad = -1, []

    def one(m):
        nonlocal count
        count += 1
        p = m.group()
        ru = para_text(p)
        if count in EN:
            new = EN[count]
            p = rewrite(p, [new] if isinstance(new, str) else new)
        elif count < REFERENCES:  # numeric cells and formulas
            p = rewrite(p, [re.sub(r'(?<=\d),(?=\d)', '.', unescape(t.group(2))) for t in T_RE.finditer(p)])
        if count < REFERENCES:
            a, b = numbers(ru, True), numbers(para_text(p), False)
            if a != b:
                bad.append((count, dict(a - b), dict(b - a)))
        return p

    x = P_RE.sub(one, x)
    for b in bad:
        print('numbers differ', b)
    left = [para_text(p) for p in P_RE.findall(x) if CYR.search(para_text(p))]
    assert not left, left[:5]
    assert not bad
    x = x.replace('<w:lang w:val="ru-RU"/>', '<w:lang w:val="en-US"/>')
    x = T_RE.sub(lambda m: m.group(1) + UNITS.sub('\u00a0', m.group(2)) + m.group(3), x)
    x = layout(x)
    n = z.read('word/numbering.xml').decode('utf-8')
    assert n.count('Рис. %1. ') == 1 and n.count('ТАБЛИЦА %1. ') == 1
    n = n.replace('Рис. %1. ', 'Fig. %1. ').replace('ТАБЛИЦА %1. ', 'TABLE %1. ')
    new = {'word/document.xml': x.encode('utf-8'), 'word/numbering.xml': n.encode('utf-8'),
           'word/media/image1.png': (HERE / 'fig1_en.png').read_bytes(),
           'word/media/image2.png': (HERE / 'fig2_en.png').read_bytes()}
    with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED) as out:
        for name in z.namelist():
            out.writestr(name, new[name] if name in new else z.read(name))
    print('paragraphs', count + 1, 'translated', len(EN))


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main(*sys.argv[1:])
