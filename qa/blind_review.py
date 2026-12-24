"""Prepare local paired creative samples and count blind reviews. No uploads or model calls."""
import argparse
import csv
from collections import Counter, defaultdict
from pathlib import Path
import secrets
import shutil
import zipfile


GROUP = ("category","language","platform","kind")
PAIR = ("brief_id",*GROUP,"before","after","authorized")
KEY = ("sample","brief_id",*GROUP,"version")
SHEET = ("reviewer","sample","wrong_sku","unverified","usable","reason")
COUNTS = ("samples","reviews","usable","unusable","wrong_sku","unverified","pending")


def read(path, fields):
    with path.open(encoding="utf-8-sig",newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError("表头应为 " + ",".join(fields))
        rows = list(reader)
        if not rows:
            raise ValueError("表中没有样本")
        for i,row in enumerate(rows,2):
            if None in row or None in row.values():
                raise ValueError(f"第 {i} 行列数不符")
            for key in fields:
                value = row[key].strip()
                if value.startswith(("=","+","-","@")) or "\n" in value or "\r" in value:
                    raise ValueError(f"第 {i} 行 {key} 请用单行普通文本")
                row[key] = value
        return rows


def write(path, fields, rows):
    with path.open("x",encoding="utf-8-sig",newline="") as stream:
        writer = csv.DictWriter(stream,fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def prepare(manifest, output):
    base = manifest.resolve().parent
    pairs, samples = set(), {}
    for i,row in enumerate(read(manifest,PAIR),2):
        pair = tuple(row[k] for k in ("brief_id",*GROUP))
        if not all(pair) or pair in pairs or row["authorized"] != "是":
            raise ValueError(f"第 {i} 行缺少授权、字段不全或同一简报重复")
        pairs.add(pair)
        files = [(base / row[k]).resolve() for k in ("before","after")]
        if any(not p.is_relative_to(base) or not p.is_file() or not p.stat().st_size for p in files):
            raise ValueError(f"第 {i} 行请提供清单目录内的两份非空本地文件")
        suffixes = {p.suffix.lower().replace(".jpeg",".jpg") for p in files}
        if len(suffixes) != 1 or not suffixes <= {".txt",".md",".jpg",".png",".webp",".mp4",".mov",".pdf"}:
            raise ValueError(f"第 {i} 行请使用同一格式的文稿、图片、视频或 PDF")
        suffix = suffixes.pop()
        for version,path in zip(("before","after"),files):
            token = "S" + secrets.token_hex(8)
            samples[token] = (path,suffix,dict(zip(KEY,(token,*pair,version))))
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    host, review = output/"host", output/"review"
    host.mkdir(mode=0o700)
    review.mkdir()
    write(host/"key.csv",KEY,[entry[2] for entry in samples.values()])
    order = list(samples)
    random = secrets.SystemRandom()
    random.shuffle(order)
    with zipfile.ZipFile(review/"samples.zip","x") as archive:
        for token in order:
            source,suffix,_ = samples[token]
            # Fresh ZIP metadata omits the original path, filename and file modification time.
            info = zipfile.ZipInfo(token+suffix)
            with source.open("rb") as src, archive.open(info,"w",force_zip64=True) as dst:
                shutil.copyfileobj(src,dst)
    for reviewer in ("R01","R02"):
        random.shuffle(order)
        write(review/(reviewer+".csv"),SHEET,[dict(reviewer=reviewer,sample=s) for s in order])


def summarize(key, output, sheets):
    entries = read(key,KEY)
    groups, counts = {}, defaultdict(Counter)
    for row in entries:
        sample = row["sample"]
        if not sample or sample in groups or row["version"] not in ("before","after"):
            raise ValueError("主持人对照表中的样本号或版本无效")
        group = tuple(row[k] for k in GROUP) + (row["version"],)
        groups[sample] = group
        counts[group]["samples"] += 1
    reviewers, ratings = set(), []
    for sheet in sheets:
        rows = read(sheet,SHEET)
        reviewer = rows[0]["reviewer"]
        if reviewer not in ("R01","R02") or reviewer in reviewers or any(r["reviewer"]!=reviewer for r in rows):
            raise ValueError("每位审核人只交一张独立评分表")
        reviewers.add(reviewer)
        if {r["sample"] for r in rows} != groups.keys() or len(rows) != len(groups):
            raise ValueError("样本号缺失、重复或与对照表不符")
        for r in rows:
            group = groups[r["sample"]]
            count = counts[group]
            ratings.append({**dict(zip((*GROUP,"version"),group)),**r})
            if not any(r[k] for k in SHEET[2:]):
                count["pending"] += 1
                continue
            if any(r[k] not in ("是","否") for k in SHEET[2:5]):
                raise ValueError("错款、未核验、可用三列请填写是或否，也可整行暂不评分")
            if r["usable"] == "是" and (r["wrong_sku"] == "是" or r["unverified"] == "是"):
                raise ValueError("错款或仍有未核验项时不能标记可用")
            if r["usable"] == "否" and not r["reason"]:
                raise ValueError("请说明不可用的原因和位置")
            count["reviews"] += 1
            count["unusable"] += r["usable"] == "否"
            for k in ("usable","wrong_sku","unverified"):
                count[k] += r[k] == "是"
    output.mkdir(mode=0o700,parents=True,exist_ok=False)
    header = (*GROUP,"version",*COUNTS)
    write(output/"ratings.csv",(*GROUP,"version",*SHEET),ratings)
    write(output/"summary.csv",header,
          [dict(zip(header,(*group,*(count[k] for k in COUNTS)))) for group,count in sorted(counts.items())])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action",required=True)
    make = commands.add_parser("prepare")
    make.add_argument("manifest",type=Path)
    make.add_argument("output",type=Path)
    tally = commands.add_parser("summarize")
    tally.add_argument("key",type=Path)
    tally.add_argument("output",type=Path)
    tally.add_argument("sheets",type=Path,nargs="+")
    args = parser.parse_args()
    try:
        if args.action == "prepare":
            prepare(args.manifest,args.output)
        else:
            summarize(args.key,args.output,args.sheets)
    except (OSError,ValueError,csv.Error) as exc:
        parser.error(str(exc))
