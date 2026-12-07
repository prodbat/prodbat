"""One-off emails around setup: "Prodbat is watching yourapp.com" when the
first visitor arrives; "What Prodbat found on yourapp.com" a day later, with
everything it turned up straight away (problems, packages to update, when the
certificate and domain run out), so the owner sees the value on day one; and
"Prodbat hasn't heard from yourapp.com yet" if a day passes with nothing at
all. Each goes once, and only to a project with an address to send to and
monitoring switched on."""

import datetime as dt

from sqlalchemy import func, select

from . import dependencies
from . import email_html as eh
from .config import Settings
from .incidents import queue_email
from .models import Dependency, Project
from .summary import Summary, gather
from .words import clock, day, plural

NUDGE_AFTER = dt.timedelta(hours=24)
FIRST_LOOK_AFTER = dt.timedelta(hours=24)
MOST_LISTED = 8


def live_email(project: Project, settings: Settings, packages: int) -> tuple[str, str]:
    page = f"{settings.base}/d/{project.page_token}"
    minutes = max(1, project.check_every_seconds // 60)
    watched = [
        f"Your site is loaded from outside every {'minute' if minutes == 1 else f'{minutes} minutes'}.",
        "A failure on checkout or sign-in emails you the first time it happens.",
    ]
    if packages:
        watched.append(f"{plural(packages, 'package')} are checked every day for security problems and end of support.")
    watched.append("Every Monday you'll get a short summary.")
    body = "\n".join([
        f"Your first visitor arrived at {clock(project.first_data_at, project.timezone)}, so Prodbat is live on {project.domain}.",
        "",
        "From now on:",
        *[f"  - {line}" for line in watched],
        "",
        "To see what an alert looks like and make sure it reaches your inbox, send yourself a test:",
        f"  {page}/settings#test-alert",
        "",
        f"Your page: {page}",
    ])
    return f"Prodbat is watching {project.domain}", body


def nudge_email(project: Project, settings: Settings) -> tuple[str, str]:
    body = "\n".join([
        f"Prodbat was set up for {project.domain} yesterday but no data has arrived, so nothing is being "
        "watched yet.",
        "",
        "It's usually one of two things: the change wasn't deployed, or PRODBAT_KEY isn't set in your host's "
        "environment variables.",
        "",
        "Paste this into your coding agent and it will find out which:",
        "",
        "    Run npx prodbat verify and fix what it reports.",
        "",
        f"Your page: {settings.base}/d/{project.page_token}",
    ])
    return f"Prodbat hasn't heard from {project.domain} yet", body


def first_look_email(project: Project, s: Summary, packages: dict, settings: Settings,
                     now: dt.datetime) -> tuple[str, str, str]:
    page = f"{settings.base}/d/{project.page_token}"
    fix = [f"{p.title} {p.detail}".strip() for p in s.problems if p.level in ("broken", "look")]
    someday = list(s.coming_up)

    checked = []
    if s.checks:
        checked.append(f"Loaded your site from outside {plural(s.checks, 'time')}.")
    if packages["total"]:
        found = packages["problems"]
        checked.append(f"Checked {plural(packages['total'], 'package')} for security problems and end of support: "
                       + ("none need attention." if not found else f"{found:,} need attention."))
    dates = []
    if project.cert_expires_at:
        dates.append(f"your certificate is good until {day(project.cert_expires_at)} {project.cert_expires_at.year}")
    if project.domain_expires_at:
        dates.append(f"your domain is registered until {day(project.domain_expires_at)} "
                     f"{project.domain_expires_at.year}")
    if dates:
        checked.append(f"Looked up the dates: {' and '.join(dates)}.")

    if fix:
        subject = f"Prodbat found {plural(len(fix), 'thing')} to fix on {project.domain}"
    elif someday:
        subject = f"What Prodbat found on {project.domain} in its first day"
    else:
        subject = f"{project.domain} after a day with Prodbat: nothing to fix"

    lines = [f"Prodbat has been watching {project.domain} for a day. Here is what it found.", ""]
    if fix:
        lines += ["Worth fixing now:"] + [f"  - {line}" for line in fix[:MOST_LISTED]]
        if len(fix) > MOST_LISTED:
            lines.append(f"  - and {len(fix) - MOST_LISTED:,} more on your page.")
        lines.append("")
    if someday:
        lines += ["Worth doing someday:"] + [f"  - {line}" for line in someday[:MOST_LISTED]]
        if len(someday) > MOST_LISTED:
            lines.append(f"  - and {len(someday) - MOST_LISTED:,} more on your page.")
        lines.append("")
    if not fix and not someday:
        lines += ["Nothing needs fixing. That's the good outcome: from now on you only hear from Prodbat when "
                  "something changes.", ""]
    if checked:
        lines += ["What Prodbat did:"] + [f"  - {line}" for line in checked] + [""]
    if fix or someday:
        lines += ["Your coding agent can work through these, and Prodbat checks the live site again before calling "
                  "each one fixed. Ask it:",
                  "    What does Prodbat say needs fixing? Fix the most important thing.", ""]
    lines += [f"Your page: {page}"]

    fixing = [p for p in s.problems if p.level in ("broken", "look")]
    prompt = (f"Prodbat found {plural(len(fix), 'thing')} to fix on {project.domain}. Go through them with Prodbat, "
              f"most important first: get the details, find the cause, fix it, and ask Prodbat to check each fix on "
              f"the live site.")
    if fix:
        headline = f"{plural(len(fix), 'thing')} to fix."
    elif someday:
        headline = "Nothing urgent. A few things for someday."
    else:
        headline = "Nothing to fix."
    blocks = [eh.band("ink", eyebrow=f"Day one on {project.domain}", headline=headline,
                      sub=f"Prodbat has watched {project.domain} for a day. Here's everything it found, so you know "
                          f"where you stand before anything breaks.")]
    if fixing:
        blocks.append(eh.items("Worth fixing now", [
            {**eh.chip("Broken" if p.level == "broken" else "Needs a look", p.level), "bold": p.title,
             "text": p.detail} for p in fixing[:MOST_LISTED]]))
    if someday:
        blocks.append(eh.items("Worth doing someday", [{"text": line} for line in someday[:MOST_LISTED]]))
    if not fix and not someday:
        blocks.append(eh.text("That's the good outcome: from now on you only hear from Prodbat when something "
                              "changes."))
    if checked:
        blocks.append(eh.did("What Prodbat did", checked))
    if fix:
        blocks.append(eh.agent(prompt, f"{page}/copy/all"))
    blocks.append(eh.button(f"Open {project.domain} on Prodbat", page))
    html = eh.render(subject, blocks, preheader=lines[0],
                     footer=["From now on you only hear from Prodbat when something changes, and every Monday with "
                             "the week."], footnote=f"Watching {project.domain}")
    return subject, "\n".join(lines), html


async def send_setup_emails(sessions, settings: Settings, now: dt.datetime | None = None) -> int:
    now = now or dt.datetime.now(dt.UTC)
    queued = 0
    async with sessions() as db:
        ready = select(Project).where(Project.alert_email.is_not(None), Project.paused_at.is_(None))
        for project in (await db.scalars(ready.where(
                Project.first_data_at.is_not(None), Project.live_email_at.is_(None))
                .with_for_update(skip_locked=True))).all():
            packages = await db.scalar(select(func.count()).select_from(Dependency)
                                       .where(Dependency.project_id == project.id)) or 0
            queue_email(db, project, settings, *live_email(project, settings, packages))
            project.live_email_at = now
            queued += 1
        for project in (await db.scalars(ready.where(
                Project.live_email_at.is_not(None), Project.first_look_email_at.is_(None),
                Project.first_data_at < now - FIRST_LOOK_AFTER)
                .with_for_update(skip_locked=True))).all():
            summary = await gather(db, project, now)
            packages = await dependencies.table(db, project)
            subject, body, html = first_look_email(project, summary, packages, settings, now)
            queue_email(db, project, settings, subject, body, html=html)
            project.first_look_email_at = now
            queued += 1
        for project in (await db.scalars(ready.where(
                Project.first_data_at.is_(None), Project.first_server_at.is_(None),
                Project.nudge_email_at.is_(None), Project.created_at < now - NUDGE_AFTER)
                .with_for_update(skip_locked=True))).all():
            queue_email(db, project, settings, *nudge_email(project, settings))
            project.nudge_email_at = now
            queued += 1
        await db.commit()
    return queued
