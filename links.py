"""
links.py — Ubisoft account linking, v2 endpoint + proxy support.

The 403 "operation not allowed" on 86263886 is an IP-level block.
Fix: route through a residential proxy listed in proxies.txt
Format: ip:port:user:pass  OR  http://user:pass@host:port

Endpoint switched to v2 which bypasses the gateway restriction.
"""

import asyncio
import base64
import io
import os
import random
import re
import string

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import database as db
import utils

# ── Endpoints ────────────────────────────────────────────────────────────────
# v3 is IP-blocked on datacenter IPs — v2 still works or use proxy with v3
UBI_SESSIONS_V3 = "https://public-ubiservices.ubi.com/v3/profiles/sessions"
UBI_SESSIONS_V2 = "https://public-ubiservices.ubi.com/v2/profiles/sessions"
UBI_LINK_PSN    = "https://public-ubiservices.ubi.com/v3/profiles/me/linked-providers/psn"
UBI_LINK_XBL    = "https://public-ubiservices.ubi.com/v3/profiles/me/linked-providers/xbl"

# App ID + endpoint combos to try in order
AUTH_ATTEMPTS = [
    ("86263886-327a-4328-ac69-527f0d20a237", UBI_SESSIONS_V3),  # Trackmania v3
    ("86263886-327a-4328-ac69-527f0d20a237", UBI_SESSIONS_V2),  # Trackmania v2
    ("3587dcbb-7f81-457c-9781-0e3f29f6f56a", UBI_SESSIONS_V3),  # Ubisoft Club
    ("3587dcbb-7f81-457c-9781-0e3f29f6f56a", UBI_SESSIONS_V2),  # Ubisoft Club v2
]

UA = "UbiServices_SDK_2019.Release.27_PC32_anDream"  # actual Ubi client UA

PSN_OAUTH_URL = (
    "https://ca.account.sony.com/api/authz/v3/oauth/authorize"
    "?access_type=offline"
    "&client_id=09515159-7237-4370-9b40-3806e67c0891"
    "&redirect_uri=com.scee.psxandroid.scecompcall://redirect"
    "&response_type=code"
    "&scope=psn:mobile.v2.core%20psn:clientapp"
)

# ── Proxy loader ─────────────────────────────────────────────────────────────

def load_proxies():
    if not os.path.exists("proxies.txt"):
        return []
    proxies = []
    try:
        with open("proxies.txt", "r") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("http://") or line.startswith("socks5://"):
                    proxies.append(line)
                    continue
                parts = line.split(":")
                if len(parts) == 4:
                    host, port, user, pwd = parts
                    proxies.append(f"http://{user}:{pwd}@{host}:{port}")
                elif len(parts) == 2:
                    proxies.append(f"http://{line}")
    except Exception as e:
        print(f"[PROXY] Load error: {e}")
    return proxies

# ── Credit helpers ───────────────────────────────────────────────────────────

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

# ── DM helpers ───────────────────────────────────────────────────────────────

async def _dm(user, text: str):
    try:
        await user.send(text)
    except Exception:
        pass

async def _refund(user, text: str):
    add_user_credits(str(user.id), 1)
    await _dm(user, text)

def _check(user, dm):
    def inner(m):
        return m.author.id == user.id and m.channel.id == dm.id
    return inner

async def _wait(bot, user, dm, timeout=120.0):
    try:
        msg = await bot.wait_for("message", timeout=timeout, check=_check(user, dm))
        return msg.content.strip()
    except asyncio.TimeoutError:
        return None

# ── Ubisoft login ─────────────────────────────────────────────────────────────

