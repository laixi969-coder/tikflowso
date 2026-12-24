"""Isolated tests for the new workbench, including its HTTP model gateway and media pipeline."""

import base64
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch
import zipfile

import model_spend
import test_remake as fixture
import workspace as ws
from remake import content as api, content_jobs as jobs, content_media as cm, content_store as storage
from remake import media, models, platforms, works


class ContentTests(unittest.TestCase):
    setUp = fixture.RemakeTests.setUp
    save = fixture.RemakeTests.save
    erase_account = fixture.RemakeTests.erase_account
    checks = {"product": True, "brand": True, "rights": True, "motion": True}

    def approve(self, ident):
        return api.write(self.conn, self.user, "review", {
            "id": ident, "action": "approved", "checked": True, "checks": self.checks,
        })

    def upload(self, **kwargs):
        with self.conn:
            return api.write(
                self.conn,
                self.user,
                "assets",
                dict(
                    {
                        "confirmed": True,
                        "bytes": self.server.photo,
                        "market": "US",
                        "sku": "black",
                        "name": "实物",
                        "rights": "export",
                    },
                    **kwargs,
                ),
            )["id"]

    def cloud(self):
        self.save()
        self.enterContext(platforms.scope(self.conn, 1))
        self.enterContext(model_spend.scope(self.connect, 1))

    def plan(self, ident, kind="sequence", **kwargs):
        item = dict(
            {
                "kind": kind,
                "name": "样本",
                "confirmed": True,
                "refs": [ident],
                "market": "US",
                "sku": "black",
                "prompt": "室内",
            },
            **kwargs,
        )
        with self.conn:
            return api.write(self.conn, self.user, "quotes", {"items": [item]})

    def submit(self, q):
        with self.conn:
            return jobs.submit(self.conn, self.user, {"quote": q["id"], "confirm": True})["jobs"][0]

    def state(self, job):
        return self.conn.execute("SELECT * FROM content_jobs WHERE id=?", (job,)).fetchone()

    def finish(self, job):
        self.assertTrue(jobs.run_one(self.connect))
        row = self.state(job)
        self.assertEqual(row["state"], "done", row["message"])
        return storage.lookup(self.conn, 1, row["output"])

    def test_upload_versions_and_privacy(self):
        parent = self.upload()
        child = self.upload(parents=[parent], name="新版本")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM content_blobs").fetchone()[0], 1)
        with self.assertRaises(LookupError):
            storage.authorize(self.conn, 2, child)
        with self.assertRaises(ws.RequestError):
            self.plan(child)
        with self.assertRaises(ws.RequestError):
            self.plan(parent, market="GB")
        with self.conn:
            self.approve(child)
            doc = api.archive(self.conn, self.user, {"ids": [child, parent]})
            with zipfile.ZipFile(io.BytesIO(doc)) as arc:
                self.assertEqual(arc.namelist(), ["01.jpg", "02.jpg", "manifest.json", "copy.txt"])
                self.assertNotIn("parents", arc.read("manifest.json").decode())
            api.write(self.conn, self.user, "review", {"id": parent, "action": "revoke"})
        with self.assertRaises(ws.RequestError):
            storage.authorize(self.conn, 1, child)
        with self.conn:
            fixture.platform_admin.init(self.conn, self.path)
        self.erase_account()
        self.assertEqual(self.conn.execute("SELECT count(*) FROM content_blobs").fetchone()[0], 0)

    def test_gallery_and_draft_conflict(self):
        info = cm.gallery(
            {
                "data": {
                    "items": [
                        {
                            "note_card": {
                                "title": "图文",
                                "image_list": [{"url_default": "https://example.test/1"}, None],
                            }
                        }
                    ]
                }
            }
        )
        self.assertEqual(info["pages"], ["https://example.test/1", None])
        self.assertEqual(
            cm.gallery({"aweme_detail": {"images": [{"url_list": ["https://example.test/2"]}]}})["pages"],
            ["https://example.test/2"],
        )
        with self.assertRaises(ValueError):
            cm.gallery({"data": {"type": "video", "images": [{}]}})
        payload = {"title": "v1", "data": {"sku": "black"}}
        with self.conn:
            r = storage.save_draft(self.conn, self.user, payload)
            self.assertEqual(storage.save_draft(self.conn, self.user, {**r, **payload})["revision"], 2)
            with self.assertRaises(ws.RequestError):
                storage.save_draft(self.conn, self.user, {**r, **payload})

    def test_clip_review_and_frame_accurate_captioned_delivery(self):
        folder = self.path.parent
        source = Path("qa/samples/vision/two-shots.mp4")
        clip = self.upload(bytes=base64.b64encode(source.read_bytes()).decode())
        self.assertFalse(storage.lookup(self.conn, 1, clip)["details"]["audio"])
        with self.assertRaises(ws.RequestError):
            self.plan(clip)
        with self.conn:
            self.approve(clip)
        still = self.upload()
        strip = folder / "strip.png"
        media.ff("-f", "lavfi", "-i", "color=red:s=720x320,drawbox=y=160:w=720:h=160:color=blue:t=fill",
                 "-frames:v", "1", "-threads", "1", strip)
        cues = [dict(start=0,end=4,text="看底边。"), dict(start=4,end=6,text="看托槽。")]
        opts = dict(timeline=cues, subtitle_png=base64.b64encode(strip.read_bytes()).decode())
        with self.assertRaisesRegex(ValueError,"每镜"):
            self.plan(clip,**opts)
        with self.assertRaisesRegex(ValueError,"第 2 镜"):
            self.plan(clip,refs=[still,clip],**opts)
        with self.assertRaisesRegex(ValueError,"字幕画幅"):
            self.plan(clip,refs=[clip,still],timeline=cues,subtitle_png=self.server.photo)
        q = self.plan(clip,refs=[clip,still],**opts)
        result = self.finish(self.submit(q))
        self.assertEqual(result["details"]["seconds"],6)
        self.assertNotIn("subtitle_png",json.dumps(api.inventory(self.conn,self.user)))
        with self.conn:
            self.approve(result["id"])
        zipped = api.archive(self.conn,self.user,{"ids":[result["id"]]})
        with zipfile.ZipFile(io.BytesIO(zipped)) as archive:
            self.assertIn("00:00:04,000 --> 00:00:06,000\n看托槽。",archive.read("01.srt").decode())
            video = folder / "test.mp4"
            video.write_bytes(archive.read("01.mp4"))
        colors = media.run("ffmpeg", ["-v","error","-i",video,"-vf","crop=20:20:200:100,scale=1:1",
                                     "-pix_fmt","rgb24","-f","rawvideo","-"]).stdout
        self.assertEqual(len(colors), 6*24*3)
        for i in range(6*24):
            self.assertGreater(colors[3*i + (0 if i<4*24 else 2)], 220, f"frame {i}")
        with self.assertRaisesRegex(ValueError,"已有字幕"):
            self.plan(result["id"],refs=[result["id"],still],timeline=[dict(cues[0],end=6),dict(cues[1],start=6,end=8)],
                      subtitle_png=opts["subtitle_png"])

    def test_passive_quote_and_review(self):
        self.cloud()
        a = self.upload()
        with self.assertRaises(ValueError):
            self.plan(a, "still", sku="other")
        q = self.plan(a, "still")
        self.assertFalse(self.server.images)
        with self.assertRaises(ws.RequestError):
            jobs.submit(self.conn, self.user, {"quote": q["id"]})
        j = self.submit(q)
        self.assertEqual(j, self.submit(q))
        result = self.finish(j)
        self.assertEqual(len(self.server.images), 1)
        self.assertEqual(result["state"], "review")
        m = result["details"]
        self.assertEqual(4 * m["width"], 3 * m["height"])
        with self.assertRaises(ws.RequestError):
            api.archive(self.conn, self.user, {"ids": [result["id"]]})

    def test_product_scope_follows_the_actual_asset_not_the_composition_reference(self):
        self.cloud()
        black = self.upload(sku="black", product="p1")
        white = self.upload(sku="white", product="p1")
        for kind in ("still", "motion", "sequence", "place"):
            with self.subTest(kind=kind):
                options = {"work": "target", "index": 0, "revision": 2} if kind == "place" else {}
                with self.assertRaisesRegex(ValueError, "商品 ID"):
                    self.plan(black, kind, product="p2", **options)
                with self.assertRaisesRegex(ValueError, "SKU"):
                    self.plan(black, kind, product="p1", sku="white", **options)
        with self.assertRaisesRegex(ValueError, "SKU"):
            self.plan(black, "sequence", refs=[black, white], roles=["商品实物", "拍法"])
        with self.assertRaisesRegex(ValueError, "研究"):
            self.plan(black, "still", date="2026-11-19", days=367)
        self.assertFalse(self.server.images or self.server.videos)
        research = dict(date="2026-11-19", days=7, decision_id=9, decision_version="v1",
                        script_chat=10, script_turn="opaque", script_revision=1, language="en-US")
        q = self.plan(black, "still", product="p1", refs=[black, white], roles=["商品实物", "拍法"], **research)
        other = self.plan(white, "still", product="p1", sku="white")
        batch = jobs.quote(self.conn, self.user, {"items": [q["items"][0], other["items"][0]]})
        self.conn.commit()
        self.assertEqual([s["sku"] for s in batch["items"]], ["black", "white"])
        result = self.finish(self.submit(q))
        self.assertEqual({k:result["details"][k] for k in research}, research)
        self.assertNotIn("opaque", json.dumps(self.server.images))
        self.assertIn("美式英语", self.server.images[0]["prompt"])
        with self.conn:
            self.approve(result["id"])
            raw = api.archive(self.conn, self.user, {"ids":[result["id"]]})
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            info = json.loads(z.read("manifest.json"))[0]
            self.assertEqual((info["date"], info["days"], info["language"]), ("2026-11-19",7,"en-US"))
            self.assertFalse(set(info) & {"script_chat","script_turn","script_revision","decision_id","decision_version"})

    def test_text_and_media_order_are_bound_to_current_reviews(self):
        a = self.upload(sku="50mL")
        edited = self.upload(sku="50mL", parents=[a])
        review = {"id":edited, "action":"approved", "checked":True}
        with self.assertRaisesRegex(ValueError, "逐项"):
            api.write(self.conn, self.user, "review", review)
        self.approve(edited)
        self.assertTrue(storage.lookup(self.conn, 1, edited)["details"]["checks"]["brand"])
        delivery = {"ids":[a, edited], "market":"US", "plan":"内部草稿", "title":"50 mL $49",
                    "body":"50 毫升 USD 49.00", "tags":"#新品", "checks":{"copy":True,"order":True}}
        def approve(**change):
            return api.write(self.conn, self.user, "review-delivery", {**delivery, **change})
        for extra in (dict(body="30 mL $49"), dict(body="50 mL $24"), dict(tags="#30ml"),
                      dict(checks={"copy":True})):
            with self.assertRaises(ValueError):
                approve(**extra)
        with self.assertRaisesRegex(ValueError, "排字"):
            self.upload(sku="50mL", parents=[a], labels=[{"text":"30 mL","box":[8,4,24,12]}])
        wrong = self.upload(sku="50mL", parents=[a], labels=[{"text":"$24","box":[8,4,24,12]}])
        self.approve(wrong)
        with self.assertRaisesRegex(ValueError, "第 2 页排字.*左 8"):
            approve(ids=[edited, wrong])
        with self.assertRaises(ws.RequestError):
            api.archive(self.conn, self.user, delivery)
        token = approve()
        self.assertEqual(approve(), token)
        approved = {**delivery, **token}
        raw = api.archive(self.conn, self.user, approved)
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            self.assertEqual(z.read("copy.txt").decode(), "50 mL $49\n\n50 毫升 USD 49.00\n\n#新品")
        for changed in (dict(ids=[edited,a]), dict(plan="其他方案"), dict(title="另一标题"),
                        dict(body="$24"), dict(tags="改标签"), dict(language="en-US")):
            with self.assertRaises(ws.RequestError):
                api.archive(self.conn, self.user, {**approved, **changed})
        self.approve(edited)
        with self.assertRaises(ws.RequestError):
            api.archive(self.conn, self.user, approved)

    def test_private_script_references_and_copy_reviews_are_not_shared(self):
        self.user = fixture.RemakeTests.team_member(self)
        owner = ws.get_user(self.conn, 2)
        links = dict(script_chat=71, script_turn="personal", script_revision=1)
        asset = self.upload(**links)
        with self.conn:
            draft = storage.save_draft(self.conn, self.user, {"title":"方案","data":links})
            self.assertEqual(api.read(self.conn,self.user,"draft",draft)["data"], links)
            self.assertEqual(api.read(self.conn,owner,"draft",draft)["data"], {})
            self.assertFalse(set(links) & set(api.inventory(self.conn,owner)["assets"][0]["details"]))
            args = {"ids":[asset], "market":"US", "plan":"新款", "title":"外套",
                    "checks":{"copy":True, "order":True}}
            token = api.write(self.conn,self.user,"review-delivery",args)
            with self.assertRaises(ws.RequestError):
                api.archive(self.conn,owner,{**args,**token})

    def test_review_history_records_manual_checks_and_erases_personal_notes(self):
        self.user = fixture.RemakeTests.team_member(self)
        owner = ws.get_user(self.conn, 2)
        a = self.upload()
        def review(action, **fields):
            return api.write(self.conn, self.user, "review", {"id":a, "action":action, **fields})
        def inventory(user):
            return api.inventory(self.conn, user)["assets"][0]
        self.assertEqual(inventory(owner)["reviews"], [])
        with patch.object(ws, "now", return_value=12345), self.conn:
            with self.assertRaises(ValueError):
                review("rejected", reason="invalid")
            for reason in ("other", "unverified", "mismatch"):
                review("rejected", reason=reason, note="第二镜错款 a@example.test")
            with self.assertRaises(ws.RequestError):
                api.archive(self.conn, self.user, {"ids":[a]})
            self.approve(a)
            review("adopted", checks=self.checks, checked=True)
            review("rejected")
        # Six actions in the same second must remain distinct and in submission order.
        peer = inventory(owner)
        self.assertEqual([r["reason"] for r in peer["reviews"]], ["other",None,None,"mismatch","unverified"])
        self.assertEqual([r["action"] for r in peer["reviews"][:3]], ["rejected","adopted","approved"])
        self.assertTrue(peer["reviews"][1]["checks"]["rights"])
        self.assertNotIn("reviewer",peer["details"])
        self.assertNotIn("a@example.test",json.dumps(peer))
        self.assertTrue(all(not r["mine"] and "actor" not in r for r in peer["reviews"]))
        self.assertTrue(all(r["mine"] for r in inventory(self.user)["reviews"]))
        rows = self.conn.execute("SELECT digest FROM content_reviews WHERE asset=?", (a,)).fetchall()
        self.assertEqual([row[0] for row in rows], [peer["digest"]]*6)
        with self.conn:
            review("delete")
        self.assertEqual(self.conn.execute("SELECT count(*) FROM content_reviews").fetchone()[0],0)

        # Erasing a reviewer must also remove the latest note on a teammate's asset.
        member, self.user = self.user, owner
        a = self.upload()
        self.user = member
        with self.conn:
            review("rejected",note="需要补拍")
        with self.conn:
            storage.erase(self.conn, member["id"])
        saved = inventory(owner)
        self.assertEqual(saved["reviews"], [])
        self.assertNotIn("note", saved["details"])

    def test_cancel_and_revocation_before_dispatch(self):
        self.cloud()
        a = self.upload()
        j = self.submit(self.plan(a, "still"))
        with self.conn:
            jobs.alter(self.conn, self.user, {"id": j, "action": "cancel"})
        self.assertFalse(jobs.run_one(self.connect))
        j = self.submit(self.plan(a, "still"))
        with self.conn:
            api.write(self.conn, self.user, "review", {"id": a, "action": "revoke"})
        self.assertTrue(jobs.run_one(self.connect))
        self.assertEqual(self.state(j)["state"], "failed")
        self.assertFalse(self.server.images)
        self.assertEqual(
            self.conn.execute("SELECT amount FROM usage WHERE feature='generation'").fetchone()[0], 0
        )

    def test_resume_motion_and_splice(self):
        self.cloud()
        clip = self.path.parent / "clip.mp4"
        media.ff("-f", "lavfi", "-i", "color=c=green:s=720x1280:r=24:d=4", *media.ENCODE, clip)
        self.server.clip = clip.read_bytes()
        a = self.upload()
        j = self.submit(self.plan(a, "motion", ratio="9:16"))
        with patch.object(models, "video_result", side_effect=TimeoutError):
            self.assertTrue(jobs.run_one(self.connect))
        self.assertIsNotNone(self.state(j)["handle"])
        with self.conn:
            jobs.alter(self.conn, self.user, {"id": j, "action": "retry"})
        result = self.finish(j)
        self.assertEqual(len(self.server.videos), 1)
        self.assertEqual(self.server.videos[0]["duration"], 4)
        self.assertEqual(result["details"]["seconds"], 3)
        self.assertFalse(result["details"]["audio"])
        with self.conn:
            self.conn.execute(
                "INSERT INTO video_remakes VALUES('target',1,'test','live','complete',5,?,NULL,0)",
                (json.dumps({"shots": [{"seconds": 2}, {"seconds": 2}]}),),
            )
            works.save_blob(self.conn, "target", "final", self.server.clip)
            with self.assertRaisesRegex(ValueError, "逐项"):
                api.write(self.conn, self.user, "review", {
                    "id":result["id"], "action":"approved", "checked":True,
                    "checks":{**self.checks,"motion":False},
                })
            self.approve(result["id"])
        with self.assertRaises(ws.RequestError):
            self.plan(result["id"], "place", work="target", revision=4, index=1)
        placed = self.finish(
            self.submit(self.plan(result["id"], "place", work="target", revision=5, index=1))
        )
        self.assertAlmostEqual(placed["details"]["seconds"], 4, delta=0.05)
        self.assertEqual(works.blob("target", "final"), self.server.clip)

    def test_trial_scoped_references_single_redo_and_delivery(self):
        from pathlib import Path
        from remake import video_edits

        self.cloud()
        self.conn.execute("UPDATE users SET plan='team' WHERE id=1")
        self.conn.commit()
        clip = Path("qa/samples/vision/two-shots.mp4").read_bytes()
        self.server.clip = clip
        ident = works.create(self.conn, self.user, {"mode": "live", "transcript": "口播"}, upload=clip)[
            "id"
        ]
        self.conn.commit()

        def finish(stage):
            self.assertTrue(works.run_one(self.connect))
            work = works.detail(1, ident)
            self.assertEqual(work["task"]["state"], "SUCCEEDED", work["task"])
            self.assertEqual(work["stage"], stage)
            return work

        def enqueue(work, kind="board", **args):
            with self.conn:
                works.enqueue(self.conn, self.user, ident, kind, {"revision": work["revision"], **args})

        picture = "data:image/jpeg;base64," + self.server.photo
        work = finish("analyzed")
        enqueue(
            work,
            actor_id="source",
            trial_index=1,
            edit_shots=[1],
            confirmed=True,
            product=picture,
            background=picture,
        )
        trial = finish("analyzed")
        self.assertEqual(len(self.server.images), 1)
        self.assertEqual(len(self.server.images[0]["image"]), 3)
        enqueue(trial, accept_trial=True)
        work = finish("board")
        self.assertEqual([len(r["image"]) for r in self.server.images], [3, 1])
        with self.conn:
            ids = api.write(
                self.conn,
                self.user,
                "frames",
                {
                    "confirmed": True,
                    "market": "US",
                    "work": ident,
                    "rights": "export",
                    "revision": work["revision"],
                    "indexes": [1, 0],
                },
            )["ids"]
        self.assertEqual([storage.lookup(self.conn, 1, i)["details"]["index"] for i in ids], [1, 0])
        enqueue(work, redo=1)
        work = finish("board")
        self.assertEqual(len(self.server.images), 3)
        enqueue(work, "render", sound="silent")
        work = finish("complete")
        self.assertEqual([len(r["content"]) for r in self.server.videos], [2, 4])
        delivery = video_edits.deliver(
            1,
            ident,
            {
                "revision": work["revision"],
                "confirmed": True,
                "logo": picture,
                "position": "br",
                "captions": [{"start": 0, "end": 1.25, "text": "品牌"}],
            },
        )
        with zipfile.ZipFile(io.BytesIO(delivery)) as archive:
            self.assertIn("00:00:01,250", archive.read("subtitles.srt").decode())
            self.assertTrue(archive.read("cover.jpg"))
            self.assertTrue(json.loads(archive.read("manifest.json"))["logo"])
            self.assertNotIn("original", archive.namelist())
        with self.assertRaises(ValueError):
            video_edits.captions([{"start": 0, "end": 4.5, "text": "溢出"}], 4)
        # A different product reference for just the second shot must not
        # redraw or submit the first shot of the completed edit.
        ident = works.variant(1,1,ident,dict(revision=work["revision"],request_id="e"*32))
        work = works.detail(1,ident)
        enqueue(work, actor_id="source", edit_shots=[1], confirmed=True, product=picture, edit_note="仅第二镜换品")
        work = finish("board")
        enqueue(work, "render", sound="silent")
        work = finish("complete")
        self.assertEqual(work["reused_shots"], [0])
        self.assertEqual((len(self.server.images),len(self.server.videos)), (4,3))
        self.assertIn("仅第二镜换品", self.server.videos[-1]["content"][0]["text"])

    def test_ambiguous_order_needs_reconciliation(self):
        self.cloud()
        self.enterContext(patch.object(model_spend, "trusted_local", return_value=False))
        j = self.submit(self.plan(self.upload(), "motion", ratio="9:16"))
        with patch.object(platforms.network, "request_json", side_effect=TimeoutError):
            jobs.run_one(self.connect)
        self.assertEqual(self.state(j)["state"], "uncertain")
        self.assertFalse(jobs.run_one(self.connect))
        with self.conn:
            jobs.alter(self.conn, self.user, {"id": j, "action": "settle"})
        self.assertEqual(self.state(j)["state"], "failed")

    def test_gallery_selection_and_rights_inheritance(self):
        self.cloud()
        cfg = {**platforms.require("vision"), "model": "tikhub"}
        with patch.object(platforms, "route", side_effect=lambda k: cfg if k == "share" else None):
            route = api.inventory(self.conn, self.user)["caps"]["share"]
            with (
                patch.object(cm.share, "source", return_value=("https://xhslink.com/note", None)),
                patch.object(
                    platforms,
                    "invoke",
                    return_value={
                        "data": {
                            "notes": [
                                {
                                    "desc": "步骤 #实拍",
                                    "images": [None, {"url_default": "https://media.example.test/2"}],
                                }
                            ]
                        }
                    },
                ) as provider,
            ):
                with self.conn:
                    data = api.write(
                        self.conn,
                        self.user,
                        "imports",
                        {
                            "url": "https://xhslink.com/note",
                            "confirm": True,
                            "fingerprint": route["fingerprint"],
                        },
                    )
                self.assertTrue(
                    provider.call_args.args[1].startswith(
                        "/api/v1/xiaohongshu/app_v2/get_image_note_detail"
                    )
                )
                self.assertEqual(data["pages"], [False, True])
                self.assertEqual(data["tags"], "#实拍")
        with patch.object(api.network, "download_media", return_value=base64.b64decode(self.server.photo)):
            source = self.upload(**{"import": data["id"], "index": 1, "rights": "generate"})
        self.assertEqual(storage.lookup(self.conn, 1, source)["details"]["page"], 2)
        derived = self.upload(parents=[source])
        self.assertEqual(storage.lookup(self.conn, 1, derived)["rights"], "generate")
        with self.assertRaises(ws.RequestError):
            storage.authorize(self.conn, 1, derived, purpose="export")

    def test_quote_expiry_price_change_and_partial_cancel(self):
        self.cloud()
        a = self.upload()
        q = self.plan(a, "still")
        with (
            patch.object(jobs, "route", return_value={"label": "different"}),
            self.assertRaises(ws.RequestError),
        ):
            self.submit(q)
        with patch.object(ws, "now", return_value=ws.now() + 901), self.assertRaises(ws.RequestError):
            self.submit(q)
        with self.conn:
            q = jobs.quote(self.conn, self.user, {"items": q["items"] * 2})
            ids = jobs.submit(self.conn, self.user, {"quote": q["id"], "confirm": True})["jobs"]
            jobs.alter(self.conn, self.user, {"id": ids[1], "action": "cancel"})
        self.finish(ids[0])
        self.assertEqual(self.state(ids[1])["state"], "cancelled")
        self.assertFalse(jobs.run_one(self.connect))
        self.assertEqual(len(self.server.images), 1)
