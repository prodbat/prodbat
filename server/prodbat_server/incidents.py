"""Opening and closing problems, and the emails that go with them.

Every alert answers four questions in the same order: what broke, since
when, who is affected, what to do. There are two subject prefixes,
"Broken:" and "Needs a look:", and "Working again:" closes a broken one
in the same thread.
"""

import datetime as dt
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .config import Settings
from .models import Email, Incident, Mute, Project
from . import email_html as eh
from . import github, push, slack, telegram, webhooks
from .texts import queue_text
from .words import clock, lasted

PREFIX = {"broken": "Broken", "look": "Needs a look"}


def agent_prompt(project: Project, incident: Incident) -> str:
    """What the owner pastes into their coding agent: it names this problem's own task."""
    from .tasks import from_incident
    task = from_incident(incident) if incident.id is not None else None
    if task is None:
        return (f"{project.domain} has a problem: {incident.title}. Run `npx prodbat next` in this project for the "
                f"steps and the evidence, check them against the code before changing anything, fix it and ship "
                f"the fix the way this project usually ships, then run `npx prodbat done` with the task id it printed.")
    return (f"{project.domain} has a problem: {incident.title}. Run `npx prodbat task {task.id}` in this project for "
            f"the steps and the evidence, check them against the code before changing anything, fix it and ship the "
            f"fix the way this project usually ships, then run `npx prodbat done {task.id}`.")


def email_prompt(project: Project, incident: Incident) -> tuple[str, str | None]:
    """The line an alert email gives the owner for their coding agent, and the
    address of the page that copies it in one tap. The agent knows how to reach
    Prodbat (its MCP tools or `npx prodbat`) from what setup wrote into the project."""
    from .tasks import from_incident
    task = from_incident(incident) if incident.id is not None else None
    named = f" (task {task.id})" if task else ""
    prompt = (f"Prodbat found a problem on {project.domain}: {incident.title}{named}. Get the details and evidence "
              f"from Prodbat, find the cause before changing anything, fix it, then ask Prodbat to check the live "
              f"site.")
    return prompt, (f"/d/{project.page_token}/copy/{task.id}" if task else None)


def new_message_id(settings: Settings) -> str:
    host = settings.mail_from.rsplit("@", 1)[-1].strip("> ") or "localhost"
    return f"<{uuid.uuid4().hex}@{host}>"


def queue_email(db: AsyncSession, project: Project, settings: Settings, subject: str, body: str,
                in_reply_to: str | None = None, sender_name: str = "Prodbat", html: str | None = None) -> str | None:
    if not project.alert_email or project.paused_at is not None:
        return None
    message_id = new_message_id(settings)
    db.add(Email(project_id=project.id, to=project.alert_email, subject=subject, body=body, html=html,
                 message_id=message_id, in_reply_to=in_reply_to, sender_name=sender_name))
    return message_id


DEFAULT_TODO = "Ask your coding agent to fix it with the line below, or roll back your last deploy."


def alert_body(project: Project, incident: Incident, settings: Settings) -> str:
    todo = incident.todo or DEFAULT_TODO
    return "\n".join([
        f"What broke: {incident.what}",
        f"Since when: {clock(incident.started_at, project.timezone)}.",
        f"Who is affected: {incident.who}",
        f"What to do: {todo}",
        "",
        "Say this to your coding agent:",
        "",
        f"    {email_prompt(project, incident)[0]}",
        "",
        f"Your page: {settings.base}/d/{project.page_token}",
        "",
        "If this problem happens again, future alerts will be joined to this thread.",
        "If this is not a problem, open your page and press \"This is fine, stop telling me\".",
    ])


def alert_html(project: Project, incident: Incident, settings: Settings, subject: str) -> str:
    since = clock(incident.started_at, project.timezone)
    prompt, copy = email_prompt(project, incident)
    page = f"{settings.base}/d/{project.page_token}"
    after = ("If this problem happens again, future alerts will be joined to this thread. When it works again, you "
             "get one more email here." if incident.level == "broken" else
             "If this problem happens again, future alerts will be joined to this thread. \"Needs a look\" never "
             "texts you and never wakes you up.")
    blocks = [
        eh.band(incident.level, eyebrow=f"Since {since}",
                big=f"{project.domain} {'is broken' if incident.level == 'broken' else 'needs a look'}.",
                headline=incident.title.rstrip(".") + "."),
        eh.rows(("What broke", incident.what), ("Since when", f"{since}."), ("Who", incident.who),
                ("What to do", incident.todo or DEFAULT_TODO)),
        eh.agent(prompt, settings.base + copy if copy else None),
        eh.button(f"Open {project.domain} on Prodbat", page, "solid" if incident.level == "broken" else "ghost"),
    ]
    return eh.render(subject, blocks, preheader=incident.what, footer=[after],
                     footer_links=[("This is fine, stop telling me", page), ("Alert settings", f"{page}/settings")],
                     footnote=f"Watching {project.domain}")


