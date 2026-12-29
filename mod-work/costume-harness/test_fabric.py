import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import numpy as np
from PIL import Image
from common import Checks, save, load, tree
import fabric
import garment


class FabricTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lab = Path(temp.name)
        self.mod = self.lab/"base"
        self.mod.mkdir()
        self.rule = dict(query="denim", asset="demo", base=str(self.mod), color="source",
                         resource="Top", ini="test.ini", draws=[["body",0,3,0]])
        self.ini = self.mod/"test.ini"
        np.array([0,1,2],"<u4").tofile(self.mod/"BodyA.ib")
        pos=np.eye(3,10,dtype="<f4")
        pos.tofile(self.mod/"BodyPosition.buf")
        self.uv = self.mod/"BodyTexCoord.buf"
        np.roll(pos,1,1).astype("<f2").tofile(self.uv)
        lines = ["[TextureOverrideBodyA]", "vb0 = ResourceBodyPosition", "vb1 = ResourceBodyTexCoord",
                 "ib = ResourceBodyIB"]
        for kind in fabric.KINDS:
            lines.append("Resource\\ZZMI\\"+kind+" = ref ResourceTop"+kind)
        lines += ["run = CommandList\\ZZMI\\SetTextures","drawindexed = 3, 0, 0",
                  "[ResourceBodyIB]","filename = BodyA.ib","format = DXGI_FORMAT_R32_UINT",
                  "[ResourceBodyPosition]","filename = BodyPosition.buf","stride = 40",
                  "[ResourceBodyTexCoord]","filename = BodyTexCoord.buf","stride = 20"]
        x = np.arange(64,dtype=np.uint8).reshape(8,8)
        for kind in fabric.KINDS:
            lines += ["[ResourceTop"+kind+"]","filename = "+kind+".dds"]
            Image.fromarray(np.stack([x,x,x,x*0+255],2)).save(self.mod/(kind+".dds"))
        self.ini.write_text("\n".join(lines))
        lib = self.lab/"library"
        files = {}
        for role,img in [("Color",x+80),("NormalGL",np.stack([120+x//3,100+x,255-x//2],2)),
                         ("Roughness",x.astype(np.uint16)*1000),("SpecularIOR",x+10)]:
            name="materials/"+role+".png"
            p=lib/name
            p.parent.mkdir(parents=True,exist_ok=True)
            Image.fromarray(img).save(p)
            files[role]=[name]
        save(lib/"catalog.json",[dict(id="demo",title="Denim",keywords=[],ko=[],maps=files,dimensions_mm=None)])
        save(lib/"checked-ambient.json",{f[0]:dict(sha256=fabric.sha(lib/f[0])) for f in files.values()})
        save(lib/"checked-fabric.json",{})
        swap=patch.object(fabric,"LIB",lib)
        swap.start()
        self.addCleanup(swap.stop)
        self.out=self.lab/"trial"

    def test_roundtrip_and_guards(self):
        before=tree(self.mod)
        r=fabric.process(self.rule,self.out)
        self.assertEqual(before,tree(self.mod))
        self.assertEqual(len(r["changed"]),3)
        mod=self.out/"work"
        maps=fabric.read_maps(fabric.bindings(mod,self.rule)[0])
        self.assertEqual(maps["MaterialMap"][7,7,1],10)
        self.assertEqual(maps["NormalMap"][0,0,1],155)
        fabric.process(self.rule,mod=mod)
        with self.assertRaisesRegex(ValueError,"new output"):
            fabric.process(self.rule,self.out)
        for k,c in [("NormalMap",2),("Diffuse",3),("MaterialMap",2),("LightMap",0),("MaterialMap",1)]:
            p=mod/(k+".dds")
            buf=p.read_bytes()
            a=maps[k].copy()
            a[0,0,c]^=1
            Image.fromarray(a).save(p)
            checks=Checks({"H06"})
            checks.attempt("H06",garment.materials,{"fabric":self.rule,"parts":[]},{"materials":[]},mod,mod/"test.ini")
            self.assertNotEqual(checks.result()["summary"]["H06"],"clear")
            self.assertIn("channel drift" if c!=1 else "conversion mismatch",str(checks.rows["H06"]))
            p.write_bytes(buf)

    def test_mask(self):
        r=fabric.process(self.rule|dict(specular_mask=True),self.out)
        self.assertEqual(r["channels"]["LightMap"]["protected"],"RGA")
        self.assertEqual(len(r["changed"]),4)

    def test_invalid_inputs(self):
        with self.assertRaisesRegex(ValueError,"shared map scope"):
            fabric.process(self.rule|dict(draws=[]),self.out)
        with self.assertRaisesRegex(ValueError,"no opaque"):
            fabric.choose(self.rule|dict(query="missing"))
        s=self.ini.read_text()
        self.ini.write_text(s.replace("ref ResourceTopNormalMap","ref ResourceTopLightMap"))
        with self.assertRaisesRegex(ValueError,"unbound"):
            fabric.process(self.rule,self.out)
        self.ini.write_text(s)
        self.uv.write_bytes(bytes(60))
        with self.assertRaisesRegex(ValueError,"collapsed UV"):
            fabric.process(self.rule,self.out)
        self.assertFalse(self.out.exists())

if __name__=="__main__":
    unittest.main()
