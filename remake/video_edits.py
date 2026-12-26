"""Shot-specific references and a customer delivery ZIP built from the approved movie."""

import hashlib
import io
from pathlib import Path
from bisect import bisect_right
import tempfile
import zipfile

from . import media, quality
from .store import dumps


REFERENCES = {
    "product": "为唯一目标商品，替换原商品，严格保持实物比例、颜色、结构、数量、包装原文和标志，保留握持与遮挡",
    "background": "只用于新背景，保留人物和商品的轮廓、比例和接触阴影，匹配新场景的光照",
}


def prepare(conn, ident, data, args, demo):
    from .works import image_data, save_blob

    refs = {}
    note = args.get("edit_note", "")
    if not isinstance(note, str) or len(note) > 600:
        raise ValueError("替换说明最多 600 字")
    conn.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'input-ref-*'", (ident,))
    for key in REFERENCES:
        if args.get(key):
            raw = image_data(args[key])
        elif args.get("keep_" + key) and key in data.get("changes", {}).get("refs", {}):
            raw = conn.execute(
                "SELECT bytes FROM remake_media WHERE remake_id=? AND slot=?", (ident, "ref-" + key)
            ).fetchone()[0]
        else:
            continue
        refs[key] = hashlib.sha256(raw).hexdigest()
        save_blob(conn, ident, "input-ref-" + key, raw)
    if not refs and not note.strip():
        return {}
    if demo:
        raise ValueError("本地分镜样片不支持 AI 商品或背景重绘")
    if args.get("confirmed") is not True:
        raise ValueError("请先确认素材授权")
    shots = args.get("edit_shots")
    if (
        not isinstance(shots, list)
        or not shots
        or not all(type(i) == int and 0 <= i < len(data["shots"]) for i in shots)
    ):
        raise ValueError("请选择要替换的镜头")
    return {"refs": refs, "note": note.strip(), "shots": sorted(set(shots))}


def prompt(changes, images, extras):
    if not changes:
        return ""
    text = "以下已确认的替换优先于原镜头描述。"
    for key in changes["refs"]:
        images.append(extras[key])
        text += f"图{len(images)}{REFERENCES[key]}。"
    return text + changes["note"]


def timestamp(ms):
    seconds, ms = divmod(ms, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{ms:03}"


def captions(rows, duration, shots=()):
    if not isinstance(rows, list) or len(rows) > 300:
        raise ValueError("字幕最多 300 条")
    out = []
    last = 0
    edges = [round(t*1000/24) for t in media.timeline(s["seconds"] for s in shots)]
    for i, row in enumerate(rows, 1):
        label = f"第 {i} 条字幕"
        if not isinstance(row, dict) or not isinstance(row.get("text"), str) or len(row["text"]) > 500:
            raise ValueError(f"请检查{label}的内容，最多 500 字")
        text = " ".join(row["text"].split())
        if not text:
            continue
        start, end = row.get("start"), row.get("end")
        if any(type(t) not in (float, int) or not 0 <= t <= duration + 0.05 for t in (start, end)):
            raise ValueError(f"{label}超出成片时长")
        start, end = round(start * 1000), round(end * 1000)
        if not last <= start < end:
            raise ValueError(f"{label}时间须按顺序且不能重叠")
        matches = [j for j in range(len(shots)) if edges[j] < end and edges[j+1] > start]
        if matches:
            label += "（第 " + "、".join(str(j+1) for j in matches) + " 镜）"
        quality.check_length(text, (end-start)/1000, label, caption=True)
        dialogue = "\n".join(shots[j].get("dialogue", "") for j in matches).strip()
        if dialogue:
            quality.check_caption(dialogue, text, label)
        last = end
        out.append(f"{len(out) + 1}\n{timestamp(start)} --> {timestamp(end)}\n{text}\n")
    return "\n".join(out)


def deliver(project, ident, args):
    from . import works
    from .content_media import image, probe

    work = works.detail(project, ident)
    if work["stage"] != "complete" or args.get("revision") != work["revision"]:
        raise ValueError("请刷新已完成的作品")
    if args.get("confirmed") is not True:
        raise ValueError("请核验交付权限")
    demo = work["mode"] == "demo"
    edges = work["frame_edges"]
    # All renders are 24 fps. The UI selects a zero-based frame on the final
    # movie, not a storyboard thumbnail. The first shot's midpoint skips fades.
    frame = args.get("cover_frame", edges[1] // 2)
    if type(frame) is not int or not 0 <= frame < edges[-1]:
        raise ValueError("封面帧超出成片范围，请重新选取")
    subtitle = captions(args.get("captions", []), edges[-1] / 24, work["shots"])
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        src = folder / "source.mp4"
        src.write_bytes(works.blob(ident, "final"))
        if args.get("logo"):
            logo = folder / "logo"
            logo.write_bytes(image(works.image_data(args["logo"]))[0])
            pos = {"tr": "W-w-25:25", "tl": "25:25", "br": "W-w-25:H-h-25", "bl": "25:H-h-25"}.get(
                args.get("position")
            )
            if not pos:
                raise ValueError("请选择角标位置")
            target = folder / "branded.mp4"
            media.ff(
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-i",
                src,
                "-protocol_whitelist",
                "file",
                "-i",
                logo,
                "-filter_complex",
                f"[1:v]scale=144:108:force_original_aspect_ratio=decrease,format=rgba[stamp];[0:v][stamp]overlay={pos}[v]",
                "-map",
                "[v]",
                "-map",
                "0:a?",
                *media.ENCODE,
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                target,
            )
            src = target
        meta = probe(src, "mov")
        cover = folder / "cover.jpg"
        # Seek a quarter frame before the target timestamp to tolerate
        # container timestamp rounding without sliding to the following frame.
        media.ff("-ss", f"{max(0,frame-.25)/24:.6f}", "-i", src, "-frames:v", "1", "-q:v", "2", cover)
        if not cover.is_file():
            raise ValueError("无法读取所选封面帧，请重新选取")
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            files = {}
            def write(name, data):
                archive.writestr(name, data)
                files[name] = hashlib.sha256(data).hexdigest()

            write("preview.mp4" if demo else "video.mp4", media.bounded_file(src, 100 * 1024 * 1024))
            if subtitle:
                write("subtitles.srt", subtitle.encode())
            write("voice.txt", "\n".join(s.get("dialogue", "") for s in work["shots"]).encode())
            write("cover.jpg", cover.read_bytes())
            archive.writestr(
                "manifest.json",
                dumps(
                    {
                        **meta,
                        "mode": "本地预览" if demo else "AI 生成",
                        "revision": work["revision"],
                        "shots": len(work["shots"]),
                        "language": work.get("language"),
                        "frame_edges": edges,
                        "cover": {"frame": frame, "seconds": round(frame / 24, 6),
                                  "shot": bisect_right(edges, frame)},
                        "sha256": files,
                        "logo": bool(args.get("logo")),
                        "subtitles": bool(subtitle),
                    }
                ),
            )
        return output.getvalue()
