"""A股普通账户策略基类

适配 A 股规则:
1. 只做多 —— short / cover 直接禁用（普通账户不能融券）
2. T+1 —— 买入当日不能卖出（记录最近买入日，当日卖出被拒）
3. 100 股整数倍 —— 由 fixed_size(手数) + 引擎 size=100(股/手) 自然保证

说明:
- T+1 按"下单日"近似记录；停止单可能当日下、次日成交，此处按下单日判断，
  对 1 万试水的单票一次性买卖场景足够严谨。
- short/cover 在子类中若误调用，基类返回空列表，不会发单。
"""
from datetime import date

from vnpy_ctastrategy import CtaTemplate


class AShareTemplate(CtaTemplate):
    """A股普通账户策略基类：只做多 + T+1"""

    author: str = "A股适配"

    # 当前 bar 的交易日（on_bar 时刷新）
    today: date = None
    # 最近一次买入的交易日，用于 T+1 判断
    last_buy_date: date = None

    variables: list = ["last_buy_date"]

    def on_bar(self, bar) -> None:
        """子类 on_bar 必须先 super().on_bar(bar) 以刷新 today。"""
        self.today = bar.datetime.date()

    def buy(self, price, volume, stop=False, lock=False, net=False):
        """买入开多：成交则记录买入日（供 T+1 判断）。"""
        vt_orderids = super().buy(price, volume, stop, lock, net)
        if vt_orderids:
            self.last_buy_date = self.today
        return vt_orderids

    def sell(self, price, volume, stop=False, lock=False, net=False):
        """卖出平多：T+1 检查，买入当日不能卖。"""
        if self.last_buy_date is not None and self.last_buy_date == self.today:
            return []
        return super().sell(price, volume, stop, lock, net)

    def short(self, *args, **kwargs):
        """A股普通账户不能做空，禁用。"""
        return []

    def cover(self, *args, **kwargs):
        """无空头仓位，禁用。"""
        return []
