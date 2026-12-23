import tarfile,io,wave,glob,os,numpy as np,torch
from multiprocessing import Pool
from feats import Feats,SIL
SR=16000;HOP=1280
_f=None
def mel_of(x):
    """int16 -> mel, 8 frames per hop"""
    global _f
    if _f is None:_f=Feats(1)
    return _f.mel(x).astype('f4')
def rd(b):
    w=wave.open(io.BytesIO(b) if isinstance(b,bytes) else b)
    assert w.getframerate()==SR and w.getnchannels()==1,(w.getframerate(),w.getnchannels())
    a=w.readframes(w.getnframes());assert w.getsampwidth()==2;return np.frombuffer(a,'<i2')
class GpuEmb:
    def __init__(s):
        from gpu import Emb
        s.e=Emb();f=Feats(1);s.sil=torch.tensor(np.repeat(SIL(f),10,0).reshape(-1,32)).cuda()[-76:]
        s.se=s.e(s.sil[None,:,:,None])
    @torch.inference_mode()
    def __call__(s,mels):
        out=[];buf=[];n=0
        for m in mels:
            t=torch.cat([s.sil[-68:],torch.tensor(m).cuda()]);buf.append(t.unfold(0,76,8).permute(0,2,1));out.append(len(m)//8)
        X=torch.cat(buf)[...,None];E=torch.cat([s.e(X[i:i+384]) for i in range(0,len(X),384)]).half().cpu().numpy()
        return np.split(E,np.cumsum(out)[:-1])
def win(E,sil):
    p=np.concatenate([np.repeat(sil,15,0).astype('f2'),E]);return np.lib.stride_tricks.sliding_window_view(p,16,axis=0).transpose(0,2,1)
