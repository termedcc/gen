"""
links.py — Ubisoft account linking via live API + CapSolver DataDome bypass.
"""

import asyncio
import base64
import io
import random
import re
import string

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import database as db
import utils

UBI_APP_ID        = "1068ef52-dfd2-4e62-8ac9-37a47e6c0b78"
UBI_ORIGIN_APP_ID = "412802ed-8163-4642-a931-8299f209fecb"
UBI_SESSION_ID    = "c436e7c9-8cda-4716-abbf-91f013716fb6"
SCRAPER_API_KEY   = "b7fd7d75aee2ce6a5c65020d1b80a4a2"
UBI_SESSIONS      = "https://public-ubiservices.ubi.com/v3/profiles/sessions"
UBI_LINK_PSN      = "https://public-ubiservices.ubi.com/v3/profiles/me/linked-providers/psn"
UBI_LINK_XBL      = "https://public-ubiservices.ubi.com/v3/profiles/me/linked-providers/xbl"
UA                = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"

PSN_OAUTH_URL = (
    "https://ca.account.sony.com/api/authz/v3/oauth/authorize"
    "?access_type=offline"
    "&client_id=09515159-7237-4370-9b40-3806e67c0891"
    "&redirect_uri=com.scee.psxandroid.scecompcall://redirect"
    "&response_type=code"
    "&scope=psn:mobile.v2.core%20psn:clientapp"
)

_RAW_PROXIES = [
    # iProyal residential
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-6XfQDXHm_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-C5Sulmk1_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-Uj4u9J50_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-67wtZQuF_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-7jhgpWOR_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-Q6TLjFKu_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-T7pzfC4N_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-eVR0cyo1_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-zSBxWyNp_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-KcyoSiDg_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-Ab8LWgT3_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-EWS6UkGj_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-6DmRaRJk_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-MhxJK9un_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-G40UlrqC_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-QVHllwno_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-XtinQRic_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-05Pw9Xoo_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-Z5ryytyU_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-shbDxPmO_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-xDNaiLwr_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-vgNc7Adi_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-9pnYWhX0_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-OqKMMzMh_lifetime-30m",
    "geo.iproyal.com:11205:frMh5PhW17JjkLUp:nEmTZMdjuUnQfrPC_country-de_city-drengenburg_session-H6qn0FYj_lifetime-30m",
    # New datacenter proxies
    "45.38.107.97:6014:nkqzjcbl:qxlj1mwjf8m2",
    "64.137.96.74:6641:nkqzjcbl:qxlj1mwjf8m2",
    "198.23.243.226:6361:nkqzjcbl:qxlj1mwjf8m2",
    "38.154.185.97:6370:nkqzjcbl:qxlj1mwjf8m2",
    "191.96.254.138:6185:nkqzjcbl:qxlj1mwjf8m2",
    "198.46.161.42:5092:nkqzjcbl:qxlj1mwjf8m2",
    "64.137.10.153:5803:nkqzjcbl:qxlj1mwjf8m2",
    "104.164.49.38:7693:nkqzjcbl:qxlj1mwjf8m2",
    "23.26.71.145:5628:nkqzjcbl:qxlj1mwjf8m2",
    "104.239.107.47:5699:nkqzjcbl:qxlj1mwjf8m2",
]

PROXIES = []
for _p in _RAW_PROXIES:
    _parts = _p.split(":")
    if len(_parts) == 4:
        _h, _port, _u, _pw = _parts
        PROXIES.append(f"http://{_u}:{_pw}@{_h}:{_port}")

def _rproxy() -> str:
    return random.choice(PROXIES)

def _rproxy_bare(proxy_url: str) -> str:
    p = proxy_url.replace("http://", "")
    if "@" in p:
        userpass, hostport = p.split("@", 1)
        return f"{hostport}:{userpass}"
    return p

