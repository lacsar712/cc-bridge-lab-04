"""甲：铸入写口必须先查通过证明。

复现链：夹具键事故（夹具键待证直铸）→ 关掉桥规“铸入须先证明”也不能绕过证明单。
本支在修前应红：待证锁定照旧铸入成功，且写口从不查证明单。
"""
import pytest

from app.db import 连接


async def _login(client):
    res = await client.post("/api/login", json={"账号": "admin", "密码": "123456"})
    assert res.status == 200


async def _装载待证夹具(client) -> dict:
    r = await client.post("/api/locks/fixture", json={
        "走廊编号": "CR-ETH-BSC",
        "夹具名": "锁定样例_待证直铸.json",
    })
    assert r.status == 200, await r.text()
    data = await r.json()
    assert data["成功"] == 1, data
    return {"锁定编号": data["新建"][0]}


@pytest.mark.asyncio
async def test_待证锁定关规后仍铸入须当场拒(app_client):
    client = await app_client()
    try:
        await _login(client)
        lock = await _装载待证夹具(client)

        # 把“铸入须先证明”关掉，模拟想从前端开关绕开
        r = await client.post("/api/rules", json={"键": "铸入须先证明", "值": "关"})
        assert r.status == 200, await r.text()

        r = await client.post("/api/mints", json={
            "锁定编号": lock["锁定编号"],
            "目标交易哈希": "0xfeed0001aaaaaaaaaaaaaaaaaaaaaaaaaaaa",
            "金额": 6.5,
        })
        # 待证未经证明，写口必须当场拒（中文可见），不能因桥规开关而放行
        assert r.status == 400, await r.text()
        err = (await r.json())["错误"]
        assert ("待证禁铸" in err) or ("未通过证明" in err), err

        # 库里不得留下已铸行
        conn = 连接()
        try:
            rows = conn.execute(
                "SELECT * FROM 铸入账 WHERE 锁定编号=?", (lock["锁定编号"],)
            ).fetchall()
        finally:
            conn.close()
        assert rows == [], [dict(x) for x in rows]

        # 锁定仍待证，不能因失败尝试被改动
        locks = (await (await client.get("/api/locks")).json())["列表"]
        row = [x for x in locks if x["编号"] == lock["锁定编号"]][0]
        assert row["状态"] == "待证"

        # 铸入账详情要写得出“待证禁铸”
        r = await client.get(
            "/api/mints/eligibility?锁定编号=" + lock["锁定编号"]
        )
        assert r.status == 200, await r.text()
        detail = await r.json()
        assert detail["铸入资格"] == "待证禁铸", detail
        assert "待证禁铸" in detail["说明"]
    finally:
        await client.close()


@pytest.mark.asyncio
async def test_已证无通过证明也不得铸(app_client):
    """状态漂移到“已证”但没有通过证明单时，写口以证明单为准。"""
    client = await app_client()
    try:
        await _login(client)
        lock = await _装载待证夹具(client)

        # 直接改库模拟历史遗留漂移：锁定显示已证，但证明单没有通过记录
        conn = 连接()
        try:
            conn.execute(
                "UPDATE 锁定收据 SET 状态='已证' WHERE 编号=?", (lock["锁定编号"],)
            )
            conn.commit()
        finally:
            conn.close()

        r = await client.post("/api/mints", json={
            "锁定编号": lock["锁定编号"],
            "目标交易哈希": "0xfeed0002bbbbbbbbbbbbbbbbbbbbbbbbbbbb",
            "金额": 6.5,
        })
        assert r.status == 400, await r.text()
        assert "未通过证明" in (await r.json())["错误"]
    finally:
        await client.close()
