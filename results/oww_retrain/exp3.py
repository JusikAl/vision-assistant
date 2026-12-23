from roc import *
import sys;np.set_printoptions(precision=2,suppress=True)
W=np.array([3,3,2,2,3,3])/16
def row(S,th):  # S: list of (scores, held-out speakers)
    return
def loso(name,seeds=(1,),**k):
    t=time.time();Rk={r:[] for r in(.5,1,2,4)}
    for sp in range(1,7):
        for sd in seeds:
            m=train([q for q in range(1,7) if q!=sp],log=False,seed=sd*10+sp,**k);s=sc(logit(m))
            for r in Rk:
                th=thr(s,r);Rk[r].append([rec(s,th,'real',[0],str(sp)),rec(s,th,'real',[1,2],str(sp)),rec(s,th,'real',[3,4],str(sp)),rec(s,th,'held',[0]),rec(s,th,'held',[1,2,3,4]),rec(s,th,'near'),fa(s,'ru_test',th),fa(s,'gen_test',th)])
    print(name,round(time.time()-t),'s')
    for r,v in Rk.items():
        v=np.array(v).reshape(6,len(seeds),-1).mean(1);print(f'  FA {r}/h dev: unseen real clean {W@v[:,0]:.2f} light {W@v[:,1]:.2f} hard {W@v[:,2]:.2f} | by speaker clean',v[:,0],'| held',v[:,3:5].mean(0),'near',v[:,5].mean().round(3),'| test fa ru,gen',v[:,6:].mean(0),flush=True)
if __name__=='__main__':
    s=sc(old_model())
    for r in(.5,1,2,4):
        th=thr(s,r);print(f'OLD FA {r}/h thr {th:.3f} spk6 clean/light/hard',rec(s,th,'real',[0],'6'),rec(s,th,'real',[1,2],'6'),rec(s,th,'real',[3,4],'6'),'spk5',rec(s,th,'real',[0],'5'),'held',rec(s,th,'held',[0]).round(2),rec(s,th,'held',[1,2,3,4]).round(2),'near',rec(s,th,'near').round(3),'test fa',round(fa(s,'ru_test',th),2),round(fa(s,'gen_test',th),2),flush=True)
    C=dict(base={},reg=dict(p=.5,sig=.5,mix=.4,wd=.1),negw03=dict(negw=.3))
    C.update(mid=dict(p=.4,sig=.3,mix=.2,wd=.05),real40=dict(p=.4,sig=.3,mix=.2,wd=.05,rshare=.4))
    for k in(sys.argv[1:] or C):loso(k,steps=5000,**C[k])
