"""Repeatable local tests. Build and install only under isolated temporary roots."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from common import ROOT, STAGES, PANEL, Checks, digest, load, read, save, sha, tree
import harness as h
import panel
import physics
import release

MEDIA = ROOT/"evidence/blind"
QA = ROOT.parent/"zzmi-panel/qa"


def write(path, text):
    path.write_text(text, encoding="utf8")


def fixture(root):
    """A small contract sample, not an approved outfit or a GPU execution."""
    mod = root/"candidate"
    mod.mkdir()
    install = root/"simulation"
    install.mkdir()
    old = install/"Test"
    old.mkdir()
    write(old/"keep.ini","[Constants]\nglobal $old = 0\n")
    shutil.copy(old/"keep.ini",mod)
    shutil.copy(MEDIA/"see0.jpg",mod/"surface.jpg")
    capture=shutil.copy(MEDIA/"see0.jpg",root/"capture.jpg")
    write(mod/"LabDrive.hlsl","// dispatch test")
    write(mod/"Test.ini","""[Constants]
global $active = 0
global persist $skirt = 1
[Present]
post $active = 0
[KeySkirt]
key = no_modifiers 1
condition = $active == 1
type = cycle
$skirt = 1, 0
[TextureOverrideSkirt]
hash = 12345678
ib = ResourceSkirtIB
$active = 1
run = CustomShaderLabDrive
ResourceLabVertex = ref ResourceLabCloth0Output
vb0 = ResourceLabVertex
if $skirt == 1
drawindexed = 3, 0, 0
endif
[TextureOverrideInner]
ib = ResourceInnerIB
drawindexed = 3, 0, 0
[ResourceSkirtIB]
filename = test.ib
format = DXGI_FORMAT_R32_UINT
[ResourceSkirtPosition]
filename = test.vb
stride = 12
[ResourceInnerIB]
filename = inner.ib
format = DXGI_FORMAT_R32_UINT
[ResourceInnerPosition]
filename = inner.vb
stride = 12
[ResourceDiffuse]
filename = surface.jpg
[CustomShaderLabDrive]
cs = LabDrive.hlsl
""")
    (mod/"test.ib").write_bytes(struct.pack("<III",0,1,2))
    (mod/"test.vb").write_bytes(struct.pack("<9f",0,0,0,1,0,0,0,1,0))
    shutil.copyfile(mod/"test.ib",mod/"inner.ib")
    (mod/"inner.vb").write_bytes(struct.pack("<9f",0,0,-1,1,0,-1,0,1,-1))
    source = MEDIA/"001.jpg"
    shape = dict(supports=["belt"],shape="pleats",seams=["waist"],free=["hem"])
    part = dict(id="skirt",fit_part="fabric",tension=1,construction=shape,
                maps={"diffuse":"surface.jpg"},space="sRGB",
                cloth=dict(section="TextureOverrideSkirt",index=0,name="fabric",linings=1,sleeve=False))
    toggle = dict(var="$skirt",binding="KeySkirt",values=[1,0],visible={"1":["skirt"],"0":[]},
                  restored={"1":[],"0":["inner"]},load={"1":1,"0":0})
    spec = dict(scope="new",goal="contract test",outfit="Test",maker="test-maker",
                panel=False,panel_exception="isolated core test, panel tests in test_panel",
                baseline=str(old),approval="control",source=str(source),ini="Test.ini",
                protect=["keep.ini"],parts=[part],angles=["front"],views=["front"],review_items=["skirt"],
                active="$active",toggles=[toggle],install=dict(root=str(install),name="Test"),
                body_mm={"thorax":[90,100],"heel":[0,2]},
                regions={"waist":dict(role="TAILORED",basis="control",min_gap=0,max_gap=5,
                          width_mm=[100,120],depth_mm=[60,80],delta_mm=[-2,2])})
    data = dict(sources=[dict(name="001.jpg",outfit="Test")],
                observations=[dict(part="skirt",view="front",name="001.jpg",crop=[0,0,400,300],finding="pleats")],
                body=dict(assets=[str(source)],units="mm",selection="control",
                          regions=dict(neck=4,ears=2,hands=2,feet=2,joints=20),measurements=dict(thorax=93,heel=0)),
                construction=[dict(shape,id="skirt",pattern_mm=[100,200],basis="waist")],
                sequence=["skirt","skirt"],layers=[dict(id="skirt",gaps=0,reversed=0,missing_faces=0,
                    duplicate_faces=0,normals=[[0,0,1]],outward=[[0,0,1]],
                    draw=dict(ib="test.ib",vb="test.vb",count=3,first=0,base=0,stride=12,format="R32_UINT"))],
                materials=[{"id":"skirt","space":"sRGB","uv":[[0,0],[0,1],[1,0]],
                            "pass":"color","lighting":"fixed"}],
                units="mm",regions=[dict(name="waist",crossings=0,distances=[1,2,3],
                    distance_kind="oriented_surface_gap",orientation_evidence="outward",
                    width_mm=110,depth_mm=70,before_width_mm=110,before_depth_mm=70)],
                transitions=[dict(var="$skirt",states=[dict(value=v,next=1-v,other_changes=[],
                    **{k:toggle[k][str(v)] for k in ("visible","load","restored")}) for v in (1,0)])],
                shots=[dict(key="front",reference="001.jpg",outfit="Test",image=str(capture),
                    viewer="nahida",pose="test",reference_pose="test",box=[0,0,650,940],
                    camera=dict(model=1,width=650,height=940,yaw=0,pitch=0,zoom=1),
                    image_sha=sha(capture),reference_sha=sha(source),
                    finding="simulated whole view",status="clear",
                    comparisons=[dict(part="skirt",reference_box=[1800,4200,3650,5400],box=[160,350,460,620],
                                      finding="simulated pleats",status="clear")])])
    reference = root/"geometry"
    shutil.copytree(mod,reference)
    draw = data["layers"][0]["draw"]
    spec["mesh"]=dict(root=str(reference),scale_mm=1,draws=[
        dict(draw,part="skirt",section="TextureOverrideSkirt"),
        dict(draw,part="inner",section="TextureOverrideInner",ib="inner.ib",vb="inner.vb")])
    spec["regions"]["waist"].update(part="skirt",surface="inner")
    build = root/"build"
    shutil.copytree(mod,build/"mod")
    cloth_part = dict(name="fabric",linings=1,sleeve=False,pins=3,hem=3,vertices=9)
    batch = dict(tag="Cloth0",panels=[cloth_part],primary=True,section="TextureOverrideSkirt")
    item = dict(tag="Cloth0",panels=[cloth_part],status="clear",frames=3,drivers=[1],
                skinMotionMm=3,peakMm=2,blender="clear",failed=[],drawHitFrames=[],candidateFailures=[],
                referenceFailures=[],seamMaxMm=0,mappingErrorMm=0,resetMm=0)
    replay = dict(status="clear",seams=dict(status="clear"),fps=[30,60,120],frames=3,
                  contacts=dict(status="clear",frames=[dict(crossed=0)]),missing=[],failed=[],
                  cloth=dict(batches=[item],skipped=[],status="clear"))
    report = dict(status="clear",ini="Test.ini",fit=dict(status="clear"),shaders=[dict(name="LabDrive",file="LabDrive.hlsl")],
                  replay=replay,cloth=dict(batches=[batch],skipped=[]))
    save(build/"report.json",report)
    save(build/"replay.json",replay)
    save(build/"fit.json",dict(status="clear",frames=[dict(label=k,status="clear",parts=[
        dict(name="fabric",fail=[],missing=[],base=False,crossings=0,paths=[1])]) for k in ("rest","wave","tension x1.5")]))
    save(build/"Cloth0/review/report.json",dict(reference=dict(fail=[]),candidate=dict(status="clear",fail=[],hit_frames=[])))
    return spec,data,mod,build


class Stages(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.spec,self.data,self.mod,self.build = fixture(self.root)
        self.job = self.root/"job"
        h.initialize(self.job,self.spec)
        self.bind(None)
        h.preflight(self.job,h.evaluate(self.job))
        self.bind(self.build)
        self.check()

    def bind(self,build):
        self.key = h.bind(self.job,self.mod,build)
        self.data["candidate"] = self.key
        self.data["shots"][0]["candidate"] = self.key
        save(self.job/"measurements.json",self.data)
        report = h.evaluate(self.job)
        self.review = self.job/("review-"+report["packet"]+".json")
        save(self.review,dict(packet=report["packet"],reviewer="test-verifier",status="clear",
             observations=[dict(part="skirt",view="front",reference="001.jpg",finding="sample",status="clear")]))

    def check(self, stage=None, expected="failed"):
        r = h.evaluate(self.job)
        if stage:
            self.assertFalse(r["allowed"])
            self.assertEqual(r["summary"][stage],expected,r["checks"][stage])
        else:
            self.assertTrue(r["allowed"],[(k,r["checks"][k]) for k in r["blockers"]])
        return r

    def mutate(self,stage,key,value,expected="failed",file=None):
        file = file or self.job/"measurements.json"
        before = load(file)
        after = deepcopy(before)
        d = after
        for k in key[:-1]:
            d = d[k]
        d[key[-1]] = value
        save(file,after)
        self.check(stage,expected)
        save(file,before)
        self.check()

    def test_H01_locked(self):
        self.mutate("H01",["candidate"],"older","incomplete")
        before = Path(self.spec["baseline"])/"keep.ini"
        write(before,"other")
        self.check("H01")

    def test_H02_observation(self):
        self.mutate("H02",["observations"],[],"incomplete")
        self.mutate("H02",["sources",0,"outfit"],"other","incomplete")

    def test_H03_shape(self):
        self.mutate("H03",["body","regions","neck"],0)
        self.mutate("H03",["body","measurements","thorax"],120)
        self.mutate("H03",["body","measurements","heel"],65)

    def test_H04_structure(self):
        for field,val in [("supports",[]),("shape","flat board"),("free",[])]:
            self.mutate("H04",["construction",0,field],val)

    def test_H05_layers(self):
        self.mutate("H05",["layers",0,"normals"],[[0,0,-1]])
        self.mutate("H05",["layers",0,"draw","count"],6)
        self.mutate("H05",["layers",0,"duplicate_faces"],1)

    def test_H06_materials(self):
        self.mutate("H06",["materials",0,"uv"],[[0,0]]*3)
        self.mutate("H06",["materials",0,"space"],"linear")

    def test_H07_fit(self):
        for field,val in [("crossings",1),("distances",[48.4]),("width_mm",170)]:
            self.mutate("H07",["regions",0,field],val)
        self.mutate("H07",["units"],"m","incomplete")

    def test_H08_tension(self):
        self.mutate("H08",["frames",0,"parts",0,"paths"],[],"incomplete",self.build/"fit.json")

    def test_H09_cloth(self):
        p = self.build/"report.json"
        self.mutate("H09",["replay","cloth","batches",0,"peakMm"],0,"incomplete",p)
        self.mutate("H09",["replay","cloth","batches",0,"auditError"],"worker","incomplete",p)
        self.mutate("H09",["replay","cloth","batches",0,"drawHitFrames"],[1],"failed",p)
        self.mutate("H09",["cloth","batches",0,"panels",0,"linings"],0,"failed",p)
        self.mutate("H09",["reference","fail"],["strain"],"invalid_reference",self.build/"Cloth0/review/report.json")

    def test_H09_multiple_panels_per_part(self):
        report=load(self.build/"report.json")
        for section in (report,report["replay"]):
            panels=section["cloth"]["batches"][0]["panels"]
            panels.append(dict(panels[0],name="tail"))
        first=next(p["cloth"] for p in self.spec["parts"] if p.get("cloth"))
        for second,want in [(dict(first,index=1,name="tail"),"clear"),
                            (dict(first,index=1,name="other"),"failed")]:
            c=Checks()
            physics.cloth(c,self.build,report,[dict(cloth=[first,second])])
            self.assertEqual(c.result()["summary"]["H09"],want)

    def test_H09_absent(self):
        r = {"cloth":{"batches":[],"skipped":[],"status":"not_detected"}}
        for parts,want in [(self.spec["parts"],"incomplete"),([{"no_cloth_reason":"metal"}],"na")]:
            c=Checks()
            physics.cloth(c,self.build,dict(r,replay=r),parts)
            self.assertEqual(c.result()["summary"]["H09"],want)

    def test_H10_wiring(self):
        p = self.mod/"Test.ini"
        original = read(p)
        write(p,original.replace("run = CustomShaderLabDrive",""))
        self.check("H10")
        write(p,original)
        self.check()
        self.mutate("H10",["status"],"failed","failed",self.build/"report.json")

    def test_H11_states(self):
        self.mutate("H11",["transitions",0,"states",1,"restored"],[])
        self.mutate("H11",["transitions",0,"states",1,"load"],1)

    def test_H13_shots(self):
        self.mutate("H13",["shots",0,"box"],[0,0,5000,5000])
        self.mutate("H13",["shots",0,"pose"],"not aligned")
        self.mutate("H13",["shots",0,"candidate"],"old","incomplete")

    def test_H14_verdict(self):
        self.mutate("H14",["reviewer"],"test-maker","incomplete",self.review)
        self.mutate("H14",["observations",0,"status"],"failed","failed",self.review)
        self.mutate("H14",["observations"],[],"incomplete",self.review)
        (self.job/"preflight.json").unlink()
        self.check("H14","incomplete")

    def test_H15_changed_after_review(self):
        report = self.check()
        write(self.mod/"keep.ini","[Constants]\nglobal $old = 2")
        self.check("H01")
        with self.assertRaisesRegex(ValueError,"candidate changed"):
            release.promote(self.job,self.mod,report)

    def test_H15_install(self):
        report = self.check()
        target = Path(self.spec["baseline"])
        old = tree(target)
        release.promote(self.job,self.mod,report)
        save(self.job/"receipts"/(self.key+".json"),report)
        def deploy(restore=False):
            release.deploy(self.job,target.parent,target.name,self.key,restore)
        write(target/"conflict","changed")
        with self.assertRaisesRegex(ValueError,"modified baseline"):
            deploy()
        (target/"conflict").unlink()
        deploy()
        self.assertEqual(tree(target),tree(self.mod))
        deploy(True)
        self.assertEqual(tree(target),old)
        real = Path.rename
        def interrupt(p,dest):
            if p.name=="DISABLED new":
                raise OSError("interrupted")
            return real(p,dest)
        with patch.object(Path,"rename",interrupt), self.assertRaisesRegex(OSError,"interrupted"):
            deploy()
        self.assertEqual(tree(target),old)
        write(self.mod/"bad.ini","[ResourceBad]\nfilename = lost.dds\n")
        with self.assertRaisesRegex(ValueError,"superseded"):
            deploy()
        with self.assertRaises(ValueError):
            release.promote(self.job,self.mod,self.check("H15"))

    def test_H15_invalid_input(self):
        with self.assertRaises(ValueError):
            release.safe_target(self.root,"../outside")
        with release.lock(self.job/"running.lock"):
            with self.assertRaises(FileExistsError), release.lock(self.job/"running.lock"):
                pass
        self.mutate("H10",["status"],"nonsense","incomplete",self.build/"report.json")
