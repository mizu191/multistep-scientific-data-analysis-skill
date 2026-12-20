# 多步骤科研数据分析 Skill —— 作品说明

## 一、好任务：解决什么真实问题，为什么值得做

科研人员交给 Agent 的往往不是一道干净的编程题，而是一批原始表格加一句需求："这份实验记录里缺失值和重复记录怎么处理，几个分组之间有没有差异，结果画成什么图，最后给我一份能放进组会材料的说明。" 这类任务本质是**多步骤编排**——导入数据、核对字段、清洗、做统计、出图、写报告——每一步都依赖上一步的产物，任何一步口径走偏，后面的数字和图形就整体失真。

现有 Agent 在这条链上的典型失败是：任务边界不清（不知道该读到哪张表、算到哪一列）、输入输出不固定（换一份同结构数据就跑不动）、过程不可复核（只剩一个结论和一张截图）、关键证据缺失（清洗掉多少行、按什么规则筛的、异常值怎么定都说不清）、失败后无法定位。结果是结果进不了真实科研流程，科研人员仍然要自己重做一遍。

因此，本题值得做的点是：把"从原始表推进到可交回的报告"这一真实、高频、可检查的任务，做成一个**可复跑、可核验、边界清晰**的 Skill。目标不是覆盖整个领域，而是在数据导入、清洗、统计假设校验、可视化和报告回填五个环节形成独立、可复核的新增价值。

## 二、好作品：方案怎么用，关键流程、输入输出与适用条件

### 组成

- `SKILL.md`：技能本体。带 `name` / `description` frontmatter，含编号工作流、统计决策树、8 项校验、失败模式表与预算约定。
- `analyze.py`：确定性的分析管线（Python，仅依赖 numpy / pandas / matplotlib / scipy，均为题面列出的 scientific-python 运行时）。
- `verify_output.py`：独立复核器，从落盘产物重新计算描述统计、组均值与检验统计量、相关和回归 R²，并检查严格 JSON、合同镜像、行数和图片文件。
- `README.md`、`EXAMPLE.md`：使用与方法说明、最小调用示例（示意输出已标明为示例）。

### 关键流程（九步）

0. **读合同**：从 `/input/case.json` 与 `/input/task.md` 提取 `case_id`、数据来源、`output_contract` 与具体问题；
1. **定位并检查数据**：CSV/TSV/XLS(X)/SQLite 均可，处理无表头、编码、分隔符、类型/单位错配；
2. **跑管线**：`analyze.py` 一次完成导入→画像→清洗→统计→出图→报告→`result.json`；
3. **复核清洗**：缺失默认保留，各检验/变量对/回归使用各自完整个案，显式 `--missing listwise` 才整表删行；重复默认识别+计数+保留，`--drop-duplicates` 才删除并记录；异常按 Tukey IQR 1.5× 标记原始行号且保留，零 IQR 也检查；
4. **按假设选统计方法**：正态+方差齐→ANOVA+Tukey+η²；正态+方差不齐→真正 Welch（含 Welch 自由度）+Games–Howell（不支持时 Welch–Holm）；非正态→Kruskal–Wallis+成对 Mann–Whitney/Holm+ε²；两组→Student t/Welch t/Mann–Whitney，并给 Cohen's d 或秩双列效应；相关按变量对完整个案计算，跨变量作 BH 校正；OLS 报告系数区间、秩、条件数和残差诊断；
5. **独立复算**：`verify_output.py` 重新读取 CSV/JSON，复算数值并检查证据链，任何失败均阻止 `complete`；
6. **选图**：组间比较→箱线图、分布→直方图、两连续变量→散点、计数→条形图；
7. **组装 `result.json`**：`case_id` + `status` + `data_profile` + `cleaning` + `analysis` + `evidence` + `uncertainty` + `change_records` + `verification`，并把 `output_contract` 每个字段镜像到根；
8. **写报告**：数字从 `statistics.json` 回填而非手抄，正文/表格/图同源；
9. **校验并定状态**：状态由校验决定（`complete` 仅当 8 项要求及独立复核全过），不乐观自报。

### 输入输出

- 输入：`/input/case.json`、`/input/task.md`、数据文件（CSV/TSV/XLS(X)/SQLite 或内嵌 `records`/`rows`/`data`）。
- 输出（`/app/output/`）：`result.json`（含所有原始 `output_contract` 字段与 `case_id`）、`report.md`、转换前 `raw_snapshot.csv`、`cleaned_data.csv`、`profile.json`、`cleaning_rules.json`、`statistics.json`、`provenance.json`、`validation.json`、实际执行代码副本、异常行表和 `figures/*.png`。

### 适用条件与边界

适用于表格型数值/类别数据的导入、清洗、组间比较、相关/回归与报告。不适用于图像、音频、序列或自由文本输入；不替代生存分析、混合效应、时间序列、贝叶斯等专用模型（这些场合沿用本技能的导入/清洗/证据阶段并显式换用对应模型）。假设观测独立，重复测量需另行声明。

## 三、好效果：与基础 Agent 对照，效果如何

平台以相同输入、相同工具权限运行基础 Agent 与加载本 Skill 的 Agent，比较实际结果。本 Skill 针对基础 Agent 的已知短板做了定向改进：

| 维度 | 基础 Agent 常见行为 | 加载本 Skill 后的行为 |
|---|---|---|
| 清洗 | 静默 `dropna` / `drop_duplicates`，不记录 | 每条规则记录 before/after 计数；重复默认识别+保留并报告、异常值只标记不删除 |
| 统计 | 默认 t 检验/ANOVA，不查前提，或把普通 ANOVA 当作 Welch | 先查正态性(Shapiro)与方差齐性(Levene)，执行真正的 Welch；非参数事后检验与总体检验一致；保留原始/校正 p 和效应量 |
| 证据 | 只有结论和截图 | 保存转换前原始快照、清洗表、规则表、画像、统计 JSON、实际执行代码副本、输入/代码完整哈希、参数与软件版本，另有独立复算记录 |
| 报告 | 数字手抄，与结果可能不一致 | 报告数字从 `statistics.json` 回填，与 `result.json` 严格一致 |
| 状态 | 乐观自报 `ok` 但答案为空或检验不可定义 | `pipeline_status` 与 `case_status` 分离；未映射合同字段、非法 JSON、失败图片或独立复算不符均不能标 `complete` |

本 Skill 在作者本地用题面所述三个固定案例的公开版本（UCI Concrete 1030 行、Iris 150 行、Wine 178 行）实测：Iris 正确识别 3 条重复记录并按规则保留、组均值（如 setosa sepal_length 均值 5.006）与 ANOVA/Kruskal 统计量（sepal_width F≈47.36、petal_width H≈131.09）与独立计算值一致；Wine 三组 alcohol 均值（13.745/12.279/13.154）与 ANOVA F≈135.08 一致；Concrete 强度均值 35.82 MPa、标准差 16.71，OLS R²≈0.61552。上述数值均为运行产物，非预制答案；正式白板与对照由平台生成。

最终版本连续三轮通过 31 项正常/边界/负向回归测试；9 项固定数据集成测试通过，Iris、Wine、Concrete、SQLite、合同与重复记录策略共 7 组落盘产物经独立复核各 19–20 项全过。负向测试确认合同镜像被篡改时复核持续失败且不覆盖原结果。上述为作者本地自检，不声称是平台正式得分。

提交包仅含 UTF-8 文本文件，无二进制、无凭证。
