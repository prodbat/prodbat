import datetime as dt

from sqlalchemy import select

from prodbat_server.checks import RETRY_EVERY, run_due_checks
from prodbat_server.models import Incident, Project, SiteCheck

from .helpers import SETTINGS, emails, http_client, minutes_ago, run


def check(db, site):
    """One round of outside checks with the real two-minute confirmation."""
    async def go(sessions):
        async with http_client(site) as client:
            return await run_due_checks(sessions, client, SETTINGS, recheck_after=0)
    return run(go, db)


def open_downs(db):
    db.expire_all()
    return db.scalars(select(Incident).where(Incident.kind.in_(("down", "page")), Incident.ended_at.is_(None))).all()


def make_due(db, project):
    db.expire_all()
    db.get(Project, project.id).next_check_at = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=1)
    db.commit()


def test_a_site_that_answers_again_within_a_minute_is_never_called_down(db, project, site):
    # A cold start: too slow twice in a row, then fine on the next check. On thesaasdir.com and
    # app.youfiliate.com every such blip in two weeks was over within 85 seconds, and each sent an email.
    site.answers = ["timeout"]
    check(db, site)
    assert open_downs(db) == [] and emails(db) == []
    db.expire_all()
    soon = db.get(Project, project.id).next_check_at - dt.datetime.now(dt.UTC)
    assert soon <= RETRY_EVERY  # checked again within a minute, not in five

    make_due(db, project)
    site.answers = [200]
    check(db, site)
    assert open_downs(db) == [] and emails(db) == []
    assert [c.ok for c in db.scalars(select(SiteCheck).order_by(SiteCheck.ts))] == [False, True]


def test_a_site_still_failing_after_two_minutes_is_down_from_when_it_started(db, project, site):
    db.add(SiteCheck(project_id=project.id, path="/", ok=True, status=200, ts=minutes_ago(5)))
    db.add(SiteCheck(project_id=project.id, path="/", ok=False, status=503, ts=minutes_ago(3)))
    db.add(SiteCheck(project_id=project.id, path="/", ok=False, status=503, ts=minutes_ago(2)))
    db.commit()
    site.answers = [503]
    check(db, site)
    down, = open_downs(db)
    assert down.kind == "down" and down.level == "broken"
    assert abs((down.started_at - minutes_ago(3)).total_seconds()) < 1
    assert "It has been failing for 3 minutes." in down.what


def test_an_earlier_outage_that_ended_does_not_count_towards_a_new_one(db, project, site):
    db.add(SiteCheck(project_id=project.id, path="/", ok=False, status=503, ts=minutes_ago(10)))
    db.add(SiteCheck(project_id=project.id, path="/", ok=True, status=200, ts=minutes_ago(1)))
    db.commit()
    site.answers = [503]
    check(db, site)
    assert open_downs(db) == []


def test_a_page_that_fails_once_waits_for_confirmation_too(db, project, site):
    project.pages = ["/", "/pricing"]
    db.commit()
    site.pages = {"/pricing": (504, "", {})}
    check(db, site)
    assert db.scalars(select(SiteCheck).where(SiteCheck.path == "/pricing")).one().ok is False
    assert open_downs(db) == [] and emails(db) == []
