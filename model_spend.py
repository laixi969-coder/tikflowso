"""Reserve an auditable worst-case USD amount for each paid inference before dispatch."""
from contextlib import contextmanager, closing
from contextvars import ContextVar
from datetime import datetime,timezone
from decimal import Decimal,InvalidOperation,ROUND_CEILING
import json
import os
from pathlib import Path
from urllib.parse import urlsplit


_current=ContextVar("model_billing",default=None)
DEFAULT_BUDGET = {"platform_month_usd": 100, "workspace_month_usd": 25}


def init(db):
    db.executescript("""
      CREATE TABLE IF NOT EXISTS model_calls(id INTEGER PRIMARY KEY,owner INTEGER NOT NULL,
        month TEXT NOT NULL,model TEXT NOT NULL,endpoint TEXT NOT NULL,charged INTEGER NOT NULL,
        reserved INTEGER NOT NULL,input_tokens INTEGER,output_tokens INTEGER,state TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS model_month_owner ON model_calls(month,owner);
      CREATE TABLE IF NOT EXISTS cost_outputs(
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, completed_month TEXT);
      CREATE INDEX IF NOT EXISTS cost_outputs_completed ON cost_outputs(completed_month);
      CREATE TABLE IF NOT EXISTS cost_attempts(
        id INTEGER PRIMARY KEY, output TEXT NOT NULL REFERENCES cost_outputs(id), stage TEXT NOT NULL,
        retry INTEGER NOT NULL, state TEXT NOT NULL, finished_month TEXT);
      CREATE INDEX IF NOT EXISTS cost_attempt_stage ON cost_attempts(output,stage,id);
      CREATE INDEX IF NOT EXISTS cost_attempt_finished ON cost_attempts(finished_month);
      CREATE TABLE IF NOT EXISTS research_permissions(owner INTEGER,source TEXT,destination TEXT,
        history INTEGER NOT NULL,comments INTEGER NOT NULL,PRIMARY KEY(owner,source,destination));
    """)
    if "attempt_id" not in {row[1] for row in db.execute("PRAGMA table_info(model_calls)")}:
        db.execute("ALTER TABLE model_calls ADD COLUMN attempt_id INTEGER REFERENCES cost_attempts(id)")
    db.execute("CREATE INDEX IF NOT EXISTS model_call_attempt ON model_calls(attempt_id) WHERE attempt_id IS NOT NULL")
    if "owner" not in {row[1] for row in db.execute("PRAGMA table_info(cost_outputs)")}:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        db.execute("ALTER TABLE cost_outputs ADD COLUMN owner INTEGER")
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='video_remakes'").fetchone():
            db.execute("""UPDATE cost_outputs SET owner=(SELECT project_id FROM video_remakes WHERE id=cost_outputs.id)
                          WHERE kind='film'""")
        db.execute("""UPDATE cost_outputs SET owner=(
            SELECT MIN(c.owner) FROM cost_attempts a JOIN model_calls c ON c.attempt_id=a.id
            WHERE a.output=cost_outputs.id HAVING COUNT(DISTINCT c.owner)=1) WHERE owner IS NULL""")


def begin_attempt(db, output, stage):
    """Called inside the transaction that admits the request or claims the queued job."""
    from workspace import RequestError
    delivery = db.execute("SELECT completed_month FROM cost_outputs WHERE id=?", (output,)).fetchone()
    if delivery is None:  # Demo or a film created before attribution was available.
        return None
    if delivery[0]:
        raise RequestError(409, "这次任务已经完成，请查看原结果")
    last = db.execute("SELECT state FROM cost_attempts WHERE output=? AND stage=? ORDER BY id DESC LIMIT 1",
                      (output, stage)).fetchone()
    if last and last[0] == "running":
        raise RequestError(409, "这次任务正在执行")
    if stage == "answer" and last and last[0] == "succeeded":
        raise RequestError(409, "这次任务已经完成，请查看原结果")
    return db.execute("""INSERT INTO cost_attempts(output,stage,retry,state)
        VALUES(?,?,?,'running')""", (output, stage, bool(last and last[0] == "failed"))).lastrowid


