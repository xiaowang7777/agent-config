# 数据获取流程

2026-10-20已进行真实取数与故障修复。先使用 [已验证备用路线](fallbacks.md) 和附带脚本；下表保留AKShare函数作为发现与兼容入口，不保证SDK默认参数可用。每次仍核对版本、返回字段、数据日期与覆盖；不能把一次成功当作未来可用性保证。

## 1. 获取顺序与可用性

1. 确定复盘日D与截止时间T，读取交易所交易日安排或行情服务日历；可用 `ak.tool_trade_date_hist_sina()` 辅助，校验其覆盖到D，未来日历以交易所安排为准。
2. 发现本地可用运行环境和AKShare版本。优先已有环境；缺依赖可在任务工作目录建隔离环境，不改用户全局Python。API密钥从既有配置读取，不回显；没有权限不伪造密钥或替用户付费。
3. 先取行情/资金排名/异动/人气快照，核对数据日期；再对候选取历史、成分股和公告，避免全市场逐股无差别调用。
4. 读取实际列名与少量样本后明确字段别名和单位，缓存同一次运行结果。接口空表、超时或字段漂移不能当作无异动/零流量。
5. 每个来源最多初次请求加2次短暂退避重试；仍失败则换同口径网页/已有授权源。备用仍不可得就继续可完成部分，在报告显式降级。不可绕过登录、验证码或访问限制。

优先级：交易所/公司/基金及指数发行方的官方披露用于事实和规则；行情商自身页面或已有授权API用于行情；AKShare是取数工具，供应商仍要写东方财富/新浪等。两个封装同一上游的接口不算独立交叉验证。

## 2. A股股票与板块接口

