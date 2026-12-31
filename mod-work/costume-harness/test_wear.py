"""Source interpretation, state-aware evidence and finite review tests."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from PIL import Image
from common import ROOT,load,save,sha
import direction as d
import garment
import wear


class Interpretation(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict('os.environ',CODEX_THREAD_ID='',CODEX_SESSION_ID=''))
        tmp=TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        self.job=Path(tmp.name)
        self.src=self.job/'refs'
        self.src.mkdir()
        for i in range(4):
            Image.new("RGB",(100,100),(50*i,50,50)).save(self.src/f'{i}.png')
        self.spec=dict(source=str(self.src),outfit="set",goal="target",parts=[dict(id='lining')],review_items=[])
        self.frozen=dict(spec=self.spec,media=garment.catalog(self.src))
        save(self.job/'sources.json',[dict(name=n,outfit='set') for n in sorted(self.frozen['media'])])

    def answer(self,prompt,images,schema,timeout):
        self.assertIs(schema,wear.FORM)
        judge=wear.JUDGE in prompt
        observer=next((i for i,x in enumerate(wear.FOCI) if x in prompt),-1)
        states=['visible','revealed' if judge or observer==0 else 'unknown','occluded','visible']
        return dict(versions=['main']*3+['other'],extra='none',reviewer=str(observer),
                    parts=[dict(part='lining',layer='inner',default='worn',structure='under',evidence='2',states=states)])

    def test_rare_direct_evidence_and_replay(self):
        with patch.object(d.subscription_review,'ask',side_effect=self.answer) as ask:
            r=wear.analyze(self.job,self.frozen,True)
            self.assertEqual(wear.analyze(self.job,self.frozen,True),r)
            self.assertEqual(wear.analyze(self.job,self.frozen),r)
            self.assertEqual(ask.call_count,4)
            self.assertEqual(wear.photo_names(r,count=1),['1.png'])
            self.assertNotIn('3.png',wear.photo_names(r))
            self.assertFalse(wear.eligible(r,'lining','2.png'))
            self.assertFalse(wear.eligible(r,'lining','3.png'))
            self.assertTrue(wear.eligible(r,'lining','1.png'))
            self.assertEqual(r['batches'][0]['conflicts'],['lining'])
            r['images']['1.png']['states']['lining']='removed'
            save(self.job/'wear.json',r)
            with self.assertRaisesRegex(ValueError,'changed wear'):
                wear.analyze(self.job,self.frozen)

    def test_comparison(self):
        for state,actual,mode in [('removed','visible','recapture'),('removed','removed','absence'),
                ('displaced','visible','recapture'),('displaced','displaced','compare'),
                ('revealed','revealed','interior'),('revealed','visible','recapture'),
                ('unknown','removed','unobservable'),('occluded','visible','unobservable'),
                ('optional','visible','compare'),('optional','removed','recapture')]:
            r=dict(parts={'item':dict(default='worn')},images={'1':dict(version='main',states={'item':state})})
            self.assertEqual(wear.compare(r,dict(reference='1',wear={'item':actual}),'item')['mode'],mode)
            self.assertEqual(wear.eligible(r,'item','1'),state not in ('removed','occluded','unknown'))

    def test_only_cross_batch_dispute_gets_second_hearing(self):
        for i in range(4,9):
            Image.new("RGB",(100,100),(25*i,30,50)).save(self.src/f'{i}.png')
        self.frozen['media']=garment.catalog(self.src)
        save(self.job/'sources.json',[dict(name=n,outfit='set') for n in sorted(self.frozen['media'])])
        def answer(prompt,images,schema,timeout):
            n=len(images)
            result=self.answer(prompt,images,schema,timeout)
            result['versions']=['main']*n
            result['parts'][0].update(states=['visible']*n,layer='outer' if n==2 else 'inner')
            if n==3:result['reviewer']='reconcile'
            return result
        with patch.object(d.subscription_review,'ask',side_effect=answer) as ask:
            r=wear.analyze(self.job,self.frozen,True)
            self.assertEqual(r['parts']['lining']['layer'],'inner')
            self.assertEqual(r['reconciliation']['conflicts'],{'lining':['layer']})
            self.assertEqual(wear.analyze(self.job,self.frozen,True),r)
            self.assertEqual(ask.call_count,9)

    def test_elapsed_budget_is_persistent(self):
        import run_limits
        save(self.job/'plan.json',dict(spec=dict(limits=dict(wall_seconds=100))))
        with patch('run_limits.time.time',return_value=100):
            with run_limits.reserve(self.job,'test',120) as timeout:self.assertEqual(timeout,100)
        with patch('run_limits.time.time',return_value=201):
            self.assertTrue(run_limits.exhausted(self.job))
            self.assertEqual(run_limits.deadline(self.job,None),200)
            with self.assertRaises(ValueError):
                with run_limits.reserve(self.job,'test',10):self.fail()

    def test_video_extraction_and_clip_identity(self):
        frames=[Image.new('RGB',(80,80),(i*20,10,20)) for i in range(10)]
        frames[0].save(self.src/'test.gif',save_all=True,append_images=frames[1:],duration=100,loop=0)
        row=dict(name='test.gif')
        samples=list(wear.frames(self.job,self.src,row,True))
        self.assertGreaterEqual(len(samples),3)
        self.assertEqual(samples,list(wear.frames(self.job,self.src,row,False)))
        s=samples[0]
        record=dict(images={s['name']:dict(video=row['name'],seconds=s['seconds'],sha=sha(s['file']))})
        shot=dict(reference=row['name'],frame=s['name'])
        self.assertEqual(wear.shot_image(self.job,self.src,shot,record),s['file'])
        with self.assertRaisesRegex(ValueError,'wrong clip'):
            wear.shot_image(self.job,self.src,dict(shot,reference='other.gif'),record)
        s['file'].write_bytes(b'bad')
        with self.assertRaises(ValueError):
            list(wear.frames(self.job,self.src,row,False))

    def test_mismatch_never_instructs_edit(self):
        views=[dict(view='a',regions=[dict(part='lining',wear=dict(mode='recapture'))])]
        with patch.object(d,'request',side_effect=AssertionError):
            _,decision=d.judge(self.job,self.frozen,{}, {},{},(True,),{},dict(views=views),[],{('a','lining')},None)
        self.assertEqual(decision['action'],'recapture')

    def test_finite_even_when_repeatedly_better(self):
        p=dict(rounds=0,attempts={},issues={},stale={},paused={})
        tasks=[dict(view=v,part=k) for v in ('front','back') for k in ('lining','cape')]
        for i in range(7):
            checks=[dict(t,verdict='defect',progress='better' if t['part']=='cape' else 'same') for t in tasks]
            result=d.limit_round(p,dict(checks=checks),dict(tasks=tasks,action='revise'),str(i),dict(id=i),{})
            if 2<=i<6:self.assertEqual({t['part'] for t in result['tasks']},{'cape'})
        self.assertEqual(result['action'],'held')
        self.assertEqual(p['attempts'],dict(lining=2,cape=6))
