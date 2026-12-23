from typing import Any

from app.schemas.run import RunLogResponse, RunResponse


def build_snapshot(run: Any, logs: list[Any]) -> dict[str, Any]:
    return {
        "type": "snapshot",
        "run_id": run.id,
        "data": {
            "run": RunResponse.model_validate(run).model_dump(mode="json"),
            "logs": [RunLogResponse.model_validate(log).model_dump(mode="json") for log in logs],
        },
    }
