"""持仓管理 CLI - 管理你的真实持仓

用法:
  python hold_manager.py init                                     # 初始化数据库
  python hold_manager.py add sh601677 明泰铝业 --price 15.5 --lots 100 --date 2026-06-15 --signal MACD金叉
  python hold_manager.py list                                     # 查看当前持仓
  python hold_manager.py update sh601677 --price 15.5             # 更新买入价
  python hold_manager.py update sh601677 --lots 150               # 更新手数
  python hold_manager.py close sh601677 --price 16.0              # 平仓(卖出)
  python hold_manager.py history                                  # 查看历史(已平仓)
"""
import sys
import os
import argparse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db


def cmd_init(args):
    db.init_db()
    print(f"数据库已初始化: {db.DB_PATH}")


def cmd_add(args):
    sell_rule_map = {
        "MACD": "MACD死叉卖出",
        "均线": "5日下穿20日均线卖出",
        "布林": "跌破布林中轨卖出",
    }
    sell_rule = args.sell_rule
    if not sell_rule and args.signal:
        for k, v in sell_rule_map.items():
            if k in args.signal:
                sell_rule = v
                break
    if not sell_rule:
        sell_rule = "MACD死叉 或 均线死叉"

    hid = db.add_holding(
        code=args.code, name=args.name,
        buy_price=args.price, buy_date=args.date, lots=args.lots,
        signal_type=args.signal, sell_rule=sell_rule, note=args.note
    )
    shares = (args.lots or 0) * 100
    print(f"[OK] 已添加持仓 #{hid}: {args.name}({args.code})")
    if args.price and args.lots:
        print(f"     买入价:{args.price}  手数:{args.lots}  股数:{shares}  成本:{args.price*shares:.2f}")
        print(f"     止损价:{args.price*0.92:.2f} (亏8%)")
    else:
        miss = []
        if not args.price:
            miss.append("买入价")
        if not args.lots:
            miss.append("手数")
        print(f"     [!] 缺少 {' + '.join(miss)}，请补充: python hold_manager.py update {args.code} --price <价> --lots <手>")


def cmd_list(args):
    holdings = db.list_holdings('open')
    if not holdings:
        print("当前无持仓")
        return
    print(f"当前持仓 ({len(holdings)} 只)")
    print(f"{'ID':>3} {'代码':10} {'名称':8} {'买入价':>8} {'买入日':12} {'手数':>6} {'成本':>12} {'信号':10} {'卖出规则'}")
    print("-" * 110)
    for h in holdings:
        bp = f"{h['buy_price']:.2f}" if h['buy_price'] else '未填'
        bd = h['buy_date'] or '未填'
        lt = str(h['lots']) if h['lots'] else '未填'
        cost = f"{h['cost']:.2f}" if h['cost'] else '0'
        print(f"{h['id']:>3} {h['code']:10} {h['name']:8} {bp:>8} {bd:12} {lt:>6} {cost:>12} {h['signal_type'] or '未填':10} {h['sell_rule'] or '未填'}")


def cmd_update(args):
    h = db.get_holding_by_code(args.code)
    if not h:
        print(f"[!] 未找到持仓: {args.code}")
        return
    fields = {}
    if args.price is not None:
        fields['buy_price'] = args.price
        lots = h['lots'] or 0
        if lots:
            fields['cost'] = args.price * lots * 100
    if args.lots is not None:
        fields['lots'] = args.lots
        fields['shares'] = args.lots * 100
        bp = h['buy_price'] or args.price
        if bp:
            fields['cost'] = bp * args.lots * 100
    if args.date is not None:
        fields['buy_date'] = args.date
    if args.note is not None:
        fields['note'] = args.note
    if fields:
        db.update_holding(h['id'], **fields)
        print(f"[OK] 已更新 {h['name']}({args.code}): {fields}")
    else:
        print("[!] 未指定更新字段")


def cmd_close(args):
    h = db.get_holding_by_code(args.code)
    if not h:
        print(f"[!] 未找到持仓: {args.code}")
        return
    db.close_holding(h['id'], args.price, args.date)
    shares = h['shares'] or 0
    cost = h['cost'] or 0
    pnl = args.price * shares - cost if cost else 0
    pnl_pct = (pnl / cost * 100) if cost else 0
    print(f"[OK] 已平仓 {h['name']}({args.code})")
    print(f"     卖出价:{args.price}  股数:{shares}  盈亏:{pnl:+,.2f}({pnl_pct:+.1f}%)")


def cmd_history(args):
    holdings = db.list_holdings('closed')
    if not holdings:
        print("无历史持仓")
        return
    print(f"历史持仓 ({len(holdings)} 只)")
    print(f"{'ID':>3} {'代码':10} {'名称':8} {'买入价':>8} {'卖出价':>8} {'盈亏':>12} {'买入日':12} {'卖出日':12}")
    print("-" * 90)
    for h in holdings:
        bp = f"{h['buy_price']:.2f}" if h['buy_price'] else '—'
        cp = f"{h['close_price']:.2f}" if h['close_price'] else '—'
        pnl = f"{h['close_pnl']:+,.2f}" if h['close_pnl'] else '—'
        print(f"{h['id']:>3} {h['code']:10} {h['name']:8} {bp:>8} {cp:>8} {pnl:>12} {h['buy_date'] or '—':12} {h['closed_at'] or '—':12}")


def main():
    parser = argparse.ArgumentParser(description="持仓管理")
    sub = parser.add_subparsers(dest='command')

    sub.add_parser('init', help='初始化数据库').set_defaults(func=cmd_init)

    p_add = sub.add_parser('add', help='添加持仓')
    p_add.add_argument('code', help='股票代码 sh601677')
    p_add.add_argument('name', help='股票名称')
    p_add.add_argument('--price', type=float, help='买入均价')
    p_add.add_argument('--lots', type=int, help='手数(100股/手)')
    p_add.add_argument('--date', help='买入日期 YYYY-MM-DD')
    p_add.add_argument('--signal', help='买入信号类型(MACD金叉/均线多头/布林突破)')
    p_add.add_argument('--sell-rule', help='卖出规则(不填按signal自动匹配)')
    p_add.add_argument('--note', help='备注')
    p_add.set_defaults(func=cmd_add)

    sub.add_parser('list', help='查看当前持仓').set_defaults(func=cmd_list)

    p_upd = sub.add_parser('update', help='更新持仓信息')
    p_upd.add_argument('code', help='股票代码')
    p_upd.add_argument('--price', type=float, help='买入价')
    p_upd.add_argument('--lots', type=int, help='手数')
    p_upd.add_argument('--date', help='买入日期')
    p_upd.add_argument('--note', help='备注')
    p_upd.set_defaults(func=cmd_update)

    p_close = sub.add_parser('close', help='平仓(卖出)')
    p_close.add_argument('code', help='股票代码')
    p_close.add_argument('--price', type=float, required=True, help='卖出价')
    p_close.add_argument('--date', help='卖出日期')
    p_close.set_defaults(func=cmd_close)

    sub.add_parser('history', help='查看历史持仓').set_defaults(func=cmd_history)

    args = parser.parse_args()
    if not args.command:
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
