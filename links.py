"""
links.py — Account linking via Ubisoft API (pure HTTP, no browser).
"""

import asyncio
import base64
import io
import json
import random
import re
import string

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import database as db
import utils

# ── Ubisoft app IDs to try in order ─────────────────────────────────────────
# Multiple known working app IDs — tries each until one succeeds
UBI_APP_IDS = [
    "39baebad-39e5-4552-8c25-2c9b919064e2",  # R6S PC (most reliable)
    "86263886-327a-4328-ac69-527f0d20a237",  # Trackmania / generic
    "314d4fef-e568-454a-ae06-43e3bece12a6",  # Ubisoft Connect frontend
    "f68a4067-cf3c-4b59-9f18-77ca64651b6e",  # Ubisoft mobile
]

UBI_SESSIONS = "https://public-ubiservices.ubi.com/v3/profiles/sessions"
UBI_LINK_PSN = "https://public-ubiservices.ubi.com/v3/profiles/me/linked-providers/psn"
UBI_LINK_XBL = "https://public-ubiservices.ubi.com/v3/profiles/me/linked-providers/xbl"

# Mimic Chrome on Windows — Ubisoft blocks Python default agents
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

PSN_OAUTH_URL = (
    "https://ca.account.sony.com/api/authz/v3/oauth/authorize"
    "?access_type=offline"
    "&client_id=09515159-7237-4370-9b40-3806e67c0891"
    "&redirect_uri=com.scee.psxandroid.scecompcall://redirect"
    "&response_type=code"
    "&scope=psn:mobile.v2.core%20psn:clientapp"
)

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

# ── Ubisoft login — tries every app ID ──────────────────────────────────────

async def _ubi_login(session: aiohttp.ClientSession, email: str, password: str):
    """
    Try each app ID in UBI_APP_IDS until one returns a ticket or 2FA ticket.
    Returns:
      (ticket, pid, None, debug)        — NFA success
      (None,   None, twofa_tkn, debug)  — 2FA required
      (None,   None, None, debug)       — all failed
    debug is a string of raw Ubisoft responses for each attempt.
    """
    token = base64.b64encode(f"{email}:{password}".encode()).decode()
    debug_lines = []

    for app_id in UBI_APP_IDS:
        headers = {
            "Content-Type"  : "application/json",
            "Ubi-AppId"     : app_id,
            "Authorization" : f"Basic {token}",
            "User-Agent"    : UA,
            "Connection"    : "keep-alive",
        }
        try:
            async with session.post(
                UBI_SESSIONS,
                headers=headers,
                json={},
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                status = r.status
                try:
                    data = await r.json(content_type=None)
                except Exception:
                    data = {"raw": await r.text()}
        except Exception as e:
            debug_lines.append(f"[{app_id[:8]}] NETWORK_ERROR: {e}")
            continue

        debug_lines.append(f"[{app_id[:8]}] HTTP {status}: {json.dumps(data)[:200]}")

        twofa  = data.get("twoFactorAuthenticationTicket")
        ticket = data.get("ticket")
        pid    = data.get("profileId") or data.get("userId")

        if ticket:
            return ticket, pid, None, "\n".join(debug_lines)
        if twofa:
            return None, None, twofa, "\n".join(debug_lines)

        # 401 with errorCode — wrong password, no point trying other IDs
        if status == 401 and data.get("errorCode") in (1100, 1101, 1102):
            break

    return None, None, None, "\n".join(debug_lines)


async def _ubi_submit_2fa(session: aiohttp.ClientSession, twofa_ticket: str, code: str, app_id: str):
    headers = {
        "Content-Type"  : "application/json",
        "Ubi-AppId"     : app_id,
        "Authorization" : f"ubi_2fa_v1 t={twofa_ticket}",
        "Ubi-2FACode"   : code,
        "User-Agent"    : UA,
    }
    try:
        async with session.post(UBI_SESSIONS, headers=headers, json={}) as r:
            data = await r.json(content_type=None)
    except Exception:
        return None, None
    ticket = data.get("ticket")
    pid    = data.get("profileId") or data.get("userId")
    return (ticket, pid) if ticket else (None, None)


# ── Xbox XSTS ────────────────────────────────────────────────────────────────

async def _xbox_xsts(session, ms_email, ms_pass):
    # Step 1 — MS password grant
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
        ) as r:
            ms = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"MS_NETWORK: {e}"

    access_token = ms.get("access_token")
    if not access_token:
        return None, None, f"MS_LOGIN_FAILED: {ms.get('error_description', ms.get('error', str(ms)))}"

    # Step 2 — XBL
    try:
        async with session.post(
            "https://user.auth.xboxlive.com/user/authenticate",
            json={
                "Properties": {"AuthMethod": "RPS", "SiteName": "user.auth.xboxlive.com", "RpsTicket": access_token},
                "RelyingParty": "http://auth.xboxlive.com",
                "TokenType": "JWT",
            },
            headers={"Content-Type": "application/json", "x-xbl-contract-version": "0"},
        ) as r:
            xbl = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"XBL_NETWORK: {e}"

    xbl_token = xbl.get("Token")
    userhash  = (xbl.get("DisplayClaims", {}).get("xui") or [{}])[0].get("uhs", "")
    if not xbl_token:
        return None, None, f"XBL_NO_TOKEN: {xbl}"

    # Step 3 — XSTS
    try:
        async with session.post(
            "https://xsts.auth.xboxlive.com/xsts/authorize",
            json={
                "Properties": {"SandboxId": "RETAIL", "UserTokens": [xbl_token]},
                "RelyingParty": "http://xboxlive.com",
                "TokenType": "JWT",
            },
            headers={"Content-Type": "application/json", "x-xbl-contract-version": "1"},
        ) as r:
            xsts = await r.json(content_type=None)
    except Exception as e:
        return None, None, f"XSTS_NETWORK: {e}"

    xsts_token = xsts.get("Token")
    if not xsts_token:
        return None, None, f"XSTS_FAILED XErr={xsts.get('XErr','?')}: {xsts}"

    return xsts_token, userhash, None