def _headers(auth: str, dd_cookie: str = "") -> dict:
    h = {
        "Content-Type"              : "application/json",
        "Ubi-AppId"                 : UBI_APP_ID,
        "Ubi-Origin-AppId"          : UBI_ORIGIN_APP_ID,
        "Ubi-SessionId"             : UBI_SESSION_ID,
        "Authorization"             : auth,
        "User-Agent"                : UA,
        "Ubi-RequestedPlatformType" : "uplay",
        "Accept"                    : "application/json",
        "Origin"                    : "https://connect.ubisoft.com",
        "Sec-Fetch-Site"            : "cross-site",
        "Sec-Fetch-Mode"            : "cors",
    }
    if dd_cookie:
        h["Cookie"] = f"datadome={dd_cookie}"
    return h

# ── CapSolver ─────────────────────────────────────────────────────────────────

async def _solve_datadome(session: aiohttp.ClientSession, proxy_url: str, captcha_url: str = "") -> str | None:
    """
    Solve DataDome via ScraperAPI.
    ScraperAPI handles the CAPTCHA and returns the solved datadome cookie.
    """
    target_url = captcha_url or "https://public-ubiservices.ubi.com/v3/profiles/sessions"
    scraper_url = (
        f"http://api.scraperapi.com"
        f"?api_key=b7fd7d75aee2ce6a5c65020d1b80a4a2"
        f"&url={target_url}"
        f"&render=true"
        f"&keep_headers=true"
    )
    try:
        async with session.get(
            scraper_url,
            ssl=False,
            timeout=aiohttp.ClientTimeout(total=60),
        ) as r:
            # ScraperAPI returns solved cookies in response headers
            set_cookie = r.headers.get("set-cookie", "")
            cookies    = dict(r.cookies)

            # Try to extract datadome from cookies
            dd = cookies.get("datadome") or cookies.get("DataDome")
            if dd:
                return str(dd)

            # Try set-cookie header
            if "datadome=" in set_cookie:
                for part in set_cookie.split(";"):
                    part = part.strip()
                    if part.startswith("datadome="):
                        return part.split("=", 1)[1]
    except Exception:
        pass
    return None

# ── Ubisoft login ─────────────────────────────────────────────────────────────

async def _ubi_login(session: aiohttp.ClientSession, email: str, password: str, proxy: str):
    token = base64.b64encode(f"{email}:{password}".encode()).decode()

    async def _post(dd_cookie=""):
        async with session.post(
            UBI_SESSIONS,
            headers=_headers(f"Basic {token}", dd_cookie),
            json={}, ssl=False, proxy=proxy,
            timeout=aiohttp.ClientTimeout(total=20),
        ) as r:
            return r.status, await r.json(content_type=None)

    try:
        status, data = await _post()
    except Exception as e:
        return None, None, ("ERR", str(e))

    # DataDome CAPTCHA
    captcha_url = data.get("url", "")
    if status == 403 and "captcha-delivery.com" in captcha_url:
        dd = await _solve_datadome(session, proxy, captcha_url)
        if not dd:
            return None, None, ("ERR", "captcha_unsolved")
        try:
            status, data = await _post(dd)
        except Exception as e:
            return None, None, ("ERR", str(e))

    twofa  = data.get("twoFactorAuthenticationTicket")
    ticket = data.get("ticket")
    pid    = data.get("profileId") or data.get("userId")

    if ticket:
        return ticket, pid, None
    if twofa:
        return None, None, ("2FA", twofa)
    return None, None, ("FAIL", f"HTTP {status}: {data.get('message','unknown')}")

async def _ubi_2fa(session, twofa_ticket, code, proxy):
    h = _headers(f"ubi_2fa_v1 t={twofa_ticket}")
    h["Ubi-2FACode"] = code
    try:
        async with session.post(
            UBI_SESSIONS, headers=h, json={},
            ssl=False, proxy=proxy, timeout=aiohttp.ClientTimeout(total=20),
        ) as r:
            data = await r.json(content_type=None)
        t = data.get("ticket")
        p = data.get("profileId") or data.get("userId")
        return (t, p) if t else (None, None)
    except Exception:
        return None, None

# ── Xbox XSTS ────────────────────────────────────────────────────────────────

async def _xbox_xsts(session, ms_email, ms_pass, proxy):
    kw = {"ssl": False, "proxy": proxy}
    try:
        async with session.post(
            "https://login.live.com/oauth20_token.srf",
            data={"grant_type": "password", "client_id": "000000004C12AE6F",
                  "scope": "service::user.auth.xboxlive.com::MBI_SSL",
                  "username": ms_email, "password": ms_pass},
            headers={"Content-Type": "application/x-www-form-urlencoded"}, **kw
        ) as r:
            ms = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"MS_NETWORK: {e}"

    access_token = ms.get("access_token")
    if not access_token:
        return None, None, f"MS_FAILED: {ms.get('error_description', str(ms))}"

    try:
        async with session.post(
            "https://user.auth.xboxlive.com/user/authenticate",
            json={"Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": access_token},
                  "RelyingParty": "http://auth.xboxlive.com", "TokenType": "JWT"},
            headers={"Content-Type": "application/json", "x-xbl-contract-version": "0"}, **kw
        ) as r:
            xbl = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"XBL_NETWORK: {e}"

    xbl_token = xbl.get("Token")
    userhash  = (xbl.get("DisplayClaims", {}).get("xui") or [{}])[0].get("uhs", "")
    if not xbl_token:
        return None, None, "XBL_NO_TOKEN"

    try:
        async with session.post(
            "https://xsts.auth.xboxlive.com/xsts/authorize",
            json={"Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
                  "RelyingParty": "http://xboxlive.com", "TokenType": "JWT"},
            headers={"Content-Type": "application/json", "x-xbl-contract-version": "1"}, **kw
        ) as r:
            xsts = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"XSTS_NETWORK: {e}"

    xsts_token = xsts.get("Token")
    if not xsts_token:
        return None, None, f"XSTS_FAILED XErr={xsts.get('XErr')}"
    return xsts_token, userhash, None

# ── Platform linking ──────────────────────────────────────────────────────────

async def _link_psn(session, ticket, psn_code, proxy):
    async with session.post(UBI_LINK_PSN,
        headers=_headers(f"Ubi_v1 t={ticket}"),
        json={"authorizationCode": psn_code,
              "redirectUri": "com.scee.psxandroid.scecompcall://redirect"},
        ssl=False, proxy=proxy) as r:
        return r.status, await r.text()

async def _link_xbl(session, ticket, xsts_token, userhash, proxy):
    async with session.post(UBI_LINK_XBL,
        headers=_headers(f"Ubi_v1 t={ticket}"),
        json={"xstsToken": f"XBL3.0 x={userhash};{xsts_token}"},
        ssl=False, proxy=proxy) as r:
        return r.status, await r.text()

# ── DM helpers ───────────────────────────────────────────────────────────────

def get_user_credits(user_id: str) -> int:
    return db.get_config("user_credits", {}).get(str(user_id), 0)

def add_user_credits(user_id: str, amount: int):
    c = db.get_config("user_credits", {})
    c[str(user_id)] = c.get(str(user_id), 0) + amount
    db.set_config("user_credits", c)

def remove_user_credits(user_id: str, amount: int) -> bool:
    c = db.get_config("user_credits", {})
    cur = c.get(str(user_id), 0)
    if cur >= amount:
        c[str(user_id)] = cur - amount
        db.set_config("user_credits", c)
        return True
    return False

async def _dm(user, text):
    try: await user.send(text)
    except Exception: pass

async def _refund(user, text):
    add_user_credits(str(user.id), 1)
    await _dm(user, text)

def _check(user, dm):
    def inner(m): return m.author.id == user.id and m.channel.id == dm.id
    return inner

async def _wait(bot, user, dm, timeout=120.0):
    try:
        msg = await bot.wait_for("message", timeout=timeout, check=_check(user, dm))
        return msg.content.strip()
    except asyncio.TimeoutError:
        return None

# ── Master flow ───────────────────────────────────────────────────────────────

async def process_link(bot, user, console, ubi_email, ubi_pass, console_cred):
    dm    = await user.create_dm()
    proxy = _rproxy()

    async with aiohttp.ClientSession() as session:
        ticket, pid, err = await _ubi_login(session, ubi_email, ubi_pass, proxy)

        if not ticket:
            if err and err[0] == "2FA":
                twofa_ticket = err[1]
                await _dm(user, "🔐 2FA detected. Reply with your 6-digit code (2 min).")
                code = await _wait(bot, user, dm, 120)
                if not code:
                    return await _refund(user, "❌ 2FA timed out. (Credit refunded)")
                ticket, pid = await _ubi_2fa(session, twofa_ticket, code, proxy)
                if not ticket:
                    return await _refund(user, "❌ 2FA code rejected. (Credit refunded)")
            else:
                return await _refund(user, f"❌ Ubisoft login failed: `{err[1] if err else 'unknown'}`\n(Credit refunded)")

        await _dm(user, f"✅ Ubisoft login OK (`{pid}`). Linking…")

        if console == "ps":
            status, body = await _link_psn(session, ticket, console_cred, proxy)
            if status in (200, 201):
                await _dm(user, "✅ **PlayStation linked successfully!**")
            else:
                await _refund(user, f"❌ PSN link failed HTTP {status}:\n```{body[:300]}```\n(Credit refunded)")

        elif console == "xbox":
            ms_email, ms_pass = console_cred.split(":", 1)
            await _dm(user, "⏳ Microsoft auth…")
            xsts, userhash, xerr = await _xbox_xsts(session, ms_email, ms_pass, proxy)
            if not xsts:
                return await _refund(user, f"❌ Microsoft auth failed: `{xerr}` (Credit refunded)")
            status, body = await _link_xbl(session, ticket, xsts, userhash, proxy)
            if status in (200, 201):
                await _dm(user, "✅ **Xbox linked successfully!**")
            else:
                await _refund(user, f"❌ Xbox link failed HTTP {status}:\n```{body[:300]}```\n(Credit refunded)")

# ── Cog ───────────────────────────────────────────────────────────────────────

