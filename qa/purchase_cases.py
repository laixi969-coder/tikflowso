"""Compare synthetic briefs offline or against an explicit local llama-server."""
import argparse
import json
import os
import sqlite3
import statistics
import time
from unittest.mock import patch

import analytics
import studio

SCOPE = dict(source="case-shop", market="CN", date="2026-11-15", days=7)
COMMENTS = "多少钱？\n多少钱？\n担心尺码不合适，量过之后还是下单了。\n因为周五送不到，所以改成了门店自提。\n不想买，别发链接了。"
PRODUCTS = [
    ("shirt", "通勤衬衫", "尺码怎么选？怕买错尺寸。"),
    ("mug", "陶瓷杯", "想送朋友一件搬家礼物，每天用时都能想起这一天。"),
    ("bag", "通勤包", "早上手里拿着早餐，想单手拿出门卡。"),
    ("coffee", "挂耳咖啡", "这包喝完又买了，想和上次的味道一样。"),
    ("lamp", "智能台灯", "家里断网还能正常开灯吗？"),
    ("watch", "手表", "喜欢这个颜色，想搭配深色外套。"),
]


def fixture():
    db = sqlite3.connect(":memory:")
    analytics.init(db)
    base = dict(market="CN",date=SCOPE["date"],sales=7,gmv=693)
    rows = [dict(base,kind="products",id=key,name=name,shop_id="store",price=99,
                 creator_id="author" if key=="shirt" else "",profile={"reviews":[{"text":review}]})
            for key,name,review in PRODUCTS]
    rows.extend([dict(base,kind="shops",id="store",name="生活馆",orders=5,refund_units=2),
                 dict(base,kind="creators",id="author",name="试衣笔记",views=1500)])
    analytics.import_rows(db,rows,SCOPE["source"],shared=True)
    return db


def cases():
    def research(key, focus="", **kw):
        return {**SCOPE,"tool":"agent","skill":key,"focus":focus,"text":studio.research_skills.SKILLS[key][-2],**kw}
    return {
        "interest":research("interest","author",comments=COMMENTS),
        "opportunity":research("opportunity","shirt"),
        "size":research("community","shirt"),
        "gift":research("community","mug"),
        "commute":research("video_script","bag"),
        "repeat":research("opportunity","coffee"),
        "proof":research("video_script","lamp"),
        "style":research("community","watch"),
        "shop":research("shop_plan","store"),
        "creator":research("creator_fit","author"),
        "promotion":dict(tool="promotion",text="通勤衬衫，顾客问尺码怎么选？希望写均码人人合身、限时五折，未提供尺码表和活动规则。"),
        "title":dict(tool="title",text="大容量通勤包，想强调全网第一，限时五折"),
        "outreach":dict(tool="outreach",text="陶瓷杯，邀约达人做搬家礼物主题展示，佣金未定"),
    }


def prompt_sizes(db, inputs):
    """Capture both messages at the provider boundary without sending or estimating tokens."""
    sizes = {}
    with patch.object(studio, "destination", return_value="fixture"), \
         patch.object(studio.model_spend, "policy", return_value={"history":True,"comments":True}), \
         patch.object(studio.control_settings, "current", return_value={"prompts":{}}), \
         patch.object(studio, "model_configured", return_value=True), \
         patch.object(studio, "infer", return_value="fixture") as send:
        for key, params in inputs.items():
            studio.generate(db, params)
            prompt, body, images = send.call_args.args
            assert not images and send.call_count == len(sizes) + 1
            sizes[key] = len(prompt) + len(body)
    return sizes


def local_run(db, inputs, port):
    url = f"http://127.0.0.1:{port}/v1/chat/completions"
    env = {"TIKFLOWSO_MODEL_URL":url, "TIKFLOWSO_MODEL":"qa-local",
           "TIKFLOWSO_MODEL_KEY":"", "TIKFLOWSO_TRUST_LOCAL_MODEL":"1"}
    answers = {}
    with patch.dict(os.environ, env), patch.object(studio.model_spend, "settle",
                                                 wraps=studio.model_spend.settle) as settled:
        for name, params in inputs.items():
            if studio.destination(params["tool"]) != url+" qa-local":
                raise RuntimeError("The selected endpoint is not the requested local model")
            settled.reset_mock()
            answer = studio.generate(db, params)
            if settled.call_count != 1 or answer.get("cloud_failed"):
                raise RuntimeError(f"{name}: expected one local inference")
            response = settled.call_args.args[1]
            answers[name] = dict(result=answer, usage=response["usage"],
                                 finish=response["choices"][0].get("finish_reason"))
    return {"inputs":inputs, "answers":answers}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-port", type=int, help="Opt in to real inference on 127.0.0.1")
    args = parser.parse_args()
    db = fixture()
    # Use the same explicit brief on both revisions, independent of template defaults.
    inputs = cases()
    inputs["interest"]["text"] = "分析我提供的评论，区分购买意向、疑问和情绪；没有评论时查看关联商品评价。"
    if args.local_port is not None:
        if not 1 <= args.local_port <= 65535:
            parser.error("Invalid port")
        print(json.dumps(local_run(db, inputs, args.local_port), ensure_ascii=False, indent=2))
        db.close()
        raise SystemExit
    times = []
    with patch.object(studio, "destination", return_value=None), \
         patch.object(studio,"model_configured",return_value=False), patch.object(studio,"infer") as provider:
        for i in range(31):
            start = time.perf_counter_ns()
            answers = {key:studio.generate(db,params) for key,params in inputs.items()}
            if i:
                times.append((time.perf_counter_ns()-start)/1e6)
    print(json.dumps(dict(inputs=inputs, answers=answers, calls=provider.call_count,
                          prompt_characters=prompt_sizes(db,inputs),
                          median_ms=statistics.median(times), runs=len(times)),ensure_ascii=False,indent=2))
    db.close()
