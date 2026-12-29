"""Unlabelled sources, duplicate suppression, explicit overrides and archive parity."""
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image
from common import ROOT,load,save
import garment
import harness
import intake
import wear


class Intake(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.job=self.root/'analysis'
        self.src=self.root/'original'
        self.src.mkdir()
        (self.src/'sub').mkdir()
        for f,c in [('a.png','red'),('b.jpg','green'),('sub/c.jpeg','blue'),('sub/d.png','white')]:
            Image.new('RGB',(40,60),c).save(self.src/f)
        shutil.copyfile(self.src/'a.png',self.src/'sub/copy.png')
        (self.src/'notes.txt').write_text('ignore this file')
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID='',CODEX_SESSION_ID=''))
        self.model=self.enterContext(patch('subscription_review.ask',side_effect=self.answer))

    def answer(self,prompt,images,schema,timeout):
        props=schema['properties']
        if 'roles' in props:
            return dict(roles=['photo','cover'])
        if 'labels' in props:
            self.assertEqual(len(images),1)
            return dict(design='dress',primary='m2',labels=['target','target','variant','unrelated'],
                        parts=['Sleeve'],reason='clear full view',reviewer='inventory')
        if 'layers' in props:
            return dict(design='dress',layers='upper',versions='one',uncertainties='none',reviewer='planner',
                        parts=[dict(part='Sleeve',structure='attached',materials=[dict(zone='outer',appearance='woven')],
                                    motion='unknown',evidence='b.jpg')])
        name=next((focus for focus in wear.FOCI if focus in prompt),'judge')
        return dict(versions=['main']*len(images),extra='none',reviewer=name,parts=[
            dict(part='Sleeve',layer='outer',default='worn',structure='attached',evidence='1',states=['visible']*len(images))])

    def check(self,src):
        with patch.object(sys,'argv',['harness.py','analyze',str(self.job),str(src)]),redirect_stdout(StringIO()):
            self.assertEqual(harness.cli(),0)
        rows=load(self.job/'sources.json')
        self.assertEqual(len(rows),5)
        self.assertEqual([r['name'] for r in rows if r.get('primary')],['b.jpg'])
        self.assertEqual([r['duplicate_of'] for r in rows if 'duplicate_of' in r],['a.png'])
        self.assertEqual(set(load(self.job/'wear.json')['images']),{'a.png','b.jpg'})
        self.assertEqual(load(self.job/'analysis.json')['parts'][0]['part'],'Sleeve')
        self.assertIn('b.jpg',(self.job/'analysis.html').read_text(encoding='utf8'))
        record=load(self.job/'wear.json')
        self.assertEqual(wear.photo_names(record),['b.jpg'])
        self.assertFalse(wear.eligible(record,'Sleeve','a.png'))
        self.assertEqual(self.model.call_count,7)
        intake.study(self.job,src)
        self.assertEqual(self.model.call_count,7)

    def test_folder(self):
        self.check(self.src)
        (self.src/'a.png').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'source changed'):intake.study(self.job,self.src)

    def test_zip(self):
        z=self.root/'nested.zip'
        with ZipFile(z,'w') as f:
            for p in self.src.rglob('*'):
                if p.is_file():f.write(p,p.relative_to(self.src))
        self.check(z)

    def test_seven_zip(self):
        try:exe=garment.seven_zip()
        except ValueError:self.skipTest('7z unavailable')
        archive=self.root/'set.7z'
        subprocess.run([exe,'a',str(archive),'.'],cwd=self.src,capture_output=True,check=True)
        self.check(archive)

    def test_manual_label_and_primary(self):
        self.job.mkdir()
        rows=[dict(name=n,outfit='') for n in sorted(garment.catalog(self.src))]
        rows[1].update(primary=True,outfit='explicit')
        rows[2]['outfit']='other'
        self.model.side_effect=None
        self.model.return_value=dict(design='dress',primary='m1',labels=['target','target','target'],
                                     parts=['Sleeve'],reason='full')
        result,_=intake.select(self.job,dict(source=self.src,goal='dress',outfit='explicit',
                           parts=[],review_items=[]),rows,(True,False,None,lambda:False))
        self.assertTrue(result[1]['primary'])
        self.assertEqual(result[2]['outfit'],'other')
        self.assertIn('"primary": ["m1"]',self.model.call_args.args[0])

    def test_incomplete_classification_not_committed(self):
        self.model.side_effect=None
        self.model.return_value=dict(design='dress',primary='m1',labels=['target'],parts=['Sleeve'],reason='full')
        with self.assertRaisesRegex(ValueError,'incomplete reference'):
            intake.study(self.job,self.src)
        self.assertFalse(any(r['outfit'] for r in load(self.job/'sources.json')))
        self.assertFalse((self.job/'analysis.json').exists())

    @unittest.skipUnless(os.name=='nt','Windows share modes')
    def test_locked_usage_write_recovers_without_another_call(self):
        import threading,run_limits
        self.job.mkdir()
        path=self.job/'usage.json'
        with run_limits.reserve(self.job,'wear-time',5):
            reader=path.open('rb')
            unlock=threading.Timer(.18,reader.close)
            unlock.start()
        unlock.join()
        result=run_limits.read(self.job)
        self.assertEqual(result['calls'],1)
        self.assertFalse(result['running'])

    def test_interrupted_usage_is_not_refunded(self):
        import run_limits
        save(self.job/'usage.json',dict(calls=2,seconds=8,running={'2':300}))
        lock=self.job/'direction'/'wear-time'/'request.lock'
        lock.parent.mkdir(parents=True)
        lock.touch()
        with self.assertRaisesRegex(ValueError,'active requests'):run_limits.resume_study(self.job)
        lock.unlink()
        run_limits.resume_study(self.job)
        run_limits.resume_study(self.job)
        self.assertEqual(run_limits.read(self.job),dict(calls=2,seconds=308,running={},chargedAtTimeout={'2':300}))
