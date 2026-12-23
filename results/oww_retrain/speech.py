import sys,time;from common import *
def items(p):
    with tarfile.open(p) as t:
        for m in t:
            if m.name.endswith('.wav'):yield t.extractfile(m).read()
def work(b):
    import soundfile as sf;x,sr=sf.read(io.BytesIO(b),dtype='float32');assert sr==SR and x.ndim==1
    x=(np.clip(x,-1,1)*32767).astype('<i2')
    return x,mel_of(x)
if __name__=='__main__':
    G=GpuEmb();np.save('data/sil.npy',G.se.cpu().numpy())
    with Pool(6) as P:
        for s in('ru_dev','ru_test','kk_dev','ru_train'):
            t=time.time();E=[];A=[];B=[];k=0
            for x,m in P.imap(work,items(f'dl/{s}.tar.gz'),chunksize=8):
                B.append(m);k+=1
                if len(A)<(900 if s=='ru_train' else 200):A.append(x)
                if len(B)==24:E+=G(B);B=[]
            if B:E+=G(B)
            L=np.array([len(e) for e in E]);np.savez(f'data/{s}.npz',E=np.concatenate(E),L=L)
            np.savez(f'data/{s}_audio.npz',A=np.concatenate(A),L=np.array([len(a) for a in A]))
            print(s,k,'clips',round(L.sum()*.08/3600,2),'h in',round(time.time()-t),'s',flush=True)
