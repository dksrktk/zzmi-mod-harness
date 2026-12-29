"""Opt-in, one ephemeral subscription review of a test panel, never a production job."""
from tempfile import TemporaryDirectory
from pathlib import Path
import sys

from common import ROOT, digest, load, save, sha
from subscription_review import dispatch

if __name__=="__main__":
    if sys.argv[1:]!=["--one-authorized-review"]:
        raise SystemExit("Requires explicit permission for one ChatGPT subscription review")
    picture=ROOT.parent/"zzmi-panel/qa/out/preview.png"
    with TemporaryDirectory(dir=ROOT) as tmp:
        folder=Path(tmp)
        shot=dict(key="menu",reference=str(picture),image=str(picture),reference_sha=sha(picture),
                  image_sha=sha(picture),regions=[dict(part="buttons")])
        packet=dict(goal="Does the test panel show separate clickable rows? Inspect labels and alignment.",
                    required=["buttons"],candidate="test",shots=[shot])
        save(folder/"blind.json",packet)
        save(folder/"candidate.json",dict(id="test"))
        key=digest(packet)
        report=dict(packet=key,summary=dict(H13="clear"),candidate="test")
        ok=dispatch(folder,report,"isolated-test-maker",180)
        print(load(folder/"requests"/(key+".json")))
        if not ok:
            raise SystemExit(2)
        print(load(folder/("review-"+key+".json"))["observations"][0])
