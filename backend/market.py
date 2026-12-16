"""Market summary + simple price alerts (read-only observer over the ledger).

Does not mutate holdings/transactions. Index/holding quotes come from Eastmoney.
"""
from __future__ import annotations

import csv
import io
import json
import logging
import os
import sqlite3
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

try:
    from .database import LOCAL_TZ
    from .holding_calculator import normalized_transaction_cash
    from .portfolio_totals import compute_portfolio_totals
    from .price_sync import fetch_eastmoney_quotes, symbol_from_secid
except ImportError:
    from database import LOCAL_TZ
    from holding_calculator import normalized_transaction_cash
    from portfolio_totals import compute_portfolio_totals
    from price_sync import fetch_eastmoney_quotes, symbol_from_secid

logger = logging.getLogger(__name__)

# Configurable watchlist of major A-share indices (explicit Eastmoney secid).
DEFAULT_INDICES = [
    {"code": "000001", "name": "上证指数", "secid": "1.000001"},
    {"code": "399001", "name": "深证成指", "secid": "0.399001"},
    {"code": "000300", "name": "沪深300", "secid": "1.000300"},
    {"code": "399006", "name": "创业板指", "secid": "0.399006"},
    {"code": "000510", "name": "中证A500", "secid": "1.000510"},
]

ALLOWED_TARGET_TYPES = {"holding", "index", "portfolio"}
ALLOWED_CONDITIONS = {"above", "below"}
# price：绝对价格；change_pct：单标的日内涨跌幅（相对昨收）%; portfolio_pnl：组合当日盈亏 %
# 后两者的 threshold 是**带符号**的（above=涨到 +2，below=跌到 −2）。
ALLOWED_RULE_TYPES = {"price", "change_pct", "portfolio_pnl"}
PORTFOLIO_RULE_CODE = "PORTFOLIO"
DEFAULT_COOLDOWN_MINUTES = 240
WATCHLIST_SETTING_KEY = "market_watchlist"
COOLDOWN_SETTING_KEY = "alert_cooldown_minutes"
# 每日推送上限：盘中 3 分钟一轮、规则又是"多个标的各一条"，没有上限会炸屏。
# 只约束定时推送，手动「立即检查」不受限。
DAILY_CAP_SETTING_KEY = "alert_daily_cap"
DEFAULT_DAILY_CAP = 10

# 百分比类规则（涨跌幅 / 组合盈亏）走**升级式**提醒，而不是时间冷却：
# 日内波动是连续量，用固定冷却会让"整个下午都跌 2%"反复推同一条消息。
#
# 基线取"该规则**今天**已推送过的极值"（below 取最小、above 取最大），
# 只有比它再恶化 escalation_pct 个百分点才再推。
#
# 为什么是"当日极值"而不是"上次推送时的值 + 时间窗"：后者要算跨日边界和时钟，
# 一旦忘了按日重置，昨天的基线会让今天整体失声（跌 3% 推过，今天要跌 4% 才响）。
# 当日极值天然按日重置，而且单调，2%/3% 的小步震荡不会再触发，
# 但 9:33 −2% → 9:36 −9% 会立刻发 —— 这正是最该第一时间知道的情况。
#
# 价格类规则保持原有时间冷却：上穿/下穿是离散事件，越过去通知一次就够了。
PCT_RULE_TYPES = {"change_pct", "portfolio_pnl"}
ESCALATION_SETTING_KEY = "alert_escalation_pct"
# 默认 2 个百分点：阈值是 ±2%，于是序列是 2% / 4% / 6% / 8% —— 自限，
# 单只标的一天最多几条，不至于把每日上限（默认 10 条）一个人吃光。
DEFAULT_ESCALATION_PCT = 2.0


def ensure_alert_tables(conn) -> None:
    conn.execute(
        """CREATE TABLE IF NOT EXISTS alert_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            target_type TEXT NOT NULL,
            code TEXT NOT NULL,
            name TEXT,
            condition TEXT NOT NULL,
            threshold REAL NOT NULL,
            enabled INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME,
            rule_type TEXT DEFAULT 'price'
        )"""
    )
    # 老库没有 rule_type：在请求路径上幂等补列，与 schema v17 迁移同义。
    rule_cols = [row[1] for row in conn.execute("PRAGMA table_info(alert_rules)").fetchall()]
    if "rule_type" not in rule_cols:
        conn.execute("ALTER TABLE alert_rules ADD COLUMN rule_type TEXT DEFAULT 'price'")
    conn.execute(
        """CREATE TABLE IF NOT EXISTS alert_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            rule_id INTEGER,
            trigger_time DATETIME,
            target_code TEXT,
            triggered_price REAL,
            threshold REAL,
            message TEXT,
            rule_type TEXT,
            value REAL
        )"""
    )
    # 老库补列（与 schema v17 迁移同义）。rule_type/value 让预警历史能区分
    # "某标的价 12.5" 与"组合当日盈亏 -1.5%"—— 光看 triggered_price 是分不出的。
    event_cols = [row[1] for row in conn.execute("PRAGMA table_info(alert_events)").fetchall()]
    for col, decl in (("rule_type", "TEXT"), ("value", "REAL")):
        if col not in event_cols:
            conn.execute(f"ALTER TABLE alert_events ADD COLUMN {col} {decl}")
    # 冷却判断按 (rule_id, id DESC) 取最新一条；事件表随每日检查增长，无索引即全表扫。
    # 老库/测试里的 legacy alert_events 可能没有 rule_id 列，缺列时跳过（不在请求路径上尝试改表）。
    alert_event_cols = [row[1] for row in conn.execute("PRAGMA table_info(alert_events)").fetchall()]
    if "rule_id" in alert_event_cols:
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_alert_events_rule_id_id ON alert_events(rule_id, id DESC)"
        )


def _row_to_dict(row) -> Dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, sqlite3.Row):
        return dict(row)
    return dict(row)


def _get_setting(conn, key: str, default: str = "") -> str:
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    except Exception:
        return default
    if not row:
        return default
    val = row["value"] if isinstance(row, sqlite3.Row) else row[0]
    return "" if val is None else str(val)


def _set_setting(conn, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO settings (key, value) VALUES (?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (key, value),
    )


def get_alert_cooldown_minutes(conn) -> int:
    raw = os.environ.get("ALERT_COOLDOWN_MINUTES") or _get_setting(
        conn, COOLDOWN_SETTING_KEY, str(DEFAULT_COOLDOWN_MINUTES)
    )
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_COOLDOWN_MINUTES



def get_alert_daily_cap(conn) -> int:
    """每日推送条数上限（0 = 不限）。只约束**定时推送**，手动检查不受限。"""
    raw = os.environ.get("ALERT_DAILY_CAP") or _get_setting(
        conn, DAILY_CAP_SETTING_KEY, str(DEFAULT_DAILY_CAP)
    )
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return DEFAULT_DAILY_CAP


def _alert_events_today(conn, now: datetime) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM alert_events WHERE date(trigger_time) = date(?)",
        (now.date().isoformat(),),
    ).fetchone()
    if row is None:
        return 0
    return int((row["n"] if isinstance(row, sqlite3.Row) else row[0]) or 0)



