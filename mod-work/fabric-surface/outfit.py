"""Read-only ZZMI draw discovery and UV measurement for fabric substitution."""
from pathlib import Path
import re, json
from batch import CAT, OUT, HERE, digest
from pack import TEMPLATE, np, unit
from gpu_batch import current

MODS=HERE.parents[1]/'xxmi/ZZMI/Mods'
TARGETS={
    'sweater':(TEMPLATE/'VelinaSweater.ini','Knit'),
    'veil':(MODS/'Astra/Astra Violet Vow/Astra.ini','Veil'),
    'sleeve':(MODS/'Velina/Velina Ink Hanbok/VelinaInkHanbok.ini','Sleeve')}
CHANNELS=('Diffuse','NormalMap','LightMap','MaterialMap')

def material(key,trial=False):
    if key not in CAT:raise ValueError(key)
    p=OUT/'dds'/key
    if not current(p):raise ValueError('finish GPU verification first: '+key)
    m=json.loads((p/'check.json').read_bytes())
    if m['asset']!=key or (not trial and m['review']):raise ValueError((key,m['review']))
    for k,t in m['textures'].items():
        if digest((p/(k+'.dds')).read_bytes())!=t['sha256']:raise ValueError('DDS mismatch '+k)
    return p,m

def measure(pos,uv,ids):
    t=ids.reshape(-1,3)
    du=np.diff(uv[t].astype('f'),axis=1)
    dx=np.diff(pos[t,:3],axis=1)
    valid=(abs(np.linalg.det(du))>1e-10)&(np.linalg.norm(np.cross(dx[:,0],dx[:,1]),axis=1)>1e-12)
    if not valid.any() or not np.isfinite(du).all():raise ValueError('unusable UV')
    j=np.linalg.inv(du[valid])@dx[valid]
    metric=np.linalg.norm(j,axis=2)*1000
    if not np.isfinite(metric).all() or np.any(metric<=0):raise ValueError('invalid surface derivative')
    return dict(tile_mm=np.median(metric,0).tolist(),spread_mm=np.percentile(metric,[10,90],axis=0).tolist(),
                grain_uv_xyz=np.median(abs(unit(j)),0).tolist(),skipped=int((~valid).sum()))

class Outfit:
    def __init__(self,path,prefix):
        self.path=Path(path).resolve()
        self.root=self.path.parent
        self.prefix=prefix
        self.ini=self.path.read_text(encoding='utf-8-sig')
        self.sections={}
        for key,body in re.findall(r'^\[([^\]\n]+)\][ \t]*\n(.*?)(?=^\[|\Z)',self.ini,re.M|re.S):
            k=key.lower()
            if k in self.sections:raise ValueError('ambiguous section '+key)
            self.sections[k]=body
        self.groups={}
        self.parts=[]
        self.files={}
        for section,block in self.sections.items():
            if not section.startswith('textureoverride'):continue
            lines=[l.partition(';')[0].strip() for l in block.splitlines()]
            for i,line in enumerate(lines):
                if line.lower()!=r'run = commandlist\zzmi\settextures':continue
                refs={}
                for l in lines[max(0,i-4):i]:
                    match=re.fullmatch(r'Resource\\ZZMI\\(\w+) = ref Resource(\w+)',l,re.I)
                    if match:refs[match[1].lower()]=match[2]
                if refs.get('diffuse','').lower()!=(prefix+'Diffuse').lower():continue
                if set(refs)!={k.lower() for k in CHANNELS}:raise ValueError('incomplete shader slots')
                for k in CHANNELS:
                    f=self.file(refs[k.lower()])
                    if self.files.setdefault(k,f)!=f:raise ValueError('inconsistent shader inputs')
                group,=re.findall(r'^ib\s*=\s*Resource(\w+)IB\s*$',block,re.M|re.I)
                line=lines[i+1]
                ttl=line==r'if $\TTL\exists == 1'
                if ttl:
                    end=lines.index('else',i+1)
                    args=[int(next(l.split('=')[1] for l in lines[i:end] if l.startswith('$\\TTL\\_'+str(n)+' ='))) for n in (1,2,3)]
                    line=lines[end+1]
                if line.lower().startswith('run = customshader'):
                    code=self.sections[line.split(' = ')[1].lower()]
                    if re.search(r'^\s*(?:ps|vs|ib|vb\d+|run|ps-t\d+)\s*=',code,re.M|re.I):raise ValueError('custom binding')
                    line,=re.findall('^drawindexed = .+',code,re.M|re.I)
                match=re.fullmatch(r'drawindexed\s*=\s*(\d+),\s*(\d+),\s*0',line,re.I)
                if not match:raise ValueError('unsupported drawing '+line)
                count,start=map(int,match.groups())
                if ttl and args!=[count,start,0]:raise ValueError('mask and geometry differ')
                self.add(group,count,start,ttl,section)
        if not self.parts:raise ValueError('no independent draws for '+prefix)

    def prop(self,res,key):
        v,=re.findall(r'^[ \t]*'+key+r'\s*=\s*([^;\n]+)',self.sections['resource'+res.lower()],re.I|re.M)
        return v.strip()

    def file(self,res):
        path=(self.root/self.prop(res,'filename')).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():raise ValueError(path)
        return path

    def add(self,g,count,start,ttl,section):
        if g not in self.groups:
            if self.prop(g+'IB','format').upper()!='DXGI_FORMAT_R32_UINT':raise ValueError('IB format')
            stride=int(self.prop(g+'TexCoord','stride'))
            if stride not in (20,24) or int(self.prop(g+'Position','stride'))!=40:raise ValueError('vertex format')
            if not re.search(r'^\s*vb1\s*=\s*Resource'+re.escape(g)+r'TexCoord\s*$',self.ini,re.I|re.M):raise ValueError('uv slot')
            pos=np.fromfile(self.file(g+'Position'),'<f4').reshape(-1,10)
            buf=np.fromfile(self.file(g+'TexCoord'),'u1').reshape(-1,stride)
            idx=np.fromfile(self.file(g+'IB'),'<u4')
            if len(pos)!=len(buf) or idx.max()>=len(pos):raise ValueError('vertex count')
            self.groups[g]=pos,buf,idx
        pos,buf,idx=self.groups[g]
        ids=idx[start:start+count]
        if len(ids)!=count or count%3:raise ValueError('draw range')
        if np.intersect1d(ids,np.r_[idx[:start],idx[start+count:]]).size:raise ValueError('shared UV vertices')
        if any(p['group']==g and p['start']==start for p in self.parts):raise ValueError('repeated draw')
        uv=buf[:,4:8].view('<f2')
        self.parts.append(dict(group=g,start=start,count=count,section=section,ttl=ttl,**measure(pos,uv,ids)))

    def mesh(self,g,mm=None,only=None):
        pos,buf,idx=self.groups[g]
        output=buf.copy()
        uv=output[:,4:8].view('<f2')
        used=[]
        for row in self.parts:
            if row['group']!=g or (only is not None and row['start']!=only):continue
            start=row['start']
            ids=idx[start:start+row['count']]
            if mm is not None:
                ratio=np.array(row['tile_mm'])/mm
                if not np.all(np.isfinite(ratio)&(ratio>0)):raise ValueError('invalid repeat')
                sel=np.unique(ids)
                uv[sel]=uv[sel].astype(float)*ratio
                new=measure(pos,uv,ids)
                if not np.allclose(new['tile_mm'],mm,rtol=.05) or new['skipped']>row['skipped']+.001*len(ids):
                    raise ValueError('UV precision loss')
            used.append(ids)
        return output,(pos,uv,np.concatenate(used))
