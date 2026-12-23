"""embedding_model.onnx executed by torch on the GPU."""
import onnx,torch,numpy as np,torch.nn.functional as F
from onnx import numpy_helper as nh
torch.backends.cudnn.allow_tf32=False;torch.backends.cuda.matmul.allow_tf32=False
class Emb:
    def __init__(s,p='D:/Dart/flutter/camera/assets/models/openwakeword/embedding_model.onnx',dev='cuda'):
        g=onnx.load(p).graph;s.g=g;s.d=dev
        s.c={i.name:torch.tensor(nh.to_array(i).copy()).to(dev) for i in g.initializer};s.inp=[i.name for i in g.input if i.name not in s.c][0]
        s.n=[(n.op_type,list(n.input),list(n.output),{a.name:onnx.helper.get_attribute_value(a) for a in n.attribute}) for n in g.node]
    @torch.inference_mode()
    def __call__(s,x):
        v=dict(s.c);v[s.inp]=x
        for op,i,o,a in s.n:
            q=[v[k] if k else None for k in i]
            if op in('Conv','MaxPool'):
                p=list(a.get('pads',[0]*4));assert a.get('auto_pad',b'NOTSET') in(b'NOTSET',b'VALID'),a
                y=q[0]
                if op=='Conv':
                    if any(p):y=F.pad(y,(p[1],p[3],p[0],p[2]))
                    r=F.conv2d(y,q[1],q[2] if len(q)>2 else None,tuple(a.get('strides',(1,1))),0,tuple(a.get('dilations',(1,1))),a.get('group',1))
                else:
                    if any(p):y=F.pad(y,(p[1],p[3],p[0],p[2]),value=-float('inf'))
                    r=F.max_pool2d(y,tuple(a['kernel_shape']),tuple(a.get('strides',(1,1))))
            elif op=='LeakyRelu':r=F.leaky_relu(q[0],a.get('alpha',.01))
            elif op=='Relu':r=F.relu(q[0])
            elif op=='Max':r=torch.maximum(q[0],q[1])
            elif op=='Transpose':r=q[0].permute(*a['perm'])
            elif op=='Reshape':r=q[0].reshape([-1 if k==0 and False else int(z) for k,z in enumerate(q[1])])
            elif op=='Add':r=q[0]+q[1]
            elif op=='Mul':r=q[0]*q[1]
            elif op=='BatchNormalization':r=F.batch_norm(q[0],q[3],q[4],q[1],q[2],False,0,a.get('epsilon',1e-5))
            elif op=='Constant':r=torch.tensor(nh.to_array(a['value']).copy()).to(s.d)
            elif op=='Squeeze':r=q[0].squeeze()
            elif op=='Identity':r=q[0]
            else:raise NotImplementedError(op,a)
            v[o[0]]=r
        return v[s.g.output[0].name].reshape(-1,96)
if __name__=='__main__':
    import collections,time;from feats import sess
    e=Emb();print(collections.Counter(n[0] for n in e.n),[(n[0],n[3]) for n in e.n if n[0] in('Conv','MaxPool')][:3])
    x=np.random.randn(64,76,32,1).astype('f4')*2;c=sess('embedding_model.onnx',2);r=c.run(None,{e.inp:x})[0].reshape(-1,96)
    t=torch.tensor(x).cuda();print('max diff',np.abs(np.concatenate([e(t[i:i+1]).cpu().numpy() for i in range(4)])-r[:4]).max())
    print('batched diff',np.abs(e(t).cpu().numpy()-r).max())
    B=int(__import__("sys").argv[1]);b=torch.randn(B,76,32,1).cuda();e(b);torch.cuda.synchronize();t0=time.time();[e(b) for _ in range(5)];torch.cuda.synchronize();print('hops/s',5*B/(time.time()-t0))
