# TrafficForge dataset

TrafficForge 包含合成地图生成、真实路网查询和已有地图修改三类任务。新版训练集和加难测试集分别提供 6,000 条训练对话和 300 道测试题。训练与测试使用不同的城市快照。

## 数据版本

| 用途 | 入口 | 规模 |
|---|---|---|
| 监督微调 | [格式与样例](dataset_train_hard_v1/README.md) · [train.jsonl](dataset_train_hard_v1/train.jsonl) | 三类各 2,000 条，训练时直接读取 `messages` |
| 加难测试 | [说明](dataset_hard_v1/README.md) · [公开题单](dataset_hard_v1/public.jsonl) | 三类各 100 道，真实查询增加多候选选址，修改题使用真实道路子网 |
| v2 测试 | [题单与参考工件](dataset_design_v2/README.md) | 三类各 100 道，与加难版共享合成题和真实地点 |
| 早期结构化输入 | [10 题](model_io_pilot_v1/HANDOFF.md) · [52 题](model_io_full_v1/HANDOFF.md) · [300 题](model_io_300_v1/HANDOFF.md) | 各包包含公开题面、输出格式和独立参考标签 |
| 早期原始划分 | [试制集](data/manifest.json) · [1–3 公里版](data_1_3km/manifest.json) · [300 题扩展](data_300_v1/manifest.json) | 300 题扩展包含此前的 52 题 |

做模型评测时只提供公开题面和指定的输入工件。`private/` 与 `references*` 供评测端核验。不同版本间有重叠，按版本分别报告结果。

## 还原数据工件

训练只需要 `dataset_train_hard_v1/train.jsonl`。重放训练样本时，执行器会直接读取该目录内的 OSM 快照和 `edit_inputs.zip`。使用加难版或 v2 测试集时，在仓库根目录解包共享工件。

```sh
python -m zipfile -e dataset_design_v2/assets/osm_sources.zip .
python -m zipfile -e dataset_design_v2/assets/edit_inputs.zip .
python -m zipfile -e dataset_design_v2/assets/real_references.zip .
python -m zipfile -e dataset_design_v2/assets/synthetic_edit_references.zip .
python scripts/check_hard_v1.py
python dataset_train_hard_v1/validate.py --structural-only
```

早期 1–3 公里版和 300 题扩展共用上面的 `osm_sources.zip`。解包该文件后运行以下命令。第三个压缩包用于还原 v2 选址试制阶段的 8 道地图查询题。

```sh
python -m zipfile -e data_1_3km/assets/networks.zip .
python -m zipfile -e data_300_v1/assets/networks.zip .
python -m zipfile -e dataset_design_v2/work_real_pilot/assets.zip .
```

## 早期试制集目录

- `data/train.jsonl`, `data/dev.jsonl`, `data/test.jsonl`：每行一题。
- `data/artifacts/`：参考 SUMO 网络、编辑输入以及真实地图 OSM 原始快照和地点检索响应。
- `scripts/build_pilot.py`：构造试制数据；联网获取地图，依赖 Python 标准库和 SUMO 的 netconvert。
- `scripts/validate.py`：离线验证清单、划分、标签和 SUMO 网络加载。
- `DATASET.md`：字段、来源、划分和评测口径。
- `data_1_3km/`：较大范围的独立试制集版本；矩形边长和圆形半径均覆盖 1、2、3 公里，地点和任务划分沿用原试制集，非真实地图工件继续引用 `data/artifacts/`。对应清单见 `data_1_3km/manifest.json`。
- `scripts/build_expanded_real.py`：从原试制集保存的 OSM 地点查询结果出发，重新下载较大范围的 OSM 路网，构造新版本，不覆盖旧版。
- `model_io_pilot_v1/`：从现有测试划分派生的结构化模型输出试评包，包含模型接口、公开题目、独立参考标注和评测交接说明；参见 `model_io_pilot_v1/HANDOFF.md`。
- `model_io_full_v1/`：将现有三个划分的 52 题汇总为结构化计划诊断测试包，并保留原始划分；参见 `model_io_full_v1/HANDOFF.md`。
- `data_300_v1/` 和 `model_io_300_v1/`：包含原 52 题的 300 题试制扩展及结构化输入，分别见 `data_300_v1/manifest.json` 与 `model_io_300_v1/HANDOFF.md`。真实地图仍来自 6 个独立城市中心，不能把同城范围变体视为独立地点。

运行：

```bash
python scripts/build_pilot.py --netconvert /path/to/netconvert --sumo /path/to/sumo
python scripts/validate.py --sumo /path/to/sumo
```

新版本构建和验证：

```bash
python scripts/build_expanded_real.py --netconvert /path/to/netconvert --sumo /path/to/sumo
python scripts/validate.py --data-dir data_1_3km --sumo /path/to/sumo
```

中断或部分地点下载失败后可以重运行构建命令，已完成且哈希一致的 OSM 快照会复用。矩形标注表示指定边长，圆形标注表示指定半径；两者均通过 SUMO 的地理多边形道路筛选构造参考路网，跨边界的道路可能超出范围。源数据获取矩形以圆形半径为半边长，因此大于或等于两个目标范围。仅下载并成功生成网络不等于人工标注验证。

构建真实数据时会查询公共 Nominatim 和 Overpass 服务，具体结果随地图更新时间变化。提交的 `data/artifacts/` 是冻结快照；重新下载将改变数据，不应与已有测试结果混用。构建脚本拒绝覆盖已存在的数据目录。

## 授权与来源

真实地图来自 © OpenStreetMap contributors，按 [ODbL](https://www.openstreetmap.org/copyright) 授权。OSM 数据记录了获取时间与查询结果。请在分发衍生数据前根据实际用途核查授权条款。
