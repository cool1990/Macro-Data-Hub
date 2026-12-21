# Macro Data Hub

两个网站的独立宏观数据仓库。无需运行前端。每六小时从两站公开仓库读取已发布的数据，检查成功才提交。上游延迟不会被当作实时行情。现有两站仍独立运行。

- [完整目录](inventory.csv) 包括原始、计算、对照和历史版本序列，不能直接相加作为独立经济指标数。
- [公共接口目录](api/v1/catalog.json) 只发布选定子集。[对照表](aliases.json) 左侧为首选编号，右侧供校验，不保证采样频率或单位相同。
- [交叉核验](comparison.json) 只对比重叠的有效日期，原单位差值超过 0.005001 时记录。默认保留政策网站原值，2 年、10 年和利差的 API 仅在尾部补入看板同名 FRED 日值。差异保留，不取平均。
- [预期历史](api/v1/expectations.json) 每行一个报价日，按当时预计的下次会议、当年末、次年末排序。来源为政策站已发布的 ZQ 三档完整报价，非盘中即时利率。下次会议合约会滚动。实际 EFFR 使用 fred_effr，历史日利率用 dff，月均用 fedfunds。
- [ALFRED 历史版本示例](api/v1/vintages/payems_diff.json) 按 cutoff 取严格早于开会日的最后记录，period 为观测月，value 为当时值。只覆盖已整理的公开版本，无日内时刻。普通序列按观测日排列，不可替代当时版本。

## 读取

以 https://raw.githubusercontent.com/cool1990/Macro-Data-Hub/main/api/v1/ 为前缀，请求 series/unrate.json。points 为日期与数值对，null 表示缺失。同比单位为百分数，非农为千人。复现研究可用提交号替换 main。

## 完整构建

使用 Python 3.11 以上，在仓库根目录执行。两个参数分别是两个站点的本地仓库路径。

    python3 hub.py ../fed-policy-explorer ../Invest_Dashboard_V2
    python3 export.py
    python3 -m unittest

完整结果在 bundle/，默认不提交。series/ 以编号分文件，fred_ 是看板原始序列，dash_ 是按图表及固定名称映射的衍生序列，mapping.json 防止列顺序改变导致错配。看板衍生序列按观测间距估算频率，方法说明来自上游。upstream_ok=false 表示上游曾报读取异常，应核对末日。reference/ 保留路径图原始快照，不作最新报价。expectations/source_records.json 保留看板记录日、可得报价日以及旧估算和 ZQ 区别，报价日未知时留空。

## 本地补充

    python3 hub.py ../fed-policy-explorer ../Invest_Dashboard_V2 "$HOME/Obsidian/整理箱/日更"

本地只读取宏观数据表三行数值和报价日期，同日完整三档优先，缺失不补零。该模式只更新本地完整包，禁止直接导出公开 API。云端不访问个人笔记。上游的历史修订由 Git 版本保留。新增数据源应先核对单位、日期定义、来源许可和编号映射。
