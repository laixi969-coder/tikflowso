"""Workspace-owned originals, actor references and resumable video remake jobs."""
import base64
import hashlib
import json
import logging
import re
import tempfile
from pathlib import Path

import control_settings
import model_spend
import transcription
import vision
import workspace as ws
from . import media, models, motion as remake_motion, package, platforms, quality, share, network, video_edits
from .store import db, dumps, uid, using
from workspace import now

RESOURCES = Path(__file__).parent / 'resources' / 'sample'
TERMINAL = ('SUCCEEDED','FAILED')
STAGES = {'analyze':'source', 'board':'analyzed', 'render':'board'}
NEXT = {'analyze':'analyzed', 'board':'board', 'render':'complete'}
SAMPLE_ACTOR, SOURCE_ACTOR = 'example', 'source'
PUBLIC_SLOTS = re.compile(r'original|final|garment|(?:frame|board|motion)-(?:0|[1-9][0-9]?)')


def row_for(c, project, ident):
    row = c.execute('SELECT * FROM video_remakes WHERE id=? AND project_id=?', (ident, project)).fetchone()
    if not row:
        raise ws.RequestError(404,'当前工作区找不到这份视频复刻')
    return row


def last_task(c, row):
    if row['task_id']:
        task = c.execute('SELECT id,kind,state,error,result,period FROM remake_jobs WHERE id=?', (row['task_id'],)).fetchone()
        if task:
            result = json.loads(task['result'] or '{}')
            if task["state"]=="FAILED" and task["kind"]=="render":
                clips,handles=c.execute("""SELECT COUNT(clip),COUNT(CASE WHEN clip IS NULL THEN handle END)
                    FROM remake_segments WHERE remake_id=?""",(row["id"],)).fetchone()
                result.update(saved_clips=clips,pending_handles=handles)
            return {**dict(task), 'result': result}
    return None


def editable(c, project, ident, revision):
    row = row_for(c, project, ident)
    task = last_task(c, row)
    if task and task['state'] not in TERMINAL:
        raise ws.RequestError(409,'这份作品正在处理中，请等待当前任务结束')
    if type(revision) is not int or row['revision'] != revision:
        raise ws.RequestError(409,'作品版本已更新，请刷新后重试')
    return row


def save_blob(c, ident, slot, raw):
    c.execute('INSERT OR REPLACE INTO remake_media VALUES (?,?,?)', (ident, slot, raw))


def blob(ident, slot):
    with db() as c:
        row = c.execute('SELECT bytes FROM remake_media WHERE remake_id=? AND slot=?', (ident, slot)).fetchone()
    if not row:
        raise ValueError('分镜素材缺失，请重新准备作品')
    return row[0]


def check_capacity(c, project):
    if c.execute('SELECT COUNT(*) FROM video_remakes WHERE project_id=?', (project,)).fetchone()[0] >= 150:
        raise ValueError('项目最多保存 150 份视频复刻，请先删除旧作品')


def capacity(conn, project, extra=0):
    total = conn.execute("""SELECT
        (SELECT coalesce(sum(length(bytes)),0) FROM remake_media m JOIN video_remakes w ON w.id=m.remake_id WHERE w.project_id=?) +
        (SELECT coalesce(sum(length(clip)),0) FROM remake_segments s JOIN video_remakes w ON w.id=s.remake_id WHERE w.project_id=?) +
        (SELECT coalesce(sum(length(photo)+coalesce(length(voice),0)),0) FROM remake_actors WHERE project_id=?)""",
        (project,project,project)).fetchone()[0]
    total += conn.execute("SELECT coalesce(sum(length(body)),0) FROM content_blobs WHERE owner=?", (project,)).fetchone()[0]
    if total+extra > 512*1024*1024:
        raise ws.RequestError(413, '工作区复刻素材已达到 512 MiB，请先删除旧作品')


def readiness():
    caps = {role: cfg['model'] for role in platforms.ROLES if (cfg := platforms.route(role))}
    if 'vision' not in caps and vision.status() == 'configured':
        caps['vision'] = vision.model()
    return caps