# ── Platform link ─────────────────────────────────────────────────────────────

async def _link_psn(session, ticket, psn_code):
    headers = {
        "Content-Type"  : "application/json",
        "Ubi-AppId"     : UBI_APP_IDS[0],
        "Authorization" : f"Ubi_v1 t={ticket}",
        "User-Agent"    : UA,
    }
    async with session.post(UBI_LINK_PSN, headers=headers, json={
        "authorizationCode" : psn_code,
        "redirectUri"       : "com.scee.psxandroid.scecompcall://redirect",
    }) as r:
        return r.status, await r.text()

async def _link_xbl(session, ticket, xsts_token, userhash):
    headers = {
        "Content-Type"  : "application/json",
        "Ubi-AppId"     : UBI_APP_IDS[0],
        "Authorization" : f"Ubi_v1 t={ticket}",
        "User-Agent"    : UA,
    }
    async with session.post(UBI_LINK_XBL, headers=headers, json={
        "xstsToken": f"XBL3.0 x={userhash};{xsts_token}",
    }) as r:
        return r.status, await r.text()


# ── Master flow ───────────────────────────────────────────────────────────────

async def process_link(bot, user, console, ubi_email, ubi_pass, console_cred):
    dm = await user.create_dm()

    async with aiohttp.ClientSession() as session:

        # Ubisoft login
        ticket, pid, twofa, debug = await _ubi_login(session, ubi_email, ubi_pass)

        # Always send debug to owner console for diagnosis
        print(f"[UBI_LOGIN] user={user} debug=\n{debug}")

        if not ticket and not twofa:
            return await _refund(user,
                f"❌ Ubisoft login failed. Debug output:\n```\n{debug[:800]}\n```\n(Credit refunded)"
            )

        if twofa:
            await _dm(user, "🔐 2FA detected. Reply with your 6-digit Ubisoft code (2 min).")
            code = await _wait(bot, user, dm, 120)
            if not code:
                return await _refund(user, "❌ 2FA timed out. (Credit refunded)")
            ticket, pid = await _ubi_submit_2fa(session, twofa, code, UBI_APP_IDS[0])
            if not ticket:
                return await _refund(user, "❌ 2FA code rejected. (Credit refunded)")

        await _dm(user, f"✅ Ubisoft login OK (`{pid}`). Linking…")

        if console == "ps":
            status, body = await _link_psn(session, ticket, console_cred)
            if status in (200, 201):
                await _dm(user, "✅ **PlayStation linked to Ubisoft successfully!**")
            else:
                await _refund(user,
                    f"❌ PSN link failed HTTP {status}:\n```{body[:400]}```\n(Credit refunded)"
                )

        elif console == "xbox":
            ms_email, ms_pass = console_cred.split(":", 1)
            await _dm(user, "⏳ Microsoft auth…")
            xsts, userhash, err = await _xbox_xsts(session, ms_email, ms_pass)
            if not xsts:
                return await _refund(user, f"❌ Microsoft auth failed: `{err}` (Credit refunded)")
            status, body = await _link_xbl(session, ticket, xsts, userhash)
            if status in (200, 201):
                await _dm(user, "✅ **Xbox linked to Ubisoft successfully!**")
            else:
                await _refund(user,
                    f"❌ Xbox link failed HTTP {status}:\n```{body[:400]}```\n(Credit refunded)"
                )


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
            ephemeral=True
        )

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
            file=file, ephemeral=True
        )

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
            ephemeral=True
        )

    @app_commands.command(name="balance", description="Check your link credit balance.")
    async def balance(self, interaction: discord.Interaction):
        c = get_user_credits(str(interaction.user.id))
        await interaction.response.send_message(
            embed=discord.Embed(title="🎟️ Balance", description=f"**{c}** link credit(s).", color=0x5865F2),
            ephemeral=True
        )

    @app_commands.command(name="linknow", description="Link a console account to Ubisoft.")
    async def linknow(self, interaction: discord.Interaction):
        if get_user_credits(str(interaction.user.id)) <= 0:
            return await interaction.response.send_message("❌ No link credits. Use `/redeemkey` first.", ephemeral=True)
        embed = discord.Embed(
            title="🔗 Choose Console",
            description=(
                "Pick the platform to link.\n\n"
                "**NFA accounts link instantly — pure API, no browser.**\n"
                "2FA accounts will be asked for their code."
            ),
            color=0x5865F2,
        )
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
                "**Step 1/2 — Get PSN code**\n"
                "Open Safari/Chrome **while logged into PSN** and go to:\n"
                f"`{PSN_OAUTH_URL}`\n\n"
                "You'll hit a blank page. Copy the **full URL** and paste it here."
            )
            url_raw = await _wait(self.bot, interaction.user, dm, 180)
            if not url_raw:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ Timed out. (Credit refunded)")
            match = re.search(r"code=([^&\s]+)", url_raw)
            if not match:
                add_user_credits(str(interaction.user.id), 1)
                return await dm.send("❌ No code found in URL. (Credit refunded)")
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
