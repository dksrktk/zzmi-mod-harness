from pathlib import Path
import json,zipfile,io,subprocess,hashlib,shutil,re
from PIL import Image
from concurrent.futures import ThreadPoolExecutor
def read(p):return json.loads(Path(p).read_bytes())
def check_img(f):
 with Image.open(f) as im:
  size=im.size
  im.load()
 return size
def audit(row):
 path,url,*checks=row
 p=Path(path)
 if checks:assert p.stat().st_size==checks[0],path
 info={'bytes':p.stat().st_size}
 with p.open('rb') as file:info['sha256']=hashlib.file_digest(file,'sha256').hexdigest()
 if p.suffix=='.zip':
  out=p.parent/'ready'/p.stem.split('_')[0]
  with zipfile.ZipFile(p) as z:
   info['files']={}
   for e in z.infolist():
    if e.is_dir():continue
    data=z.read(e)
    if not path.startswith('materials/'):continue
    target=out/e.filename
    assert target.resolve().is_relative_to(out.resolve()) and target.suffix.lower() in ('.png','.jpg','.jpeg','.blend','.mtlx','.tres','.usdc','.usda','.txt','.usd','.xml','.usdz','.json'),str(target)
    target.parent.mkdir(exist_ok=True,parents=True)
    if not target.exists():
     with target.open('xb') as file:file.write(data)
    assert target.read_bytes()==data
    if target.suffix.lower() in ('.png','.jpg','.jpeg'):info['files'][target.as_posix()]=check_img(target)
    else:info['files'][target.as_posix()]=None
 elif p.suffix.lower() in ('.png','.jpg','.jpeg'):
  info['size']=check_img(p)
 elif p.suffix=='.sbsar':
  listing=subprocess.check_output(['tar.exe','-tf',str(p)],text=True)
  assert '.sbsasm' in listing
  info['assembly']=True
 elif p.suffix=='.exr':
  with p.open('rb') as file:assert file.read(4)==b'\x76\x2f\x31\x01'
 elif p.suffix=='.mtlx':
  import xml.etree.ElementTree as et
  assert et.parse(p).getroot().tag=='materialx'
 return info
def safe(row):
 try:return row[0],audit(row)
 except Exception as e:
  print(row[0],type(e),e,flush=True)
  return row[0],None
if __name__=='__main__':
 import sys
 rows=[r for n in sys.argv[1:] for r in read('requests/'+n+'.json') if r[0].startswith(('materials/','tools/','research/mit/'))]
 with ThreadPoolExecutor(max_workers=4) as pool:
  data=dict(pool.map(safe,rows))
 Path('checked-'+sys.argv[1]+'.json').write_text(json.dumps(data,indent=1),encoding='utf8')
 print('verified',sum(bool(x) for x in data.values()),'of',len(data))