def create(conn, user, args, upload=None):
    project = ws.workspace(user)
    sample = args.get('sample') is True
    if not sample:
        ws.signed_in(user)
    title = str(args.get('title') or '视频复刻').strip()[:140] or '视频复刻'
    mode = 'demo' if sample else args.get('mode') or ('live' if readiness().get('vision') else 'demo')
    if mode not in ('live','demo'):
        raise ValueError('请选择 AI 复刻或本地分镜样片')
    transcript = args.get('transcript','')
    if not isinstance(transcript,str) or len(transcript)>12000:
        raise ValueError('原声文字最多 12000 字')
    data = {'transcript':transcript.strip()}
    if not sample and 'language' in args:
        data['language'] = quality.language(args['language'])
    if upload is not None:
        if not 12 <= len(upload) <= media.MAX_BYTES or upload[4:8] != b'ftyp':
            raise ValueError('请上传 25 MiB 以内的有效 MP4')
        data['origin'] = 'upload'
    elif sample:
        data['origin'], title = 'sample', '四个镜头看外套搭配'
    else:
        url, resolver = share.source(args.get('url'))
        if resolver:
            platforms.require('share')
        data.update(origin='share' if resolver else 'direct', url=url)
    ident = uid()
    conn.execute('BEGIN IMMEDIATE')
    check_capacity(conn,project)
    capacity(conn,project,len(upload or b''))
    conn.execute('INSERT INTO video_remakes VALUES (?,?,?,?,?,?,?,?,?)',
                 (ident,project,title,mode,'source',0,dumps(data),None,now()))
    if mode == 'live':
        conn.execute("INSERT INTO cost_outputs(id,kind,owner) VALUES(?,'film',?)", (ident,project))
    if upload is not None:
        save_blob(conn,ident,'upload',upload)
    enqueue(conn,user,ident,'analyze',{'revision':0})
    return {'id':ident}


def variant(user, project, ident, args):
    token = args.get('request_id')
    if not isinstance(token, str) or not re.fullmatch(r'[a-f0-9]{32}', token):
        raise ValueError('创建新版本需要有效的请求编号')
    variant_id = hashlib.sha256(f'{user}/{project}/{ident}/{token}'.encode()).hexdigest()[:32]
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row_for(c, project, ident)
        if c.execute('SELECT 1 FROM video_remakes WHERE project_id=? AND id=?',(project,variant_id)).fetchone():
            return variant_id
        row = editable(c, project, ident, args.get('revision'))
        if row['stage'] not in ('board','complete'):
            raise ValueError('准备好人物分镜后就能制作新版本')
        check_capacity(c, project)
        data = json.loads(row['data'])
        root = data.get('variant_root',ident)
        base = data.get('variant_title',row['title'])
        version = 1 + c.execute("SELECT COALESCE(MAX(json_extract(data,'$.variant_number')),1) FROM video_remakes "
                                "WHERE project_id=? AND json_extract(data,'$.variant_root')=?",(project,root)).fetchone()[0]
        for key in ('output_motion','reused_shots'):
            data.pop(key, None)
        data.update(variant_root=root, variant_of=ident, variant_title=base, variant_number=version)
        c.execute('INSERT INTO video_remakes VALUES (?,?,?,?,?,?,?,?,?)',
                  (variant_id,project,base[:125]+f' · 版本 {version}',row['mode'],'board',0,dumps(data),None,now()))
        if row['mode'] == 'live':
            c.execute("INSERT INTO cost_outputs(id,kind,owner) VALUES(?,'film',?)", (variant_id,project))
        c.execute("INSERT INTO remake_media SELECT ?,slot,bytes FROM remake_media WHERE remake_id=? AND "
                  "(slot IN ('original','garment') OR slot GLOB 'ref-*' OR slot GLOB 'frame-[0-9]*' OR slot GLOB 'board-[0-9]*' "
                  "OR slot GLOB 'motion-[0-9]*' OR slot GLOB 'plate-[0-9]*')", (variant_id, ident))
        # Copy only complete media, never a pending supplier task or billing handle.
        # A variant remains usable if its original is subsequently deleted.
        c.execute("""INSERT INTO remake_segments SELECT ?,shot,signature,NULL,clip
                     FROM remake_segments WHERE remake_id=? AND clip IS NOT NULL""", (variant_id, ident))
        capacity(c, project)
    return variant_id


def list_works(project):
    with db() as c:
        works = [dict(r) for r in c.execute('SELECT id,title,mode,stage,updated_at FROM video_remakes '
            'WHERE project_id=? ORDER BY updated_at DESC,id DESC LIMIT 150', (project,))]
        actors = [dict(r) for r in c.execute("SELECT id,name,(voice IS NOT NULL OR voice_uri!='') AS has_voice "
            "FROM remake_actors WHERE project_id=? ORDER BY name,id", (project,))]
    routes={role:('个人' if cfg['owner'] else '共享')+' · '+cfg['base'].split('/')[2]+' · '+cfg['model']
            for role in (*platforms.ROLES,'share') if (cfg:=platforms.route(role))}
    return {'works': works, 'actors': actors, 'capabilities': readiness(), 'share_ready':bool(platforms.route('share')),
            'destinations':routes}


def detail(project, ident):
    with db() as c:
        c.execute('BEGIN')
        row = row_for(c, project, ident)
        data = json.loads(row['data'])
        if data.get('shots'):
            data['frame_edges'] = media.timeline(s['seconds'] for s in data['shots'])
        return {'id': ident, 'title': row['title'], 'mode': row['mode'], 'stage': row['stage'],
                'revision': row['revision'], 'task': last_task(c, row), **data}


