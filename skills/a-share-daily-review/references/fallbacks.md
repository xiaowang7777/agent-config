# 实测备用路线与验收

以下于2026-10-20实际请求验证。普通公开参数、每源最多3次有界重试；不依赖登录、不改第三方库。不因某代码成功宣称全部可用，不无限变换主机或随机参数规避访问限制。

## 可执行入口

先运行 `python scripts/review_data.py --help` 与 `fetch --help`。输出放在任务工作目录。先取得覆盖D最近10个交易日的真实日历，再取本次人气和完整成员；排名后补取最终龙头逐日资金和120根日K。脚本完成资金和排名核心，公告、金油及全文分析仍按其他流程执行。`rank` 只复算已保存的真实数据，不能称新采集。阅读分项 `validation.json`，不能只看退出码或HTTP状态。

Python 3.10+，采集脚本仅依赖标准库。示例（目录、日期、代码按本次任务替换）：

```bash
python scripts/review_data.py fetch --date 2026-10-20 --out work/live-core \
  --stocks 300115 688836 920096 --boards BK1037 BK1237 BK0727 \
  --calendar-json work/calendar.json --flow-provider auto
python scripts/review_data.py fetch --date 2026-10-20 --out work/stock-fallback \
  --stocks 300115 688836 920096 --calendar-json work/calendar.json --flow-provider sina
python scripts/review_data.py rank --date 2026-10-20 \
  --members-json work/live-core/normalized/board-members.json \
  --validation-json work/live-core/validation.json --out work/rank-replay
```

`auto` 对每只股票先东财，完整性不满足才整窗切新浪；它可能形成不同股票使用不同来源的结果，不能拿这些异口径金额做组内资金排名。需要全组同口径时显式选 `sina` 或 `eastmoney`。无 `--boards` 为个股模块验收，通过不代表板块模块通过。脚本返回非零时保留错误与原始尝试，按分项继续，不改成功标志。

日历接受日期数组或AKShare导出的 `[{"trade_date":"2026-10-20T00:00:00.000"}]`；归一上海日期。空日历、缺D会在请求前失败，不能只靠工作日推断交易日。

## 个股逐日资金

### 东方财富主源

`GET https://push2his.eastmoney.com/api/qt/stock/fflow/daykline/get`

参数：`lmt=30,klt=101,secid=0.300115,fields1=f1,f2,f3,f7,fields2=f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f62,f63,f64,f65`。深/京市场0、沪1；板块使用90.BK代码，板块SDK通常fields2仅至f63，按实际响应校验。不添加无必要ut、JSONP或随机缓存参数。

klines按请求字段排序：f51日期、f52主力净元、f55大单、f56超大单。检查主力=大单+超大单；字段/行宽不符不猜列。push2delay/push2同名端点本次曾只返1日，不能当30日历史。

