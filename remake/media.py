"""Bounded, local media processing for the video remake workspace."""
import json
import math
import re
import shutil
import subprocess
from decimal import Decimal, ROUND_HALF_UP

MAX_BYTES = 25 * 1024 * 1024
MAX_DURATION = 180
MAX_SHOTS = 48
ENCODE = ['-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p', '-threads', '2']
VERTICAL = 'scale=720:1280:force_original_aspect_ratio=decrease,pad=720:1280:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24'


def ready():
    if not all(shutil.which(tool) for tool in ('ffmpeg', 'ffprobe')):
        raise ValueError('视频复刻需要在服务器安装 FFmpeg 和 ffprobe')


def run(tool, args, timeout=90, message='无法读取这份媒体，请检查文件格式'):
    ready()
    try:
        return subprocess.run([tool, *map(str, args)], stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, check=True)
    except subprocess.TimeoutExpired as error:
        raise ValueError('媒体处理超时，请剪短视频后重试') from error
    except subprocess.CalledProcessError as error:
        raise ValueError(message) from error


def ff(*args, message='视频处理失败，请检查媒体格式'):
    return run('ffmpeg', ['-nostdin', '-hide_banner', '-loglevel', 'error', '-y', *args], message=message)


def movie(path, max_duration=MAX_DURATION, min_duration=1):
    # Force a single local container. Never let uploads select playlists, external URLs or sidecars.
    meta = json.loads(run('ffprobe', ['-v', 'error', '-protocol_whitelist', 'file', '-f', 'mov',
        '-show_entries', 'stream=codec_type,width,height:format=duration', '-of', 'json', path]).stdout)
    streams = meta.get('streams', [])
    video = next((s for s in streams if s.get('codec_type') == 'video'), {})
    duration = float(meta.get('format', {}).get('duration') or 0)
    w, h = video.get('width', 0), video.get('height', 0)
    if not min_duration <= duration <= max_duration or not (0 < w <= 8192 and 0 < h <= 8192 and w*h <= 16777216):
        raise ValueError(f'请选择 1–{max_duration} 秒、有有效画面的 MP4 视频')
    return round(duration, 3), any(s.get('codec_type') == 'audio' for s in streams)


def bounded_file(path, limit=MAX_BYTES):
    if not 0 < path.stat().st_size <= limit:
        raise ValueError('视频文件超出存储上限，请缩短原片或降低码率')
    return path.read_bytes()


def prepare_source(folder, raw):
    source = folder / 'source.mp4'
    source.write_bytes(raw)
    duration, audio = movie(source)
    playable = folder / 'original.mp4'
    ff('-protocol_whitelist', 'file', '-f', 'mov', '-i', source, '-map', '0:v:0', '-map', '0:a:0?',
       '-t', str(duration), '-vf', "scale=w='min(720,iw)':h='min(1280,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1,fps=24",
       *ENCODE, '-crf', '25', '-maxrate', '1500k', '-bufsize', '3000k', '-c:a', 'aac', '-b:a', '80k',
       '-movflags', '+faststart', playable)
    return playable, duration, audio


def speech_track(folder, path):
    target = folder / 'speech.mp3'
    ff('-i', path, '-map', '0:a:0', '-vn', '-ac', '1', '-ar', '16000', '-b:a', '40k', target)
    return target.read_bytes()


def ranges(path, duration):
    analysis = run('ffmpeg', ['-nostdin', '-hide_banner', '-loglevel', 'info', '-i', path, '-an',
        '-vf', "fps=4,scale=160:-2,select='gt(scene,0.22)',showinfo", '-f', 'null', '-'])
    cuts = [float(t) for t in re.findall(r'pts_time:([0-9.]+)', analysis.stderr.decode(errors='replace'))]
    # Keep scene changes, then break long uninterrupted takes into model-sized intervals.
    boundaries = [0.0]
    for t in cuts:
        if t - boundaries[-1] >= .35 and duration - t >= .35:
            boundaries.append(t)
    bounds = [0.0]
    for left, right in zip(boundaries, boundaries[1:]+[duration]):
        count = math.ceil((right-left)/15)
        bounds.extend(round(left+(right-left)*i/count,3) for i in range(1,count+1))
    if len(bounds)-1 > MAX_SHOTS:
        raise ValueError(f'检测到超过 {MAX_SHOTS} 个镜头，请分段导入原片')
    return list(zip(bounds,bounds[1:]))



