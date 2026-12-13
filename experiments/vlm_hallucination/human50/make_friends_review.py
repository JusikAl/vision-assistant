"""friends_review.html: an independent check of the same 50 Qwen3-VL answers
by other people. One self-contained file (images inside) to send to a friend.

Unlike review.html (the author's check) the page is blind: it shows only the
image (640 px JPEG, as the model saw it) and the spoken sentences, without the
detector hints, the removed sentences or the author's marks. Each sentence is
marked on its own: "верно", "ошибка" (with an optional type and note) or "не
понять по снимку". Marks are kept in the browser; the result is a JSON file
("Скачать JSON") or the same JSON copied to the clipboard.

The sentences are answers.json "kept", the ones the author checked, so the
results can be compared with marks.json.

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/human50/make_friends_review.py
"""
import base64
import html
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'tool'))
import vlm_hallucination_bench as bench  # noqa: E402
from vlm_filter_eval import jpeg_for_model  # noqa: E402

VERSION = 'friends50-v1'
rows = json.loads((HERE / 'answers.json').read_text(encoding='utf-8'))
folder = bench.DEFAULT_DATASET / 'valid' / 'images'
assert [r['n'] for r in rows] == list(range(1, 51))

TYPES = [
    ('object', 'такого предмета нет'),
    ('place', 'не то место (улица / помещение)'),
    ('side', 'не та сторона (слева / справа / впереди)'),
    ('attribute', 'неверный цвет, материал или вид'),
    ('count', 'неверное количество'),
    ('other', 'другое'),
]
type_options = '<option value="">тип ошибки (необязательно)</option>' + ''.join(
    f'<option value="{k}">{html.escape(v)}</option>' for k, v in TYPES)

cards = []
for r in rows:
    image = base64.b64encode(jpeg_for_model(folder / r['image'])).decode()
    sentences = ''.join(f'''
    <li data-i="{i}">
      <p>{html.escape(s)}</p>
      <div class="mark">
        <button type="button" data-v="ok">Верно</button>
        <button type="button" data-v="err">Ошибка</button>
        <button type="button" data-v="unsure">Не понять</button>
      </div>
      <div class="detail">
        <select>{type_options}</select>
        <input type="text" placeholder="Что не так (необязательно)">
      </div>
    </li>''' for i, s in enumerate(r['kept'], 1))
    cards.append(f'''
<article data-n="{r['n']}" data-image="{html.escape(r['image'])}">
  <img src="data:image/jpeg;base64,{image}" alt="снимок {r['n']}" loading="lazy">
  <div class="body">
    <div class="n">№{r['n']}</div>
    <ol>{sentences}</ol>
  </div>
</article>''')

