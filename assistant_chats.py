"""Personal research conversations, scoped to the account and its current workspace."""
import json
import secrets
import analytics
import research_decisions
import studio
import source_policy
import privacy
import workspace as ws
from workspace import check_actor
from remake.quality import script_timeline


def init(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS assistant_chats(
            id INTEGER PRIMARY KEY, uid INTEGER NOT NULL REFERENCES users(id), owner INTEGER NOT NULL,
            title TEXT NOT NULL, updated INTEGER NOT NULL, creation_key TEXT);
        CREATE INDEX IF NOT EXISTS assistant_chats_actor ON assistant_chats(uid,owner,updated);
        CREATE TABLE IF NOT EXISTS assistant_turns(
            id INTEGER PRIMARY KEY, chat INTEGER NOT NULL REFERENCES assistant_chats(id),
            scope TEXT NOT NULL, question TEXT NOT NULL, response TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS assistant_turns_chat ON assistant_turns(chat,id);
        CREATE TABLE IF NOT EXISTS assistant_drafts(
            turn INTEGER NOT NULL REFERENCES assistant_turns(id) ON DELETE CASCADE,
            revision INTEGER NOT NULL, draft TEXT NOT NULL, created INTEGER NOT NULL,
            shootable INTEGER CHECK(shootable IN (0,1)), PRIMARY KEY(turn,revision)
        ) WITHOUT ROWID;
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if "creation_key" not in {r[1] for r in db.execute("PRAGMA table_info(assistant_chats)")}:
            db.execute("ALTER TABLE assistant_chats ADD COLUMN creation_key TEXT")
            privacy.redact_stored_chat_keys(db)


def history(db,user,chat=None):
    actor = (user["id"],ws.workspace(user))
    with ws.read_snapshot(db):
        check_actor(db, user)
        if chat is None:
            return {"items":[privacy.scrub(dict(r)) for r in db.execute(
                f"""SELECT id,title FROM assistant_chats c WHERE uid=? AND owner=? AND NOT EXISTS
                (SELECT 1 FROM assistant_turns t WHERE t.chat=c.id AND json_extract(t.scope,'$.source') NOT IN ({source_policy.VISIBLE}))
                ORDER BY updated DESC,id DESC""",(*actor,actor[1]))]}
        row = owned_chat(db,user,chat)
        turns = []
        for r in db.execute("""SELECT t.*,d.draft,d.revision,d.shootable FROM assistant_turns t
                LEFT JOIN assistant_drafts d ON d.turn=t.id AND d.revision=(
                    SELECT max(revision) FROM assistant_drafts WHERE turn=t.id)
                WHERE t.chat=? ORDER BY t.id""",(row["id"],)):
            answer = json.loads(r["response"])
            if r["revision"]:
                answer.update(draft=r["draft"], revision=r["revision"], shootable=r["shootable"])
            turns.append({"scope":json.loads(r["scope"]),"question":r["question"],**answer})
        return {"id":row["id"],"title":privacy.scrub(row["title"]),"turns":privacy.scrub(turns)}


def owned_chat(db,user,chat):
    row = db.execute("SELECT id,title,creation_key FROM assistant_chats WHERE uid=? AND owner=? AND id=?",
                     (user["id"],ws.workspace(user),int(chat))).fetchone()
    if row is None:
        raise LookupError("未找到对话")
    denied=db.execute(f"""SELECT 1 FROM assistant_turns WHERE chat=? AND json_extract(scope,'$.source')
                          NOT IN ({source_policy.VISIBLE}) LIMIT 1""",(row["id"],ws.workspace(user))).fetchone()
    if denied: raise LookupError("未找到对话")
    return row


def remove(db, user, chat):
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    check_actor(db, user)
    ident = owned_chat(db, user, chat)["id"]
    db.execute("DELETE FROM assistant_turns WHERE chat=?", (ident,))
    db.execute("DELETE FROM assistant_chats WHERE id=?", (ident,))
    return {"ok":True}


def _turn(db, chat, token):
    # SQLite can reuse both chat and turn IDs after a deletion. URLs use a fresh opaque token.
    row = db.execute("""SELECT id,scope,response FROM assistant_turns
        WHERE chat=? AND json_extract(response,'$.turn')=?""",(chat,ws.ident(token,32))).fetchone()
    if not row:
        raise LookupError("未找到这条研究记录")
    return row["id"], json.loads(row["scope"]), json.loads(row["response"])


def validate_decision(db, user, data, scope, product):
    if "decision_id" not in data and "decision_version" not in data:
        return {}
    saved = research_decisions.read(db, user, {"id":data.get("decision_id"),"saved":"1"})
    evidence = saved["evidence"]
    if (data.get("decision_version") != evidence["version"] or evidence["product"] != product
            or any(evidence[k] != scope[k] for k in ("source","market","date","days"))):
        raise ws.RequestError(409, "选品依据与当前商品或时间范围不一致")
    return {"decision_id":saved["id"], "decision_version":evidence["version"]}


def _draft_target(db, user, data):
    check_actor(db, user)
    chat = owned_chat(db,user,analytics.int_param(data,"chat",0,2**63-1))["id"]
    ident, scope, answer = _turn(db,chat,data.get("turn"))
    if (not answer.get("draft") or not answer.get("product_id")
            or answer.get("skill") not in ("video_script","community")):
        raise ValueError("请先为所选商品生成脚本或短文")
    product = answer["product_id"]
    if any(k in data and str(data[k]) != str(v) for k,v in {**scope,"product_id":product}.items()):
        raise ws.RequestError(409, "稿件与当前商品或时间范围不一致")
    # This allowlist is the only handoff to production. Private cues and conversation stay here.
    return ident, {"chat":chat, "turn":answer["turn"], "scope":scope, "product_id":product,
                   "locale":answer["locale"], "skill":answer["skill"],
                   **validate_decision(db,user,answer,scope,product)}


def draft(db, user, params):
    """Read the exact saved version, never silently advance an existing production link."""
    with ws.read_snapshot(db):
        ident, target = _draft_target(db,user,params)
        revision = analytics.int_param(params,"revision",0,2**63-1)
        row = db.execute("SELECT draft FROM assistant_drafts WHERE turn=? AND revision=?",
                         (ident,revision)).fetchone()
        if not row:
            raise LookupError("未找到已保存的稿件版本")
        if target["skill"] == "video_script":
            target["timeline"] = script_timeline(row["draft"])
        return {**target, "revision":revision, "draft":row["draft"]}


def save_draft(db, user, data):
    text = ws.ident(data.get("draft"),8000)
    if privacy.scrub(text) != text:
        raise ValueError("请先移除稿件中的邮箱或密钥")
    expected = data.get("revision")
    if type(expected) is not int or expected < 0:
        raise ValueError("请核对稿件版本")
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    ident, target = _draft_target(db,user,data)
    score = data.get("shootable")
    if score is not None and (type(score) is not bool or target["skill"] != "video_script"):
        raise ValueError("请核对首稿评估")
    last = db.execute("""SELECT revision,draft,shootable FROM assistant_drafts
        WHERE turn=? ORDER BY revision DESC LIMIT 1""",(ident,)).fetchone()
    if last and last["shootable"] is not None:
        if score is not None and score != last["shootable"]:
            raise ws.RequestError(409, "这份首稿已有评估")
        score = last["shootable"]
    current = last["revision"] if last else 0
    if last and text == last["draft"] and score == last["shootable"]:
        return {**target,"revision":current,"draft":text,"shootable":score}
    if expected != current:
        raise ws.RequestError(409, "稿件已有新版本，请保留改稿并重开对话核对")
    stamp = ws.now()
    db.execute("INSERT INTO assistant_drafts(turn,revision,draft,created,shootable) VALUES(?,?,?,?,?)",
               (ident,current+1,text,stamp,score))
    db.execute("UPDATE assistant_chats SET updated=? WHERE id=?",(stamp,target["chat"]))
    return {**target,"revision":current+1,"draft":text,"shootable":score}


def answer(db,user,data,*,admit=None):
    data = {k:v for k,v in data.items() if k != "_cue_source"}
    chat = data.get("chat")
    context = []
    with ws.read_snapshot(db):
        check_actor(db, user)
        ws.check_source(db,user,str(data.get("source") or "demo"))
        resolved = analytics.scope_for(db,data)
        scope = {k:resolved[k] for k in ("market","source","date","days")}
        scope_json = json.dumps(scope)
        if chat is not None:
            original = owned_chat(db,user,chat)
            chat = original["id"]
        if "cue_turn" in data:
            if chat is None or data.get("skill") != "video_script" or data.get("comments"):
                raise ValueError("请在原对话中选择一条需求线索")
            _, prior_scope, prior = _turn(db,chat,data["cue_turn"])
            if prior.get("skill") != "opportunity" or not prior.get("cue") or prior.get("needs_input"):
                raise ValueError("这条记录没有可复用的需求线索")
            if prior_scope != scope or prior.get("product_id") != data.get("focus"):
                raise ws.RequestError(409, "需求线索与商品或时间范围不一致")
            cues = prior.get("cues", [prior["cue"]])
            position = data.get("cue_index",0)
            if type(position) is not int or not 0 <= position < len(cues):
                raise ValueError("请从原回复选择线索")
            cue = cues[position]
            data = {**data, "exact":True, "comments":cue["text"], "_cue_source":cue["source"]}
            decision = validate_decision(db,user,prior,scope,prior["product_id"])
        else:
            decision = validate_decision(db,user,data,scope,data.get("focus"))
        if chat is not None and "cue_turn" not in data:
            rows = db.execute("SELECT question,response FROM assistant_turns WHERE chat=? AND scope=? ORDER BY id DESC LIMIT 3",
                              (chat,scope_json)).fetchall()
            context = [{"question":r["question"][:1000],"answer":json.loads(r["response"])["result"][:1500]}
                       for r in reversed(rows)]
    response = studio.generate(db,{**data,**scope,"tool":"agent"},previous=context,owner=ws.workspace(user),admit=admit)
    language = data.get("language",data.get("locale"))
    response.update(turn=secrets.token_hex(16),locale="en-US" if language=="en-US" else "zh-CN")
    if response.get("product_id"):
        response.update(decision)
        if "cue_turn" in data:
            response.update(cue_turn=data["cue_turn"], cue_index=position)
    if not db.in_transaction:
        db.execute("BEGIN IMMEDIATE")
    check_actor(db, user)
    ws.check_source(db, user, scope["source"])
    if chat is None:
        chat = db.execute("INSERT INTO assistant_chats(uid,owner,title,updated,creation_key) VALUES(?,?,?,?,?) RETURNING id",
                          (user["id"],ws.workspace(user),privacy.scrub(data["text"].strip())[:80],ws.now(),secrets.token_hex(16))).fetchone()[0]
    else:
        # SQLite can reuse the numeric ID of a deleted conversation while inference is in flight.
        if owned_chat(db,user,chat)["creation_key"] != original["creation_key"]:
            raise LookupError("原对话已删除")
        db.execute("UPDATE assistant_chats SET updated=? WHERE id=?",(ws.now(),chat))
    db.execute("INSERT INTO assistant_turns(chat,scope,question,response) VALUES(?,?,?,?)",
               (chat,scope_json,privacy.scrub(data["text"].strip()),json.dumps(privacy.scrub(response),ensure_ascii=False)))
    return {**response,"chat":int(chat),"scope":scope}
