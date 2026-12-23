import sys,os,json;sys.path.insert(0,'D:/Dart/flutter/camera/build/oww_retrain');sys.stdout.reconfigure(encoding='utf-8');os.chdir('D:/Dart/flutter/camera/build/oww_retrain')
import vosk,numpy as np,soundfile as sf,glob;from scipy.signal import resample_poly
vosk.SetLogLevel(-1);m=vosk.Model('D:/Dart/flutter/camera/android/app/src/main/assets/vosk-model-small-ru-0.22')
G=json.dumps(['эй','нави','[unk]'],ensure_ascii=False)
for p in sorted(glob.glob('D:/Университет/дипломка/oww_train/dataset_*/*.ogg')):
    x,sr=sf.read(p,dtype='float32');x=x if x.ndim==1 else x.mean(1);x=resample_poly(x,16000,sr);y=(np.clip(x,-1,1)*32767).astype('<i2')
    r=vosk.KaldiRecognizer(m,16000,G);r.SetWords(True);W=[]
    z=np.concatenate([np.zeros(8000,'<i2'),y,np.zeros(16000,'<i2')])
    for i in range(0,len(z),4000):
        if r.AcceptWaveform(z[i:i+4000].tobytes()):W+=json.loads(r.Result()).get('result',[])
    W+=json.loads(r.FinalResult()).get('result',[])
    h=320;e=np.array([np.sqrt(np.mean(x[i:i+h]**2)) for i in range(0,len(x)-h,h)]);a=e>e.max()*.06;seg=[];
    for i,v in enumerate(a):
        if v:
            if seg and i-seg[-1][1]<=3:seg[-1][1]=i
            else:seg.append([i,i])
    print(p.replace(chr(92),'/')[-19:],f'{len(x)/16000:.1f}s','words',[(w['word'],round(w['start']-.5,2),round(w['end']-.5,2),round(w['conf'],2)) for w in W],'sound',[(round(s*.02,2),round((t+1)*.02,2)) for s,t in seg if t-s>=3])
