"""Fetch a local list of public fabric resources. Never execute downloaded assets."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
import hashlib,json,sys,subprocess,shutil,zipfile
ROOT=Path(__file__).resolve().parent
def fetch(row):
    out,url,*checks=row
    p=(ROOT/out).resolve()
    if ROOT not in p.parents or p.name.endswith(('.py','.exe','.cmd','.ps1','.bat')) or urlsplit(url).scheme!='https':
        print("rejected",out, p,ROOT,urlsplit(url).scheme)
        return 'rejected'
    if p.exists():return "cached"
    p.parent.mkdir(parents=True,exist_ok=True)
    tmp=p.with_suffix(p.suffix+'.partial')
    try:
        if shutil.disk_usage(ROOT).free<18_000_000_000:raise ValueError('disk reserve')
        large=p.name=='videos.zip'
        result=subprocess.run(['curl.exe','-q','--proto','=https','--proto-redir','=https','-fsSL','--connect-timeout','25','--max-time','7200' if large else '240','--retry','1','--speed-time','90','--speed-limit','1024','-A','NahidaFabricShelf/1.0 (personal 3D fabric reference library)','-o',str(tmp),url],capture_output=True)
        if result.returncode:raise ValueError(result.stderr.decode(errors='replace')[:135])
        with tmp.open('rb') as file:header=file.read(240)
        if not header or p.suffix!='.html' and b'<html' in header.lower():raise ValueError('not a file')
        if p.suffix=='.zip' and not zipfile.is_zipfile(tmp):raise ValueError('not ZIP')
        if p.suffix=='.json':json.loads(tmp.read_bytes())
        if checks:
            if tmp.stat().st_size!=checks[0]:raise ValueError('size mismatch')
            if len(checks)>1 and checks[1]:
                with tmp.open('rb') as f:
                    if hashlib.file_digest(f,'md5').hexdigest()!=checks[1]:raise ValueError('checksum mismatch')
        tmp.rename(p)
        return 'ok'
    except Exception as e:
        print(out,str(e).strip(),flush=True)
        return 'failed'
if __name__=='__main__':
    from collections import Counter
    batch=json.loads((ROOT/'requests'/(sys.argv[1]+'.json')).read_text(encoding='utf-8'))
    assert len(batch)==len(set(r[0].lower() for r in batch))
    for name,*_ in batch:
        folder=ROOT/Path(name).parent
        if folder.resolve().is_relative_to(ROOT):folder.mkdir(parents=True,exist_ok=True)
    with ThreadPoolExecutor(max_workers=5) as pool:
        print(Counter(pool.map(fetch,batch)))
