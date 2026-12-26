"""Regression examples from customer copy through to the downloaded delivery."""
from pathlib import Path
import io
import json
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from remake import quality, video_edits, media


class Claims(unittest.TestCase):
    def caption(self, speech, text):
        return video_edits.captions([{"text":text,"start":0,"end":8}], 8,
                                    [{"seconds":8,"dialogue":speech}])

    def test_cross_surface_contradictions(self):
        for line, caption, error in [
            ("原价100元，现价69元", "原价100元，现价59元", "价格不符"),
            ("原价100元，现价69元", "现价100元，原价69元", "价格不符"),
            ("原价100，现价69", "原价100，现价59", "价格不符"),
            ("Was $100. Now $69.", "Now USD 100", "价格不符"),
            ("Was €100, sale €69", "Sale €59", "价格不符"),
            ("售价¥99，运费¥8", "售价¥99，运费$8", "价格不符"),
            ("30mL 29元，50mL 49元", "30mL 49元，50mL 29元", "价格不符"),
            ("衣长50cm，袖长30cm", "袖长50cm", "尺寸不符"),
            ("50 mL 2瓶", "50 mL 2盒", "数量不符"),
            ("50 mL 和 30 mL", "50 mL、40 mL", "容量不符"),
            ("型号 A-12，50mL", "型号 A-13，50mL", "型号不符"),
            ("A1 69元，B2 59元", "A1 59元，B2 69元", "价格不符"),
            ("不能机洗，可以手洗。", "能机洗，不能手洗。", "否定词"),
            ("A1 不能机洗，B2 可以机洗。", "A1 可以机洗。", "否定词"),
            ("不可机洗，可手洗", "支持机洗", "否定词"),
            ("Do not machine wash. Hand wash only.", "Machine wash. Do not hand wash.", "否定词"),
            ("背包不防水", "防水背包", "否定词"),
            ("背包不防水", "Waterproof backpack", "否定词"),
            ("不可机洗", "Machine washable", "否定词"),
            ("不含糖，含牛奶", "含糖，不含牛奶", "否定词"),
        ]:
            with self.subTest(line=line, caption=caption):
                with self.assertRaisesRegex(ValueError, "第 1 条字幕.*"+error):
                    self.caption(line,caption)
                with self.assertRaisesRegex(ValueError, "第 2 页排字.*"+error):
                    quality.consistent([("正文",line),("第 2 页排字",caption)])

    def test_shortened_or_equivalent(self):
        for line, caption in [
            ("原价100元，现价69元", "69元"),
            ("原价100元，现价69元", "Now CNY 69.00"),
            ("1 L，1kg，3厘米", "1000mL、1000g、30mm"),
            ("Model A-12, 2 packs", "A-12 2包"),
            ("不能机洗，可以手洗。", "可以手洗"),
            ("A1 不能机洗，B2 可以机洗。", "B2 可以机洗。"),
            ("30mL 29元，50mL 49元", "50mL 49元"),
            ("不可机洗", "不能机洗"),
            ("A1 69元，B2 59元", "B2 59元"),
            ("A1 69元，B2 59元", "59元"),
            ("只拍实物", ""),
        ]:
            with self.subTest(caption=caption):
                self.assertIn(caption,self.caption(line,caption))
        quality.consistent([("标题","原价100元"),("正文","现价69元")])
        quality.consistent([("标题","69元"),("正文","原价100元，现价69元")])
        quality.consistent([("标题","这款背包可以机洗吗？"),("正文","不能机洗")])
        quality.consistent([("标题","Is it waterproof?"),("正文","Not waterproof.")])

    def test_additional_unapproved_price(self):
        for source, caption in [("现价69元","现价69元，会员价29元"), ("50mL","50g"), ("这件外套", "这件外套$19")]:
            with self.subTest(caption=caption), self.assertRaisesRegex(ValueError, "不符"):
                self.caption(source,caption)

    def test_gallery_reviews_locate_mismatched_copy_and_labels(self):
        import test_content
        from remake import content
        fixture = test_content.ContentTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        original = fixture.upload()
        edited = fixture.upload(parents=[original], labels=[
            dict(text="原价100元，现价69元", box=[8,4,24,12]),
            dict(text="不能机洗，可手洗", box=[12,24,24,12])])
        fixture.approve(edited)
        delivery = dict(ids=[edited], market="US", plan="商品", title="原价100元，现价69元",
                        body="不能机洗，可手洗", checks=dict(copy=True,order=True))
        def review(**kwargs):
            return content.write(fixture.conn,fixture.user,"review-delivery",dict(delivery,**kwargs))
        self.assertIn("review",review())
        other = fixture.upload(parents=[original], labels=[
            dict(text="原价100元，现价59元",box=[16,4,24,12])])
        fixture.approve(other)
        with self.assertRaisesRegex(ValueError, "第 2 页排字.*左 16.*价格"):
            content.archive(fixture.conn,fixture.user,{"ids":[edited,other]})
        # A pre-upgrade review token must not bypass current delivery checks.
        with patch("remake.quality.consistent"):
            token = review(title="原价100元，现价59元")
        with self.assertRaisesRegex(ValueError, "第 1 页排字.*左 8.*价格"):
            content.archive(fixture.conn,fixture.user,dict(delivery,title="原价100元，现价59元",**token))
        with self.assertRaisesRegex(ValueError, "第 1 页排字.*左 8.*价格"):
            review(title="原价100元，现价59元")
        with self.assertRaisesRegex(ValueError, "第 1 页排字.*左 12.*否定词"):
            review(body="可机洗，不能手洗")
        with self.assertRaisesRegex(ValueError, "正文.*标题.*价格"):
            review(body="原价100元，现价59元")

    def test_across_shot_boundary(self):
        shots = [dict(seconds=2.52,dialogue="原价100元"), dict(seconds=2.52,dialogue="现价69元")]
        with self.assertRaisesRegex(ValueError, "第 2 条字幕.*第 2 镜.*价格不符.*59元.*69元"):
            video_edits.captions([dict(start=0,end=2.5,text=""),dict(start=2.5,end=5.041,text="现价59元")],5.042,shots)
        with self.assertRaisesRegex(ValueError, "价格不符"):
            video_edits.captions([dict(start=0,end=5.041,text="原价100元，现价59元")],5.042,shots)


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class CoverTests(unittest.TestCase):
    def test_cover_download_matches_selected_source_frame_and_manifest(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "source.mp4"
            media.ff("-f","lavfi","-i","testsrc2=size=180x320:rate=24:duration=2",*media.ENCODE,path)
            work = dict(stage="complete",revision=4,mode="demo",frame_edges=[0,24,48],
                        shots=[dict(seconds=1,dialogue="现价69元"),dict(seconds=1,dialogue="实拍")])
            request = dict(revision=4, confirmed=True, captions=[dict(start=0,end=1,text="69元")])
            with patch("remake.works.detail",return_value=work), patch("remake.works.blob",return_value=path.read_bytes()):
                for n in (-1, 48, 3.5, True, "0", None):
                    with self.assertRaisesRegex(ValueError, "封面帧"):
                        video_edits.deliver(1,"demo",dict(request,cover_frame=n))
                for n in (0,12,23,24,41,47):
                    with self.subTest(frame=n):
                        params = request if n==12 else dict(request,cover_frame=n)
                        data = video_edits.deliver(1,"demo",params)
                        with zipfile.ZipFile(io.BytesIO(data)) as z:
                            jpg = Path(tmp) / "selected.jpg"
                            media.ff("-i",path,"-vf",f"select=eq(n\\,{n})","-frames:v","1","-q:v","2",jpg)
                            self.assertEqual(hashlib.sha256(z.read("cover.jpg")).hexdigest(),
                                             hashlib.sha256(jpg.read_bytes()).hexdigest())
                            manifest = json.loads(z.read("manifest.json"))
                            self.assertEqual(manifest["cover"],dict(frame=n,seconds=round(n/24,6),shot=n//24+1))
                            self.assertEqual(manifest["sha256"], {f:hashlib.sha256(z.read(f)).hexdigest()
                                                                    for f in z.namelist() if f!="manifest.json"})
