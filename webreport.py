"""Telegram web-support complaints (telegram.org/support).

The form is protected by Cloudflare Turnstile. Flow: GET form -> solve turnstile
via CapMonster -> POST token to /support/captcha -> POST the form. A 200 that
re-renders the form is a rejection, not a delivery; support_verdict decides.
"""
from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import time
from html import unescape

import aiohttp
from aiohttp_socks import ProxyConnector

log = logging.getLogger("webreport")

SUPPORT_URL = "https://telegram.org/support?setln=ru"
SITEKEY = "0x4AAAAAABeXKow67DnvUBPD"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
XHR = {"X-Requested-With": "XMLHttpRequest"}

NAMES = ["alex", "john", "mike", "david", "sergey", "ivan", "dmitry", "pavel",
         "nikita", "roman", "anna", "maria", "elena", "olga", "irina"]
LAST = ["smith", "johnson", "ivanov", "petrov", "sidorov", "kuznetsov", "volkov",
        "sokolov", "novak", "brown", "wilson", "moore"]
DOMAINS = ["gmail.com", "outlook.com", "yahoo.com", "proton.me", "icloud.com",
           "mail.com", "hotmail.com"]

REASON_TEXT = {
    "spam": "Mass spam and unsolicited advertising from this account.",
    "fake": "This account impersonates another person or organisation.",
    "violence": "This account publishes calls for violence.",
    "drugs": "This account distributes illegal drugs and substances.",
    "porn": "This account distributes pornographic material in public access.",
    "personal": "This account publishes private personal data without consent.",
    "copyright": "This account publishes copyrighted content without permission.",
    "other": "This account violates Telegram rules.",
}

SUPPORT_OK_MARKERS = ("has been sent", "was sent", "sent successfully",
                      "thank you", "отправлено", "спасибо")


def _cap_key() -> str:
    key = os.getenv("CAPMONSTER_KEY", "").strip()
    if key:
        return key
    try:
        from config import settings
        return (settings.capmonster_key or "").strip()
    except Exception:
        return ""


def _rand_email() -> str:
    name = random.choice(NAMES)
    last = random.choice(LAST)
    return f"{name}.{last}{random.randint(10, 999)}@{random.choice(DOMAINS)}"


def _rand_phone() -> str:
    return "+79" + str(random.randint(100000000, 999999999))


def _form_fields(page: str) -> dict:
    fields: dict[str, str] = {}
    for m in re.finditer(r"<(input|textarea)([^>]*)>", page or "", re.S):
        tag, attrs = m.group(1), m.group(2)
        nm = re.search(r'name="([^"]+)"', attrs)
        if not nm:
            continue
        typ = (re.search(r'type="([^"]+)"', attrs) or [None, "text"])[1]
        if tag == "input" and typ not in ("text", "hidden", "email", "tel"):
            continue
        vm = re.search(r'value="([^"]*)"', attrs)
        fields[nm.group(1)] = vm.group(1) if vm else ""
    return fields


def _verdict(status: int, body: str, final_url: str = "") -> tuple[bool, str]:
    if status != 200:
        return False, f"HTTP {status}"
    low = (body or "").lower()
    if 'id="support_problem"' in low or 'name="message"' in low:
        err = re.search(r"alert[^>]*>(.*?)</div>", body or "", re.S)
        why = " ".join(re.sub(r"<[^>]+>", " ", err.group(1)).split())[:160] if err else ""
        return False, "form returned" + (f": {why}" if why else "")
    if any(mk in low for mk in SUPPORT_OK_MARKERS):
        return True, ""
    if final_url and "/support" not in final_url:
        return True, ""
    return False, "no confirmation"


def _proxy_parts(proxy: str) -> dict:
    from urllib.parse import urlparse
    p = urlparse(proxy if "://" in proxy else "http://" + proxy)
    scheme = (p.scheme or "http").lower()
    out = {
        "proxyAddress": p.hostname or "",
        "proxyPort": p.port or 8080,
        "proxyType": {"socks4": "SOCKS4", "socks5": "SOCKS5", "https": "HTTPS"}.get(scheme, "HTTP"),
    }
    if p.username:
        out["proxyLogin"] = p.username
        out["proxyPassword"] = p.password or ""
    return out


async def _solve_turnstile(proxy: str, action: str, cdata: str) -> str | None:
    key = _cap_key()
    if not key:
        raise RuntimeError("no CAPMONSTER_KEY")
    task = {"type": "TurnstileTask", "websiteURL": SUPPORT_URL,
            "websiteKey": SITEKEY, "userAgent": UA}
    task.update(_proxy_parts(proxy))
    if action:
        task["pageAction"] = action
    if cdata:
        task["data"] = cdata
    timeout = aiohttp.ClientTimeout(total=60)
    async with aiohttp.ClientSession() as s:
        async with s.post("https://api.capmonster.cloud/createTask",
                          json={"clientKey": key, "task": task},
                          timeout=timeout) as r:
            d = await r.json(content_type=None)
        if d.get("errorId"):
            raise RuntimeError("capmonster: " + str(d.get("errorCode")))
        tid = d["taskId"]
        for _ in range(60):
            await asyncio.sleep(3)
            async with s.post("https://api.capmonster.cloud/getTaskResult",
                              json={"clientKey": key, "taskId": tid},
                              timeout=timeout) as r:
                res = await r.json(content_type=None)
            if res.get("status") == "ready":
                return (res.get("solution") or {}).get("token")
            if res.get("errorId"):
                raise RuntimeError("capmonster: " + str(res.get("errorCode")))
    return None


