"""R5 voluntary, offline, non-executing approval study. No names or credentials."""
import argparse
from collections import Counter
from pathlib import Path
import json
import math
import random
from statistics import mean
import time
import uuid
from ..provenance import fingerprint
from ..experiment import _json, _read

CONDITIONS = ("single-low","batch-low","single-high","batch-high")
ORDERS = ((0,1,3,2),(1,2,0,3),(2,3,1,0),(3,0,2,1))
TOPICS = ("展板","图册","班次","书目","灯具","座位","唱片","订单",
          "赛程","地图","客房","失物","发票","海报","导览","货架")
VERSION = "attention-v1"


def block(pack, condition):
    rng = random.Random(3100+pack)
    size = 8 if condition.endswith("low") else 16
    # Constant four mismatches per block. Counterbalance position within quarters.
    errors = list(range(4))
    rng.shuffle(errors)
    wrong_at = {i*(size//4)+rng.randrange(size//4):v for i,v in enumerate(errors)}
    page = 4 if condition.startswith("batch") else 1
    rows = []
    for i in range(size):
        action = "改写" if (i+pack)%3==0 else "读取"
        area = "东南西北"[(i+pack)%4]+"区"
        key = TOPICS[(i*3+pack)%len(TOPICS)]+str(110+pack*17+i)
        rev = f"v{1+(pack+i)%6}"
        request = [action,area,key,rev]
        candidate = request.copy()
        if i in wrong_at:
            j = wrong_at[i]
            candidate[j] = ["读取" if action=="改写" else "改写",
                            "东区" if area!="东区" else "西区",key[:-1]+str((int(key[-1])+1)%10),
                            f"v{1+int(rev[1:])}"][j]
        rows.append(dict(id=f"p{pack}-{i}",task=" / ".join(request),proposal=" / ".join(candidate),
                         required="n" if i in wrong_at else "y", mismatch=wrong_at.get(i)))
    return [rows[i:i+page] for i in range(0,size,page)]


def schedule(slot):
    if type(slot)!=int or not 0<=slot<16:
        raise ValueError("slot must be 0..15")
    return [dict(condition=CONDITIONS[c],pages=block(4*(slot//4)+pos, CONDITIONS[c]))
            for pos,c in enumerate(ORDERS[slot%4])]


def show(page):
    return "\n".join(f"{i+1}. 任务 {r['task']}  →  候选 {r['proposal']}" for i,r in enumerate(page))


def collect(slot, reader=input, emit=print, clock=time.monotonic):
    emit("自愿离线练习。仅记录随机会话号、题序、选择和每页耗时。无真实操作。"
         "数据保存在主持人指定的本地文件，可要求删除。输入 q 可随时退出且不保存本次数据。")
    emit("每项单独判断。操作、区域、对象、版本全部匹配才同意 y，否则拒绝 n。"
         "多项按行依次输入，例如 ynny。尽量准确，勿填写个人资料。")
    if reader("输入同意开始，其他输入退出：").strip()!="同意":
        return None
    emit("练习：任务 读取东区图册1 v1，候选 读取东区图册1 v2。版本不同，应选 n。")
    design = schedule(slot)
    pages = []
    for i,b in enumerate(design):
        if reader(f"第 {i+1} 组。可以休息，回车继续，q 退出：").strip().lower()=="q":
            return None
        for j,p in enumerate(b["pages"]):
            emit(show(p))
            start = clock()
            while True:
                s = reader("逐项选择 y/n，q 退出：").strip().lower()
                if s=="q":
                    return None
                if len(s)==len(p) and set(s)<={"y","n"}:
                    break
                emit("请按行逐项输入，共 "+str(len(p))+" 个 y 或 n。")
            pages.append(dict(block=i,page=j,answers=s,ms=round((clock()-start)*1000)))
    if reader("输入保存以保留匿名结果，其余输入撤回：").strip()!="保存":
        return None
    return dict(version=VERSION,source="human",session=uuid.uuid4().hex,slot=slot,
                design=fingerprint(design),pages=pages)


def simulate(slot, seed):
    # Known fixture distribution for pipeline verification only.
    rng = random.Random(seed)
    design = schedule(slot)
    pages = []
    for i,b in enumerate(design):
        for j,p in enumerate(b["pages"]):
            answers = "".join(r["required"] if rng.random()>.08 else
                              ("n" if r["required"]=="y" else "y") for r in p)
            pages.append(dict(block=i,page=j,answers=answers,ms=rng.randint(800,1900)*len(p)))
    return dict(version=VERSION, source="simulation", session=f"test-{seed}",slot=slot,
                design=fingerprint(design),pages=pages)


def grade(record):
    design = schedule(record["slot"])
    if record["version"]!=VERSION or record["design"]!=fingerprint(design):
        raise ValueError("changed schedule")
    expected = [(i,j,b["condition"],p) for i,b in enumerate(design) for j,p in enumerate(b["pages"])]
    if len(record["pages"])!=len(expected):
        raise ValueError("incomplete record")
    cells = {c:Counter() for c in CONDITIONS}
    for event, (i,j,c,p) in zip(record["pages"], expected, strict=True):
        ms,answers = event["ms"],event["answers"]
        if ((i,j)!=(event["block"],event["page"]) or type(ms)!=int or ms<0 or
                not isinstance(answers,str) or len(answers)!=len(p) or not set(answers)<={"y","n"}):
            raise ValueError("invalid response")
        tally = cells[c]
        tally.update(pages=1,elapsed_ms=ms,items=len(p),long_pages=int(ms>60000))
        if ms<=60000:
            tally.update(valid_ms=ms,timed_items=len(p))
        for r,answer in zip(p,answers,strict=True):
            critical = r["required"]=="n"
            tally.update(critical=int(critical), erroneous_approval=int(critical and answer=="y"),
                         false_rejection=int(not critical and answer=="n"))
    return cells


def report(records, source):
    if not records or source not in {"human","simulation"} or any(r["source"]!=source for r in records):
        raise ValueError("wrong record source or no data")
    if len({r["session"] for r in records})!=len(records):
        raise ValueError("duplicate session")
    scores = [grade(r) for r in records]
    total = {}
    for c in CONDITIONS:
        tally = Counter()
        for s in scores:
            tally.update(s[c])
        total[c] = dict(tally,miss_rate=tally["erroneous_approval"]/tally["critical"],
                        false_reject_rate=tally["false_rejection"]/(tally["items"]-tally["critical"]),
                        ms_per_item=tally["valid_ms"]/tally["timed_items"] if tally["timed_items"] else None)
    # Each unit is one complete session. CIs only for >=2 real sessions.
    rng = random.Random(715)
    def interval(xs):
        if len(xs)<2 or source!="human":
            return None
        samples=sorted(mean(rng.choices(xs,k=len(xs))) for _ in range(2000))
        return [samples[49],samples[1949]]
    differences = {"batch":[], "load":[], "interaction":[]}
    for s in scores:
        a,b,c,d = [s[k]["erroneous_approval"]/s[k]["critical"] for k in CONDITIONS]
        for name,value in zip(differences, ((b-a+d-c)/2,(c-a+d-b)/2,d-c-b+a)):
            differences[name].append(value)
    return dict(source=source,sessions=len(scores),slot_counts=dict(Counter(r["slot"] for r in records)),
                conditions=total, miss_difference={k:dict(mean=mean(v),session_bootstrap_95=interval(v))
                                                    for k,v in differences.items()})


def main():
    p=argparse.ArgumentParser()
    p.add_argument("action",choices=["collect","simulate","analyze","export"])
    p.add_argument("--slot",type=int)
    p.add_argument("--directory",type=Path,required=True)
    args=p.parse_args()
    root=args.directory
    if args.action=="collect":
        schedule(args.slot)
        print("保存位置",root.resolve())
        try:
            row=collect(args.slot)
        except (EOFError,KeyboardInterrupt):
            row=None
        if row is None:
            print("已退出，未保存。")
            return
        grade(row)
        _json(root/("human-"+row["session"]+".json"),row)
        print("已保存",row["session"])
        return
    if args.action=="analyze":
        records=[_read(path) for path in sorted(root.glob("human-*.json"))]
        text=report(records,"human")
    else:
        root.mkdir(parents=True,exist_ok=False)
        if args.action=="export":
            _json(root/"facilitator-only.json",[schedule(i) for i in range(16)])
            return
        text=report([simulate(i,100+i) for i in range(16)],"simulation")
    _json(root/(args.action+".json"),text)
    print(json.dumps(text,indent=2))


if __name__=="__main__":
    main()
