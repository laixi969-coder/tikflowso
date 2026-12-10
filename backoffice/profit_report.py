"""Operations-owned views of the v1 monthly balance facts. No access to the customer database."""
COLUMNS = ("receipts","refunds","net","model","direct","gross","pending","fx","unpriced_receipts","unpriced_refunds")


def summarize(period, facts, params):
    plan, outcome = params.get("plan","all"), params.get("outcome","all")
    query = params.get("q","").strip()
    if (plan not in ("all","free","pro","team","unknown")
        or outcome not in ("all","unchecked","profit","loss","even","idle","unpriced") or len(query)>100):
        raise ValueError("盈利筛选条件无效")
    page = int(params.get("page",1))
    if not 1<=page<=2**63-1:
        raise ValueError("页码无效")
    groups, rows = {}, []
    for row in facts:
        if plan!="all" and row["plan"]!=plan:
            continue
        if query and query.casefold() not in row["name"].casefold() and query.lstrip("#")!=str(row["id"]):
            continue
        if outcome not in ("all",row["outcome"]) and not (outcome=="unchecked" and not row["verified"]):
            continue
        group = groups.setdefault(row["plan"],dict.fromkeys((*COLUMNS,"customers","verified","winners","losers"),0))
        group["customers"]+=1
        group["verified"]+=row["verified"]
        group["winners"]+=row["outcome"]=="profit"
        group["losers"]+=row["outcome"]=="loss"
        for col in COLUMNS:
            group[col]+=row[col] or 0
        rows.append(row)
    for key,g in groups.items():
        g["plan"]=key
        g["margin"]=100*g["gross"]/g["net"] if not g["fx"] and g["net"]>0 else None
        if g["fx"]:
            g["net"]=g["gross"]=None
    rows.sort(key=lambda r:(bool(r["fx"]), (r["gross"] or 0)*(-1 if outcome=="profit" else 1),r["id"]))
    pages=max(1,(len(rows)+19)//20)
    page=min(page,pages)
    return {**period,"plan":plan,"outcome":outcome,"q":query,"groups":[groups[k] for k in sorted(groups)],
            "customers":rows[(page-1)*20:page*20],"total":len(rows),"pages":pages,"page":page}
