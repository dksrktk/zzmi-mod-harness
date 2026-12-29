"""Integration tests use a frozen QA example and throwaway panel outputs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import shutil
import subprocess
import sys

from common import ROOT, PANEL, Checks, read, sha
from harness import panel_build
import panel

QA = ROOT.parent/"zzmi-panel/qa"
SPEC = dict(active="$active", toggles=[
    dict(var="$arms",binding="KeyArms",values=[4,0,2]),
    dict(var="$belt",binding="KeyBelt",values=[1,0])])


class Panel(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory(dir=ROOT)
        self.addCleanup(d.cleanup)
        self.work = Path(d.name)
        self.ini = self.work/"test.ini"
        self.original = read(QA/"out/patch/test.ini")
        self.ini.write_text(self.original, encoding="utf8")

    def test_H12_interactions(self):
        checks = Checks()
        panel.simulate(checks,self.ini,SPEC)
        self.assertEqual(checks.result()["summary"]["H12"],"clear",checks.rows["H12"])
        for old,new in [("$zpCX >= 0 ","$zpCX >= 770 "),
                        ("$arms = 2","$arms = 4"),("if $active == 1 && ($zpOpen","if 1 == 1 && ($zpOpen"),
                        ("$zpOpen = 1 - $zpOpen","$zpOpen = 1")]:
            self.assertIn(old,self.original)
            self.ini.write_text(self.original.replace(old,new),encoding="utf8")
            c = Checks()
            panel.simulate(c,self.ini,SPEC)
            self.assertEqual(c.result()["summary"]["H12"],"failed",old)

    def test_H11_removed_draw(self):
        self.ini.write_text(self.original.replace("drawindexed = 3,0,0",""),encoding="utf8")
        c = Checks()
        panel.toggles(c,self.ini,SPEC,QA/"test.ini")
        self.assertEqual(c.result()["summary"]["H11"],"failed")
        self.assertIn("draw branches preserved",[r["check"] for r in c.rows["H11"] if r["status"]=="failed"])

    def test_H12_build_and_boundary(self):
        # Add a real branch for the belt which the two-row UI-only example lacks.
        before = self.work/"source.ini"
        before.write_text(read(QA/"test.ini")+"\nif $belt == 1\n drawindexed = 3,3,0\nendif\n",encoding="utf8")
        out = self.work/"out"
        panel_build(QA/"test2.json",before,out)
        ini = out/"patch/source.ini"
        c = Checks()
        panel.toggles(c,ini,SPEC,before)
        panel.inspect(c,out,ini,SPEC)
        labels = dict(toggles=[dict(p,label=k) for p,k in zip(SPEC["toggles"],["팔 스타일","벨트"])])
        style = {"panel":{"theme_basis":"QA","legibility":"fixture",
                         "preview.png":sha(out/"preview.png"),"atlas.png":sha(out/"atlas.png"),
                         "rows":[dict(var="$arms",label="팔 스타일",key="no_modifiers 1",states={"4":"버니","0":"맨팔","2":"오리진"}),
                                 dict(var="$belt",label="벨트",key="ctrl no_alt no_shift vk_numpad2",states={"1":"켜기","0":"끄기"})]}}
        panel.presentation(c,out,ini,labels,style)
        for stage in ("H11","H12"):
            self.assertEqual(c.result()["summary"][stage],"clear",c.rows[stage])
        ini.write_text(read(ini).replace("$zpCX >= 20 ","$zpCX >= 21 ",1),encoding="utf8")
        bad = Checks()
        panel.inspect(bad,out,ini,SPEC)
        self.assertEqual(bad.result()["summary"]["H12"],"failed")

    def test_H12_layout_samples(self):
        for case in ["verified","verified/nine","qa/out"]:
            subprocess.run([sys.executable,"-B","-I",str(PANEL/"check.py"),str(QA.parent/case)],check=True)
