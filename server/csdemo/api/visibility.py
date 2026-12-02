"""Who may see which clip / render job (security review M4).

Policy (the owner's group of friends): a user sees what they requested plus what
its owner marked as shared; the admin sees everything. A montage result clip is
shared when its job is shared.
"""

from __future__ import annotations

from sqlalchemy import false, or_, select
from sqlalchemy.orm import Session

from .auth import User
from .models_clips import Clip
from .models_montage import RenderJob


def _shared_job_outputs():
    return select(RenderJob.output_clip_id).where(RenderJob.shared.is_(True), RenderJob.output_clip_id.is_not(None))


def clip_filter(user: User):
    """WHERE clause for the clips ``user`` may see (None: no restriction)."""
    if user.is_admin:
        return None
    mine = Clip.requested_by == user.steamid if user.steamid else false()
    return or_(mine, Clip.shared.is_(True), Clip.id.in_(_shared_job_outputs()))


def can_see_clip(db: Session, clip: Clip, user: User) -> bool:
    if user.is_admin or (user.steamid and clip.requested_by == user.steamid) or clip.shared:
        return True
    return db.scalars(_shared_job_outputs().where(RenderJob.output_clip_id == clip.id).limit(1)).first() is not None


def job_filter(user: User):
    if user.is_admin:
        return None
    mine = RenderJob.requested_by == user.steamid if user.steamid else false()
    return or_(mine, RenderJob.shared.is_(True))


def can_see_job(job: RenderJob, user: User) -> bool:
    return bool(user.is_admin or (user.steamid and job.requested_by == user.steamid) or job.shared)


def can_edit(owner: str | None, user: User) -> bool:
    return bool(user.is_admin or (user.steamid and owner == user.steamid))
