"""review.html for the user's check of answers.json: each image as the model
saw it (640 px JPEG), what the phone says, the sentences the filter removed
and why, and "верно / ошибка" buttons with a note. Marks are kept in the
browser (localStorage); "Скопировать итог" gives the text to send back.

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/human50/make_review.py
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

rows = json.loads((HERE / 'answers.json').read_text(encoding='utf-8'))
folder = bench.DEFAULT_DATASET / 'valid' / 'images'


def hint_text(hint: str) -> str:
    name, side, count = hint.split(':')
    word = bench.SPOKEN.get(name, name)
    return f"{word} {bench.SIDE_WORD.get(side, side)}" + (f" ×{count}" if count != '1' else '')


def reason(rule: str) -> str:
    if rule == 'sentence_limit':
        return 'отрезано: после 3-го предложения'
    if rule.startswith('grounding_'):
        name = rule.removeprefix('grounding_')
        return f'убрано: детектор не нашёл «{bench.SPOKEN.get(name, name)}»'
    if rule.startswith('safety'):
        return 'убрано: утверждение о безопасности'
    if rule.startswith('movement'):
        return 'убрано: указание, куда идти'
    if rule.startswith('distance'):
        return 'убрано: расстояние'
    return 'убрано: ' + rule


cards = []
for r in rows:
    image = base64.b64encode(jpeg_for_model(folder / r['image'])).decode()
    dropped = ''.join(f'<li><del>{html.escape(s)}</del> <span class="why">{html.escape(reason(rule))}</span></li>'
                      for s, rule in r['dropped'])
    hints = ', '.join(hint_text(h) for h in r['hints']) or 'нет'
    cards.append(f'''
<article id="c{r['n']}" data-n="{r['n']}">
  <img src="data:image/jpeg;base64,{image}" alt="снимок {r['n']}" loading="lazy">
  <div class="body">
    <div class="head"><span class="n">№{r['n']}</span><span class="file">{html.escape(r['image'])}</span></div>
    <p class="spoken">{html.escape(r['spoken'] or '')}</p>
    {f'<ul class="dropped">{dropped}</ul>' if dropped else ''}
    <div class="hint">Детектор подсказал модели: {html.escape(hints)}</div>
    <div class="mark">
      <button type="button" class="ok">Верно</button>
      <button type="button" class="err">Есть ошибка</button>
    </div>
    <textarea placeholder="Что не так (необязательно для «Верно»)" rows="2"></textarea>
  </div>
</article>''')

doc = f'''<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Проверка 50 ответов Qwen3-VL</title>
<style>
:root{{--ink:#1c1917;--muted:#78716c;--line:#e7e5e4;--bg:#fafaf9;--ok:#15803d;--err:#b91c1c}}
*{{box-sizing:border-box}}
body{{font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;background:var(--bg);color:var(--ink)}}
header{{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid var(--line);padding:12px 20px;display:flex;flex-wrap:wrap;gap:12px;align-items:center}}
header h1{{font-size:17px;margin:0;flex:1 1 auto}}
.count{{font-variant-numeric:tabular-nums;color:var(--muted)}}
.count b{{color:var(--ink)}}
header button,header label{{font:inherit}}
header button{{border:1px solid var(--ink);background:var(--ink);color:#fff;border-radius:6px;padding:6px 12px;cursor:pointer}}
main{{max-width:1180px;margin:0 auto;padding:16px 20px 40px}}
.lead{{color:var(--muted);max-width:820px;margin:4px 0 18px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:16px}}
article{{background:#fff;border:2px solid var(--line);border-radius:10px;overflow:hidden;display:flex;flex-direction:column}}
article.is-ok{{border-color:#86efac}}
article.is-err{{border-color:#fca5a5}}
article img{{width:100%;aspect-ratio:1/1;object-fit:contain;background:#f5f5f4;display:block}}
.body{{padding:10px 12px 12px;display:flex;flex-direction:column;gap:8px;flex:1}}
.head{{display:flex;gap:8px;align-items:baseline}}
.n{{font-weight:700;font-size:16px}}
.file{{color:var(--muted);font-size:12px}}
.spoken{{margin:0}}
.dropped{{margin:0;padding-left:18px;font-size:13px;color:var(--muted)}}
.dropped del{{text-decoration-color:var(--err)}}
.why{{font-size:12px;white-space:nowrap}}
.hint{{font-size:12px;color:var(--muted)}}
.mark{{display:flex;gap:8px;margin-top:auto}}
.mark button{{flex:1;font:inherit;padding:7px;border-radius:6px;border:1px solid var(--line);background:#fff;cursor:pointer}}
.mark .ok.on{{background:var(--ok);border-color:var(--ok);color:#fff}}
.mark .err.on{{background:var(--err);border-color:var(--err);color:#fff}}
textarea{{font:inherit;font-size:14px;width:100%;border:1px solid var(--line);border-radius:6px;padding:6px 8px;resize:vertical}}
#summary{{display:none;max-width:1180px;margin:0 auto 12px;padding:0 20px}}
#summary textarea{{min-height:120px}}
body.only-open article.is-ok,body.only-open article.is-err{{display:none}}
</style></head><body>
<header>
  <h1>Qwen3-VL: 50 снимков на проверку</h1>
  <span class="count">Отмечено <b id="done">0</b> из {len(rows)} · верно <b id="okc">0</b> · с ошибкой <b id="errc">0</b></span>
  <label><input type="checkbox" id="open"> только неотмеченные</label>
  <button type="button" id="copy">Скопировать итог</button>
</header>
<div id="summary"><p>Итог (скопируй и пришли в чат):</p><textarea id="text" readonly></textarea></div>
<main>
<p class="lead">Под каждым снимком — то, что услышит пользователь. Зачёркнутое модель написала, но фильтр это убрал (причина рядом); если убрали верное, тоже напиши. Отметки сохраняются в браузере, страницу можно закрыть и вернуться.</p>
<div class="grid">{''.join(cards)}</div>
</main>
<script>
const KEY = 'human50-review-v1';
const state = JSON.parse(localStorage.getItem(KEY) || '{{}}');
const cards = [...document.querySelectorAll('article')];
function save() {{ localStorage.setItem(KEY, JSON.stringify(state)); }}
function paint(card) {{
  const s = state[card.dataset.n] || {{}};
  card.classList.toggle('is-ok', s.v === 'ok');
  card.classList.toggle('is-err', s.v === 'err');
  card.querySelector('.ok').classList.toggle('on', s.v === 'ok');
  card.querySelector('.err').classList.toggle('on', s.v === 'err');
  card.querySelector('textarea').value = s.note || '';
}}
function counts() {{
  const v = Object.values(state);
  document.getElementById('done').textContent = v.filter(s => s.v).length;
  document.getElementById('okc').textContent = v.filter(s => s.v === 'ok').length;
  document.getElementById('errc').textContent = v.filter(s => s.v === 'err').length;
}}
for (const card of cards) {{
  const n = card.dataset.n;
  for (const [cls, v] of [['ok', 'ok'], ['err', 'err']]) {{
    card.querySelector('.' + cls).addEventListener('click', () => {{
      state[n] = {{...(state[n] || {{}}), v: state[n]?.v === v ? undefined : v}};
      save(); paint(card); counts();
    }});
  }}
  card.querySelector('textarea').addEventListener('input', e => {{
    state[n] = {{...(state[n] || {{}}), note: e.target.value}};
    save(); counts();
  }});
  paint(card);
}}
counts();
document.getElementById('open').addEventListener('change', e => document.body.classList.toggle('only-open', e.target.checked));
document.getElementById('copy').addEventListener('click', async () => {{
  const marked = cards.map(c => [c.dataset.n, state[c.dataset.n] || {{}}]);
  const ok = marked.filter(([, s]) => s.v === 'ok').map(([n]) => n);
  const err = marked.filter(([, s]) => s.v === 'err');
  const open = marked.filter(([, s]) => !s.v).map(([n]) => n);
  const notes = marked.filter(([, s]) => s.v === 'ok' && s.note).map(([n, s]) => `№${{n}} (верно): ${{s.note}}`);
  const text = [`Проверка 50 ответов: верно ${{ok.length}}, с ошибкой ${{err.length}}, не отмечено ${{open.length}}.`,
    ...err.map(([n, s]) => `№${{n}} ошибка: ${{s.note || '(без комментария)'}}`), ...notes,
    open.length ? `Не отмечены: ${{open.join(', ')}}` : ''].filter(Boolean).join('\\n');
  const box = document.getElementById('text');
  box.value = text;
  document.getElementById('summary').style.display = 'block';
  try {{ await navigator.clipboard.writeText(text); document.getElementById('copy').textContent = 'Скопировано'; }}
  catch {{ box.select(); }}
  setTimeout(() => document.getElementById('copy').textContent = 'Скопировать итог', 2000);
}});
</script>
</body></html>'''
(HERE / 'review.html').write_text(doc, encoding='utf-8')
print('review.html', (HERE / 'review.html').stat().st_size)
