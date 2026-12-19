"""Python copy of lib/services/ocr_text.dart for ocr_bench.py.
test/fixtures/ocr_text_cases.json checks both (test_ocr_text.py here)."""
import math
import re
import unicodedata

GREEK = dict(zip("ΑΒΓΕΗΙΚΛΜΟΠΡΤΥΦΧαγεκνοπρτφχ", "АВГЕНІКЛМОПРТУФХауекуопртфх"))
LATIN_ALIKE = dict(zip("ABCEHIKMOPTXYaceikopxy", "АВСЕНІКМОРТХУасеікорху"))
LATIN_SOUND = dict(zip("nrszm", "нрсзм"))
CYRILLIC_ALIKE = {v: k for k, v in LATIN_ALIKE.items()}
LETTERS = re.compile(r"[^\W\d_]+")


def _map(word, table):
    return "".join(table.get(c, c) for c in word)


def _latin(c):
    return c.isascii() and c.isalpha()


def _cyrillic(c):
    return unicodedata.name(c, "").startswith("CYRILLIC")


def _votes(word):
    return (sum(_cyrillic(c) and c not in CYRILLIC_ALIKE for c in word),
            sum(_latin(c) and c not in LATIN_ALIKE for c in word))


def _plain(text):
    return " ".join(_map(re.sub('[«»"“”„]', "", text), GREEK).split())


def clean(line, row=None):
    text = _plain(line)
    cyrillic_words = latin_words = 0
    for word in LETTERS.findall(text if row is None else _plain(row)):
        cyrillic, latin = _votes(word)
        if not any(map(_latin, word)) or (cyrillic > 0 and cyrillic >= latin):
            cyrillic_words += 1
        elif latin > cyrillic:
            latin_words += 1

    def fix(match):
        word = match[0]
        if not any(map(_latin, word)):
            return word
        cyrillic, latin = _votes(word)
        if latin > cyrillic:
            return _map(word, CYRILLIC_ALIKE)
        if cyrillic > 0:
            return _map(_map(word, LATIN_ALIKE), LATIN_SOUND)
        around = text[max(0, match.start() - 1):match.start()] + text[match.end():match.end() + 1]
        if any(c in "0123456789" for c in around) or cyrillic_words or (any(map(_cyrillic, word)) and not latin_words):
            return _map(word, LATIN_ALIKE)
        return word

    return LETTERS.sub(fix, text)


def rows(lines):
    if not lines:
        return []
    t = math.radians(sorted(line["angle"] for line in lines)[len(lines) // 2])

    def across(line):
        return line["cy"] * math.cos(t) - line["cx"] * math.sin(t)

    out = []
    for line in sorted(lines, key=across):
        for row in out:
            if abs(across(row[0]) - across(line)) < 0.5 * min(row[0]["height"], line["height"]):
                row.append(line)
                break
        else:
            out.append([line])
    return [sorted(row, key=lambda l: l["cx"] * math.cos(t) + l["cy"] * math.sin(t)) for row in out]


def phrases(lines):
    result = []
    for row in rows(lines):
        parts = [row[0]["text"]]
        for a, b in zip(row, row[1:]):
            gap = math.hypot(a["cx"] - b["cx"], a["cy"] - b["cy"]) - (a["width"] + b["width"]) / 2
            if gap < min(a["height"], b["height"]):
                parts[-1] += " " + b["text"]
            else:
                parts.append(b["text"])
        whole = " ".join(parts)
        result += [text for text in (clean(part, whole) for part in parts) if text]
    return result
