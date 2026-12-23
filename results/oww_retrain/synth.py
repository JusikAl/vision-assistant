"""Synthesize the wake phrase, near phrases and commands. usage: synth.py part nparts"""
import warnings;warnings.filterwarnings('ignore')
import onnxruntime as _o
_I=_o.InferenceSession
def _S(p,sess_options=None,providers=None,**k):
    q=sess_options or _o.SessionOptions();q.intra_op_num_threads=2;q.inter_op_num_threads=1;q.add_session_config_entry('session.intra_op.allow_spinning','0');return _I(p,sess_options=q,providers=['CPUExecutionProvider'])
_o.InferenceSession=_S
import sys,os,glob,numpy as np,soundfile as sf,random
from scipy.signal import resample_poly
sys.stdout.reconfigure(encoding='utf-8')
part,nparts=int(sys.argv[1]),int(sys.argv[2])
FREE=['ru_RU-denis-medium','ru_RU-dmitri-medium','ru_RU-natasha-medium','kk_KZ-raya-x_low','kk_KZ-iseke-x_low']+[f'kk_KZ-issai-high#{i}' for i in range(6)]
HELD=['ru_RU-irina-medium','ru_RU-ruslan-medium']+['silero#'+s for s in('aidar','baya','kseniya','xenia','eugene')]
POS=['Эй, Нави','Эй, Нави!','Эй Нави','Эй Нави!','Эй, Нави.','Эй, Нави?','Эй! Нави!','Эй, Нави,']
NEAR='''Эй, Надя|Эй, навигатор|Эй, Наташа|Эй, Настя|Эй, Давид|Эй, давай|Эй, парни|Эй, Иван|Эй, слушай|Эй, смотри|Эй|Эй, эй|Нави|Навигация|Навигатор включи|Навык|Навигатор|Наверх|На видео|Навести|На виду|Наверное|Нави, стоп|Эй, на велосипеде|Эй, новый|Эй, Навид|Эй, на выход|Эй, наверх|Эй, Дави|Эй, мама|Эй, Рави|Эй, Нуржан|Эй, Нина|Эй, Наиль|Эй, нале́во|Эй, направо|Эй, на вид|Привет, Нави|Окей, Нави|Ой, Наташа|Ей надо|Ей нравится|Ей новую|Ей навстречу|Дай на вид|Гей на вис|Хей, Дэйви|Эй, Сири|Окей, гугл|Привет, Алиса|Эй, Наби|Эй, лови|Эй, ма́ви|Эй, живи|Эй, позови|Всей навигации|Своей на вид|Моей Наде|Этой навигации|Слева стена|Справа человек|Впереди лестница|Впереди машина|Осторожно, ступени|Сегодня хорошая погода|Начало фильма|Добрый день|Мы идём домой|Который час|Сколько стоит'''.split('|')
CMD='Начать|Стоп|Что впереди|Опиши окружение|Прочитай текст|Помощь|Повтори|Где я'.split('|')
rng=random.Random(900+part)
voices=[(v,'free') for v in FREE]+[(v,'held') for v in HELD]
cache={}
def tts(v,t):
    if v.startswith('silero'):
        import torch
        if 'si' not in cache:
            torch.set_num_threads(2);cache['si']=torch.package.PackageImporter('voices/silero_v5_ru.pt').load_pickle('tts_models','model')
        r=rng.choice(['x-slow','slow','medium','medium','fast','x-fast']) if len(t)<14 else rng.choice(['slow','medium','fast'])
        q=rng.choice(['low','medium','medium','high'])
        t=t.replace('Нави','Н+ави') if t in POS else t
        s=f'<speak><prosody rate="{r}" pitch="{q}">{t}</prosody></speak>'
        a=cache['si'].apply_tts(ssml_text=s,speaker=v.split('#')[1],sample_rate=24000).numpy();return a,24000
    from piper import PiperVoice,SynthesisConfig
    n,_,s=v.partition('#')
    if n not in cache:cache[n]=PiperVoice.load(f'voices/{n}.onnx')
    if n[:2]=='kk':t=t.replace('Нави','Наві')
    c=SynthesisConfig(speaker_id=int(s) if s else None,length_scale=rng.uniform(.7,1.45),noise_scale=rng.uniform(.4,1.),noise_w_scale=rng.uniform(.5,1.2))
    return np.concatenate([x.audio_float_array for x in cache[n].synthesize(t,syn_config=c)]),cache[n].config.sample_rate
def trim(a):
    m=np.abs(a).max()
    if m<1e-3:return a[:0]
    h=160;e=np.array([np.sqrt(np.mean(a[i:i+h]**2)) for i in range(0,len(a)-h,h)]);k=np.where(e>e.max()*.03)[0]
    return a[max(0,k[0]*h-160):(k[-1]+2)*h]
n=0;bad=0
for vi,(v,g) in enumerate(voices):
    if vi%nparts!=part:continue
    jobs=[('pos',i,POS[i%len(POS)]) for i in range(500 if g=='free' else 120)]
    jobs+=[('near',i,NEAR[i%len(NEAR)]) for i in range(len(NEAR)*(5 if g=='free' else 2))]
    jobs+=[('cmd',i,CMD[i%len(CMD)]) for i in range(len(CMD)*(5 if g=='free' else 2))]
    d=f'data/{g}/'+v.replace('#','_');[os.makedirs(f'{d}/{k}',exist_ok=True) for k in('pos','near','cmd')]
    for k,i,t in jobs:
        if os.path.exists(f'{d}/{k}/{i:04d}.wav'):continue
        try:a,sr=tts(v,t)
        except Exception as e:
            bad+=1
            if bad<4:print('ERR',v,t,repr(e)[:200],flush=True)
            continue
        # speaker variation: resampling shifts pitch and formants
        f=rng.choice([100,100,88,92,96,105,110,115]) if g=='free' else 100
        a=trim(resample_poly(a,1600,int(sr*f/1000)).astype('f4'))
        if len(a)<3000:bad+=1;continue
        sf.write(f'{d}/{k}/{i:04d}.wav',a/np.abs(a).max()*.7,16000,subtype='PCM_16')
        if k=='near':open(f'{d}/near.txt','a',encoding='utf-8').write(f'{i:04d}\t{t}\n')
        n+=1
    print('done',v,n,'bad',bad,flush=True)
