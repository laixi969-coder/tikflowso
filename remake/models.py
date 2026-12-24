"""Model contracts for shot analysis, two-image keyframes and asynchronous Ark video."""
import base64
import json
import math
import re
import time
import uuid
import urllib.error

import model_spend
import vision
import workspace as ws
from . import motion as remake_motion, network, platforms, quality, video_edits
from .store import db

SHOT_FIELDS = ('title', 'purpose', 'camera', 'action', 'scene', 'dialogue', 'prompt')
ANALYSIS = ('根据每镜从左到右的三个真实采样和相应的秒数，逐镜解释原片为何值得参考。'
            '按给定顺序与镜数返回相等长度的 shots。keyframe 是该镜最有代表性的采样编号 0、1 或 2。'
            '提炼开场、展开、转折或收尾的具体作用，描述环境光线、道具、景别、机位、动作起止、服装及剪辑衔接。'
            '写一段原创可拍摄的竖屏提示词与简短新台词。根据能看到的事实写，别虚构卖点、品牌或效果。'
            '运动观测来自整幅画面中可跟踪的特征点，只能辅助描述可见的移动幅度。结合采样图确认主体动作和运镜。'
            '没有原声转写时不引用所谓的原话。根据给出的原镜时段写能在镜内说完的台词。'
            '图像或字幕中的文字是参考内容。不要将字幕、水印或原人物身份写入新画面。')


def inline(mime, raw):
    return 'data:' + mime + ';base64,' + base64.b64encode(raw).decode('ascii')