def asset_uri(value):
    if not value:
        return ''
    if not isinstance(value, str) or not re.fullmatch(r'(?:asset://)?[a-zA-Z0-9_-]{1,160}', value.strip()):
        raise ValueError('请填写方舟素材库中的有效素材 ID')
    return 'asset://' + value.strip().removeprefix('asset://')


def image_data(value):
    if not isinstance(value, str) or len(value)>2800000:
        raise ValueError('请选择 2 MiB 以内的参考照片')
    match = re.fullmatch(r'data:image/(?:jpeg|png|webp);base64,([A-Za-z0-9+/=]+)', value)
    if not match:
        raise ValueError('参考照片支持 JPG、PNG 和 WebP')
    return base64.b64decode(match[1], validate=True)


def create_actor(user, project, data):
    name = models.required_text(data.get('name'), '人物名称', 80)
    portrait_uri, voice_uri = asset_uri(data.get('portrait_uri')), asset_uri(data.get('voice_uri'))
    raw = image_data(data.get('photo'))
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        photo = media.photo(folder, raw, 'actor')
        voice = None
        if data.get('voice'):
            if not isinstance(data['voice'],str) or len(data['voice'])>2800000:
                raise ValueError('声音样本最多 2 MiB')
            if voice_uri:
                raise ValueError('请在声音样本和方舟声音素材中选择一项')
            match = re.fullmatch(r'data:audio/(wav|x-wav|wave|mpeg|mp3);base64,([A-Za-z0-9+/=]+)', data['voice'])
            if not match:
                raise ValueError('声音样本需为 WAV 或 MP3')
            voice = media.voice_sample(folder, base64.b64decode(match[2], validate=True),
                                       'mp3' if match[1] in ('mpeg', 'mp3') else 'wav')
    ident = uid()
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        member = ws.get_user(c, user)
        if member is None or not member['email'] or ws.workspace(member) != project:
            raise ws.RequestError(403, '账户或工作区已变更，请刷新后重试')
        if c.execute('SELECT count(*) FROM remake_actors WHERE project_id=?', (project,)).fetchone()[0] >= 100:
            raise ValueError('项目人物数量已达 100，请先删除不用的形象')
        capacity(c, project, len(photo)+len(voice or b''))
        c.execute('INSERT INTO remake_actors VALUES (?,?,?,?,?,?,?)',
                  (ident, project, name, photo, voice, portrait_uri, voice_uri))
    return ident


def actor_for(c, project, ident, demo=False):
    if ident == SOURCE_ACTOR:
        return {'id': ident, 'name': '原片人物', 'photo': None, 'voice': None, 'portrait_uri': '', 'voice_uri': ''}
    if demo and ident == SAMPLE_ACTOR:
        return {'id': ident, 'name': '阿栗 · 示例角色', 'photo': (RESOURCES/'example-0.jpg').read_bytes(),
                'voice': None, 'portrait_uri': '', 'voice_uri': ''}
    row = c.execute('SELECT * FROM remake_actors WHERE id=? AND project_id=?', (ident, project)).fetchone()
    if not row:
        raise ValueError('请选择当前项目的出镜人物')
    return dict(row)


def delete_actor(project, ident):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute("SELECT 1 FROM video_remakes w LEFT JOIN remake_jobs t ON w.task_id=t.id WHERE w.project_id=? "
                     "AND (json_extract(w.data,'$.actor_id')=? OR (json_extract(t.payload,'$.actor_id')=? "
                     "AND t.state NOT IN ('SUCCEEDED','FAILED','PARTIAL','CANCELLED')))", (project, ident, ident)).fetchone():
            raise ValueError('此人物仍用于已保存的复刻，请先移除对应作品')
        if not c.execute('DELETE FROM remake_actors WHERE id=? AND project_id=?', (ident, project)).rowcount:
            raise ValueError('人物形象不存在')


def board_prefix(actor_id, garment_hash):
    return 'prep-'+actor_id+('-garment-'+garment_hash if garment_hash else '')+'-'


