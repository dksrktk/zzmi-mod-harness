"""Temporal evidence tests with a private, synthetic clip and no external services."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
from common import ROOT,load,save,sha
import direction as d
import garment
import run_limits
import stop_guard
import video_evidence as video
import wear


class Video(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.job=Path(tmp.name)
        self.enterContext(patch.dict(os.environ,CODEX_THREAD_ID='',CODEX_SESSION_ID=''))
        imgs=[]
        for i in range(45):
            arr=np.zeros((64,96,3),dtype=np.uint8)
            arr[14:47,3+i:33+i]=[180,80,60]
            if i==7:arr[:]=255
            imgs.append(Image.fromarray(arr))
        self.file=self.job/'sample.gif'
        imgs[0].save(self.file,save_all=True,append_images=imgs[1:],duration=40,loop=0)
        spec=dict(goal='test',source=str(self.file),outfit='test',parts=[dict(id='sleeve')],review_items=[])
        self.frozen=dict(spec=spec,media=garment.catalog(self.file))
        save(self.job/'sources.json',[dict(name=self.file.name,outfit='test')])

    def test_transient_and_tail(self):
        folder,doc=video.timeline(self.job,self.file,(True,False,None,lambda:False))
        rows=doc['frames']
        self.assertEqual(len(rows),45)
        self.assertTrue(rows[7]['cut'])
        self.assertNotIn('flow',rows[7])
        series=video.profile(doc)
        self.assertEqual(len(series),doc['summary']['overview'])
        self.assertTrue(any(p['cut'] and p['localPx'] is None for p in series))
        for i in (0,6,7,8,44):self.assertIn('sheet',rows[i])
        self.assertEqual(sum(s['count'] for s in doc['sheets']),doc['summary']['detail'])
        self.assertGreaterEqual(doc['summary']['detail'],26)
        (folder/doc['sheets'][0]['name']).write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'changed video evidence'):
            video.timeline(self.job,self.file,(False,False,None,lambda:False))

    def test_video_archive_and_damaged_cache(self):
        from zipfile import ZipFile
        archive=self.job/'video.zip'
        with ZipFile(archive,'w') as z:z.write(self.file,'sub/sample.gif')
        cached=garment.reference_file(archive,'sub/sample.gif',self.job)
        cached.write_bytes(bytes(cached.stat().st_size))
        self.assertEqual(sha(garment.reference_file(archive,'sub/sample.gif',self.job)),sha(self.file))

    def test_tracking_separates_dominant_and_relative_motion(self):
        cv=video.backend()
        a=np.random.default_rng(4).integers(0,256,(180,240),np.uint8)
        b=np.roll(a,3,1)
        first=video.motion(cv,a,b)
        self.assertAlmostEqual(first['dx'],3,delta=.4)
        b[45:140,52:152]=np.roll(a,9,1)[45:140,52:152]
        second=video.motion(cv,a,b)
        self.assertAlmostEqual(second['dx'],3,delta=.5)
        self.assertGreater(second['local90'],first['local90']+2)

    def test_all_stages_and_cached_replay(self):
        def answer(prompt,images,schema,timeout):
            props=schema['properties']
            if 'motion' in props:
                result=dict(motion='changes',fabric='gloss',limitations='limits',reviewer='reader')
                for k,s in props.items():
                    if k.startswith('panel_'):
                        result[k]=dict(change='<script>unsafe</script>',frames=s['properties']['frames']['items']['enum'])
                return result
            n=props['versions']['minItems']
            self.assertGreater(n,len(images))
            reviewer=next((s for s in wear.FOCI if s in prompt),'judge')
            if reviewer=='judge':self.assertIn('timeEvidence',prompt)
            return dict(versions=['main']*n,parts=[dict(part='sleeve',layer='outer',default='worn',
                states=['visible']*n,structure='cuff',evidence='1')],reviewer=reviewer,extra='none')
        with patch.object(d.subscription_review,'ask',side_effect=answer) as model:
            record=wear.analyze(self.job,self.frozen,True)
            self.assertEqual(wear.analyze(self.job,self.frozen),record)
            self.assertEqual(model.call_count,5)
        self.assertIn(self.file.name,wear.brief_data(record)['temporal'])
        self.assertIn(7,record['videos'][self.file.name]['landmarks'])
        for key,row in record['images'].items():
            shot=dict(reference=self.file.name,frame=key)
            self.assertEqual(sha(wear.shot_image(self.job,self.file,shot,record)),row['sha'])
        report=(self.job/'video-report.html').read_text('utf8')
        self.assertIn('data-start=',report)
        self.assertNotIn('<script>unsafe',report)
        self.assertIn(self.file.as_uri(),report)

    def test_study_stop_preserves_direct_control(self):
        with patch.dict(os.environ,CODEX_THREAD_ID='session'),patch.object(stop_guard,'STATES',self.job/'sessions'):
            path=stop_guard.session_file('session')
            save(path,dict(mode='direct',turn='1',jobs={}))
            stop=run_limits.study_stop(self.job)
            with run_limits.reserve(self.job,'wear-time',5,stopped=stop):pass
            with self.assertRaises(ValueError):
                with run_limits.reserve(self.job,'H14',5,stopped=stop):self.fail()
            save(path,dict(mode='direct',turn='2',jobs={}))
            self.assertTrue(stop())
            with self.assertRaises(ValueError):
                with run_limits.reserve(self.job,'wear-time',5,stopped=stop):self.fail()
            save(self.job/'candidate.json',{})
            with self.assertRaises(ValueError):run_limits.study_stop(self.job)
