import datetime as dt

from sqlalchemy import select

from prodbat_server.models import Incident, Project
from prodbat_server.package_list import check_list_age

from .helpers import SETTINGS, days_ago, run, view


def check(db, project, now):
    async def go(sessions):
        async with sessions() as s:
            await check_list_age(s, await s.get(Project, project.id), SETTINGS, now)
            await s.commit()
    run(go, db)


def open_ones(db, project):
    db.expire_all()
    return db.scalars(select(Incident).where(Incident.project_id == project.id, Incident.kind == "package_list",
                                             Incident.ended_at.is_(None))).all()


def test_an_old_package_list_on_a_site_in_use_needs_a_look_and_a_fresh_one_closes_it(db, client, project, key):
    now = dt.datetime.now(dt.UTC)
    project.dependencies_sent_at = days_ago(45)
    db.commit()

    check(db, project, now)
    assert open_ones(db, project) == [], "nobody is visiting: nothing to say"

    db.add(view(project, "v"))
    check(db, project, now)
    [incident] = open_ones(db, project)
    assert incident.level == "look" and "45 days ago" in incident.what and "npx prodbat deps" in incident.todo

    r = client.put("/api/dependencies", headers=key,
                   json={"packages": [{"ecosystem": "npm", "name": "next", "version": "15.0.0", "direct": True}]})
    assert r.status_code == 200
    assert open_ones(db, project) == [], "a fresh list closes it"


def test_a_site_that_never_sent_a_list_or_sent_one_recently_is_left_alone(db, project):
    db.add(view(project, "v"))
    check(db, project, dt.datetime.now(dt.UTC))
    project.dependencies_sent_at = days_ago(5)
    check(db, project, dt.datetime.now(dt.UTC))
    assert open_ones(db, project) == []
