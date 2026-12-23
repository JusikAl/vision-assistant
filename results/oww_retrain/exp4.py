from exp3 import *
K=dict(p=.4,sig=.3,mix=.2,wd=.05,rshare=.4)
class Ens(nn.Module):
    def __init__(s,ms):super().__init__();s.m=nn.ModuleList(ms)
    def logit(s,x):return sum(m.logit(x) for m in s.m)/len(s.m)
    def forward(s,embeddings):return torch.sigmoid(s.logit(embeddings))
def report(name,A):  # A: list over speakers of scores
    for r in(.5,1,2):
        v=[]
        for sp,s in enumerate(A,1):
            th=thr(s,r);v.append([rec(s,th,'real',[0],str(sp)),rec(s,th,'real',[1,2],str(sp)),rec(s,th,'real',[3,4],str(sp)),rec(s,th,'held',[0]),rec(s,th,'held',[1,2,3,4]),rec(s,th,'near'),fa(s,'ru_test',th),fa(s,'gen_test',th),th])
        v=np.array(v);print(f'{name} FA {r}/h: unseen real clean {W@v[:,0]:.2f} light {W@v[:,1]:.2f} hard {W@v[:,2]:.2f} | spk clean',v[:,0],'light',v[:,1],'| held',v[:,3:5].mean(0),'near',v[:,5].mean().round(3),'| test fa',v[:,6:8].mean(0),'thr',v[:,8],flush=True)
if __name__=='__main__':
    S1=[];S3=[]
    for sp in range(1,7):
        ms=[train([q for q in range(1,7) if q!=sp],log=False,seed=100*sd+sp,steps=5000,**K) for sd in(1,2,3)]
        S1.append(sc(logit(ms[0])));e=Ens(ms).eval();S3.append(sc(logit(e)));torch.save(e.state_dict(),f'data/ens_loso{sp}.pt')
        if sp==6:
            s=S3[-1];pk=np.array([p.max() for p in s['ev']]);th=thr(s,1)
            for n in np.unique(EM[EM[:,0]=='real',1]):
                if n[8]=='6':print(n,'logit clean/white/street/babble/street3',[pk[(EM[:,1]==n)&(EM[:,2]==str(c))].mean().round(1) for c in range(5)],'thr',round(float(th),1))
            for v in np.unique(EM[EM[:,0]=='held',1]):print(v,'recall',(pk[(EM[:,1]==v)]>=th).mean().round(2))
    report('single',S1);report('ens3',S3)
