"""丙：争用下待证双铸入各留已铸行。

两条请求同时打同一待证锁定（不同目标哈希），修前都从“先查后插”窗口穿过，
各留一条 已铸入 行。修后：写口先查通过证明 + 单事务原子占用，最多一条成功，
另一位收到中文“待证禁铸 / 已铸入”。

并发夹具键：同一个待证锁定，两路不同目标交易哈希。
"""
import asyncio

import pytest

from app.db import 连接


async def _login(client):
    res = await client.post("/api/login", json={"账号": "admin", "密码": "123456"})
    assert res.status == 200


async def _装载待证(client) -> str:
    r = await client.post("/api/locks/fixture", json={
        "走廊编号": "CR-ETH-BSC", "夹具名": "锁定样例_待证直铸.json",
    })
    assert r.status == 200, await r.text()
    data = await r.json()
    assert data["成功"] == 1, data
    return data["新建"][0]


@pytest.mark.asyncio
async def test_待证并发双铸入最多一条落账(app_client):
    client = await app_client()
    try:
        await _login(client)
        锁定编号 = await _装载待证(client)
        # 夹具键事故路径：桥规开关被关，写口没有任何证明门禁
        r = await client.post("/api/rules", json={"键": "铸入须先证明", "值": "关"})
        assert r.status == 200, await r.text()

        a, b = await asyncio.gather(
            client.post("/api/mints", json={
                "锁定编号": 锁定编号,
                "目标交易哈希": "0xrace0001aaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "金额": 6.5,
            }),
            client.post("/api/mints", json={
                "锁定编号": 锁定编号,
                "目标交易哈希": "0xrace0002bbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "金额": 6.5,
            }),
        )
        codes = sorted([a.status, b.status])
        assert codes[0] == 400, (a.status, b.status, await a.text(), await b.text())

        conn = 连接()
        try:
            rows = conn.execute(
                "SELECT * FROM 铸入账 WHERE 锁定编号=? AND 状态='已铸入'", (锁定编号,)
            ).fetchall()
        finally:
            conn.close()
        # 待证未经证明，两条都必须被拒；不得各留一行
        assert len(rows) == 0, [dict(x) for x in rows]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_已证并发双铸入只留一条(app_client):
    """已证且证过的锁定上做真争用：单事务占用保证只留一条已铸行。"""
    client = await app_client()
    try:
        await _login(client)
        锁定编号 = await _装载待证(client)
        r = await client.post("/api/proofs/verify", json={
            "锁定编号": 锁定编号,
            "默克尔根": "0xrootraceaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "见证摘要": "witness-race-abcdefghijklmnopqrstuvwxyz012345",
            "通过": True,
        })
        assert r.status == 200, await r.text()

        a, b = await asyncio.gather(
            client.post("/api/mints", json={
                "锁定编号": 锁定编号,
                "目标交易哈希": "0xrace0011aaaaaaaaaaaaaaaaaaaaaaaaaaaa",
                "金额": 6.5,
            }),
            client.post("/api/mints", json={
                "锁定编号": 锁定编号,
                "目标交易哈希": "0xrace0012bbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                "金额": 6.5,
            }),
        )
        assert sorted([a.status, b.status]) == [200, 400], (
            a.status, b.status, await a.text(), await b.text()
        )
        conn = 连接()
        try:
            rows = conn.execute(
                "SELECT * FROM 铸入账 WHERE 锁定编号=? AND 状态='已铸入'", (锁定编号,)
            ).fetchall()
        finally:
            conn.close()
        assert len(rows) == 1, [dict(x) for x in rows]
    finally:
        await client.close()
