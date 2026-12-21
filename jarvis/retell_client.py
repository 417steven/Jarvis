"""Retell AI：發起外撥電話。"""
from __future__ import annotations

import httpx

from .config import settings
from .retell_setup import agent_id

RETELL_API = "https://api.retellai.com"


async def create_phone_call(to_number: str, dynamic_vars: dict[str, str], metadata: dict) -> dict:
    payload = {
        "from_number": settings.retell_from_number,
        "to_number": to_number,
        "override_agent_id": agent_id(),
        # Retell 的 dynamic variables 值必須是字串
        "retell_llm_dynamic_variables": {k: str(v) for k, v in dynamic_vars.items()},
        "metadata": metadata,
    }
    async with httpx.AsyncClient(timeout=30) as client:
        r = await client.post(
            f"{RETELL_API}/v2/create-phone-call",
            json=payload,
            headers={"Authorization": f"Bearer {settings.retell_api_key}"},
        )
        r.raise_for_status()
        return r.json()