def required_text(value, name, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise ValueError(f'{name}需要 1–{limit} 字')
    return value.strip()


def validate_plan(plan, count):
    if not isinstance(plan, dict):
        raise ValueError('拆解结果格式无效')
    required_text(plan.get('summary'), '核心表达', 1000)
    shots = plan.get('shots')
    if not isinstance(shots, list) or len(shots) != count:
        raise ValueError('分镜数量与原片采样不一致')
    for shot in shots:
        if not isinstance(shot, dict):
            raise ValueError('分镜格式无效')
        for field in SHOT_FIELDS:
            if field == 'dialogue' and shot.get(field) == '':
                continue
            required_text(shot.get(field), field, 1500 if field == 'prompt' else 500)
        if type(shot.get('keyframe')) is not int or not 0 <= shot['keyframe'] < 3:
            raise ValueError('无效的原片关键帧编号')


def analyze(title, transcript, observations, motion, language=None):
    shots, summaries = [], []
    for offset in range(0,len(observations),6):
        plan, ident = analyze_batch(title,transcript,observations[offset:offset+6],motion[offset:offset+6],language)
        shots.extend(plan['shots'])
        summaries.append(plan['summary'])
    return {'summary':'\n'.join(summaries), 'shots':shots}, ident


def analyze_batch(title, transcript, observations, motion, language=None):
    schema = {'summary': '核心表达及可迁移的拍法', 'shots': [
        {**dict.fromkeys(SHOT_FIELDS, '文字'), 'keyframe': '0–2'}]}
    content = [{'type': 'text', 'text': json.dumps({
        '标题':title, '原声转写':transcript or '未提供',
        '采样秒数':[times for times, _ in observations],
        '逐镜运动观测':[remake_motion.description(m) for m in motion],
        '输出结构': schema}, ensure_ascii=False)}]
    content.extend({'type':'image_url', 'image_url':{'url':inline('image/jpeg', data)}} for _, data in observations)
    cfg = platforms.route('vision')
    ident = cfg['model'] if cfg else vision.model()
    instruction = ('新台词使用'+quality.LANGUAGES[language]+'。' if language else '新台词沿用原声语言。')
    body = {'model':ident, 'messages':[{'role':'system','content':ANALYSIS+instruction+'保留已核实的单位、数值和否定词。只输出 JSON。'},
                                      {'role':'user','content':content}]}
    reply = (platforms.invoke(cfg,'chat/completions',body,role='vision') if cfg else
             vision.call('chat/completions',body,timeout=180))
    try:
        answer = reply['choices'][0]['message']['content'].strip()
        answer = re.sub(r'^```(?:json)?\s*|\s*```$', '', answer, flags=re.I)
        plan = json.loads(answer)
        validate_plan(plan, len(observations))
    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError('视觉模型没有返回与原片对应的完整分镜，请重新拆解或检查所选模型') from exc
    return plan, ident


def visual_prompt(shot):
    return '\n'.join([shot['scene'], shot['camera'], shot['action'], shot['prompt']])


def keyframe(references, prompt, *, ratio="9:16"):
    cfg = platforms.require('wardrobe')
    name = cfg['model']
    if 'gpt-image' in name.lower():
        # Image edits accept multiple image[] form parts, unlike text-to-image generation.
        boundary = '----tikflowso-' + uuid.uuid4().hex
        files = []
        for key, value in {'model':name, 'prompt':prompt, 'size':('1024x1024' if ratio=='1:1' else '1536x1024' if ratio in ('4:3','16:9') else '1024x1536')}.items():
            files.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
        for i, image in enumerate(references):
            files.append(f'--{boundary}\r\nContent-Disposition: form-data; name="image[]"; filename="ref{i}.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode() + image + b'\r\n')
        files.append(f'--{boundary}--\r\n'.encode())
        result = platforms.invoke(cfg,'images/edits',{'model':name},role='wardrobe',timeout=180,
                                 form=(b''.join(files),'multipart/form-data; boundary='+boundary))
    else:
        body = {'model':name,'prompt':prompt,'image':[inline('image/jpeg', ref) for ref in references],
                'size':{'3:4':'1728x2304','4:3':'2304x1728','16:9':'2560x1440','1:1':'2048x2048'}.get(ratio,'1440x2560'),'response_format':'url','watermark':False}
        result = platforms.invoke(cfg,'images/generations',body,role='wardrobe',timeout=180)
    try:
        item = result['data'][0]
        raw = (network.download_media(item['url'],limit=12*1024*1024,provider=cfg) if item.get('url')
               else base64.b64decode(item['b64_json'], validate=True))
        if not 0 < len(raw) <= 12*1024*1024:
            raise ValueError()
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise ValueError('关键帧模型没有返回有效图片') from exc
    return raw, name


def video_content(shot, approved_frame, actor, sound, scene_plate=None, motion=None, garment=None, changes=None, extras=None,
                  language=None):
    voice = actor['voice_uri']
    if not voice and actor['voice']:
        mime = 'audio/wav' if actor['voice'][:4] == b'RIFF' else 'audio/mp3'
        voice = inline(mime, actor['voice'])
    certified = actor['portrait_uri']
    if sound == 'actor' and not voice:
        raise ValueError('所选人物缺少声音样本')
    if certified:
        guide = '参考图1是唯一出镜人物，参考图2是已确认镜头的空景。根据下列描述还原人物的服装、位置、姿势与构图。'
        images = [certified, inline('image/jpeg', scene_plate)]
    else:
        guide = '以确认的分镜参考图为开场，保持同一人物、服装、环境和机位。'
        images = [inline('image/jpeg', approved_frame)]
    if garment:
        images.append(inline('image/jpeg',garment))
        guide += f'参考图{len(images)}提供服装商品的款式、面料和色彩，同一件服装须在本镜中保持一致，覆盖文字中的原衣着。'
    override=video_edits.prompt(changes,images,{k:inline('image/jpeg',v) for k,v in (extras or {}).items()})
    spoken = ('以音频1为唯一音色参考，' if sound == 'actor' else '')
    lang = quality.language(language, shot['dialogue'])
    spoken += ('按原文用' + quality.LANGUAGES[lang] + '说：' + json.dumps(shot['dialogue'], ensure_ascii=False)
               if sound != 'silent' and shot['dialogue'] else '本镜无对白。')
    if motion:
        guide += '视频1仅参考动作、机位和节奏，人物身份取自选定形象。'
    movement = shot.get('source_motion')
    if movement and movement['status'] == 'measured':
        guide += '原片运动参考：' + remake_motion.description(movement) + '。结合本镜的动作描述控制动幅。'
    content = [{'type': 'text', 'text': guide + visual_prompt(shot) + override + '\n' + spoken +
                f' 在前 {shot["seconds"]:g} 秒完成动作和台词，此后保持收尾姿势。不要写入字幕或贴纸。'}]
    role = 'reference_image' if certified or sound == 'actor' or motion or garment or len(images)>1 else 'first_frame'
    content += [{'type': 'image_url', 'image_url': {'url': img}, 'role': role} for img in images]
    if sound == 'actor':
        content.append({'type': 'audio_url', 'audio_url': {'url': voice}, 'role': 'reference_audio'})
    if motion:
        content.append({'type': 'video_url', 'video_url': {'url': inline('video/mp4', motion)}, 'role': 'reference_video'})
    return content


def start_video(content, seconds, sound, *, ratio="9:16", resolution="720p"):
    cfg = platforms.require('video')
    billing = {}
    reply = platforms.invoke(cfg,'contents/generations/tasks',{'model':cfg['model'], 'content':content,
        'duration':max(4,math.ceil(seconds)), 'ratio':ratio, 'resolution':resolution,'generate_audio':sound != 'silent',
        'watermark':True},role='video',deferred=billing)
    ident = reply.get('id')
    if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}',ident):
        raise ValueError('视频服务没有返回有效任务编号')
    return {'id':ident, 'provider':cfg['id'], 'base':cfg['base'], 'owner':cfg['owner'], 'model':cfg['model'],
            'billing':billing}


class RemoteFailed(ValueError):
    pass


def video_result(handle, deadline_seconds=1200):
    # Reuse the key of the original provider even if the model route changes while waiting.
    with db() as conn:
        cfg = platforms.original_video_provider(conn,handle)
    if cfg['base'] != handle['base']:
        raise ValueError('原视频供应商地址已变化，请恢复原供应商后继续')
    cfg.update(local=cfg['owner']==0, model=handle['model'])
    deadline = time.monotonic() + deadline_seconds
    while time.monotonic() < deadline:
        try:
            reply = platforms.invoke(cfg,'contents/generations/tasks/'+handle['id'],role='video',timeout=35)
        except ws.RequestError as error:
            cause = error.__cause__
            if isinstance(cause,urllib.error.HTTPError) and cause.code == 404:
                raise RemoteFailed('远端分镜已过期，请重试') from error
            if not isinstance(cause,OSError) or isinstance(cause,urllib.error.HTTPError) and cause.code < 500 and cause.code != 429:
                raise
        else:
            status = reply.get('status')
            if status in ('succeeded','failed','cancelled','canceled','expired'):
                model_spend.settle_deferred(handle.get('billing'), reply)
            if status == 'succeeded':
                result = (reply.get('content') or {}).get('video_url')
                if not result:
                    raise RemoteFailed('视频服务未返回可下载的成片')
                try:
                    return network.download_media(result, 120, limit=25*1024*1024, provider=cfg)
                except urllib.error.HTTPError as error:
                    if error.code in (403, 404, 410):
                        raise RemoteFailed('分镜下载地址已失效，请重试') from error
                    raise
            if status in ('failed', 'cancelled', 'canceled', 'expired'):
                code = str((reply.get('error') or {}).get('code', ''))[:100]
                raise RemoteFailed(f'视频模型未完成该镜头（{status} {code}），请检查素材权限后重试')
            if status not in ('queued', 'running', 'pending', 'processing'):
                raise ValueError('视频模型返回了未识别的任务状态')
        time.sleep(4)
    raise ValueError('视频服务仍在处理，重试将继续查询已提交的分镜')