def samples(folder, source, index, start, end):
    frames = []
    for j, fraction in enumerate((.16, .5, .84)):
        path = folder / f'frame-{index}-{j}.jpg'
        at = round(min(start+(end-start)*fraction, max(start,end-1/24)),3)
        ff('-ss', str(at), '-i', source, '-frames:v', '1', '-vf', 'scale=480:720:force_original_aspect_ratio=decrease',
           '-q:v', '3', path)
        frames.append((at, path))
    sheet = folder / f'sheet-{index}.jpg'
    ff('-i', frames[0][1], '-i', frames[1][1], '-i', frames[2][1], '-filter_complex', 'hstack=inputs=3',
       '-frames:v', '1', '-q:v', '4', sheet)
    return frames, sheet.read_bytes()


def motion_clip(folder, source, start, end):
    """A silent visual reference within the video model's single-clip duration window."""
    length = end - start
    seconds = max(2.1, min(14.8, length))
    target = folder / 'movement.mp4'
    ff('-ss', str(start), '-t', str(length), '-i', source, '-map', '0:v:0', '-an',
       '-vf', f'setpts={seconds / length:.8f}*(PTS-STARTPTS),fps=24,'
       'scale=480:854:force_original_aspect_ratio=decrease,pad=480:854:(ow-iw)/2:(oh-ih)/2,setsar=1,tpad=stop_mode=clone:stop_duration=0.2',
       '-t', str(seconds), *ENCODE, '-crf', '24', '-maxrate', '650k', '-bufsize', '1300k', '-movflags', '+faststart', target)
    return bounded_file(target, 3*1024*1024)


def photo(folder, raw, name):
    if raw.startswith(b'\xff\xd8\xff'):
        fmt = 'mjpeg'
    elif raw.startswith(b'\x89PNG\r\n\x1a\n'):
        fmt = 'png_pipe'
    elif raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        fmt = 'webp_pipe'
    else:
        raise ValueError('人物或关键帧需要有效的 JPG、PNG 或 WebP 图片')
    src, dst = folder / (name + '.input'), folder / (name + '.jpg')
    src.write_bytes(raw)
    ff('-max_alloc', '67108864', '-protocol_whitelist', 'file', '-f', fmt, '-i', src, '-frames:v', '1',
       '-vf', 'scale=720:1280:force_original_aspect_ratio=decrease', '-q:v', '3', dst)
    return bounded_file(dst, 2*1024*1024)


def voice_sample(folder, raw, fmt):
    src, dst = folder / 'voice.input', folder / 'voice.wav'
    src.write_bytes(raw)
    duration = run('ffprobe', ['-v', 'error', '-protocol_whitelist', 'file', '-f', fmt,
        '-show_entries', 'format=duration', '-of', 'default=nk=1:nw=1', src]).stdout
    if not 2 <= float(duration) <= 15:
        raise ValueError('人物声音样本需要 2–15 秒')
    ff('-protocol_whitelist', 'file', '-f', fmt, '-i', src, '-vn', '-ac', '1', '-ar', '24000',
       '-c:a', 'pcm_s16le', '-t', '15', dst)
    return bounded_file(dst, 1024*1024)


