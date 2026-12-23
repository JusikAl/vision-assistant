"""Augmented streams -> labelled 16-hop windows."""
import sys,time,json,zipfile,random;from common import *
from scipy.signal import fftconvolve,butter,sosfilt
PKG='oww_prepared.zip'  # archive with the six people's recordings, not in git
DROP={'Эй, Наби','Эй, Рави','Эй, Дави','Эй, ма́ви'}
_g={}
GOOD=sum([json.load(open(p)) for p in sorted(glob.glob('data/good?.json'))],[])
def pool():
    if _g:return _g
    d=np.load('data/ru_train_audio.npz');_g['sp']=np.split(d['A'].astype('f4'),np.cumsum(d['L'])[:-1])
    ir=[]
    for p in glob.glob('dl/rir/*.wav'):
        import soundfile as sf;a,sr=sf.read(p);a=a if a.ndim==1 else a[:,0]
        if sr!=SR:
            from scipy.signal import resample_poly;a=resample_poly(a,SR,sr)
        a=a[max(0,np.abs(a).argmax()-16):][:SR];ir.append(a/np.sqrt((a**2).sum()))
    _g['ir']=ir;return _g
def speech(r,n):
    s=pool()['sp'];x=s[r.integers(len(s))]
    while len(x)<n:x=np.concatenate([x,s[r.integers(len(s))]])
    o=r.integers(len(x)-n+1);y=x[o:o+n];return y/(np.abs(y).max()+1)
def noise(r,n):
    k=r.integers(5)
    if k==4:return sum(speech(r,n) for _ in range(r.integers(3,7)))
    f=np.fft.rfft(r.normal(size=n));w=np.arange(len(f))+1.;f=f/w**[0,.5,1.,.8][k]
    if k==3: # traffic-like: low rumble with slow swells
        y=np.fft.irfft(f,n);return y*(1+.8*np.sin(2*np.pi*r.uniform(.1,.6)*np.arange(n)/SR+r.uniform(0,6)))
    return np.fft.irfft(f,n)
rms=lambda a:np.sqrt(np.mean(a**2)+1e-12)
def fx(r,x,strong=True):
    if r.random()<.55:
        ir=pool()['ir'];h=ir[r.integers(len(ir))];x=fftconvolve(x,h)[:len(x)]
    if r.random()<.3:x=sosfilt(butter(2,[r.uniform(60,300),r.uniform(3000,7500)],'band',fs=SR,output='sos'),x)
    s=rms(x[np.abs(x)>np.abs(x).max()*.05]) if np.abs(x).max()>0 else .01
    if r.random()<.85:
        z=noise(r,len(x));x=x+z/rms(z)*s*10**(-r.uniform(0 if strong else 5,35)/20)
    x=x/(np.abs(x).max()+1e-9)*10**(-r.uniform(0,32)/20)
    if r.random()<.05:x=np.clip(x*2.5,-1,1)
    return (np.clip(x,-1,1)*32000).astype('<i2')
def stream(a):
    """returns (int16 stream, end sample of the phrase or -1)"""
    seed,kind,ph,cmd=a;r=np.random.default_rng(seed)
    x=ph if isinstance(ph,np.ndarray) else rd(ph)
    x=x.astype('f4')/32768;x=x/(np.abs(x).max()+1e-6)*r.uniform(.4,1)
    if r.random()<.7:   # another speaker/pace: shifts pitch and formants
        q=r.uniform(.88,1.14);x=np.interp(np.arange(0,len(x)-1,q),np.arange(len(x)),x).astype('f4')
    L=int(r.uniform(.3,2.6)*SR);pre=np.zeros(L)
    if r.random()<.45:
        g=int(r.uniform(.05,.8)*SR);n=max(0,L-g);pre[:n]=speech(r,n)*r.uniform(.2,.9) if n else 0
    post=np.zeros(int(1.4*SR));k=r.random()
    if k<.35 and cmd:
        c=rd(cmd).astype('f4')/32768;g=int(r.uniform(.03,.6)*SR);c=c[:max(0,len(post)-g)];post[g:g+len(c)]=c*r.uniform(.6,1)
    elif k<.6:
        g=int(r.uniform(.1,.8)*SR);post[g:]=speech(r,len(post)-g)*r.uniform(.2,.8)
    y=fx(r,np.concatenate([pre,x,post]))
    return y,(L+len(x) if kind=='pos' else -1)
def work(a):
    y,e=stream(a);return mel_of(y),e
def jobs(split):
    J=[];r=random.Random(7 if split=='free' else 8);s=0
    for d in sorted(glob.glob(f'data/{split}/*')):
        cm=sorted(glob.glob(d+'/cmd/*.wav'));near=dict(l.rstrip('\n').split('\t') for l in open(d+'/near.txt',encoding='utf-8'))
        G_=[p for p in GOOD if p.replace(chr(92),'/').startswith(d.replace(chr(92),'/')+'/')];T=(2200 if 'ru_RU' in d else 1100) if split=='free' else len(G_)
        for i in range(T):J.append(['pos',G_[i%len(G_)],r.choice(cm),0])
        for f in sorted(glob.glob(d+'/near/*.wav')):
            if near[os.path.basename(f)[:4]] in DROP:continue
            for _ in range(3 if split=='free' else 1):J.append(['near',f,r.choice(cm),0])
        for f in cm:
            for _ in range(2 if split=='free' else 1):J.append(['cmd',f,r.choice(cm),0])
    r.shuffle(J);return J
def run(P,G,J,name,base):
    t=time.time();W=[];Y=[];S=[];M=[];Z=[]
    sil=G.se.cpu().numpy()
    def flush():
        for E,(e,sp,k) in zip(G(M),Z):
            w=win(E,sil);h=np.arange(len(E));keep=h%2==0;y=np.zeros(len(E),'i1')
            if k=='pos':
                c=-(-e//HOP)-1        # hop that contains the end of the phrase
                y[(h>=c)&(h<=c+4)]=1;keep=(y==1)|((h<=c-5)&(h%4==0))|((h>=c+16)&(h%4==0))
            W.append(w[keep].copy());Y.append(y[keep]);S.append(np.full(keep.sum(),sp,'i1'))
        M.clear();Z.clear()
    A=[(base+i,k,f,c) for i,(k,f,c,_) in enumerate(J)]
    for (m,e),(k,_,_,sp) in zip(P.imap(work,A,chunksize=16),J):
        M.append(m);Z.append((e,sp,k))
        if len(M)==64:flush()
    if M:flush()
    W=np.concatenate(W);Y=np.concatenate(Y);np.savez(f'data/w_{name}.npz',W=W,Y=Y,S=np.concatenate(S))
    print(name,len(J),'streams',W.shape,'pos',int(Y.sum()),round(time.time()-t),'s',flush=True)
if __name__=='__main__':
    G=GpuEmb()
    with Pool(8) as P:
        R=[];cm=sorted(glob.glob('data/free/*/cmd/*.wav'))
        for n in sorted(glob.glob('data/real/*.wav')):
            for i in range(200):R.append(['pos',rd(n),cm[(i*37)%len(cm)],int(n.split('dataset_')[1][0])])
        random.Random(1).shuffle(R);run(P,G,R,'real',10**6)
        run(P,G,jobs('free'),'free',3*10**6)
        # pure noise and noisy speech
        N=[['near',np.zeros(int(SR*2),'<i2')+1,None,0] for _ in range(3000)];run(P,G,N,'noise',4*10**6)
