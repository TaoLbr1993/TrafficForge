# TrafficForge 结构化输出模型：数据与接口说明 v1

## 目标

模型根据自然语言和可用的地图输入，生成可执行的结构化任务计划；外部工具负责 SUMO 路网构建、真实地图检索和地图编辑。最终交付是 `.net.xml`。本文件定义一版试评接口，不声称已实现或训练了模型、执行器和工具集，也不声称与 DeepAnalyze 的具体实现相同。

`public/output.schema.json` 是本试制集规定的**成功计划**的机器可读 JSON Schema；不覆盖所有可能的路网任务。模型如果需要查询地图或解析地点，可以先经过由评测方定义的工具交互，再给出符合 schema 的最终计划。工具调用接口和路网执行器尚未由本包提供。对输入无法完成的情况，保留模型原始回复并单独记录失败或待澄清；不要把随意编造的 JSON 当成成功计划。

## 模型可见内容

逐题提供：

1. 统一系统说明、公开 schema 和工具接口说明。
2. `public/{train,dev,test}.jsonl 或 public/all.jsonl` 中的 `instruction` 和该题 `input_files`。
3. 编辑题对应的实际输入地图文件；`path` 相对于 TrafficForge 仓库根目录。允许读取该输入地图并以工具查找道路 ID。
4. 必要时由统一工具返回的地点、路网或执行观察。

禁止将 `private/{train,dev,test}_labels.jsonl 或 private/all_labels.jsonl`、原始测试行中的 `expected`、`reference_net`、`osm_snapshot`、编辑补丁及旧实验结果发给模型。执行真实地图任务时，不应将参考 OSM 工件作为模型上下文；如进行固定快照评测，必须在受控工具侧明确披露并对所有模型一致。

## 最终计划格式

只将符合 schema 的成功计划作为结构化预测。字段和单位的定义如下，三个任务统一以 `output_format: "sumo_net"` 表示交付目标，**模型 JSON 不是最终地图文件**。

### 1. `generate_synthetic_map`

- `network.type`: 本次均为 `intersection`。
- `network.shape`: `cross` 或 `t_junction`；`arms` 列出存在的方位。
- `network.traffic_control`: `traffic_light` 或 `priority`。
- `roads.direction`: `bidirectional`；`lanes_per_direction` 是每个行驶方向的车道数。
- `speed_limit_mps` 为米/秒，`arm_length_m` 为米。对本版题目，所有支路使用相同参数。

示例，非测试集题目：

```json
{"task":"generate_synthetic_map","network":{"type":"intersection","shape":"cross","arms":["north","south","east","west"],"traffic_control":"traffic_light"},"roads":{"direction":"bidirectional","lanes_per_direction":2,"speed_limit_mps":11,"arm_length_m":180},"output_format":"sumo_net"}
```

### 2. `retrieve_real_map`

- `location`：原始题目提供地点名时用 `place_name/query`；明确提供经纬度时用 `coordinates/latitude/longitude`。地点名解析结果由地理编码工具提供，不要求模型凭记忆填写真实坐标。
- `region`：圆形使用 `circle/radius_m`，矩形使用 `bbox/west/south/east/north`，坐标是 WGS84，经纬度顺序由字段名明确。
- `boundary_rule`：本测试集圆形为 `sumo_36_vertex_polygon_edge_selection`，矩形为 `sumo_geo_polygon_edge_selection`。这是道路筛选规则，不保证每条保留道路在边界处被截断。
- `road_filter.vehicle_class` 为 `passenger`。不同工具对道路和车辆类别的解释需在适配器中记录。

圆形示例，非测试集题目：

```json
{"task":"retrieve_real_map","location":{"type":"place_name","query":"Example City, Example Country"},"region":{"type":"circle","radius_m":1500,"boundary_rule":"sumo_36_vertex_polygon_edge_selection"},"road_filter":{"vehicle_class":"passenger"},"output_format":"sumo_net"}
```

模型计划只是期望的操作。地理编码、OSM 数据和最终地图必须来自实际执行工具，不应通过模型回复或标签伪造工具结果。记录地理编码结果、实际地图来源、执行边界及时间。

### 3. `edit_map`

- `input_map` 是当前题公开的 `input_files` 中的地图路径，不能用参考输出地图。
- `operations` 目前只规定 `set_speed_limit`；`target.type` 是 `edge_id`，`target.value` 必须从输入地图或工具观察中获得。
- `value` 使用米/秒（`unit: "m/s"`）。`constraints.preserve_other_edge_speeds` 表示其他道路限速保持不变，不要求模型额外保证题目未规定的条件。
- 如果目标无法唯一确认，需要保存查询结果并标记待澄清，不要猜测目标 ID。

示例，非测试集题目：

```json
{"task":"edit_map","input_map":"inputs/example.net.xml","operations":[{"operation":"set_speed_limit","target":{"type":"edge_id","value":"edge_123"},"value":8,"unit":"m/s"}],"constraints":{"preserve_other_edge_speeds":true},"output_format":"sumo_net"}
```

## 训练数据建议

后续可以构建 SFT 样本：`system` 为统一接口、`user` 为指令和允许访问的输入信息、`assistant` 为标准计划；如需训练多步交互，应另外记录真实的 assistant 工具调用、tool 结果、后续调用和最终计划。不要把本测试题、测试参考地图或这些标签放入训练数据。需要去重并按来源城市和原始地图分组划分，避免同一底图及其编辑同时进入训练与测试。

本包将原 train、dev、test 全部作为诊断测试材料，不是新的 SFT 训练集。将来若要微调，必须隔离最终测试地点及底图，不能将本包全量评测称为未见样本泛化测试。当前接口仅覆盖十字/T 路口、真实地图两种形状和道路限速编辑，不能据此声称覆盖完整交通路网任务。
