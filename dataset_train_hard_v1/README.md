# TrafficForge 新版训练数据格式

本版对应 TrafficForge 加难测试集 `dataset_hard_v1`。训练文件 `train.jsonl` 提供 **6,000 条中文单轮监督微调样本**，合成地图、真实地图查询和地图修改各 2,000 条。原有 300 道题单独用于测试。样本已按固定种子打散，训练时直接读取每行的 `messages`。

## 1. 训练一条样本时读哪些字段

文件采用 UTF-8 JSON Lines，每行是一个独立对象。顶层字段如下。

| 字段 | 类型 | 用途 |
|---|---|---|
| `id` | 字符串 | 在本版内唯一，也是查找修改题输入工件的键 |
| `task` | 枚举 | `synthetic`、`real_map` 或 `edit` |
| `subtype` | 字符串 | 用于按题型采样和统计，取值见第 3 节 |
| `split` | 字符串 | 本文件所有记录均为 `train` |
| `messages` | 三条消息组成的数组 | 顺序固定为 `system`、`user`、`assistant`，各含字符串 `role`、`content` |
| `source` | 字符串，可选 | 真实查询与修改题的训练城市，对应 `sources/<城市>.json` |
| `selection` | 对象，仅查询题 | 构造与审计元数据，包括锚点、纬度筛选方向及所选点与相邻排名的距离分差（米） |
| `patch_sha256` | 字符串，仅修改题 | 输入子网排序后道路 ID 集合的 SHA-256，用于识别复用的道路集合 |

**模型可见输入**为前两条消息。第一条规定坐标、流率和输出约定。第二条包含中文题面、对应任务的输出说明，以及完成题目所需的候选地点或已有路网。**监督目标**为第三条消息的 `content`，它是可用 `json.loads` 解析的完整 JSON 字符串。训练时仅对 assistant 回答计算损失。整份发布只提供最终方案监督，未采集教师思考轨迹。开启或关闭模型的推理模式可以作为独立的评测配置。

以下代码读取一条样本。构造训练提示时只传入 `messages`，评测时只传其前两条。尤其要避免将顶层 `selection`、监督答案或参考工件加入用户消息。

```python
import json
from pathlib import Path

data = Path("dataset_train_hard_v1/train.jsonl")
with data.open(encoding="utf-8") as stream:
    row = json.loads(next(stream))
conversation_for_sft = row["messages"]
messages_for_inference = conversation_for_sft[:2]
reference_plan = json.loads(conversation_for_sft[2]["content"])
```

## 2. 三种模型输出

道路、节点和 OSM ID 都用字符串。合成图平面坐标单位为米，x 向东、y 向北。经纬度按 `[纬度, 经度]` 排列。道路速度用米/秒，流率用辆/小时，`begin`、`end` 用相对仿真起点的秒数，按左闭右开时段解释。一个时段的 `rate` 表示这段时间内的小时流率，例如 15 分钟内 400 辆/小时对应期望发车量 100 辆。

### 合成地图生成

根据路口形状、道路方向、车道、速度、信号控制和可选需求生成完整路网方案。

| 字段 | 元素或含义 |
|---|---|
| `nodes` | 每项含 `id,x,y,type`，节点控制使用 `priority` 或 `traffic_light` |
| `edges` | 每项含 `id,from,to,lanes,speed`。双向道路用两条相反的有向边 |
| `roundabout` | 可选，环道边的 ID 按行驶顺序排列 |
| `flows` | 每项含 `from,to,begin,end,rate`，其中 `from,to` 是道路 ID。题面没有交通需求时为 `[]` |

样本 `train-synthetic-0866` 要求生成一条主路单向两车道、匝道一车道的高速并道，限速 30 米/秒。题中指定主路首小时 630 辆/小时，完整监督目标如下。

```json
{
  "nodes": [
    {"id":"up","x":-252.98,"y":0.0,"type":"priority"},
    {"id":"j0","x":0.0,"y":0.0,"type":"priority"},
    {"id":"down","x":252.98,"y":0.0,"type":"priority"},
    {"id":"ramp","x":-126.49,"y":-126.49,"type":"priority"}
  ],
  "edges": [
    {"id":"main_in_7866","from":"up","to":"j0","lanes":2,"speed":30},
    {"id":"main_out_7866","from":"j0","to":"down","lanes":2,"speed":30},
    {"id":"ramp_7866","from":"ramp","to":"j0","lanes":1,"speed":30}
  ],
  "flows": [{"from":"main_in_7866","to":"main_out_7866","rate":630,"begin":0,"end":3600}]
}
```

