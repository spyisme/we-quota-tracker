#!/usr/bin/env python3
"""
headless.py — Headless WE (Telecom Egypt) quota monitor.

Runs the same login / quota polling / auto-relogin logic as the desktop
app (src/gui.py), but with no GUI: it serves a small HTML dashboard and
a JSON API, so it can run on a headless machine (server, NAS, Raspberry
Pi, ...) and be viewed from any browser or from the companion
headlessgui.py desktop widget.

Usage:
    python headless.py [--host 0.0.0.0] [--port 8787] [--interval 120]

Endpoints:
    GET  /              auto-refreshing HTML dashboard
    GET  /api/quota     JSON snapshot of the latest quota state
    POST /api/relogin   manually trigger a re-login (always allowed;
                        ignores the 3-per-hour auto-login limit)

Behaviour:
    * Polls the quota every --interval seconds.
    * When the session expires it re-logins automatically, max 3 times
      per rolling hour; after that it waits for a manual relogin
      (the Relogin button on the dashboard, or POST /api/relogin).

Config: reads LANDLINE / MY_WE_PASSWORD / GOOGLE_API_KEY from
config.json next to this script (same file as the desktop app).
Optional keys: HEADLESS_PORT, HEADLESS_INTERVAL (CLI flags override).

Note: the HTTP API has no authentication — only expose it on a trusted
network, or tunnel it (e.g. SSH port forwarding).
"""

import argparse
import gzip
import http.cookiejar
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    from src.capsolver import solveCaptcha
except ImportError:
    try:
        from capsolver import solveCaptcha
    except ImportError:
        solveCaptcha = None


# ---------------------------------------------------------------------------
# Config helpers (config.json lives next to this script / exe)
# ---------------------------------------------------------------------------

def get_config_path():
    if getattr(sys, "frozen", False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "config.json")


DEFAULT_CONFIG = {
    "LANDLINE": "",
    "MY_WE_PASSWORD": "",
    "GOOGLE_API_KEY": "",
}


def load_config() -> dict:
    path = get_config_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for k, v in DEFAULT_CONFIG.items():
                data.setdefault(k, v)
            return data
        except Exception:
            pass
    return dict(DEFAULT_CONFIG)


def save_config(cfg: dict):
    with open(get_config_path(), "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)


BASE_DIR     = os.path.dirname(get_config_path())
SESSION_FILE = os.path.join(BASE_DIR, "session_data.json")
LOG_FILE     = os.path.join(BASE_DIR, "quota_log.json")

AUTO_LOGIN_LIMIT  = 3
AUTO_LOGIN_WINDOW = 3600.0  # seconds
AUTO_RETRY_DELAY  = 45.0    # seconds


def safe_print(*args, **kwargs):
    try:
        print(*args, **kwargs)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Zero-dependency HTTP session (standard library only — runs anywhere)
# ---------------------------------------------------------------------------

class StandardResponse:
    def __init__(self, raw_bytes: bytes, status_code: int, headers: dict):
        if headers.get("Content-Encoding") == "gzip" or raw_bytes.startswith(b"\x1f\x8b"):
            try:
                self.content = gzip.decompress(raw_bytes)
            except Exception:
                self.content = raw_bytes
        else:
            self.content = raw_bytes
        self.status_code = status_code
        self.headers = headers

    def json(self):
        return json.loads(self.content.decode("utf-8"))


class StandardSession:
    def __init__(self):
        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookie_jar))
        self.headers = {
            "Connection": "keep-alive",
            "sec-ch-ua-platform": "\"Windows\"",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/151.0.0.0 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "sec-ch-ua": "\"Not=A?Brand\";v=\"99\", \"Brave\";v=\"151\", \"Chromium\";v=\"151\"",
            "Content-Type": "application/json; charset=UTF-8",
            "sec-ch-ua-mobile": "?0",
            "Sec-GPC": "1",
            "Origin": "https://my.te.eg",
            "Sec-Fetch-Site": "same-site",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Dest": "empty",
            "Referer": "https://my.te.eg/",
            "Accept-Encoding": "gzip, deflate, br, zstd",
            "Accept-Language": "en-US,en;q=0.9"
        }

    def post(self, url: str, json_data: dict = None, headers: dict = None, timeout: int = 30) -> StandardResponse:
        data = None
        req_headers = dict(self.headers)
        if headers:
            req_headers.update(headers)

        if json_data is not None:
            data = json.dumps(json_data).encode("utf-8")
            req_headers["Content-Type"] = "application/json; charset=UTF-8"

        req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
        try:
            with self.opener.open(req, timeout=timeout) as resp:
                resp_headers = dict(resp.info())
                raw_bytes = resp.read()
                return StandardResponse(raw_bytes, resp.status, resp_headers)
        except urllib.error.HTTPError as e:
            resp_headers = dict(e.headers) if hasattr(e, "headers") else {}
            raw_bytes = e.read() if hasattr(e, "read") else b""
            return StandardResponse(raw_bytes, e.code, resp_headers)

    def get_cookies_dict(self) -> dict:
        return {cookie.name: cookie.value for cookie in self.cookie_jar}

    def set_cookies_from_dict(self, cookies: dict, domain: str = ".te.eg"):
        for name, value in cookies.items():
            ck = http.cookiejar.Cookie(
                version=0, name=name, value=value, port=None, port_specified=False,
                domain=domain, domain_specified=True, domain_initial_dot=domain.startswith("."),
                path="/", path_specified=True, secure=False, expires=None, discard=True,
                comment=None, comment_url=None, rest={}, rfc2109=False
            )
            self.cookie_jar.set_cookie(ck)


