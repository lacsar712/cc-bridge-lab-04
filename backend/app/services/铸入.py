"""目标链铸入记账。

工程形态（旁路路线，禁止与切流路线并存）：
- 写口先查「通过证明」，未证 / 半铸一律当场拒（中文可见）。
- 正证铸入双写两轨：铸入账（对外读集=全证通过集合）+ 铸入正证轨（贯验影子联查用）。
- 半铸影只进只读归档「半铸归档」，不得并轨充数，也不得进铸入账正轨。
- 单事务原子占用，防待证并发双铸各留已铸行。
"""
from __future__ import annotations

import uuid

from app.db import 连接
from app.services import 走廊 as 走廊服
from app.services import 桥规 as 规
from app.services import 锁定 as 锁定服
from app.services import 校验 as 校
from app.services import 证明 as 证明服
from app.services.时间 import 此刻


def 列表(锁定编号: str | None = None) -> list[dict]:
    """对外读集 = 全证通过集合。

    - 已铸入：必须同时在正证轨、且锁定有通过证明，半铸不进读集。
    - 作废：保留留痕，照常可见。
    """
    conn = 连接()
    try:
        sql = """
        SELECT m.*
        FROM 铸入账 m
        WHERE (
                m.状态='作废'
             OR (
                m.状态='已铸入'
                AND EXISTS (SELECT 1 FROM 铸入正证轨 t WHERE t.铸入编号=m.编号)
                AND EXISTS (
                    SELECT 1 FROM 证明单 p
                    WHERE p.锁定编号=m.锁定编号 AND p.状态='通过'
                )
             )
        )
        """
        args: list = []
        if 锁定编号:
            sql += " AND m.锁定编号=?"
            args.append(锁定编号)
        sql += " ORDER BY m.铸入于 DESC"
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def 取(编号: str) -> dict:
    conn = 连接()
    try:
        row = conn.execute("SELECT * FROM 铸入账 WHERE 编号=?", (编号,)).fetchone()
        if not row:
            raise ValueError(f"铸入账不存在：{编号}")
        return dict(row)
    finally:
        conn.close()


