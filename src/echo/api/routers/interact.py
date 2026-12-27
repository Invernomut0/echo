"""Interact router — /api/interact (SSE streaming) and /api/chat (sync)."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from echo.api.schemas import ChatRequest, ChatResponse
from echo.core.pipeline import pipeline

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["interact"])


@router.post("/chat", response_model=ChatResponse)
async def chat(body: ChatRequest) -> ChatResponse:
    """Synchronous single-turn interaction."""
    record = await pipeline.interact(body.message, body.history)
    return ChatResponse(
        interaction_id=record.id,
        response=record.assistant_response,
        meta_state=pipeline.meta_state,
        memories_used=len(record.memories_retrieved),
        timestamp=record.created_at,
    )


@router.post("/interact")
async def interact_stream(body: ChatRequest) -> StreamingResponse:
    """SSE streaming interaction."""

    def event(kind: str, **data: Any) -> str:
        return f"data: {json.dumps({'type': kind, **data})}\n\n"

    async def event_stream() -> AsyncIterator[str]:
        # aclosing: when the user presses stop the client disconnects, and the turn must
        # end right then instead of holding the pipeline until garbage collection.
        try:
            async with aclosing(pipeline.stream_interact(body.message, body.history)) as items:
                async for item in items:
                    if isinstance(item, str):
                        yield event("delta", content=item)
                    elif "_status" in item:
                        yield event("status", message=item["_status"])
                    elif "_step" in item:
                        yield event("step", step=item["_step"])
                    elif "_thinking" in item:
                        yield event("thinking", **item["_thinking"])
        except Exception as exc:  # noqa: BLE001 — reported to the user in the chat
            logger.exception("Interaction failed")
            yield event("error", content=str(exc) or type(exc).__name__)
            return
        turn = pipeline.last_turn
        if turn is None:
            return
        yield event(
            "done",
            interaction_id=turn.id,
            # mode="json": json.dumps cannot handle datetimes
            meta_state=pipeline.meta_state.model_dump(mode="json"),
            memory_sources=turn.memory_sources,
            pipeline_trace=turn.trace,
            tools_used=turn.metrics.tools,
            agents=turn.metrics.agents,
            total_ms=turn.metrics.total_ms,
        )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/pipeline/trace")
async def get_pipeline_trace() -> dict:
    """Return the pipeline trace from the last interaction.

    Includes pre-interact data (learning priors, workspace items, personalization)
    and post-interact data (drive scores, prediction error) once async processing completes.
    The ``post_interact_complete`` field indicates if post-processing has finished.
    """
    return pipeline.last_turn.trace if pipeline.last_turn else {}
