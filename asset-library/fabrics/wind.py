"""Resume the MIT fabric video dataset from its official server, verifying each ZIP member."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import zipfile,shutil,subprocess,time,json
root=Path(__file__).resolve().parent/'research'/'mit'
url='https://people.csail.mit.edu/klbouman/pw/data/materialproperties/videos.zip'
size=13080760083
partial=root/'videos.zip.partial'
dest=root/'videos.zip'
step=64*1024*1024
def block(pos):
    end=min(pos+step,size)
    p=root/f'wind-{pos:011}.chunk'
    for i in range(12):
        offset=p.stat().st_size if p.exists() else 0
        if offset==end-pos:return p
        if offset>end-pos:raise ValueError(p)
        temp=root/f'wind-{pos:011}.tmp'
        if shutil.disk_usage(root).free<18e9:raise OSError('space')
        r=subprocess.run(['curl.exe','-q','-fsS','--proto','=https','--max-time','1800','--connect-timeout','20',
            '-r',f'{pos+offset}-{end-1}','--max-filesize',str(end-pos-offset),'-H','If-Range: "30bac8f13-4ec9356e46940"',
            '-A','NahidaFabricShelf/1.0','-o',str(temp),'-w','%{http_code}',url],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW)
        if r.stdout==b'206' and temp.exists() and temp.stat().st_size<=end-pos-offset:
            with p.open('ab') as f,temp.open('rb') as data:shutil.copyfileobj(data,f)
            temp.unlink()
            if p.stat().st_size==end-pos:return p
        if r.stdout==b'206' and p.exists() and p.stat().st_size>offset:continue
        time.sleep(min(60,5*(i+1)))
    raise RuntimeError((pos,r.stderr[:100]))
def main():
    if not dest.exists():
        start=partial.stat().st_size if partial.exists() else 0
        assert 0<=start<=size
        with ThreadPoolExecutor(max_workers=4) as pool,partial.open('ab') as f:
            for p in pool.map(block,range(start,size,step)):
                assert f.tell()==int(p.stem.split('-')[1])
                with p.open('rb') as data:shutil.copyfileobj(data,f)
                f.flush()
                p.unlink()
                print(time.strftime('%Y-%m-%d %H:%M:%S'),f.tell(),size,flush=True)
        assert partial.stat().st_size==size
        with zipfile.ZipFile(partial) as z:
            assert set(z.namelist())=={f'cloth{i:04}_wind{j}.mp4' for i in range(1,31) for j in range(1,4)}
            assert z.testzip() is None
        partial.rename(dest)
    with zipfile.ZipFile(dest) as z:
        rows=[dict(file=i.filename,bytes=i.file_size,crc32=f'{i.CRC:08x}') for i in z.infolist()]
    (root/'videos.json').write_text(json.dumps(rows,indent=2),encoding='utf8')
    print('verified',len(rows))
if __name__=='__main__':
    import msvcrt
    with (root/'wind.lock').open('a+b') as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        print(time.strftime('%Y-%m-%d %H:%M:%S'),'MIT fabric videos',flush=True)
        main()