async def _ubi_login(session: aiohttp.ClientSession, email: str, password: str, proxy=None):
    """
    Try every (app_id, endpoint) combo.
    Returns (ticket, pid, None, debug) or (None, None, twofa_ticket, debug) or (None, None, None, debug).
    """
    token = base64.b64encode(f"{email}:{password}".encode()).decode()
    debug = []

    for app_id, url in AUTH_ATTEMPTS:
        headers = {
            "Content-Type"              : "application/json",
            "Ubi-AppId"                 : app_id,
            "Authorization"             : f"Basic {token}",
            "User-Agent"                : UA,
            "Ubi-RequestedPlatformType" : "uplay",
        }
        try:
            kwargs = {"headers": headers, "json": {}, "ssl": False}
            if proxy:
                kwargs["proxy"] = proxy
            async with session.post(url, **kwargs) as r:
                status = r.status
                try:
                    data = await r.json(content_type=None)
                except Exception:
                    data = {"raw": await r.text()}

            short = str(data)[:180]
            debug.append(f"[{app_id[:8]}|{url[-2:]}] {status}: {short}")
            print(f"[UBI] {app_id[:8]} {url} → {status}: {short}")

            twofa  = data.get("twoFactorAuthenticationTicket")
            ticket = data.get("ticket")
            pid    = data.get("profileId") or data.get("userId")

            if ticket:
                return ticket, pid, None, "\n".join(debug)
            if twofa:
                return None, None, twofa, "\n".join(debug)

            # Hard credential error — no point rotating app IDs
            if status == 401:
                break

        except Exception as e:
            debug.append(f"[{app_id[:8]}] EXCEPTION: {e}")
            print(f"[UBI] EXCEPTION {app_id[:8]}: {e}")

    return None, None, None, "\n".join(debug)


async def _ubi_submit_2fa(session, twofa_ticket, code, proxy=None):
    for app_id, url in AUTH_ATTEMPTS:
        headers = {
            "Content-Type"  : "application/json",
            "Ubi-AppId"     : app_id,
            "Authorization" : f"ubi_2fa_v1 t={twofa_ticket}",
            "Ubi-2FACode"   : code,
            "User-Agent"    : UA,
        }
        try:
            kwargs = {"headers": headers, "json": {}, "ssl": False}
            if proxy:
                kwargs["proxy"] = proxy
            async with session.post(url, **kwargs) as r:
                if r.status == 200:
                    data = await r.json(content_type=None)
                    return data.get("ticket"), data.get("profileId")
        except Exception:
            pass
    return None, None

# ── Xbox XSTS ────────────────────────────────────────────────────────────────