def queue_alert(db: AsyncSession, project: Project, incident: Incident, settings: Settings,
                updated: bool = False) -> None:
    subject = f"{PREFIX[incident.level]}: {incident.title} on {project.domain}"
    message_id = queue_email(db, project, settings, subject, alert_body(project, incident, settings),
                             in_reply_to=incident.message_id,
                             html=alert_html(project, incident, settings, subject))
    incident.message_id = incident.message_id or message_id
    slack.post_alert(db, project, incident, settings, PREFIX[incident.level], incident.todo or DEFAULT_TODO,
                     agent_prompt(project, incident), clock(incident.started_at, project.timezone))
    telegram.post_alert(db, project, incident, settings, PREFIX[incident.level], incident.todo or DEFAULT_TODO,
                        agent_prompt(project, incident), clock(incident.started_at, project.timezone))
    push.post_alert(db, project, incident, settings, PREFIX[incident.level])
    webhooks.post_alert(db, project, incident, settings, updated)
    github.post_alert(db, project, incident, settings)
    if incident.level == "broken":  # texts only when customers are affected now
        queue_text(db, project, settings, f"Prodbat. {subject}. Since {clock(incident.started_at, project.timezone)}. "
                                          f"{settings.base}/d/{project.page_token}")


# A problem the coding agent dismissed comes back once it reaches at least
# this many visitors (or server errors) and twice what it had then.
DISMISS_REGROW = 10


async def is_muted(db: AsyncSession, project: Project, kind: str, key: str) -> bool:
    return await db.scalar(select(Mute.id).where(Mute.project_id == project.id, Mute.kind == kind,
                                                 Mute.key == key)) is not None


async def report(db: AsyncSession, project: Project, settings: Settings, *, kind: str, key: str = "",
                 level: str, title: str, what: str, who: str, todo: str = "",
                 started_at: dt.datetime, gather: list | None = None, data: dict | None = None,
                 reach: int | None = None) -> Incident | None:
    """Say that something is wrong. Opens a problem and emails once; while
    it stays open, later calls only refresh the wording, except that a
    'look' that becomes 'broken' is emailed again.

    With `gather`, a new problem is added to that list instead of being
    emailed, so the caller can send several as one email (see `digest`)."""
    mute = await db.scalar(select(Mute).where(Mute.project_id == project.id, Mute.kind == kind, Mute.key == key))
    if mute is not None:
        # The owner's "this is fine" is for good. The agent's dismissal holds while the
        # problem stays small, and ends if it grows or starts breaking the site.
        grown = reach is not None and reach >= max(2 * (mute.reach or 0), DISMISS_REGROW)
        if mute.by != "agent" or not (grown or level == "broken"):
            return None
        data = {**(data or {}), "dismissed": mute.reason, "dismissed_reach": mute.reach}
        await db.delete(mute)
    incident = await db.scalar(select(Incident).where(
        Incident.project_id == project.id, Incident.kind == kind, Incident.key == key,
        Incident.ended_at.is_(None)))
    if incident is None:
        incident = Incident(project_id=project.id, kind=kind, key=key, level=level, title=title, what=what,
                            who=who, todo=todo, started_at=started_at, data=data or {})
        db.add(incident)
        await db.flush()  # the id names its task in the prompt for the coding agent
        if gather is None:
            queue_alert(db, project, incident, settings)
        else:
            gather.append(incident)
        return incident
    worse = incident.level == "look" and level == "broken"
    if worse or incident.level == level:
        incident.title, incident.what, incident.who, incident.todo = title, what, who, todo
        outage = incident.data.get("outage")
        incident.data = {**(data or incident.data), **({"outage": outage} if outage else {})}
    if worse:
        incident.level = "broken"
        if gather is None:
            queue_alert(db, project, incident, settings, updated=True)
        elif incident not in gather:
            gather.append(incident)
    return incident


# ---- outages ------------------------------------------------------------------
# When the server or the database has a blip, every page hit in that minute
# fails at once. That is one problem with one cause, so it is one email: when a
# pass finds OUTAGE_AT or more new problems, they are sent together, and new
# ones in the next OUTAGE_WINDOW join it without another email. One "Working
# again" follows once all of them have stopped.
OUTAGE_AT = 3
OUTAGE_WINDOW = dt.timedelta(minutes=30)
OUTAGE_LISTED = 8


def current_outage(open_: list[Incident], now: dt.datetime) -> dict | None:
    """The outage still being reported, from the open problems that belong to it."""
    found = [i.data["outage"] for i in open_ if (i.data or {}).get("outage")]
    found = [o for o in found if dt.datetime.fromisoformat(o["at"]) >= now - OUTAGE_WINDOW]
    return max(found, key=lambda o: o["at"]) if found else None