来源：[官方资金源码](https://raw.githubusercontent.com/akfamily/akshare/main/akshare/stock/stock_fund_em.py)、[原数据页](https://data.eastmoney.com/zjlx/detail.html)。

### 新浪独立备用

`GET https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/MoneyFlow.ssl_qsfx_zjlrqs`

参数：`page=1,num=30,sort=opendate,asc=0,daima=sz300115`；沪股sh，深股sz，北交所实测 `bj920096` 成功，不能将920代码发到sh/sz。opendate日期、r0_net主力净额元、r0_ratio原小数比例（转百分比乘100）、trade收盘、changeratio原小数涨幅（乘100）。API金额原单位由页面JS的除10000展示及成交额比例交叉核实，不能把网页显示万元套到API数值。

新浪主力为单笔>=100万元，与东财大单加超大单不同，记录独立provider/flow_definition。整只股票整个窗口只用一种来源；需要组内金额排名时统一来源。修复后21/21候选及龙头各返回30日，D及近5/10日完整。跨源方向相反就保留反证、降低置信度；不拼日、不平均。同花顺即时/5/10累计只作方向观察，不能恢复每天。供应商原始0与缺失不同；例如嘉晨大量历史0、近5日仅1日正值，虽覆盖通过，也不能称资金连续流入。

证据：[新浪页面](https://money.finance.sina.com.cn/moneyflow/)、[官方定义](https://finance.sina.com.cn/temp/guest4377.shtml)、[页面脚本](https://n.sinaimg.cn/finance/cnstock/pc/zjlx.z.js?ver=1.1)。

### 持续性验收

按真实日历对齐D最近5/10交易日，拒绝重复日期冲突、缺D、缺窗口日、非法数值、未来日期及定义混用。停牌/新股不足标明样本不足，不用更早日期凑最近5天。股票3/5日规则只从完整逐日序列计算。

## 完整成员与排名

`GET https://push2.eastmoney.com/api/qt/clist/get`

最小参数：`pn=1,pz=50,po=1,np=1,fltt=2,invt=2,fid=f3,fs=b:BK1037 f:!50`，显式指定fields，不必ut/cb/缓存参数。根据data.total翻页，检查页间total不变、代码不重复、唯一代码数等于total；缺页不算完整。

字段按键名映射：f12代码、f13市场、f14名称、f2价格、f3当日百分比涨幅、f6成交额元、f62当日主力净元、f184占比；**f109=5日涨幅，f160=10日涨幅，f164/f174=5/10日主力净元**；f124秒时间戳。f24/f25不是5/10日。

本次消费电子BK1037为99/99、自动化设备BK1237为95/95、医疗服务BK0727为54/54，均2页、所有248成员报价日期为D。长盈、锐科、迪安的5日字段与腾讯日K复算误差<0.005个百分点。人形机器人BK1184缺页，不能写305只全量。

人气可POST `https://emappdata.eastmoney.com/stockrank/getAllCurrentList`，使用页面SDK公开参数。保留前100代码/名次，即使补价接口失败也可独立使用；价格由成员行情取得。记录本次采集时间；历史复盘只能用D存档。完整成员与前100交集的最高者可确认该榜口径下板块人气代表，空交集则角色缺失，不将未上榜赋0。

线上人气只允许D为上海当天；验证恰好100条、100个唯一代码、唯一且连续1–100的整数名次。存档须带 `metadata`（同D的as_of、source、complete、expected_count=100、unique_codes=100、received_count=100、rank_min=1、rank_max=100、top100_truncated=true）和真实 `data` 数组；不能给旧榜或单条响应贴“完整榜”。

修复会话18:52取得上述3板块完整分页后，19:04以后的同参数再次连接失败；root/29主机、requests/urllib及公开延迟端点 `push2delay` 本次也失败。**不把客户端切换或未成功的延迟端点列作已修复可用源。** 可回放本次已保存、同D、可追溯的完整真实分页，明确采集时间、原始页及校验摘要；旧日期、缺页或只有精选候选时仍失败。它是存档降级，不是新联网。

`rank` 只接受标准化成员及对应覆盖证据：validation.date、coverage.as_of和成员报价日须同D；成员source=东方财富、unit=CNY yuan、资金定义为 `f62=1d, f164=5d, f174=10d main flow, CNY yuan`。ISO时间戳先换上海日期。旧raw转标准格式时保留原始页、URL、参数、采集时间与哈希，不得通过补写字段冒充未取得的数据。先验证原始total/页号/唯一代码/实际字段，再提供覆盖证据。回放输出另建目录，保护输入；`http_success=null` 表示未请求，不能当联网成功。

## 板块资金持续性

官方daykline本次BK0727、BK1184成功，BK1037、BK1237仍失败，不能把修复名称字典当成历史请求已成功。

备用为**完整固定D日成分篮子**：相加同源f62/f164/f174得当日/5/10日，前5日阶段=10日-5日；计算同阶段正流入成员比例和集中度。成员全且字段全才通过该项，标 `composition_basis=fixed_at_D`。它是当前关注组合的跨期支持，不是按历史成分回放的官方板块资金，不能生成每天或流入天数。即使当日对账吻合，也不能推定历史成分没变。官方历史可用性独立验收。

独立对照可用新浪 `MoneyFlow.ssl_bkzj_zjlrqs`，参数 `bankuai=gn_xfdz,page=1,num=30,sort=opendate,asc=0`，r0_net元。本次消费电子概念gn_xfdz、机器人gn_zjqrgn、医疗器械new_ylqx、机械new_jxhy各返回30日。它们是新浪分类，不能用医疗器械填东财医疗服务，或用机械填自动化设备。若全切新浪，同时切目录、成分和行情。

## 其他已验证备用与字段陷阱

- 个股日K：东财失败用 `ak.stock_zh_a_hist_tx(symbol="sz300115",start_date=...,end_date=...,adjust="qfq")`，按D过滤并数样本；不足120根不得误判中期已确认。北交所若SDK报 `KeyError: day`，先检查已保存响应；本次 `data.bj920096.qfqday` 实有105根，可按真实数组的date/open/close/high/low/volume解析，不能把SDK异常等同无数据，也不能猜不存在的列。
- 板块当日榜：getAllBKChanges按导航分行业/概念、核对tc；原始zjl为万元。缺项仅称样本TOP10，成员取全不意味着全市场板块榜取全。
- 板块异动方向用ms.t；ms.m是市场。AKShare1.19.1曾把m误映射方向，必须弃用其方向列。未知类型保留原码。
- 本次已文档化22类盘口事件全数请求成功，但板块原始响应另见8217–8222，未核实名义和独立明细；不能称覆盖供应商全部事件类型。
- 金油：SHFE/INE官方日行情选未到期主力月份、同合约算历史；外盘可用Yahoo明确月份GCZ26.CMX/CLZ26.NYM。NYMEX BZZ26不是ICE Brent。新浪外盘人民币换算异常列弃用，连续主连换月跳变不能算真实涨跌。
- 同花顺方向净额与主力口径不同。JS/HTML未得有效表格、网页缓存旧日期都不算本日成功。

分项报告股票逐日来源/覆盖、板块官方历史、完整固定篮子、全成员角色排名、龙头价格样本与公告、板块榜覆盖及商品合约时点。数据齐全但趋势分歧属于分析结果；数据没取到则仍是缺口，不能互相替代。
