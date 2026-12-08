"""The backend's only way to the agent: its web service."""

import logging
import os
from functools import cache

import httpx
from fastapi import HTTPException

logger = logging.getLogger(__name__)


@cache
def client() -> httpx.Client:
    """Return the client for the agent's service."""
    url = os.getenv("UNDERCOVER_AGENT", "http://127.0.0.1:8002")
    return httpx.Client(base_url=url, timeout=10)


def status() -> dict[str, bool]:
    """Say whether the agent is up, and whether it is working."""
    try:
        health = client().get("/health", timeout=2).raise_for_status().json()
    except httpx.HTTPError:
        return {"up": False, "working": False}
    return {"up": True, "working": health["working"]}


def start(path: str) -> dict[str, str]:
    """Ask the agent to start some work, or say why it cannot."""
    try:
        response = client().post(path)
    except httpx.TransportError as error:
        raise HTTPException(503, "The agent is not running") from error
    if response.status_code == httpx.codes.CONFLICT:
        raise HTTPException(409, response.json()["detail"])
    response.raise_for_status()
    return {"status": "started"}


def resume(claim_id: str) -> None:
    """Tell the agent a claim was signed off. The sign-off stands either way."""
    try:
        client().post(f"/claims/{claim_id}/resume").raise_for_status()
    except httpx.HTTPError:
        logger.warning(
            "The agent was not reached; its next run will pick up %s", claim_id
        )
