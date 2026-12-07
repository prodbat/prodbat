import asyncio

from sqlalchemy import select

from prodbat_server.__main__ import add_site
from prodbat_server.models import Project

from .helpers import SETTINGS


def test_add_site_can_turn_on_checks_from_other_regions_and_says_how_to_connect(db, monkeypatch, capsys):
    monkeypatch.setenv("PRODBAT_DATABASE_URL", SETTINGS.database_url)
    monkeypatch.setenv("PRODBAT_PUBLIC_URL", "https://prodbat.example")
    asyncio.run(add_site("new.example", "you@example.com", False, regions=True))
    out = capsys.readouterr().out
    db.expire_all()
    site = db.scalar(select(Project).where(Project.domain == "new.example"))
    assert site.check_regions is True and site.alert_email == "you@example.com"
    assert "npx prodbat@latest connect --server https://prodbat.example --key pbs_" in out

    # An existing site can be switched on later; nothing else changes.
    plain = Project(domain="old.example", secret_hash="x")
    db.add(plain)
    db.commit()
    asyncio.run(add_site("old.example", None, False, regions=True))
    db.expire_all()
    assert db.scalar(select(Project).where(Project.domain == "old.example")).check_regions is True
