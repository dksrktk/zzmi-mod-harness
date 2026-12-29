"""Regression controls for H13 and the independent hand-off."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from common import ROOT, Checks, digest, read, sha
import review
from test_harness import fixture, MEDIA


class Visual(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.job=Path(temp.name)
        self.spec,self.data,_,_=fixture(self.job)
        self.shot=self.data["shots"][0]
        self.shot["candidate"]="test-candidate"
        self.part=self.shot["comparisons"][0]

    def check(self,status):
        c=Checks(["H13"])
        packet=c.attempt("H13",review.board,self.spec,self.data,self.job,"test-candidate",{"001.jpg":True})
        self.assertEqual(c.result()["summary"]["H13"],status,c.rows)
        self.assertEqual(packet is not None,status=="clear")
        return packet

    def test_unresolved_even_with_clear_flags(self):
        for note in ("오른쪽 고리가 뜬다. 앞자락은 원본보다 밑단이 좁다.",
                     "The accessory is missing.", "가장자리 천이 피부를 관통한다."):
            self.shot["finding"]=note
            self.check("failed")
        self.shot["finding"]="등 장식이 매듭을 가린다."
        self.check("incomplete")
        self.shot["finding"]="전체 윤곽이 일치한다."
        self.part.update(finding="triangle deformation",status="failed")
        self.check("failed")
        self.assertFalse((self.job/"blind.json").exists())

    def test_no_implicit_approval(self):
        for row,field in ((self.shot,"status"),(self.shot,"comparisons"),(self.part,"finding"),
                          (self.part,"status"),(self.shot,"image_sha"),(self.shot,"reference_sha")):
            previous=row.pop(field)
            self.check("incomplete")
            row[field]=previous
        self.shot["image_sha"]="old"
        self.check("incomplete")
        self.shot["camera"]["width"]+=1
        self.check("failed")

    def test_required_parts_and_locations(self):
        for field,box in (("reference_box",[-1,0,30,50]),("box",self.shot["box"]),
                          ("box",[0,0,651,940]),("box",[0,0,1.5,10]),("box",[10,10,140,130])):
            old=self.part[field]
            self.part[field]=box
            self.check("incomplete")
            self.part[field]=old
        self.spec["parts"].append({"id":"extra"})
        self.check("incomplete")

    def test_region_review_and_blinding(self):
        first=self.check("clear")
        self.part["finding"]="private maker details"
        packet=self.check("clear")
        self.assertNotEqual(digest(first),digest(packet))
        self.assertNotIn("private maker details",read(self.job/"blind.json"))
        self.assertIn('viewBox="160 350 300 270"',read(self.job/"compare.html"))
        other=MEDIA/"see1.jpg"
        from garment import image_size
        w,h=image_size(other)
        self.data["shots"].append(dict(self.shot,key="side",image=str(other),image_sha=sha(other),
            camera=dict(self.shot["camera"],width=w,height=h),box=[0,0,w,h]))
        packet=self.check("clear")
        obs=dict(view="front",part="skirt",reference="001.jpg",status="clear",finding="reviewed")
        response=dict(packet=digest(packet),reviewer="reviewer",status="clear",observations=[obs])
        for expected in ("incomplete","clear","failed"):
            c=Checks(["H14"])
            review.independent(c,packet,response,"maker")
            self.assertEqual(c.result()["summary"]["H14"],expected,c.rows)
            if expected=="incomplete":
                response["observations"].append(dict(obs,view="side"))
            else:
                obs["finding"]="밑단이 원본보다 좁다."
