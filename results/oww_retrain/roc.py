"""Fast evaluation: recall at matched false-activation rates."""
from train import *
EV=np.load('data/eval.npz');EM=EV['M'];CN=['clean','white20','street10','babble10','street3']
class Track:
    def __init__(s,E,L):
        P=[];I=[];o=0
        for e in np.split(E,np.cumsum(L)[:-1]):
            P+=[np.repeat(sil,15,0).astype('f2'),e];I.append(np.arange(o,o+len(e)));o+=15+len(e)
        s.E=torch.tensor(np.concatenate(P)).to(D);s.I=torch.tensor(np.concatenate(I)).to(D);s.L=L;s.k=torch.arange(16,device=D)
    def get(s,i):return s.E[s.I[i][:,None]+s.k].float()
    def split(s,x):return np.split(x,np.cumsum(s.L)[:-1])
T={'ev':Track(EV['E'],EV['L'])}
for n in('ru_dev','ru_test'):T[n]=Track(*tracks(n))
for p in('dev','test'):
    d=gen_split(p);T['gen_'+p]=Track(d['E'],d['L'])
H={k:t.L.sum()*.08/3600 for k,t in T.items()}
@torch.inference_mode()
def sc(f):return {k:t.split(np.concatenate([f(t.get(torch.arange(i,min(len(t.I),i+16384),device=D))) for i in range(0,len(t.I),16384)])) for k,t in T.items()}
def logit(m):return lambda w:m.logit(w)[:,0].cpu().numpy()
def peaks(ps):
    "greedy event peaks (cooldown-separated), enough to rank thresholds"
    o=[]
    for p in ps:
        p=p.copy()
        while True:
            i=p.argmax()
            if p[i]<=-1e8:break
            o.append(p[i]);p[max(0,i-19):i+20]=-1e9
            if len(o)>200000:break
    return np.sort(o)[::-1]
def thr(s,rate,sets=('ru_dev','gen_dev')):
    h=sum(H[k] for k in sets);q=peaks([p for k in sets for p in s[k]]);n=int(rate*h);return (q[n]+q[n-1])/2 if n else q[0]+1e-6
def fa(s,k,th):return sum(hits(p,th) for p in s[k])/H[k]
def rec(s,th,g,c=None,sp=None):
    pk=np.array([p.max() for p in s['ev']])>=th;k=EM[:,0]==g
    if c is not None:k&=np.isin(EM[:,2],[str(q) for q in c])
    if sp:k&=np.array([m[8:9] in sp for m in EM[:,1]])
    return pk[k].mean()
