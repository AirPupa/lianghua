"""海龟信号策略（A股多头专用版）

原策略: vnpy_ctastrategy/strategies/turtle_signal_strategy.py
改造点:
- pos==0 时删除 send_short_orders（不再开空）
- pos<0 空头分支删除
- 继承 AShareTemplate：T+1、禁做空
- send_buy_orders 保留金字塔加仓逻辑（资金不足由引擎自动拒单）
"""
from vnpy_ctastrategy import (
    CtaTemplate,
    BarGenerator,
    ArrayManager,
    Direction,
    BarData,
    TradeData,
)

from .base import AShareTemplate


class TurtleSignalAShare(AShareTemplate):
    """海龟信号（A股多头）"""

    author = "A股适配·海龟信号"

    entry_window: int = 20
    exit_window: int = 10
    atr_window: int = 20
    fixed_size: int = 1

    entry_up: float = 0
    entry_down: float = 0
    exit_up: float = 0
    exit_down: float = 0
    atr_value: float = 0
    long_entry: float = 0
    long_stop: float = 0

    parameters = ["entry_window", "exit_window", "atr_window", "fixed_size"]
    variables = ["entry_up", "entry_down", "exit_up", "exit_down", "atr_value"]

    def on_init(self) -> None:
        self.write_log("策略初始化")
        self.bg = BarGenerator(self.on_bar)
        self.am = ArrayManager()
        self.load_bar(20)

    def on_start(self) -> None:
        self.write_log("策略启动")
        self.put_event()

    def on_stop(self) -> None:
        self.write_log("策略停止")
        self.put_event()

    def on_bar(self, bar: BarData) -> None:
        super().on_bar(bar)
        self.cancel_all()

        self.am.update_bar(bar)
        if not self.am.inited:
            return

        if not self.pos:
            self.entry_up, self.entry_down = self.am.donchian(self.entry_window)

        self.exit_up, self.exit_down = self.am.donchian(self.exit_window)

        if not self.pos:
            self.atr_value = self.am.atr(self.atr_window)
            self.long_entry = 0
            self.long_stop = 0
            self.send_buy_orders(self.entry_up)
        elif self.pos > 0:
            self.send_buy_orders(self.entry_up)
            sell_price = max(self.long_stop, self.exit_down)
            self.sell(sell_price, abs(self.pos), True)

        self.put_event()

    def on_trade(self, trade: TradeData) -> None:
        if trade.direction == Direction.LONG:
            self.long_entry = trade.price
            self.long_stop = self.long_entry - 2 * self.atr_value
        self.put_event()

    def send_buy_orders(self, price: float) -> None:
        """金字塔加仓：最多 4 单（资金不足由引擎拒单）"""
        t = self.pos / self.fixed_size
        if t < 1:
            self.buy(price, self.fixed_size, True)
        if t < 2:
            self.buy(price + self.atr_value * 0.5, self.fixed_size, True)
        if t < 3:
            self.buy(price + self.atr_value, self.fixed_size, True)
        if t < 4:
            self.buy(price + self.atr_value * 1.5, self.fixed_size, True)