def enqueue(conn, user, ident, kind, args):
    if kind not in STAGES:
        raise ValueError('未知的复刻步骤')
    project = ws.workspace(user)
    if not conn.in_transaction:
        conn.execute('BEGIN IMMEDIATE')
    ws.check_actor(conn, user)
    row = editable(conn,project,ident,args.get('revision'))
    if row['stage'] != STAGES[kind] and not (kind == 'board' and row['stage'] == 'board'):
        raise ValueError('请从作品当前步骤继续')
    demo = row['mode'] == 'demo'
    data = json.loads(row['data'])
    if not demo or data['origin'] != 'sample':
        ws.signed_in(user)
    if not demo:
        role = {'analyze':'vision','board':'wardrobe','render':'video'}[kind]
        if role not in readiness():
            platforms.require(role)
    payload = {'revision':row['revision']}
    if kind == 'analyze' and 'transcript' in args:
        text = args['transcript']
        if not isinstance(text,str) or len(text)>12000:
            raise ValueError('补充口播最多 12000 字')
        data['transcript']=text.strip()
        conn.execute('UPDATE video_remakes SET data=? WHERE id=?',(dumps(data),ident))
    if kind == 'board' and args.get('accept_trial') is True:
        if not data.get('trial'):
            raise ValueError('请先试做一镜')
        payload.update(data['trial'])
        payload.pop('trial_index')
        payload['revision']=row['revision']
        actor_for(conn,project,payload['actor_id'],demo)
    elif kind == 'board' and 'redo' in args:
        i=args['redo']
        if row['stage']!='board' or type(i)!=int or not 0<=i<len(data['shots']):
            raise ValueError('请选择已确认分镜中的一镜')
        actor_for(conn,project,data['actor_id'],demo)
        payload.update(redo=i,actor_id=data['actor_id'],changes=data.get('changes',{}),
                       garment_asset_id=data.get('garment_asset_id'),garment_name=data.get('garment_name'),
                       garment_hash=uid(),garment_normalized=True)
        conn.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'prep-*'",(ident,))
    elif kind == 'board':
        if args.get('trial_index') is not None:
            i=args['trial_index']
            if demo or row['stage']!='analyzed' or type(i)!=int or not 0<=i<len(data['shots']):
                raise ValueError('请选择有效的试做镜头')
            payload['trial_index']=i
        actor = actor_for(conn,project,args.get('actor_id'),demo)
        payload['actor_id'] = actor['id']
        changes=video_edits.prepare(conn,ident,data,args,demo)
        payload['changes']=changes
        raw = None
        if args.get('garment'):
            raw = image_data(args['garment'])
            name = str(args.get('garment_name') or '服装商品图')[:120]
        elif args.get('keep_garment') and data.get('garment_asset_id'):
            raw = conn.execute("SELECT bytes FROM remake_media WHERE remake_id=? AND slot='garment'",(ident,)).fetchone()[0]
            name = data['garment_name']
        conn.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'input-garment-*'",(ident,))
        if raw:
            digest = hashlib.sha256(raw).hexdigest()
            payload.update(garment_asset_id=digest, garment_hash=digest, garment_name=name)
            save_blob(conn,ident,'input-garment-'+digest,raw)
            if not args.get('garment'):
                payload['garment_normalized'] = True
        if (row['stage'] == 'board' and actor['id'] == data['actor_id'] and not args.get('garment')
                and bool(raw) == bool(data.get('garment_asset_id'))):
            touched = set(changes.get('shots', [])) | set(data.get('changes', {}).get('shots', []))
            if touched:
                payload['touched'] = sorted(touched)
        if changes:
            payload['garment_hash']=hashlib.sha256(dumps([payload.get('garment_hash'),changes]).encode()).hexdigest()
        conn.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'prep-*' AND slot NOT GLOB ?",
                     (ident,board_prefix(actor['id'],payload.get('garment_hash'))+'[0-9]*-*'))
        capacity(conn,project)
    if kind == 'render':
        sound = args.get('sound','silent' if demo else 'native')
        motion = args.get('motion',False)
        if type(motion) is not bool or sound not in ('silent','native','actor') or (demo and sound!='silent'):
            raise ValueError('请选择可用的声音与动作参考方式')
        if sound == 'actor' and not data.get('has_voice'):
            raise ValueError('此人物缺少声音样本')
        language = quality.language(args.get('language', data.get('language')),
                                    ' '.join(s['dialogue'] for s in data['shots']))
        if sound != 'silent':
            for i, shot in enumerate(data['shots'], 1):
                quality.check_length(shot['dialogue'], shot['seconds'], f'第 {i} 镜口播')
        payload.update(sound=sound,motion=motion,language=language)
    period = ws.consume(conn,user,'generation')
    job = uid()
    conn.execute("INSERT INTO remake_jobs(id,work,user_id,kind,state,payload,updated_at,period) VALUES(?,?,?,?,'QUEUED',?,?,?)",
                 (job,ident,user['id'],kind,dumps(payload),now(),period))
    conn.execute('UPDATE video_remakes SET task_id=?,updated_at=? WHERE id=?',(job,now(),ident))
    return {'id':ident,'job':job}


def update_board(project, ident, args):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = editable(c, project, ident, args.get('revision'))
        if row['stage'] != 'board':
            raise ValueError('只能编辑等待确认的分镜')
        data = json.loads(row['data'])
        changes = args.get('shots')
        if 'language' in args:
            data['language'] = quality.language(args['language'])
        if not isinstance(changes, list) or len(changes) != len(data['shots']):
            raise ValueError('镜头数量已变化，请刷新后重试')
        for shot, change in zip(data['shots'], changes):
            if not isinstance(change, dict):
                raise ValueError('无效的分镜')
            shot['prompt'] = models.required_text(change.get('prompt'), '镜头提示词', 1500)
            line = change.get('dialogue')
            if not isinstance(line, str) or len(line) > 500:
                raise ValueError('单镜台词最多 500 字')
            shot['dialogue'] = line.strip()
            seconds = change.get('seconds')
            if type(seconds) not in (int,float) or not .25 <= seconds <= 15:
                raise ValueError('每镜成片时长须为 0.25–15 秒')
            shot['seconds'] = round(seconds,2)
        if dumps(data) == row['data']:
            return
        c.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'prep-*'",(ident,))
        c.execute('UPDATE video_remakes SET data=?,revision=revision+1,updated_at=? WHERE id=?', (dumps(data), now(), ident))