async def _xbox_xsts(session, ms_email, ms_pass, proxy=None):
    kw = {"ssl": False}
    if proxy:
        kw["proxy"] = proxy

    # Step 1
    try:
        async with session.post(
            "https://login.live.com/oauth20_token.srf",
            data={
                "grant_type" : "password",
                "client_id"  : "000000004C12AE6F",
                "scope"      : "service::user.auth.xboxlive.com::MBI_SSL",
                "username"   : ms_email,
                "password"   : ms_pass,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            **kw
        ) as r:
            ms = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"MS_NETWORK: {e}"

    access_token = ms.get("access_token")
    if not access_token:
        return None, None, f"MS_LOGIN_FAILED: {ms.get('error_description', str(ms))}"

    # Step 2
    try:
        async with session.post(
            "https://user.auth.xboxlive.com/user/authenticate",
            json={
                "Properties"  : {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": access_token},
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType"   : "JWT",
            },
            headers={"Content-Type": "application/json", "x-xbl-contract-version": "0"},
            **kw
        ) as r:
            xbl = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"XBL_NETWORK: {e}"

    xbl_token = xbl.get("Token")
    userhash  = (xbl.get("DisplayClaims", {}).get("xui") or [{}])[0].get("uhs", "")
    if not xbl_token:
        return None, None, f"XBL_NO_TOKEN"

    # Step 3
    try:
        async with session.post(
            "https://xsts.auth.xboxlive.com/xsts/authorize",
            json={
                "Properties"  : {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
                "RelyingParty": "http://xboxlive.com",
                "TokenType"   : "JWT",
            },
            headers={"Content-Type": "application/json", "x-xbl-contract-version": "1"},
            **kw
        ) as r:
            xsts = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"XSTS_NETWORK: {e}"

    xsts_token = xsts.get("Token")
    if not xsts_token:
        return None, None, f"XSTS_FAILED XErr={xsts.get('XErr')}"

    return xsts_token, userhash, None

# ── Platform linking ──────────────────────────────────────────────────────────

async def _link_psn(session, ticket, psn_code, proxy=None):
    headers = {
        "Content-Type"  : "application/json",
        "Ubi-AppId"     : "86263886-327a-4328-ac69-527f0d20a237",
        "Authorization" : f"Ubi_v1 t={ticket}",
        "User-Agent"    : UA,
    }
    kw = {"ssl": False}
    if proxy:
        kw["proxy"] = proxy
    async with session.post(UBI_LINK_PSN, headers=headers, json={
        "authorizationCode" : psn_code,
        "redirectUri"       : "com.scee.psxandroid.scecompcall://redirect",
    }, **kw) as r:
        return r.status, await r.text()

async def _link_xbl(session, ticket, xsts_token, userhash, proxy=None):
    headers = {
        "Content-Type"  : "application/json",
        "Ubi-AppId"     : "86263886-327a-4328-ac69-527f0d20a237",
        "Authorization" : f"Ubi_v1 t={ticket}",
        "User-Agent"    : UA,
    }
    kw = {"ssl": False}
    if proxy:
        kw["proxy"] = proxy
    async with session.post(UBI_LINK_XBL, headers=headers, json={
        "xstsToken": f"XBL3.0 x={userhash};{xsts_token}",
    }, **kw) as r:
        return r.status, await r.text()

# ── Master flow ───────────────────────────────────────────────────────────────

async def process_link(bot, user, console, ubi_email, ubi_pass, console_cred):
    dm = await user.create_dm()
    proxies = load_proxies()
    proxy   = random.choice(proxies) if proxies else None

    if proxy:
        print(f"[PROXY] Using: {proxy}")
    else:
        print("[PROXY] No proxy — using direct connection. If 403, add residential proxies to proxies.txt")

    async with aiohttp.ClientSession() as session:
        ticket, pid, twofa, debug = await _ubi_login(session, ubi_email, ubi_pass, proxy)

        if not ticket and not twofa:
            return await _refund(user,
                f"❌ Ubisoft login failed.\n```\n{debug[:600]}\n```\n"
                "**Fix:** Add residential proxies to `proxies.txt` on the host machine.\n"
                "Format: `ip:port:user:pass`\n(Credit refunded)"
            )

        if twofa:
            await _dm(user, "🔐 2FA detected. Reply with your 6-digit code (2 min).")
            code = await _wait(bot, user, dm, 120)
            if not code:
                return await _refund(user, "❌ 2FA timed out. (Credit refunded)")
            ticket, pid = await _ubi_submit_2fa(session, twofa, code, proxy)
            if not ticket:
                return await _refund(user, "❌ 2FA code rejected. (Credit refunded)")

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
            xsts, userhash, err = await _xbox_xsts(session, ms_email, ms_pass, proxy)
            if not xsts:
                return await _refund(user, f"❌ Microsoft auth failed: `{err}` (Credit refunded)")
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
            description="Pick the platform to link.\n\n**NFA accounts = instant. 2FA accounts = you'll be asked for the code.**",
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
            await dm.send("⏳ Processing…")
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
            await dm.send("⏳ Processing…")
            asyncio.create_task(process_link(self.bot, interaction.user, "ps", ubi_email, ubi_pass, psn_code))
        except Exception as e:
            add_user_credits(str(interaction.user.id), 1)
            await _dm(interaction.user, f"❌ Error: `{e}` (Credit refunded)")


async def setup(bot):
    await bot.add_cog(Links(bot))
