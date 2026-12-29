from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import numpy as np

from common import Checks, ROOT, load, save
import chest
import harness


def skin(root, growth=0, sternum=0, abdomen=0, shift=0):
    root.mkdir()
    # Front and back surfaces, with the centre between two vertices.
    points, faces = [], []
    for front in (True,False):
        for z in range(0,1001,5):
            for i,x in enumerate((-110,-55,-5,5,55,110)):
                d = -60
                if front:
                    d = 65
                    if abs(x)==55:
                        d += (30+growth)*max(0,1-abs(z-880)/55)
                    if abs(x)==5:
                        d += sternum*(870<=z<=900) + abdomen*(830<=z<=845)
                k = len(points)
                points.append([x,-d-shift,z])
                if i and z:
                    faces.extend([k-7,k-6,k,k,k-1,k-7])
    np.asarray(points,'<f4').tofile(root/'skin.vb')
    np.asarray(faces,'<u4').tofile(root/'skin.ib')
    return dict(root=str(root),scale_mm=1,draws=[dict(part='skin',section='BodyA',
                format='R32_UINT',stride=12,count=len(faces),first=0,base=0,ib='skin.ib',vb='skin.vb')])


class ChestChecks(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.job=Path(tmp.name)
        self.ref=skin(self.job/'before')

    def inspect(self,layout):
        src=dict(mesh=layout,body_reference=chest.fingerprint(self.ref),build=None)
        c=Checks(['H03'])
        c.attempt('H03',chest.inspect_chest,self.job,dict(body_reference=self.ref),src,Path(layout['root']))
        result=c.result()
        result['clothJobs']={}
        return result,harness.next_steps(result,{},src)

    def test_regions_independent(self):
        for key,region in [('sternum','흉골'),('abdomen','명치')]:
            result,steps=self.inspect(skin(self.job/key,growth=24,**{key:12}))
            self.assertEqual(result['summary']['H03'],'failed')
            self.assertEqual(steps[0]['checks'],['chest/'+region])
            self.assertEqual(steps[0]['action'],'repair')

    def test_lobes_only_and_translation(self):
        result,_=self.inspect(skin(self.job/'after',growth=24,shift=17))
        self.assertTrue(result['allowed'],result)
        for row in result['checks']['H03']:
            self.assertEqual(row['evidence']['growth_mm'],[24,24])
            self.assertEqual(row['evidence']['forward_mm'],0)

    def test_missing_skin_is_not_a_pass(self):
        result,_=self.inspect(dict(root=str(self.job),draws=[]))
        self.assertEqual(result['summary']['H03'],'incomplete')
        c=Checks(['H03'])
        c.attempt('H03',chest.check,None,self.ref,self.job)
        self.assertEqual(c.result()['summary']['H03'],'incomplete')

    def test_harness_uses_export_and_locks_reference(self):
        from test_harness import fixture
        spec,data,mod,_=fixture(self.job)
        job=self.job/'job'
        # Only the exported skin has the bulge, the tailoring copy is clean.
        export=skin(self.job/'export',growth=24,sternum=12)
        for name in ('skin.ib','skin.vb'):
            (mod/name).write_bytes((Path(export['root'])/name).read_bytes())
            (Path(spec['mesh']['root'])/name).write_bytes((Path(self.ref['root'])/name).read_bytes())
        spec['mesh']['draws'].extend(export['draws'])
        spec['body_reference']=self.ref
        harness.initialize(job,spec)
        harness.bind(job,mod)
        data['candidate']=load(job/'candidate.json')['id']
        save(job/'measurements.json',data)
        report=harness.evaluate(job)
        self.assertEqual(report['summary']['H03'],'failed',report['checks']['H03'])
        self.assertTrue(any('chest/흉골' in step.get('checks',[]) for step in report['next']))
        (self.job/'before'/'skin.vb').write_bytes((mod/'skin.vb').read_bytes())
        self.assertEqual(harness.evaluate(job)['summary']['H03'],'incomplete')
