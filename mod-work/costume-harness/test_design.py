"""Offline checks for automatic discovery, hypothesis coverage, candidate anatomy and stale data."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from common import ROOT, load, save
import design
import direction as d
import figure

class DesignChecks(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.job=Path(tmp.name)
        self.enterContext(patch('controller.stopped',return_value=False))
        self.options=(True,False,None,lambda:False)

    def test_public_only_and_redirect(self):
        for url in ('http://localhost','https://127.0.0.1/a','https://[::1]','https://a@b','https://example.org:90/'):
            with self.assertRaises(ValueError):figure.parsed(url)
        with patch('figure.socket.getaddrinfo',return_value=[(0,0,0,'',('192.168.1.1',443))]), self.assertRaises(ValueError):
            figure.fetch('https://example.org')

    def test_product_metadata_and_no_invented_search(self):
        url='https://example.org/test'
        html=b'<title>item</title><img src="ad.jpg"><img ec-data-src="/item.jpg">'
        with patch('figure.fetch',return_value=(url,html)),patch.object(d.subscription_review,'ask',
                return_value=dict(identity='x',limits='unknown',sources=[],search_count=0)) as call:
            with self.assertRaisesRegex(ValueError,'missing web search'):
                figure.discover(self.job,url,self.options)
            self.assertEqual(load(self.job/'product.json')['photos'][0],'https://example.org/item.jpg')
            self.assertTrue(call.call_args.kwargs['search'])
            self.assertEqual(call.call_args.args[1],[])
            self.assertNotIn(str(self.job),call.call_args.args[0])

    def test_evidence_change(self):
        (self.job/'supplement').mkdir()
        img=self.job/'supplement'/'a.png'
        img.write_bytes(b'changed')
        save(self.job/'product.json',{})
        save(self.job/'supplement.json',dict(key=d.digest([{},{}]),images=[dict(name=img.name,sha='wrong')]))
        with patch('figure.discover',return_value={}), self.assertRaisesRegex(ValueError,'changed research'):
            figure.collect(self.job,'https://example.org',self.options)

    def test_incomplete_hypotheses_not_accepted(self):
        img=self.job/'photo.jpg'
        img.write_bytes(b'placeholder')
        draft=dict(shape='a',questions=[dict(area='band',seen='1',first='a',second='b',falsify='side')])
        with patch.object(d.subscription_review,'ask',side_effect=[
                draft,dict(resources=[],conclusions=[],omissions='none',body_target='a')]),self.assertRaisesRegex(ValueError,'missing rebuttal'):
            design.prepare(self.job,'target',[img],self.options)
        self.assertFalse((self.job/'construction.json').exists())

    def test_body_and_chart(self):
        import numpy as np
        root=self.job
        np.array([[-15,10,10],[15,10,10],[0,-8,10],[0,0,130]],dtype='<f4').tofile(root/'skin.buf')
        np.array([0,1,3,1,2,3,2,0,3],dtype='<u4').tofile(root/'skin.ib')
        row=dict(section='BodyA',part='skin',ib='skin.ib',vb='skin.buf',stride=12,
                 format='R32_UINT',first=0,count=9,base=0)
        mesh=dict(root=str(root),scale_mm=1,draws=[row,dict(row,part='plate')])
        path=design.silhouette(root,mesh,root,True)
        self.assertEqual(path,design.silhouette(root,mesh,root,False))
        self.assertEqual(len(load(path.with_suffix('.json'))['sections']),720)
        self.assertEqual(len(design.part_charts(root,mesh,root,True)),1)
        info=dict(parts=['plate'],latest='',refine={})
        with patch('design.prepare',return_value=({},[path])),patch.object(d.subscription_review,'ask',
                side_effect=lambda p,i,s,t:{key:'preserve' for key in s['properties']}):
            design.production(root,dict(body_reference=mesh,goal='test'),info,[path],self.options)
        self.assertEqual(info['bodyPlan']['legs'],'preserve')
        path.write_bytes(b'stale')
        with self.assertRaisesRegex(ValueError,'skin chart changed'):
            design.silhouette(root,mesh,root,False)

    def test_capture_survives_source_cleanup(self):
        source=self.job/'one.png'
        source.write_bytes(b'initial')
        shots=design.retain_views(self.job,[source,source])
        self.assertEqual(shots['view1'],shots['view2'])
        source.write_bytes(b'new version')
        self.assertEqual(shots['view1'].read_bytes(),b'initial')

    def test_baseline_is_not_a_body_lock(self):
        photo=self.job/'sample.png'
        photo.write_bytes(b'fixture')
        locked='골반만 확정했어'
        decision={k:dict(status='match',lock='none',evidence='front',change='none',verify='side')
                  for k in design.ANATOMY['properties']}
        decision['pelvis'].update(status='preserve',lock=locked)
        decision['thorax'].update(status='defect',change='reshape then refit')
        with patch.object(d.subscription_review,'ask',return_value=decision):
            plan=dict(goal='의상을 입혀봐',baseline='approved')
            with self.assertRaisesRegex(ValueError,'missing user body constraint'):
                design.anatomy(self.job,dict(plan=plan),[photo],self.options)
            for source in [dict(latest=locked),dict(refine=dict(preserve=locked))]:
                inputs=dict(plan=dict(plan,**design.constraints(source)))
                body=design.anatomy(self.job,inputs,[photo],self.options)
                report=dict(body=body,inputs=inputs,structure=dict(other=dict(status='match'),checks=[]))
                report['issues']=design.issues(report)
                result=dict(action='ready',tasks=[])
                design.integrate(dict(checks=[]),result,report)
                self.assertEqual(set(result['bodyPreserve']),{'pelvis'})
                self.assertEqual(result['action'],'revise')
                self.assertEqual([r['part'] for r in result['tasks']],['design/thorax'])

    def test_missing_reference_and_optional_features(self):
        report=dict(inputs=dict(plan=dict(bodyPlan=dict(missing='no reference'))),
            body=dict(feet=dict(status='preserve')),structure=dict(other=dict(status='match'),checks=[]))
        self.assertEqual({r['area'] for r in design.issues(report)},{'body_reference','candidate_skin'})
        report['inputs'].update(chart=1,plan=dict(bodyPlan={}))
        self.assertEqual(design.issues(report),[])