# ---------------------------------------------------------------------------
# WE backend flows
# ---------------------------------------------------------------------------

def perform_login():
    session = StandardSession()
    captchaPayload = {"merchantName": "E-Care", "serviceName": "Login", "identifier": _cfg.get("LANDLINE", "")}
    response = session.post("https://captcha.te.eg/api/Captcha/GenerateCaptcha", json_data=captchaPayload)
    captcha = response.json()

    if captcha.get("status") != "Success":
        raise Exception("Captcha request failed")

    captchaToken = captcha["token"]
    if captcha.get("requireInteraction") is False:
        answer = ""
    else:
        if solveCaptcha is None:
            raise Exception("Captcha requires interaction but the capsolver module is unavailable")
        answer = solveCaptcha(captcha["captcha"], _cfg.get("GOOGLE_API_KEY", ""))["letters"]

    landline = _cfg.get("LANDLINE", "")
    acctId = "FBB" + landline[1:] if landline else ""

    loginPayload = {
        "acctId": acctId,
        "password": _cfg.get("MY_WE_PASSWORD", ""),
        "imgCacheKey": captchaToken,
        "appLocale": "en-US",
        "isSelfcare": "Y",
        "isMobile": "N",
        "imgCode": answer,
        "isConvergent": "0"
    }

    session.headers.update({
        "channelid": "702",
        "csrftoken": "",
        "languagecode": "en-US",
        "isselfcare": "true",
        "delegatorsubsid": "",
        "iscoporate": "false",
        "ismobile": "false",
        "systemtype": "",
    })

    response = session.post(
        "https://my.te.eg/echannel/service/besapp/base/rest/busiservice/v1/auth/userAuthenticate",
        json_data=loginPayload
    )
    login = response.json()

    try:
        csrf = login["body"]["token"]
    except (KeyError, TypeError):
        raise Exception("Login failed: invalid credentials or blocked")

    session.headers.update({"csrftoken": csrf})
    subscriberId = login["body"]["subscriber"]["subscriberId"]

    offersPayload = {"msisdn": acctId, "numberServiceType": "FBB", "groupId": ""}
    response = session.post(
        "https://my.te.eg/echannel/service/besapp/base/rest/busiservice/cz/v1/auth/getSubscribedOfferings",
        json_data=offersPayload
    )
    mainOfferId = response.json()["body"]["offeringList"][0]["mainOfferingId"]

    return {
        "cookies": session.get_cookies_dict(),
        "headers": dict(session.headers),
        "subscriberId": subscriberId,
        "mainOfferId": mainOfferId
    }


