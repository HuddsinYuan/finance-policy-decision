# TradingViewMCP 行情核对手册

本页的行情字段 RSI 为相对强弱指标。项目层 RSI 的定义见[递归自我改进](递归自我改进.md)。

## 周末采样

先用 `tv_search_symbols` 确认交易所、代码及证券类型。用 `tv_get_symbol_data_batch` 获取报价和状态，字段为 name、currency、close、change、RSI、update_mode。检查 missing、partial 和 warnings，返回缺失时保留上次日期，严禁补零。盘中值只用于交叉核对。批量接口的默认 RSI 不作为周 RSI 使用。

正式周线使用 `tv_get_ohlcv`，参数为 symbol、interval=1W、count=525（首次）或 5（增量），按时间升序取 t（秒）和 c（收盘价）。逐个校验交易所、币种和日期。仅上海时间周六 06:00 起至周日结束前采纳当周收盘并生成新预测，避免在美国市场收盘前使用未完成周线。周一到周五的未完成周线会被丢弃。周标签是周一的日期。休市造成的缺口保留，不制造平价周。

| 标识 | 观察范围 | 交易币种 |
|---|---|---|
| AMEX:VT | 全球股票，方向模型的样本 | USD |
| AMEX:SPY | 美国大盘 | USD |
| NASDAQ:QQQ | 纳斯达克 100 | USD |
| SSE:510300 | 沪深 300 | CNY |
| HKEX:2800 | 香港恒生指数 | HKD |
| AMEX:EWJ | 日本 | USD |
| AMEX:VGK | 欧洲 | USD |
| NASDAQ:IEF | 美国中期国债 | USD |
| AMEX:GLD | 黄金 | USD |

上述为市场观察工具。VOO、SPY 或底层基金价格不能替代银行份额净值。交易币种不代表实际汇率敞口。仅价格变化，未经股息再投资、税费或家庭资金流调整。

## 导入与复核

将各代码的周线整理为 JSON 对象。顶层键为上述完整代码，值为若干 [时间戳, 收盘价] 数组。通过标准输入提交到 `.venv/bin/python -B model.py --import`。相同周相同报价幂等，发现价格修订时整批停止，先核实拆股、复权及数据时点。执行 `.venv/bin/python -B routine.py --report` 重算滚动周报。历史评分只使用当时已经结算的周。周线落后超过一个完整发布周期时从周报比较中剔除。

## 事件验证

1. 财报前先取 get_earnings_calendar 和 get_documents，核对季度及文件，再用 get_document_view 回到原文。
2. 用 get_financial_history 检查收入、自由现金流、稀释股本和资本支出，写下会推翻判断的条件。分析师预测与公司已披露结果分列。
3. get_economic_calendar 与 get_economic_data 用于定位政策及数据发布时点。正式结论回查央行和统计机构。get_news 与 get_news_story 只用于找来源。
4. 读取行情不需要更改自选股、创建提醒或执行买卖。设备身份由连接独立确认。