def finish_attempt(db, attempt, *, success, delivered=False):
    if attempt is None:
        return
    row = db.execute("""UPDATE cost_attempts SET state=?,finished_month=strftime('%Y-%m','now')
        WHERE id=? AND state='running' RETURNING output,finished_month""",
        ("succeeded" if success else "failed", attempt)).fetchone()
    if row and success and delivered:
        db.execute("UPDATE cost_outputs SET completed_month=? WHERE id=?", (row[1], row[0]))


@contextmanager
def scope(connect,owner,attempt=None):
    state={"connect":connect,"owner":owner,"sent":0,"attempt":attempt}
    token=_current.set(state)
    try: yield state
    finally: _current.reset(token)


def trusted_local(url):
    return (os.getenv("TIKFLOWSO_TRUST_LOCAL_MODEL")=="1"
            and urlsplit(url).hostname in ("localhost","127.0.0.1","::1"))


def policy(db,owner,source,dest):
    if trusted_local(dest.split(" ",1)[0]): return {"history":True,"comments":True}
    if owner is None: return None
    row=db.execute("SELECT history,comments FROM research_permissions WHERE owner=? AND source=? AND destination=?",
                   (owner,source,dest)).fetchone()
    return {"history":bool(row[0]),"comments":bool(row[1])} if row else None


def usd(value):
    number=Decimal(str(value))
    if not number.is_finite() or number<0 or number>1000000: raise ValueError
    return number


def micro(value):
    return int((value*1000000).to_integral_value(rounding=ROUND_CEILING))


def pricing_config():
    return json.loads(Path(os.environ["TIKFLOWSO_MODEL_PRICING"]).read_text())


def platform_budget():
    """Return the current platform ceiling in micro-USD, or None for an unreadable rate card."""
    try:
        config = pricing_config() if os.getenv("TIKFLOWSO_MODEL_PRICING") else DEFAULT_BUDGET
        return micro(usd(config["platform_month_usd"]))
    except (OSError, KeyError, AttributeError, TypeError, ValueError, InvalidOperation):
        return None


def workspace_budgets():
    """Read the deployment's workspace ceilings once per report, including explicit zero limits."""
    def amount(value):
        try:
            return micro(usd(value))
        except (TypeError, ValueError, InvalidOperation):
            return None
    try:
        config = pricing_config() if os.getenv("TIKFLOWSO_MODEL_PRICING") else DEFAULT_BUDGET
        return amount(config["workspace_month_usd"]), {
            key:amount(value) for key,value in config.get("workspace_limits",{}).items()}
    except (OSError, KeyError, AttributeError, TypeError, ValueError):
        return None, {}


def managed_reservation(cfg, url, body, role, *, preview=False):
    """Private keys are billed to their owner. Shared keys keep the deployment's budget."""
    if cfg['owner']:
        if preview: return None
        state = _current.get()
        if state:
            state['sent'] += 1
        return None
    # An installed operator rate card always takes precedence. Until one is installed,
    # these are reservations for admission control, not vendor billing statements.
    fixed = {'wardrobe': '0.20', 'video': str(Decimal('0.30') * int(body.get('duration', 1))),
             'speech': '0.10'}.get(role, '0')
    tariff = {'context_tokens': 32768, 'max_output_tokens': 8192, 'input_usd_per_million': 5,
              'output_usd_per_million': 20, 'fixed_usd': fixed}
    return reserve(url, body, defaults=tariff, chat=role in ('text','vision'), preview=preview)