def fetch_quota(session_data):
    session = StandardSession()
    session.set_cookies_from_dict(session_data.get("cookies", {}))
    session.headers.update(session_data.get("headers", {}))

    quotaPayload = {
        "subscriberId": session_data["subscriberId"],
        "needQueryPoint": "true",
        "mainOfferId": session_data["mainOfferId"],
    }

    try:
        response = session.post(
            "https://my.te.eg/echannel/service/besapp/base/rest/busiservice/cz/cbs/bb/queryFreeUnit",
            json_data=quotaPayload
        )
        quota = response.json()

        if "body" not in quota or not quota["body"]:
            return None

        used   = sum(float(item.get('used', 0)) for item in quota['body'])
        remain = sum(float(item.get('actualRemain', 0)) for item in quota['body'])
        total  = sum(float(item.get('total', 0)) for item in quota['body'])

        if total == 0 and (used + remain) > 0:
            total = used + remain

        # Days left until renewal, plus the offer name for display.
        remaining_days = None
        offer_name = ""
        for item in quota["body"]:
            if not offer_name:
                offer_name = item.get("offerName", "") or ""
            for detail in (item.get("freeUnitBeanDetailList") or []):
                days = detail.get("remainingDaysForRenewal")
                if days is None:
                    continue
                try:
                    days = int(days)
                except (TypeError, ValueError):
                    continue
                if remaining_days is None or days > remaining_days:
                    remaining_days = days

        # Fallback: derive days from the quota expireTime timestamp (ms epoch).
        if remaining_days is None:
            for item in quota["body"]:
                expire_ms = item.get("expireTime")
                if expire_ms:
                    try:
                        import math
                        remaining_days = max(0, math.ceil((expire_ms / 1000.0 - time.time()) / 86400.0))
                    except (TypeError, ValueError):
                        pass
                    if remaining_days is not None:
                        break

        return {"used": used, "remain": remain, "total": total,
                "remaining_days": remaining_days, "offer_name": offer_name}
    except Exception:
        return None


def log_usage(used, remain, total):
    now = time.time()
    try:
        if os.path.exists(LOG_FILE):
            with open(LOG_FILE, "r", encoding="utf-8") as f:
                logs = json.load(f)
        else:
            logs = []
    except Exception:
        logs = []

    logs.append({"timestamp": now, "used": used, "remain": remain, "total": total})
    logs = [log for log in logs if log["timestamp"] >= now - 86400]

    with open(LOG_FILE, "w", encoding="utf-8") as f:
        json.dump(logs, f)

    return logs


def get_used_last_30_mins(logs):
    if not logs:
        return 0.0
    now = time.time()
    cutoff = now - 1800
    current_used = float(logs[-1].get("used", 0))

    old_used = None
    for log in reversed(logs):
        if log.get("timestamp", 0) <= cutoff:
            old_used = float(log.get("used", 0))
            break

    if old_used is None:
        old_used = float(logs[0].get("used", 0))

    diff = current_used - old_used
    if diff < 0:
        diff = max(0.0, current_used)

    return round(max(0.0, diff), 2)


# ---------------------------------------------------------------------------
# Shared state, auto-login rate limiter (max 3 per rolling hour)
# ---------------------------------------------------------------------------

_cfg = load_config()

_state_lock = threading.Lock()
_state = {
    "status": "starting",          # starting | ok | login_pending | login_failed | manual_relogin_required
    "used": None,
    "remain": None,
    "total": None,
    "remaining_days": None,
    "offer_name": "",
    "used_last_30_min": None,
    "last_updated": None,
    "auto_logins_left": AUTO_LOGIN_LIMIT,
    "message": "Starting up...",
}

_login_times = []
_login_mutex = threading.Lock()


def update_state(**kwargs):
    with _state_lock:
        _state.update(kwargs)


def snapshot_state():
    with _state_lock:
        return dict(_state)


