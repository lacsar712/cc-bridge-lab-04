"""乙：贯验不得把半铸误标成全证对齐绿。

复现链：历史半铸行（锁定待证、无通过证明、却已在铸入账留 已铸入 行）
→ 贯验把锁定与铸入两边的同一笔金额相抵，报“对齐”。
修后：贯验走影子联查（铸入账 ⋈ 铸入正证轨 ⋈ 通过证明），半铸影只进只读归档，
不得并轨充数；半铸必须暴露成中文可见的“落差”。
"""
import pytest

from app.db import 连接
from app.services.时间 import 此刻

目标哈希 = "0xha1f0001aaaaaaaaaaaaaaaaaaaaaaaaaaaa"


async def _login(client):
    res = await client.post("/api/login", json={"账号": "admin", "密码": "123456"})
    assert res.status == 200


async def _开新走廊与待证锁定(client) -> dict:
    r = await client.post("/api/corridors", json={
        "编号": "CR-T-B", "名称": "半铸试廊", "源链": "ChainA", "目标链": "ChainB",
        "资产符号": "USDC", "超时小时": 24,
    })
    assert r.status == 200, await r.text()
    r = await client.post("/api/locks/fixture", json={
        "走廊编号": "CR-T-B", "夹具名": "锁定样例_待证直铸.json",
    })
    assert r.status == 200, await r.text()
    data = await r.json()
    assert data["成功"] == 1, data
    return {"锁定编号": data["新建"][0]}


def _塞历史半铸(锁定编号: str) -> str:
    """模拟修复前写口留下的半铸：铸入账有行，但没有通过证明、没有正证轨。"""
    铸入编号 = "MN-HALF0001"
    conn = 连接()
    try:
        conn.execute(
            "INSERT INTO 铸入账(编号, 锁定编号, 目标交易哈希, 金额, 资产符号, 状态, 铸入于, 备注) VALUES (?,?,?,?,?,?,?,?)",
            (铸入编号, 锁定编号, 目标哈希, 6.5, "USDC", "已铸入", 此刻(), "历史半铸"),
        )
        conn.commit()
    finally:
        conn.close()
    return 铸入编号


@pytest.mark.asyncio
async def test_半铸不得被贯验标成对齐(app_client):
    client = await app_client()
    try:
        await _login(client)
        lock = await _开新走廊与待证锁定(client)
        铸入编号 = _塞历史半铸(lock["锁定编号"])

        # 预览：半铸不能被计入“全证铸入合计”，结论不得是全证对齐绿
        r = await client.get("/api/reconcile/preview?走廊编号=CR-T-B")
        assert r.status == 200, await r.text()
        prev = await r.json()
        assert prev["结论"] != "对齐", prev
        assert prev["铸入合计"] == 0.0, prev
        assert prev["结论"] == "落差", prev
        # 半铸影要进只读归档，并在预览显式暴露
        assert prev["半铸归档条数"] >= 1, prev
        assert prev["半铸归档合计"] == 6.5, prev

        # 正式报告同样不得标绿
        r = await client.post("/api/reconcile/run", json={"走廊编号": "CR-T-B"})
        assert r.status == 200, await r.text()
        report = await r.json()
        assert report["结论"] == "落差", report
        assert report["铸入合计"] == 0.0, report

        # 只读归档可查，且归档的是那笔半铸
        r = await client.get("/api/mints/archive")
        assert r.status == 200, await r.text()
        rows = (await r.json())["列表"]
        assert any(x["铸入编号"] == 铸入编号 for x in rows), rows

        # 读集=全证通过集合：铸入账列表不得把半铸当已证行展示
        rows = (await (await client.get("/api/mints")).json())["列表"]
        assert all(x["编号"] != 铸入编号 for x in rows), rows
    finally:
        await client.close()