def reserve(url,body,*,defaults=None,chat=True,preview=False):
    from workspace import RequestError
    if trusted_local(url): return 0 if preview else None
    state=_current.get()
    if not state: raise RequestError(503,"付费模型调用缺少预算账户")
    try:
        if defaults is not None and not os.environ.get("TIKFLOWSO_MODEL_PRICING"):
            config=DEFAULT_BUDGET
            tariff=defaults
        else:
            config=pricing_config()
            tariff=next((r for r in config["models"] if (r["endpoint"],r["model"])==(url,body["model"])),defaults)
            if tariff is None: raise ValueError
        input_limit=int(tariff["context_tokens"])
        output_limit=int(tariff["max_output_tokens"])
        if not 0<output_limit<=input_limit<=10000000: raise ValueError
        input_rate=usd(tariff["input_usd_per_million"])
        output_rate=usd(tariff["output_usd_per_million"])
        if not input_rate or not output_rate: raise ValueError
        # Reserve the contractual maximum, including image/context and chargeable reasoning tokens.
        fixed=usd(tariff.get("fixed_usd",0))
        maximum=micro(fixed)+int((input_limit*input_rate+output_limit*output_rate).to_integral_value(rounding=ROUND_CEILING))
        limits=[micro(usd(config["platform_month_usd"])),micro(usd(config.get("workspace_limits",{}).get(str(state["owner"]),config["workspace_month_usd"])))]
    except (OSError,StopIteration,KeyError,TypeError,ValueError,InvalidOperation) as exc:
        raise RequestError(503,"管理员需为该端点和模型配置有效价格及预算") from exc
    if preview: return maximum
    if chat: body["max_tokens"]=min(int(body.get("max_tokens",output_limit)),output_limit)
    month=datetime.now(timezone.utc).strftime("%Y-%m")
    with closing(state["connect"]()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        total,tenant=db.execute("""SELECT COALESCE(SUM(charged),0),
             COALESCE(SUM(CASE WHEN owner=? THEN charged ELSE 0 END),0) FROM model_calls WHERE month=?""",
             (state["owner"],month)).fetchone()
        if total+maximum>limits[0] or tenant+maximum>limits[1]:
            raise RequestError(429,"本月模型费用预算不足")
        ident=db.execute("""INSERT INTO model_calls(owner,month,model,endpoint,charged,reserved,state,attempt_id)
              VALUES(?,?,?,?,?,?,'reserved',?) RETURNING id""",
              (state["owner"],month,body["model"],url,maximum,maximum,state["attempt"])).fetchone()[0]
    state["sent"]+=1
    return (state["connect"],ident,input_rate,output_rate,micro(fixed),input_limit,output_limit)


def settle(ticket,response):
    if ticket is None: return
    connect,ident,input_rate,output_rate,fixed,input_limit,output_limit=ticket
    usage=response.get("usage",{}) if isinstance(response,dict) else {}
    if not isinstance(usage,dict): return
    a=usage.get("prompt_tokens",usage.get("input_tokens"))
    b=usage.get("completion_tokens",usage.get("output_tokens"))
    if a is None and type(b) is int and type(usage.get("total_tokens")) is int:
        a=usage["total_tokens"]-b
    if type(a) is not int or type(b) is not int or not 0<=a<=input_limit or not 0<=b<=output_limit: return
    charge=fixed+int((a*input_rate+b*output_rate).to_integral_value(rounding=ROUND_CEILING))
    with closing(connect()) as db, db:
        db.execute("""UPDATE model_calls SET state='metered',input_tokens=?,output_tokens=?,charged=?
                   WHERE id=? AND state='reserved'""",(a,b,charge,ident))


def deferred_terms(ticket):
    """Store the original reservation terms with the server-owned remote video handle."""
    _, ident, input_rate, output_rate, fixed, input_limit, output_limit = ticket
    return dict(id=ident, input_rate=str(input_rate), output_rate=str(output_rate),
                fixed=fixed, input_limit=input_limit, output_limit=output_limit)


def settle_deferred(terms, response):
    if terms:
        ticket = (_current.get()["connect"], terms["id"], Decimal(terms["input_rate"]),
                  Decimal(terms["output_rate"]), terms["fixed"], terms["input_limit"], terms["output_limit"])
        settle(ticket, response)

