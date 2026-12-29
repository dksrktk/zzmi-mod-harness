"""Make comparison sheets from rendered DDS and a local light / weave comparison."""
from render import Renderer, picture
from pack import HERE,SAMPLES
from PIL import Image,ImageDraw,ImageFont
import numpy as np

out=HERE/'views'
out.mkdir(exist_ok=True)
labels=dict(lace='꽃무늬 레이스',mesh='다이아 망사',fan='부채꼴 레이스',satin='크레이프 새틴',velvet='벨루어 벨벳')
font=ImageFont.truetype('C:/Windows/Fonts/malgunbd.ttf',20)
def board(pairs, cols, size, name):
    result=Image.new('RGB',((size+4)*cols-4,(size+50)*((len(pairs)+cols-1)//cols)),'#17191e')
    text=ImageDraw.Draw(result)
    for i,(im,title) in enumerate(pairs):
        x=i%cols*(size+4)
        y=i//cols*(size+50)
        text.text((x+size/2,y+24),title,font=font,fill='#f7f3ee',anchor='mm')
        result.paste(im.resize((size,size),Image.Resampling.LANCZOS),(x,y+50))
    result.save(HERE/(name+'.png'))
def snapshot(a,name):
    im=picture(a)
    im.save(out/(name+'.png'))
    return im

def main():
    device=Renderer(768)
    fabric=[];dark=[];bright=[];reflect=[];responses=[]
    for tag in SAMPLES:
        device.material(tag)
        title=labels[tag]
        uv={'lace':.27,'mesh':.24,'fan':.24,'satin':.46,'velvet':.46}[tag]
        silk=tag in ('satin','velvet')
        for j,bg in enumerate([(.006,.015,.033),(.85,.79,.69)]):
            base=device.render(uv=uv,bg=bg,light=(-.47,.24,.83))
            im=snapshot(base,tag+('-light' if j else '-dark'))
            if not silk:
                (bright if j else dark).append((im,title+('  ·  밝은 배경' if j else '  ·  어두운 배경')))
            if j==(0 if silk else 1):fabric.append((im,title))
        if silk:
            for turn in [0,90,180]:
                p=device.render(uv=.32,turn=turn,shape=2,mode=1,light=(0,0,1),bg=(0,0,0))
                p[:,:,:3]*=12 if tag=='satin' else 95
                im=snapshot(p,f'{tag}-axis-{turn}')
                reflect.append((im,f'{title}   {turn}°'))
            for turn in [0,90]:
                im=snapshot(device.render(uv=.34,turn=turn,shape=1,light=(.26,.21,.94)),f'{tag}-fold-{turn}')
                responses.append((im,f'{title}   {turn}°'))
    board(dark+bright,3,366,'lace')
    board(reflect,3,292,'direction')
    board(responses,2,406,'folds')
    board(fabric,5,280,'swatches')
    # Same weave and camera at each matched pair. Only the lamp moves across columns.
    dev=Renderer(448)
    for tag in ('satin','velvet'):
        dev.material(tag)
        for turn in (0,90):
            for step in range(13):
                a=np.deg2rad((step-6)*11.)
                light=(np.sin(a),.19,np.cos(a))
                im=picture(dev.render(uv=.42,turn=turn,shape=1,light=light))
                im.save(out/f'{tag}-{turn}-{step}.webp',quality=95,method=3)
if __name__=='__main__':main()
