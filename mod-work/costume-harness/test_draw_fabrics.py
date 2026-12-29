import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from PIL import Image

from common import save, sha
import draw_fabrics
import panel


class Evidence(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.checks = SimpleNamespace(test=self.check)
        self.ini = self.root / "mod.ini"
        self.ini.write_text("[Draw]\nvb1 = tex\n[tex]\nfilename = uv.buf\nstride = 24\n")

    def check(self, stage, name, passed, *detail):
        self.assertTrue(passed, (stage, name, detail))

    def test_localized_labels(self):
        images = {}
        for name in ("preview.png", "atlas.png"):
            path = self.root / name
            Image.new("RGB", (2, 2)).save(path)
            images[name] = sha(path)
        labels = self.root / "labels.json"
        save(labels, dict(images=images, labels={"$a": "상의"}))
        spec = dict(toggles=[dict(var="$a", values=[0, 1])])
        data = dict(panel=dict(**images, theme_basis="금색", legibility="확인", rows=[
            dict(var="$a", label="상의", states={"0": "끔", "1": "켬"})]))
        args = (self.checks, self.root, self.ini, spec, data, sha(labels))
        panel.presentation(*args)
        spec["toggles"][0]["label"] = "하의"
        with self.assertRaisesRegex(ValueError, "localized label"):
            panel.presentation(*args)
        save(labels, dict(images=images, labels={"$a": "하의"}))
        with self.assertRaisesRegex(ValueError, "labels changed"):
            panel.presentation(*args)

    def test_separate_maps(self):
        np.arange(3, dtype="<u4").tofile(self.root / "mesh.ib")
        np.eye(3, dtype="<f4").tofile(self.root / "mesh.buf")
        uv = np.zeros((3, 12), dtype="<f2")
        uv[1, 2] = uv[2, 3] = 1
        uv.tofile(self.root / "uv.buf")
        command = "drawindexed = 3, 0, 0"
        refs, resources, original, files = [], [], {}, {}
        for i, kind in enumerate(draw_fabrics.MAPS):
            name = kind + ".dds"
            path = self.root / name
            image = Image.new("RGBA", (4, 4))
            image.putpixel((0, 0), (255, 42, i, 255))
            image.save(path)
            library = self.root / ("original-" + name)
            library.write_bytes(path.read_bytes())
            original[kind] = str(library)
            files[kind] = dict(name=name, sha=sha(path))
            refs.append(f"Resource\\ZZMI\\{kind} = ref map{i}")
            resources.extend([f"[map{i}]", f"filename = {name}"])
        path = self.root / "selection.json"
        save(path, dict(results=[dict(id="silk", maps=original)]))
        found = {"top": dict(part="A", split_required=True, manifest=str(path), selected="silk")}
        self.ini.write_text(self.ini.read_text() + "\n".join([
            "[Body]", *refs, r"run = CommandList\ZZMI\SetTextures", command, *resources]))
        draw = dict(part="A", section="Body", count=3, first=0, base=0, stride=12,
                    format="R32_UINT", ib="mesh.ib", vb="mesh.buf")
        item = dict(zone="top", selection="silk", draw=command, maps=files,
                    uv_resource="tex", uv_file="uv.buf")
        args = (self.checks, found, [dict(id="A", fabric_draws=[item])],
                dict(draws=[draw]), self.root, self.ini)
        self.assertEqual(draw_fabrics.verify(*args), {"top"})
        dest = self.root / files["NormalMap"]["name"]
        dest.write_bytes((self.root / "LightMap.dds").read_bytes())
        with self.assertRaisesRegex(ValueError, "texture changed"):
            draw_fabrics.verify(*args)
        files["NormalMap"]["sha"] = sha(dest)
        with self.assertRaisesRegex(ValueError, "fabric channel mismatch"):
            draw_fabrics.verify(*args)