### 真实地图查询

每题附 3–4 个真实 OSM 候选。每个候选含 `place,lat,lon,osm_node`，位置与题面列表顺序一致。模型需先比较候选，再计算地图范围。**候选既有具体设施，也有具名街道交叉口**。本版考查随题索引内选址，题中给出的锚点坐标也参与距离计算。

| 字段 | 元素或含义 |
|---|---|
| `center_node` | 监督答案采用所选候选的 OSM 节点 ID。执行器也接受所选候选对应的 `center:[lat,lon]` |
| `shape` | `circle` 或 `rectangle`。本版矩形均为正方形 |
| `size_m` | 圆半径或正方形边长。题面给直径时除以 2，给正方形周长时除以 4 |
| `flows` | 每项含 `from_node,via_node,to_node,begin,end,rate`。三个 ID 定义相邻的两段有向道路。带流量的样本含两个时段 |

样本 `train-real_map-0271` 在 Andorra la Vella 给出三个交叉口，要求选择离锚点第二近的一处并提取直径 2.2 公里的机动车路网。所选交叉口为 Carrer Doctor Vilanova × Carrer Prat de la Creu。

```json
{"center_node":"2926419119","shape":"circle","size_m":1100,"flows":[]}
```

距离按球面大圆距离计算。坐标中点先分别求纬度和经度的算术平均。裁图与加难版采用相同的 SUMO 地理边界筛选，圆用 36 个顶点近似，边界道路以 SUMO 筛选结果为准。查询时的车流与所选中心独立，车流的三个节点均不属于该题候选。

### 地图与交通流修改

用户消息带有公开输入图的路口控制类型、每条有向边的端点/车道数/速度、允许转向列表和原始路线 XML。每题原有两股乘用车流，模型先按题意识别主线与背景流，再给出修改方案。输入网络及路线原件可按题号从 `edit_inputs.zip` 读取。

| 字段 | 元素或含义 |
|---|---|
| `add_edges` | 道路定义数组，每项含 `id,from,to,lanes,speed` |
| `remove_edges` | 要删除的有向道路 ID 数组 |
| `set_edges` | 每项含 `id` 和要修改的 `lanes`、`speed` 中的相应字段 |
| `node_types` | 节点控制修改，每项含 `id,type` |
| `disable_turns` | 禁止的直接转向，每项含驶入道路 `from` 及驶出道路 `to` |
| `replace_flows`、`flows` | 需求有变时给出 `true` 以及修改后的**全部**车流。参考答案逐股给出完整 `edges` 路线及 `begin,end,rate`。仅改车道、速度或控制时可省略这两个字段 |

样本 `train-edit-0697` 要求把主线第二段增加一条车道、第三段限速降到原值的 75%。监督目标只包含两处变更。

```json
{"set_edges":[{"id":"-183029787","lanes":2},{"id":"-183029784","speed":10.42}]}
```

训练时一题对应一个参考方案。合成图的自由命名、满足要求的不同布局、封路题的多条合法绕行在评测时可能等价。与测试集衔接时，应比较执行后的路网、车流和约束满足情况。

## 3. 样本组成

| 大类 | 子任务和条数 | 交通需求 |
|---|---|---|
| 合成地图 · 2,000 | 十字 `cross`、T 形 `t_junction`、Y 形 `y_junction`、五岔 `five_way`、六岔 `six_way`、环岛 `roundabout`、高速并道 `merge`、高速分流 `diverge`、相邻路口 `multi_junction`、网格或组合 `grid_combination` 各 200 | 1,200 题指定一股或多股流量，800 题只生成路网 |
| 真实查询 · 2,000 | 最小化到两锚点的最远距离 `minimax` 800，选第二近交叉口 `backup` 600，选离坐标中点最近者 `midpoint` 400，按南北方位过滤后选最近者 `direction` 200 | 1,200 题指定行驶方向及两个连续流量时段，800 题只查询路网 |
| 地图修改 · 2,000 | 新建联络路并分流 `shortcut`、封路并绕行 `closure`、修改车道与限速 `capacity`、信号灯与定向禁转 `turn_control`、分时调流 `timed_transfer` 各 400 | 每题提供两股已有流量，要求保留或按指令调整 |