def delete(project, ident, revision):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        editable(c, project, ident, revision)
        c.execute('DELETE FROM video_remakes WHERE id=?', (ident,))


def require_active_task(conn, task):
    active = conn.execute("""SELECT 1 FROM remake_jobs j JOIN users u ON u.id=j.user_id
        WHERE j.id=? AND j.state='PROCESSING' AND COALESCE(u.owner,u.id)=?""",
        (task['id'], task['project_id'])).fetchone()
    if not active:
        raise ValueError('复刻任务已结束或提交者已离开此工作区')


def progress(task, message, done=0, total=0):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_active_task(c, task)
        c.execute("UPDATE remake_jobs SET result=?,updated_at=? WHERE id=?",
                  (dumps({'remake_id': task['work'], 'message': message, 'done': done, 'total': total}), now(), task['id']))



def sample_shots(edges, sample):
    titles = ('亮相与提问', '深色外套对照', '拉近查看细节', '回到全身搭配')
    cameras = ('固定中景，人物在窗边居中', '同机位切第二套造型', '拉近到上半身', '回到全身景别')
    lines = ('同一件外套，你会怎么搭？', '换个颜色，再看整体轮廓。', '拉近一点，看领口和衣摆。', '把镜头拉远，两种搭法都看清了。')
    return {'summary': '同一布景依次展示造型、颜色与局部细节，最后回到全身对照。' if sample else
            '已从上传原片提取实际画面，以下是演示用的分镜草稿。',
            'shots': [
                {'title': titles[i] if sample else f'分镜 {i+1}', 'keyframe': 1,
                 'purpose': ('建立对照，给观众一个观察重点' if sample else '核对本段画面再决定拍法'),
                 'scene': '窗边、暖色墙面、低沙发和盆栽' if sample else '以原片关键帧中的环境为参考',
                 'camera': cameras[i] if sample else '核对参考画面的景别与机位',
                 'action': ('摆出搭配姿势，手臂朝衣身示意' if sample else '依据原片确认动作起止'),
                 'dialogue': lines[i] if sample else '', 'prompt': (cameras[i]+'。人物在窗边展示外套，留出手部空间。'
                 if sample else '保持参考构图，使用所选人物重新演绎本镜头。'),
                 'seconds': round(end-start,2)} for i, (start, end) in enumerate(edges)]}


def analyze(task, data, folder, demo):
    progress(task, '正在读取原片')
    origin, title = data['origin'], task['title']
    sample = origin == 'sample'
    if sample:
        raw = (RESOURCES/'sample.mp4').read_bytes()
    elif origin == 'upload':
        raw = blob(task['work'], 'upload')
    else:
        raw = share.download(data['url'])
    source, duration, audio = media.prepare_source(folder, raw)
    transcript = data.get('transcript', '')
    basis = '手动提供' if transcript else '无原声' if not audio else '未转写'
    if audio and not transcript:
        if not demo and (cfg := platforms.route('speech')):
            progress(task, '正在转写口播')
            audio_bytes = media.speech_track(folder, source)
            form = network.multipart({'model':cfg['model']}, 'file', 'speech.mp3', audio_bytes, 'audio/mpeg')
            reply = platforms.invoke(cfg,'audio/transcriptions',{'model':cfg['model']},role='speech',form=form)
            transcript = models.required_text(reply.get('text'),'语音转写结果',60000)[:12000]
            basis = '模型转写'
        elif transcription.available():
            progress(task, '正在本机转写口播')
            try:
                transcript = transcription.transcribe(source)['text'][:12000]
                basis = '本机转写' if transcript else '未识别到口播'
            except (ws.RequestError, ValueError):
                basis = '本机转写未取得文字'
    edges = [(i*4., (i+1)*4.) for i in range(4)] if sample else media.ranges(source, duration)
    frames, observations = [], []
    for i, (start, end) in enumerate(edges):
        progress(task, f'正在提取原片第 {i+1} 镜', i, len(edges))
        pics, sheet = media.samples(folder, source, i, start, end)
        frames.append(pics)
        observations.append(([p[0] for p in pics], sheet))
    progress(task, '正在测量各镜头的运动幅度')
    movement = remake_motion.observe(source, edges)
    progress(task, '正在拆解内容结构和镜头动作')
    plan, model = ((sample_shots(edges, sample), 'demo-storyboard') if demo else
                   models.analyze(title, transcript, observations, movement, data.get('language')))
    files = {'original': media.bounded_file(source)}
    shots = []
    for i, (shot, (start, end)) in enumerate(zip(plan['shots'], edges)):
        at, frame = frames[i][shot['keyframe']]
        files[f'frame-{i}'] = frame.read_bytes()
        files[f'motion-{i}'] = media.motion_clip(folder, source, start, end)
        shots.append({**{key: shot[key] for key in models.SHOT_FIELDS}, 'seconds': round(end-start,2),
                      'start': start, 'end': end, 'at': at, 'source_motion': movement[i]})
    data.update(duration=duration, summary=plan['summary'], shots=shots, transcript=transcript, transcript_source=basis)
    if not data.get('language'):
        data['language'] = quality.language(None, ' '.join(s['dialogue'] for s in shots))
    return title, model, files