def alert_many(db: AsyncSession, project: Project, new: list[Incident], settings: Settings,
               open_: list[Incident], now: dt.datetime) -> None:
    """The alerts for the problems one pass opened or made worse: one email each,
    or, when many arrive at once, one for all of them."""
    if not new:
        return
    outage = current_outage(open_, now)
    if outage is None and len(new) < OUTAGE_AT:
        for incident in new:
            queue_alert(db, project, incident, settings, updated=incident.message_id is not None)
        return
    broken = [i for i in new if i.level == "broken"]
    if outage is None or (broken and outage["level"] == "look"):
        everyone = new + [i for i in open_ if outage and (i.data or {}).get("outage", {}).get("id") == outage["id"]]
        outage = _outage_email(db, project, everyone, settings, now, outage)
    for incident in new:
        incident.data = {**(incident.data or {}), "outage": outage}
        incident.message_id = incident.message_id or outage["id"]
        webhooks.post_alert(db, project, incident, settings)  # agents still get each one as a task


def _outage_email(db: AsyncSession, project: Project, incidents: list[Incident], settings: Settings,
                  now: dt.datetime, before: dict | None) -> dict:
    # Broken first, and paying and signing in before any other page.
    incidents = sorted(incidents, key=lambda i: (i.level != "broken", not (i.data or {}).get("flow"), i.title))
    level = "broken" if any(i.level == "broken" for i in incidents) else "look"
    n = len(incidents)
    page = f"{settings.base}/d/{project.page_token}"
    subject = (f"Broken: {n} things failing at once on {project.domain}" if level == "broken"
               else f"Needs a look: {n} things failed at once on {project.domain}")
    said = ("Many parts of the site started failing at the same moment. That usually has one cause: the server, "
            "the database or a deploy. This is one email for all of them, and one more follows when they have "
            "all stopped.")
    shown = incidents[:OUTAGE_LISTED]
    more = f"And {n - len(shown)} more on your page." if n > len(shown) else ""
    lines = [said, "", *[f"- {i.title}: {i.what}" for i in shown], *([more] if more else []), "",
             f"Your page: {page}"]
    prompt = (f"Prodbat saw {n} things on {project.domain} start failing at once. Get them from Prodbat, find the one "
              "cause they share (the server, the database, a deploy), fix it, then ask Prodbat to check again.")
    html = eh.render(subject, [
        eh.band(level, eyebrow=f"{n} at once", big=f"{project.domain} is {'broken' if level == 'broken' else 'failing'}.",
                headline=said),
        eh.items("What failed", [{"bold": i.title.rstrip(".") + ".", "text": i.what} for i in shown]
                 + ([{"bold": "", "text": more}] if more else [])),
        eh.agent(prompt),
        eh.button(f"Open {project.domain} on Prodbat", page, "solid" if level == "broken" else "ghost"),
    ], preheader=said, footer_links=[("Alert settings", f"{page}/settings")], footnote=f"Watching {project.domain}")
    message_id = queue_email(db, project, settings, subject, "\n".join(lines), html=html,
                             in_reply_to=before["id"] if before else None)
    lead = incidents[0]
    if level == "broken":
        queue_text(db, project, settings, f"Prodbat. {subject}. {settings.base}/d/{project.page_token}")
    for channel in (slack, telegram):
        channel.post_alert(db, project, lead, settings, PREFIX[lead.level], lead.todo or DEFAULT_TODO,
                           prompt, clock(lead.started_at, project.timezone))
    push.post_alert(db, project, lead, settings, PREFIX[lead.level])
    return {"id": (before or {}).get("id") or message_id or new_message_id(settings), "level": level,
            "at": (before or {}).get("at") or now.isoformat(), "lead": lead.id}


def outage_over(db: AsyncSession, project: Project, outage: dict, settings: Settings, now: dt.datetime) -> None:
    """Every problem in the outage has stopped: one "Working again" in its thread."""
    if outage["level"] != "broken":
        return
    started = dt.datetime.fromisoformat(outage["at"])
    duration = lasted((now - started).total_seconds())
    start, end = clock(started, project.timezone), clock(now, project.timezone)
    page = f"{settings.base}/d/{project.page_token}"
    said = f"Everything that started failing at {start} has stopped. It was broken for {duration}."
    subject = f"Working again: {project.domain}"
    html = eh.render(subject, [
        eh.band("ok", eyebrow=f"{start} to {end} · {duration}", big=f"{project.domain} is working again.",
                headline=said),
        eh.button(f"Open {project.domain} on Prodbat", page),
    ], preheader=said, footer=["If it breaks again, you'll get a new email."], footnote=f"Watching {project.domain}")
    queue_email(db, project, settings, subject, f"{said}\n\nYour page: {page}", in_reply_to=outage["id"], html=html)
    queue_text(db, project, settings, f"Prodbat. Working again: {project.domain}, after {duration}.")


