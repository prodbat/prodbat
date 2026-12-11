import datetime as dt

from prodbat_server import email_html
from prodbat_server.mailer import build
from prodbat_server.models import Dependency, Email, Incident
from prodbat_server.setup_emails import send_setup_emails

from .helpers import NOW, SETTINGS, emails, run


def test_an_email_with_no_designed_html_still_goes_out_styled_from_its_text():
    body = "\n".join([
        "Your first visitor arrived, so Prodbat is live on yourapp.com.",
        "",
        "From now on:",
        "  - Your site is loaded from outside every 5 minutes.",
        "  - Every Monday you'll get a short summary.",
        "",
        "    Run npx prodbat verify and fix what it reports.",
        "",
        "Your page: https://pb.example/d/tok",
    ])
    message = build(Email(to="you@example.com", subject="Prodbat is watching yourapp.com", body=body,
                          sender_name="Prodbat", message_id="<m@pb.example>"), SETTINGS)
    plain, html = message.iter_parts()
    assert plain.get_content().strip() == body.strip()
    html = html.get_content()
    assert "<h1" in html and "Prodbat is watching yourapp.&#8203;com</h1>" in html
    assert "Your site is loaded from outside every 5 minutes." in html and "&#10003;" in html  # a checklist
    assert "Run npx prodbat verify and fix what it reports." in html  # the line for the agent, in its dark box
    assert 'href="https://pb.example/d/tok"' in html and ">Open your page</a>" in html


def test_text_from_strangers_is_escaped_and_a_sign_in_code_is_big():
    html = email_html.html_from_text("Your Prodbat code: 123456", "Your code is 123456\n\n<script>alert(1)</script>")
    assert "<script>alert(1)" not in html and "&lt;script&gt;" in html
    assert 'color:#8FDDAA;padding-top:10px;">123456</div>' in html
    alert = email_html.render("s", [email_html.rows(("What broke", "<img src=x onerror=alert(1)>"))])
    assert "<img src=x" not in alert


def test_activation_links_become_buttons_named_for_where_they_go():
    blocks = email_html.from_text("Activate", "Open this link:\n\n  https://prodbat.com/activate/abc\n\nThanks.")
    assert {"kind": "button", "text": "Activate", "url": "https://prodbat.com/activate/abc", "style": "solid"} in blocks


def test_the_first_day_email_is_designed_too(db, project):
    project.first_data_at = project.live_email_at = NOW - dt.timedelta(hours=25)
    project.domain_expires_at = NOW + dt.timedelta(days=40)
    db.add_all([
        Dependency(project_id=project.id, ecosystem="npm", name="next", version="14.0.0", latest="16.1.0", direct=True),
        Incident(project_id=project.id, kind="error", key="e1", level="look", started_at=NOW - dt.timedelta(hours=1),
                 title="A new error on /settings", what="TypeError", who="2 visitors so far.", data={}),
    ])
    db.commit()
    assert run(lambda s: send_setup_emails(s, SETTINGS), db) == 1
    email = emails(db)[-1]
    assert "Day one on yourapp.com" in email.html and "1 thing to fix." in email.html
    assert "Worth fixing now" in email.html and "Needs a look" in email.html and "A new error on /settings" in email.html
    assert "Worth doing someday" in email.html and "next 14.0.0 → 16.1.0" in email.html
    assert f"/d/{project.page_token}/copy/all" in email.html


def test_the_copy_page_shows_the_line_for_the_agent_and_copies_it(client, db, project):
    incident = Incident(project_id=project.id, kind="route", key="POST /api/save", level="broken",
                        started_at=NOW, title="POST /api/save is failing", what="w", who="w", data={})
    db.add(incident)
    db.commit()
    page = client.get(f"/d/{project.page_token}/copy/T{incident.id}")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-store"
    assert f"Prodbat found a problem on yourapp.com: POST /api/save is failing (task T{incident.id})." in page.text
    assert 'id="copy"' in page.text and "navigator.clipboard" in page.text
    everything = client.get(f"/d/{project.page_token}/copy/all").text
    assert "Go through what Prodbat says needs fixing on yourapp.com" in everything
    assert client.get("/d/not-a-page/copy/all").status_code == 404


def test_the_logo_and_bat_are_linked_from_the_sending_server():
    from prodbat_server.mailer import build
    from prodbat_server.models import Email
    from .helpers import SETTINGS
    email = Email(to="a@example.com", sender_name="Prodbat", subject="Hello", body="Hi there.", message_id="<x@pb>")
    html = build(email, SETTINGS).get_body(("html",)).get_content()
    assert "https://pb.example/static/email/logo.png" in html and "__PRODBAT_ASSETS__" not in html


def test_an_unsubscribe_line_is_a_footer_link_and_a_one_click_header():
    from prodbat_server.mailer import build
    from prodbat_server.models import Email
    from .helpers import SETTINGS
    body = "Hello.\n\n    npx prodbat@latest connect\n\nAndrew\n\nDon't want these? Unsubscribe: https://pb.example/updates/unsubscribe?email=a&t=b"
    msg = build(Email(to="a@example.com", sender_name="Prodbat", subject="News", body=body, message_id="<x@pb>"), SETTINGS)
    assert msg["List-Unsubscribe"] == "<https://pb.example/updates/unsubscribe?email=a&t=b>"
    html = msg.get_body(("html",)).get_content()
    assert ">Unsubscribe</a>" in html and "Open the link" not in html and "Run in your project folder" in html


def test_a_site_name_in_the_line_for_the_agent_keeps_the_text_color_and_copies_clean():
    html = email_html.render("s", [email_html.agent(
        "Prodbat found a problem on thesaasdir.com: POST /submit/ failed (task T106). See src/lib/user.ts:42 <b>")])
    # Already a link in the text's own color, so Gmail and Apple Mail don't make it a blue one.
    assert '<a href="https://thesaasdir.com" style="color:#EEF0EA;text-decoration:none;">thesaasdir.com</a>: POST' in html
    assert "\u200b" not in html and "&#8203;" not in html.split("For your coding agent")[1].split("</div>")[0]
    assert "src/lib/user.ts:42 &lt;b&gt;" in html  # a file in a path is left alone, and text is still escaped
