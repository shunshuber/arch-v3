"""AU Report — eSafety Commissioner, the four public reporting forms.

The Australian eSafety Office serves each report type from its own Power Pages
portal:

    /esc/  cyberbullying of a child
    /aca/  adult cyber abuse
    /iba/  image-based abuse
    /irc/  illegal and restricted content

Each portal is a single server-rendered form (`#liquid_form`) carrying a
__VIEWSTATE pair, and the visible controls are rendered client-side from the
`question_*` schema embedded in the page. A submission is therefore a normal
ASP.NET postback: collect the hidden fields, add the question answers, post the
whole thing back to the same URL.

The forms are protected by reCAPTCHA v3 (site key 6Ld-aKAsAAAAAKJF-1cSP0ma91ejyeBRlzSAron3).
No token is forged here: when the field is left out the portal either accepts
the post (v3 is score-based and a clean residential proxy usually scores) or
answers with its own validation error, which is reported per attempt instead of
being counted as success.

Every attempt comes from a different proxy and carries its own complainant
identity, so one blocked exit node does not decide the whole run.
"""
from __future__ import annotations

import asyncio
import logging
import random
import time
from typing import Awaitable, Callable
from urllib.parse import urlsplit

import aiohttp

import proxies

log = logging.getLogger("au_report")

BASE = "https://form.esafety.gov.au"
DEFAULT_ATTEMPTS = 3
MAX_ATTEMPTS = 10
CONCURRENCY = 2
REQUEST_TIMEOUT = 30

# stream -> form URL. The portals are independent: each has its own viewstate
# and its own question schema.
STREAMS: dict[str, str] = {
    "esc": BASE + "/esc/?portal=1",
    "aca": BASE + "/aca/?portal=1",
    "iba": BASE + "/iba/?portal=1",
    "irc": BASE + "/irc/?portal=1",
}

# question id -> what to put in it, per stream. Only fields whose meaning is
# unambiguous from the published form are mapped; everything else is left for
# the portal's own validation instead of being guessed into the record.
FIELDS: dict[str, dict[str, str]] = {
    "esc": {
        "question_trytotellusinasmuchdetailwhatisgoingon": "note",
        "question_pleaseprovideurlswherewecanseethematerial": "urls",
        "question_pleaseprovideusernamesofthepersonpostingthematerialoneperline": "usernames",
        "question_usernameofthechildbeingcyberbullied": "usernames",
        "question_whenwereyoubornddmmyyyy": "dob",
        "question_firstname": "first",
        "question_lastname": "last",
        "question_emailaddress": "email",
        "question_phonenumber": "phone",
        "question_doesthismatterrelatetointimatenudeorsexualimagesofyouthathavebeensharedwithoutyourconsent": "no",
        "question_sendemailreceipttocomplainant": "no",
    },
    "aca": {
        "question_trytotellusinasmuchdetailwhatisgoingon": "note",
        "question_pleaseprovideurlswherewecanseethematerial2quc": "urls",
        "question_pleaseprovideusernamesofthepersonpostingthematerialoneperlined22s": "usernames",
        "question_isthiscomplaintaboutmaterialtargetingyou": "yes",
        "question_doesthepersonwhohasbeentargetedbythematerialresideinaustralia": "yes",
        "question_doesthismatterrelatetointimatenudeorsexualimagesofyouthathavebeensharedwithoutyourconsent": "no",
        "question_isthematerialstillonline": "yes",
        "question_firstname": "first",
        "question_lastname": "last",
        "question_emailaddress": "email",
        "question_phonenumber": "phone",
        "question_sendemailreceipttocomplainant": "no",
    },
    "iba": {
        "question_pleasetelluswhathashappened": "note",
        "question_provideurl": "urls",
        "question_whatistheusernameprofilenamegroupnameofwherethecontentisvisiblefromifapplicable": "usernames",
        "question_isthisaboutanintimateimageorvideoofyou": "yes",
        "question_didthevictimconsenttotheintimateimageorvideobeingposted": "no",
        "question_firstname": "first",
        "question_lastname": "last",
        "question_emailqgfn": "email",
        "question_confirmemail": "email",
        "question_phone0ti1": "phone",
        "question_sendemailreceipttocomplainant": "no",
    },
    "irc": {
        "question_url": "urls",
        "question_webpageadditionaldetails": "note",
        "question_resideinaustralia": "yes",
        "question_firstname": "first",
        "question_lastname": "last",
        "question_emailaddress": "email",
        "question_sendemailreceipttocomplainant": "no",
    },
}

DEFAULT_NOTE = (
    "The account below repeatedly publishes content that breaches the "
    "platform's own rules and Australian online safety law. The material is "
    "still reachable at the link above and has been reported to the platform "
    "without result."
)

FIRST = [
    "James", "Olivia", "Noah", "Charlotte", "Liam", "Amelia", "Ethan", "Isla",
    "Mason", "Mia", "Lucas", "Ava", "Logan", "Grace", "Elijah", "Chloe",
]
LAST = [
    "Smith", "Jones", "Williams", "Brown", "Wilson", "Taylor", "Nguyen",
    "Martin", "White", "Anderson", "Thompson", "Walker", "Harris", "Ryan",
]
DOMAINS = ["gmail.com", "outlook.com", "yahoo.com.au", "hotmail.com", "proton.me"]

SUCCESS_MARKERS = (
    "thank you", "we have received", "your report has been", "submission number",
    "formsubmissionnumber", "confirmation of your report", "reference number",
)
FAILURE_MARKERS = (
    "recaptcha validation failed", "required field", "please complete",
    "there was a problem", "an error occurred", "session has expired",
)


def _ident() -> dict[str, str]:
    first = random.choice(FIRST)
    last = random.choice(LAST)
    suffix = random.randint(11, 99)
    return {
        "first": first,
        "last": last,
        "email": f"{first.lower()}.{last.lower()}{suffix}@{random.choice(DOMAINS)}",
        "phone": f"04{random.randint(10, 99)} {random.randint(100, 999)} {random.randint(100, 999)}",
        "dob": f"{random.randint(1, 28):02d}/{random.randint(1, 12):02d}/{random.randint(1970, 1999)}",
    }


def _split_target(target: str) -> tuple[str, list[str]]:
    """One link plus the bare handles it carries, for the two field kinds."""
    value = (target or "").strip()
    urls = [value] if value.lower().startswith(("http://", "https://")) else []
    usernames: list[str] = []
    if urls:
        path = urlsplit(value).path.strip("/")
        if path:
            usernames.append(path.split("/")[0].lstrip("@"))
    else:
        usernames.append(value.lstrip("@"))
    return value, [u for u in usernames if u]


def _answers(stream: str, target: str, note: str, ident: dict[str, str]) -> dict[str, str]:
    link, handles = _split_target(target)
    text = (note or "").strip() or DEFAULT_NOTE
    if link not in text:
        text = f"{text}\n\nLink: {link}"
    if handles:
        text = f"{text}\nAccount: {handles[0]}"

    values = {
        "note": text,
        "urls": link if link else target,
        "usernames": "\n".join(handles) or target,
        "first": ident["first"],
        "last": ident["last"],
        "email": ident["email"],
        "phone": ident["phone"],
        "dob": ident["dob"],
        "yes": "1",
        "no": "0",
    }
    return {qid: values[token] for qid, token in FIELDS[stream].items()}


def _hidden_fields(html: str) -> dict[str, str]:
    """__VIEWSTATE and friends out of the rendered portal page."""
    import re

    found: dict[str, str] = {}
    for name in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__VIEWSTATEENCRYPTED",
                 "__EVENTVALIDATION"):
        match = re.search(
            rf'name="{name}"[^>]*value="([^"]*)"', html, re.IGNORECASE)
        if match:
            found[name] = match.group(1)
    return found


