import asyncio
import json
import uuid
from typing import Optional

import httpx
from fastapi import Response
from pydantic import BaseModel


LOCAL_NODE = {"id": "local", "name": "Local", "url": "", "status": "online"}


class RegisterNodeRequest(BaseModel):
    name: str
    url: str
    token: str


class RotateTokenRequest(BaseModel):
    token: str


async def nodes_get_all(storage_nodes_get_all) -> list:
    return await storage_nodes_get_all()


async def node_get(storage_node_get, node_id: str) -> Optional[dict]:
    return await storage_node_get(node_id)


async def node_save(storage_node_save, node: dict):
    await storage_node_save(node)


async def node_delete(storage_node_delete, node_id: str):
    await storage_node_delete(node_id)


async def list_nodes_impl(storage_nodes_get_all):
    remote = await nodes_get_all(storage_nodes_get_all)
    safe = [{"id": n["id"], "name": n["name"], "url": n["url"], "status": n.get("status", "unknown")} for n in remote]
    return {"nodes": [LOCAL_NODE] + safe}


async def register_node_impl(req: RegisterNodeRequest, *, storage_node_save):
    url = req.url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(f"{url}/api/health")
            resp.raise_for_status()
            health = resp.json()
    except Exception as e:
        return Response(
            content=json.dumps({"ok": False, "error": f"Health check failed: {e}"}),
            status_code=400,
            media_type="application/json",
        )

    node_id = health.get("node_id", str(uuid.uuid4()))
    node = {
        "id": node_id,
        "name": req.name or health.get("name", node_id),
        "url": url,
        "token": req.token,
        "status": "online",
    }
    await node_save(storage_node_save, node)
    return {"ok": True, "node": {"id": node_id, "name": node["name"], "url": url, "status": "online"}}


async def delete_node_impl(node_id: str, *, storage_node_delete):
    await node_delete(storage_node_delete, node_id)
    return {"ok": True}


async def rotate_node_token_impl(node_id: str, req: RotateTokenRequest, *, storage_node_get, storage_node_save):
    node = await node_get(storage_node_get, node_id)
    if not node:
        return Response(status_code=404)
    url = node["url"].rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                f"{url}/api/health",
                headers={"Authorization": f"Bearer {req.token}"},
            )
            resp.raise_for_status()
    except Exception as e:
        return Response(
            content=json.dumps({"ok": False, "error": f"Node unreachable with new token: {e}"}),
            status_code=400,
            media_type="application/json",
        )
    node["token"] = req.token
    await node_save(storage_node_save, node)
    return {"ok": True}


async def node_health_loop(storage_nodes_get_all, storage_node_save):
    while True:
        await asyncio.sleep(60)
        try:
            nodes = await nodes_get_all(storage_nodes_get_all)
            for node in nodes:
                url = node.get("url", "").rstrip("/")
                if not url:
                    continue
                try:
                    async with httpx.AsyncClient(timeout=5) as client:
                        resp = await client.get(f"{url}/api/health")
                        status = "online" if resp.status_code == 200 else "offline"
                except Exception:
                    status = "offline"
                if node.get("status") != status:
                    node["status"] = status
                    await node_save(storage_node_save, node)
        except Exception:
            pass
