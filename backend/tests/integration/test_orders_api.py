"""订单列表接口集成测试：用户隔离、排序、分页与参数校验。"""

from __future__ import annotations

from typing import Any

import pytest

pytestmark = pytest.mark.integration


async def test_list_orders_returns_current_user_orders(api_env: Any) -> None:
    """demo1 返回自己的 5 笔订单，按创建时间倒序并带商品摘要。"""
    response = await api_env.client.get("/api/v1/orders", headers=api_env.auth())
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["total"] == 5
    assert [item["order_no"] for item in data["items"]] == [
        "1005",
        "1001",
        "1002",
        "1010",
        "1003",
    ]
    first = data["items"][0]
    assert first["order_status_label"] == "在途"
    assert first["total_paid"] == "159.00"
    assert first["item_count"] == 1
    assert [item["name"] for item in first["items"]] == ["双肩包"]


async def test_list_orders_paginates(api_env: Any) -> None:
    """第二页只返回该页订单，total 仍为当前用户订单总数。"""
    response = await api_env.client.get(
        "/api/v1/orders?page=2&page_size=2", headers=api_env.auth()
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["total"] == 5
    assert [item["order_no"] for item in data["items"]] == ["1002", "1010"]


async def test_list_orders_is_user_scoped(api_env: Any) -> None:
    """demo2 不能看到 demo1 的订单，只能看到自己的订单。"""
    token = await api_env.login("demo2")
    response = await api_env.client.get("/api/v1/orders", headers=api_env.auth(token))
    assert response.status_code == 200, response.text
    order_nos = [item["order_no"] for item in response.json()["data"]["items"]]
    assert "1001" not in order_nos
    assert "1004" in order_nos


async def test_list_orders_requires_auth_and_valid_page(api_env: Any) -> None:
    """未登录返回 401；非法分页返回 400 并包含字段级 errors。"""
    assert (await api_env.client.get("/api/v1/orders")).status_code == 401

    invalid = await api_env.client.get(
        "/api/v1/orders?page_size=0", headers=api_env.auth()
    )
    assert invalid.status_code == 400
    assert invalid.json()["errors"][0]["field"] == "query.page_size"