def _auto_logins_left():
    now = time.time()
    with _state_lock:
        _login_times[:] = [t for t in _login_times if now - t < AUTO_LOGIN_WINDOW]
        return AUTO_LOGIN_LIMIT - len(_login_times)


def _record_auto_login():
    with _state_lock:
        _login_times.append(time.time())


def load_session():
    try:
        with open(SESSION_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_session(session_data):
    with open(SESSION_FILE, "w", encoding="utf-8") as f:
        json.dump(session_data, f)


def _set_ok(data):
    logs = log_usage(data["used"], data["remain"], data["total"])
    used_30 = get_used_last_30_mins(logs)
    update_state(
        status="ok",
        used=data["used"],
        remain=data["remain"],
        total=data["total"],
        remaining_days=data.get("remaining_days"),
        offer_name=data.get("offer_name", "") or "",
        used_last_30_min=used_30,
        last_updated=time.strftime("%Y-%m-%d %I:%M:%S %p"),
        message="",
    )


def do_fetch(session):
    data = fetch_quota(session)
    if data is None:
        return False
    _set_ok(data)
    return True


def _login_and_fetch():
    """Performs a full login then immediately fetches the quota. Caller holds _login_mutex."""
    try:
        session = perform_login()
    except Exception as e:
        safe_print(f"[LOGIN] failed: {e}")
        return False
    save_session(session)
    return do_fetch(session)


def try_auto_relogin(reason):
    """Auto re-login if the hourly budget allows it.
    Returns True on success/skip, the string 'retry' if a retry is scheduled, False otherwise."""
    if not _login_mutex.acquire(blocking=False):
        return True  # another login is already in progress

    try:
        left = _auto_logins_left()
        if left <= 0:
            update_state(status="manual_relogin_required",
                         message=f"{reason}: 3 auto-logins/hour used - trigger a manual relogin")
            safe_print(f"[AUTO-LOGIN] hourly limit reached ({reason}); manual relogin required.")
            return False

        _record_auto_login()
        update_state(status="login_pending", message=f"{reason}: logging in...",
                     auto_logins_left=_auto_logins_left())
        safe_print(f"[AUTO-LOGIN] {reason} ({_auto_logins_left()} attempt(s) left this hour)")

        if _login_and_fetch():
            return True

        left = _auto_logins_left()
        if left > 0:
            update_state(status="login_failed",
                         message=f"login failed: auto-retry in {AUTO_RETRY_DELAY:.0f}s ({left} attempt(s) left this hour)")
            return "retry"

        update_state(status="manual_relogin_required",
                     message="login failed: 3 auto-logins/hour used - trigger a manual relogin")
        return False
    finally:
        _login_mutex.release()


def manual_relogin():
    """Manual re-login requested via the API/button — always allowed, ignores the hourly limit."""
    if not _login_mutex.acquire(blocking=False):
        return False

    def run():
        try:
            update_state(status="login_pending", message="manual relogin requested")
            safe_print("[LOGIN] manual relogin requested")
            _login_and_fetch()
        finally:
            _login_mutex.release()

    threading.Thread(target=run, daemon=True).start()
    return True


def worker_loop(interval):
    next_retry_at = 0.0
    while True:
        try:
            now = time.time()
            if now < next_retry_at:
                time.sleep(min(2.0, max(0.0, next_retry_at - now)))
                continue

            session = load_session()
            if session is None:
                result = try_auto_relogin("no saved session")
            elif not do_fetch(session):
                result = try_auto_relogin("session expired")
            else:
                result = True

            if result == "retry":
                next_retry_at = time.time() + AUTO_RETRY_DELAY
                continue
        except Exception as e:
            safe_print(f"[WORKER] unexpected error: {e}")

        time.sleep(interval)


# ---------------------------------------------------------------------------
# Dashboard (single inline HTML page, polls /api/quota)
# ---------------------------------------------------------------------------

DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>WE Quota Tracker</title>
<style>
  :root { --bg:#151821; --card:#1c1f2e; --fg:#f5f6fa; --sub:#a4b0be; --accent:#8c7ae6;
          --green:#2ecc71; --yellow:#f1c40f; --red:#e74c3c; }
  * { box-sizing:border-box; margin:0; padding:0; }
  body { background:var(--bg); color:var(--fg); font-family:"Segoe UI",system-ui,sans-serif;
         min-height:100vh; display:flex; align-items:center; justify-content:center; }
  .card { background:var(--card); border-radius:16px; padding:28px 36px; text-align:center;
          width:min(92vw,380px); box-shadow:0 10px 30px rgba(0,0,0,.45); }
  h1 { font-size:18px; margin-bottom:2px; }
  .offer { color:var(--sub); font-size:12px; min-height:16px; margin-bottom:14px; }
  .gauge { position:relative; width:190px; height:190px; margin:0 auto 10px; }
  svg { transform:rotate(-90deg); }
  .ring-bg { fill:none; stroke:#2f3640; stroke-width:13; }
  .ring-fg { fill:none; stroke:var(--accent); stroke-width:13; stroke-linecap:round;
             transition:stroke-dasharray .6s ease, stroke .3s; }
  .center { position:absolute; inset:0; display:flex; flex-direction:column;
            align-items:center; justify-content:center; gap:2px; }
  #remain { font-size:26px; font-weight:700; }
  #percent { color:var(--sub); font-size:11px; }
  #total { font-size:13px; font-weight:600; }
  .days { font-size:14px; font-weight:700; min-height:20px; margin:6px 0 2px; }
  .recent { color:var(--yellow); font-size:12px; min-height:16px; }
  .meta { color:var(--sub); font-size:11px; margin-top:10px; display:flex; justify-content:space-between; }
  .status { color:var(--red); font-size:12px; min-height:16px; margin-top:8px; }
  #relogin { display:none; margin-top:12px; background:var(--accent); border:0; color:#fff;
             font:600 13px "Segoe UI",system-ui; padding:9px 26px; border-radius:8px; cursor:pointer; }
  #relogin:hover { background:#7b6bd4; }
</style>
</head>
<body>
<main class="card">
  <h1>WE Quota Tracker</h1>
  <div class="offer" id="offer"></div>
  <div class="gauge">
    <svg viewBox="0 0 190 190" width="190" height="190">
      <circle class="ring-bg" cx="95" cy="95" r="80"/>
      <circle class="ring-fg" id="ring" cx="95" cy="95" r="80"/>
    </svg>
    <div class="center">
      <div id="remain">-- GB</div>
      <div id="percent"></div>
      <div id="total"></div>
    </div>
  </div>
  <div class="days" id="days"></div>
  <div class="recent" id="recent"></div>
  <div class="meta"><span id="updated">--</span><span id="logins"></span></div>
  <div class="status" id="status"></div>
  <button id="relogin">Relogin</button>
</main>
<script>
const C = 2 * Math.PI * 80;
const ring = document.getElementById('ring');
const el = id => document.getElementById(id);
const COLORS = { green:'#2ecc71', yellow:'#f1c40f', red:'#e74c3c' };
const fracColor = f => f >= .5 ? COLORS.green : f >= .2 ? COLORS.yellow : COLORS.red;
const STATUS_MSG = {
  starting: 'Starting up…',
  login_pending: 'Logging in… (solving captcha)',
  login_failed: 'Login failed — retrying automatically',
  manual_relogin_required: 'Auto-login limit reached — click Relogin',
  unreachable: 'Server unreachable'
};
let last = null;

function render(d) {
  if (d.status === 'ok') last = d;
  const v = (d.status === 'unreachable' && last)
    ? Object.assign({}, last, { status: 'unreachable', message: d.message })
    : d;

  const hasData = v.remain != null && v.total > 0;
  const frac = hasData ? Math.max(0, Math.min(1, v.remain / v.total)) : 0;
  ring.setAttribute('stroke-dasharray', (frac * C) + ' ' + C);
  const col = fracColor(frac);
  ring.style.stroke = col;
  el('remain').textContent = hasData ? v.remain.toFixed(2) + ' GB' : '-- GB';
  el('remain').style.color = hasData ? col : '';
  el('percent').textContent = hasData ? Math.round(frac * 100) + '% remaining' : '';
  el('total').textContent = hasData ? 'of ' + v.total.toFixed(0) + ' GB' : '';
  el('offer').textContent = v.offer_name || '';

  if (v.remaining_days != null) {
    el('days').textContent = '\u23F3 ' + v.remaining_days +
      (v.remaining_days === 1 ? ' day' : ' days') + ' until renewal';
    el('days').style.color = v.remaining_days <= 3 ? COLORS.red :
                             v.remaining_days <= 7 ? COLORS.yellow : COLORS.green;
  } else {
    el('days').textContent = '';
  }

  el('recent').textContent = v.used_last_30_min != null
    ? 'Last 30 min: ' + v.used_last_30_min + ' GB used' : '';
  el('updated').textContent = v.last_updated ? 'Updated: ' + v.last_updated : '--';
  el('logins').textContent = 'Auto-logins left: ' +
    (v.auto_logins_left != null ? v.auto_logins_left : '-');
  el('status').textContent = v.status === 'ok' ? '' : (v.message || STATUS_MSG[v.status] || v.status);
  el('relogin').style.display =
    (v.status === 'manual_relogin_required' || v.status === 'login_failed') ? 'inline-block' : 'none';
}

async function poll() {
  try { render(await (await fetch('/api/quota')).json()); }
  catch (e) { render({ status: 'unreachable', message: 'Cannot reach server' }); }
}

el('relogin').onclick = async () => {
  el('relogin').disabled = true;
  try { await fetch('/api/relogin', { method: 'POST' }); } catch (e) {}
  setTimeout(() => { el('relogin').disabled = false; poll(); }, 4000);
};

poll();
setInterval(poll, 10000);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

class Handler(BaseHTTPRequestHandler):
    server_version = "WEQuotaHeadless/1.0"

    def _send(self, code, body, ctype):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send(200, DASHBOARD_HTML, "text/html; charset=utf-8")
        elif path == "/api/quota":
            self._send(200, json.dumps(snapshot_state()), "application/json; charset=utf-8")
        else:
            self._send(404, '{"error": "not found"}', "application/json; charset=utf-8")

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path == "/api/relogin":
            started = manual_relogin()
            body = json.dumps({"status": "started" if started else "busy"})
            self._send(200 if started else 409, body, "application/json; charset=utf-8")
        else:
            self._send(404, '{"error": "not found"}', "application/json; charset=utf-8")

    def log_message(self, format, *args):
        pass  # keep the console quiet; worker prints its own status lines


def main():
    cfg = load_config()

    ap = argparse.ArgumentParser(description="Headless WE quota monitor (HTML dashboard + JSON API)")
    ap.add_argument("--host", default="0.0.0.0", help="bind address (default 0.0.0.0)")
    ap.add_argument("--port", type=int, default=int(cfg.get("HEADLESS_PORT", 8787)),
                    help="port to listen on (default 8787, or HEADLESS_PORT from config.json)")
    ap.add_argument("--interval", type=int, default=int(cfg.get("HEADLESS_INTERVAL", 120)),
                    help="seconds between quota refreshes (default 120)")
    args = ap.parse_args()

    global _cfg
    _cfg = cfg

    if not _cfg.get("LANDLINE") or not _cfg.get("MY_WE_PASSWORD"):
        safe_print("[INFO] LANDLINE / MY_WE_PASSWORD are not set in config.json — logins will fail until configured.")

    threading.Thread(target=worker_loop, args=(args.interval,), daemon=True).start()

    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    display_host = "127.0.0.1" if args.host in ("0.0.0.0", "") else args.host
    safe_print(f"[HEADLESS] dashboard: http://{display_host}:{args.port}/")
    safe_print(f"[HEADLESS] API:       http://{display_host}:{args.port}/api/quota")
    safe_print(f"[HEADLESS] polling every {args.interval}s | auto-relogin limit: {AUTO_LOGIN_LIMIT}/hour")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        safe_print("\n[HEADLESS] shutting down.")
        srv.shutdown()


if __name__ == "__main__":
    main()
