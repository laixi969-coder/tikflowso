"""Exercise the catalog and persisted video workflow against an HTTP protocol fixture."""
import base64
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import zipfile

import control_settings
import admin_dashboard
import model_spend
import platform_admin
import privacy
import workspace as ws
from remake import catalog, media, models, platforms, share, store, video_edits, works


class Gateway(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, value):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(200)
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == '/clip.mp4':
            assert self.headers.get('Authorization') is None
            return self.reply(self.server.clip)
        if self.headers.get('Authorization') != 'Bearer fixture-key':
            return self.send_error(401)
        if self.path == '/v1/models':
            if self.server.fail_catalog:
                return self.send_error(503)
            return self.reply({'data':[{'id':'gpt-4o'}],'has_more':True,'last_id':'gpt-4o'})
        if self.path == '/v1/models?after=gpt-4o':
            return self.reply({'data':[{'id':'doubao-seedream-4-5'},{'id':'doubao-seedance-2-0'}]})
        if self.path.startswith('/v1/contents/generations/tasks/'):
            return self.reply({'status':'succeeded','content':{'video_url':self.server.base+'/clip.mp4'},
                               'usage':{'prompt_tokens':20,'completion_tokens':5}})
        self.send_error(404)

    def do_POST(self):
        assert self.headers.get('Authorization') == 'Bearer fixture-key'
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.endswith('/chat/completions'):
            content=body['messages'][-1]['content']
            plan='OK'
            if isinstance(content,list):
                n=len(content)-1
                shot={'title':'展示','purpose':'开场','camera':'中景','action':'动作','scene':'房间','dialogue':'你好',
                      'prompt':'展示动作','seconds':4,'keyframe':1}
                plan=json.dumps({'summary':'外套展示','shots':[shot]*n},ensure_ascii=False)
            return self.reply({'choices':[{'message':{'content':plan}}],'usage':{'prompt_tokens':20,'completion_tokens':5}})
        if self.path.endswith('/images/generations'):
            self.server.images.append(body)
            return self.reply({'data':[{'b64_json':self.server.photo}],'usage':{'input_tokens':20,'output_tokens':5}})
        if self.path.endswith('/contents/generations/tasks'):
            self.server.videos.append(body)
            return self.reply({'id':'clip-'+str(len(self.server.videos))})
        self.send_error(404)


class RemakeTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'test.db'
        def connect():
            conn=sqlite3.connect(self.path)
            conn.row_factory=sqlite3.Row
            conn.execute('PRAGMA foreign_keys=ON')
            return conn
        self.connect=connect
        self.enterContext(patch.object(control_settings,'FILE',self.path.with_suffix('.providers.json')))
        self.enterContext(patch.dict(os.environ,{'TIKFLOWSO_TRUST_LOCAL_MODEL':'1'}))
        self.enterContext(store.using(connect))
        self.conn=self.enterContext(closing(connect()))
        ws.init(self.conn)
        store.init(self.conn)
        self.conn.execute("INSERT INTO users(id,name,email) VALUES(1,'创作者','a@example.test'),(2,'访客','b@example.test')")
        self.conn.commit()
        self.user=ws.get_user(self.conn,1)
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Gateway)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.server.base='http://127.0.0.1:'+str(self.server.server_port)
        self.server.images=[]
        self.server.videos=[]
        self.server.fail_catalog=False
        self.server.photo=base64.b64encode((works.RESOURCES/'example-0.jpg').read_bytes()).decode()
        threading.Thread(target=self.server.serve_forever,daemon=True).start()

    def save(self):
        return platforms.manage(self.conn,0,{'base':self.server.base,'key':'fixture-key'})

    def team_member(self):
        with self.conn:
            self.conn.execute("UPDATE users SET plan='team' WHERE id=2")
            owner = ws.get_user(self.conn, 2)
            invite = ws.invite(self.conn, owner, {'email':self.user['email']})
            ws.join(self.conn, self.user, invite)
        return ws.get_user(self.conn, self.user['id'])

    def erase_account(self):
        with closing(self.connect()) as writer, writer:
            privacy.request(writer, self.user['email'], self.path.parent/'erasures.sqlite3')

    def test_erasure_during_catalog_sync_keeps_personal_keys_erased(self):
        with self.conn:
            platform_admin.init(self.conn, self.path)
        base = 'https://models.example.invalid/v1'
        discovered = (base, [{'id':'fixture','roles':['text'],'created':0}], {'text':'fixture'})
        with patch.object(platforms, 'discover', return_value=discovered):
            platforms.manage(self.conn, 1, {'base':base, 'key':'first-key'})
            platforms.manage(self.conn, 2, {'base':base, 'key':'peer-key'})

        def finish_discovery(url, *_):
            self.erase_account()
            return url, discovered[1], discovered[2]

        with patch.object(platforms, 'discover', side_effect=finish_discovery), self.assertRaises(ws.RequestError), self.conn:
            platforms.manage(self.conn, 1, {'base':'https://another.example.invalid', 'key':'new-key'})
        self.assertEqual(platforms.listing(self.conn, 1)['items'], [])
        self.assertEqual(list(control_settings.read()['service_keys'].values()), ['peer-key'])
        self.assertEqual(platforms.for_user(self.conn, 2)['text']['base'], base)

    def test_member_leaving_during_analysis_prevents_publication(self):
        member = self.team_member()
        with self.conn:
            self.conn.execute("INSERT INTO usage VALUES(2,'2026-12','generation',3)")
        with patch.object(ws, 'quota_period', side_effect=['2026-11', '2026-12']), self.conn:
            ident = works.create(self.conn, member, {'sample':True})['id']

        def leave_during_analysis(*_):
            with closing(self.connect()) as writer, writer:
                writer.execute("UPDATE users SET owner=NULL WHERE id=?", (member['id'],))
            return 'Finished', 'fixture', {'frame-0':b'new frame'}

        with patch.object(works, 'analyze', side_effect=leave_during_analysis):
            self.assertTrue(works.run_one(self.connect))
        work = works.detail(2, ident)
        self.assertEqual((work['stage'], work['revision'], work['task']['state']), ('source', 0, 'FAILED'))
        self.assertIsNone(self.conn.execute('SELECT 1 FROM remake_media WHERE remake_id=?', (ident,)).fetchone())
        usage = dict(self.conn.execute("SELECT period,amount FROM usage WHERE uid=2 AND feature='generation'"))
        self.assertEqual(usage, {'2026-11':0, '2026-12':3})
        with self.assertRaises(ws.RequestError), self.conn:
            works.enqueue(self.conn, member, ident, 'analyze', {'revision':0})

    def test_actor_photo_is_saved_only_with_current_membership(self):
        member = self.team_member()

        def normalize_photo(*_):
            with closing(self.connect()) as writer, writer:
                writer.execute("UPDATE users SET owner=NULL WHERE id=?", (member['id'],))
            return b'normalized photo'

        data = {'name':'Fixture', 'photo':'data:image/jpeg;base64,'+self.server.photo}
        with patch.object(works.media, 'photo', side_effect=normalize_photo), self.assertRaises(ws.RequestError):
            works.create_actor(member['id'], 2, data)
        self.assertEqual(works.list_works(2)['actors'], [])

    def test_erasure_releases_team_quota_and_allows_the_owner_to_resume(self):
        with self.conn:
            platform_admin.init(self.conn, self.path)
        member = self.team_member()
        owner = ws.get_user(self.conn, 2)
        upload = (works.RESOURCES/'sample.mp4').read_bytes()
        with patch.object(works, 'readiness', return_value={'vision':'fixture'}):
            def create(actor):
                with self.conn:
                    return works.create(self.conn, actor, {'mode':'live'}, upload=upload)['id']
            processing, queued, other = create(member), create(member), create(owner)

            def erase_during_analysis(*_):
                self.erase_account()
                return 'Finished', 'fixture', {'frame-0':b'frame'}

            with patch.object(works, 'analyze', side_effect=erase_during_analysis):
                self.assertTrue(works.run_one(self.connect))
            self.assertEqual(dict(self.conn.execute("SELECT uid,amount FROM usage WHERE feature='generation'")), {2:1})
            self.assertEqual(works.detail(2, other)['task']['state'], 'QUEUED')
            for ident in (processing, queued):
                work = works.detail(2, ident)
                self.assertEqual((work['stage'], work['task']), ('source', None))
            self.assertEqual(self.conn.execute('SELECT state FROM cost_attempts WHERE output=?', (processing,)).fetchone()[0], 'failed')
            with self.conn:
                works.enqueue(self.conn, owner, processing, 'analyze', {'revision':0})
        with patch.object(works, 'analyze', return_value=('Team work', 'fixture', {})):
            self.assertTrue(works.run_one(self.connect))
            self.assertTrue(works.run_one(self.connect))
            self.assertFalse(works.run_one(self.connect))
        self.assertEqual([works.detail(2, ident)['stage'] for ident in (processing, other)], ['analyzed', 'analyzed'])

    def test_sync_authentication_failure_and_scope(self):
        added=self.save()
        self.assertEqual(added['count'],3)
        self.assertEqual(set(added['routes']),{'vision','text','video','wardrobe'})
        item=platforms.listing(self.conn,0)['items'][0]
        self.assertEqual(item['base'],self.server.base+'/v1')
        self.assertNotIn('fixture-key',json.dumps(item))
        action={'id':item['id'],'revision':item['revision']}
        with model_spend.scope(self.connect,1):
            self.assertTrue(platforms.manage(self.conn,0,{**action,'action':'test'})['inference'])
        self.server.fail_catalog=True
        with self.assertRaises(ValueError):
            platforms.manage(self.conn,0,{**action,'action':'sync'})
        self.assertEqual(platforms.listing(self.conn,0)['items'][0]['models'],item['models'])
        with self.assertRaises(ws.RequestError):
            platforms.manage(self.conn,1,{**action,'action':'delete'})
        with self.assertRaises(ValueError):
            platforms.manage(self.conn,1,{'base':self.server.base,'key':'personal'})
        with patch.object(catalog,'discover',return_value=('https://example.test/v1',[{'id':'private','roles':['text'],'created':0}])):
            platforms.manage(self.conn,1,{'base':'https://example.test/v1','key':'personal'})
        self.assertEqual(platforms.for_user(self.conn,1)['text']['model'],'private')
        self.assertEqual(platforms.for_user(self.conn,2)['text']['model'],'gpt-4o')
        self.assertEqual(platforms.listing(self.conn,2)['items'],[])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'requires FFmpeg')
    def test_six_shots_round_on_one_timeline(self):
        clip = Path('qa/samples/vision/two-shots.mp4').read_bytes()
        raw = media.assemble(self.path.parent, [clip]*6, [2.52]*5+[2.4], False)
        self.assertTrue(raw)
        out = self.path.parent/'final.mp4'
        n = media.run('ffprobe', ['-v','error','-select_streams','v:0','-show_entries','stream=nb_frames',
                                  '-of','csv=p=0',out]).stdout
        self.assertEqual(int(n), 360)
        self.assertEqual(media.movie(out), (15.0, False))

    def test_spoken_language_and_caption_quality(self):
        shot = dict(prompt='Look at this', action='raise hand', camera='wide', scene='indoors',
                    seconds=3, dialogue='The 50 mL bottle is $49.')
        actor = dict(voice_uri='', voice=None, portrait_uri='')
        content = models.video_content(shot, b'test', actor, 'native')
        self.assertIn('美式英语', content[0]['text'])
        self.assertNotIn('普通话', content[0]['text'])
        self.assertIn('普通话', models.video_content(
            {**shot,'dialogue':'看瓶身'}, b'test', actor, 'native', language='zh-CN')[0]['text'])
        def caption(text, duration=3, line=shot['dialogue']):
            return video_edits.captions([dict(text=text, start=0, end=duration)],3,[{**shot,'dialogue':line}])
        self.assertIn('50 ml', caption('50 ml for USD 49.00'))
        for wrong in ('30 mL for $49', '50 mL for £49', '50 mL for $39'):
            with self.assertRaisesRegex(ValueError, '不符'):
                caption(wrong)
        with self.assertRaisesRegex(ValueError, '超出'):
            caption('Cannot fit all these words', .25)
        with self.assertRaisesRegex(ValueError, '否定词'):
            caption('It is waterproof', line='It is not waterproof')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'requires FFmpeg')
    def test_edit_fourth_of_six_shots_reuses_five_saved_files(self):
        self.save()
        self.enterContext(platforms.scope(self.conn,1))
        ref = Path('qa/samples/vision/two-shots.mp4')
        self.server.clip = ref.read_bytes()
        source = self.path.parent/'six.mp4'
        media.ff('-stream_loop','2','-i',ref,'-c','copy','-an',source)
        ident = works.create(self.conn,self.user,{'mode':'live','transcript':'口播'},upload=source.read_bytes())['id']
        self.conn.commit()
        def next_stage(stage, kind=None, **args):
            if kind:
                with self.conn:
                    works.enqueue(self.conn,self.user,ident,kind,dict(revision=works.detail(1,ident)['revision'], **args))
            self.assertTrue(works.run_one(self.connect))
            value = works.detail(1,ident)
            self.assertEqual(value['stage'],stage,value['task'])
            return value
        def segments():
            return dict(self.conn.execute('SELECT shot, clip FROM remake_segments WHERE remake_id=?',(ident,)))
        self.assertEqual(len(next_stage('analyzed')['shots']),6)
        actor = works.create_actor(1,1,{'name':'人物','photo':'data:image/jpeg;base64,'+self.server.photo})
        next_stage('board','board',actor_id=actor)
        work = next_stage('complete','render',sound='silent')
        before = segments()
        self.assertEqual((len(before),len(self.server.images),len(self.server.videos)),(6,6,6))
        ident = works.variant(1,1,ident,dict(revision=work['revision'], request_id='d'*32))
        next_stage('board','board',redo=3)
        keep = [0,1,2,4,5]
        self.assertEqual(segments(),{i:before[i] for i in keep})
        # A different response lets the test distinguish a re-render from reuse.
        self.server.clip = source.read_bytes()
        result = next_stage('complete','render',sound='silent')
        self.assertEqual(result['reused_shots'], keep)
        self.assertEqual((len(self.server.images),len(self.server.videos)),(7,7))
        after = segments()
        self.assertEqual([i for i in range(6) if before[i]!=after[i]],[3])

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'requires FFmpeg')
    def test_generated_shots_resume_and_export(self):
        self.save()
        self.enterContext(patch.object(model_spend,'trusted_local',return_value=False))
        self.enterContext(platforms.scope(self.conn,1))
        ref=Path('qa/samples/vision/two-shots.mp4')
        source=ref.read_bytes()
        rendered=self.path.parent/'audio.mp4'
        media.ff('-i',ref,'-f','lavfi','-i','anullsrc=r=48000:cl=stereo','-t','4','-c:v','copy','-c:a','aac',rendered)
        self.server.clip=rendered.read_bytes()
        ident=works.create(self.conn,self.user,{'mode':'live','transcript':'口播'},upload=source)['id']
        self.conn.commit()
        def finish(stage):
            self.assertTrue(works.run_one(self.connect))
            work=works.detail(1,ident)
            self.assertEqual(work['stage'],stage,work['task'])
            return work
        work=finish('analyzed')
        self.assertEqual(len(work['shots']),2)
        with self.assertRaises(ws.RequestError):
            works.detail(2,ident)
        actor=works.create_actor(1,1,{'name':'人物','photo':'data:image/jpeg;base64,'+self.server.photo})
        works.enqueue(self.conn,self.user,ident,'board',{'revision':work['revision'],'actor_id':actor,
            'garment':'data:image/jpeg;base64,'+self.server.photo})
        self.conn.commit()
        work=finish('board')
        self.assertTrue(all(len(req['image'])==3 for req in self.server.images))
        args={'revision':work['revision'],'sound':'native','motion':True}
        # Timeout after submission must retain the remote ID for the next attempt.
        works.enqueue(self.conn,self.user,ident,'render',args)
        self.conn.commit()
        with patch.object(works.models,'video_result',side_effect=ValueError('超时')):
            works.run_one(self.connect)
        failed=works.detail(1,ident)['task']
        self.assertEqual(failed['state'],'FAILED')
        self.assertTrue(failed['period'])
        self.assertEqual((failed['result']['saved_clips'],failed['result']['pending_handles']),(0,1))
        works.enqueue(self.conn,self.user,ident,'render',args)
        self.conn.commit()
        work=finish('complete')
        self.assertEqual(len(self.server.videos),2)
        month = self.conn.execute("SELECT completed_month FROM cost_outputs WHERE id=?", (ident,)).fetchone()[0]
        costs = admin_dashboard.output_costs(self.conn,month)
        totals = next(r for r in costs['units'] if r['model'] is None)
        self.assertEqual((totals['outputs'],totals['settled'],totals['pending']), (1,1,0))
        self.assertEqual(totals['average'],totals['metered'])
        video = 'doubao-seedance-2-0'
        self.assertEqual(next(r for r in costs['units'] if r['model']==video)['metered'],2_400_400)
        self.assertEqual([(r['state'],r['retry'],r['metered']) for r in costs['attempts'] if r['model']==video],
                         [('failed',0,1_200_200),('succeeded',1,1_200_200)])
        self.assertTrue(all(v['duration']==4 and v['generate_audio'] and v['content'][-1]['role']=='reference_video' for v in self.server.videos))
        output=self.path.parent/'output.mp4'
        output.write_bytes(works.blob(ident,'final'))
        length,audio=media.movie(output)
        self.assertAlmostEqual(length,4,delta=.2)
        self.assertTrue(audio)
        with zipfile.ZipFile(io.BytesIO(works.prompt_pack(1,ident))) as zipped:
            self.assertIn('motion-package.json',zipped.namelist())
            self.assertIn('shot-02/board.jpg',zipped.namelist())
        self.assertEqual(share.playable({'video':{'play_addr':{'url_list':['https://example.org/ref.mp4']}}}),
                         'https://example.org/ref.mp4')

        original = ident
        ident = works.variant(1,1,original,dict(revision=work['revision'], request_id='c'*32))
        work = works.detail(1,ident)
        shots = work['shots']
        shots[1]['dialogue'] = '这句话太长了' * 6
        works.update_board(1,ident,dict(revision=work['revision'],shots=shots))
        def submit(kind, **args):
            with self.conn:
                works.enqueue(self.conn,self.user,ident,kind,dict(revision=works.detail(1,ident)['revision'], **args))
        with self.assertRaisesRegex(ValueError, '第 2 镜口播.*超出'):
            submit('render',sound='native',motion=True)
        self.assertEqual(len(self.server.videos), 2)
        shots[1].update(dialogue='只改第二镜', prompt='新商品特写')
        works.update_board(1,ident,dict(revision=works.detail(1,ident)['revision'],shots=shots))
        submit('board',redo=1)
        finish('board')
        submit('render',sound='native',motion=True)
        work = finish('complete')
        self.assertEqual(work['reused_shots'], [0])
        self.assertEqual((len(self.server.images), len(self.server.videos)), (3, 3))
        self.assertIn('只改第二镜',self.server.videos[-1]['content'][0]['text'])
        self.assertEqual(works.blob(original,'final'),output.read_bytes())
        charge = self.conn.execute("""SELECT sum(charged) FROM model_calls c JOIN cost_attempts a ON a.id=c.attempt_id
                                     WHERE a.output=? AND model=?""",(ident,video)).fetchone()[0]
        self.assertEqual(charge, 1_200_200)
