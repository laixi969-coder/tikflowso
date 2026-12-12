"""Database scope shared by HTTP handlers and the persisted remake worker."""
from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import uuid

connection_factory = ContextVar('remake_connection')


@contextmanager
def using(connect):
    token = connection_factory.set(connect)
    try:
        yield
    finally:
        connection_factory.reset(token)


@contextmanager
def db():
    with closing(connection_factory.get()()) as conn, conn:
        yield conn


def uid():
    return uuid.uuid4().hex


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def init(conn):
    from . import content_store
    content_store.init(conn)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS model_platforms(
            id TEXT PRIMARY KEY, owner INTEGER NOT NULL, kind TEXT NOT NULL, base TEXT NOT NULL,
            secret TEXT NOT NULL, models TEXT NOT NULL, routes TEXT NOT NULL, preferred INTEGER NOT NULL,
            synced INTEGER NOT NULL, attempted INTEGER NOT NULL, error TEXT NOT NULL DEFAULT '',
            revision INTEGER NOT NULL DEFAULT 1, UNIQUE(owner,kind,base));
        CREATE INDEX IF NOT EXISTS platform_owner ON model_platforms(owner,preferred);
        CREATE TABLE IF NOT EXISTS video_remakes(
            id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES users(id), title TEXT NOT NULL,
            mode TEXT NOT NULL, stage TEXT NOT NULL, revision INTEGER NOT NULL, data TEXT NOT NULL,
            task_id TEXT, updated_at INTEGER NOT NULL);
        CREATE INDEX IF NOT EXISTS remake_workspace ON video_remakes(project_id,updated_at);
        CREATE TABLE IF NOT EXISTS remake_media(
            remake_id TEXT REFERENCES video_remakes(id) ON DELETE CASCADE, slot TEXT, bytes BLOB NOT NULL,
            PRIMARY KEY(remake_id,slot));
        CREATE TABLE IF NOT EXISTS remake_segments(
            remake_id TEXT REFERENCES video_remakes(id) ON DELETE CASCADE, shot INTEGER,
            signature TEXT NOT NULL, handle TEXT, clip BLOB, PRIMARY KEY(remake_id,shot));
        CREATE TABLE IF NOT EXISTS remake_actors(
            id TEXT PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES users(id), name TEXT NOT NULL,
            photo BLOB NOT NULL, voice BLOB, portrait_uri TEXT NOT NULL, voice_uri TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS remake_jobs(
            id TEXT PRIMARY KEY, work TEXT NOT NULL REFERENCES video_remakes(id) ON DELETE CASCADE,
            user_id INTEGER NOT NULL REFERENCES users(id), kind TEXT NOT NULL, state TEXT NOT NULL,
            payload TEXT NOT NULL, result TEXT NOT NULL DEFAULT '{}', error TEXT,
            model TEXT, updated_at INTEGER NOT NULL, period TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS remake_job_state ON remake_jobs(state,updated_at);
    """)
    if 'overrides' not in {row[1] for row in conn.execute('PRAGMA table_info(model_platforms)')}:
        conn.execute("ALTER TABLE model_platforms ADD COLUMN overrides TEXT NOT NULL DEFAULT '{}'")
    # One worker pool owns the DB for its lifetime. Recover accepted requests after restart.
    conn.execute("UPDATE remake_jobs SET state='QUEUED' WHERE state='PROCESSING'")