async def _session_for(proxy: str):
    timeout = aiohttp.ClientTimeout(total=60)
    headers = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8"}
    if proxy.startswith("socks"):
        conn = ProxyConnector.from_url(proxy, rdns=True)
        return aiohttp.ClientSession(connector=conn, timeout=timeout, headers=headers), {}
    return aiohttp.ClientSession(timeout=timeout, headers=headers), {"proxy": proxy}


async def send_one(proxy: str, target: str, reason: str, comment: str) -> tuple[bool, str]:
    """One web-support complaint through one proxy. Returns (ok, detail)."""
    s, kw = await _session_for(proxy)
    try:
        async with s.get(SUPPORT_URL, **kw) as r:
            page = await r.text()
            if r.status != 200 or 'name="message"' not in page.lower():
                return False, f"form page {r.status}"
        form = _form_fields(page)
        mh = re.search(r"hash:\s*'([0-9a-f]+)'", page)
        wg = re.search(r'data-action="([^"]+)"[^>]*data-cdata="([^"]+)"', page)
        action = wg.group(1) if wg else "support_form"
        cdata = wg.group(2) if wg else ""
        token = await _solve_turnstile(proxy, action, cdata)
        if not token:
            return False, "captcha not solved"

        cap_data = {"token": token}
        if mh:
            cap_data["hash"] = mh.group(1)
        post_h = {"User-Agent": UA, "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8",
                  "Origin": "https://telegram.org", "Referer": SUPPORT_URL}
        cap_h = {**post_h, **XHR}
        for _ in range(8):
            async with s.post("https://telegram.org/support/captcha",
                              data=cap_data, headers=cap_h, **kw) as r:
                body = await r.text()
            if '"pending"' not in body.lower():
                break
            await asyncio.sleep(0.6)

        message = (comment or "").strip() or REASON_TEXT.get(reason, REASON_TEXT["other"])
        message = (message.rstrip() + "\n\n---\n"
                   + f"Violating account/channel: {target}\n"
                   + f"Category: {reason}")

        payload = dict(form)
        payload["message"] = message[:4000]
        payload["email"] = _rand_email()
        payload["phone"] = _rand_phone()
        payload["legal_name"] = " ".join(w.capitalize() for w in payload["email"].split("@")[0].replace(".", " ").split()[:2])
        if "setln" not in payload:
            payload["setln"] = "ru"
        form_h = {**post_h, "Content-Type": "application/x-www-form-urlencoded"}
        async with s.post(SUPPORT_URL, data=payload, headers=form_h, **kw) as r:
            body = await r.text()
            ok, detail = _verdict(r.status, body, str(r.url))
            return ok, detail
    finally:
        await s.close()


async def _fetch_free_proxies(limit: int = 60) -> list[str]:
    urls = [
        ("http", "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=http&timeout=10000&country=all&ssl=all&anonymity=all"),
        ("socks5", "https://api.proxyscrape.com/v2/?request=displayproxies&protocol=socks5&timeout=10000&country=all"),
        ("socks5", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt"),
        ("http", "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/http/data.txt"),
    ]
    out: list[str] = []
    seen: set[str] = set()
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as s:
        for proto, url in urls:
            try:
                async with s.get(url) as r:
                    data = await r.text()
                for line in data.splitlines():
                    line = line.strip()
                    if ":" not in line:
                        continue
                    hostport = line.replace("http://", "").replace("https://", "").replace("socks5://", "").replace("socks4://", "").strip()
                    if hostport in seen:
                        continue
                    seen.add(hostport)
                    out.append(f"{proto}://{hostport}")
            except Exception:
                continue
    random.shuffle(out)
    return out[:limit]


async def _probe_proxy(proxy: str) -> bool:
    try:
        s, kw = await _session_for(proxy)
        try:
            async with s.get(SUPPORT_URL, **kw) as r:
                body = await r.text()
            return r.status == 200 and 'name="message"' in body.lower() and 'data-sitekey' in body.lower()
        finally:
            await s.close()
    except Exception:
        return False


async def find_working_proxies(limit: int = 3) -> list[str]:
    pool = await _fetch_free_proxies(200)
    good: list[str] = []
    sem = asyncio.Semaphore(40)

    async def one(px: str):
        async with sem:
            return px, await _probe_proxy(px)

    tasks = [asyncio.create_task(one(px)) for px in pool]
    for coro in asyncio.as_completed(tasks):
        px, ok = await coro
        if ok:
            good.append(px)
            if len(good) >= limit:
                for t in tasks:
                    t.cancel()
                break
    return good


async def run(target: str, reason: str, comment: str = "", attempts: int = 3) -> dict:
    """Send web support complaints. Returns a report-shaped dict."""
    result = {"total": attempts, "ok": 0, "failed": 0, "errors": [], "entries": []}
    if not _cap_key():
        result["failed"] = attempts
        result["errors"] = ["no CAPMONSTER_KEY"]
        return result
    try:
        proxies = await find_working_proxies(limit=max(2, attempts))
    except Exception as exc:
        proxies = []
        log.warning("proxy search failed: %s", exc)
    if not proxies:
        result["failed"] = attempts
        result["errors"] = ["no working proxy for telegram.org/support"]
        result["entries"] = [{"name": "web", "ok": False, "error": "no working proxy"} for _ in range(attempts)]
        return result

    for i in range(attempts):
        proxy = proxies[i % len(proxies)]
        name = f"web#{i + 1}"
        try:
            ok, detail = await send_one(proxy, target, reason, comment)
        except Exception as exc:
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        if ok:
            result["ok"] += 1
            result["entries"].append({"name": name, "ok": True, "error": ""})
        else:
            result["failed"] += 1
            result["errors"].append(f"{name}: {detail}")
            result["entries"].append({"name": name, "ok": False, "error": detail[:160]})
        log.info("web %s ok=%s %s", name, ok, detail)
    return result
