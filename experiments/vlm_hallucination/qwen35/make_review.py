"""review.html: a blind check of both models' answers on the 50 photos.

Under every photo stand two answers in random order (each model is first on 25
photos). The page names no model and contains no key; key.json holds it and is
read only by tally.py. Every sentence gets "верно / ошибка / не понять", every
answer an optional "не сказано о важном" (a model must not win by saying
less), every photo an optional "какой ответ полезнее". Marks stay in the
browser; "Скачать JSON" saves qwen35_marks_<name>.json.

    .venv\\Scripts\\python.exe experiments/vlm_hallucination/qwen35/make_review.py
"""
import base64
import html
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'tool'))
import vlm_hallucination_bench as bench  # noqa: E402
from vlm_filter_eval import jpeg_for_model  # noqa: E402

VERSION = 'qwen35-blind-v1'
rows = {key: json.loads((HERE / f'{key}.json').read_text(encoding='utf-8')) for key in ('old', 'new')}
assert [r['image'] for r in rows['old']] == [r['image'] for r in rows['new']] and len(rows['old']) == 50
order = [('old', 'new')] * 25 + [('new', 'old')] * 25
random.Random(20261219).shuffle(order)
key = {str(n): {'1': first, '2': second} for n, (first, second) in enumerate(order, 1)}
(HERE / 'key.json').write_text(json.dumps({'version': VERSION, 'photos': key}, indent=1) + '\n', encoding='utf-8')

folder = bench.DEFAULT_DATASET / 'valid' / 'images'
cards, total = [], 0
for n in range(1, 51):
    blocks = ''
    for place in ('1', '2'):
        kept = rows[key[str(n)][place]][n - 1]['kept']
        total += len(kept)
        items = ''.join(f'''<li data-k="{n}.{place}.{i}"><p>{html.escape(s)}</p><div class="mark">
<button type="button" data-v="ok">Верно</button><button type="button" data-v="err">Ошибка</button><button type="button" data-v="unsure">Не понять</button></div>
<input type="text" class="note" placeholder="Что не так (необязательно)"></li>''' for i, s in enumerate(kept, 1))
        blocks += f'''<section><h2>Ответ {place}</h2><ol>{items}</ol>
<label class="miss"><input type="checkbox" data-miss="{n}.{place}"> не сказано о важном</label></section>'''
    image = base64.b64encode(jpeg_for_model(folder / rows['old'][n - 1]['image'])).decode()
    cards.append(f'''<article data-n="{n}"><img src="data:image/jpeg;base64,{image}" alt="Снимок {n}" loading="lazy">
<div class="body"><div class="n">№{n}</div><div class="two">{blocks}</div>
<div class="pick" data-pick="{n}"><span>Полезнее:</span><button type="button" data-v="1">ответ 1</button><button type="button" data-v="same">одинаково</button><button type="button" data-v="2">ответ 2</button></div></div></article>''')

