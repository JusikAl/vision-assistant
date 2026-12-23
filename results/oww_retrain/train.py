import sys,time,json,numpy as np,torch,torch.nn as nn,torch.nn.functional as F
torch.backends.cudnn.allow_tf32=False
D='cuda'
class Net(nn.Module):
    def __init__(s,mu,sd,h=64,p=.3):
        super().__init__();s.register_buffer('mu',mu);s.register_buffer('sd',sd)
        s.a=nn.Linear(1536,h);s.n1=nn.LayerNorm(h);s.b=nn.Linear(h,h);s.n2=nn.LayerNorm(h);s.c=nn.Linear(h,1);s.p=nn.Dropout(p)
    def logit(s,x):
        x=((x-s.mu)/s.sd).flatten(1);x=s.p(F.relu(s.n1(s.a(s.p(x)))));x=s.p(F.relu(s.n2(s.b(x))));return s.c(x)
    def forward(s,embeddings):return torch.sigmoid(s.logit(embeddings))
def gen_split(part):
    V=np.load('dl/validation_set_features.npy').reshape(-1,96);B=[V[i:i+6000] for i in range(0,len(V),6000)]
    B=[b for i,b in enumerate(B) if (i%4) in dict(train=(0,1),dev=(2,),test=(3,))[part]]
    return dict(E=np.concatenate(B).astype('f2'),L=np.array([len(b) for b in B]))
class Speech:
    """all windows of long feature tracks, gathered lazily on the GPU"""
    def __init__(s,names):
        E=[];I=[];o=0
        for n in names:
            d=gen_split(n[4:]) if n.startswith('gen_') else np.load(f'data/{n}.npz');E.append(d['E'])
            for l in d['L']:
                if l>=16:I.append(np.arange(o,o+l-15))
                o+=l
        s.E=torch.tensor(np.concatenate(E)).to(D);s.I=torch.tensor(np.concatenate(I)).to(D);s.k=torch.arange(16,device=D)
    def get(s,i):return s.E[s.I[i][:,None]+s.k].float()
@torch.inference_mode()
def score(m,get,n,b=16384):
    m.eval();return torch.cat([m.logit(get(torch.arange(i,min(n,i+b),device=D)))[:,0] for i in range(0,n,b)])
def load(n):
    d=np.load(f'data/w_{n}.npz');return d['W'],d['Y'],d['S']
def train(real_speakers,seed=1,steps=9000,voices=('free',),log=True,negw=1.,h=64,p=.3,sig=0.,mix=0.,wd=.02,rshare=.25):
    torch.manual_seed(seed);W=[];Y=[]
    for n in (*voices,'noise'):
        w,y,_=load(n);W.append(w);Y.append(y)
    W=torch.tensor(np.concatenate(W)).to(D);Y=torch.tensor(np.concatenate(Y)).to(D)  # half precision on the GPU
    pi=(Y==1).nonzero()[:,0];ni=(Y==0).nonzero()[:,0];S=Speech(['ru_train','kk_dev','gen_train'])
    rp=rn=None
    if real_speakers:
        w,y,s=load('real');k=np.isin(s,real_speakers);RW=torch.tensor(w[k]).to(D);ry=torch.tensor(y[k]).to(D);rp=(ry==1).nonzero()[:,0];rn=(ry==0).nonzero()[:,0]
    x=S.get(torch.randint(len(S.I),(20000,),device=D));mu=x.mean((0,1));sd=x.std((0,1))
    m=Net(mu,sd,h,p).to(D);o=torch.optim.AdamW(m.parameters(),1e-3,weight_decay=wd);sch=torch.optim.lr_scheduler.OneCycleLR(o,2e-3,steps,pct_start=.1)
    hs=hn=None;R=lambda i,k:i[torch.randint(len(i),(k,),device=D)];t=time.time()
    for st in range(steps):
        if st and st%1500==0: # hard negative mining over all negatives
            q=score(m,S.get,len(S.I));hs=q.topk(20000).indices;q2=score(m,lambda i:W[ni[i]].float(),len(ni));hn=ni[q2.topk(20000).indices]
            if log:print(st,'loss',round(l.item(),4),'speech windows >.5:',int((q>0).sum()),'near >.5:',int((q2>0).sum()),round(time.time()-t),'s',flush=True)
        m.train();P=[W[R(pi,512-int(512*rshare) if rp is not None else 512)].float()]
        if rp is not None:P.append(RW[R(rp,int(512*rshare))].float())
        N=[S.get(torch.randint(len(S.I),(768,),device=D)),W[R(ni,512)].float()]
        if hs is not None:N+=[S.get(R(hs,384)),W[R(hn,384)].float()]
        if rn is not None:N.append(RW[R(rn,64)].float())
        P=torch.cat(P);N=torch.cat(N);
        if sig:P=P+torch.randn_like(P)*m.sd*sig*torch.rand(len(P),1,1,device=D);N=N+torch.randn_like(N)*m.sd*sig*torch.rand(len(N),1,1,device=D)
        if mix:
            a=torch.rand(len(P),1,1,device=D)*mix;P=P*(1-a)+N[torch.randint(len(N),(len(P),),device=D)]*a   # feature-level interference, label stays positive
        g=m.logit(torch.cat([P,N]))[:,0]
        l=F.binary_cross_entropy_with_logits(g[:len(P)],torch.full((len(P),),.98,device=D))+negw*F.binary_cross_entropy_with_logits(g[len(P):],torch.full((len(N),),.002,device=D))
        o.zero_grad();l.backward();o.step();sch.step()
    m.eval();return m
def export(m,p):
    torch.onnx.export(m.cpu().eval(),(torch.zeros(1,16,96),),p,input_names=['embeddings'],output_names=['probability'],opset_version=17,dynamo=False);m.to(D)
def hits(p,th):
    n=0;c=0
    for v in p:
        if c:c-=1
        elif v>=th:n+=1;c=19
    return n
def tracks(name):
    d=np.load(f'data/{name}.npz');return d['E'],d['L']
sil=np.load('data/sil.npy') if __import__('os').path.exists('data/sil.npy') else None
@torch.inference_mode()
def run(f,E,L):
    """f: windows tensor -> probabilities; per-track score lists"""
    out=[];X=[];K=[]
    def fl():
        w=torch.tensor(np.concatenate(X)).to(D).float();out.extend(np.split(f(w),np.cumsum(K)[:-1]));X.clear();K.clear()
    for e in np.split(E,np.cumsum(L)[:-1]):
        p=np.concatenate([np.repeat(sil,15,0).astype('f2'),e]);X.append(np.lib.stride_tricks.sliding_window_view(p,16,axis=0).transpose(0,2,1));K.append(len(e))
        if sum(K)>16000:fl()
    if K:fl()
    return out
def old_model():
    import onnx;from onnx import numpy_helper as nh
    import onnxruntime as ort;s=ort.InferenceSession('D:/Dart/flutter/camera/assets/models/openwakeword/hey_navi.onnx',providers=['CPUExecutionProvider'])
    def f(w):
        w=w.cpu().numpy();return np.array([s.run(None,{'embeddings':w[i:i+1]})[0][0,0] for i in range(len(w))])
    return f
def new_model(m):return lambda w:m(w)[:,0].cpu().numpy()
