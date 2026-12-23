import sys,json,zipfile;sys.path.insert(0,'D:/Dart/flutter/camera/build/oww_retrain');sys.stdout.reconfigure(encoding='utf-8')
import vosk,numpy as np;from scipy.signal import resample_poly
import os;os.chdir('D:/Dart/flutter/camera/build/oww_retrain')
from mix import PKG,rd
vosk.SetLogLevel(-1);m=vosk.Model(sys.argv[1]);z=zipfile.ZipFile(PKG)
def rec(x,g=None):
    r=vosk.KaldiRecognizer(m,16000,g) if g else vosk.KaldiRecognizer(m,16000);r.SetWords(True);r.AcceptWaveform(np.concatenate([np.zeros(8000,'<i2'),x,np.zeros(12000,'<i2')]).tobytes());return json.loads(r.FinalResult())
G=json.dumps(['эй нави','эй','нави','эй надя','эй навигатор','навигация','[unk]'],ensure_ascii=False)
for n in sorted(z.namelist()):
    if n.endswith('.wav'):
        x=rd(z.read(n));f=x.astype(float);h=160;e=np.array([np.sqrt(np.mean(f[i:i+h]**2)) for i in range(0,len(f)-h,h)]);k=np.where(e>e.max()*.05)[0]
        d=np.abs(np.fft.rfft(f))**2;q=np.fft.rfftfreq(len(f),1/16000)
        a=rec(x);b=rec(x,G);print(n.split('/')[-1][:-4],f'speech {(k[-1]-k[0])*.01:.2f}s peak {np.abs(f).max():.0f} >4kHz {d[q>4000].sum()/d.sum():.4f} | free: {a["text"]} | grammar: {b["text"]}')
import glob,random
random.seed(1)
D=[]
for p in random.sample(glob.glob('data/free/*/pos/*.wav'),300):
    f=rd(p);D.append(len(f)/16000)
print('synthetic durations p5 p50 p95',np.percentile(D,[5,50,95]).round(2))
for d in sorted(glob.glob('data/*/*')):
    if os.path.isdir(d):
        t=[rec(rd(p),G)['text'] for p in sorted(glob.glob(d+'/pos/*.wav'))[:40]];print(d,'grammar эй нави:',sum('нави'==q.split()[-1:][0] if q else 0 for q in t),'/',len(t),[q for q in t if 'нави' not in q][:3])
