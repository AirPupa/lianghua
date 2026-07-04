"""SQLite 数据库模块 - 量化交易持仓与信号管理

表结构:
  holdings      - 持仓表(当前open + 历史closed)
  daily_signals - 每日信号检测记录
  stock_pool    - 选股结果池

用法:
  python db.py              # 初始化数据库
  import db; db.add_holding(...)  # 编程调用
"""
import sqlite3
import os
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).parent / "trade.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS holdings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    name TEXT NOT NULL,
    buy_price REAL,
    buy_date TEXT,
    lots INTEGER,
    shares INTEGER,
    cost REAL,
    signal_type TEXT,
    sell_rule TEXT,
    stop_loss_pct REAL DEFAULT -8.0,
    status TEXT DEFAULT 'open',
    note TEXT,
    created_at TEXT,
    closed_at TEXT,
    close_price REAL,
    close_pnl REAL
);

CREATE TABLE IF NOT EXISTS daily_signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    check_date TEXT NOT NULL,
    holding_id INTEGER,
    code TEXT,
    name TEXT,
    price REAL,
    pnl_pct REAL,
    ma_bull INTEGER,
    ma_death_cross INTEGER,
    macd_golden INTEGER,
    macd_death INTEGER,
    below_boll_mid INTEGER,
    red_shrink INTEGER,
    sell_signals TEXT,
    action TEXT,
    FOREIGN KEY (holding_id) REFERENCES holdings(id)
);

CREATE TABLE IF NOT EXISTS stock_pool (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pick_date TEXT NOT NULL,
    code TEXT,
    name TEXT,
    signal_type TEXT,
    score REAL,
    capital_flow REAL,
    priority INTEGER,
    budget REAL,
    status TEXT DEFAULT 'pending',
    note TEXT,
    created_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_holdings_status ON holdings(status);
CREATE INDEX IF NOT EXISTS idx_signals_date ON daily_signals(check_date);
CREATE INDEX IF NOT EXISTS idx_pool_date ON stock_pool(pick_date);
"""


def get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    conn = get_conn()
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def add_holding(code, name, buy_price=None, buy_date=None, lots=None,
                signal_type=None, sell_rule=None, note=None) -> int:
    shares = (lots or 0) * 100
    cost = buy_price * shares if buy_price and shares else None
    conn = get_conn()
    cur = conn.execute(
        """INSERT INTO holdings
           (code,name,buy_price,buy_date,lots,shares,cost,signal_type,sell_rule,note,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (code, name, buy_price, buy_date, lots, shares, cost,
         signal_type, sell_rule, note, datetime.now().isoformat())
    )
    conn.commit()
    hid = cur.lastrowid
    conn.close()
    return hid


def list_holdings(status='open') -> list[dict]:
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM holdings WHERE status=? ORDER BY id", (status,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_holding_by_code(code, status='open') -> dict | None:
    conn = get_conn()
    row = conn.execute(
        "SELECT * FROM holdings WHERE code=? AND status=?", (code, status)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_holding_by_id(holding_id) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM holdings WHERE id=?", (holding_id,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_holding(holding_id, **fields) -> None:
    if not fields:
        return
    conn = get_conn()
    sets = ", ".join(f"{k}=?" for k in fields)
    vals = list(fields.values()) + [holding_id]
    conn.execute(f"UPDATE holdings SET {sets} WHERE id=?", vals)
    conn.commit()
    conn.close()


def close_holding(holding_id, close_price, close_date=None) -> None:
    h = get_holding_by_id(holding_id)
    if not h:
        return
    close_date = close_date or datetime.now().strftime("%Y-%m-%d")
    shares = h['shares'] or 0
    cost = h['cost'] or 0
    pnl = (close_price * shares) - cost if cost else None
    update_holding(holding_id, status='closed', closed_at=close_date,
                   close_price=close_price, close_pnl=pnl)


def add_daily_signal(check_date, holding_id, code, name, price, pnl_pct,
                     ma_bull, ma_death_cross, macd_golden, macd_death,
                     below_boll_mid, red_shrink, sell_signals, action) -> None:
    conn = get_conn()
    conn.execute(
        """INSERT INTO daily_signals
           (check_date,holding_id,code,name,price,pnl_pct,ma_bull,ma_death_cross,
            macd_golden,macd_death,below_boll_mid,red_shrink,sell_signals,action)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (check_date, holding_id, code, name, price, pnl_pct,
         int(ma_bull), int(ma_death_cross), int(macd_golden), int(macd_death),
         int(below_boll_mid), int(red_shrink), sell_signals, action)
    )
    conn.commit()
    conn.close()


def add_stock_pick(pick_date, code, name, signal_type, score=None,
                   capital_flow=None, priority=None, budget=None, note=None) -> None:
    conn = get_conn()
    conn.execute(
        """INSERT INTO stock_pool
           (pick_date,code,name,signal_type,score,capital_flow,priority,budget,note,created_at)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (pick_date, code, name, signal_type, score, capital_flow, priority,
         budget, note, datetime.now().isoformat())
    )
    conn.commit()
    conn.close()


def list_stock_picks(pick_date=None, status='pending') -> list[dict]:
    conn = get_conn()
    if pick_date:
        rows = conn.execute(
            "SELECT * FROM stock_pool WHERE pick_date=? AND status=? ORDER BY priority",
            (pick_date, status)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM stock_pool WHERE status=? ORDER BY pick_date DESC, priority",
            (status,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_signal_history(code=None, limit=30) -> list[dict]:
    conn = get_conn()
    if code:
        rows = conn.execute(
            "SELECT * FROM daily_signals WHERE code=? ORDER BY check_date DESC LIMIT ?",
            (code, limit)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM daily_signals ORDER BY check_date DESC LIMIT ?",
            (limit,)
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


if __name__ == "__main__":
    init_db()
    print(f"数据库已初始化: {DB_PATH}")
    # 打印表统计
    conn = get_conn()
    for t in ['holdings', 'daily_signals', 'stock_pool']:
        cnt = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
        print(f"  {t}: {cnt} 条")
    conn.close()
