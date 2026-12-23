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

import json,vosk
vosk.SetLogLevel(-1);VM=vosk.Model('D:/Dart/flutter/camera/android/app/src/main/assets/vosk-model-small-ru-0.22')
GR=json.dumps(['эй нави','эй','нави','эй надя','надя','эй навигатор','навигация','[unk]'],ensure_ascii=False)
def stt(x):
    r=vosk.KaldiRecognizer(VM,16000,GR);r.AcceptWaveform(np.concatenate([np.zeros(8000,'<i2'),(x*22000).astype('<i2'),np.zeros(12000,'<i2')]).tobytes());return json.loads(r.FinalResult())['text']
good=[]
for vi,(v,g) in enumerate([x for x in voices]):
    if vi%nparts!=part:continue
    d=f'data/{g}/'+v.replace('#','_');k0=len(good);old=sorted(glob.glob(d+'/pos/*.wav'))
    for p in old:
        if stt(sf.read(p,dtype='float32')[0]/.7)=='эй нави':good.append(p)
    k1=len(good);os.makedirs(d+'/pos2',exist_ok=True);kk=v[:2]=='kk'
    N=0 if g=='held' else 300 if 'issai' in v else 500
    for i in range(N):
        a1,a2=(('[[ˈej!]]' if kk else 'Эй!'),(rng.choice(['[[nˈɑvi!]]','[[nˈɑwi!]]']) if kk else rng.choice(['Нави!','Нави','Нави?'])))
        f=rng.choice([100,100,90,95,105,112])
        if kk and i%2:
            a,sr=tts(v,rng.choice(['[[ˈej, nˈɑvi]]','[[ˈej, nˈɑwi]]','[[ˈej nˈɑwi]]','[[ˈej nˈɑvi!]]']));a=trim(resample_poly(a,1600,int(sr*f/1000)).astype('f4'))
        else:
            x,sr=tts(v,a1);y,sr=tts(v,a2);x,y=[trim(resample_poly(q,1600,int(sr*f/1000)).astype('f4')) for q in(x,y)]
            if len(x)<800 or len(y)<1500:continue
            x=x/np.abs(x).max()*rng.uniform(.5,1);y=y/np.abs(y).max();a=np.concatenate([x,np.zeros(int(16000*rng.choice([0,0,.05,.1,.2,.3,.45])),'f4'),y])
        if len(a)<4000 or len(a)>16000*1.75:continue
        a=a/np.abs(a).max();p=f'{d}/pos2/{i:04d}.wav'
        if stt(a)=='эй нави':sf.write(p,a*.7,16000,subtype='PCM_16');good.append(p)
    print(v,'old kept',k1-k0,'/',len(old),'new kept',len(good)-k1,'/',N,flush=True)
json.dump(good,open(f'data/good{part}.json','w'))
