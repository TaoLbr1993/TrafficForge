from collections import Counter
import math
import random
import re
import tempfile
from pathlib import Path
from build_support import adapter, build_synthetic, distance, dump, messages, position, record

def synthetic(i):
    rng=random.Random(260001+i)
    kind=build_synthetic.KINDS[i%10][0]
    variant=i//10
    # Both grids and ring-plus-junction layouts occur throughout the release.
    v=(variant%4 if variant%2==0 else 4+variant) if kind=="grid_combination" else variant
    if kind=="grid_combination" and variant%2==0:
        v=(variant//2)%4
    pts,raw,desc,req=build_synthetic.build_graph(kind,v,7000+i)
    scale=(801+2*variant)/1000
    # Vary geometry in every subtype, also when the original prompt omits lengths.
    desc=re.sub(r"(\d+) 米(?!/秒)",lambda m:f"{float(m[1])*scale:g} 米",desc)
    length=(180+(v%4)*40)*scale
    if kind in ("merge","diverge"):
        desc+=f"，主路上游、下游分别距匝道口 {length:g} 米"
    elif req.get("ring_entries"):
        desc+=f"，环岛节点均匀分布，半径 {(48+v%3*8)*scale:g} 米，外侧接入路长 {length:g} 米"
    elif kind=="multi_junction":
        desc+=f"，每个路口的南北支路各长 {length:g} 米"
    plan=dict(nodes=[dict(id=n,x=round(x*scale,3),y=round(y*scale,3),type=t) for n,(x,y,t) in pts.items()],
              edges=[dict(id=e["id"],**{"from":e["from"],"to":e["to"]},lanes=int(e["numLanes"]),speed=int(e["speed"])) for e in raw])
    if req.get("ring_edge_ids"):
        plan["roundabout"]=req["ring_edge_ids"]
    prefix=["生成一个","请为 SUMO 建立一个","为乘用车仿真绘制一个","按以下要求搭建一个"][variant%4]
    instruction=prefix+desc+"。"
    with tempfile.TemporaryDirectory() as d:
        folder=Path(d)
        net=folder/"model.net.xml"
        adapter.build_synthetic(plan,folder,net)
        ends,succ=adapter.flow_graph(net)
        routes=[(e,f) for e in sorted(ends) for f in sorted(succ[e]) if ends[e][0]!=ends[f][1]]
        rng.shuffle(routes)
        traffic=(variant+i%10)%5
        requests=[]
        if traffic<3:
            a,b=routes[0]
            paths=[(a,b)]
            others=[(u,vv) for u,vv in routes if u!=a and vv!=b]
            if others and variant%2==0:
                paths.append(others[0])
            for a,b in paths:
                rate=rng.randrange(2+traffic*7,10+traffic*9)*35
                requests.append({"from":a,"to":b,"rate":rate,"begin":0,"end":3600})
            instruction+=" 将相应的驶入、驶出道路按题中 ID 命名。首小时"+"；".join(f"从 {f['from']} 到 {f['to']} 每小时 {f['rate']} 辆" for f in requests)+"。"
        plan["flows"]=requests
        routefile=folder/"model.rou.xml"
        used=adapter.build_flows(plan,net,routefile,{"task":"synthetic"})
        adapter.binary("sumo","-n",net,"-e","1","--route-steps","0","--no-step-log","true",*(["-r",routefile] if used else []))
    return record("synthetic",i,kind,messages("synthetic",instruction,"",plan))

def ranking(kind,rows,a,b,sign):
    pool=rows if kind!="direction" else [r for r in rows if (r["lat"]-a[0])*sign>0]
    if kind=="direction" and not 2<=len(pool)<len(rows):
        return None
    middle=tuple((x+y)/2 for x,y in zip(a,b))
    def score(r):
        p=position(r)
        if kind=="minimax":
            return max(distance(p,a),distance(p,b))
        if kind=="midpoint":
            return distance(p,middle)
        return distance(p,a)
    ranked=sorted(pool,key=score)
    target=ranked[int(kind=="backup")]
    gap=min(abs(score(r)-score(target)) for r in ranked if r is not target)
    return (target,gap) if gap>=15 else None

def real(i,city,used):
    rng=random.Random(530001+i)
    kind=["minimax","backup","midpoint","direction","minimax","backup","midpoint","minimax","backup","minimax"][i%10]
    pool="poi" if kind=="minimax" else "cross"
    want_flow=(i//10+i%10)%5<3
    options=[]
    for attempt in range(900):
        origin=rng.choice(city.pools[pool])
        local=city.near(origin["osm_node"],pool)
        rows=rng.sample(local,3+rng.randrange(2))
        anchors=city.near(origin["osm_node"],"cross")
        aa,bb=rng.sample(anchors,2)
        if {aa["osm_node"],bb["osm_node"]}&{r["osm_node"] for r in rows}:
            continue
        a,b=position(aa),position(bb)
        sign=rng.choice([-1,1])
        result=ranking(kind,rows,a,b,sign)
        if result is None:
            continue
        target,gap=result
        key=target["osm_node"]
        moves=None
        if want_flow:
            blocked={r["osm_node"] for r in rows}
            moves=[ns for ns in city.near_moves(key) if not blocked.intersection(ns)]
            if not moves:
                continue
        options.append((used[key],rows,a,b,sign,target,gap,moves))
        if not used[key] or len(options)>=12:
            break
    if not options:
        raise ValueError((i,city.name,kind,"insufficient candidates/movements"))
    _,rows,a,b,sign,target,gap,moves=min(options,key=lambda x:x[0])
    used[target["osm_node"]]+=1
    coords=lambda p:f"（{p[0]:.7f}, {p[1]:.7f}）"
    if kind=="minimax":
        ask=f"两个接驳点位于{coords(a)}和{coords(b)}。从备选设施中选择到较远接驳点距离最小的一处。"
    elif kind=="midpoint":
        ask=f"给定两处坐标{coords(a)}和{coords(b)}，分别取纬度和经度的算术平均值，选择离所得位置最近的备选交叉口。"
    elif kind=="backup":
        ask=f"从{coords(a)}出发，最近的备选交叉口临时停用，请选择原排名第二近的交叉口。"
    else:
        ask=f"以{coords(a)}为参照，仅在其正{'北' if sign>0 else '南'}侧（按纬度筛选）的备选交叉口中选出距离最近者。"
    circle=(i//10+i%10)%2==0
    size=1000+50*((i//2*17+(i%10)*3)%41)
    extent=f"直径 {2*size/1000:g} 公里的圆形" if circle else f"周长 {4*size/1000:g} 公里的正方形"
    instruction=f"{city.name}。{ask}距离均按地表直线距离计算。以所选位置为中心，按 SUMO 地理边界提取{extent}机动车路网。查询以下备选地点的位置："+"；".join(r["place"] for r in rows)+"。"
    plan=dict(center_node=target["osm_node"],shape="circle" if circle else "rectangle",size_m=size,flows=[])
    if moves:
        start,via,end=rng.choice(moves)
        cut=rng.choice([900,1200,1800])
        rate=rng.randrange(4,21)*25
        instruction+=f" 车流从 OSM 节点 {start} 经相邻节点 {via} 直接驶向 {end}。首 {cut//60} 分钟每小时 {rate} 辆，随后到第 60 分钟流率翻倍。"
        for lo,hi,q in [(0,cut,rate),(cut,3600,2*rate)]:
            plan["flows"].append(dict(from_node=start,via_node=via,to_node=end,rate=q,begin=lo,end=hi))
    supplement="\n公开 OSM 查询结果（题面顺序）：\n"+dump(rows)+"\n请根据题意选址，返回所选候选的 center_node 或 center。"
    return record("real_map",i,kind,messages("real_map",instruction,supplement,plan),source=city.name,
                  selection=dict(anchor_a=a,anchor_b=b if kind in ("midpoint","minimax") else None,
                                 latitude_sign=sign if kind=="direction" else None,margin_m=round(gap,2)))
