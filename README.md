# 量化交易决策引擎 (LiangHua Quant)

基于 vnpy + akshare + westock-tool 的 A 股短中线趋势交易决策系统。

## 核心功能

- **持仓决策**：自动判定 HOLD / SELL / WATCH（满足任意2条卖出条件即SELL）
- **全市场选股**：扫描沪深全市场14个策略源（突破类7个 + 仙人指路/回踩类7个）
- **赔率模型**：每笔交易计算 收益/风险比，≥2.5强买 / 1.8~2.5可买 / <1.8放弃
- **双价格买点**：每只候选股输出 A突破买点 + B回踩买点 + 止损价
- **严格JSON输出**：符合预设 Schema，便于程序对接

## 项目结构

```
lianghuajiaoyi/
├── quant_trade/              # 核心代码
│   ├── decision_engine.py    # 决策引擎核心
│   ├── run_engine.py         # 运行入口
│   ├── indicators.py         # 技术指标计算（MA/MACD/布林/量比）
│   ├── db.py                 # 持仓数据库（SQLite）
│   ├── trade_planner.py      # 交易计划生成
│   ├── hold_check.py         # 持仓检查
│   ├── buy_point.py          # 买点计算
│   ├── data_importer.py      # akshare 数据导入
│   └── backtest_runner.py    # vnpy 回测脚本
├── outputs/                  # 决策报告输出
│   ├── decision_YYYY-MM-DD.json   # 严格Schema JSON
│   ├── decision_YYYY-MM-DD.html   # 可视化报告
│   └── trade_plan_YYYY-MM-DD.md   # 交易执行清单
└── README.md
```

## 决策规则

### 持仓决策（HOLD / SELL / WATCH）

卖出条件（满足任意2条 → SELL）：
1. MACD 死叉
2. 跌破 MA20
3. 跌破布林中轨
4. 亏损 > -8%
5. 趋势结构破坏（高点降低）

- 触发 1 条 → WATCH
- 0 条 + 健康信号（多头/金叉/站稳MA20）→ HOLD

### 候选股决策（BUY / SKIP）

**策略A 突破买入**：放量突破前高 / MA20 / MA60 / 布林上轨
- 确认：量比 > 1.2 且 5日涨幅 < 15%

**策略B 仙人指路（回踩）**：上升趋势未破 + 回踩MA5/10/20 + 缩量
- 确认：不破前低 + MACD 多头

### 赔率模型

```
赔率 = 预期收益 / 最大风险
止损 = -3%固定 或 跌破MA20/布林中轨（取较近保守）

赔率 ≥ 2.5  → 强买 (BUY)
赔率 1.8~2.5 → 可买 (BUY)
赔率 < 1.8  → 放弃 (SKIP)
```

## 使用方法

### 环境准备

```bash
# Python 3.13+
# 安装 vnpy 及策略包（第三方库，需单独安装）
pip install vnpy vnpy-ctastrategy vnpy-ctabacktester akshare
```

### 运行决策引擎

```bash
cd quant_trade

# Windows 需 UTF-8 编码（¥符号）
set PYTHONIOENCODING=utf-8

# 默认：从DB读持仓 + 扫描全沪深市场
python run_engine.py

# 只扫突破类策略（更快）
python run_engine.py --scan-strategies breakout

# 仅持仓决策，不扫描候选
python run_engine.py --no-scan

# 自定义持仓/候选
python run_engine.py --portfolio pos.json --universe cand.json --no-scan

# 仅输出JSON
python run_engine.py --json-only --pretty
```

### 持仓管理

```python
import db
db.init_db()

# 新增持仓
db.add_holding('sh600999', '招商证券', 21.82, 1000, 'MACD金叉')

# 关闭持仓（卖出后）
db.close_holding('sh601677', 15.78, '2026-07-07')

# 查看持仓
db.list_holdings('open')
```

## 输出格式

### JSON Schema

```json
{
  "holdings": [
    {
      "symbol": "sh601677",
      "action": "HOLD | SELL | WATCH",
      "reason": "触发条件说明",
      "risk_level": "low | medium | high"
    }
  ],
  "buy_candidates": [
    {
      "symbol": "sz002067",
      "strategy": "breakout | pullback",
      "buy_price_a": 4.83,
      "buy_price_b": 4.08,
      "stop_loss": 4.69,
      "expected_return": "9.9%",
      "risk_reward_ratio": 3.43,
      "decision": "BUY | SKIP"
    }
  ],
  "summary": {
    "market_bias": "bullish | neutral | bearish",
    "cash_allocation": "已用91% / 可用9%",
    "top_setup": "景兴纸业(sz002067) breakout 赔率3.43:1"
  }
}
```

## 扫描策略源（westock-tool）

### 突破类（策略A）× 7
- `boll_bt_upper` 布林上轨突破
- `boll_bt_mid` 布林中轨突破
- `rise_big_up` 跳空向上
- `ma_long_boll_bt_mid` 均线多头上轨
- `long_red_show_road` 长阳指路
- `hibiscus_out_of_water` 出水芙蓉
- `zthmq` 涨停回马枪

### 回踩类（策略B）× 7
- `xianrenzhilu` 仙人指路
- `ma_long` 均线多头发散
- `macd_golden` MACD金叉
- `macd_red_wave` MACD红波
- `kdj_golden` KDJ金叉
- `ma_stick` 均线粘连
- `major_force` 主力抢筹

## 技术栈

- **vnpy v4.4.0** — 量化交易框架（回测引擎）
- **akshare** — A股数据源
- **westock-tool** — 全市场选股策略源
- **SQLite** — 持仓数据存储

## 风险提示

本系统仅基于技术信号生成决策，不构成投资建议。投资有风险，决策需谨慎。

## License

MIT