def 归档列表(锁定编号: str | None = None) -> list[dict]:
    """只读归档：半铸影与历史脱节行，单独可查，不进正轨读集。"""
    同步半铸归档()
    conn = 连接()
    try:
        sql = "SELECT * FROM 半铸归档"
        args: list = []
        if 锁定编号:
            sql += " WHERE 锁定编号=?"
            args.append(锁定编号)
        sql += " ORDER BY 归档于 DESC"
        return [dict(r) for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def 资格(锁定编号: str) -> dict:
    """铸入账详情用：把「待证禁铸」写得出中文态。"""
    lock = 锁定服.取(锁定编号)
    已证 = 证明服.最近通过证明(锁定编号) is not None
    if lock["状态"] == "待证":
        return {
            "锁定编号": 锁定编号,
            "锁定状态": lock["状态"],
            "有通过证明": 已证,
            "铸入资格": "待证禁铸",
            "说明": "待证禁铸：锁定仍待证，未通过证明核验，禁止记账铸入（先证后铸）",
        }
    if not 已证:
        return {
            "锁定编号": 锁定编号,
            "锁定状态": lock["状态"],
            "有通过证明": False,
            "铸入资格": "待证禁铸",
            "说明": "锁定缺少通过证明单，未通过证明核验，禁止记账铸入（先证后铸）",
        }
    if lock["状态"] != "已证":
        return {
            "锁定编号": 锁定编号,
            "锁定状态": lock["状态"],
            "有通过证明": True,
            "铸入资格": "不可铸入",
            "说明": f"锁定当前为 {lock['状态']}，不可再记账铸入",
        }
    return {
        "锁定编号": 锁定编号,
        "锁定状态": lock["状态"],
        "有通过证明": True,
        "铸入资格": "可铸入",
        "说明": "锁定已证且证明单通过，可记账铸入",
    }


def _半铸入档(conn, 锁定编号: str, 铸入编号: str, 目标哈希: str, 金额: float,
             资产: str, 原因: str) -> None:
    """半铸影只写只读归档，不写正证轨。"""
    conn.execute(
        "INSERT OR IGNORE INTO 半铸归档(编号, 铸入编号, 锁定编号, 目标交易哈希, 金额, 资产符号, 原因, 归档于) "
        "VALUES (?,?,?,?,?,?,?,?)",
        ("AR-" + uuid.uuid4().hex[:8].upper(), 铸入编号, 锁定编号, 目标哈希, 金额, 资产, 原因, 此刻()),
    )


def 同步半铸归档() -> int:
    """校准正证轨，并把历史半铸行影进只读归档（幂等）。见 同步半铸归档并回填。"""
    return 同步半铸归档并回填()


def 同步半铸归档并回填() -> int:
    """校准正证轨，并把历史半铸行影进只读归档。

    - 铸入账已铸入但缺正证轨的行：若有通过证明，回填正证轨（视为全证正轨）；
      若没有通过证明，判定为半铸，只影进只读归档，绝不回写正轨。
    幂等；返回本次新入档条数。
    """
    conn = 连接()
    n = 0
    try:
        rows = conn.execute(
            """
            SELECT m.*
            FROM 铸入账 m
            WHERE m.状态='已铸入'
              AND NOT EXISTS (SELECT 1 FROM 铸入正证轨 t WHERE t.铸入编号=m.编号)
            """
        ).fetchall()
        for r in rows:
            proof = conn.execute(
                "SELECT * FROM 证明单 WHERE 锁定编号=? AND 状态='通过' ORDER BY 核验于 DESC, 编号 DESC LIMIT 1",
                (r["锁定编号"],),
            ).fetchone()
            if proof:
                conn.execute(
                    "INSERT OR IGNORE INTO 铸入正证轨(编号, 铸入编号, 锁定编号, 证明编号, 金额, 正证于) VALUES (?,?,?,?,?,?)",
                    (
                        "PV-" + uuid.uuid4().hex[:8].upper(),
                        r["编号"],
                        r["锁定编号"],
                        proof["编号"],
                        float(r["金额"]),
                        r["铸入于"],
                    ),
                )
                continue
            if conn.execute(
                "SELECT 1 FROM 半铸归档 WHERE 铸入编号=?", (r["编号"],)
            ).fetchone():
                continue
            _半铸入档(conn, r["锁定编号"], r["编号"], r["目标交易哈希"],
                      float(r["金额"]), r["资产符号"], "半铸：铸入账有行但无正证轨/无通过证明")
            n += 1
        conn.commit()
    finally:
        conn.close()
    return n


def 记账(payload: dict) -> dict:
    锁定编号 = str(payload.get("锁定编号", "")).strip()
    lock = 锁定服.取(锁定编号)
    # 先证后铸硬门禁：桥规开关不得关掉它
    if not 证明服.最近通过证明(锁定编号):
        if lock["状态"] == "待证":
            raise ValueError("待证禁铸：锁定尚未通过证明核验，先证后铸")
        校.断言锁定可铸(lock["状态"])
        raise ValueError("未通过证明的锁定不可铸入，先证后铸")
    if lock["状态"] != "已证":
        校.断言锁定可铸(lock["状态"])
    目标哈希 = 校.检查哈希(str(payload.get("目标交易哈希", "")), "目标交易哈希")
    金额 = 校.检查金额(payload.get("金额", lock["金额"]))
    if abs(金额 - float(lock["金额"])) > 1e-9:
        raise ValueError("铸入金额必须与锁定金额一致")
    资产 = str(payload.get("资产符号") or lock["资产符号"]).strip()
    if 资产 != lock["资产符号"]:
        raise ValueError("铸入资产必须与锁定一致")
    if 规.是否开启("禁止混走廊铸入", True):
        走廊服.取(lock["走廊编号"])
    备注 = str(payload.get("备注", "")).strip()
    编号 = "MN-" + uuid.uuid4().hex[:8].upper()
    conn = 连接()
    try:
        # 单事务原子占用：先占用再插入，争用方看到已铸入态即退
        cur = conn.execute(
            "UPDATE 锁定收据 SET 状态='已铸' WHERE 编号=? AND 状态='已证'", (锁定编号,)
        )
        if cur.rowcount != 1:
            raise ValueError("待证禁铸：锁定未处于已证可铸态，禁止记账铸入")
        if conn.execute("SELECT 1 FROM 铸入账 WHERE 锁定编号=? AND 状态='已铸入'", (锁定编号,)).fetchone():
            raise ValueError("该锁定已铸入，勿重复记账")
        if conn.execute("SELECT 1 FROM 铸入账 WHERE 目标交易哈希=?", (目标哈希,)).fetchone():
            raise ValueError("目标交易哈希已存在")
        if conn.execute("SELECT 1 FROM 回退匣 WHERE 锁定编号=?", (锁定编号,)).fetchone():
            raise ValueError("已入回退匣的锁定不可铸入")
        conn.execute(
            "INSERT INTO 铸入账(编号, 锁定编号, 目标交易哈希, 金额, 资产符号, 状态, 铸入于, 备注) VALUES (?,?,?,?,?,?,?,?)",
            (编号, 锁定编号, 目标哈希, 金额, 资产, "已铸入", 此刻(), 备注),
        )
        # 双写第二轨：正证轨与铸入账同事务落，供贯验影子联查
        conn.execute(
            "INSERT INTO 铸入正证轨(编号, 铸入编号, 锁定编号, 证明编号, 金额, 正证于) VALUES (?,?,?,?,?,?)",
            (
                "PV-" + uuid.uuid4().hex[:8].upper(),
                编号,
                锁定编号,
                (证明服.最近通过证明(锁定编号) or {}).get("编号", ""),
                金额,
                此刻(),
            ),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return 取(编号)


def 作废(编号: str, 原因: str) -> dict:
    row = 取(编号)
    if row["状态"] != "已铸入":
        raise ValueError("只有已铸入记录可作废")
    conn = 连接()
    try:
        # 半铸影不在正证轨，不得走作废回滚锁定状态，只能留在只读归档
        if not conn.execute("SELECT 1 FROM 铸入正证轨 WHERE 铸入编号=?", (编号,)).fetchone():
            raise ValueError("半铸归档行不可作废，请走半铸归档旁路")
        conn.execute(
            "UPDATE 铸入账 SET 状态='作废', 备注=? WHERE 编号=?",
            ((原因 or "作废").strip(), 编号),
        )
        conn.execute("DELETE FROM 铸入正证轨 WHERE 铸入编号=?", (编号,))
        # 回滚锁定到已证，允许重新铸或回退
        conn.execute("UPDATE 锁定收据 SET 状态='已证' WHERE 编号=?", (row["锁定编号"],))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return 取(编号)
