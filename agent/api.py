"""The agent's only way to UnderCover: the backend's API."""

import os
from functools import cache
from typing import Any

import httpx
from langchain_core.tools import StructuredTool, ToolException


class ApiError(ToolException):
    """The backend refused a request."""


@cache
def backend() -> httpx.Client:
    """Return the client for the UnderCover backend."""
    url = os.getenv("UNDERCOVER_API", "http://127.0.0.1:8000")
    return httpx.Client(base_url=url, timeout=60)


def call(method: str, path: str, body: dict[str, Any] | None = None) -> Any:  # noqa: ANN401
    """Call the backend: a refusal raises ApiError, a server error raises."""
    response = backend().request(method, path, json=body)
    if response.status_code >= 500:  # noqa: PLR2004
        response.raise_for_status()
    if response.status_code >= 400:  # noqa: PLR2004
        raise ApiError(f"{response.status_code}: {response.json()['detail']}")
    return response.json()


def api_tool(function: Any, parse_docstring: bool = False) -> StructuredTool:  # noqa: ANN401
    """Make a tool whose backend refusals go back to the model as text."""
    return StructuredTool.from_function(
        function, handle_tool_error=True, parse_docstring=parse_docstring
    )
