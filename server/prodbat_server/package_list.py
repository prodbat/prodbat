"""A package list that has stopped arriving. Prodbat only knows a site's
packages when the site sends them (`npx prodbat deps`), so a list that was
sent once at setup and never again goes quietly out of date: new packages
aren't checked and removed ones still are. When the list is over a month old
and the site is still in use, that needs a look, worded for the coding
agent that can fix it. A fresh list closes it."""

import datetime as dt

from sqlalchemy import func, select

from .config import Settings
from .incidents import report, resolve
from .models import Incident, Pageview, Project

OLD_AFTER = dt.timedelta(days=30)
IN_USE = dt.timedelta(days=7)
KIND = "package_list"

TODO = ("Add `npx prodbat deps` to the build or deploy step, after the packages are installed, so every deploy "
        "sends the current list. Run it once now as well.")


async def check_list_age(db, project: Project, settings: Settings, now: dt.datetime) -> None:
    sent = project.dependencies_sent_at
    open_one = await db.scalar(select(Incident).where(Incident.project_id == project.id, Incident.kind == KIND,
                                                      Incident.ended_at.is_(None)))
    fresh = sent is None or now - sent < OLD_AFTER
    in_use = await db.scalar(select(func.count()).where(Pageview.project_id == project.id,
                                                        Pageview.ts >= now - IN_USE).limit(1)) > 0
    if fresh or not in_use:
        if open_one is not None and fresh:
            resolve(db, project, open_one, settings, now)
        return
    days = (now - sent).days
    await report(db, project, settings, kind=KIND, level="look",
                 title="The package list is out of date",
                 what=f"Prodbat last got {project.domain}'s package list {days} days ago, so packages added since "
                      "aren't checked for security problems, and removed ones still are.",
                 who="Nobody yet. It means a security problem in a new package would go unnoticed.",
                 todo=TODO, started_at=now, data={"sent": sent.isoformat(), "days": days})
