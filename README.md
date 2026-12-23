# Macro Data Hub

公开采集流程已独立运行。生产任务只读取官方数据源和本库上次通过校验的记录。旧站继续独立运行。当前阶段仅提供基础采集和内容索引。

## Data · 数据

[当前指标目录](api/v1/catalog.json) · [更新记录](api/v1/status.json) · [自动任务](https://github.com/cool1990/Macro-Data-Hub/actions)

- 17 条自动序列来自 16 个 FRED 代码。核心 CPI、核心 PCE 按相隔 12 个自然月的指数计算。新增非农采用相邻月份差额，三个月均值需要连续四个月的总量。缺月保留空值。
- EFFR 与 SOFR 同时核对纽约联储最近五笔。DFF 沿用工作日口径，FEDFUNDS 使用官方月均。利差采用 FRED T10Y2Y，替换旧快照 1990-11-21、1991-01-29、1995-11-29 三处差异。
- [四类历史版本](api/v1/vintages) 取 ALFRED 每个公开版本的最新观测，cutoff 为版本日，period 为所属月。会前查询仅取 cutoff 早于会议开始日的末条。普通序列日期为观测日，不推断发布时间。
- [三档市场预期](api/v1/expectations.json) 是既有报价快照。未接入可靠的免费 ZQ 分月行情前不自动补点。实际 EFFR 不代替市场预期。
- 接口前缀为 https://raw.githubusercontent.com/cool1990/Macro-Data-Hub/main/api/v1/ ，按编号访问 series/unrate.json。固定历史版本时用 Git 提交号替换 main。

## Content · 内容

[会议索引](api/v1/content/meetings.json) 按决议日期生成 fomc-YYYY-MM-DD，关联声明、记者会、经济预测和已发布的纪要。范围从美联储当前日历起，保留滚出窗口的记录。仅含官网链接。

[演讲](api/v1/content/speech.json) 和 [证词](api/v1/content/testimony.json) 按官方页面文件名建立事件编号，按官网署名路径建立[人物与机构索引](api/v1/content/entities.json)。活动日期和发布时间分别保存，异常时间置空。只覆盖理事会订阅窗口及后续累积内容。

## 维护

Python 3.12 下运行 python refresh.py 再运行 python -m unittest。每 6 小时触发一次，单项失败保留旧版并标记 retained，其他通过校验的项目仍会提交。测试失败不发布。状态时间为 UTC 检查时间，观测日期见各文件。数据更新历史由 Git 保存。

私人笔记和授权数据放在被忽略的 private/。自动任务只提交 api/v1。旧版 hub.py 只用于一次性历史盘点，export.py 只生成本地预览。根目录 [281 条序列盘点](inventory.csv)、catalog.json、mapping.json、comparison.json 和 aliases.json 是迁移前存档，不代表当前已接通的来源。

## P1 · 美联储研究数据包

网站构建读取 api/v1/fed/package.json 的版本、记者会日期、数量和逐文件校验值。history/meetings.json 为会议索引，history/docs/{结束日}.json 按 texts.statement 与 texts.minutes 区分已收录材料，可能只有摘录。summaries.json、statementTranslations.json、notes.json 为编辑资料。press.json 仅对应 2026-12-09 的中英对照，换届次须同步调整网站日期与校验。officials.json 保存讲话与各渠道状态。

首次从公开站点迁移存档。定时任务从 FRED、纽约联储、美联储理事会和地区联储等采集，另有媒体采访。运行顺序见 .github/workflows/refresh.yml。fed/public/data 指向 api/v1/fed/history。sources.json 记录市场图表来源与日期，末位数字为序列下标。retained 表示沿用旧值，archive 表示存档。DXY 暂无自动更新。预期从 expectations.json 合并，不读取个人笔记。手工译文、摘要和新记者会需要另行更新。修改编辑资料后运行 python3 fed_export.py --offline 重建校验清单。

## P2 更新

本地运行 python3 sync_quotes.py 只追加完整的三项 EFFR 预期和美元指数日报观测。已有日期保留，数值更正需要人工核实。DXY 尝试 Yahoo DX-Y.NYB 日线，缺失时使用日报记录日。历史纪要每次最多回补 12 个历史 HTML 链接，失败延后七天重试。

新记者会 PDF 经日期与页数检查后进入 api/v1/content/pending_press.json。译文通过核对后，配套更新 fed/press.json 与 fed/conference.json（均在 api/v1 下），保留上一版归档。cuts 为正文段落起止边界，exchanges 每组三个下标依次表示串场开始、问题开始、回答开始，均从零开始。执行 python3 fed_export.py --offline 和校验再提交。网站按元数据切换会议和纪要。

## 更新频率
每天 UTC 00:37 全量更新，其余三个时段只收集内容和处理新报价。手工触发可全量刷新。网站每四小时比较清单哈希，有变化才构建。Mac 的 daily.py 由 LaunchAgent 每天 10:30 调用，临时克隆后只提交白名单数据。只有新记者会进入队列才运行 Codex 翻译，失败保留上次版本，后续可重试。
