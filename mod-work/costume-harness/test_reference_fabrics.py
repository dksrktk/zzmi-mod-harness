"""Offline library integration. No reviewer, external model or install."""
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import unittest
from unittest.mock import patch
from common import ROOT, Checks, load, save
import harness as h
import inspection
import reference_fabrics as rf
from test_harness import fixture

class ReferenceFabrics(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ',CODEX_THREAD_ID='',CODEX_SESSION_ID=''))
        temp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.spec,self.data,self.mod,_=fixture(self.root)
        self.job=self.root/'job'
        self.spec.update(scope='material',baseline=str(self.mod),allow=[])
        self.spec.pop('install')
        self.spec.pop('mesh')
        self.obs=self.data['observations'][0]
        self.obs.update(finding='하얀 꽃무늬 레이스 소매',fabric_crop=[20,30,310,260])

    def begin(self):
        h.initialize(self.job,self.spec)
        self.plan=h.plan(self.job)
        save(self.job/'sources.json',self.data['sources'])
        save(self.job/rf.INPUT,self.data['observations'])

    def test_zip_before_bind_and_pin(self):
        path=self.root/'photo.zip'
        with ZipFile(path,'w') as z:z.write(self.spec['source'],self.obs['name'])
        self.spec['source']=str(path)
        self.begin()
        result=inspection.survey(self.job,self.plan)
        self.assertEqual(result['errors'],{})
        row=result['fabrics']['skirt']
        self.assertTrue(row['ids'])
        self.assertTrue(all('lace' in k.lower() for k in row['ids']))
        self.assertTrue(Path(row['comparison']).is_file())
        self.assertIn('원단 후보',Path(result['gallery']).read_text(encoding='utf8'))
        report=load(row['manifest'])
        self.assertEqual(report['reference']['crop'],self.obs['fabric_crop'])
        self.assertIn('dye',report['results'][0]['images'])
        self.obs['fabric_id']=row['ids'][0]
        save(self.job/rf.INPUT,self.data['observations'])
        inspection.survey(self.job,self.plan)
        key=h.bind(self.job,self.mod)
        draft=inspection.measure(self.job,self.plan,h.candidate(self.job,self.plan))
        self.assertEqual(load(draft['draft'])['observations'],self.data['observations'])
        self.data.update(candidate=key,shots=[])
        self.data['materials'][0]['fabric_id']='wrong'
        save(self.job/'measurements.json',self.data)
        self.assertNotEqual(h.evaluate(self.job)['summary']['H06'],'clear')
        self.data['materials'][0]['fabric_id']=self.obs['fabric_id']
        save(self.job/'measurements.json',self.data)
        end=h.evaluate(self.job)
        self.assertEqual(end['fabrics']['skirt']['search'],row['search'])
        self.assertEqual(end['summary']['H02'],'clear')
        self.assertEqual(end['summary']['H06'],'clear')
        self.assertFalse(end['allowed'])

    def test_changes_and_rejection(self):
        self.obs.update(fabric_query='무광 정장')
        self.begin()
        first=rf.collect(self.job,self.plan,self.data)['skirt']
        self.obs['fabric_crop'][0]+=12
        next_row=rf.collect(self.job,self.plan,self.data)['skirt']
        self.assertNotEqual(first['search'],next_row['search'])
        self.obs.update(fabric_id=first['ids'][0],fabric_query='새틴')
        with self.assertRaisesRegex(ValueError,'shortlist'):rf.collect(self.job,self.plan,self.data)
        self.obs.pop('fabric_id')
        self.obs['fabric_crop'][2]=999
        with self.assertRaisesRegex(ValueError,'outside observation'):rf.collect(self.job,self.plan,self.data)
        self.data['sources'][0]['outfit']='another'
        with self.assertRaisesRegex(ValueError,'wrong outfit'):rf.collect(self.job,self.plan,self.data)

    def test_absent_match_and_protected_scopes(self):
        self.begin()
        self.obs['fabric_query']='존재하지않는원단XYZ'
        c=Checks(['H02'])
        found=rf.check(c,self.job,self.plan,self.data)
        self.assertEqual(found['skirt']['state'],'no_match')
        self.assertFalse(c.result()['allowed'])
        for scope in ('panel','physics','verify','diagnose'):
            self.assertFalse(rf.enabled(dict(scope=scope)))
        self.assertTrue(all(rf.enabled(dict(scope=s)) for s in ('new','refine','material')))

    def test_video_and_nonfabric(self):
        self.begin()
        _,_,sel=rf.library()
        self.assertIsNone(rf.request(self.spec,dict(id='metal-buckle'),{},sel))
        obs=dict(name='clip.mov',part='skirt',view='front',seconds=[1,2],finding='새틴')
        frozen=dict(self.plan,media={'clip.mov':'fixture'})
        row=rf.collect(self.job,frozen,dict(observations=[obs],sources=[dict(name='clip.mov',outfit='Test')]))['skirt']
        self.assertEqual(row['mode'],'text')
        self.assertEqual(row['ids'],['PolyHaven/crepe_satin'])

    def test_vision_selection_replay_and_edit(self):
        self.begin()
        save(self.job/rf.INPUT,[])
        first=dict(reviewer='analysis',parts=[dict(part='skirt',note='',materials=[
            dict(zone='shell',label='겉감',image=1,view='front',finding='반사와 주름',
                 queries=['새틴','실크'],box=[0,0,900,900],sample=[50,100,600,650])])])
        second=dict(reviewer='selector',parts=[dict(part='skirt',row=2,reason='두 번째 결')])
        with patch('subscription_review.ask',side_effect=[first,second]) as call:
            a=inspection.survey(self.job,self.plan,subscription=True)
            self.assertFalse(a['errors'],a['errors'])
            row=a['fabrics']['skirt']
            self.assertEqual(row['selected'],row['ids'][0])
            self.assertNotEqual(row['selected'],'PolyHaven/crepe_satin')
            self.assertEqual(len(call.call_args_list[1].args[1]),2)
            again=inspection.survey(self.job,self.plan,subscription=True)
            self.assertEqual(a['fabrics'],again['fabrics'])
            self.assertEqual(call.call_count,2)
            self.data['observations']=rf.observations(self.job)
            self.assertEqual(rf.check(Checks(['H02']),self.job,self.plan,self.data),a['fabrics'])
            self.data['observations'][0]['fabric_pick']['asset']='fabricated'
            with self.assertRaisesRegex(ValueError,'stale'):rf.check(Checks(['H02']),self.job,self.plan,self.data)

    def test_independent_layers(self):
        self.begin()
        save(self.job/rf.INPUT,[])
        shell=dict(zone='shell',label='겉감',image=1,view='front',finding='유광 표면',
                   queries=['새틴'],box=[0,0,900,900],sample=[50,100,350,550])
        lining=dict(shell,zone='lining',label='안감',sample=[450,100,800,550])
        lace=dict(shell,zone='lace',label='가장자리',queries=['레이스'],sample=[])
        first=dict(reviewer='analysis',parts=[dict(part='skirt',note='',materials=[shell,lining,lace])])
        detail=dict(reviewer='detail',parts=[dict(part='skirt::lace',sample=[10,600,12,800],reason='가는 띠')])
        second=dict(reviewer='selector',parts=[dict(part='skirt::'+k,row=n,reason=k)
                                                for k,n in [('lace',0),('lining',1),('shell',1)]])
        development=dict(reviewer='planner',parts=[dict(part='skirt::lace',layers=[],reason='insufficient detail',limit='')])
        with patch('subscription_review.ask',side_effect=[first,detail,second,development]) as call:
            a=inspection.survey(self.job,self.plan,subscription=True)
            self.assertFalse(a['errors'],a['errors'])
            self.assertEqual(a['developed']['skirt::lace']['state'],'hold')
            found=a['fabrics']
            self.assertEqual(set(found),{'skirt::shell','skirt::lining','skirt::lace'})
            self.assertEqual(len({r['manifest'] for r in found.values()}),3)
            outer,inner,trim=[found['skirt::'+k] for k in ('shell','lining','lace')]
            self.assertNotEqual(outer['sample'],inner['sample'])
            self.assertNotEqual(outer['pool'],inner['pool'])
            self.assertEqual(outer['selected'],inner['selected'])
            self.assertTrue(outer['selected'])
            self.assertTrue(trim['ids'])
            self.assertEqual((trim['mode'],trim['state'],trim['selected']),('text','no_match',None))
            self.assertIsNone(load(trim['manifest'])['reference']['crop'])
            self.assertTrue(Path(trim['detail']).is_file())
            self.assertEqual(inspection.survey(self.job,self.plan,subscription=True)['fabrics'],found)
            self.assertEqual(call.call_count,4)
        rows=rf.observations(self.job)
        self.data['observations']=rows
        c=Checks(['H02'])
        self.assertEqual(rf.check(c,self.job,self.plan,self.data),found)
        self.assertFalse(c.result()['allowed'])
        rows.reverse()
        rows[0]['fabric_alternative']='별도 자수'
        self.assertEqual(rf.collect(self.job,self.plan,self.data),found)
        rows[1]['fabric_pick']=rows[2]['fabric_pick']
        with self.assertRaisesRegex(ValueError,'changed fabric pool'):
            rf.collect(self.job,self.plan,self.data)
        with self.assertRaisesRegex(ValueError,'stale'):
            rf.check(Checks(['H02']),self.job,self.plan,self.data)

    def test_alternate_weaves_keep_opacity_within_zone(self):
        import fabric_analysis as fa
        search,features,selection=rf.library()
        alternatives=['검정 은은한 광택 니트 스타킹','블랙 반투명 나일론 스타킹','검정 매끈한 신축 저지']
        packet=fa.pool(search,selection,features.load(),alternatives,None)
        self.assertTrue(packet['results'])
        self.assertTrue(all(r['alpha'] and r['coverage']<=.98 for r in packet['results']))
        self.assertTrue(all('투명' in selection.parse(q)['traits'] for q in fa.material_queries(selection,alternatives)))
        self.assertEqual(fa.material_queries(selection,['새틴']),['새틴'])
        with self.assertRaisesRegex(ValueError,'conflicting opacity'):
            fa.material_queries(selection,['반투명 레이스','불투명 안감'])

    def test_manual_choice_preserves_other_zones_and_batches(self):
        self.obs.update(fabric_query='새틴',fabric_id='PolyHaven/crepe_satin')
        self.begin()
        zones=[dict(zone='panel_'+str(i),label='패널',image=1,view='front',finding='광택',
                    queries=['새틴'],box=[0,0,990,990],sample=[20+110*i,100,100+110*i,500])
               for i in range(8)]
        first=dict(reviewer='analysis',parts=[dict(part='skirt',note='',materials=zones)])
        def voter(indices):
            return dict(reviewer='selector',parts=[dict(part='skirt::panel_'+str(i),row=1,reason='광택') for i in indices])
        with patch('subscription_review.ask',side_effect=[first,voter(range(1,7)),voter([7])]) as call:
            a=inspection.survey(self.job,self.plan,subscription=True)
            self.assertFalse(a['errors'],a['errors'])
            self.assertEqual(call.call_count,3)
        found=a['fabrics']
        self.assertEqual(len(found),8)
        self.assertEqual(found['skirt::panel_0']['selected'],self.obs['fabric_id'])
        self.assertNotIn('hypotheses',found['skirt::panel_0'])
        self.assertTrue(found['skirt::panel_7']['recommended'])
        self.assertNotIn('zone',rf.manual(self.job)[0])
        self.assertEqual(rf.observations(self.job)[0]['zone'],'panel_0')

    def test_unique_material_samples(self):
        import fabric_analysis as fa
        samples=set()
        row=dict(part='skirt',name='front.jpg',crop=[0,0,100,100])
        fa.set_sample(row,[1,2,51,52],samples)
        with self.assertRaisesRegex(ValueError,'reused'):
            fa.set_sample(dict(row,zone='lining'),[1,2,51,52],samples)
        with self.assertRaisesRegex(ValueError,'outside'):
            fa.set_sample(dict(row,zone='trim'),[1,2,51,102],samples)
        with self.assertRaisesRegex(ValueError,'material key'):
            rf.material_key(dict(row,zone='trim::outside'))

    def test_material_keys_in_finish_and_coverage(self):
        import surface
        layout=dict(zones=[dict(id='a',part='skirt',zone='shell'),dict(id='b',part='skirt',zone='lining')])
        spec=dict(scope='new',parts=[dict(id='skirt',maps=dict(diffuse='Skirt.dds'))],surface=layout)
        found={'skirt::'+k:dict(part='skirt',selected=v,ids=[v],split_required='skirt.dds')
               for k,v in [('shell','wool'),('lining','silk')]}
        self.assertEqual(set(rf.split_maps(spec,found)['skirt.dds']),set(found))
        plan=dict(zones=dict(a=dict(asset='wool'),b=dict(asset='silk')))
        surface.validate_plan(dict(spec=spec),plan,found)
        plan['zones']['a']['asset']='silk'
        with self.assertRaisesRegex(ValueError,'stale'):
            surface.validate_plan(dict(spec=spec),plan,found)
        def allowed(finished=(),**fields):
            c=Checks(['H06'])
            rf.selections(c,found,dict(materials=[dict(id='skirt',**fields)]),spec,[],finished)
            return c.result()['allowed']
        ids=dict(shell='wool',lining='silk')
        self.assertTrue(allowed(set(found),fabric_ids=ids))
        self.assertFalse(allowed(fabric_ids=ids))
        self.assertFalse(allowed(set(found),fabric_id='wool'))
        self.assertFalse(allowed(set(found),fabric_ids=dict(shell='silk',lining='wool')))

    def test_vision_failure_no_retry_or_unlabelled_media(self):
        self.begin()
        with patch('subscription_review.ask',side_effect=ValueError('offline')) as call:
            for _ in range(2):
                self.assertIn('fabric-search',inspection.survey(self.job,self.plan,subscription=True)['errors'])
            self.assertEqual(call.call_count,1)
            save(self.job/'sources.json',[dict(name=self.obs['name'],outfit='other')])
            inspection.survey(self.job,self.plan,subscription=True)
            self.assertEqual(call.call_count,1)

    def test_shared_selection_blocks_overwrite(self):
        spec=dict(scope='material',parts=[dict(id=p,maps=dict(diffuse='Cloth.dds')) for p in ['top','bow']])
        found={p:dict(selected=k,recommended=k,ids=[k]) for p,k in [('top','knit'),('bow','silk')]}
        self.assertEqual(list(rf.split_maps(spec,found)),['cloth.dds'])
        for row in found.values():row['split_required']='cloth.dds'
        c=Checks(['H06'])
        rf.selections(c,found,dict(materials=[dict(id=p,fabric_id=r['selected']) for p,r in found.items()]),spec,['Cloth.dds'])
        self.assertFalse(c.result()['allowed'])

if __name__=='__main__':unittest.main()
