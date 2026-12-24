"""Two tiny synthetic text files suffice to check labels, isolation and counting."""
import csv
from pathlib import Path
import tempfile
import unittest
import zipfile

from qa import blind_review as review


class BlindReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root/"private-names.csv"
        self.package = self.root/"case"
        self.report = self.root/"tally"
        self.pair = dict(brief_id="brand-internal",category="发饰",language="中文",platform="抖音",kind="脚本",
                         before="old-client-secret.txt",after="new-client-secret.txt",authorized="是")
        for key,payload in (("before","甲"),("after","乙")):
            (self.root/self.pair[key]).write_text(payload,encoding="utf-8")
        self.key = self.package/"host/key.csv"
        self.sheets = [self.package/"review"/(name+".csv") for name in ("R01","R02")]

    def prepare(self, **changes):
        review.write(self.manifest,review.PAIR,[{**self.pair,**changes}])
        review.prepare(self.manifest,self.package)

    def test_files_are_blinded_and_rater_counts_do_not_inflate_sample_counts(self):
        self.prepare()
        archive = self.package/"review/samples.zip"
        keys = {r["sample"]:r["version"] for r in review.read(self.key,review.KEY)}
        with zipfile.ZipFile(archive) as files:
            self.assertEqual(set(files.namelist()),{k+".txt" for k in keys})
            self.assertEqual({files.read(k+".txt").decode():v for k,v in keys.items()},{"甲":"before","乙":"after"})
        for path in (archive,*self.sheets):
            for hidden in (b"client-secret",b"brand-internal",b"before",b"after",str(self.root).encode()):
                self.assertNotIn(hidden,path.read_bytes())
        for n,path in enumerate(self.sheets):
            rows=review.read(path,review.SHEET)
            for row in rows:
                if keys[row["sample"]]=="before":
                    row.update(wrong_sku="否" if n else "是",unverified="是" if n else "否",usable="否",reason="第二镜")
                elif not n:
                    row.update(wrong_sku="否",unverified="否",usable="是")
            with path.open("w",encoding="utf-8-sig",newline="") as stream:
                writer=csv.DictWriter(stream,fieldnames=review.SHEET)
                writer.writeheader()
                writer.writerows(rows)
        with self.assertRaises(ValueError):
            review.summarize(self.key,self.report,[self.sheets[0],self.sheets[0]])
        review.summarize(self.key,self.report,self.sheets)
        with (self.report/"summary.csv").open(encoding="utf-8-sig") as src:
            results={r["version"]:r for r in csv.DictReader(src)}
        self.assertEqual([int(results["before"][k]) for k in review.COUNTS],[1,2,0,2,1,1,0])
        self.assertEqual([int(results["after"][k]) for k in review.COUNTS],[1,1,1,0,0,0,1])
        self.assertEqual((self.report/"ratings.csv").read_text(encoding="utf-8-sig").count("第二镜"),2)
        with self.assertRaises(FileExistsError):
            review.prepare(self.manifest,self.package)
        with self.assertRaises(FileExistsError):
            review.summarize(self.key,self.report,self.sheets)

    def test_missing_permission_rejected_before_output(self):
        with self.assertRaises(ValueError):
            self.prepare(authorized="否")
        self.assertFalse(self.package.exists())