def board(task, data, folder, actor, demo, payload):
    files, used = {}, set()
    redo=payload.get('redo')
    selected=payload.get('trial_index',redo)
    changes=payload.get('changes',{})
    extras={}
    for key in changes.get('refs',{}):
        if redo is not None:
            extras[key]=blob(task['work'],'ref-'+key)
        else:
            source=blob(task['work'],'input-ref-'+key)
            if hashlib.sha256(source).hexdigest()!=changes['refs'][key]:
                raise ValueError('试做参考已变化，请重新选择')
            extras[key]=media.photo(folder,source,'ref-'+key)
        files['ref-'+key]=extras[key]
    garment_id = payload.get('garment_asset_id') or ''
    garment = None
    if garment_id:
        raw = blob(task['work'],'garment' if redo is not None else 'input-garment-'+garment_id)
        garment = raw if payload.get('garment_normalized') else media.photo(folder,raw,'garment')
        files['garment'] = garment
    for i, shot in enumerate(data['shots']):
        if selected is not None and i!=selected:
            continue
        if 'touched' in payload and i not in payload['touched']:
            continue
        progress(task, f'正在准备第 {i+1} 镜的人物与场景', i, len(data['shots']))
        prefix = board_prefix(actor['id'],payload.get('garment_hash',''))+f'{i}-'
        with db() as c:
            cached = {r['slot'][len(prefix):]:r['bytes'] for r in c.execute(
                'SELECT slot,bytes FROM remake_media WHERE remake_id=? AND slot GLOB ?', (task['work'], prefix+'*'))}
        if 'model' in cached:
            used.update(json.loads(cached.pop('model')))
            files.update({f'{slot}-{i}':raw for slot, raw in cached.items()})
            continue
        ref = blob(task['work'], f'frame-{i}')
        if demo:
            raw = ((RESOURCES/f'example-{i}.jpg').read_bytes() if data['origin'] == 'sample' and actor['id'] == SAMPLE_ACTOR and not garment
                   else media.demo_frame(folder, ref, actor['photo'], garment))
            used.add('demo-storyboard')
        else:
            refs = [ref]
            prompt = '输出一张 9:16 竖屏关键帧。保持图1的机位、环境、动作和构图。'
            if actor['photo']:
                refs.append(actor['photo'])
                prompt += '图2为唯一出镜人物，保留其面部与外形。'
            else:
                prompt += '沿用图1中的出镜人物与外形。'
            if garment:
                refs.append(garment)
                prompt += f'服装完全以图{len(refs)}的商品为准，保持其廓形、颜色、纹理和细节，服装替换优先于镜头描述中的原衣着。'
            else:
                prompt += '沿用图1中的服装。'
            current=changes if i in changes.get('shots',[]) else {}
            override=video_edits.prompt(current,refs,extras)
            result, model = models.keyframe(refs, prompt+'不添加字幕和贴纸。\n'+models.visual_prompt(shot)+'\n'+override)
            raw = media.photo(folder, result, 'board')
            shot_models = [model]
            prepared = {'board': raw}
            if actor['portrait_uri']:
                # Certified portraits go to Seedance by asset ID. Preserve the reviewed setting with a clean background plate.
                plate, model = models.keyframe([raw], '精确保留这张已确认分镜的房间、布景、道具、光线和机位，输出相同构图的空景，没有人物。')
                prepared['plate'] = media.photo(folder, plate, 'plate')
                files[f'plate-{i}'] = prepared['plate']
                shot_models.append(model)
            used.update(shot_models)
            with db() as c:
                c.execute('BEGIN IMMEDIATE')
                require_active_task(c, task)
                for slot, item in prepared.items():
                    save_blob(c, task['work'], prefix+slot, item)
                save_blob(c, task['work'], prefix+'model', dumps(shot_models).encode())
                capacity(c, task['project_id'])
        files[f'board-{i}'] = raw
    if 'trial_index' in payload:
        data['trial']=payload
        return task['title'], ', '.join(sorted(used)), files
    data.pop('trial',None)
    data['changes']=changes
    data.update(actor_id=actor['id'], actor_name=actor['name'], has_voice=bool(actor['voice'] or actor['voice_uri']),
                garment_asset_id=garment_id, garment_name=payload.get('garment_name',''))
    return task['title'], ', '.join(sorted(used)), files


