"""HTTP endpoints for the remake workspace and its scoped media."""
import re
from pathlib import Path

import workspace as ws
from . import works, video_edits


def media(handler, raw, mime, filename=None):
    headers = {'Accept-Ranges':'bytes'}
    if filename:
        headers['Content-Disposition'] = f'attachment; filename="{filename}"'
    interval = handler.headers.get('Range')
    if interval:
        match = re.fullmatch(r'bytes=(\d*)-(\d*)', interval)
        n = len(raw)
        if not match or not any(match.groups()):
            return handler.reply(416,b'',mime,{'Content-Range':f'bytes */{n}'})
        left,right = match.groups()
        start = int(left) if left else max(0,n-int(right))
        end = min(n-1,int(right)) if left and right else n-1
        if start > end:
            return handler.reply(416,b'',mime,{'Content-Range':f'bytes */{n}'})
        headers['Content-Range'] = f'bytes {start}-{end}/{n}'
        return handler.reply(206,raw[start:end+1],mime,headers)
    return handler.reply(200,raw,mime,headers)


def handle(handler, conn, user, path, params, data):
    project = ws.workspace(user)
    post = handler.command == 'POST'
    if path == '/api/remakes':
        if post:
            result = works.create(conn,user,data)
        else:
            result = {**works.list_works(project), 'guest':not user['email']}
    elif path == '/api/remakes/upload' and post:
        size = int(handler.headers.get('X-Transcript-Bytes','0'))
        if not 0 <= size <= 48000:
            raise ValueError('原声文字过长')
        with Path(data).open('rb') as source:
            transcript = source.read(size).decode('utf-8')
            result = works.create(conn,user,{**params,'transcript':transcript},upload=source.read())
    elif path == '/api/remakes/actors' and post:
        ws.signed_in(user)
        result = {'id':works.create_actor(user['id'],project,data)}
    elif m := re.fullmatch(r'/api/remakes/actors/(example|[a-f0-9]{32})(/delete)?',path):
        if post and m[2]:
            ws.signed_in(user)
            works.delete_actor(project,m[1])
            result = {'ok':True}
        elif not post and not m[2]:
            actor = works.actor_for(conn,project,m[1],demo=True)
            return media(handler,actor['photo'],'image/jpeg')
        else:
            raise LookupError('未知人物操作')
    elif m := re.fullmatch(r'/api/remakes/([a-f0-9]{32})(?:/(.+))?',path):
        ident, action = m.groups()
        if not post:
            work = works.detail(project,ident)
            if not action:
                result = work
            elif action == 'pack':
                return media(handler,works.prompt_pack(project,ident),'application/zip','storyboard.zip')
            elif action.startswith('media/') and works.PUBLIC_SLOTS.fullmatch(slot := action[6:]):
                movie = slot in ('original','final') or slot.startswith('motion-')
                return media(handler,works.blob(ident,slot),'video/mp4' if movie else 'image/jpeg',
                             'tikflowso-remake.mp4' if slot=='final' and params.get('download') else None)
            else:
                raise LookupError('素材不存在')
        elif action == 'delivery':
            ws.signed_in(user)
            return media(handler,video_edits.deliver(project,ident,data),'application/zip','tikflowso-video.zip')
        elif action in works.STAGES:
            result = works.enqueue(conn,user,ident,action,data)
        elif action == 'save':
            works.update_board(project,ident,data)
            result = works.detail(project,ident)
        elif action == 'variant':
            result = {'id':works.variant(user['id'],project,ident,data)}
        elif action == 'delete':
            works.delete(project,ident,data.get('revision'))
            result = {'ok':True}
        else:
            raise LookupError('未知作品操作')
    else:
        raise LookupError('复刻接口不存在')
    conn.commit()
    return handler.reply(200,result)
