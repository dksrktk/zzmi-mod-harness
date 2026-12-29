"""Render the compressed files using a D3D11 pixel shader, a 4x MSAA target and depth."""
from pack import HERE, parse, srgb, u8
import sys, json, hashlib
import numpy as np
from PIL import Image
sys.path.extend(str(HERE.parent/p) for p in ('lucia-azure-r4','wuwa-outfits'))
from hardware import GPU, P, U, C, Initial, Mapped, check, call, blob_bytes

def compile_stage(stage):
    source=(HERE/'cloth.hlsl').read_bytes()
    blob,err=P(),P()
    fn=C.WinDLL("d3dcompiler_47.dll").D3DCompile
    fn.argtypes=[P,C.c_size_t,P,P,P,C.c_char_p,C.c_char_p,U,U,C.POINTER(P),C.POINTER(P)]
    fn.restype=C.c_long
    hr=fn(source,len(source),None,None,None,stage.encode(),(stage+'_5_0').encode(),1<<11,0,C.byref(blob),C.byref(err))
    if err:
        print(blob_bytes(err).decode(errors='replace'))
        call(err,2,U,[])
    check(hr)
    code=blob_bytes(blob)
    call(blob,2,U,[])
    return code

class Renderer(GPU):
    def create(self,index,args,values):
        obj=P()
        check(call(self.device,index,C.c_long,args+[C.POINTER(P)],*values,C.byref(obj)))
        self.owned.append(obj)
        return obj

    def tex(self,fmt,samples,bind,usage=0,cpu=0,levels=None):
        w,h,count=(levels[0][0],levels[0][1],len(levels)) if levels else (self.size,self.size,1)
        desc=(U*11)(w,h,count,1,fmt,samples,0,usage,bind,cpu,0)
        init=None
        if levels:
            rows=[C.create_string_buffer(bits) for _,_,bits in levels]
            init=(Initial*count)(*[Initial(C.cast(buf,P),((x+3)//4)*(8 if fmt==80 else 16),0) for buf,(x,y,_) in zip(rows,levels)])
        return self.create(5,[P,P],[desc,init])

    def __init__(self,size=768):
        super().__init__()
        self.size=size
        for stage,create,bind in [('vs',12,11),('ps',15,9)]:
            code=compile_stage(stage)
            s=self.create(create,[P,C.c_size_t,P],[code,len(code),None])
            call(self.ctx,bind,None,[P,P,U],s,None,0)
        self.target=self.tex(10,4,32)
        self.rtv=self.create(9,[P,P],[self.target,None])
        self.dsv=self.create(10,[P,P],[self.tex(40,4,64),None])
        self.resolved=self.tex(10,1,0)
        self.stage=self.tex(10,1,0,usage=3,cpu=0x20000)
        # D3D11_FILTER_ANISOTROPIC, WRAP.
        sampler=(U*13)(85,1,1,1,0,8,1,0,0,0,0,0,0x7f7fffff)
        samp=self.create(23,[P],[sampler])
        call(self.ctx,10,None,[U,U,P],0,1,(P*1)(samp))
        call(self.ctx,24,None,[U],4)
        call(self.ctx,44,None,[U,P],1,(C.c_float*6)(0,0,size,size,0,1))
        self.cb=self.buffer(bytes(64),bind=4)
        for index in [7,16]:
            call(self.ctx,index,None,[U,U,P],0,1,(P*1)(self.cb))
        self.start=len(self.owned)

    def material(self,tag,root=HERE/'dds'):
        call(self.ctx,8,None,[U,U,P],0,6,(P*6)())
        for v in reversed(self.owned[self.start:]):call(v,2,U,[])
        del self.owned[self.start:]
        path=root/tag
        meta=json.loads((path/'check.json').read_bytes())
        for i,k in enumerate(('Diffuse','NormalMap','LightMap','MaterialMap','Weave','Occlusion')):
            f=path/(k+'.dds')
            assert hashlib.sha256(f.read_bytes()).hexdigest()==meta['textures'][k]['sha256']
            fmt,levels=parse(f)
            view=self.create(7,[P,P],[self.tex(fmt,1,8,1,levels=levels),None])
            call(self.ctx,8,None,[U,U,P],i,1,(P*1)(view))
        self.tag=tag

    def render(self,shape=1,uv=.57,mip=-1,turn=0,anis=1,pile=None,normals=1,
               mode=0,light=(-.56,.48,.69),power=4.1,bg=(.027,.044,.075)):
        if pile is None:pile=1.15 if self.tag=='velvet' else 0.
        def draw(back):
            params=(C.c_float*16)(*light,power,np.deg2rad(turn),anis,pile,normals,shape,uv,mip,mode,*bg,back)
            call(self.ctx,48,None,[P,U,P,P,U,U],self.cb,0,None,params,0,0)
            call(self.ctx,13,None,[U,U],6*160**2 if shape==1 and not back else 6,0)
        call(self.ctx,33,None,[U,P,P],1,(P*1)(self.rtv),self.dsv)
        call(self.ctx,50,None,[P,P],self.rtv,(C.c_float*4)(0,0,0,0))
        call(self.ctx,53,None,[P,U,C.c_float,U],self.dsv,1,1.,0)
        draw(0)
        draw(1) # Rear card must remain visible only at samples that did not write depth.
        call(self.ctx,33,None,[U,P,P],0,None,None)
        call(self.ctx,57,None,[P,U,P,U,U],self.resolved,0,self.target,0,10)
        call(self.ctx,47,None,[P,P],self.stage,self.resolved)
        m=Mapped()
        check(call(self.ctx,14,C.c_long,[P,U,U,U,C.POINTER(Mapped)],self.stage,0,1,0,C.byref(m)))
        try:
            raw=C.string_at(m.data,m.row*self.size)
            a=np.frombuffer(raw,'<f2').reshape(self.size,-1)[:,:self.size*4].reshape(self.size,self.size,4).astype('f')
        finally:call(self.ctx,15,None,[P,U],self.stage,0)
        if not np.isfinite(a).all():raise ValueError('non-finite pixel')
        return a

def picture(data):
    x=data[:,:,:3]
    # Fixed photographic shoulder for all samples.
    return Image.fromarray(u8(srgb(x*(1+x/6)/(1+x))))

if __name__=='__main__':
    device=Renderer(512)
    for tag in sys.argv[1:]:
        device.material(tag)
        img=device.render()
        print(tag,img.mean((0,1)),img.max((0,1)))
        picture(img).save(HERE/(tag+'.png'))
