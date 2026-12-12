"""Isolated tests for the new workbench, including its HTTP model gateway and media pipeline."""

import base64
import io
import json
import unittest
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
            api.write(self.conn, self.user, "review", {"id": child, "action": "approved", "checked": True})
            doc = api.archive(self.conn, self.user, {"ids": [child, parent], "title": "新品"})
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
            api.write(
                self.conn, self.user, "review", {"id": result["id"], "action": "approved", "checked": True}
            )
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