class Links(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="createkey", description="[Owner] Create a linking key.")
    @app_commands.describe(uses="Link credits this key gives")
    async def createkey(self, interaction: discord.Interaction, uses: int):
        if not await utils.owner_only(interaction): return
        key = "LINK-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=10))
        keys = db.get_config("link_keys", {})
        keys[key] = uses
        db.set_config("link_keys", keys)
        await interaction.response.send_message(
            embed=discord.Embed(title="🔑 Key Created", description=f"`{key}` — **{uses}** credit(s)", color=0x57F287),
            ephemeral=True)

    @app_commands.command(name="bulkcreatekeys", description="[Owner] Generate multiple keys.")
    @app_commands.describe(amount="Number of keys (1–100)", uses="Credits per key")
    async def bulkcreatekeys(self, interaction: discord.Interaction, amount: int, uses: int):
        if not await utils.owner_only(interaction): return
        if not (1 <= amount <= 100):
            return await interaction.response.send_message("❌ Amount must be 1–100.", ephemeral=True)
        if uses <= 0:
            return await interaction.response.send_message("❌ Uses must be > 0.", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        keys = db.get_config("link_keys", {})
        generated = []
        for _ in range(amount):
            key = "LINK-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=10))
            keys[key] = uses
            generated.append(key)
        db.set_config("link_keys", keys)
        file = discord.File(io.BytesIO("\n".join(generated).encode()), filename=f"{amount}_keys.txt")
        await interaction.followup.send(
            embed=discord.Embed(title="🔑 Bulk Keys Generated",
                                description=f"**{amount}** keys · **{uses}** credit(s) each.", color=0x57F287),
            file=file, ephemeral=True)

    @app_commands.command(name="redeemkey", description="Redeem a link key for credits.")
    @app_commands.describe(key="The key to redeem")
    async def redeemkey(self, interaction: discord.Interaction, key: str):
        await interaction.response.defer(ephemeral=True)
        keys = db.get_config("link_keys", {})
        key  = key.upper().strip()
        if key not in keys:
            return await interaction.followup.send("❌ Invalid or already-used key.", ephemeral=True)
        amount = keys.pop(key)
        db.set_config("link_keys", keys)
        add_user_credits(str(interaction.user.id), amount)
        await interaction.followup.send(
            embed=discord.Embed(title="✅ Redeemed", description=f"Added **{amount}** link credit(s).", color=0x57F287),
            ephemeral=True)

    @app_commands.command(name="balance", description="Check your link credit balance.")
    async def balance(self, interaction: discord.Interaction):
        c = get_user_credits(str(interaction.user.id))
        await interaction.response.send_message(
            embed=discord.Embed(title="🎟️ Balance", description=f"**{c}** link credit(s).", color=0x5865F2),
            ephemeral=True)

    @app_commands.command(name="linknow", description="Link a console to Ubisoft.")
    async def linknow(self, interaction: discord.Interaction):
        if get_user_credits(str(interaction.user.id)) <= 0:
            return await interaction.response.send_message("❌ No link credits. Use `/redeemkey` first.", ephemeral=True)
        embed = discord.Embed(
            title="🔗 Choose Console",
            description="Pick the platform to link.\n\n**NFA accounts link instantly — pure API, no browser.**",
            color=0x5865F2)
        await interaction.response.send_message(embed=embed, view=ConsoleSelectView(self.bot), ephemeral=True)


class ConsoleSelectView(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=120)
        self.bot = bot

    @discord.ui.button(label="Xbox", style=discord.ButtonStyle.success, emoji="🎮")
    async def xbox_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not remove_user_credits(str(interaction.user.id), 1):
            return await interaction.response.send_message("❌ No credits.", ephemeral=True)
        await interaction.response.send_message("⏳ Check your DMs.", ephemeral=True)
        try:
            dm = await interaction.user.create_dm()
            await dm.send("**Step 1/2 — Ubisoft**\nSend: `email:password`")
            raw_ubi = await _wait(self.bot, interaction.user, dm, 60)
            if not raw_ubi or ":" not in raw_ubi:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ Invalid or timed out. (Credit refunded)")
            ubi_email, ubi_pass = raw_ubi.split(":", 1)
            await dm.send("**Step 2/2 — Microsoft**\nSend: `email:password`")
            raw_ms = await _wait(self.bot, interaction.user, dm, 60)
            if not raw_ms or ":" not in raw_ms:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ Invalid or timed out. (Credit refunded)")
            await dm.send("⏳ Processing via API…")
            asyncio.create_task(process_link(self.bot, interaction.user, "xbox", ubi_email, ubi_pass, raw_ms))
        except Exception as e:
            add_user_credits(str(interaction.user.id), 1)
            await _dm(interaction.user, f"❌ Error: `{e}` (Credit refunded)")

    @discord.ui.button(label="PlayStation", style=discord.ButtonStyle.primary, emoji="🎮")
    async def ps_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not remove_user_credits(str(interaction.user.id), 1):
            return await interaction.response.send_message("❌ No credits.", ephemeral=True)
        await interaction.response.send_message("⏳ Check your DMs.", ephemeral=True)
        try:
            dm = await interaction.user.create_dm()
            await dm.send(
                f"**Step 1/2 — PSN code**\nOpen Safari/Chrome logged into PSN → go to:\n`{PSN_OAUTH_URL}`\n\nPaste the full redirect URL here.")
            url_raw = await _wait(self.bot, interaction.user, dm, 180)
            if not url_raw:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ Timed out. (Credit refunded)")
            match = re.search(r"code=([^&\s]+)", url_raw)
            if not match:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ No code in URL. (Credit refunded)")
            psn_code = match.group(1)
            await dm.send("**Step 2/2 — Ubisoft**\nSend: `email:password`")
            raw_ubi = await _wait(self.bot, interaction.user, dm, 60)
            if not raw_ubi or ":" not in raw_ubi:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ Invalid or timed out. (Credit refunded)")
            ubi_email, ubi_pass = raw_ubi.split(":", 1)
            await dm.send("⏳ Processing via API…")
            asyncio.create_task(process_link(self.bot, interaction.user, "ps", ubi_email, ubi_pass, psn_code))
        except Exception as e:
            add_user_credits(str(interaction.user.id), 1)
            await _dm(interaction.user, f"❌ Error: `{e}` (Credit refunded)")


async def setup(bot):
    await bot.add_cog(Links(bot))
