"""Offline regression tests. No subscription or installed mod required."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
import fabric_finish as ff
import fabric_bake as bake
from common import ROOT,save,tree,digest

class FinishTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.job=Path(tmp.name)
        self.im=Image.new('RGB',(100,100),'#323240')
        self.spec=dict(spec=dict(source='fixture'),media={})

    def test_masks(self):
        poly=dict(kind='polygon',xy=[0,0,980,0,980,980,0,980],width=0)
        hole=dict(kind='hole',xy=[200,200,750,200,750,750,200,750],width=0)
        rule=dict(treatment='thread',paths=[poly,hole],isolate='shape',tolerance=0)
        a,h=bake.pattern(self.im,rule)
        self.assertEqual(a[512,512],0)
        self.assertEqual(a[100,100],1)
        rule.update(paths=[dict(kind='stroke',xy=[200,200,800,800],width=12),
                           dict(kind='dots',xy=[700,110],width=25)])
        b,_=bake.pattern(self.im,rule)
        self.assertTrue(b[512,512]>.95 and b.mean()<.04)
        rule['paths'][0]['xy'][0]=-4
        with self.assertRaisesRegex(ValueError,'invalid trace'):bake.pattern(self.im,rule)
        rule.update(paths=[poly],isolate='peaks',tolerance=50)
        with self.assertRaisesRegex(ValueError,'empty'):bake.pattern(self.im,rule)
        self.im.putpixel((40,40),(255,255,255))
        a,_=bake.pattern(self.im,rule)
        self.assertLess(a.mean(),.001)
        rule.update(isolate='color',sample=[255,255,255])
        a,_=bake.pattern(self.im,rule)
        self.assertLess(a.mean(),.001)

    def test_adaptive_patch_and_clear_alpha(self):
        q=np.zeros((1024,1024,4),'u1')
        q[384:448,128:192,3]=255
        self.assertEqual(bake.donor_patch(q,q,'film'),(128,384,64,64))
        q[:,:,:3]=67
        raw=bake.compress(q[:8,:8],'Diffuse')
        self.assertFalse(bake.pack.decode(99,(8,8,raw))[:,:,3].any())

    def test_bright_transmission_and_coverage(self):
        dev=object.__new__(bake.CoverageRenderer)
        dark=np.array([[[8.,8.,8.,.5]]],'f')
        light=dark.copy()
        light[:,:,:3]+=.5078125
        with patch.object(bake.render.Renderer,'render',side_effect=[dark,dark,light]):
            self.assertEqual(dev.lit_error(),.0078125)
        light[:,:,:3]+=.04
        with patch.object(bake.render.Renderer,'render',side_effect=[dark,dark,light]):
            with self.assertRaisesRegex(ValueError,'FP16'):dev.lit_error()
        light[:,:,3]=1
        with patch.object(bake.render.Renderer,'render',side_effect=[dark,dark,light]):
            with self.assertRaisesRegex(ValueError,'background'):dev.lit_error()

    def test_develop_retry_only_failed_and_bound(self):
        items={k:dict(stamp=k,data=dict(label=k,finding='test')) for k in ('arm','trim','hem')}
        def plan(job,pending,retry,prior):
            return {k:dict(analyst='planner',layers=[dict(label='layer')]) for k in pending}
        def build(item,p,lab,stamp):
            return dict(plan=p,sheet='dummy')
        def response(keys):
            return dict(reviewer='review',parts=[dict(part=k,state=verdict,reason='specific issue') for k,verdict in keys])
        review=[response([('arm','candidate'),('trim','revise'),('hem','hold')]),response([('trim','revise')])]
        with patch.object(ff,'prepare',return_value=items),patch.object(ff,'proposals',side_effect=plan) as calls, \
             patch.object(ff,'build',side_effect=build),patch.object(ff,'ask',side_effect=review), \
             patch.object(ff.garment,'catalog',return_value={}):
            result=ff.develop(self.job,self.spec,{})
            self.assertEqual(len(calls.call_args_list),2)
            self.assertEqual(list(calls.call_args_list[1].args[1]),['trim'])
            self.assertEqual(result['trim']['state'],'hold')
            self.assertEqual(result['trim']['previous']['state'],'revise')
            self.assertEqual(result['arm']['state'],'candidate')
            self.assertNotIn('previous',result['hem'])

    def test_cache_rejects_changed_board_or_output(self):
        self.im.save(self.job/'detail.png')
        item=dict(stamp='test',folder=self.job,photo=self.job/'detail.png',data=dict(rows=['PolyHaven/crepe_satin']))
        plan=dict(layers=[dict(row=1)])
        def generate(folder,*args):
            (folder/'a.dds').write_bytes(b'test')
            return [{}]
        with patch.object(ff,'panel'),patch.object(bake.Lab,'run',side_effect=generate) as run:
            result=ff.build(item,plan,lambda:object.__new__(bake.Lab),'version')
            ff.build(item,plan,None,'version')
            self.assertEqual(run.call_count,1)
            (Path(result['sheet']).parent/'a.dds').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed developed'):ff.build(item,plan,None,'version')
            with self.assertRaisesRegex(ValueError,'unavailable substrate'):ff.build(item,dict(layers=[dict(row=0)]),None,'version')

    def test_replay_and_stale_handoff(self):
        found={'trim':dict(state='no_match',ids=['a'])}
        place=self.job/'fabric-finish'/'input'/'token'
        place.mkdir(parents=True)
        sheet=place/'panel.png'
        self.im.save(sheet)
        row=dict(input='input',token='token',state='candidate',sheet=str(sheet),files=tree(place),
                 plan=dict(analyst='design'),reviewer='comparison')
        save(self.job/'fabric-finish'/'results.json',dict(engine=ff.version(),inputs=digest(found),zones={'trim':row}))
        self.assertEqual(ff.recorded(self.job,found),{'trim':row})
        self.assertEqual(ff.recorded(self.job,{'other':{}}),{})
        sheet.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'stale material proof'):ff.recorded(self.job,found)

    def test_no_call_for_direct_match_or_explicit_alternative(self):
        with patch.object(ff.rf,'observations',return_value=[dict(part='pin',name='ref.jpg',
                  analyst='previous',fabric_alternative='manual',fabric_pick=dict(asset=None))]), \
             patch.object(ff,'ask',side_effect=AssertionError('unexpected call')):
            found=dict(pin=dict(state='no_match',ids=['a']),shell=dict(state='candidates',ids=['b']))
            self.assertEqual(ff.develop(self.job,self.spec,found),{})
