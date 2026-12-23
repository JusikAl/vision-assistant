import soundfile as sf,numpy as np,os;from scipy.signal import resample_poly
S={'1/wave1':[(.4,1.4)],'1/wave2':[(0,.93)],'1/wave3':[(0,.8)],'2/wave1':[(.26,1.28),(2.64,3.7),(5.28,6.26)],'3/wave1':[(.26,1.2),(1.42,2.32)],'4/wave1':[(.4,1.8),(5.57,7.)],'5/wave1':[(.17,.95)],'5/wave2':[(.44,1.68)],'5/wave3':[(.47,1.2)],'6/wave1':[(.58,1.4)],'6/wave2':[(.6,1.7)],'6/wave3':[(.64,2.05)]}
os.makedirs('data/real',exist_ok=True);n=0
for k,v in S.items():
    x,sr=sf.read(f'D:/Университет/дипломка/oww_train/dataset_{k}.ogg',dtype='float32');x=x if x.ndim==1 else x.mean(1);x=resample_poly(x,16000,sr)
    for a,b in v:sf.write(f'data/real/dataset_{k[0]}_{k[2:]}_{int(a*100)}.wav',x[int(a*16000):int(b*16000)],16000,subtype='PCM_16');n+=1
print(n,'phrases')
