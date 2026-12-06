"""Pinned TrafficForge hard-v1 routines from dataset_design_v2/build_synthetic.py."""

import math

KINDS=[('cross',15),('t_junction',12),('y_junction',8),('five_way',8),('six_way',8),
       ('roundabout',14),('merge',10),('diverge',5),('multi_junction',12),('grid_combination',8)]

NAMES={'cross':'十字路口','t_junction':'T 形路口','y_junction':'Y 形路口','five_way':'五岔路口',
       'six_way':'六岔路口','roundabout':'环形路口','merge':'高速并道','diverge':'高速分流',
       'multi_junction':'多个路口连接','grid_combination':'网格或组合路网'}

def build_graph(kind,variant,sequence):
    points={}; edges=[]; lanes=1+variant%3; speed=10+(variant%5)*2; length=180+(variant%4)*40
    def node(key,x,y,ntype='priority'): points[key]=(round(x,3),round(y,3),ntype)
    def edge(key,a,b,n=None): edges.append({'id':key,'from':a,'to':b,'numLanes':str(n or lanes),'speed':str(speed)})
    def both(key,a,b,n=None): edge(key+'_a',a,b,n); edge(key+'_b',b,a,n)
    description=''; required={}
    if kind in ('cross','t_junction','y_junction','five_way','six_way'):
        angles={'cross':[0,90,180,270],'t_junction':[0,90,180],'y_junction':[0,120,240],
                'five_way':[0,72,144,216,288],'six_way':[0,60,120,180,240,300]}[kind]
        if kind=='t_junction': angles=[(a+90*(variant%4))%360 for a in angles]
        if kind=='y_junction': angles=[0,105+5*(variant%4),245+5*(variant%4)]
        signal=variant%2==0
        node('j0',0,0,'traffic_light' if signal else 'priority')
        for k,angle in enumerate(angles):
            theta=math.radians(angle); key=f'p{k}'
            node(key,length*math.cos(theta),length*math.sin(theta))
            if kind=='cross' and variant%5==4 and k==0: edge(f'rd{sequence}_{k}_a',key,'j0',lanes)
            else: both(f'rd{sequence}_{k}',key,'j0',lanes+1 if kind=='cross' and variant%5==3 and k==0 else lanes)
        road_details=f'每个方向 {lanes} 条车道'
        if kind=='cross' and variant%5==4: road_details+=f'；东侧支路只允许向路口单向行驶'
        if kind=='cross' and variant%5==3: road_details+=f'，东侧支路每方向 {lanes+1} 条车道'
        description=f'{NAMES[kind]}，共 {len(angles)} 条支路，除特别说明外为双向，{road_details}，支路长度 {length} 米，限速 {speed} 米/秒，中心'+('设置信号灯' if signal else '不设信号灯并按优先规则通行')
        if kind=='t_junction': description+=f'；三条支路分别朝向相对正东逆时针 {angles} 度'
        if kind=='y_junction': description+=f'；三条支路分别朝向相对正东逆时针 {angles} 度'
        required={'arms':len(angles),'arm_angles_degrees':angles,'lanes_per_direction_default':lanes,'arm_length_m':length,'speed_mps':speed,'traffic_control':'traffic_light' if signal else 'priority','one_way_east':kind=='cross' and variant%5==4,'east_lanes':lanes+1 if kind=='cross' and variant%5==3 else lanes}
    elif kind in ('roundabout','grid_combination') and (kind=='roundabout' or variant>=4):
        count=3 if variant%2==0 else 4; ring_lanes=1+variant%2; r=48+variant%3*8
        for k in range(count):
            theta=2*math.pi*k/count
            node(f'r{k}',r*math.cos(theta),r*math.sin(theta)); node(f'p{k}',(r+length)*math.cos(theta),(r+length)*math.sin(theta))
        for k in range(count):
            edge(f'ring{sequence}_{k}',f'r{k}',f'r{(k+1)%count}',ring_lanes)
            both(f'arm{sequence}_{k}',f'p{k}',f'r{k}',1)
        if kind=='grid_combination':
            # Attach an adjacent controlled intersection to an existing outer approach.
            x,y,_=points['p0']; node('jextra',x+length/2,y,'traffic_light')
            node('extra_n',x+length/2,y+length/2); node('extra_s',x+length/2,y-length/2)
            both(f'link{sequence}','p0','jextra',1); both(f'north{sequence}','extra_n','jextra',1); both(f'south{sequence}','extra_s','jextra',1)
        description=f'{count} 个入口的环形路口，环道 {ring_lanes} 条车道，每个出入口方向 1 条车道，限速 {speed} 米/秒'
        if kind=='grid_combination': description+='；在环岛一侧连接一个有信号灯的相邻路口'
        required={'ring_entries':count,'ring_lanes':ring_lanes,'arm_lanes':1,'ring_edge_ids':[f'ring{sequence}_{k}' for k in range(count)],'attached_intersection':kind=='grid_combination'}
    elif kind in ('merge','diverge'):
        speed=24+(variant%3)*3
        node('up',-length,0); node('j0',0,0); node('down',length,0)
        node('ramp',-length/2,-length/2) if kind=='merge' else node('ramp',length/2,-length/2)
        main_lanes=2+variant%2
        edge(f'main_in_{sequence}','up','j0',main_lanes); edge(f'main_out_{sequence}','j0','down',main_lanes)
        if kind=='merge': edge(f'ramp_{sequence}','ramp','j0',1)
        else: edge(f'ramp_{sequence}','j0','ramp',1)
        description=f'高速公路'+('入口匝道并入主路' if kind=='merge' else '主路通过匝道分流驶出')+f'，主路单向 {main_lanes} 车道、匝道 1 车道，限速 {speed} 米/秒'
        required={'main_lanes':main_lanes,'ramp_lanes':1,'flow_direction':kind}
    elif kind=='multi_junction':
        gap=160+variant%4*40
        count=2+variant%3
        for k in range(count):
            node(f'j{k}',k*gap,0,'traffic_light' if (k+variant)%2==0 else 'priority')
            for side,dy in [('north',length),('south',-length)]:
                name=f'{side}{k}'; node(name,k*gap,dy); both(f'{name}_{sequence}',name,f'j{k}')
            if k: both(f'link_{sequence}_{k}',f'j{k-1}',f'j{k}')
        node('west',-length,0); both(f'west_{sequence}','west','j0')
        node('east',(count-1)*gap+length,0); both(f'east_{sequence}','east',f'j{count-1}')
        controls=['信号灯' if (k+variant)%2==0 else '优先规则' for k in range(count)]
        description=f'{count} 个从西到东依次相邻的十字路口，通过 {gap} 米的双向道路连接，每个方向 {lanes} 车道，限速 {speed} 米/秒；各路口依次采用'+ '、'.join(controls)
        required={'junctions':count,'connector_length_m':gap,'lanes_per_direction':lanes,'traffic_controls':controls}
    else:
        n=2 if variant%2==0 else 3; gap=160+variant%3*40
        for x in range(n):
            for y in range(n): node(f'j{x}_{y}',x*gap,y*gap,'traffic_light' if (x+y+variant)%2==0 else 'priority')
        for x in range(n):
            for y in range(n):
                if x+1<n: both(f'h{sequence}_{x}_{y}',f'j{x}_{y}',f'j{x+1}_{y}')
                if y+1<n: both(f'v{sequence}_{x}_{y}',f'j{x}_{y}',f'j{x}_{y+1}')
        description=f'{n}×{n} 的双向网格路网，相邻路口间距 {gap} 米，每方向 {lanes} 条车道，限速 {speed} 米/秒，路口采用交替信号控制'
        required={'grid_size':n,'junction_spacing_m':gap,'lanes_per_direction':lanes}
    return points,edges,description,required