def demo_frame(folder, source_frame, portrait, garment=None):
    refs = [r for r in (source_frame, portrait, garment) if r]
    if len(refs) == 1:
        return source_frame
    # Keep composite reference sheets visibly distinct from a model-generated try-on.
    inputs, filters = [], []
    height = 960 // len(refs)
    for i, raw in enumerate(refs):
        image = folder / f'demo-input-{i}.jpg'
        image.write_bytes(raw)
        inputs.extend(['-i', image])
        fit = (f'scale=540:{height}:force_original_aspect_ratio=decrease,pad=540:{height}:(ow-iw)/2:(oh-ih)/2'
               if garment and i == len(refs)-1 else f'scale=540:{height}:force_original_aspect_ratio=increase,crop=540:{height}')
        filters.append(f'[{i}:v]{fit},setsar=1[p{i}]')
    filters.append(''.join(f'[p{i}]' for i in range(len(refs)))+f'vstack=inputs={len(refs)}')
    out = folder / 'demo-board.jpg'
    ff(*inputs, '-filter_complex', ';'.join(filters), '-frames:v', '1', '-q:v', '3', out)
    return out.read_bytes()


def demo_clip(folder, frame, seconds, index):
    jpg = folder / f'board-{index}.jpg'
    mp4 = folder / f'proof-{index}.mp4'
    jpg.write_bytes(frame)
    ff('-loop', '1', '-framerate', '24', '-i', jpg, '-t', str(max(1,seconds)), '-vf',
       "scale=540:960:force_original_aspect_ratio=decrease,pad=540:960:(ow-iw)/2:(oh-ih)/2,setsar=1",
       *ENCODE, '-an', mp4)
    return mp4.read_bytes()


def timeline(seconds):
    """Round cumulative cuts once. Every consumer uses the same 24 fps frame edges."""
    edges = [0]
    elapsed = Decimal(0)
    for length in seconds:
        elapsed += Decimal(str(length))
        edges.append(int((elapsed * 24).to_integral_value(rounding=ROUND_HALF_UP)))
    return edges


def assemble(folder, clips, seconds, sound):
    names = []
    edges = timeline(seconds)
    for i, (blob, length) in enumerate(zip(clips, seconds, strict=True)):
        frames = edges[i+1] - edges[i]
        src, dst = folder / f'raw-{i}.mp4', folder / f'cut-{i}.mov'
        src.write_bytes(blob)
        duration, has_audio = movie(src, max_duration=30, min_duration=.20)
        if duration < length - .4:
            raise ValueError(f'第 {i+1} 镜返回的视频过短，请重新生成该镜头')
        if sound and not has_audio:
            raise ValueError(f'第 {i+1} 镜缺少要求的音轨，请检查视频模型')
        # A 48 kHz track has 2,000 samples per frame. Encode AAC once at the
        # end so encoder padding does not accumulate at every shot boundary.
        audio = ['-map', '0:a:0', '-af', f'aresample=48000,apad,atrim=end_sample={frames*2000},asetpts=PTS-STARTPTS',
                 '-c:a', 'pcm_s16le', '-ac', '2'] if sound else ['-an']
        ff('-protocol_whitelist', 'file', '-f', 'mov', '-i', src, '-map', '0:v:0', '-vf',
           VERTICAL + f',tpad=stop_mode=clone:stop=12,trim=end_frame={frames},setpts=PTS-STARTPTS', *ENCODE, '-crf', '22',
           '-maxrate', '2200k', '-bufsize', '4400k', *audio, dst)
        names.append("file '" + dst.name + "'")
        names.append(f'duration {frames/24:.8f}')
    listing = folder / 'cuts.txt'
    listing.write_text('\n'.join(names))
    out = folder / 'final.mp4'
    ff('-f', 'concat', '-safe', '1', '-protocol_whitelist', 'file', '-i', listing, '-c:v', 'copy',
       *(['-c:a','aac'] if sound else ['-an']),
       '-movflags', '+faststart', out)
    actual, has_audio = movie(out, max_duration=sum(seconds)+1, min_duration=.20)
    if not math.isclose(actual, sum(seconds), abs_tol=1/24) or sound != has_audio:
        raise ValueError('成片时长或音轨校验失败')
    return bounded_file(out, 40*1024*1024)
