import json,urllib.request,os,sys
from concurrent.futures import ThreadPoolExecutor
R=os.path.dirname(os.path.abspath(__file__));H='https://huggingface.co/'
def req(u):return urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'python'}),timeout=60)
def get(j):
    u,p=j;p=os.path.join(R,p)
    if os.path.exists(p):return
    os.makedirs(os.path.dirname(p),exist_ok=True)
    for t in range(4):
        try:
            with req(u) as r,open(p+'.part','wb') as f:
                n=int(r.headers.get('Content-Length') or 0);g=0
                while b:=r.read(1<<20):f.write(b);g+=len(b)
            assert not n or g==n,(g,n)
            os.replace(p+'.part',p);print('ok',p[len(R)+1:],round(g/1e6,1),flush=True);return
        except Exception as e:print('retry',u,repr(e),flush=True)
    print('FAILED',u,flush=True)
v=json.load(req(H+'rhasspy/piper-voices/resolve/main/voices.json'));J=[]
for k,d in v.items():
    if k[:5] in('ru_RU','kk_KZ'):
        J+=[(H+'rhasspy/piper-voices/resolve/main/'+f,'voices/'+f.rsplit('/',1)[1] if 'MODEL_CARD' not in f else f'voices/{k}.MODEL_CARD') for f in d['files']]
J+=[('https://models.silero.ai/models/tts/ru/v5_ru.pt','voices/silero_v5_ru.pt'),
(H+'datasets/davidscripka/openwakeword_features/resolve/main/validation_set_features.npy','dl/validation_set_features.npy')]
F=H+'datasets/google/fleurs/resolve/main/data/'
J+=[(F+f'ru_ru/audio/{s}.tar.gz',f'dl/ru_{s}.tar.gz') for s in('dev','test','train')]+[(F+'kk_kz/audio/dev.tar.gz','dl/kk_dev.tar.gz')]
D='datasets/davidscripka/MIT_environmental_impulse_responses'
t=json.load(req(H+'api/'+D))
J+=[(H+D+'/resolve/main/'+s['rfilename'],'dl/rir/'+s['rfilename'].rsplit('/',1)[-1]) for s in t['siblings'] if s['rfilename'].endswith('.wav')]
print(len(J),'files',flush=True)
with ThreadPoolExecutor(6) as p:list(p.map(get,J))
print('done')