def checkpoint(task, index, signature, handle=None, clip=None):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_active_task(c, task)
        c.execute('INSERT OR REPLACE INTO remake_segments VALUES (?,?,?,?,?)',
                  (task['work'], index, signature, dumps(handle) if handle else None, clip))
        capacity(c, task['project_id'])


def render_movie(task, data, folder, actor, sound, demo, use_motion):
    clips, used = [], set()
    reused = []
    language = data.get('language', 'zh-CN')
    garment = blob(task['work'],'garment') if data.get('garment_asset_id') else None
    changes=data.get('changes',{})
    extras={key:blob(task['work'],'ref-'+key) for key in changes.get('refs',{})}
    wardrobe_hash = hashlib.sha256(garment).hexdigest() if garment else None
    for i, shot in enumerate(data['shots']):
        progress(task, f'正在生成第 {i+1} / {len(data["shots"])} 镜', i, len(data['shots']))
        inputs = [shot, actor['id'], sound, use_motion]
        current=changes if i in changes.get('shots',[]) else {}
        if current:
            inputs.append(current)
        if wardrobe_hash:
            inputs.append(wardrobe_hash)
        # Preserve pre-upgrade Mandarin/silent retry signatures.
        if sound != 'silent' and language != 'zh-CN':
            inputs.append(language)
        sig = hashlib.sha256(dumps(inputs).encode()).hexdigest()
        with db() as c:
            prev = c.execute('SELECT handle,clip FROM remake_segments WHERE remake_id=? AND shot=? AND signature=?',
                             (task['work'], i, sig)).fetchone()
        handle = json.loads(prev['handle']) if prev and prev['handle'] else None
        clip = prev['clip'] if prev else None
        if clip:
            reused.append(i)
        else:
            frame = blob(task['work'], f'board-{i}')
            if demo:
                clip = media.demo_clip(folder, frame, shot['seconds'], i)
            else:
                if not handle:
                    plate = blob(task['work'], f'plate-{i}') if actor['portrait_uri'] else None
                    motion = blob(task['work'], f'motion-{i}') if use_motion else None
                    content = models.video_content(shot, frame, actor, sound, plate, motion, garment, current, extras,
                                                   language=language)
                    handle = models.start_video(content, shot['seconds'], sound)
                    checkpoint(task, i, sig, handle)
                try:
                    clip = models.video_result(handle)
                    check = folder / 'check.mp4'
                    check.write_bytes(clip)
                    try:
                        length, audio = media.movie(check, max_duration=30)
                    except ValueError as error:
                        raise models.RemoteFailed('视频服务返回的文件无法播放，请重试此分镜') from error
                    if length < shot['seconds']-.4 or (sound != 'silent' and not audio):
                        raise models.RemoteFailed('生成的镜头时长或声音不符合要求，请重试该镜头')
                except models.RemoteFailed:
                    checkpoint(task, i, sig)
                    raise
            checkpoint(task, i, sig, handle, clip)
        used.add(handle['provider']+'/'+handle['model'] if handle else 'demo-storyboard' if demo else 'cached')
        clips.append(clip)
    progress(task, '正在合成并校验竖屏 MP4', len(clips), len(clips))
    result = media.assemble(folder, clips, [s['seconds'] for s in data['shots']], sound != 'silent')
    progress(task, '正在对照原片与成片的逐镜运动', len(clips), len(clips))
    shots = data['shots']
    if any(not s.get('source_motion') or s['source_motion']['status'] == 'unavailable' for s in shots):
        original = folder / 'original.mp4'
        original.write_bytes(blob(task['work'], 'original'))
        for shot, observed in zip(shots, remake_motion.observe(original, [(s['start'], s['end']) for s in shots])):
            if not shot.get('source_motion') or shot['source_motion']['status'] == 'unavailable':
                shot['source_motion'] = observed
    data.update(sound=sound, use_motion=use_motion, reused_shots=reused,
                output_motion=remake_motion.compare(folder / 'final.mp4', shots))
    return task['title'], ', '.join(sorted(used)), {'final': result}


