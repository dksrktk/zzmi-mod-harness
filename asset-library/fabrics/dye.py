"""Relight selected swatches with a common dye, without writing a DDS or a mod."""
from contextlib import redirect_stdout
import sys
import numpy as np
from features import LIB, SURFACE
sys.path.insert(0,str(SURFACE))
from pack import parse, decode, linear, srgb, u8
from render import Renderer, picture, Initial, C, P, U, call

def previews(rows,rgb,folder):
    with redirect_stdout(sys.stderr):
        dev=Renderer(320)
    dye=linear(np.array(rgb,'f'))
    # Native sRGB view with the same alpha and the same number of levels as the BC7 input.
    lut=linear(np.arange(256,dtype='f')/255)
    for i,r in enumerate(rows):
        dev.material(r['id'],LIB/'dds')
        baseline=dev.render()[:,:,3]
        fmt,chain=parse(LIB/'dds'/r['id']/'Diffuse.dds')
        levels=[]
        for level in chain:
            px=decode(fmt,level).copy()
            lum=lut[px[:,:,:3]]@np.array([.2126,.7152,.0722],'f')
            mean=np.average(lum,weights=px[:,:,3].astype('f'))
            if mean<=1e-8:raise ValueError('원단의 염색 대비를 산출할 수 없음')
            px[:,:,:3]=u8(srgb(dye*(lum/mean)[:,:,None]))
            levels.append(px)
        n=len(levels)
        initial=(Initial*n)(*[Initial(x.ctypes.data,x.shape[1]*4,0) for x in levels])
        desc=(U*11)(chain[0][0],chain[0][1],n,1,29,1,0,1,8,0,0)
        tex=dev.create(5,[P,P],[desc,initial])
        view=dev.create(7,[P,P],[tex,None])
        call(dev.ctx,8,None,[U,U,P],0,1,(P*1)(view))
        result=dev.render(pile=1.15 if 'velvet' in r['id'].lower() else 0)
        if abs(float(result[:,:,3].mean()-baseline.mean()))>.005:raise ValueError('염색 후 피복 이상')
        dest=folder/('dye-%02d.png'%(i+1))
        picture(result).save(dest)
        r['images']['dye']=str(dest)
