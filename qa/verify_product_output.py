"""Check the actual ZIPs from the isolated p08 and remake browser runs."""
from hashlib import sha256
import json
from pathlib import Path
import re
from subprocess import check_output
import sys
from zipfile import ZipFile


def check(value, message):
    if not value:
        raise ValueError(message)


def probe(data):
    streams = json.loads(check_output(["ffprobe", "-v", "error", "-show_entries",
        "stream=codec_name,width,height,r_frame_rate,nb_frames,duration", "-of", "json", "-i", "pipe:0"],
        input=data))["streams"]
    check(len(streams) == 1, "Expected one silent video stream")
    stream = streams[0]
    check((stream["width"], stream["height"]) == (720, 1280), "Unexpected dimensions")
    return stream


def verify(folder):
    summary = {}
    with ZipFile(folder / "gallery.zip") as archive:
        entries = json.loads(archive.read("manifest.json"))
        check(len(entries) == 4, "Gallery should contain four pages")
        for i, row in enumerate(entries, 1):
            check(row["file"] == f"{i:02}.png" and row["product"] == "p08", "Page order or product changed")
            data = archive.read(row["file"])
            check(sha256(data).hexdigest() == row["sha256"], "Image hash mismatch")
            check(probe(data)["codec_name"] == "png", "Expected PNG")
        summary["pages_checked"] = len(entries)
    with ZipFile(folder / "video.zip") as archive:
        row, = json.loads(archive.read("manifest.json"))
        data = archive.read(row["file"])
        subtitles = archive.read(row["subtitles"])
        check(row["audio"] is False and row["illustration"] is True, "Silent illustration expected")
        check(sha256(data).hexdigest() == row["sha256"], "Movie hash mismatch")
        check(sha256(subtitles).hexdigest() == row["subtitles_sha256"], "Subtitle hash mismatch")
        info = probe(data)
        check((info["codec_name"], info["r_frame_rate"], info["nb_frames"], float(info["duration"])) ==
              ("h264", "24/1", "360", 15), "Unexpected video encoding or length")
        speech = re.findall("「([^」]+)」", (folder / "script.txt").read_text())
        edges = (0, 3, 7, 11, 15)
        cues = subtitles.decode().strip().split("\n\n")
        check(len(cues) == len(speech) == 4, "Missing lines")
        for i, cue in enumerate(cues):
            check(cue.splitlines() == [str(i + 1),
                  f"00:00:{edges[i]:02},000 --> 00:00:{edges[i+1]:02},000", speech[i]], "SRT/script mismatch")
        # Different captions change many more pixels than the faint background behind this strip.
        pixels = check_output(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-vf",
            "crop=568:80:64:110,scale=142:20", "-pix_fmt", "gray", "-f", "rawvideo", "-"], input=data)
        size = 142*20
        check(len(pixels) == 360*size, "Decode did not produce 360 frames")
        changes = [(sum(abs(a-b) for a,b in zip(pixels[p-size:p], pixels[p:p+size])), p//size)
                   for p in range(size, len(pixels), size)]
        cuts = sorted(frame for _,frame in sorted(changes,reverse=True)[:3])
        check(cuts == [24*t for t in edges[1:-1]], "Baked captions changed off the expected boundaries")
        summary["illustration"] = dict(**info, subtitle_cuts=cuts, audio=False)
    with ZipFile(folder / "remake/delivery.zip") as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for name in ("preview.mp4", "subtitles.srt", "cover.jpg", "voice.txt"):
            check(sha256(archive.read(name)).hexdigest() == manifest["sha256"][name], "Mismatched "+name)
        speech = archive.read("voice.txt").decode().splitlines()
        captions = [block.splitlines()[-1] for block in archive.read("subtitles.srt").decode().strip().split("\n\n")]
        check(speech == captions and "现价69元" in speech[0], "Offer mismatch")
        movie = archive.read("preview.mp4")
        info = probe(movie)
        check(info["nb_frames"] == "240" and info["r_frame_rate"] == "24/1", "Unexpected remake timeline")
        frame = manifest["cover"]["frame"]
        check(frame > 0, "Expected manual cover selection")
        jpg = check_output(["ffmpeg", "-loglevel", "error", "-i", "pipe:0", "-vf", f"select=eq(n\\,{frame})",
                            "-frames:v", "1", "-q:v", "2", "-f", "mjpeg", "-"], input=movie)
        check(jpg == archive.read("cover.jpg"), "Cover differs from the selected frame")
        summary["remake"] = dict(**info, cover=manifest["cover"], audio=False)
    return summary


if __name__ == "__main__":
    print(json.dumps(verify(Path(sys.argv[1])), indent=2))
