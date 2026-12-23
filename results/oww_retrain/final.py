from exp4 import *
import json,hashlib
LG88=float(np.log(.88/.12))
class Final(nn.Module):
    "logit shifted so that the app's unchanged 0.88 is the chosen operating point"
    def __init__(s,e,th):super().__init__();s.e=e;s.th=float(th)
    def logit(s,x):return s.e.logit(x)-s.th+LG88
    def forward(s,embeddings):return torch.sigmoid(s.logit(embeddings))
def delays(s,th):
    d=[]
    k=np.where((EM[:,0]!='near')&np.isin(EM[:,2],['0','2']))[0]
    for i in k:
        p=s['ev'][i];h=np.where(p>=th)[0]
        if len(h):d.append((h[0]+1)*80-(len(p)*80-1300)) # ms after the phrase end (+-80)
    return np.percentile(d,[5,25,50,75,95]).round()
if __name__=='__main__':
    o=sc(old_model());print('OLD delay ms p5..p95',delays(o,.88))
    ms=[train([1,2,3,4,5,6],log=False,seed=1000+q,steps=5000,**K) for q in(1,2,3)];e=Ens(ms).eval();s=sc(logit(e))
    for r in(.5,1,2):print('rate',r,'thr',thr(s,r))
    f=Final(e,thr(s,1)).eval();s=sc(lambda w:f(w)[:,0].cpu().numpy());th=.88
    print('NEW delay',delays(s,th))
    out={}
    for n,q in(('old',o),('new',s)):
        out[n]={'held_voices_clean':rec(q,th,'held',[0]),'held_voices_noisy':rec(q,th,'held',[1,2,3,4]),'similar_phrases':rec(q,th,'near'),'false_per_hour_ru_test':fa(q,'ru_test',th),'false_per_hour_general_test':fa(q,'gen_test',th),'false_per_hour_ru_dev':fa(q,'ru_dev',th),'false_per_hour_general_dev':fa(q,'gen_dev',th),'real_in_training_all_conditions':rec(q,th,'real')}
        out[n]={k:round(float(v),3) for k,v in out[n].items()};print(n,out[n])
    json.dump(out,open('data/final.json','w'),indent=1)
    export(f,'hey_navi_new.onnx');print(hashlib.sha256(open('hey_navi_new.onnx','rb').read()).hexdigest(),__import__('os').path.getsize('hey_navi_new.onnx'))
    torch.save([m.state_dict() for m in ms],'data/final_nets.pt')
    pk=np.array([p.max() for p in s['ev']])>=th;import collections
    k=EM[:,0]=='near';c=collections.Counter(EM[k&pk,1]);open('data/near.txt','w',encoding='utf-8').write(str(c.most_common(25)))
