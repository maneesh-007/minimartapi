import asyncio
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from notifications.sse_manager import admin_notification_broker, format_sse
from utility import get_current_admin
from models.sql.admin import Admin
admin_notification_routes = APIRouter(
    prefix="/notifications",
    tags=["Admin Notifications"],
)


@admin_notification_routes.get("/stream")
async def stream_admin_notifications(
    request: Request,
    _admin : Admin = Depends(get_current_admin),
):
    
    queue = await admin_notification_broker.subscribe()

    async def event_generator():
        try:
            yield format_sse(
                "connected",
                {
                    "status": "connected",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
            )

            while True:
                if await request.is_disconnected():
                    break

                try:
                    message = await asyncio.wait_for(queue.get(), timeout=20.0)
                    data = message["data"]
                    yield format_sse(
                        message["event"],
                        data,
                        event_id=str(data.get("id", "")),
                    )
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            await admin_notification_broker.unsubscribe(queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )