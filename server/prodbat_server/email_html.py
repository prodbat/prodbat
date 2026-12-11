"""The HTML half of every email. The plain text is still sent as the other
half, for mail apps that show only text.

An email is a list of blocks (a coloured band, labelled rows, a box for the
coding agent, a button...) rendered into one email-safe layout: tables and
inline styles, so it looks the same in Gmail, Outlook and Apple Mail. The
emails Prodbat designs for (alerts, "Working again", the first day, the week,
the trial) build their blocks by hand; any other email gets blocks made from
its text by `from_text`, so nothing goes out unstyled."""

import re
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"),
                  autoescape=select_autoescape(["html"]), trim_blocks=False, lstrip_blocks=False)


def nolink(value: str) -> Markup:
    """Gmail and Apple Mail turn "getfreecal.com" into a blue link, even in a
    headline. An invisible break after each dot keeps it plain text."""
    return Markup(str(escape(value)).replace(".", ".&#8203;"))


env.filters["nolink"] = nolink

# A bare domain ("thesaasdir.com", "yourapp.com/pricing"), not a file in a path ("lib/user.ts").
_DOMAIN = re.compile(r"(?<![\w/@.-])((?:[a-z0-9-]+\.)+[a-z]{2,})(?![\w-])", re.I)


def same_color_links(value: str, color: str) -> Markup:
    """For text that gets copied (the line for the coding agent): nolink's invisible breaks would
    be copied too, into a prompt or a command. A domain is instead made a link already, in the
    text's own color and not underlined, so the mail program leaves it alone and it copies clean."""
    style = f"color:{color};text-decoration:none;"
    return Markup(_DOMAIN.sub(lambda m: f'<a href="https://{m.group(1)}" style="{style}">{m.group(1)}</a>',
                              str(escape(value))))


env.filters["same_color_links"] = same_color_links


# Images (the logo, the bat heads) are linked from the server that sends the
# email; the mailer fills in its address, so stored emails don't depend on it.
ASSETS = "__PRODBAT_ASSETS__"


def render(subject: str, blocks: list[dict], preheader: str = "", footer: list[str] | None = None,
           footer_links: list[tuple[str, str]] | None = None, footnote: str = "") -> str:
    """`footnote` ("Watching yourapp.com") names the site at the top right."""
    return env.get_template("email.html").render(subject=subject, blocks=blocks, preheader=preheader,
                                                 footer=footer or [], footer_links=footer_links or [],
                                                 site=footnote.removeprefix("Watching "))


def with_assets(html: str, base: str) -> str:
    return html.replace(ASSETS, base.rstrip("/"))


def band(state: str, eyebrow: str = "", big: str = "", headline: str = "", sub: str = "") -> dict:
    return {"kind": "band", "state": state, "eyebrow": eyebrow, "big": big, "headline": headline, "sub": sub}


def rows(*pairs: tuple[str, str]) -> dict:
    return {"kind": "rows", "rows": [p for p in pairs if p[1]]}


def agent(text: str, copy_url: str | None = None, label: str | None = None) -> dict:
    return {"kind": "agent", "text": text, "copy_url": copy_url, "label": label}


def button(text: str, url: str, style: str = "solid") -> dict:
    return {"kind": "button", "text": text, "url": url, "style": style}


def items(title: str, entries: list[dict]) -> dict:
    return {"kind": "items", "title": title, "items": entries}


def did(title: str, lines: list[str]) -> dict:
    return {"kind": "did", "title": title, "lines": lines}


def numbers(pairs: list[tuple[str, str]]) -> dict:
    return {"kind": "numbers", "numbers": pairs}


def text(*lines: str) -> dict:
    return {"kind": "text", "lines": list(lines)}


CHIPS = {"broken": ("#FBE2D8", "#8A2A06"), "look": ("#FCEBC7", "#5C3C00"), "plain": ("#E8EAE3", "#3A4045")}


def chip(label: str, tone: str = "plain") -> dict:
    bg, fg = CHIPS[tone]
    return {"chip": label, "chip_bg": bg, "chip_fg": fg}


# ---- any other email, from its text ------------------------------------------------

URL = re.compile(r"https?://\S+")
CODE = re.compile(r"^Your code is (\d{6})$")


def button_for(url: str) -> str:
    """What a link's button says, from where it goes."""
    path = url.split("://", 1)[-1].split("/", 1)[-1] if "/" in url.split("://", 1)[-1] else ""
    for prefix, label in (("activate/", "Activate"), ("claim/", "Activate"), ("app#plans", "Choose a plan"),
                          ("billing", "Update your card"), ("app", "Your account")):
        if path.startswith(prefix):
            return label
    if path.startswith("d/"):
        if path.endswith("#test-alert"):
            return "Send a test alert"
        return "Open your page" if "#" not in path else "Open it on your page"
    return "Open the link"


def from_text(subject: str, body: str) -> list[dict]:
    """Blocks from a plain-text email: paragraphs, "  - " lists, indented
    lines for the coding agent, and links on a line of their own as buttons."""
    blocks: list[dict] = [band("ink", headline=subject)]
    for chunk in re.split(r"\n\s*\n", body.strip("\n")):
        lines = chunk.split("\n")
        stripped = [line.strip() for line in lines]
        if len(stripped) == 1 and (code := CODE.match(stripped[0])):
            blocks.append({"kind": "code", "text": code[1]})
            continue
        if all(line.startswith("    ") for line in lines):
            said = " ".join(stripped)
            blocks.append(agent(said, label="Run in your project folder" if said.startswith("npx ") else None))
            continue
        if all(s.startswith("- ") for s in stripped):
            blocks.append({"kind": "bullets", "lines": [s[2:] for s in stripped]})
            continue
        words: list[str] = []
        for line, s in zip(lines, stripped):
            label, _, rest = s.partition(": ")
            if URL.fullmatch(s):
                if words:
                    blocks.append(text(*words))
                    words = []
                blocks.append(button(button_for(s), s))
            elif rest and URL.fullmatch(rest) and len(label) < 40:
                if words:
                    blocks.append(text(*words))
                    words = []
                blocks.append(button(button_for(rest) if label.lower() != "your page" else "Open your page", rest))
            elif s.startswith("- "):
                if words:
                    blocks.append(text(*words))
                    words = []
                if blocks[-1]["kind"] == "bullets":  # one list, not a box per line
                    blocks[-1]["lines"].append(s[2:])
                else:
                    blocks.append({"kind": "bullets", "lines": [s[2:]]})
            else:
                words.append(s)
        if words:
            blocks.append(text(*words))
    return blocks


UNSUBSCRIBE = re.compile(r"^.*Unsubscribe: (https?://\S+)\s*$", re.M)


def unsubscribe_url(body: str) -> str | None:
    found = UNSUBSCRIBE.search(body)
    return found[1] if found else None


def html_from_text(subject: str, body: str) -> str:
    """An unsubscribe line becomes a small link at the foot, not a button."""
    unsubscribe = unsubscribe_url(body)
    body = UNSUBSCRIBE.sub("", body).rstrip()
    preheader = next((s for s in (line.strip() for line in body.split("\n")) if s and not URL.fullmatch(s)), "")
    return render(subject, from_text(subject, body), preheader=preheader[:140],
                  footer_links=[("Unsubscribe", unsubscribe)] if unsubscribe else None)
