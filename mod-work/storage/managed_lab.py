"""Isolate mutable physics streams while sharing immutable maps in NEW builds."""
import argparse
import json
import os
from pathlib import Path
import sys
import zipfile

from storage import Store, WORK, ASSETS, plain

LAB=WORK/"gel-lab"


def configure(store):
    sys.path.insert(0,str(LAB))
    import mod_import
    original=mod_import.inputs
    def inputs(source,output,*,independent=False,staged=False):
        if not independent:
            return original(source,output,independent=independent,staged=staged)
        if source.is_file():
            with zipfile.ZipFile(source) as z:
                total=sum(e.file_size for e in z.infolist())
            with store.reserve(total,output):
                return original(source,output,independent=True,staged=staged)
        source=plain(source)
        def include(p):
            return (not any(s.startswith(".") for s in p.relative_to(source).parts[:-1])
                    and (p.suffix.lower() in mod_import.EXTS or mod_import.ini(p)))
        if not staged and not any(mod_import.ini(p) and include(p) for pat in ("*","*/*")
                                  for p in source.glob(pat) if p.is_file()):
            raise ValueError("missing mod INI")
        store.clone(source,output,private=ASSETS-{".dds",".png",".jpg"},include=include)
    mod_import.inputs=inputs
    return mod_import


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("source")
    p.add_argument("--pattern",type=Path)
    args=p.parse_args()
    store=Store(os.environ.get("NAHIDA_STORAGE_OWNER") or os.environ.get("CODEX_THREAD_ID")
                or str(Path(args.source).resolve()))
    configure(store)
    import game
    with store.reserve(0):
        result=game.generate(args.source,args.pattern)
    print(json.dumps(result,ensure_ascii=False))
    sys.exit(0 if result["game"]["status"]=="clear" else 2)
