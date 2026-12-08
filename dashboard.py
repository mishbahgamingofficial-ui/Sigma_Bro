"""Web dashboard & API (split from bot.py)."""

import config
import state
from aiohttp import web
from datetime import datetime
from datetime import timedelta
from datetime import timezone
import hashlib
import hmac
import json
import re
import time
from buttons import get_growth_metrics
from db import _utc_iso, get_connection, run_db
from emojis import send_premium
from ui import admin_header, admin_section, get_uptime




# ------------------ GLASSMORPHISM LUXURY WEB DASHBOARD & API ------------------
def dashboard_authorized(request) -> bool:
    """True only when a correct DASHBOARD_TOKEN is supplied."""
    if not config.DASHBOARD_TOKEN:
        return False
    supplied = request.query.get("token", "") or request.headers.get(
        "X-Dashboard-Token", ""
    )
    return bool(supplied) and hmac.compare_digest(supplied, config.DASHBOARD_TOKEN)



async def web_handler(request):
    if not config.DASHBOARD_TOKEN:
        return web.Response(
            text="Dashboard disabled: set the DASHBOARD_TOKEN env var.",
            status=503,
        )
    if not dashboard_authorized(request):
        return web.Response(
            text="Unauthorized: a valid dashboard token is required.",
            status=401,
        )
    total_u = len(state.tracked_users)
    blocked_count = sum(uid in state.blocked_users for uid in state.tracked_users)
    active_users = total_u - blocked_count
    reach_pct = int(active_users * 100 / total_u) if total_u else 0
    reach_label = f"{reach_pct}%" if total_u else "No data"
    j_today, j_yest, vip_cnt = get_growth_metrics()
    total_clicks = sum(state.click_stats.values())
    sup_c = state.click_stats.get("support", 0)
    vip_c = state.click_stats.get("vip_profile", 0)
    status_label = "MAINTENANCE" if state.maintenance_mode else "OPERATIONAL"
    status_color = "#f59e0b" if state.maintenance_mode else "#10b981"

    snapshot_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    growth_delta = j_today - j_yest
    growth_scale = max(j_today, j_yest, 1)
    snapshot = json.dumps({
        "captured_utc": snapshot_at, "tracked_users": total_u,
        "not_marked_blocked": active_users, "blocked": blocked_count,
        "reachability_pct": reach_pct if total_u else None,
        "joined_today": j_today, "joined_yesterday": j_yest,
        "vip_members": vip_cnt, "module_clicks": total_clicks,
        "support_clicks": sup_c, "profile_clicks": vip_c,
        "maintenance": bool(state.maintenance_mode),
    })
    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="referrer" content="no-referrer">
