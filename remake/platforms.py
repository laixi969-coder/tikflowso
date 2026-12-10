"""Saved model services with separate platform-wide and individual credentials."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import re
import urllib.error
from urllib.parse import urlsplit

import control_settings
import model_spend
import workspace as ws
from . import catalog, network
from .store import dumps, uid

ROLES = {'text': '文本创作', 'vision': '视觉拆解', 'wardrobe': '参考图生成', 'video': '有声视频', 'speech': '语音转写'}
_routes = ContextVar('configured_model_routes', default={})
_account = ContextVar('model_account', default=None)


def key_for(row):
    value = control_settings.read().get('service_keys', {}).get(row['secret'])
    if not value:
        raise ValueError('服务凭证缺失，请重新保存 API Key')
    return value


def credentials(remove=(), add=None, path=None):
    def change(conf):
        keys = conf.setdefault('service_keys', {})
        for ident in remove:
            keys.pop(ident, None)
        if add:
            keys.update(add)
    control_settings.secrets_edit(change, path)


def get_row(conn, owner, ident):
    row = conn.execute('SELECT * FROM model_platforms WHERE owner=? AND id=?', (owner, ident)).fetchone()
    if not row:
        raise ws.RequestError(404, '模型平台不存在')
    return dict(row)


def public(row):
    return {'id': row['id'], 'name': urlsplit(row['base']).netloc, 'base': row['base'], 'kind': row['kind'],
            'preferred': bool(row['preferred']), 'has_key': True, 'routes': json.loads(row['routes']),
            'overrides':json.loads(row['overrides']), 'models': [item['id'] for item in json.loads(row['models'])], 'synced': row['synced'],
            'revision': row['revision'], 'error': row['error']}


def listing(conn, owner):
    rows = conn.execute('SELECT * FROM model_platforms WHERE owner=? ORDER BY preferred DESC, rowid', (owner,))
    return {'items': [public(r) for r in rows], 'roles': ROLES}


def discover(base, key, kind, local):
    if kind == 'share':
        # Non-billable authenticated TikHub account request.
        account = network.request_json(base+'/api/v1/tikhub/user/get_user_info', key, timeout=15, local=local)
        if not isinstance(account, dict) or account.get('code') not in (0, 200, '200') or not (account.get('user_data') or account.get('data')):
            raise ValueError('分享链接服务未确认 API Key，请检查接口权限')
        return base, [], {}
    base, models = catalog.discover(base, key, local=local)
    routes = {role: best[0]['id'] for role in ROLES if (best := catalog.best(models, role))}
    return base, models, routes


def manage(conn, owner, data):
    action, ident = data.get('action', 'save'), data.get('id')
    saved = get_row(conn, owner, ident) if ident else None
    if action not in ('save','sync','test','prefer','delete') or (action != 'save' and not saved):
        raise ValueError('模型平台操作无效')
    if saved and data.get('revision') != saved['revision']:
        raise ws.RequestError(409, '平台已更新，请刷新后重试')
    kind = saved['kind'] if saved else data.get('kind', 'model')
    if kind not in (('model','share') if owner == 0 else ('model',)):
        raise ValueError('请选择有效的模型服务类型')
    local = owner == 0
    old_secret = saved['secret'] if saved else None
    base = saved['base'] if saved else ''
    new_key = ''
    if action == 'save':
        raw = data.get('base', base)
        if not raw and kind == 'share':
            raw = 'https://api.tikhub.io'
        base = catalog.endpoint(raw, local=local)
        new_key = data.get('key', '')
        if not isinstance(new_key, str) or not re.fullmatch(r'[!-~]{0,4096}', new_key):
            raise ValueError('API Key 格式无效')
        if not new_key and (not saved or saved['base'] != base):
            raise ValueError('请为这个地址填写 API Key')
    if action in ('save','sync','test'):
        try:
            key = new_key or key_for(saved)
            base, models, routes = discover(base, key, kind, local)
        except (ValueError,OSError) as exc:
            if saved and action == 'sync':
                conn.execute('UPDATE model_platforms SET error=?,attempted=? WHERE id=? AND revision=?',
                             (str(exc)[:240], ws.now(), ident, saved['revision']))
                conn.commit()
            if isinstance(exc, OSError):
                raise ValueError('服务连接失败，请检查 Base URL、API Key 和服务权限') from None
            raise
        overrides = json.loads(saved['overrides']) if saved and saved['base'] == base else {}
        if action == 'save' and 'overrides' in data:
            proposed = data['overrides']
            valid = {m['id'] for m in models}
            if (not isinstance(proposed,dict) or any(role not in ROLES or not isinstance(name,str)
                    or name not in valid for role,name in proposed.items())):
                raise ValueError('固定模型必须选自此平台本次同步的目录')
            overrides = proposed
        present = {m['id'] for m in models}
        overrides = {role:name for role,name in overrides.items() if name in present}
        routes.update(overrides)
        if action == 'test':
            if 'text' in routes:
                cfg = {**saved,'local':local,'model':routes['text']}
                result = invoke(cfg,'chat/completions',{'model':routes['text'],'messages':[
                    {'role':'user','content':'Reply OK.'}],'max_tokens':64}, role='text',timeout=45)
                if not result.get('choices'):
                    raise ValueError('模型推理接口未返回有效响应')
            return {'ok': True, 'count':len(models), 'inference':'text' in routes, 'kind':kind}
    conn.execute('BEGIN IMMEDIATE')
    # Discovery runs outside the write transaction and can outlast an account erasure.
    if owner and not conn.execute('SELECT 1 FROM users WHERE id=? AND email IS NOT NULL', (owner,)).fetchone():
        raise ws.RequestError(403, '此账户已不可用，请重新登录')
    if saved and get_row(conn, owner, ident)['revision'] != saved['revision']:
        raise ws.RequestError(409, '平台已更新，请刷新后重试')
    if action == 'delete':
        conn.execute('DELETE FROM model_platforms WHERE id=?', (ident,))
        if saved['preferred']:
            conn.execute('UPDATE model_platforms SET preferred=1 WHERE id=(SELECT id FROM model_platforms '
                         'WHERE owner=? AND kind=? ORDER BY rowid LIMIT 1)', (owner,kind))
        conn.commit()
        credentials(remove=[old_secret])
        return {'ok': True}
    if action == 'prefer':
        conn.execute('UPDATE model_platforms SET preferred=(id=?), revision=revision+1 WHERE owner=? AND kind=?',
                     (ident,owner,kind))
        conn.commit()
        return {'ok': True}
    if not saved and conn.execute('SELECT count(*) FROM model_platforms WHERE owner=?', (owner,)).fetchone()[0] >= 30:
        raise ValueError('单个账号最多可添加 30 个服务')
    duplicate = conn.execute('SELECT id FROM model_platforms WHERE owner=? AND base=? AND kind=?', (owner,base,kind)).fetchone()
    if duplicate and duplicate['id'] != ident:
        raise ValueError('这个平台已添加，可以直接更新密钥或同步目录')
    ident = ident or uid()
    secret = uid() if new_key else old_secret
    if new_key:
        credentials(add={secret: new_key})
    try:
        first = not conn.execute('SELECT 1 FROM model_platforms WHERE owner=? AND kind=?', (owner,kind)).fetchone()
        now = ws.now()
        conn.execute("""INSERT INTO model_platforms(id,owner,kind,base,secret,models,routes,preferred,synced,attempted,overrides)
            VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET base=excluded.base,secret=excluded.secret,
            models=excluded.models,routes=excluded.routes,synced=excluded.synced,attempted=excluded.attempted,
            error='',overrides=excluded.overrides,revision=model_platforms.revision+1""",
            (ident,owner,kind,base,secret,dumps(models),dumps(routes),first,now,now,dumps(overrides)))
        conn.commit()
    except Exception:
        conn.rollback()
        if new_key:
            credentials(remove=[secret])
        raise
    if new_key and old_secret:
        credentials(remove=[old_secret])
    return {'id': ident, 'ok': True, 'count': len(models), 'routes': routes}


def for_user(conn, user_id):
    rows = conn.execute('SELECT id,owner,kind,base,secret,routes FROM model_platforms WHERE owner IN (?,0) '
                        'ORDER BY owner DESC,preferred DESC,rowid', (user_id,))
    result = {}
    for row in rows:
        routes = {'share': 'tikhub'} if row['kind'] == 'share' else json.loads(row['routes'])
        for role, name in routes.items():
            if role not in result:
                result[role] = {'id':row['id'], 'owner':row['owner'], 'base':row['base'], 'secret':row['secret'],
                                'model':name, 'local':row['owner'] == 0}
    return result


@contextmanager
def scope(conn, user_id):
    token = _routes.set(for_user(conn, user_id))
    account = _account.set(user_id)
    try:
        yield
    finally:
        _routes.reset(token)
        _account.reset(account)


def route(role):
    return _routes.get().get(role)


def original_video_provider(conn, handle):
    if handle['owner'] not in (0,_account.get()):
        raise ValueError('此分镜使用提交者的个人平台，请由该账户继续生成')
    return get_row(conn,handle['owner'],handle['provider'])


def require(role):
    cfg = route(role)
    if not cfg:
        raise ws.RequestError(409, '请先添加支持「'+ROLES.get(role, '分享链接解析')+'」的模型平台并同步模型')
    return cfg


def invoke(cfg, path, body=None, *, role, timeout=120, form=None, deferred=None):
    url = cfg['base'] + '/' + path.lstrip('/')
    key = key_for(cfg)
    cost = model_spend.managed_reservation(cfg, url, body, role) if body is not None else None
    try:
        if form:
            raw, mime = form
            reply = json.loads(network.fetch(url, key=key, body=raw, content_type=mime,
                                             timeout=timeout, local=cfg['local'], limit=20*1024*1024))
        else:
            reply = network.request_json(url, key, body, timeout, local=cfg['local'])
        if not isinstance(reply, dict):
            raise ValueError('模型返回了无效结果')
        model_spend.settle(cost, reply)
        if cost is not None and deferred is not None:
            deferred.update(model_spend.deferred_terms(cost))
        return reply
    except urllib.error.HTTPError as exc:
        exc.close()
        raise ws.RequestError(502, f'模型平台返回 HTTP {exc.code}，请检查模型权限、额度和输入素材') from exc
    except (OSError, ValueError) as exc:
        raise ws.RequestError(502, '模型平台连接失败或返回内容无效') from exc


def refresh_one(connect):
    from contextlib import closing
    with closing(connect()) as conn:
        row = conn.execute("SELECT * FROM model_platforms WHERE kind='model' AND synced<? AND attempted<? "
                           "ORDER BY attempted LIMIT 1", (ws.now()-86400, ws.now()-3600)).fetchone()
        if row:
            try:
                manage(conn, row['owner'], {'id':row['id'], 'revision':row['revision'], 'action':'sync'})
            except (ValueError,OSError,ws.RequestError):
                return