五处训练区域为 Luxembourg、Mersch、Ettelbruck、Andorra la Vella、Encamp。每处各有 400 道查询题和 400 道修改题。查询的圆形和正方形各 1,000 道，半径或边长覆盖 1,000 至 3,000 米，步长 50 米。2,000 道查询使用 1,541 个不同的中心节点、2,537 个不同的候选节点，同一中心最多出现 6 次。2,000 道修改引用 1,819 组不同的输入道路 ID 集合。

这些样本由规则和参数化模板构造。6,000 个完整用户输入各不相同。单看第一段自然语言题面有 4,877 种，主要因为相同的修改指令会应用到不同输入路网。合成图沿用新版的十种结构类别，忽略道路名称后，本版仍有 2,000 种带坐标、车道和速度的几何配置。地图范围与需求以实际输入值监督，流量标签表示发车需求，不代表观测到拥堵。

## 4. 数据来源、核验和复现

训练采用 2026-11-29 的卢森堡和安道尔 OSM 区域提取。五份快照及其 SHA-256、时间戳、区域框、原始 PBF 下载地址保存在 `sources/`。修改题从其中的真实乘用车路段和连接提取局部子网，再以直线有向边和统一车道属性形成可编辑的 SUMO 输入。相邻训练区域可能共享道路。与原 300 题核对，训练题面、所选中心和修改子网道路 ID 的交集均为零，训练查询的候选节点与测试地点索引的交集也为零。忽略道路名称和平面坐标整体平移后，训练与测试也没有几何、控制、车道数和限速均相同的合成图。训练与测试沿用相同的任务规则和答案协议。

路网数据 © OpenStreetMap contributors，来源为 [OpenStreetMap France 数据镜像](https://download.openstreetmap.fr/extracts/europe/)。地图数据的署名与许可见 [OpenStreetMap 版权与许可](https://www.openstreetmap.org/copyright)。

`validation.json` 记录份数、覆盖范围、去重、留出检查、SUMO 加载统计与主文件 SHA-256。SUMO 检查载入完整需求并进行 1 秒冒烟仿真，真实查询题还逐条核对目标裁图中指定的三节点转向和两个时段的流率。该检查验证工件能执行，不能据此推断一小时后的排队长度或车速。

单条重放需要 Python、SUMO 和 netconvert。使用仓库已有的本地 SUMO，或通过 `TRAFFICFORGE_SUMO_BIN` 指定二进制目录。在仓库根目录运行以下命令。

```text
python dataset_train_hard_v1/replay.py train-real_map-0271 replay-output
```

同一命令支持合成与修改题，可用 `--plan 预测.json` 重放一个模型答案。修改题按 ID 自动读取 ZIP 中的 `input.net.xml`、`input.rou.xml`。真实查询使用发布包内训练城市的 OSM 快照。训练集使用与加难版相同的答案字段，单独调整了真实查询提示里的可用城市说明。

`build.py` 从已随附的快照生成样本并校验所有合成题和修改题，阶段文件位于仓库本地的 `.deps/train_hard_v1/`。`check_real.py` 对整份训练集逐题执行真实查询。`validate.py` 结合原加难测试集和执行记录核验发布内容。构建用的种子、子类型、参考方案及城市索引逻辑随本目录提供。`protocol_v1/` 固定了本次使用的加难版模型协议和路网构造逻辑。直接训练只需要 `train.jsonl`。

需要从原始区域文件重建五份 OSM 裁片时，使用与城市元数据中 SHA-256 匹配的两个 PBF，放到仓库的 `.deps/luxembourg-train.osm.pbf` 和 `.deps/andorra-train.osm.pbf`，安装 Python 的 `osmium` 后运行 `sources/fetch.py`。镜像中的 latest 文件会滚动更新。随附的压缩快照即可用于训练样本重放和数据集重建。
