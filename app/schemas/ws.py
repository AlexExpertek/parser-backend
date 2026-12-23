from typing import Any, Literal

from pydantic import BaseModel


class WsEvent(BaseModel):
    seq: int
    type: str
    run_id: int
    data: dict[str, Any]
    ts: str


class WsCommand(BaseModel):
    action: Literal["cancel"]
