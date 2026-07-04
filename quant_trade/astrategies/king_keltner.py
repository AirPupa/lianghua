"""金肯特纳策略（A股多头专用版）

原策略: vnpy_ctastrategy/strategies/king_keltner_strategy.py
改造点:
- 删除 BarGenerator 5 分钟合成（日 K 下不触发），逻辑直接放 on_bar
- send_oco_order 改为只下买入突破单（删除空头单）
- pos<0 空头止损分支删除
- 继承 AShareTemplate：T+1、禁做空
"""
from vnpy_ctastrategy import (
    BarGenerator,
    ArrayManager,
    BarData,
)

from .base import AShareTemplate


class KingKeltnerAShare(AShareTemplate):
    """金肯特纳（A股多头）"""

    author = "A股适配·金肯特纳"

    kk_length: int = 11
    kk_dev: float = 1.6
    trailing_percent: float = 0.8
    fixed_size: int = 1

    kk_up: float = 0
    kk_down: float = 0
    intra_trade_high: float = 0
    intra_trade_low: float = 0

    parameters = ["kk_length", "kk_dev", "trailing_percent", "fixed_size"]
    variables = ["kk_up", "kk_down"]

    def on_init(self) -> None:
        self.write_log("策略初始化")
        self.bg = BarGenerator(self.on_bar)
        self.am = ArrayManager()
        self.vt_orderids: list = []
        self.load_bar(10)

    def on_start(self) -> None:
        self.write_log("策略启动")
        self.put_event()

    def on_stop(self) -> None:
        self.write_log("策略停止")
        self.put_event()

    def on_bar(self, bar: BarData) -> None:
        super().on_bar(bar)
        for orderid in self.vt_orderids:
            self.cancel_order(orderid)
        self.vt_orderids.clear()

        am = self.am
        am.update_bar(bar)
        if not am.inited:
            return

        self.kk_up, self.kk_down = am.keltner(self.kk_length, self.kk_dev)

        if self.pos == 0:
            self.intra_trade_high = bar.high_price
            self.intra_trade_low = bar.low_price
            buy_ids = self.buy(self.kk_up, self.fixed_size, True)
            self.vt_orderids.extend(buy_ids)
        elif self.pos > 0:
            self.intra_trade_high = max(self.intra_trade_high, bar.high_price)
            self.intra_trade_low = bar.low_price
            sell_ids = self.sell(
                self.intra_trade_high * (1 - self.trailing_percent / 100),
                abs(self.pos),
                True,
            )
            self.vt_orderids.extend(sell_ids)

        self.put_event()
