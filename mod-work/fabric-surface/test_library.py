"""Safety and failure cases for the independent library and the copy builder."""
import json, unittest, tempfile
from pathlib import Path
import numpy as np
from PIL import Image
from apply_fabric import prepare, build, snapshot
from outfit import material, Outfit, TARGETS, OUT, measure
from substance import inspect

class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sweater=Outfit(*TARGETS['sweater'])

    def test_review_gate(self):
        rows=json.loads((OUT/'summary.json').read_bytes())['items']
        for row in rows:
            if row.get('review') or 'review' not in row:
                with self.assertRaises(ValueError):material(row['key'])

    def test_wrong_shader(self):
        with self.assertRaisesRegex(ValueError,'transmission'):
            prepare(self.sweater,'3DTextures/fabric-lace-020',None,True)

    def test_degenerate(self):
        with self.assertRaisesRegex(ValueError,'unusable'):
            measure(np.eye(3),np.zeros((3,2)),np.arange(3))

    def test_bad_scale(self):
        with self.assertRaisesRegex(ValueError,'repeat'):
            self.sweater.mesh('Body',[-1,120])

    def test_links(self):
        with self.assertRaisesRegex(ValueError,'new output'):
            build(self.sweater,'PolyHaven/knitted_fleece',self.sweater.root)

    def test_graph_output_names(self):
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            d=Path(tmp)
            for name in ('base_color','normal_directx','roughness'):
                Image.new('RGB',(1024,1024)).save(d/(name+'.png'))
            self.assertEqual(set(inspect(d)),{'Color','NormalDX','Roughness'})
            (d/'roughness.png').unlink()
            with self.assertRaisesRegex(ValueError,'incomplete'):inspect(d)

    def test_copies(self):
        for path in (OUT/'outfits').glob('*/audit.json'):
            record=json.loads(path.read_bytes())
            self.assertEqual(snapshot(path.parent/'copy'),record['output'])
            self.assertEqual(snapshot(Path(record['source']).parent),record['source_hashes'])
            self.assertTrue(record['viewer'])

if __name__=='__main__':unittest.main()