PAGE = '''<!DOCTYPE html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Слепая проверка двух моделей</title><style>
:root{--ink:#1c1917;--muted:#6b6560;--line:#ddd9d5;--ok:#15803d;--err:#b91c1c;--unsure:#a16207}
*{box-sizing:border-box}body{font:15px/1.5 system-ui,"Segoe UI",sans-serif;margin:0;background:#fafaf9;color:var(--ink)}
header{position:sticky;top:0;z-index:2;background:#fff;border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
h1{font-size:17px;margin:0;flex:1 1 auto}button,input{font:inherit}
header input[type=text]{padding:5px 8px;border:1px solid var(--line);border-radius:6px;width:160px}
header button{border:1px solid var(--ink);background:var(--ink);color:#fff;border-radius:6px;padding:6px 12px;cursor:pointer}header button.alt{background:#fff;color:var(--ink)}
.count{color:var(--muted);font-variant-numeric:tabular-nums}.count b{color:var(--ink)}
main{max-width:1180px;margin:0 auto;padding:16px}.lead{max-width:820px}
article{background:#fff;border:2px solid var(--line);border-radius:10px;margin:0 0 16px;display:grid;grid-template-columns:minmax(260px,380px) 1fr;overflow:hidden}
article.done{border-color:var(--ok)}article img{width:100%;max-height:460px;object-fit:contain;background:#f2f0ee;cursor:zoom-in;display:block}
.body{padding:10px 14px 14px;min-width:0}.n{font-weight:700}.two{display:grid;grid-template-columns:1fr 1fr;gap:18px}
h2{font-size:15px;margin:4px 0}ol{margin:0;padding-left:18px;display:flex;flex-direction:column;gap:10px}ol p{margin:0 0 4px}
.mark,.pick{display:flex;flex-wrap:wrap;gap:6px;align-items:center}.mark button,.pick button{font-size:14px;padding:4px 10px;border-radius:6px;border:1px solid var(--line);background:#fff;cursor:pointer}
button[data-v=ok].on{background:var(--ok);color:#fff}button[data-v=err].on{background:var(--err);color:#fff}button[data-v=unsure].on{background:var(--unsure);color:#fff}.pick button.on{background:var(--ink);color:#fff}
.note{display:none;width:100%;margin-top:6px;font-size:14px;padding:5px 8px;border:1px solid var(--line);border-radius:6px}li.err .note,li.unsure .note{display:block}
.miss{display:inline-block;margin-top:10px;color:var(--muted);font-size:14px}.pick{margin-top:12px;padding-top:10px;border-top:1px solid var(--line)}
body.only article.done{display:none}#out{display:none;max-width:1180px;margin:12px auto 0;padding:0 16px}#out textarea{width:100%;min-height:140px}
#zoom{display:none;position:fixed;inset:0;background:rgba(0,0,0,.85);z-index:5;align-items:center;justify-content:center;cursor:zoom-out}#zoom img{max-width:96vw;max-height:96vh}
button:focus-visible,input:focus-visible{outline:3px solid #2563eb;outline-offset:1px}
@media(max-width:820px){article,.two{grid-template-columns:1fr}}
</style></head><body>
<header><h1>Слепая проверка двух моделей</h1><input id="who" type="text" placeholder="Ваше имя" aria-label="Ваше имя">
<span class="count">Предложений отмечено <b id="done">0</b> из @TOTAL@</span><label><input type="checkbox" id="only"> только незаконченные</label>
<button type="button" id="save">Скачать JSON</button><button type="button" class="alt" id="copy">Скопировать JSON</button></header>
<div id="out"><p>Если файл не скачался, скопируйте этот текст:</p><textarea id="json" readonly></textarea></div>
<main><div class="lead"><p>Под каждым снимком два ответа разных моделей в случайном порядке. Отметьте каждое предложение <b>только по снимку</b>:</p><ul>
<li><b>Верно</b>: всё сказанное есть на снимке. <b>Ошибка</b>: неверно хотя бы что-то (предмета нет, не та сторона, не тот цвет). <b>Не понять</b>: по снимку решить нельзя.</li>
<li>«Не сказано о важном»: человек, который не видит, не узнал бы о главном на снимке или о препятствии.</li>
<li>«Полезнее» можно не заполнять, если трудно выбрать.</li></ul>
<p>«Слева» и «справа» как на снимке. Отметки сохраняются в браузере, можно сделать перерыв. В конце нажмите «Скачать JSON».</p></div>
@CARDS@</main><div id="zoom"><img alt=""></div><script>
const KEY='@VERSION@',TOTAL=@TOTAL@,$=s=>document.querySelector(s),$$=(s,e=document)=>[...e.querySelectorAll(s)];
const empty={who:'',marks:{},notes:{},miss:{},pick:{}};let state=empty;
try{state={...empty,...JSON.parse(localStorage.getItem(KEY)||'{}')}}catch{}
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(state))}catch{}};
function paint(){let done=0;for(const a of $$('article')){let all=true;for(const li of $$('li',a)){const v=state.marks[li.dataset.k];if(v)done++;else all=false;
li.classList.toggle('err',v==='err');li.classList.toggle('unsure',v==='unsure');for(const b of $$('.mark button',li)){b.classList.toggle('on',b.dataset.v===v);b.setAttribute('aria-pressed',b.dataset.v===v)}}
a.classList.toggle('done',all);for(const b of $$('.pick button',a)){const on=state.pick[a.dataset.n]===b.dataset.v;b.classList.toggle('on',on);b.setAttribute('aria-pressed',on)}}$('#done').textContent=done}
for(const li of $$('li[data-k]')){const k=li.dataset.k;for(const b of $$('.mark button',li))b.onclick=()=>{if(state.marks[k]===b.dataset.v)delete state.marks[k];else state.marks[k]=b.dataset.v;save();paint()};
const t=$$('.note',li)[0];t.value=state.notes[k]||'';t.oninput=()=>{state.notes[k]=t.value;save()}}
for(const c of $$('[data-miss]')){c.checked=!!state.miss[c.dataset.miss];c.onchange=()=>{state.miss[c.dataset.miss]=c.checked;save()}}
for(const p of $$('.pick'))for(const b of $$('button',p))b.onclick=()=>{const n=p.dataset.pick;if(state.pick[n]===b.dataset.v)delete state.pick[n];else state.pick[n]=b.dataset.v;save();paint()};
$('#who').value=state.who;$('#who').oninput=e=>{state.who=e.target.value;save()};$('#only').onchange=e=>document.body.classList.toggle('only',e.target.checked);
for(const i of $$('article img'))i.onclick=()=>{$('#zoom img').src=i.src;$('#zoom').style.display='flex'};$('#zoom').onclick=()=>$('#zoom').style.display='none';
function ready(){const n=Object.keys(state.marks).length;if(!state.who.trim()){alert('Впишите имя вверху страницы.');$('#who').focus();return null}
if(n<TOTAL&&!confirm(`Отмечено ${n} из ${TOTAL} предложений. Сохранить всё равно?`))return null;
const text=JSON.stringify({version:KEY,annotator:state.who.trim(),saved_at:new Date().toISOString(),sentences:TOTAL,...state},null,1);$('#json').value=text;$('#out').style.display='block';return text}
$('#save').onclick=()=>{const t=ready();if(!t)return;const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([t],{type:'application/json'}));a.download='qwen35_marks_'+state.who.trim().replace(/[^\\p{L}\\p{N}_-]+/gu,'_')+'.json';document.body.append(a);a.click();a.remove()};
$('#copy').onclick=async()=>{const t=ready();if(!t)return;try{await navigator.clipboard.writeText(t);$('#copy').textContent='Скопировано'}catch{$('#json').select()}};
paint();</script></body></html>'''
page = PAGE.replace('@CARDS@', '\n'.join(cards)).replace('@TOTAL@', str(total)).replace('@VERSION@', VERSION)
assert 'qwen3' not in page.replace(VERSION, '').replace('qwen35_marks_', '').lower()
(HERE / 'review.html').write_text(page, encoding='utf-8')
print('review.html', len(page), 'bytes,', total, 'sentences')
