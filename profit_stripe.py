"""Mirror captured live charges and successful refunds for mapped workspace customers."""
import os
import time

import partnerships
from profit_ledger import utc_day
from workspace import RequestError

EVENTS = {"charge.succeeded","charge.captured","charge.refunded","refund.created","refund.updated","refund.failed"}


def movement(stripe, obj, kind, owner, awaiting=False):
    native = obj["amount_captured"] if kind=="receipt" else obj["amount"]
    if type(native) is not int or native<=0:
        raise ValueError("支付平台金额无效")
    currency = obj["currency"]
    usd = native*10_000 if currency=="usd" else None
    stamp = obj["created"]
    if not awaiting and obj.get("balance_transaction"):
        balance = partnerships._stripe_object(stripe,"balance_transactions",obj["balance_transaction"])
        if balance.get("source")!=obj["id"]:
            raise ValueError("结算交易来源不一致")
        stamp = balance["created"]
        if usd is None and balance["currency"]=="usd":
            converted = balance["amount"] if kind=="receipt" else -balance["amount"]
            if type(converted) is not int or converted<=0:
                raise ValueError("结算币种或金额与来源不一致")
            usd = converted*10_000
    return (owner,utc_day(stamp),kind,obj["id"],usd,currency,native,int(awaiting))


def mirror(db, stripe, cid, *, customer=None, check_refunds=False):
    version = db.execute("SELECT version FROM profit_charge_versions WHERE charge=?",(cid,)).fetchone()
    charge = partnerships._stripe_object(stripe,"charges",cid)
    if charge["id"]!=cid or (customer is not None and charge.get("customer")!=customer):
        raise ValueError("收款归属需要核对")
    if charge.get("livemode") is not True or not charge.get("paid") or not charge.get("amount_captured"):
        return 0
    mapped = db.execute("SELECT user_id FROM billing_customers WHERE customer_id=?",(charge.get("customer"),)).fetchone()
    if not mapped:
        return 0
    rows = [movement(stripe,charge,"receipt",mapped[0])]
    failed = []
    if charge.get("amount_refunded") or check_refunds:
        successful = 0
        pending = 0
        for refund in partnerships._list(stripe,"refunds",{"charge":cid}):
            if refund.get("charge")!=cid or refund.get("currency")!=charge["currency"]:
                raise ValueError("退款与收款归属不一致")
            if refund.get("status")=="succeeded":
                rows.append(movement(stripe,refund,"refund",mapped[0]))
                successful += refund["amount"]
            elif refund.get("status") in ("failed","canceled"):
                failed.append(refund["id"])
            else:
                rows.append(movement(stripe,refund,"refund",mapped[0],awaiting=True))
                pending += refund["amount"]
        # Stripe may include pending refunds in the cumulative amount.
        if not successful<=charge["amount_refunded"]<=successful+pending or successful+pending>charge["amount_captured"]:
            raise ValueError("退款明细与支付平台合计不符")
    with db:
        if not db.in_transaction:
            db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT version FROM profit_charge_versions WHERE charge=?",(cid,)).fetchone()
        if tuple(version or ())!=tuple(current or ()):
            raise RequestError(409,"收款正在同步，请重试")
        if not db.execute("SELECT 1 FROM billing_customers WHERE user_id=? AND customer_id=?",
                          (mapped[0],charge["customer"])).fetchone():
            return 0
        for row in rows:
            db.execute("""INSERT INTO profit_entries(owner,day,kind,reference,usd,currency,native_amount,awaiting,source)
                VALUES(?,?,?,?,?,?,?,?,'stripe') ON CONFLICT(source,reference,owner,kind) DO UPDATE SET
                usd=CASE WHEN excluded.usd IS NULL AND native_amount=excluded.native_amount AND currency=excluded.currency
                         THEN profit_entries.usd ELSE excluded.usd END,
                fx_reference=CASE WHEN excluded.usd IS NULL AND native_amount=excluded.native_amount AND currency=excluded.currency
                                  THEN fx_reference END,
                native_amount=excluded.native_amount,currency=excluded.currency,day=excluded.day,awaiting=excluded.awaiting,voided_by=NULL""",row)
        for rid in failed:
            db.execute("""UPDATE profit_entries SET voided_by=0 WHERE source='stripe' AND owner=? AND
                       kind='refund' AND reference=?""",(mapped[0],rid))
        db.execute("""INSERT INTO profit_charge_versions VALUES(?,1)
                   ON CONFLICT(charge) DO UPDATE SET version=version+1""",(cid,))
    return len(rows)


def event(db, data, stripe):
    if data.get("livemode") is not True:
        return
    obj, kind = data["data"]["object"],data["type"]
    if kind.startswith("charge."):
        if not db.execute("SELECT 1 FROM billing_customers WHERE customer_id=?",(obj.get("customer"),)).fetchone():
            return
        cid = obj["id"]
    else:
        cid = obj.get("charge")
    if cid:
        return mirror(db,stripe,cid,check_refunds="refund" in kind)


def history(db, owner, stripe):
    # Search every charge for this customer. A refund in this month can belong to a much older charge.
    rec = db.execute("SELECT customer_id FROM billing_customers WHERE user_id=? AND customer_id IS NOT NULL",(owner,)).fetchone()
    if not rec:
        raise LookupError("该客户没有绑定 Stripe 账户")
    key = os.environ.get("STRIPE_SECRET_KEY","")
    if not key or key.startswith(("sk_test_","rk_test_")):
        raise ValueError("请先配置 Stripe 正式收款账户")
    total = 0
    for charge in partnerships._list(stripe,"charges",{"customer":rec[0]}):
        if charge.get("livemode") is not True:
            raise ValueError("盈利分析需要 Stripe 正式环境流水")
        total += mirror(db,stripe,charge["id"],customer=rec[0],check_refunds=True)
    with db:
        db.execute("INSERT OR REPLACE INTO profit_cash_sync VALUES(?,?)",(owner,int(time.time())))
    return {"entries":total}