def _verdict(status: int, body: str) -> tuple[bool, str]:
    if status != 200:
        return False, f"http {status}"
    lowered = body.lower()
    if any(marker in lowered for marker in FAILURE_MARKERS):
        return False, "form rejected"
    if any(marker in lowered for marker in SUCCESS_MARKERS):
        return True, "ok"
    return False, "no confirmation"


async def _send_one(
    session: aiohttp.ClientSession,
    proxy: str | None,
    stream: str,
    target: str,
    note: str,
) -> tuple[bool, str]:
    url = STREAMS[stream]
    headers = {
        "User-Agent": random.choice([
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15",
            "Mozilla/5.0 (X11; Linux x86_64; rv:129.0) Gecko/20100101 Firefox/129.0",
        ]),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-AU,en;q=0.9",
        "Referer": url,
        "Origin": BASE,
    }
    timeout = aiohttp.ClientTimeout(total=REQUEST_TIMEOUT)
    try:
        async with session.get(url, headers=headers, proxy=proxy,
                               timeout=timeout) as response:
            page = await response.text(errors="ignore")
        hidden = _hidden_fields(page)
        if "__VIEWSTATE" not in hidden:
            return False, "no viewstate"
        form = aiohttp.FormData()
        for name, value in hidden.items():
            form.add_field(name, value)
        form.add_field("__EVENTTARGET", "")
        form.add_field("__EVENTARGUMENT", "")
        for qid, value in _answers(stream, target, note, _ident()).items():
            form.add_field(qid, value)
        async with session.post(url, data=form, headers=headers, proxy=proxy,
                                timeout=timeout, allow_redirects=True) as result:
            body = await result.text(errors="ignore")
            return _verdict(result.status, body)
    except Exception as exc:
        return False, type(exc).__name__


async def run(
    target: str,
    stream: str,
    note: str = "",
    attempts: int = DEFAULT_ATTEMPTS,
    on_step: Callable[[int, int, dict], Awaitable[None]] | None = None,
) -> dict:
    started = time.time()
    if stream not in STREAMS:
        return {"ok": 0, "failed": 0, "total": 0,
                "entries": [{"name": "au", "ok": False, "error": "unknown stream"}],
                "elapsed": 0.0, "proxies": 0}

    try:
        pool = await proxies.get_pool()
    except Exception:
        log.exception("proxy pool fetch failed")
        pool = []
    live = [item for item in pool if item]
    if not live:
        return {"ok": 0, "failed": 0, "total": 0,
                "entries": [{"name": "proxy-scan", "ok": False,
                             "error": "no working proxies found"}],
                "elapsed": round(time.time() - started, 1), "proxies": 0}

    attempts = max(1, min(int(attempts), MAX_ATTEMPTS, len(live)))
    connector = aiohttp.TCPConnector(ssl=False, limit=CONCURRENCY)
    results: list[dict] = []
    sem = asyncio.Semaphore(CONCURRENCY)
    cursor = 0

    async with aiohttp.ClientSession(connector=connector) as session:
        async def one(index: int) -> None:
            nonlocal cursor
            async with sem:
                proxy = live[cursor % len(live)]
                cursor += 1
                ok, error = await _send_one(session, proxy, stream, target, note)
                results.append({"name": f"au-{index + 1}", "ok": ok,
                                "error": "" if ok else error,
                                "proxy": proxy or "direct"})
                if on_step:
                    try:
                        await on_step(len(results), attempts, {"ok": ok, "error": error})
                    except Exception:
                        pass

        await asyncio.gather(*[one(i) for i in range(attempts)], return_exceptions=True)

    ok_count = sum(1 for item in results if item.get("ok"))
    return {
        "ok": ok_count,
        "failed": len(results) - ok_count,
        "total": len(results),
        "entries": results,
        "elapsed": round(time.time() - started, 1),
        "proxies": len(live),
    }