[AKShare股票文档](https://akshare.akfamily.xyz/data/stock/stock.html)、[指数文档](https://akshare.akfamily.xyz/data/index/index.html)。以下 `ak` 表示 `import akshare as ak`；示例中的名称/代码只演示接口，运行时从本日字典与候选发现，不预设主线。

| 数据 | 调用方式 | 处理 |
|---|---|---|
| 全市场快照 | `ak.stock_zh_a_spot_em()` | 代码、价格、成交额、量比、换手率、流通市值；记录沪深京实际覆盖 |
| 盘口异动 | `ak.stock_changes_em(symbol="大笔买入")` | 按类型逐一抓取；最近交易日，不支持历史日期 |
| 板块资金榜 | `ak.stock_sector_fund_flow_rank(indicator="今日", sector_type="行业资金流")` | 今日/5日/10日；行业资金流/概念资金流分别取 |
| 个股资金榜 | `ak.stock_individual_fund_flow_rank(indicator="今日")` | 今日/3日/5日/10日；与候选按代码关联 |
| 个股资金历史 | `ak.stock_individual_fund_flow(stock="600094", market="sh")` | market取sh/sz/bj，按交易所映射，按日期截断到D；实际覆盖有限 |
| 板块资金历史 | `ak.stock_sector_fund_flow_hist(symbol="汽车服务")` / `ak.stock_concept_fund_flow_hist(symbol="数据要素")` | 分别行业/概念，检查实际历史长度，按日期截断 |
| 板块名称字典 | `ak.stock_board_industry_name_em()` / `ak.stock_board_concept_name_em()` | 建名称、BK代码映射 |
| 成分股 | `ak.stock_board_industry_cons_em(symbol="小金属")` / `ak.stock_board_concept_cons_em(symbol="绿色电力")` | 当前成分；不支持历史日期 |
| 个股日K | `ak.stock_zh_a_hist(symbol="600094", period="daily", start_date="20260101", end_date="20261020", adjust="qfq")` | 日期运行时生成，取至少120根，预留交易日/节假日空间 |
| 行业日K | `ak.stock_board_industry_hist_em(symbol="小金属", start_date="20260101", end_date="20261020", period="日k", adjust="")` | 行业period使用中文“日k” |
| 概念日K | `ak.stock_board_concept_hist_em(symbol="绿色电力", start_date="20260101", end_date="20261020", period="daily", adjust="")` | 概念period使用英文“daily” |
| 人气榜 | `ak.stock_hot_rank_em()` | 当前全市场前100；代码可能带SH/SZ前缀 |
| 指数日K | `ak.stock_zh_index_daily_em(symbol="sh000001", start_date="20260101", end_date="20261020")` | 指数代码从指数列表核对；不要套用股票代码参数 |

### 盘口事件处理

依照当次文档列举的可用类型抓取；已核对的类型为：火箭发射、快速反弹、大笔买入、封涨停板、打开跌停板、有大买盘、竞价上涨、高开5日线、向上缺口、60日新高、60日大幅上涨、加速下跌、高台跳水、大笔卖出、封跌停板、打开涨停板、有大卖盘、竞价下跌、低开5日线、向下缺口、60日新低、60日大幅下跌。

每类响应补上本次核实的数据日期。返回字段“板块”实际表示异动类型，不是行业归属。“相关信息”因类型改变含义/单位，未核实映射前保留原文，不自行拆解成金额。事件日志的“大笔买入”不等同于真实机构买入。

参考网页：[东方财富盘口异动](https://quote.eastmoney.com/changes/)。网页和AKShare同源，不当作双源确认。

### 资金、单位与排序

- 列名可能漂移：板块文档“主力净流入-净额”与源码“今日主力净流入-净额”等存在差异。对今日/5日/10日分别建立明确别名映射；若多个别名同时出现，先核对含义，不能猜列序或自动取第一列。映射失败即标记字段不可用。[官方资金源码](https://raw.githubusercontent.com/akfamily/akshare/main/akshare/stock/stock_fund_em.py)
- 将数值字符串中的逗号、中文“万/亿”和百分号解析成明确单位；`-`、空串等转缺失。保留原文和转换后值。部分资金字段文档单位写“-”，必须再核实供应商页面/源码后才转成亿元；无法核实则写源单位待核实，不据此跨源排名。
- 全市场快照中成交量通常为手、成交额/市值为元；各接口逐项核对，不把个股资金、分钟成交量和期货成交量按同一单位处理。
- 正值净额降序取流入TOP10，负值净额升序取流出TOP10；流出表保留负号。不是全榜头尾各10个。不足10个标实际数量。5日/10日榜是对应累计量，不能与今日相加。
- 以六位股票代码加交易所作键，保留前导零，移除SH/SZ/BJ前缀后保留市场字段。行情、资金、人气、成分股没有匹配上时保留缺失并报覆盖率。
- 当前人气前100无某股只说明未上榜；不能视为热度0或板块全量排名。板块无上榜股时用另一可核实热度来源，或标人气未确认，以活跃度代理补充。
- SDK板块异动返回的“最频繁个股买卖方向”不可直接使用：AKShare1.19.1曾把原始 `ms.m`（市场）误作买卖方向；应按 `ms.t` 的已核验事件类型解码，未知类型保留原码。`m=0,t=8194`的真实记录是深市大笔卖出，不能写成买入。

### 历史复盘与复权

“今日”、当前人气、当前成分与最近交易日异动不能用于历史D。历史D优先本地当日存档或明确支持该日的已授权数据。个股日K/资金历史可按日期截断；历史板块成员关系、热度、事件不可得时保留缺口，不用今天排名代替。

以统一复权价格分析形态；执行时前复权序列会随后续分红重算，历史重放优先当时存档或以D为基准的点时复权。报关键价时注明复权类型，若要给当前可比较价位，另列未复权/可比价格，不能混在同一趋势序列。

### 行情补充与公司信息

- 分钟量价可用 [Tushare实时分钟rt_min](https://tushare.pro/document/2?doc_id=374) 与 [历史分钟stk_mins](https://tushare.pro/document/2?doc_id=370)，均需核对独立权限；分钟OHLCV适合快速涨跌/放量，不足以还原撤单。只有已取得逐笔委托/撤单数据才判断撤单行为。
- 公司状态优先 [上交所公告](https://www.sse.com.cn/disclosure/listedinfo/announcement/)、[深交所](https://www.szse.cn/)、[北交所](https://www.bse.cn/)、[巨潮资讯](https://www.cninfo.com.cn/)。按代码查最新已披露财报及近30天重大公告，必要时延伸至90天：业绩、订单、重组、回购、减持、解禁、诉讼和监管风险。按发布时间限制截至D/T；没有查到不等于确认不存在。
- 市场情绪用同一时点快照统计有效交易股票的涨/跌/平家数，和指数历史成交额对比；涨停、跌停、炸板、连板可补充同日可靠池数据，按股票适用的涨跌幅制度/无涨跌幅状态核对，不能以统一10%阈值统计所有市场。

## 3. 黄金与原油

[AKShare期货官方文档](https://akshare.akfamily.xyz/data/futures/futures.html)。用交易所/供应商官方页面复核品种、单位、合约及延迟。接口仅返回最新时，不因存在时间字段就假定行情无延迟。

| 目的 | 获取路径 |
|---|---|
| 发现外盘品种 | `ak.futures_hq_subscribe_exchange_symbol()` |
| 外盘快照 | `ak.futures_foreign_commodity_realtime(symbol=["GC", "CL", "OIL"])`；GC黄金、CL原油、OIL布伦特，运行时复核映射 |
| 外盘历史 | `ak.futures_global_spot_em()` 发现代码，再 `ak.futures_global_hist_em(symbol="实际代码")`；或核对 `ak.futures_foreign_hist(symbol="GC")` 的品种/历史口径 |
| 国内交易所日行情 | `ak.get_futures_daily(start_date="YYYYMMDD", end_date="YYYYMMDD", market="SHFE")` 筛AU；同接口 `market="INE"` 筛SC |
| 国内连续日线补充 | `ak.futures_main_sina(symbol="AU0", start_date="YYYYMMDD", end_date="YYYYMMDD")`，SC0同理 |

主力选择采用D交易日该品种**未到期具体合约的持仓量最大者**，并参考成交量；明确这是本报告的主力定义，若供应商另有主连口径分开列。先过滤汇总/连续/小计记录；最大持仓并列时按成交量、再近月顺序择一并注明。最新快照尽量查询已确认合约；只能取得品种行情时写“具体月份未确认”，不能冠以已确认主力。

历史趋势优先同一明确合约的可比价格；连续序列记录拼接/复权方式并检查换月，不能将换月价差解释为需求骤变。日变动明确较前收盘还是前结算，5/20日使用相同序列、报价类型及有效交易日。

官方核对入口：

- [CME黄金规格](https://www.cmegroup.com/content/dam/cmegroup/market-regulation/files/gold-futures-and-options-fact-card.pdf)：美元/金衡盎司；XAU现货不能冒充GC期货。
- [CME WTI](https://www.cmegroup.com/markets/energy/crude-oil/light-sweet-crude.contractSpecs.html)、[ICE Brent](https://www.ice.com/products/219/Brent-Crude-Futures)：美元/桶；核对月份与展示延迟。
- [上期所](https://www.shfe.com.cn/)、[上海国际能源交易中心](https://www.ine.cn/)：AU元/克、SC元/桶；查当日合约与交易安排。SC报价与海外口径还受汇率、税费、品质和交割条件影响。
- [期货交易时间](https://www.shfe.cn/services/calenderandholidays/tradinghours/)：夜盘交易日按交易所定义，不能简单用自然日分组，节前及临时安排另查。

## 4. 美股相关板块与A股权重

1. 用主线产业链匹配美股行业指数或ETF，先到发行商核对成分/行业范围。例：[XLK](https://www.ssga.com/us/en/individual/etfs/state-street-technology-select-sector-spdr-etf-xlk)为科技行业，[SOXX](https://www.ishares.com/us/products/239705/ishares-phlx-semiconductor-etf)或[SMH](https://www.vaneck.com/us/en/investments/semiconductor-etf-smh/)是半导体；不可把科技ETF直接当纯半导体。其他主线按当次实际匹配，不预设唯一映射。
2. 基准可取 `ak.index_us_stock_sina(symbol=".INX")`（标普500）、`.NDX`（纳指100），见AKShare指数文档。行业ETF日线用已有授权行情API或发行方历史下载；可选 [Alpha Vantage](https://www.alphavantage.co/documentation/) `SYMBOL_SEARCH` 查代码，`TIME_SERIES_DAILY` 取日线（需要用户已有密钥，受权限/频率限制）。拆股/分红须统一调整，不混用原始/调整/总回报价格。
3. 只使用截止时间前已完成的美股交易日，标当地交易日和北京时间。历史复盘核对美国夏令时、节假日，不机械减一天。
4. 权重用 [中证指数](https://www.csindex.com.cn/) 等对应指数官方成分/权重文件，核对指数代码与生效日；[沪深300编制方案](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000300_Index_Methodology_cn.pdf)解释自由流通调整边界。未取得正式权重不按总市值伪造。

## 5. 跨市场资金补充

按本次可得性补齐，不将这些项目变成报告无法完成的硬依赖：

- ETF：基金管理人/交易所已披露份额、NAV、净申赎，记录发布滞后，区分宽基/行业/商品ETF。
- 两融：交易所日统计，保留融资余额、买入和偿还的口径与日期，更新晚则写最新已披露交易日。
- 跨境：先核对 [上交所互联互通披露通知](https://www.sse.com.cn/aboutus/mediacenter/hotandd/c/c_20240412_10753188.shtml) 与当次最新规则。2024年调整后的北向成交总额/季度持仓不能变成当日净买入；旧接口即使返回数值，也需核查数据日期和估算方法。缺失写未公开可得，不从额度余额反推。南向与北向分开。
- 美元/人民币、美国实际利率可作解释金油和风险偏好的背景，使用有时间戳的官方/行情商数据；无法取得时列为待验证因素，不编造涨跌。

## 6. 原始存档与最小证据集

建议在任务工作目录按D保存：`raw/` 原始响应、`normalized/` 统一字段表，以及一份数据清单。清单记录类别、来源URL、API及参数、版本、抓取时间、数据日期/时区、单位与换算、覆盖率、失败及降级原因；不含密钥。

最小可交付集：D的有效异动或明确缺失、同口径板块资金正负排名、主要候选的资金与K线、可验证的金油报价及时间。某类缺失时仍输出模板，但相应结论降为待确认；如果所有核心A股数据都不可得，输出缺口和获取结果，不假装完成当日复盘。
