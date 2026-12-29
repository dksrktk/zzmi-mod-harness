import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
from common import digest,tree,sha
import surface
import surface_atlas
import fabric_analysis
import reference_fabrics
import test_fabric


class SurfaceTest(unittest.TestCase):
    setUp=test_fabric.FabricTest.setUp

    def setUpMaps(self):
        x=np.arange(128*128,dtype='u1').reshape(128,128)
        return {k:np.stack([x//4+90,x//4+110,x,x],2) for k in surface.fabric.KINDS}

    def test_detail_channels_and_mask(self):
        base=self.setUpMaps()
        mask=self.lab/'motif.png'
        Image.fromarray(base['Diffuse'][:,:,2]).save(mask)
        zone=dict(centers=[.4],seams=[.2],mask=dict(file=str(mask),sha256=sha(mask),height_mm=.4))
        for k in surface.DETAILS:
            with self.subTest(k=k):
                recipe=dict(details=[k],pitch_mm=12,cable_width_mm=20)
                a,info=surface.relief(base,recipe,zone,(120,120),1)
                self.assertGreater(info['affected'],0)
                for label,channels in [('LightMap',[0,1,2,3]),('Diffuse',[3]),('NormalMap',[2,3]),('MaterialMap',[0,2,3])]:
                    np.testing.assert_array_equal(a[label][:,:,channels],base[label][:,:,channels])
        mask.write_bytes(b'changed')
        for key in ('motif','stitch','unsupported','cable','rib'):
            zone.update(seams=[],provided=['rib'],centers=[1.4])
            with self.assertRaises(ValueError):
                surface.relief(base,dict(details=[key],pitch_mm=10,cable_width_mm=20),zone,(120,120),1)

    def test_keep_range_and_offset(self):
        self.assertEqual(surface.slices(dict(panel=[3,9]),['legs',99,18,4],'a','b'),
                         [('b',['legs',99,3,4]),('a',['legs',102,9,4]),('b',['legs',111,6,4])])
        with self.assertRaises(ValueError):
            surface.slices(dict(panel=[3,10]),['legs',99,18,4],'a','b')

    def test_round_trip_and_tampering(self):
        z=dict(id='front',part='coat',resource='Top',draws=self.rule['draws'])
        layout=dict(zones=[z])
        before=tree(self.mod)
        f=dict(spec=dict(baseline=str(self.mod),ini='test.ini',surface=layout),baseline=before)
        recipe=dict(layout=layout,base=digest(before),zones=dict(front=dict(asset='demo',details=[])))
        report=surface.process(f,recipe,out=self.out)
        work=self.out/'work'
        self.assertEqual(report,surface.process(f,recipe,mod=work))
        self.assertEqual(before,tree(self.mod))
        with self.assertRaises(ValueError):surface.process(f,recipe,out=self.out)
        p=work/'FinishfrontDiffuse.dds'
        p.write_bytes(p.read_bytes()[:-1]+b'\0')
        with self.assertRaises(ValueError):surface.process(f,recipe,mod=work)
        (work/'test.ini').write_text(self.ini.read_text())
        with self.assertRaises(ValueError):surface.process(f,recipe,mod=work)

    def test_missing_ticket_never_invokes_subscription(self):
        with patch.object(surface.vision.subscription_review,'ask') as ask:
            with self.assertRaisesRegex(ValueError,'missing matching'):
                surface.vision.ask(self.lab,'finish','test',{},[],{},False,cached_only=True)
            ask.assert_not_called()

    def test_unmapped_conflicting_draw(self):
        f=dict(spec=dict(surface=dict(zones=[dict(id='a',part='top')])))
        found=dict(top=dict(selected='x',split_required='same'),bottom=dict(selected='y',split_required='same'))
        with self.assertRaisesRegex(ValueError,'missing draw'):
            surface.validate_plan(f,dict(zones=dict(a=dict(asset='x'))),found)

    def test_photo_multicolour_only_relaxes_dye(self):
        _,_,selection=reference_fabrics.library()
        text='흰색 자수 금색 덩굴 무늬 불투명 레이스 제외'
        with self.assertRaises(ValueError):selection.parse(text)
        parsed=selection.parse(fabric_analysis.search_terms(selection,text))
        self.assertIsNone(parsed['color'])
        self.assertIn('불투명',parsed['traits'])
        self.assertIn('레이스',parsed['exclude'])
        self.assertEqual(fabric_analysis.search_terms(selection,'보라색 유광 원단'),'보라색 유광 원단')

    def test_nonrepeating_motif(self):
        base=self.setUpMaps()
        p=self.lab/'actual.png'
        Image.fromarray(base['Diffuse'][:,:,0]).save(p)
        mask=dict(file=str(p),sha256=sha(p),height_mm=1)
        _,info=surface.relief(base,dict(details=['motif'],pitch_mm=0),dict(mask=mask),(500,350),1)
        self.assertGreater(info['affected'],0)

    def test_atlas_encoding_and_crop(self):
        img=self.setUpMaps()['Diffuse']
        p=self.lab/'tile.dds'
        p.write_bytes(surface_atlas.dds(img,True))
        part,size=surface_atlas.crop_dds(p,'Diffuse',[10,25,32,32])
        np.testing.assert_array_equal(part,img[25:57,10:42])
        self.assertEqual(size.tolist(),[128,128])
        with self.assertRaises(ValueError):surface_atlas.crop_dds(p,'MaterialMap',None)
        with self.assertRaises(ValueError):surface_atlas.crop_dds(p,'Diffuse',[100,0,40,1])

    def test_indirect_atlas_keeps_secondary_pass_on_original_uv(self):
        text=('[ResourceBodyTexcoord]\nstride = 24\nfilename = BodyTexcoord.buf\n'
              '[TextureOverrideBodyA]\nib = ResourceBodyIB\nrun = CustomShaderCloth\nrun = CustomShaderGloss\n'
              '[CustomShaderCloth]\ndrawindexed = 3, 0, 0\n'
              '[CustomShaderGloss]\nps = sheen.hlsl\ndrawindexed = 3, 0, 0\n')
        routed=surface_atlas.route_uv(text,'body',(np.zeros((1,24)),))
        self.assertIn('filename = FinishbodyTexcoord.buf',routed)
        self.assertIn('run = CustomShaderCloth\nvb1 = ResourceOriginalbodyTexcoord\nrun = CustomShaderGloss\nvb1 = ResourcebodyTexcoord',routed)
        self.assertIn('filename = BodyTexcoord.buf',routed)
        with self.assertRaises(ValueError):
            surface_atlas.route_uv(text+'vb1 = ResourceOther\n','body',(np.zeros((1,24)),))

