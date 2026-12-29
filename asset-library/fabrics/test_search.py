import unittest
import json
import tempfile
from pathlib import Path
from PIL import Image
from features import load, directory, SLOTS
from search import arguments, search, sheet

class SearchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows=load()

    def query(self,*argv):
        return search(arguments(list(argv)),self.rows)['results']

    def test_index_and_blocks(self):
        self.assertEqual(len(self.rows),407)
        blocked=[r for r in self.rows if r.get('review')!=[]]
        self.assertEqual(len(blocked),26)
        for r in blocked:
            self.assertFalse(self.query(r['key']),r['key'])

    def test_intent(self):
        rows=self.query('아스트라 수녀복 검은색 무광 몸판 촘촘한 원단')
        self.assertGreaterEqual(len(rows),3)
        for r in rows:
            self.assertFalse(r['alpha'])
            self.assertGreaterEqual(r['roughness'],.65)
            self.assertGreaterEqual(r['detail'],.85)
            self.assertTrue(any('몸판' in why or '수녀복' in why for why in r['reasons']))
        self.assertIn('knit',self.query('벨리나 스웨터 두꺼운 니트')[0]['id'])
        self.assertIn('leather',self.query('매끄러운 검은색 유광 부츠')[0]['id'].lower())
        self.assertEqual(self.query('한복 방향성 광택','--native-flow')[0]['id'],'PolyHaven/crepe_satin')
        self.assertTrue(self.query('얇은 레이스 베일')[0]['alpha'])
        self.assertTrue(self.query('스판 신축성 있는 운동복')[0]['stretch_hint']=='신축')

    def test_constraints(self):
        rows=self.query('무광 검정 원단','--source-only')
        self.assertTrue(rows and all(not r['redye'] and max(r['rgb'])<=63 for r in rows))
        self.assertFalse(self.query('검정 무광 가죽','--source-only'))
        self.assertFalse(self.query('시폰'))
        self.assertFalse(self.query('없는재질XYZ'))
        self.assertFalse(self.query('레이스','--target','sweater'))
        with self.assertRaises(ValueError):self.query('투명 불투명')
        rows=self.query('불투명 레이스 제외','--roughness','.3','.52','--measured-size')
        self.assertTrue(rows and all(.3<=r['roughness']<=.52 and not r['alpha'] and r['tile_mm'] for r in rows))
        rows=self.query('레이스','--coverage','.3','.5','--target','sleeve')
        self.assertTrue(rows and all(.3<=r['coverage']<=.5 and r['route']=='hanbok-lace' for r in rows))

    def test_pattern(self):
        for term,expected in [('장미','rose'),('꽃무늬','floral'),('호피','leopard'),('하트','heart'),('마름모','diamond')]:
            matches=self.query(term+' 레이스')
            self.assertTrue(matches and all(expected in r['motifs'] for r in matches),term)
        self.assertTrue(all('floral' not in r['motifs'] for r in self.query('꽃무늬 없는 레이스')))

    def test_integrity(self):
        row=next(r for r in self.rows if r['key']=='PolyHaven/crepe_satin')
        bad=dict(row,hashes={**row['hashes'],'Diffuse.dds':'0'*64})
        out=search(arguments([row['key']]),[bad])
        self.assertFalse(out['results'])
        self.assertIn(row['key'],out['blocked'])

    def test_reference(self):
        for k in ('PolyHaven/crepe_satin','3DTextures/fabric-lace-020','3DTextures/fabric-knitted-003'):
            for view in ('fold.jpg','Diffuse.dds'):
                rows=self.query('--image',str(directory(k)/view),'--limit','1')
                self.assertEqual(rows[0]['id'],k)
            rows=self.query('--similar',k)
            self.assertTrue(rows and all(r['id']!=k for r in rows))
        self.assertIn('silk',self.query('--similar','PolyHaven/crepe_satin')[0]['id'])
        with self.assertRaises(ValueError):
            self.query('--image',str(directory(k)/'fold.jpg'),'--crop','-1','0','300','300')

    def test_package(self):
        out=search(arguments(['두꺼운 니트','--target','sweater','--limit','3']),self.rows)
        self.assertEqual(len(out['results']),3)
        for r in out['results']:
            self.assertEqual(r['maps'].keys(),SLOTS.keys())
            self.assertTrue(all(Path(p).is_file() for p in r['maps'].values()))
            self.assertIn(r['id'],r['apply_args_template'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'compare.png'
            sheet(out,p)
            with Image.open(p) as im:im.verify()
        json.dumps(out,allow_nan=False)

if __name__=='__main__':unittest.main()