<title>Sigma Bro | AURORA TELEMETRY</title>
<style>
  :root {{
    --bg: #05070d;
    --card: rgba(16, 22, 36, 0.78);
    --border: rgba(255, 255, 255, 0.08);
    --accent: #00f2fe;
    --gold: #fbbf24;
    --text: #f8fafc;
    --muted: #94a3b8;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    background: radial-gradient(circle at 15% 20%, #0f172a 0%, #05070d 75%);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    min-height: 100vh;
    display: flex;
    justify-content: center;
    align-items: center;
    padding: 24px;
  }}
  .shell {{
    width: 100%;
    max-width: 780px;
    background: var(--card);
    backdrop-filter: blur(20px);
    border: 1px solid var(--border);
    border-radius: 24px;
    padding: 32px;
    box-shadow: 0 25px 60px rgba(0, 0, 0, 0.65), 0 0 40px rgba(0, 242, 254, 0.06);
  }}
  .top {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    border-bottom: 1px solid var(--border);
    padding-bottom: 20px;
    margin-bottom: 24px;
    flex-wrap: wrap;
    gap: 12px;
  }}
  .brand {{ display: flex; align-items: center; gap: 12px; }}
  .brand-icon {{
    width: 44px; height: 44px; border-radius: 12px;
    background: linear-gradient(135deg, #00f2fe, #4facfe);
    display: flex; align-items: center; justify-content: center;
    font-size: 22px; box-shadow: 0 0 20px rgba(0, 242, 254, 0.35);
  }}
  h1 {{ font-size: 20px; font-weight: 700; letter-spacing: 0.5px; }}
  .sub {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 1.2px; }}
  .pill {{
    display: inline-flex; align-items: center; gap: 8px;
    background: rgba(16, 185, 129, 0.12);
    border: 1px solid {status_color}55;
    color: {status_color};
    padding: 6px 14px; border-radius: 999px; font-size: 12px; font-weight: 700;
    letter-spacing: 0.8px;
  }}
  .dot {{
    width: 8px; height: 8px; border-radius: 50%; background: {status_color};
    box-shadow: 0 0 10px {status_color};
  }}
  .grid {{
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(165px, 1fr));
    gap: 16px;
    margin-bottom: 24px;
  }}
  .kpi {{
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 18px;
  }}
  .kpi-label {{ font-size: 12px; color: var(--muted); margin-bottom: 8px; }}
  .kpi-val {{ font-size: 26px; font-weight: 800; color: #fff; }}
  .kpi-sub {{ font-size: 12px; color: var(--accent); margin-top: 4px; }}
  .bar-wrap {{
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 18px;
  }}
  .bar-head {{ display: flex; justify-content: space-between; font-size: 13px; margin-bottom: 10px; }}
  .progress {{
    width: 100%; height: 10px; background: rgba(255, 255, 255, 0.07);
    border-radius: 999px; overflow: hidden;
  }}
  .fill {{
    width: {reach_pct}%; height: 100%;
    background: linear-gradient(90deg, #00f2fe, #4facfe);
    border-radius: 999px;
  }}
  .footer {{
    margin-top: 22px; display: flex; justify-content: space-between;
    font-size: 12px; color: var(--muted); flex-wrap: wrap; gap: 8px;
  }}
  /* Button colour palette — same system as the Telegram buttons:
     emerald = primary/go, gold = VIP, red = danger, slate = neutral. */
  .actions {{
    display: flex; gap: 10px; flex-wrap: wrap; margin: 4px 0 20px;
  }}
  .btn {{
    display: inline-flex; align-items: center; gap: 8px;
    padding: 10px 18px; border-radius: 10px; border: 1px solid transparent;
    font-size: 13px; font-weight: 700; cursor: pointer; text-decoration: none;
    transition: background 120ms ease, transform 120ms ease, box-shadow 120ms ease;
  }}
  .btn:hover {{ transform: translateY(-1px); }}
  .btn:focus-visible {{ outline: 2px solid #fff; outline-offset: 2px; }}
  .btn-primary {{ background: #10b981; color: #04130d; }}
  .btn-primary:hover {{ background: #059669; box-shadow: 0 6px 18px rgba(16, 185, 129, 0.35); }}
  .btn-gold {{ background: #fbbf24; color: #231303; }}
  .btn-gold:hover {{ background: #d97706; box-shadow: 0 6px 18px rgba(251, 191, 36, 0.35); }}
  .btn-danger {{ background: #f43f5e; color: #ffffff; }}
  .btn-danger:hover {{ background: #e11d48; box-shadow: 0 6px 18px rgba(244, 63, 94, 0.35); }}
  .btn-neutral {{ background: #2a2e39; color: #f3f4f6; border-color: #3f4654; }}
  .btn-neutral:hover {{ background: #3f4654; }}

  /* Aurora: local CSS only, no tracking, no new dependencies. */
  :root {{
    color-scheme: dark;
    --bg: #080b15;
    --card: rgba(17, 24, 43, .93);
    --accent: #a5b4fc;
    --border: rgba(170, 189, 255, .16);
    --muted: #aab7d0;
  }}
  body {{
    background: radial-gradient(ellipse at 12% 5%, #29265c 0%, transparent 42%),
                radial-gradient(ellipse at 100% 100%, #10394a 0%, transparent 45%), var(--bg);
    align-items: flex-start;
    padding: clamp(14px, 5vw, 64px) 16px;
  }}
  .shell {{
    max-width: 920px;
    padding: clamp(18px, 4vw, 38px);
    border-radius: 28px;
    position: relative;
    overflow: hidden;
    backdrop-filter: none;
    box-shadow: 0 24px 80px #0008;
    animation: aurora-enter .45s ease-out both;
  }}
  .shell::before {{
    content: "";
    position: absolute;
    inset: 0 0 auto;
    height: 2px;
    background: linear-gradient(90deg, transparent, #a5b4fc, #67e8f9, transparent);
    pointer-events: none;
  }}
  .top {{ align-items: center; margin-bottom: 28px; }}
  .brand-icon {{
    width: 52px; height: 52px; flex-shrink: 0;
    border-radius: 17px;
    color: #fff;
    background: linear-gradient(145deg, #6366f1, #312e81);
    box-shadow: 0 8px 26px #6366f155;
    font-size: 27px; font-weight: 800;
  }}
  h1 {{ font-size: clamp(19px, 3.5vw, 27px); letter-spacing: -.045em; }}
  .sub {{ line-height: 1.65; letter-spacing: .07em; overflow-wrap: anywhere; }}
  .pill {{ background: #101828; white-space: nowrap; }}
  .grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }}
  .kpi, .bar-wrap {{
    background: linear-gradient(150deg, #ffffff0b, #ffffff03);
    border-radius: 19px;
    min-width: 0;
    padding: clamp(14px, 3vw, 23px);
  }}
  .kpi {{
    transition: transform .18s ease, border-color .18s ease, background .18s ease;
    animation: aurora-enter .45s ease-out both;
  }}
  .kpi:nth-child(2) {{ animation-delay: .045s; }}
  .kpi:nth-child(3) {{ animation-delay: .09s; }}
  .kpi:nth-child(4) {{ animation-delay: .135s; }}
  .kpi-label {{ font-size: 11px; font-weight: 700; letter-spacing: .085em; }}
  .kpi-val {{ font-size: clamp(24px, 5vw, 42px); line-height: 1.2; font-variant-numeric: tabular-nums; overflow-wrap: anywhere; }}
  .kpi-sub {{ color: var(--muted); line-height: 1.55; overflow-wrap: anywhere; }}
  .bar-head {{ gap: 12px; align-items: baseline; line-height: 1.5; }}
  .progress {{ height: 12px; }}
  .fill {{
    background: linear-gradient(90deg, #818cf8, #67e8f9);
    transform-origin: left center;
    animation: aurora-grow .65s .12s ease-out both;
  }}
  .actions {{ margin-top: 20px; gap: 10px; }}
  .btn {{ min-height: 44px; border-radius: 13px; justify-content: center; }}
  .btn:active {{ transform: scale(.98); }}
  .footer {{ border-top: 1px solid var(--border); padding-top: 18px; line-height: 1.6; }}
  @keyframes aurora-enter {{
    from {{ opacity: 0; transform: translateY(8px); }}
    to {{ opacity: 1; transform: translateY(0); }}
  }}
  @keyframes aurora-grow {{
    from {{ transform: scaleX(0); }}
    to {{ transform: scaleX(1); }}
  }}
  @media (hover: hover) {{
    .kpi:hover {{ transform: translateY(-2px); border-color: #a5b4fc88; background: #ffffff0b; }}
  }}
  @media (max-width: 360px) {{
    .grid {{ grid-template-columns: 1fr; }}
    .actions .btn {{ flex: 1 1 100%; }}
  }}
  .compare {{ display: grid; gap: 10px; margin-top: 14px; }}
  .compare-row {{ display: grid; grid-template-columns: 78px 1fr 45px; gap: 10px; align-items: center; font-size: 13px; }}
  .compare-row strong {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .compare-fill {{ height: 100%; background: #a5b4fc; border-radius: 999px; }}
  .compare-row:nth-child(2) .compare-fill {{ background: #64748b; }}
  .ops-note {{ color: var(--muted); font-size: 12px; line-height: 1.6; margin-top: 10px; }}
  .ops-controls {{ display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 14px; }}
  .ops-controls label {{ font-size: 13px; color: var(--muted); }}
  .ops-controls select {{ color: var(--text); background: #20283c; padding: 10px; border: 1px solid var(--border); border-radius: 10px; }}
  @media (prefers-reduced-motion: reduce) {{
    *, *::before, *::after {{ animation: none !important; transition: none !important; transform: none !important; }}
  }}
</style>
</head>
<body>
  <main class="shell">
    <div class="top">
      <div class="brand">
        <div class="brand-icon" aria-hidden="true">Σ</div>
        <div>
          <h1>Sigma Bro · Aurora</h1>
          <div class="sub">@{state.bot_username_cache or 'VIP_BOT'} • Theme: {state.anim_style.upper()}</div>
        </div>
      </div>
      <div class="pill"><span class="dot"></span>{status_label}</div>
    </div>

    <div class="grid">
      <div class="kpi">
        <div class="kpi-label">TOTAL USERS</div>
        <div class="kpi-val">{total_u}</div>
        <div class="kpi-sub">+{j_today} joined today (Yest: +{j_yest})</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">NOT MARKED BLOCKED</div>
        <div class="kpi-val">{active_users}</div>
        <div class="kpi-sub">{reach_label} of tracked users</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">DIAMOND VIPs</div>
        <div class="kpi-val" style="color: var(--gold);">{vip_cnt}</div>
        <div class="kpi-sub">{len(state.ADMIN_IDS)} Active Admins</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">MODULE CLICKS</div>
        <div class="kpi-val">{total_clicks}</div>
        <div class="kpi-sub">🎧 {sup_c} support | 💎 {vip_c} VIP views</div>
      </div>
    </div>

    <div class="bar-wrap">
      <div class="bar-head">
        <span><strong>Database Reachability Index</strong> ({active_users} not marked blocked / {blocked_count} blocked)</span>
        <span><strong>{reach_label}</strong></span>
      </div>
      <div class="progress" role="progressbar" aria-label="Database reachability" aria-valuemin="0" aria-valuemax="100" aria-valuenow="{reach_pct}"><div class="fill"></div></div>
    </div>

    <div class="bar-wrap" style="margin-top:14px">
      <div class="bar-head"><strong>Member growth</strong><span>{growth_delta:+,} vs yesterday</span></div>
      <div class="compare">
        <div class="compare-row"><span>Today</span><div class="progress" aria-hidden="true"><div class="compare-fill" style="width:{j_today * 100 / growth_scale:.2f}%"></div></div><strong>{j_today:,}</strong></div>
        <div class="compare-row"><span>Yesterday</span><div class="progress" aria-hidden="true"><div class="compare-fill" style="width:{j_yest * 100 / growth_scale:.2f}%"></div></div><strong>{j_yest:,}</strong></div>
      </div>
      <p class="ops-note">Today is a partial day. Reachability is based on stored block status, not a live delivery test.</p>
    </div>
    <div class="ops-controls">
      <label for="refreshInterval">Auto-refresh</label>
      <select id="refreshInterval"><option value="15">15 seconds</option><option value="30">30 seconds</option><option value="60">60 seconds</option><option value="0">Off</option></select>
      <span id="refreshState" class="ops-note">Manual refresh available</span>
    </div>
    <div class="actions">
      <button class="btn btn-primary" onclick="location.reload()">⟳ Refresh</button>
      <button class="btn btn-neutral" id="exportSnapshot" type="button">↓ Export CSV</button>
      <a class="btn btn-gold" href="/verify">💎 Open Verify Panel</a>
      <a class="btn btn-neutral" href="/health">● Health JSON</a>
    </div>

    <div class="footer">
      <span>⏱ Live Server Uptime: <strong>{get_uptime()}</strong></span>
      <span>Snapshot: <time datetime="{snapshot_at}">{snapshot_at}</time></span>
    </div>
  </main>
<script>
(() => {{
  const snapshot = {snapshot};
  const interval = document.getElementById("refreshInterval");
  const status = document.getElementById("refreshState");
  const allowed = ["15", "30", "60", "0"];
  try {{
    const saved = sessionStorage.getItem("sigma.refreshInterval");
    if (allowed.includes(saved)) interval.value = saved;
  }} catch (_) {{}}
  let due = 0;
  function reset() {{ due = Date.now() + Number(interval.value) * 1000; }}
  function tick() {{
    if (interval.value === "0") {{ status.textContent = "Paused"; return; }}
    if (document.hidden) {{ status.textContent = "Paused while hidden"; return; }}
    const seconds = Math.ceil((due - Date.now()) / 1000);
    if (seconds <= 0) {{ location.reload(); return; }}
    status.textContent = "Next refresh in " + seconds + "s";
  }}
  interval.addEventListener("change", () => {{
    try {{ sessionStorage.setItem("sigma.refreshInterval", interval.value); }} catch (_) {{}}
    reset(); tick();
  }});
  document.addEventListener("visibilitychange", () => {{ reset(); tick(); }});
  document.getElementById("exportSnapshot").addEventListener("click", () => {{
    const csv = ["metric,value", ...Object.entries(snapshot).map(([key, value]) => key + "," + (value ?? ""))].join("\\r\\n");
    const url = URL.createObjectURL(new Blob([csv], {{type: "text/csv;charset=utf-8"}}));
    const link = document.createElement("a");
    link.href = url; link.download = "sigma-analytics.csv";
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }});
  reset(); tick(); setInterval(tick, 1000);
}})();
</script>
</body>
</html>"""
    return web.Response(text=html, content_type="text/html", headers={
        "Cache-Control": "no-store", "Referrer-Policy": "no-referrer",
    })



async def health_json_handler(request):
    # Minimal on purpose: Render's health check needs a 200, nobody
    # needs user/admin/click counts from a public endpoint.
    return web.json_response({"status": "ok", "uptime": get_uptime()})



def validate_init_data(init_data: str, bot_token: str):
    """Validate Telegram WebApp initData (HMAC-SHA256, Bot API spec).

    Returns the parsed ``user`` dict on success, else None.
    """
    if not init_data or not bot_token:
        return None
    try:
        from urllib.parse import parse_qsl

        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = pairs.pop("hash", None)
        if not received_hash:
            return None
        auth_date = int(pairs.get("auth_date", "0"))
        if auth_date <= 0 or time.time() - auth_date > 86400:
            return None
        data_check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
        secret = hmac.digest(b"WebAppData", bot_token.encode(), "sha256")
        expected = hmac.new(
            secret, data_check.encode(), hashlib.sha256
        ).hexdigest()
        if not hmac.compare_digest(expected, received_hash):
            return None
        user = json.loads(pairs.get("user", "{}"))
        if not isinstance(user, dict) or "id" not in user:
            return None
        return user
    except Exception:
        return None



VERIFY_PAGE_HTML = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Sigma_Bro — Verify UID</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>body{font-family:sans-serif;background:#0A0B0D;color:#F3F4F6;
margin:0;padding:24px}input{width:100%;padding:12px;margin:12px 0;
background:#0E1014;color:#F3F4F6;border:1px solid #2A2E39;border-radius:6px}
/* Button colour palette — same system as the Telegram buttons:
   emerald = primary/go, gold = VIP, red = danger, slate = neutral. */
.btn{display:block;width:100%;padding:12px;border:1px solid transparent;border-radius:6px;font-weight:700;cursor:pointer;transition:background 120ms ease,box-shadow 120ms ease}
.btn:hover{box-shadow:0 6px 18px rgba(0,0,0,.45)}
.btn:focus-visible{outline:2px solid #fff;outline-offset:2px}
.btn-primary{background:#10B981;color:#04130D}
.btn-primary:hover{background:#059669}
.btn-gold{background:#FBBF24;color:#231303}
.btn-gold:hover{background:#D97706}
.btn-danger{background:#F43F5E;color:#fff}
.btn-danger:hover{background:#E11D48}
.btn-neutral{background:#2A2E39;color:#F3F4F6;border-color:#3F4654;margin-top:8px}
.btn-neutral:hover{background:#3F4654}
#msg{margin-top:14px}</style></head>
<body><h2>Verify your UID</h2>
<p>Enter the UID from your registered account. It goes straight to the admins.</p>
<input id="uid" placeholder="Enter your UID" maxlength="20">
<button id="go" class="btn btn-primary">Submit UID</button><button id="clear" class="btn btn-neutral" type="button">Clear</button><div id="msg"></div>
<script>
const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
document.getElementById('go').onclick = async () => {
  const msg = document.getElementById('msg');
  if (!tg || !tg.initData) { msg.textContent = 'Please open this page from inside Telegram.'; return; }
  const uid = document.getElementById('uid').value.trim();
  msg.textContent = 'Submitting...';
  const r = await fetch('/api/submit-uid', {method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({uid: uid, initData: tg.initData})});
  const d = await r.json();
  msg.textContent = d.ok ? (d.status === 'already_submitted'
    ? 'Already submitted — an admin will check it.'
    : 'Submitted! An admin will check your UID shortly.')
    : ('Error: ' + (d.error || 'failed'));
document.getElementById('clear').onclick = () => {
  document.getElementById('uid').value = '';
  document.getElementById('msg').textContent = '';
};
</script></body></html>"""



async def verify_page_handler(request):
    return web.Response(text=VERIFY_PAGE_HTML, content_type="text/html")



def _submit_uid_once(tg_id: int, uid: str) -> str:
    """Sync UID-submit check+insert (one connection, dedup within
    the hour). Sync — the web handler runs it via run_db() so a
    2-round-trip MySQL write never stalls the bot's event loop.
    Returns "already_submitted" or "submitted"."""
    with get_connection() as conn:
        cur = conn.cursor()
        one_hour_ago = _utc_iso(datetime.now(timezone.utc) - timedelta(hours=1))
        cur.execute(
            "SELECT id FROM uid_submissions WHERE telegram_id=? AND uid=? "
            "AND status='pending' AND created_at > ?",
            (tg_id, uid, one_hour_ago),
        )
        if cur.fetchone():
            return "already_submitted"
        cur.execute(
            "INSERT INTO uid_submissions (telegram_id, uid, status, created_at) "
            "VALUES (?, ?, 'pending', ?)",
            (tg_id, uid, _utc_iso(datetime.now(timezone.utc))),
        )
    return "submitted"



async def submit_uid_handler(request):
    try:
        payload = await request.json()
    except Exception:
        return web.json_response(
            {"ok": False, "error": "Invalid JSON."}, status=400
        )
    uid = str(payload.get("uid", "")).strip().upper()
    if not re.fullmatch(r"(?:UID-)?[A-Z0-9]{6,20}", uid):
        return web.json_response(
            {"ok": False, "error": "Invalid UID format."}, status=400
        )
    user = validate_init_data(str(payload.get("initData", "")), config.BOT_TOKEN)
    if user is None:
        return web.json_response(
            {"ok": False, "error": "Telegram validation failed."}, status=401
        )
    tg_id = int(user["id"])
    # Perf (2026-11-08): the dedup SELECT + INSERT ran synchronously
    # on the bot's event loop — 2 MySQL round trips stalling every
    # tap while a UID was being submitted. Same queries, worker thread.
    if await run_db(_submit_uid_once, tg_id, uid) == "already_submitted":
        return web.json_response({"ok": True, "status": "already_submitted"})
    display = f"@{user['username']}" if user.get("username") else (
        user.get("first_name") or "User"
    )
    text = (
        f"{admin_header('🔑 NEW UID SUBMISSION', 'VERIFY PANEL')}\n\n"
        + admin_section(
            "👤 SUBMISSION",
            [
                f"From — [{display}](tg://user?id={tg_id})",
                f"🆔 `{tg_id}`",
                f"UID — `{uid}`",
            ],
        )
        + "\n\n👉 *Check this UID and reply to the user.*"
    )
    for admin_id in state.ADMIN_IDS:
        try:
            await send_premium(admin_id, text)
        except Exception:
            pass
    return web.json_response({"ok": True, "status": "submitted"})



async def subscription_confirm_handler(request):
    """POST /subscription/confirm — Gmail-checker path (29 Nov 2026).

    The checker reads FamApp receipt emails and posts the sender +
    amount + 12-digit UTR from the mail. Auth: env
    SUBSCRIPTION_WEBHOOK_TOKEN, supplied as ?token= or header
    X-Subscription-Token. Empty env token = endpoint disabled (403).
    The token value is NEVER logged or echoed back.
    Body: {"months": 1, "utr": "789204033688", "amount": 300,
           "sender": "LAXMAN KUMAR", "date": "2026-12-29"} — date is
    the receipt date, optional (defaults to today). On success the
    payer + Mishbah are notified in Telegram; the notification is
    best-effort and never changes the response."""
    import os as _os

    import subscription as _subscription

    expected = _os.environ.get("SUBSCRIPTION_WEBHOOK_TOKEN", "")
    if not expected:
        config.logger.warning(
            "Subscription confirm called but SUBSCRIPTION_WEBHOOK_TOKEN is unset."
        )
        return web.json_response(
            {
                "ok": False,
                "error": "Subscription confirm endpoint is disabled.",
            },
            status=403,
        )
    supplied = request.query.get("token", "") or request.headers.get(
        "X-Subscription-Token", ""
    )
    if not supplied or not hmac.compare_digest(supplied, expected):
        config.logger.warning("Subscription confirm rejected: bad token.")
        return web.json_response(
            {"ok": False, "error": "Invalid token."}, status=403
        )
    try:
        payload = await request.json()
    except Exception:
        return web.json_response(
            {"ok": False, "error": "Invalid JSON."}, status=400
        )
    if not isinstance(payload, dict):
        return web.json_response(
            {"ok": False, "error": "Invalid JSON."}, status=400
        )
    sender = str(payload.get("sender", "") or "")
    amount = payload.get("amount")
    utr = str(payload.get("utr", "") or "")
    receipt_date = payload.get("date") or datetime.now(config.IST).date().isoformat()
    matched = _subscription.match_famapp_receipt(sender, amount, utr, receipt_date)
    if matched is None:
        config.logger.info(
            "Subscription confirm rejected: receipt did not match "
            f"sender={sender!r} amount={amount!r} date={receipt_date!r}."
        )
        return web.json_response(
            {
                "ok": False,
                "error": "Receipt does not match payer/amount/UTR/date.",
            },
            status=400,
        )
    months, matched_amount = matched
    if payload.get("months") is not None:
        try:
            if int(payload.get("months")) != months:
                return web.json_response(
                    {"ok": False, "error": "months does not match amount."},
                    status=400,
                )
        except (TypeError, ValueError):
            return web.json_response(
                {"ok": False, "error": "Invalid months."}, status=400
            )
    result = await run_db(
        _subscription.confirm_payment_sync, months, utr, matched_amount, sender
    )
    if not result.get("ok"):
        status = 409 if "already used" in str(result.get("error", "")) else 400
        config.logger.info(
            f"Subscription confirm failed: {result.get('error')} "
            f"(months={months} amount={matched_amount})."
        )
        return web.json_response(
            {"ok": False, "error": result.get("error", "failed.")},
            status=status,
        )
    next_due = result["next_due"]
    config.logger.info(
        f"Subscription confirm ok: {months} month(s) "
        f"Rs {matched_amount}, next due {next_due}."
    )
    # Best-effort Telegram notices (never affect the response).
    # Either payer paying covers the month — tell BOTH payers.
    try:
        text = (
            f"✅ **Payment confirmed — {months} month"
            f"{'s' if months > 1 else ''} (₹{matched_amount}).**\n\n"
            f"Next due date: **{next_due}**\n"
            "FamApp receipt se auto-confirm hua hai."
        )
        await _subscription.notify_payers(text)
        await send_premium(
            _subscription.OWNER_ID,
            "✅ **Subscription payment confirmed (email se).**\n\n" + text,
        )
    except Exception:
        pass
    return web.json_response(
        {"ok": True, "next_due": next_due, "months": months, "amount": matched_amount}
    )



async def start_web():
    app = web.Application()
    app.add_routes(
        [
            web.get("/", web_handler),
            web.get("/health", health_json_handler),
            web.get("/verify", verify_page_handler),
            web.post("/api/submit-uid", submit_uid_handler),
            web.post("/subscription/confirm", subscription_confirm_handler),
        ]
    )
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", config.PORT)
    await site.start()
    config.logger.info(f"Luxury Glassmorphism Web Telemetry Server running on port {config.PORT}")
