from fastapi import APIRouter

from api.v1 import (
    auth,
    confidential,
    conflicts,
    insights,
    meeting_recordings,
    meetings,
    member_portal,
    members,
    reminders,
    stats,
    transcripts,
    users,
)
from routes.health import router as health_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(users.router)
api_router.include_router(member_portal.router)
api_router.include_router(members.router)
api_router.include_router(meetings.router)
api_router.include_router(meeting_recordings.router)
api_router.include_router(transcripts.router)
api_router.include_router(stats.router)
api_router.include_router(insights.router)
api_router.include_router(conflicts.router)
api_router.include_router(reminders.router)
api_router.include_router(confidential.router)