def get_alert_escalation_pct(conn) -> float:
    """百分比类规则的**升级步长**（个百分点）：比当日已推极值再恶化这么多才再推。"""
    raw = os.environ.get("ALERT_ESCALATION_PCT") or _get_setting(
        conn, ESCALATION_SETTING_KEY, str(DEFAULT_ESCALATION_PCT)
    )
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return DEFAULT_ESCALATION_PCT


def _today_notified_extreme(
    conn,
    rule_id: int,
    cond: str,
    rule_type: str,
    threshold: float,
    now: datetime,
) -> Optional[float]:
    """该规则**今天**已推送过的极值：below 取最小、above 取最大；没有则 None。

    按日过滤是这里的要害 —— 不带 date() 过滤的话，升级基线会跨日生效：
    昨天跌 3% 推过，今天要跌到 5% 才响（步长 2），等于次日整体失声。

    同时要求 rule_type 与 threshold 一致：规则被改过定义时，旧基线不可比
    （price 的历史 value 是价格、涨跌幅是百分比；阈值放宽后旧极值会压住新阈值）。
    不一致就当没有基线 —— 先推一次建立新基线，比静默合理。
    """
    agg = {"below": "MIN", "above": "MAX"}.get(cond)
    if agg is None:
        return None
    row = conn.execute(
        f"SELECT {agg}(value) AS v FROM alert_events "
        "WHERE rule_id = ? AND date(trigger_time) = date(?) "
        "AND value IS NOT NULL AND rule_type = ? AND threshold = ?",
        (rule_id, now.date().isoformat(), rule_type, float(threshold)),
    ).fetchone()
    if not row:
        return None
    val = row["v"] if isinstance(row, sqlite3.Row) else row[0]
    return None if val is None else float(val)



def list_alert_rules(conn) -> List[Dict[str, Any]]:
    ensure_alert_tables(conn)
    rows = conn.execute(
        "SELECT * FROM alert_rules ORDER BY enabled DESC, id DESC"
    ).fetchall()
    return [_row_to_dict(r) for r in rows]


def list_alert_events(
    conn,
    *,
    limit: int = 50,
    code: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> List[Dict[str, Any]]:
    ensure_alert_tables(conn)
    limit = max(1, min(int(limit or 50), 500))
    code = str(code or "").strip()
    start_date = str(start_date or "").strip()[:10] or None
    end_date = str(end_date or "").strip()[:10] or None
    clauses = []
    params: List[Any] = []
    if code:
        clauses.append("target_code = ?")
        params.append(code)
    if start_date:
        clauses.append("date(trigger_time) >= date(?)")
        params.append(start_date)
    if end_date:
        clauses.append("date(trigger_time) <= date(?)")
        params.append(end_date)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"""
        SELECT * FROM alert_events
        {where}
        ORDER BY id DESC
        LIMIT ?
    """
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    return [_row_to_dict(r) for r in rows]


def clear_alert_events(
    conn,
    *,
    code: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    before_id: Optional[int] = None,
    allow_all: bool = False,
) -> int:
    """Delete matching alert events. Returns deleted row count.

    Without any filter this would wipe the whole table, so a filter (or an
    explicit allow_all from the route's clear-all branch) is required.
    """
    ensure_alert_tables(conn)
    code = str(code or "").strip()
    start_date = str(start_date or "").strip()[:10] or None
    end_date = str(end_date or "").strip()[:10] or None
    clauses = []
    params: List[Any] = []
    if code:
        clauses.append("target_code = ?")
        params.append(code)
    if start_date:
        clauses.append("date(trigger_time) >= date(?)")
        params.append(start_date)
    if end_date:
        clauses.append("date(trigger_time) <= date(?)")
        params.append(end_date)
    if before_id is not None:
        clauses.append("id <= ?")
        params.append(int(before_id))
    if not clauses:
        if not allow_all:
            raise ValueError("clear_alert_events 需要至少一个过滤条件（code/start_date/end_date/before_id）或显式 allow_all")
        cur = conn.execute("DELETE FROM alert_events")
        return int(cur.rowcount or 0)
    where = " AND ".join(clauses)
    cur = conn.execute(f"DELETE FROM alert_events WHERE {where}", params)
    return int(cur.rowcount or 0)


def export_alert_events_csv(
    conn,
    *,
    limit: int = 500,
    code: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> str:
    rows = list_alert_events(
        conn, limit=limit, code=code, start_date=start_date, end_date=end_date
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["id", "rule_id", "trigger_time", "target_code", "triggered_price", "threshold", "message"]
    )
    for r in rows:
        writer.writerow(
            [
                r.get("id"),
                r.get("rule_id"),
                r.get("trigger_time"),
                r.get("target_code"),
                r.get("triggered_price"),
                r.get("threshold"),
                r.get("message"),
            ]
        )
    return buf.getvalue()


def _normalize_rule_fields(
    *,
    target_type: str,
    code: str,
    condition: str,
    threshold: Any,
    rule_type: str = "price",
    name: str = "",
) -> Dict[str, Any]:
    """校验并归一化一条规则；create 与 update 共用，避免两处语义漂移。"""
    target_type = str(target_type or "").strip().lower()
    rule_type = str(rule_type or "price").strip().lower() or "price"
    code = str(code or "").strip()
    condition = str(condition or "").strip().lower()
    name = str(name or "").strip()

    if rule_type not in ALLOWED_RULE_TYPES:
        raise ValueError("rule_type 必须是 price、change_pct 或 portfolio_pnl")
    if target_type not in ALLOWED_TARGET_TYPES:
        raise ValueError("target_type 必须是 holding、index 或 portfolio")
    if condition not in ALLOWED_CONDITIONS:
        raise ValueError("condition 必须是 above 或 below")

    # 组合层规则没有具体标的，统一用 PORTFOLIO 哨兵，避免 code 为空。
    #
    # 这里只接受明确声明过的组合规则：如果调用方说 target_type=portfolio 却带着
    # rule_type=price（典型来源是"PUT {"target_type":"portfolio"}" 打到一条老价格规则上，
    # rule_type 从库里读回来还是 price），静默翻成 portfolio_pnl 会留下一条
    # threshold 仍是价格（如 12.0）的组合规则 —— 返回 200，但永远不会触发。
    # 宁可 400 让调用方讲清楚。
    if target_type == "portfolio" and rule_type != "portfolio_pnl":
        raise ValueError("target_type=portfolio 时 rule_type 必须是 portfolio_pnl")
    if rule_type == "portfolio_pnl":
        target_type = "portfolio"
        code = PORTFOLIO_RULE_CODE
        name = name or "组合当日盈亏"
    elif not code:
        raise ValueError("code 不能为空")

    try:
        threshold = float(threshold)
    except (TypeError, ValueError) as exc:
        raise ValueError("threshold 必须是数字") from exc

    # 价格阈值不允许为负；涨跌幅/组合盈亏是带符号的（below −2 即"跌到 −2%"）。
    if rule_type == "price" and threshold < 0:
        raise ValueError("价格阈值不能为负")

    return {
        "target_type": target_type,
        "rule_type": rule_type,
        "code": code,
        "name": name or code,
        "condition": condition,
        "threshold": threshold,
    }


def create_alert_rule(
    conn,
    *,
    target_type: str,
    code: str,
    condition: str,
    threshold: float,
    name: str = "",
    enabled: bool = True,
    rule_type: str = "price",
) -> Dict[str, Any]:
    ensure_alert_tables(conn)
    fields = _normalize_rule_fields(
        target_type=target_type,
        code=code,
        condition=condition,
        threshold=threshold,
        rule_type=rule_type,
        name=name,
    )

    now = datetime.now(LOCAL_TZ).replace(tzinfo=None)
    cur = conn.execute(
        """
        INSERT INTO alert_rules
            (target_type, code, name, condition, threshold, enabled,
             created_at, updated_at, rule_type)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            fields["target_type"],
            fields["code"],
            fields["name"],
            fields["condition"],
            fields["threshold"],
            1 if enabled else 0,
            now,
            now,
            fields["rule_type"],
        ),
    )
    rule_id = int(cur.lastrowid)
    row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (rule_id,)).fetchone()
    return _row_to_dict(row)


def update_alert_rule(conn, rule_id: int, payload: Dict[str, Any]) -> Dict[str, Any]:
    ensure_alert_tables(conn)
    existing = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (rule_id,)).fetchone()
    if not existing:
        raise KeyError("规则不存在")
    ex = _row_to_dict(existing)

    fields = _normalize_rule_fields(
        target_type=payload.get("target_type", ex["target_type"]),
        code=payload.get("code", ex["code"]),
        condition=payload.get("condition", ex["condition"]),
        threshold=payload.get("threshold", ex["threshold"]),
        rule_type=payload.get("rule_type", ex.get("rule_type") or "price"),
        name=payload.get("name", ex.get("name") or ""),
    )
    if "enabled" in payload:
        enabled = 1 if payload["enabled"] else 0
    else:
        enabled = int(ex.get("enabled") or 0)

    now = datetime.now(LOCAL_TZ).replace(tzinfo=None)
    conn.execute(
        """
        UPDATE alert_rules
        SET target_type = ?, code = ?, name = ?, condition = ?, threshold = ?,
            enabled = ?, updated_at = ?, rule_type = ?
        WHERE id = ?
        """,
        (
            fields["target_type"],
            fields["code"],
            fields["name"],
            fields["condition"],
            fields["threshold"],
            enabled,
            now,
            fields["rule_type"],
            rule_id,
        ),
    )
    row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (rule_id,)).fetchone()
    return _row_to_dict(row)


def delete_alert_rule(conn, rule_id: int) -> bool:
    ensure_alert_tables(conn)
    cur = conn.execute("DELETE FROM alert_rules WHERE id = ?", (rule_id,))
    return cur.rowcount > 0


def _index_secid_map() -> Dict[str, str]:
    return {item["code"]: item["secid"] for item in DEFAULT_INDICES}

def index_lookup(conn, code: str) -> Optional[Dict[str, str]]:
    """这个代码该不该按**指数**解释？命中返回 {'symbol','name','secid'}，否则 None。

    为什么要单独判：`kline_cache._market_prefix` 只把 5/6/9 开头当沪市，指数与个股同号时必错 ——
    弹窗里输 000001 本意是上证指数，却拉到了平安银行的日K。判定只认两处权威来源，且**持仓优先**：
      1. 该代码是当前持仓 → None（弹窗主要就是从持仓行点名称打开的，那一刻 000001 就是平安银行）；
      2. 自选里用户给这个代码填了 secid → 按那个 secid（用户显式指定，优先于内置表）；
      3. 内置指数表 `DEFAULT_INDICES` 命中 → 按它的 secid。
    """
    c = str(code or "").strip()
    if not c:
        return None
    try:
        held = conn.execute(
            "SELECT 1 FROM holdings WHERE code = ? AND quantity > 0 LIMIT 1", (c,)
        ).fetchone()
    except Exception:
        held = None
    if held:
        return None

    secid = ""
    name = ""
    for item in get_watchlist(conn) or []:
        if str(item.get("code") or "").strip() == c and str(item.get("secid") or "").strip():
            secid = str(item["secid"]).strip()
            name = str(item.get("name") or "").strip()
            break
    if not secid:
        for item in DEFAULT_INDICES:
            if item["code"] == c:
                secid = str(item.get("secid") or "").strip()
                name = str(item.get("name") or "").strip()
                break
    symbol = symbol_from_secid(secid)
    if not symbol:
        return None
    return {"symbol": symbol, "name": name or c, "secid": secid}


def index_symbol_for(conn, code: str) -> Optional[str]:
    """`index_lookup` 的简版：只要 sh/sz 符号（K线取数用）。"""
    hit = index_lookup(conn, code)
    return hit["symbol"] if hit else None


def get_watchlist(conn) -> List[Dict[str, str]]:
    raw = _get_setting(conn, WATCHLIST_SETTING_KEY, "[]")
    try:
        data = json.loads(raw or "[]")
    except Exception:
        data = []
    out = []
    if not isinstance(data, list):
        return out
    for item in data:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        out.append(
            {
                "code": code,
                "name": str(item.get("name") or code).strip() or code,
                "secid": str(item.get("secid") or "").strip(),
            }
        )
    return out[:30]


def set_watchlist(conn, items: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    cleaned = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").strip()
        if not code:
            continue
        cleaned.append(
            {
                "code": code,
                "name": str(item.get("name") or code).strip() or code,
                "secid": str(item.get("secid") or "").strip(),
            }
        )
        if len(cleaned) >= 30:
            break
    _set_setting(conn, WATCHLIST_SETTING_KEY, json.dumps(cleaned, ensure_ascii=False))
    return cleaned


def fetch_index_quotes(indices: Optional[List[Dict[str, str]]] = None) -> Dict[str, Dict[str, Any]]:
    items = indices if indices is not None else DEFAULT_INDICES
    codes = [i["code"] for i in items]
    secid_map = {i["code"]: i.get("secid") for i in items if i.get("secid")}
    quotes = fetch_eastmoney_quotes(codes, secid_map=secid_map or None)
    name_map = {i["code"]: i["name"] for i in items}
    for code, q in quotes.items():
        if not q.get("name"):
            q["name"] = name_map.get(code, code)
    return quotes


def _holding_price_map(conn) -> Dict[str, Dict[str, Any]]:
    """Prefer live Eastmoney quote; fall back to holdings.last_price."""
    rows = conn.execute(
        "SELECT code, name, quantity, last_price, avg_cost, diluted_cost, total_dividend "
        "FROM holdings WHERE quantity > 0"
    ).fetchall()
    holdings = [_row_to_dict(r) for r in rows]
    codes = [str(h["code"]).strip() for h in holdings if h.get("code")]
    live = {}
    if codes:
        try:
            live = fetch_eastmoney_quotes(codes)
        except Exception:
            logger.warning("批量拉取持仓行情失败", exc_info=True)
            live = {}
    out = {}
    for h in holdings:
        code = str(h.get("code") or "").strip()
        if not code:
            continue
        q = live.get(code) or {}
        price = q.get("price")
        if price is None or price <= 0:
            price = float(h.get("last_price") or 0)
        change_pct = q.get("change_pct")
        prev_close = q.get("prev_close")
        if change_pct is None and prev_close and price and float(prev_close) > 0:
            change_pct = (float(price) / float(prev_close) - 1.0) * 100.0
        out[code] = {
            "code": code,
            "name": q.get("name") or h.get("name") or code,
            "price": float(price or 0),
            "change_pct": change_pct,
            "prev_close": prev_close,
            "quantity": float(h.get("quantity") or 0),
            "avg_cost": float(h.get("avg_cost") or 0),
            "last_price_db": float(h.get("last_price") or 0),
            "total_dividend": float(h.get("total_dividend") or 0),
            "source": "live" if q.get("price") not in (None, 0) else "db",
        }
    return out


def _today_trade_stats(
    conn,
    holding_map: Dict[str, Dict[str, Any]],
    today_iso: str,
) -> Dict[str, Any]:
    """当日买卖相对昨收的已实现盈亏 + 当日卖出份额的昨收价值。

    持仓市值变动只算收盘还拿着的份额；上午卖掉的部分相对昨收锁定了多少、
    当天买入相对昨收多付/少付了多少，都不在里面，卖出日会系统性低估。
    卖出：净到手现金 - 数量x昨收；买入：数量x昨收 - 含费成本。
    现金额统一走 normalized_transaction_cash()：库里的 amount 两种口径并存
    （有的已含手续费，有的还是 gross），直接用 amount ± fee 会把手续费多算一次。
    分红不计（到账日与除息日错位，计入会让到账日虚高）。
    场外基金（f 前缀）没有昨收行情、净值滞后一天，跳过不猜。

    返回 {"pnl": {code: 盈亏}, "base": 只含卖出份额的昨收价值}：
    base 只加**卖出**份额 —— holding_map 的 quantity 是收盘持仓数，当日买入的
    份额已经在里面，再加一遍等于把买入算两次（重仓买入日涨跌幅会被腰斩）。
    加回卖出份额后：持仓昨收市值 + base =（昨日持仓 + 当日买入）x 昨收，
    只买、只卖、清仓、同日买卖都恰好只算一次。
    """
    empty: Dict[str, Any] = {"pnl": {}, "base": 0.0}
    try:
        rows = conn.execute(
            "SELECT code, direction, quantity, price, amount, fee FROM transactions "
            "WHERE date = ? AND direction IN ('买入', '卖出')",
            (today_iso,),
        ).fetchall()
    except Exception:
        logger.warning("读取当日交易失败", exc_info=True)
        return empty
    trades = [_row_to_dict(r) for r in rows]
    if not trades:
        return empty
    prev_map: Dict[str, float] = {}
    missing: List[str] = []
    for t in trades:
        code = str(t.get("code") or "").strip()
        if not code or code.startswith("f"):
            continue
        prev = (holding_map.get(code) or {}).get("prev_close")
        if prev and float(prev) > 0:
            prev_map[code] = float(prev)
        elif code not in missing:
            missing.append(code)
    if missing:
        try:
            quotes = fetch_eastmoney_quotes(missing)
        except Exception:
            logger.warning("拉取当日交易标的昨收失败", exc_info=True)
            quotes = {}
        for code in missing:
            prev = (quotes.get(code) or {}).get("prev_close")
            if prev and float(prev) > 0:
                prev_map[code] = float(prev)
    out: Dict[str, float] = {}
    base = 0.0
    for t in trades:
        code = str(t.get("code") or "").strip()
        prev = prev_map.get(code)
        if not code or not prev:
            continue
        qty = float(t.get("quantity") or 0)
        if qty <= 0:
            continue
        direction = t.get("direction")
        cash = normalized_transaction_cash(
            direction,
            qty,
            t.get("price"),
            t.get("amount"),
            t.get("fee"),
        )
        if direction == "卖出":
            pnl = cash - qty * prev
        else:
            pnl = qty * prev - cash
        out[code] = out.get(code, 0.0) + pnl
        if direction == "卖出":
            base += qty * prev
    return {"pnl": out, "base": base}


def _today_trade_pnl(
    conn,
    holding_map: Dict[str, Dict[str, Any]],
    today_iso: str,
) -> Dict[str, float]:
    """只要当日买卖的已实现盈亏（口径见 _today_trade_stats）。"""
    return _today_trade_stats(conn, holding_map, today_iso).get("pnl") or {}


def _portfolio_day_pnl(
    holding_map: Dict[str, Dict[str, Any]],
    trade_pnl: Optional[Dict[str, float]] = None,
    trade_base: float = 0.0,
) -> Dict[str, Any]:
    """组合当日盈亏，以及相对「共同分母」的百分比。

    分子 = Σ(现价 − 昨收) × 持仓数量 + 当日买卖已实现盈亏（_today_trade_stats）。
    分母 = 现存持仓昨收市值 + 当日卖出份额的昨收价值
    （等价于 昨日持仓昨收市值 + 当日买入份额的昨收价值）。
    只加回卖出份额，是因为持仓数量是收盘数、当日买入已在其中，再加一次会把
    买入份额算两遍（昨日空仓今天买满一成、涨 10% 会被报成 5%）。
    只拿当前持仓市值当分母时，清仓/大额调仓日分子含已经不在持仓里的盈亏、
    分母反而变小，百分比会被系统性放大；而且和总览页会各算各的。
    与"持仓浮盈"（对**成本**）严格区分 —— 这个只衡量**今天**的变动，是盘中
    波动提醒、AI brief、总览页共用的那一把尺子。
    缺昨收的持仓直接跳过（取不到就不猜，宁可少算也不错算）；没有昨收但有
    涨跌幅的，按精确式 mv*chg/(100+chg) 反推，与总览逐项贡献表保持同一算法。
    """
    pnl = 0.0
    base = 0.0
    for h in holding_map.values():
        prev = h.get("prev_close")
        price = h.get("price")
        qty = float(h.get("quantity") or 0)
        if qty <= 0 or not price or float(price) <= 0:
            continue
        if prev and float(prev) > 0:
            base += float(prev) * qty
            pnl += (float(price) - float(prev)) * qty
            continue
        chg = h.get("change_pct")
        if chg is None or (100.0 + float(chg)) == 0:
            continue
        mv = float(price) * qty
        base += mv * 100.0 / (100.0 + float(chg))
        pnl += mv * (float(chg) / (100.0 + float(chg)))
    if trade_pnl:
        pnl += sum(float(v or 0) for v in trade_pnl.values())
    if trade_base:
        base += float(trade_base or 0)
    return {
        "amount": pnl,
        "base": base,
        "change_pct": (pnl / base * 100.0) if base > 0 else None,
    }


def _build_today_highlights(
    indices: List[Dict[str, Any]],
    contrib_rows: List[Dict[str, Any]],
    portfolio_chg: Optional[float],
    hs300_chg: Optional[float],
    watch_rows: Optional[List[Dict[str, Any]]] = None,
) -> List[str]:
    """人话结论，不甩技术指标名。"""
    lines: List[str] = []
    watch_rows = watch_rows or []

    # 机会/风险：涨跌幅较大的持仓/自选（结论向）
    movers = []
    for r in contrib_rows:
        chg = r.get("change_pct")
        if chg is None:
            continue
        movers.append(
            {
                "name": r.get("name") or r.get("code"),
                "code": r.get("code"),
                "change_pct": float(chg),
                "kind": "持仓",
            }
        )
    for r in watch_rows:
        chg = r.get("change_pct")
        if chg is None:
            continue
        movers.append(
            {
                "name": r.get("name") or r.get("code"),
                "code": r.get("code"),
                "change_pct": float(chg),
                "kind": "自选",
            }
        )
    if movers:
        strong = [m for m in movers if m["change_pct"] >= 3.0]
        weak = [m for m in movers if m["change_pct"] <= -3.0]
        strong.sort(key=lambda x: x["change_pct"], reverse=True)
        weak.sort(key=lambda x: x["change_pct"])
        if strong:
            s = strong[0]
            lines.append(
                f"机会留意：{s['kind']}「{s['name']}」今天大约涨 {s['change_pct']:+.2f}%，可关注是否跟你计划有关（不是买卖指令）。"
            )
        if weak:
            w = weak[0]
            lines.append(
                f"风险留意：{w['kind']}「{w['name']}」今天大约跌 {w['change_pct']:+.2f}%，别急着加仓；先看是不是你本来就想减的票。"
            )

    idx_with = [i for i in indices if i.get("change_pct") is not None]
    if idx_with:
        best = max(idx_with, key=lambda x: float(x["change_pct"]))
        worst = min(idx_with, key=lambda x: float(x["change_pct"]))
        lines.append(
            f"大盘：{best.get('name')} {float(best['change_pct']):+.2f}%，"
            f"{worst.get('name')} {float(worst['change_pct']):+.2f}%。"
        )
    if portfolio_chg is not None and hs300_chg is not None:
        diff = portfolio_chg - hs300_chg
        if abs(diff) < 0.15:
            lines.append(f"你的组合大约 {portfolio_chg:+.2f}%，和大盘差不多。")
        elif diff > 0:
            lines.append(
                f"你的组合大约 {portfolio_chg:+.2f}%，比沪深300（{hs300_chg:+.2f}%）强一点。"
            )
        else:
            lines.append(
                f"你的组合大约 {portfolio_chg:+.2f}%，比沪深300（{hs300_chg:+.2f}%）弱一点——防守仓常见，先别慌。"
            )
    with_contrib = [r for r in contrib_rows if r.get("day_contrib") is not None]
    if with_contrib:
        top = max(with_contrib, key=lambda r: float(r["day_contrib"]))
        bottom = min(with_contrib, key=lambda r: float(r["day_contrib"]))
        if float(top["day_contrib"]) > 0:
            lines.append(
                f"今天赚钱主要靠：{top.get('name')}（大约 {float(top['day_contrib']):+.0f} 元）。"
            )
        if float(bottom["day_contrib"]) < 0:
            lines.append(
                f"今天拖后腿：{bottom.get('name')}（大约 {float(bottom['day_contrib']):+.0f} 元）。"
            )
    if not lines:
        lines.append("行情或持仓数据不全，今天看点暂无法生成。")
    # 去重保序
    seen = set()
    out = []
    for line in lines:
        if line in seen:
            continue
        seen.add(line)
        out.append(line)
    return out[:6]


def build_market_summary(conn) -> Dict[str, Any]:
    """Index quotes + lightweight portfolio signals (no DB mutation)."""
    now = datetime.now(LOCAL_TZ).replace(tzinfo=None)
    index_err = None
    try:
        index_quotes = fetch_index_quotes()
    except Exception as exc:
        index_quotes = {}
        index_err = str(exc)

    indices = []
    for item in DEFAULT_INDICES:
        code = item["code"]
        q = index_quotes.get(code) or {}
        chg = q.get("change_pct")
        prev = q.get("prev_close")
        price = q.get("price")
        if chg is None and prev and price and float(prev) > 0:
            chg = (float(price) / float(prev) - 1.0) * 100.0
        indices.append(
            {
                "code": code,
                "name": q.get("name") or item["name"],
                "price": price,
                "change_pct": None if chg is None else round(float(chg), 4),
                "prev_close": prev,
                "available": price is not None,
            }
        )

    # Custom watchlist (extra symbols, not replacing defaults)
    watchlist = get_watchlist(conn)
    watch_rows = []
    if watchlist:
        try:
            secid_map = {w["code"]: w["secid"] for w in watchlist if w.get("secid")}
            wq = fetch_eastmoney_quotes(
                [w["code"] for w in watchlist],
                secid_map=secid_map or None,
            )
        except Exception:
            logger.warning("拉取自选行情失败", exc_info=True)
            wq = {}
        for w in watchlist:
            code = w["code"]
            q = wq.get(code) or {}
            chg = q.get("change_pct")
            prev = q.get("prev_close")
            price = q.get("price")
            if chg is None and prev and price and float(prev) > 0:
                chg = (float(price) / float(prev) - 1.0) * 100.0
            watch_rows.append(
                {
                    "code": code,
                    "name": q.get("name") or w.get("name") or code,
                    "price": price,
                    "change_pct": None if chg is None else round(float(chg), 4),
                    "prev_close": prev,
                    "available": price is not None,
                }
            )

    holding_map = _holding_price_map(conn)
    trade_stats = _today_trade_stats(conn, holding_map, now.date().isoformat())
    trade_pnl = trade_stats.get("pnl") or {}
    trade_base = float(trade_stats.get("base") or 0)
    contrib_rows = []
    for code, h in holding_map.items():
        chg = h.get("change_pct")
        qty = float(h["quantity"] or 0)
        price = float(h["price"] or 0)
        prev = h.get("prev_close")
        mv = qty * price
        day_pnl = None
        if prev and float(prev) > 0 and price:
            day_pnl = qty * (price - float(prev))
        elif chg is not None and mv and (100.0 + float(chg)) != 0:
            # mv 是现价市值、涨跌幅相对昨收，精确式为 mv*chg/(100+chg)，
            # 直接 mv*chg/100 会在涨跌日系统性偏差。
            day_pnl = mv * (float(chg) / (100.0 + float(chg)))
        realized = trade_pnl.get(code)
        if realized is not None:
            day_pnl = (day_pnl or 0.0) + realized
        contrib_rows.append(
            {
                "code": code,
                "name": h["name"],
                "market_value": round(mv, 2),
                "price": h["price"],
                "change_pct": None if chg is None else round(float(chg), 4),
                "prev_close": h.get("prev_close"),
                "day_contrib": None if day_pnl is None else round(day_pnl, 2),
                "day_trade_pnl": None if realized is None else round(realized, 2),
                "source": h["source"],
            }
        )
    # 当日清仓（收盘已无持仓）的标的也要进贡献表，否则卖出收益无处落。
    for code, realized in trade_pnl.items():
        if code in holding_map:
            continue
        name = code
        try:
            name_row = conn.execute(
                "SELECT name FROM transactions WHERE code = ? ORDER BY id DESC LIMIT 1",
                (code,),
            ).fetchone()
            if name_row:
                name = _row_to_dict(name_row).get("name") or code
        except Exception:
            logger.warning("查询清仓标的名称失败", exc_info=True)
        contrib_rows.append(
            {
                "code": code,
                "name": name,
                "market_value": 0.0,
                "price": None,
                "change_pct": None,
                "prev_close": None,
                "day_contrib": round(realized, 2),
                "day_trade_pnl": round(realized, 2),
                "source": "trade",
            }
        )
    contrib_rows.sort(key=lambda r: abs(r.get("day_contrib") or 0), reverse=True)

    totals = compute_portfolio_totals(conn)
    hs300 = next((i for i in indices if i["code"] == "000300"), None)
    a500 = next((i for i in indices if i["code"] == "000510"), None)
    market_mv = float(totals.get("total_market_value") or 0)
    # 组合当日盈亏/涨跌幅只有一把尺子：_portfolio_day_pnl
    # （分母 = 现存持仓昨收市值 + 当日卖出份额的昨收价值）。
    # 这里不要再用 today_contrib / market_mv 另算一个：清仓、大额调仓日分母变小、
    # 百分比被放大，而且会和盘中提醒、AI brief 的数字打架。
    portfolio = _portfolio_day_pnl(holding_map, trade_pnl, trade_base)
    today_contrib = float(portfolio.get("amount") or 0.0)
    portfolio_chg = portfolio.get("change_pct")

    hs300_chg = None if not hs300 or hs300.get("change_pct") is None else float(hs300["change_pct"])
    a500_chg = None if not a500 or a500.get("change_pct") is None else float(a500["change_pct"])

    signal_text = "持仓与指数涨跌可能背离：请以持仓逐项贡献为准，不要只看大盘。"
    if portfolio_chg is not None and hs300_chg is not None:
        p = portfolio_chg
        m = hs300_chg
        if p >= 0 and m < 0:
            signal_text = f"今日持仓约 {p:+.2f}%，沪深300 {m:+.2f}%：持仓相对大盘偏强。"
        elif p < 0 and m > 0:
            signal_text = f"今日持仓约 {p:+.2f}%，沪深300 {m:+.2f}%：大盘涨、组合偏弱（防御仓常见）。"
        elif abs(p - m) < 0.15:
            signal_text = f"今日持仓约 {p:+.2f}%，与沪深300（{m:+.2f}%）大致同步。"
        else:
            signal_text = f"今日持仓约 {p:+.2f}%，沪深300 {m:+.2f}%。"

    # Multi-index comparison block (今日 vs 沪深300 / A500)
    comparisons = []
    if portfolio_chg is not None:
        for label, chg in (("沪深300", hs300_chg), ("中证A500", a500_chg)):
            if chg is None:
                continue
            comparisons.append(
                {
                    "benchmark": label,
                    "portfolio_pct": round(portfolio_chg, 4),
                    "benchmark_pct": round(chg, 4),
                    "diff_pct": round(portfolio_chg - chg, 4),
                    "text": (
                        f"组合 {portfolio_chg:+.2f}% vs {label} {chg:+.2f}% "
                        f"（差 {portfolio_chg - chg:+.2f} 个百分点）"
                    ),
                }
            )

    highlights = _build_today_highlights(indices, contrib_rows, portfolio_chg, hs300_chg, watch_rows)

    cache_ttl = os.environ.get("MARKET_QUOTE_CACHE_SECONDS", "120")
    return {
        "indices": indices,
        "watchlist": watch_rows,
        "holdings_day": contrib_rows[:20],
        "signals": {
            "today_contrib_estimate": round(today_contrib, 2),
            "portfolio_change_pct_estimate": None if portfolio_chg is None else round(portfolio_chg, 4),
            "portfolio_vs_market": signal_text,
            "comparisons": comparisons,
            "today_highlights": highlights,
            "total_market_value": round(market_mv, 2),
            "total_profit": round(float(totals.get("total_profit") or 0), 2),
            "lifetime_profit": round(float(totals.get("lifetime_profit") or 0), 2),
        },
        "index_error": index_err,
        "quote_cache_seconds": int(cache_ttl) if str(cache_ttl).isdigit() else 120,
        "alert_cooldown_minutes": get_alert_cooldown_minutes(conn),
        # 百分比类规则用的是另一套尺子（升级式），一并暴露出来，
        # 免得界面上只看到 240 分钟冷却、以为改它就能影响涨跌幅规则。
        "alert_escalation_pct": get_alert_escalation_pct(conn),
        "alert_daily_cap": get_alert_daily_cap(conn),
        "last_updated": now.isoformat(sep=" ", timespec="seconds"),
    }


def _resolve_price(
    rule: Dict[str, Any],
    holding_map: Dict[str, Dict[str, Any]],
    index_map: Dict[str, Dict[str, Any]],
) -> Tuple[Optional[float], str, Optional[float], Optional[float]]:
    """Return price, name, change_pct, prev_close."""
    code = str(rule.get("code") or "").strip()
    ttype = str(rule.get("target_type") or "").strip().lower()
    if ttype == "portfolio":
        # 组合层规则没有单一标的，价格与涨跌幅由 _portfolio_day_pnl 汇总；
        # 这里直接短路，避免拿 "PORTFOLIO" 去行情接口白跑一次请求。
        return None, rule.get("name") or "组合当日盈亏", None, None
    if ttype == "index":
        q = index_map.get(code) or {}
        price = q.get("price")
        name = q.get("name") or rule.get("name") or code
        return (
            None if price is None else float(price),
            name,
            q.get("change_pct"),
            q.get("prev_close"),
        )
    h = holding_map.get(code)
    if h:
        return (
            float(h.get("price") or 0) or None,
            h.get("name") or code,
            h.get("change_pct"),
            h.get("prev_close"),
        )
    try:
        q = fetch_eastmoney_quotes([code]).get(code) or {}
        if q.get("price") is not None:
            return (
                float(q["price"]),
                q.get("name") or rule.get("name") or code,
                q.get("change_pct"),
                q.get("prev_close"),
            )
    except Exception:
        logger.warning("拉取 %s 行情失败", code, exc_info=True)
        pass
    return None, rule.get("name") or code, None, None


def _rule_in_cooldown(conn, rule_id: int, cooldown_minutes: int, now: datetime) -> bool:
    if cooldown_minutes <= 0:
        return False
    row = conn.execute(
        """
        SELECT trigger_time FROM alert_events
        WHERE rule_id = ?
        ORDER BY id DESC
        LIMIT 1
        """,
        (rule_id,),
    ).fetchone()
    if not row:
        return False
    raw = row["trigger_time"] if isinstance(row, sqlite3.Row) else row[0]
    if not raw:
        return False
    try:
        if isinstance(raw, datetime):
            last = raw
        else:
            last = datetime.fromisoformat(str(raw).replace("Z", "").strip()[:19])
    except ValueError:
        return False
    return (now - last) < timedelta(minutes=cooldown_minutes)


def notify_feishu_alerts(
    triggered: List[Dict[str, Any]], webhook: Optional[str] = None, note: str = ""
) -> Dict[str, Any]:
    """Backward-compatible alias → multi-channel notify_price_alerts.

    ``webhook`` is only used as a one-off Feishu override when provided;
    otherwise channels come from notify event map / env.
    """
    if not triggered:
        return {"sent": False, "reason": "no_triggers", "results": []}
    try:
        try:
            from .notify import dispatch, build_price_alert_text, post_webhook_response
        except ImportError:
            from notify import dispatch, build_price_alert_text, post_webhook_response

        text = build_price_alert_text(triggered)
        if note:
            # A4 附言：legacy webhook 分支与下面的 dispatch 共用这同一份 text。
            text = (text + "\n" + note).strip()
        if webhook:
            # legacy: force only this feishu webhook via temporary env-less path
            payload = {"msg_type": "text", "content": {"text": f"【invest-tracker 价格预警】\n{text}"}}
            try:
                # 校验与建连一步完成，避免攻击者可控 DNS 在两步之间换答案绕过 SSRF 校验
                res = post_webhook_response(webhook, payload, timeout=10)
                ok = 200 <= res.status_code < 300
                return {
                    "sent": ok,
                    "status_code": res.status_code,
                    "count": len(triggered),
                    "reason": None if ok else f"http_{res.status_code}",
                    "results": [{"channel": "feishu", "ok": ok, "status_code": res.status_code}],
                }
            except Exception as exc:
                return {"sent": False, "reason": str(exc), "count": len(triggered), "results": []}
        return dispatch(text, title="价格预警", event="price_alert", respect_cooldown=False)
    except Exception as exc:
        logger.warning("notify_price_alerts failed: %s", exc)
        return {"sent": False, "reason": str(exc), "count": len(triggered), "results": []}


def check_alerts(
    conn,
    *,
    record_events: bool = True,
    notify: bool = False,
    webhook: Optional[str] = None,
    respect_cooldown: bool = True,
) -> Dict[str, Any]:
    ensure_alert_tables(conn)
    rules = [
        r
        for r in list_alert_rules(conn)
        if int(r.get("enabled") or 0) == 1
    ]
    cooldown_minutes = get_alert_cooldown_minutes(conn) if respect_cooldown else 0
    # 百分比类规则的两把尺子（见 PCT_RULE_TYPES 上方注释）
    escalation_pct = get_alert_escalation_pct(conn)
    escalation_pct = get_alert_escalation_pct(conn)
    if not rules:
        return {
            "triggered": [],
            "skipped_cooldown": [],
            "checked_count": 0,
            "trigger_count": 0,
            "cooldown_minutes": cooldown_minutes,
            "escalation_pct": escalation_pct,
            "message": "没有启用的预警规则",
            "notify": {"sent": False, "reason": "no_rules"},
        }

    need_index = any(str(r.get("target_type")) == "index" for r in rules)
    index_map: Dict[str, Dict[str, Any]] = {}
    if need_index:
        try:
            index_map = fetch_index_quotes()
        except Exception:
            index_map = {}
    for r in rules:
        if str(r.get("target_type")) != "index":
            continue
        code = str(r.get("code") or "").strip()
        if code and code not in index_map:
            secid = _index_secid_map().get(code)
            try:
                extra = fetch_eastmoney_quotes([code], secid_map={code: secid} if secid else None)
                index_map.update(extra)
            except Exception:
                logger.warning("拉取指数 %s 行情失败", code, exc_info=True)

    holding_map = _holding_price_map(conn)
    trade_stats = _today_trade_stats(conn, holding_map, datetime.now(LOCAL_TZ).date().isoformat())
    portfolio = _portfolio_day_pnl(
        holding_map,
        trade_stats.get("pnl") or {},
        float(trade_stats.get("base") or 0),
    )
    triggered = []
    skipped_cooldown = []
    # 取不到数据而没被评估的规则要留痕：否则 checked_count 照算、triggered 为空，
    # 用户和日志都看不出"这条规则根本没跑"（停牌、源不返回昨收、整只行情失败）。
    skipped_no_data = []
    skipped_daily_cap = []
    # 命中了但"没比上次更糟"而不推的（升级式提醒的另一半出口）——
    # 不留痕的话，用户看到"命中却没消息"会以为规则坏了。
    skipped_no_escalation = []
    now = datetime.now(LOCAL_TZ).replace(tzinfo=None)

    # 每日上限只约束**定时推送**（notify=True）。手动「立即检查」是用户主动想看当前
    # 状态，被上限挡住只会让人以为规则坏了，所以那种情况下不启用上限。
    daily_cap = get_alert_daily_cap(conn)
    cap_active = bool(notify) and daily_cap > 0
    sent_today = _alert_events_today(conn, now) if cap_active else 0

    for r in rules:
        rule_type = str(r.get("rule_type") or "price").strip().lower() or "price"
        price, name, change_pct, prev_close = _resolve_price(r, holding_map, index_map)
        cond = str(r.get("condition") or "").lower()
        thr = float(r.get("threshold") or 0)

        # 三种规则比的是不同的量：绝对价格 / 日内涨跌幅 / 组合当日盈亏。
        # 归一成 value 之后，判定与文案都只剩一套分支。
        if rule_type == "portfolio_pnl":
            value = portfolio["change_pct"]
            name = "组合当日盈亏"
        elif rule_type == "change_pct":
            value = None if change_pct is None else float(change_pct)
        else:
            value = price

        if value is None:
            reason = {
                "portfolio_pnl": "今日没有任何持仓能算出昨收，组合当日盈亏未知",
                "change_pct": "取不到昨收，日内涨跌幅未知（停牌或数据源未返回）",
            }.get(rule_type, "取不到现价")
            skipped_no_data.append(
                {"rule_id": r["id"], "code": r.get("code"), "rule_type": rule_type, "reason": reason}
            )
            continue


        hit = (cond == "above" and value >= thr) or (cond == "below" and value <= thr)
        if not hit:
            continue
        if respect_cooldown and rule_type in PCT_RULE_TYPES:
            # 升级式：只有比"今天已推过的极值"再恶化 escalation_pct 才再推。
            # 当日极值天然按日重置且单调 —— 小步震荡不再触发，但急速下挫立刻发。
            extreme = (
                _today_notified_extreme(conn, int(r["id"]), cond, rule_type, thr, now)
                if escalation_pct > 0
                else None
            )
            if extreme is not None:
                # 跌的规则比谁更低，涨的规则比谁更高
                worsened = extreme - value if cond == "below" else value - extreme
                if worsened < escalation_pct:
                    skipped_no_escalation.append(
                        {
                            "rule_id": r["id"],
                            "code": r.get("code"),
                            "reason": (
                                f"未升级（今日已推 {extreme:+.2f}% → 现在 {value:+.2f}%，"
                                f"需再恶化 {escalation_pct:.2f} 个百分点）"
                            ),
                        }
                    )
                    continue
        elif respect_cooldown and _rule_in_cooldown(
            conn, int(r["id"]), cooldown_minutes, now
        ):
            # 价格类：上穿/下穿是离散事件，越过去通知一次就够，保持时间冷却。
            skipped_cooldown.append(
                {
                    "rule_id": r["id"],
                    "code": r.get("code"),
                    "reason": f"冷却中（{cooldown_minutes} 分钟内已触发过）",
                }
            )
            continue

        if cap_active and sent_today >= daily_cap:
            skipped_daily_cap.append(
                {
                    "rule_id": r["id"],
                    "code": r.get("code"),
                    "reason": f"已达今日上限（{daily_cap} 条），本条不再推送",
                }
            )
            continue

        comparator = "≥" if cond == "above" else "≤"
        if rule_type == "portfolio_pnl":
            amount = portfolio["amount"]
            msg = (
                f"组合当日盈亏 {value:+.2f}% {comparator} 阈值 {thr:+.2f}%"
                f"（约 {amount:+,.0f} 元）"
            )
        elif rule_type == "change_pct":
            msg = (
                f"{name}({r.get('code')}) 日内 {value:+.2f}% {comparator} 阈值 {thr:+.2f}%"
            )
            # 涨跌幅规则靠昨收就能判定，极少数情况下拿不到现价（停牌瞬间/源只回昨收），
            # 此时不能按价格格式化，否则整轮 /alerts/check 直接 500。
            if price is not None:
                msg += f"，现价 {price:.4f}"
            if prev_close is not None:
                try:
                    msg += f"，昨收 {float(prev_close):.4f}"
                except (TypeError, ValueError):
                    pass
        else:
            chg_part = ""
            if change_pct is not None:
                chg_part = f"，涨跌 {float(change_pct):+.2f}%"
            prev_part = ""
            if prev_close is not None:
                try:
                    prev_part = f"，昨收 {float(prev_close):.4f}"
                except (TypeError, ValueError):
                    prev_part = ""
            msg = (
                f"{name}({r.get('code')}) 现价 {price:.4f} "
                f"{comparator} 阈值 {thr:.4f}"
                f"{chg_part}{prev_part}"
            )

        item = {
            "rule_id": r["id"],
            "rule_type": rule_type,
            "target_type": r.get("target_type"),
            "code": r.get("code"),
            "name": name,
            "condition": cond,
            "threshold": thr,
            "price": price,
            "value": round(float(value), 4),
            "change_pct": None if change_pct is None else round(float(change_pct), 4),
            "prev_close": prev_close,
            "message": msg,
            "trigger_time": now.isoformat(sep=" ", timespec="seconds"),
        }
        triggered.append(item)
        if record_events:
            conn.execute(
                """
                INSERT INTO alert_events
                    (rule_id, trigger_time, target_code, triggered_price, threshold,
                     message, rule_type, value)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                # 组合规则没有单一标的价，写 NULL 而不是 0 —— 写 0 会让预警历史
                # 显示成"价格 0.0000"，和"某标的真的跌到 0"分不开。
                (r["id"], now, r.get("code"), price, thr, msg, rule_type, float(value)),
            )
            sent_today += 1

    notify_result = {"sent": False, "reason": "skipped"}
    if notify:
        try:
            try:
                from .notify import notify_price_alerts
            except ImportError:
                from notify import notify_price_alerts

            # A4 预警附言：算一次，两个出口共用。**AI 永不进主链路** —— 失败即空串。
            note = ""
            if triggered:
                try:
                    try:
                        from .ai_alert import build_alert_note
                    except ImportError:
                        from ai_alert import build_alert_note

                    note = build_alert_note(conn, triggered) or ""
                except Exception:
                    logger.exception("check_alerts: ai note failed")
                    note = ""

            if webhook:
                notify_result = notify_feishu_alerts(triggered, webhook=webhook, note=note)
            else:
                notify_result = notify_price_alerts(triggered, conn=conn, note=note)
        except Exception as exc:
            logger.warning("alert notify failed: %s", exc)
            notify_result = {"sent": False, "reason": str(exc)}

    return {
        "triggered": triggered,
        "skipped_cooldown": skipped_cooldown,
        "skipped_no_data": skipped_no_data,
        "skipped_daily_cap": skipped_daily_cap,
        "skipped_no_escalation": skipped_no_escalation,
        "daily_cap": daily_cap,
        "checked_count": len(rules),
        "trigger_count": len(triggered),
        "cooldown_minutes": cooldown_minutes,
        "escalation_pct": escalation_pct,
        "notify": notify_result,
    }
