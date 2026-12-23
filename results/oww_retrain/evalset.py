"""Fixed evaluation streams, the same for every model. Saved as features."""
import zipfile,random;from mix import *
def cond(r,x,c):
    x=x.astype('f4')/32768;x=x/(np.abs(x).max()+1e-6)*.5;L=int(1.2*SR)+int(r.integers(0,HOP));y=np.concatenate([np.zeros(L),x,np.zeros(int(1.3*SR))])
    s=rms(x[np.abs(x)>np.abs(x).max()*.05])
    if c!='clean':
        k,db=c;n=len(y)
        if k=='babble':z=sum(speech(r,n) for _ in range(5))
        elif k=='street':
            f=np.fft.rfft(r.normal(size=n));w=np.arange(len(f))+1.;z=np.fft.irfft(f/w**.8,n)*(1+.6*np.sin(2*np.pi*.3*np.arange(n)/SR+r.uniform(0,6)))
        else:z=r.normal(size=n)
        y=y+z/rms(z)*s*10**(-db/20)
    return (np.clip(y,-1,1)*32000).astype('<i2')
C=['clean',('white',20),('street',10),('babble',10),('street',3)]
def job(a):
    i,x,c=a;x=x if isinstance(x,np.ndarray) else rd(x);return mel_of(cond(np.random.default_rng(50000+i),x,c))
if __name__=='__main__':
    J=[];M=[]
    for n in sorted(glob.glob('data/real/*.wav')):
        for ci,c in enumerate(C):
            for k in range(6):J.append((len(J),rd(n),c));M.append(('real',os.path.basename(n)[:-4],ci,1))
    for d in sorted(glob.glob('data/held/*')):
        near=dict(l.rstrip('\n').split('\t') for l in open(d+'/near.txt',encoding='utf-8'))
        for f in sorted(glob.glob(d+'/pos/*.wav'))[:60]:
            for ci,c in enumerate(C):J.append((len(J),f,c));M.append(('held',os.path.basename(d),ci,1))
        for f in sorted(glob.glob(d+'/near/*.wav')):
            if near[os.path.basename(f)[:4]] in DROP:continue
            for ci in(0,2):J.append((len(J),f,C[ci]));M.append(('near',near[os.path.basename(f)[:4]],ci,0))
    G=GpuEmb();E=[];B=[]
    with Pool(6) as P:
        for m in P.imap(job,J,chunksize=16):
            B.append(m)
            if len(B)==64:E+=G(B);B=[]
    if B:E+=G(B)
    np.savez('data/eval.npz',E=np.concatenate(E),L=np.array([len(e) for e in E]),M=np.array([[str(q) for q in m] for m in M]));print(len(J),'eval streams')
