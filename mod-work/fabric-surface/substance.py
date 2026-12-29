"""Export locally licensed Substance graphs when the Adobe CLI is available."""
import argparse, json, re, subprocess, shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from PIL import Image
from batch import CAT, LIB, OUT, checked, write, digest

NAMES={'basecolor':'Color','diffuse':'Color','albedo':'Color','normal':'Normal',
       'normalgl':'NormalGL','normalopengl':'NormalGL','normaldx':'NormalDX',
       'normaldirectx':'NormalDX','roughness':'Roughness','ambientocclusion':'AO',
       'ao':'AO','height':'Height','metallic':'Metallic','opacity':'Opacity',
       'specular':'Specular','anisotropy':'Anisotropy','anisotropyrotation':'AnisotropyRotation',
       'anisotropystrength':'AnisotropyStrength'}

def inspect(folder):
    maps={}
    for p in folder.glob('*.png'):
        role=NAMES.get(re.sub('[^a-z0-9]','',p.stem.lower()))
        if not role:continue
        if role in maps:raise ValueError('ambiguous graph output '+role)
        with Image.open(p) as im:
            if im.size!=(1024,1024):raise ValueError('unexpected graph resolution')
            im.verify()
        maps[role]=p.name
    if not {'Color','Roughness'}<=maps.keys() or not any(k.startswith('Normal') for k in maps):
        raise ValueError('incomplete graph outputs')
    return maps

def export(key,exe):
    name,=CAT[key]['maps']['sbsar']
    sha=digest(checked(name))
    root=OUT/'export'
    dest=root/key
    dest.parent.mkdir(exist_ok=True,parents=True)
    if dest.exists():raise FileExistsError(dest)
    with TemporaryDirectory(dir=root) as temp:
        folder=Path(temp)
        subprocess.run([exe,'render',str(LIB/name),'--set-value','$outputsize@10,10',
                       '--output-format','png','--output-path',temp,'--output-name','{outputIdentifier}'],
                       check=True,timeout=300)
        roles=inspect(folder)
        write(folder/'maps.json',dict(sbsar_sha256=sha,dimensions_mm=CAT[key]['dimensions_mm'],
              maps={k:[key+'/'+v] for k,v in roles.items()}))
        shutil.copytree(folder,dest)

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--renderer',default='sbsrender')
    args=ap.parse_args()
    exe=shutil.which(args.renderer)
    pending=[k for k,m in CAT.items() if 'sbsar' in m['maps'] and not (OUT/'export'/k/'maps.json').exists()]
    if not exe and pending:raise SystemExit(f'{len(pending)} graphs pending: sbsrender unavailable')
    for key in pending:export(key,exe)