def digest(db: AsyncSession, project: Project, new: list[Incident], settings: Settings, about: str) -> None:
    """One email for several new problems of the same sort, so a first
    look at a project's versions is not a dozen separate alerts."""
    if len(new) == 1:
        queue_alert(db, project, new[0], settings)
    elif new:
        lines = [f"Prodbat found {len(new)} {about}. None of them is breaking your site right now.", ""]
        for incident in new:
            lines += [f"- {incident.title}", f"  {incident.what}", f"  What to do: {incident.todo}", ""]
        lines += [f"Your page: {settings.base}/d/{project.page_token}", "",
                  "If one of these is not a problem, open your page and press \"This is fine, stop telling me\"."]
        subject = f"Needs a look on {project.domain}: {len(new)} {about}"
        page = f"{settings.base}/d/{project.page_token}"
        html = eh.render(subject, [
            eh.band("look", eyebrow=f"{len(new)} new", big=f"{project.domain} needs a look.",
                    headline=f"Prodbat found {len(new)} {about}. None of them is breaking your site right now."),
            eh.items(about[0].upper() + about[1:], [{"bold": i.title.rstrip(".") + ".", "text": i.todo or i.what}
                                                     for i in new]),
            eh.agent(f"Prodbat found {len(new)} {about} on {project.domain}. Get them from Prodbat, fix each one, "
                     "ship it the way this project usually ships, then ask Prodbat to check again."),
            eh.button(f"See all {len(new)} on Prodbat", page, "ghost"),
        ], preheader=f"None of them is breaking your site right now.",
            footer=["Needs a look never texts you and never wakes you up. If one of these is not a problem, open "
                    "your page and press \"This is fine, stop telling me\"."],
            footer_links=[("Alert settings", f"{page}/settings")], footnote=f"Watching {project.domain}")
        queue_email(db, project, settings, subject, "\n".join(lines), html=html)
        slack.post_digest(db, project, settings, new, about)
        telegram.post_digest(db, project, settings, new, about)
        push.post_digest(db, project, settings, new, about)
        for incident in new:  # one each, for agents and issues
            webhooks.post_alert(db, project, incident, settings)
            github.post_alert(db, project, incident, settings)


def resolve(db: AsyncSession, project: Project, incident: Incident, settings: Settings, now: dt.datetime,
            recovery: str | None = None) -> None:
    """Close a problem. A broken one gets a "Working again" email when
    there is a `recovery` sentence to send."""
    incident.ended_at = now
    outage = (incident.data or {}).get("outage")
    if outage and incident.level == "broken" and recovery:
        # Part of an outage: its one "Working again" email comes from outage_over. Chat follows the lead problem.
        if incident.id == outage.get("lead"):
            duration = lasted((now - incident.started_at).total_seconds())
            for channel in (slack, telegram, push):
                channel.post_recovery(db, project, incident, settings, recovery, duration)
    elif incident.level == "broken" and recovery:
        duration = lasted((now - incident.started_at).total_seconds())
        start, end = clock(incident.started_at, project.timezone), clock(now, project.timezone)
        page = f"{settings.base}/d/{project.page_token}"
        body = f"{recovery}\n\nIt was broken for {duration}, from {start}.\n\nYour page: {page}"
        subject = f"Working again: {incident.title} on {project.domain}"
        html = eh.render(subject, [
            eh.band("ok", eyebrow=f"{start} to {end} · {duration}", big=f"{project.domain} is working again.",
                    headline=recovery),
            {"kind": "timeline", "segments": [("#B93A0B", 82), ("#8FDDAA", 18)],
             "start": f"{start} broke", "end": f"{end} working"},
            eh.rows(("What happened", f"{incident.title}. It was broken for {duration}, from {start}."),
                    ("Checked", f"Prodbat checked from outside at {end}, and it worked.")),
            eh.button(f"Open {project.domain} on Prodbat", page),
        ], preheader=f"{recovery} It was broken for {duration}.",
            footer=["This closes the problem. If it breaks again, you'll get a new email."],
            footnote=f"Watching {project.domain}")
        queue_email(db, project, settings, subject, body, in_reply_to=incident.message_id, html=html)
        queue_text(db, project, settings, f"Prodbat. Working again: {incident.title} on {project.domain}, "
                                          f"after {duration}.")
        slack.post_recovery(db, project, incident, settings, recovery, duration)
        telegram.post_recovery(db, project, incident, settings, recovery, duration)
        push.post_recovery(db, project, incident, settings, recovery, duration)
    webhooks.post_resolved(db, project, incident, settings, recovery)
    github.post_recovery(db, project, incident, settings, recovery, clock(now, project.timezone))