sentence_total = sum(len(r['kept']) for r in rows)
doc = f'''<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Проверка описаний снимков</title>
<style>
:root{{--ink:#1c1917;--muted:#78716c;--line:#e7e5e4;--bg:#fafaf9;--ok:#15803d;--err:#b91c1c;--unsure:#a16207}}
*{{box-sizing:border-box}}
body{{font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:var(--bg);color:var(--ink)}}
header{{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}}
header h1{{font-size:17px;margin:0;flex:1 1 auto}}
header input{{font:inherit;padding:5px 8px;border:1px solid var(--line);border-radius:6px;width:180px}}
.count{{font-variant-numeric:tabular-nums;color:var(--muted)}}
.count b{{color:var(--ink)}}
header label{{font:inherit;white-space:nowrap}}
header button{{font:inherit;border:1px solid var(--ink);background:var(--ink);color:#fff;border-radius:6px;padding:6px 12px;cursor:pointer}}
header button.alt{{background:#fff;color:var(--ink)}}
main{{max-width:1180px;margin:0 auto;padding:16px 16px 40px}}
.lead{{max-width:820px;margin:4px 0 18px}}
.lead li{{margin:2px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:16px}}
article{{background:#fff;border:2px solid var(--line);border-radius:10px;overflow:hidden;display:flex;flex-direction:column}}
article.done{{border-color:#a8a29e}}
article img{{width:100%;aspect-ratio:1/1;object-fit:contain;background:#f5f5f4;display:block;cursor:zoom-in}}
.body{{padding:10px 12px 12px}}
.n{{font-weight:700;font-size:16px}}
ol{{margin:6px 0 0;padding-left:20px;display:flex;flex-direction:column;gap:10px}}
ol p{{margin:0 0 4px}}
.mark{{display:flex;gap:6px}}
.mark button{{flex:1;font:inherit;font-size:14px;padding:5px;border-radius:6px;border:1px solid var(--line);background:#fff;cursor:pointer}}
.mark button[data-v=ok].on{{background:var(--ok);border-color:var(--ok);color:#fff}}
.mark button[data-v=err].on{{background:var(--err);border-color:var(--err);color:#fff}}
.mark button[data-v=unsure].on{{background:var(--unsure);border-color:var(--unsure);color:#fff}}
.detail{{display:none;gap:6px;margin-top:6px;flex-direction:column}}
li.is-err .detail{{display:flex}}
li.is-unsure .detail{{display:flex}}
li.is-unsure select{{display:none}}
.detail select,.detail input{{font:inherit;font-size:14px;padding:5px 8px;border:1px solid var(--line);border-radius:6px;width:100%}}
#out{{display:none;max-width:1180px;margin:12px auto 0;padding:0 16px}}
#out textarea{{width:100%;min-height:140px;font:12px/1.4 ui-monospace,monospace}}
body.only-open article.done{{display:none}}
#zoom{{display:none;position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:5;cursor:zoom-out;align-items:center;justify-content:center}}
#zoom img{{max-width:96vw;max-height:96vh}}
</style></head><body>
<header>
  <h1>Описания снимков: проверка</h1>
  <input id="who" type="text" placeholder="Ваше имя">
  <span class="count">Предложений отмечено <b id="done">0</b> из {sentence_total}</span>
  <label><input type="checkbox" id="open"> только неотмеченные</label>
  <button type="button" id="download">Скачать JSON</button>
  <button type="button" class="alt" id="copy">Скопировать JSON</button>
</header>
<div id="out"><p>Если файл не скачался, скопируйте этот текст и пришлите:</p><textarea id="json" readonly></textarea></div>
<main>
<div class="lead">
<p>Программа для незрячих фотографирует улицу и описывает снимок голосом. Под каждым снимком — то, что она скажет. Проверьте каждое предложение <b>только по снимку</b>:</p>
<ul>
<li><b>Верно</b> — всё сказанное в предложении действительно есть на снимке.</li>
<li><b>Ошибка</b> — хотя бы что-то неверно: предмета нет, не та сторона, не тот цвет и т. п. Если можете, выберите тип и коротко напишите, что не так.</li>
<li><b>Не понять</b> — по снимку нельзя решить, верно или нет.</li>
</ul>
<p>«Слева» и «справа» — как на снимке. Нажмите на снимок, чтобы увеличить. Отметки сохраняются в браузере: можно закрыть страницу и вернуться. В конце нажмите «Скачать JSON» и пришлите файл.</p>
</div>
<div class="grid">{''.join(cards)}</div>
</main>
<div id="zoom"><img alt=""></div>
<script>
const KEY = '{VERSION}';
const TOTAL = {sentence_total};
const state = JSON.parse(localStorage.getItem(KEY) || '{{"who":"","marks":{{}}}}');
const cards = [...document.querySelectorAll('article')];
const save = () => localStorage.setItem(KEY, JSON.stringify(state));
const id = (card, li) => card.dataset.n + '.' + li.dataset.i;

function paint(card) {{
  let all = true;
  for (const li of card.querySelectorAll('li')) {{
    const s = state.marks[id(card, li)] || {{}};
    for (const v of ['ok', 'err', 'unsure']) li.classList.toggle('is-' + v, s.v === v);
    for (const b of li.querySelectorAll('.mark button')) b.classList.toggle('on', b.dataset.v === s.v);
    li.querySelector('select').value = s.type || '';
    li.querySelector('input').value = s.note || '';
    if (!s.v) all = false;
  }}
  card.classList.toggle('done', all);
}}
function counts() {{
  document.getElementById('done').textContent = Object.values(state.marks).filter(s => s.v).length;
}}
function result() {{
  const items = cards.map(card => ({{
    n: +card.dataset.n,
    image: card.dataset.image,
    sentences: [...card.querySelectorAll('li')].map(li => {{
      const s = state.marks[id(card, li)] || {{}};
      return {{i: +li.dataset.i, text: li.querySelector('p').textContent, mark: s.v || null,
               type: s.v === 'err' ? (s.type || null) : null, note: s.note || ''}};
    }}),
  }}));
  const flat = items.flatMap(it => it.sentences);
  return {{
    version: KEY,
    annotator: state.who.trim(),
    saved_at: new Date().toISOString(),
    totals: {{sentences: TOTAL, marked: flat.filter(s => s.mark).length,
              ok: flat.filter(s => s.mark === 'ok').length, err: flat.filter(s => s.mark === 'err').length,
              unsure: flat.filter(s => s.mark === 'unsure').length}},
    items,
  }};
}}
function ready() {{
  const r = result();
  if (!r.annotator) {{ alert('Впишите, пожалуйста, имя вверху страницы.'); document.getElementById('who').focus(); return null; }}
  if (r.totals.marked < TOTAL && !confirm(`Отмечено ${{r.totals.marked}} из ${{TOTAL}} предложений. Сохранить всё равно?`)) return null;
  const text = JSON.stringify(r, null, 1);
  document.getElementById('json').value = text;
  document.getElementById('out').style.display = 'block';
  return {{r, text}};
}}

for (const card of cards) {{
  for (const li of card.querySelectorAll('li')) {{
    const key = id(card, li);
    const set = patch => {{ state.marks[key] = {{...(state.marks[key] || {{}}), ...patch}}; save(); paint(card); counts(); }};
    for (const b of li.querySelectorAll('.mark button'))
      b.addEventListener('click', () => set({{v: state.marks[key]?.v === b.dataset.v ? undefined : b.dataset.v}}));
    li.querySelector('select').addEventListener('change', e => set({{type: e.target.value}}));
    li.querySelector('input').addEventListener('input', e => {{ state.marks[key] = {{...(state.marks[key] || {{}}), note: e.target.value}}; save(); }});
  }}
  card.querySelector('img').addEventListener('click', e => {{
    const z = document.getElementById('zoom'); z.querySelector('img').src = e.target.src; z.style.display = 'flex';
  }});
  paint(card);
}}
document.getElementById('zoom').addEventListener('click', e => e.currentTarget.style.display = 'none');
const who = document.getElementById('who');
who.value = state.who;
who.addEventListener('input', () => {{ state.who = who.value; save(); }});
counts();
document.getElementById('open').addEventListener('change', e => document.body.classList.toggle('only-open', e.target.checked));
document.getElementById('download').addEventListener('click', () => {{
  const got = ready(); if (!got) return;
  const name = 'vlm_check_' + (got.r.annotator.replace(/[^\\p{{L}}\\p{{N}}_-]+/gu, '_') || 'anon') + '.json';
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([got.text], {{type: 'application/json'}}));
  a.download = name; document.body.appendChild(a); a.click(); a.remove();
}});
document.getElementById('copy').addEventListener('click', async () => {{
  const got = ready(); if (!got) return;
  const btn = document.getElementById('copy');
  try {{ await navigator.clipboard.writeText(got.text); btn.textContent = 'Скопировано'; }}
  catch {{ document.getElementById('json').select(); btn.textContent = 'Выделено — Ctrl+C'; }}
  setTimeout(() => btn.textContent = 'Скопировать JSON', 2500);
}});
</script>
</body></html>'''
out = HERE / 'friends_review.html'
out.write_text(doc, encoding='utf-8')
print(out.name, out.stat().st_size, 'bytes,', sentence_total, 'sentences')
