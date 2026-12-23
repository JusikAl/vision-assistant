"""Streaming-equivalent features: one 96-vector per 1280-sample hop, as in OpenWakeWordEngine.kt."""
import numpy as np,onnxruntime as ort
R='D:/Dart/flutter/camera/assets/models/openwakeword/'
def sess(n,t):
    o=ort.SessionOptions();o.intra_op_num_threads=t;o.inter_op_num_threads=1
    return ort.InferenceSession(R+n if '/' not in n else n,o,providers=['CPUExecutionProvider'])
class Feats:
    def __init__(s,threads=2,batch=256):
        s.m=sess('melspectrogram.onnx',1);s.e=sess('embedding_model.onnx',threads);s.b=batch
        s.mi=s.m.get_inputs()[0].name;s.ei=s.e.get_inputs()[0].name
    def mel(s,x):
        n=len(x)//1280;x=np.concatenate([np.zeros(480,'f4'),x[:n*1280].astype('f4')]);out=[]
        for i in range(n):out.append(s.m.run(None,{s.mi:x[i*1280:i*1280+1760][None]})[0].reshape(-1,32))
        return np.concatenate(out)/10+2
    def emb(s,mels):
        """list of mel arrays; pads the past with silence like the phone's warm-up"""
        W=[];L=[]
        for m in mels:
            n=len(m)//8;p=np.concatenate([np.repeat(SIL(s),76//8+2,0).reshape(-1,32)[-76:],m]) # history = silence
            end=len(p)-8*np.arange(n-1,-1,-1);W+=[p[e-76:e] for e in end];L.append(n)
        W=np.stack(W)[...,None].astype('f4')
        E=np.concatenate([s.e.run(None,{s.ei:W[i:i+s.b]})[0].reshape(-1,96) for i in range(0,len(W),s.b)])
        return np.split(E,np.cumsum(L)[:-1])
    def __call__(s,xs):return s.emb([s.mel(x) for x in xs])
_s=None
def SIL(f):
    global _s
    if _s is None:_s=(f.m.run(None,{f.mi:np.zeros((1,1760),'f4')})[0].reshape(1,-1,32)/10+2)
    return _s
_e=None
def windows(f,E):
    """16-hop windows, silence embeddings before the start; one window per hop"""
    global _e
    if _e is None:_e=f.emb([np.repeat(SIL(f),20,0).reshape(-1,32)])[0][-1:]
    p=np.concatenate([np.repeat(_e,15,0),E]);return np.lib.stride_tricks.sliding_window_view(p,16,axis=0).transpose(0,2,1)