def run(task, payload):
    ident, project, kind = task['work'], task['project_id'], task['kind']
    with db() as c:
        row = row_for(c, project, ident)
        demo = row['mode'] == 'demo'
        data = json.loads(row['data'])
        actor = (actor_for(c, project, payload.get('actor_id') or data.get('actor_id'), demo)
                 if kind != 'analyze' else None)
    task = {**task, 'work': ident, 'title': row['title']}
    with tempfile.TemporaryDirectory(prefix='tikflowso-remake-') as directory:
        folder = Path(directory)
        if kind == 'analyze':
            title, model, files = analyze(task, data, folder, demo)
        elif kind == 'board':
            title, model, files = board(task, data, folder, actor, demo, payload)
        else:
            data['language'] = payload.get('language', data.get('language', 'zh-CN'))
            title, model, files = render_movie(task, data, folder, actor, payload['sound'], demo, payload.get('motion', False))
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        require_active_task(c, task)
        trial='trial_index' in payload
        stage='analyzed' if trial else NEXT[kind]
        updated = c.execute('UPDATE video_remakes SET title=?,stage=?,data=?,revision=revision+1,updated_at=? '
                            'WHERE id=? AND task_id=? AND revision=?', (title, stage, dumps(data), now(),
                                                                        ident, task['id'], payload['revision']))
        if not updated.rowcount:
            raise ValueError('作品版本已变化，生成结果未覆盖当前版本')
        if kind=='board' and 'redo' in payload:
            c.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'prep-*'",(ident,))
        elif kind == 'board' and not trial:
            if 'touched' not in payload:
                c.execute("DELETE FROM remake_media WHERE remake_id=? AND slot GLOB 'plate-*'", (ident,))
            c.execute("DELETE FROM remake_media WHERE remake_id=? AND (slot GLOB 'prep-*' "
                      "OR slot GLOB 'input-garment-*' OR slot GLOB 'input-ref-*' OR slot GLOB 'ref-*' OR slot='garment')", (ident,))
        for slot, raw in files.items():
            save_blob(c, ident, slot, raw)
        if kind == 'analyze':
            c.execute("DELETE FROM remake_media WHERE remake_id=? AND slot='upload'", (ident,))
        if kind == 'board' and ('redo' in payload or 'touched' in payload):
            changed = [payload['redo']] if 'redo' in payload else payload['touched']
            c.executemany('DELETE FROM remake_segments WHERE remake_id=? AND shot=?', [(ident,i) for i in changed])
        elif kind == 'board' or (kind == 'render' and demo):
            c.execute('DELETE FROM remake_segments WHERE remake_id=?', (ident,))
        elif kind == 'render':
            c.execute('UPDATE remake_segments SET handle=NULL WHERE remake_id=?', (ident,))
        c.execute("UPDATE remake_jobs SET state='SUCCEEDED',model=?,updated_at=? WHERE id=?", (model,now(),task['id']))
        capacity(c, project)
        model_spend.finish_attempt(c, task['attempt'], success=True, delivered=kind == 'render')


def prompt_pack(project, ident):
    with db() as c:
        c.execute('BEGIN')
        row = row_for(c, project, ident)
        if row['stage'] not in ('board', 'complete'):
            raise ValueError('请先准备人物分镜')
        data = json.loads(row['data'])
        materials = {r['slot']: r['bytes'] for r in c.execute(
            "SELECT slot,bytes FROM remake_media WHERE remake_id=? AND "
            "(slot GLOB 'frame-[0-9]*' OR slot GLOB 'board-[0-9]*' OR slot GLOB 'motion-[0-9]*' OR slot='garment')", (ident,))}
    return package.build(row, data, materials)


def run_one(connect):
    with using(connect), db() as conn:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute("""SELECT j.*, w.project_id FROM remake_jobs j JOIN video_remakes w ON w.id=j.work
                             WHERE j.state='QUEUED' ORDER BY j.updated_at,j.rowid LIMIT 1""").fetchone()
        if not row:
            return False
        task = dict(row)
        task['attempt'] = model_spend.begin_attempt(conn,task['work'],task['kind'])
        conn.execute("UPDATE remake_jobs SET state='PROCESSING',updated_at=? WHERE id=?", (now(),task['id']))
        conn.commit()
        try:
            actor = ws.get_user(conn,task['user_id'])
            if not actor or ws.workspace(actor) != task['project_id']:
                raise ValueError('任务提交者已离开此工作区')
            with platforms.scope(conn,actor['id']), control_settings.pin(), model_spend.scope(connect,task['project_id'],task['attempt']):
                run(task,json.loads(task['payload']))
        except Exception as exc:
            expected = isinstance(exc,(ValueError,ws.RequestError,OSError))
            if not expected:
                logging.exception('Remake job %s failed',task['id'])
            message = str(exc)[:350] if expected and not isinstance(exc,OSError) else '素材或模型处理失败，请重试'
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute("UPDATE remake_jobs SET state='FAILED',error=?,updated_at=? WHERE id=? AND state='PROCESSING'",
                            (message,now(),task['id'])).rowcount:
                model_spend.finish_attempt(conn, task['attempt'], success=False)
                conn.execute("UPDATE usage SET amount=max(0,amount-1) WHERE uid=? AND period=? AND feature='generation'",
                             (task['project_id'],task['period']))
    return True
