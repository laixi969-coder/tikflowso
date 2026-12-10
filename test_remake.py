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
import workspace as ws
from remake import catalog, media, platforms, share, store, works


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
        self.assertEqual(works.detail(1,ident)['task']['state'],'FAILED')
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
