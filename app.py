from __future__ import annotations

import asyncio
import logging
import math
import os
import signal
import time
from datetime import datetime, timezone
from typing import Any

import discord
from aiohttp import ClientSession, ClientTimeout, web
from discord import app_commands
from discord.ext import commands

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logging.getLogger("discord").setLevel(logging.WARNING)
logging.getLogger("discord.client").setLevel(logging.ERROR)
logging.getLogger("discord.http").setLevel(logging.WARNING)
logging.getLogger("discord.ext.commands.bot").setLevel(logging.ERROR)
log = logging.getLogger("ravn-bot")


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
def env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        log.warning("Invalid integer for %s; using default %s", name, default)
        return default


def env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "y", "on", "evet"}


PLACEHOLDER_TOKENS = {
    "",
    "token",
    "changeme",
    "change-me",
    "replace-me",
    "replace_me",
    "your-bot-token",
    "your_bot_token",
    "your-discord-bot-token",
    "your_discord_bot_token",
    "buraya-token",
    "buraya_token",
}


def read_token() -> str:
    token = os.getenv("DISCORD_TOKEN", "").strip().strip('"').strip("'")
    lowered = token.lower()
    if (
        len(token) < 20
        or lowered in PLACEHOLDER_TOKENS
        or "replace" in lowered
        or "buraya" in lowered
    ):
        return ""
    return token


TOKEN = read_token()
PORT = env_int("PORT", 10000)
HOST = "0.0.0.0"

# RAVN defaults (override with environment variables if IDs ever change).
APPEALS_GUILD_ID = env_int("APPEALS_GUILD_ID", 1586018653420134474)
MAIN_GUILD_ID = env_int("MAIN_GUILD_ID", 1585429173500121174)
SUBMIT_APPEAL_CHANNEL_ID = env_int("SUBMIT_APPEAL_CHANNEL_ID", 1586018993490362378)
APPROVED_CHANNEL_ID = env_int("APPROVED_CHANNEL_ID", 1586018654536073218)
DENIED_CHANNEL_ID = env_int("DENIED_CHANNEL_ID", 1586019004563333235)
APPEALS_STAFF_ROLE_ID = env_int("APPEALS_STAFF_ROLE_ID", 1586019074297561118)
APPEALS_MANAGER_ROLE_ID = env_int("APPEALS_MANAGER_ROLE_ID", 1586019055184248952)

UNBAN_ON_APPROVE = env_bool("UNBAN_ON_APPROVE", True)

RENDER_EXTERNAL_URL = os.getenv("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
RENDER_EXTERNAL_HOSTNAME = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
PUBLIC_URL = RENDER_EXTERNAL_URL or (f"https://{RENDER_EXTERNAL_HOSTNAME}" if RENDER_EXTERNAL_HOSTNAME else "")
SELF_PING_URL = os.getenv("SELF_PING_URL", "").strip().rstrip("/") or PUBLIC_URL
SELF_PING_ENABLED = env_bool("SELF_PING_ENABLED", bool(SELF_PING_URL))
SELF_PING_INTERVAL_SECONDS = max(60, env_int("SELF_PING_INTERVAL_SECONDS", 300))

PROCESS_STARTED_AT = time.time()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def format_uptime(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}g")
    if hours:
        parts.append(f"{hours}sa")
    if minutes:
        parts.append(f"{minutes}dk")
    parts.append(f"{secs}sn")
    return " ".join(parts)


def bot_latency_ms(bot: "RavnBot") -> float | None:
    try:
        latency = bot.latency
        if latency is None or math.isnan(latency) or math.isinf(latency):
            return None
        return round(latency * 1000, 1)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Bot
# ---------------------------------------------------------------------------
class RavnBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        super().__init__(
            command_prefix="!",
            intents=intents,
            help_command=None,
            activity=discord.Activity(type=discord.ActivityType.watching, name="/yardim | RAVN"),
            status=discord.Status.online,
        )
        self.boot_state = "starting"

    async def setup_hook(self) -> None:
        register_commands(self)
        await self._sync_commands()

    async def _sync_commands(self) -> None:
        # Global sync: commands become available in any server the bot joins.
        try:
            synced = await self.tree.sync()
            log.info("Global slash commands synced: %s", len(synced))
        except Exception:
            log.exception("Global slash command sync failed")

        # Guild sync: commands are available immediately in RAVN guilds.
        for guild_id in dict.fromkeys(gid for gid in (MAIN_GUILD_ID, APPEALS_GUILD_ID) if gid):
            try:
                guild = discord.Object(id=guild_id)
                self.tree.copy_global_to(guild=guild)
                synced = await self.tree.sync(guild=guild)
                log.info("Slash commands synced for guild %s: %s", guild_id, len(synced))
            except Exception as exc:
                log.warning("Guild command sync failed for %s: %s", guild_id, exc)

    async def on_ready(self) -> None:
        self.boot_state = "online"
        log.info(
            "Discord bot ready: %s (id=%s) | guilds=%s",
            self.user,
            getattr(self.user, "id", "?"),
            len(self.guilds),
        )

    async def on_resumed(self) -> None:
        self.boot_state = "online"
        log.info("Discord gateway session resumed")

    async def on_disconnect(self) -> None:
        if self.boot_state == "online":
            self.boot_state = "reconnecting"
            log.warning("Discord gateway disconnected; discord.py will reconnect")

    async def on_thread_create(self, thread: discord.Thread) -> None:
        if thread.parent_id != SUBMIT_APPEAL_CHANNEL_ID:
            return
        try:
            applicant = f"<@{thread.owner_id}>" if thread.owner_id else "Bilinmiyor"
            embed = discord.Embed(
                title="📋 Ban Appeal Başvurusu",
                description=(
                    "Başvurunuz alındı. Yetkili ekip incelemesini tamamladıktan sonra "
                    "karar bu başvuruya ve ilgili kayıt kanalına işlenecektir."
                ),
                color=0x5865F2,
                timestamp=discord.utils.utcnow(),
            )
            embed.add_field(name="Başvuran", value=applicant, inline=True)
            embed.add_field(name="Başvuru", value=thread.mention, inline=True)
            embed.add_field(
                name="Yetkililer için",
                value=(
                    "Karar vermek için bu konu içinde `/basvuru onayla` ya da "
                    "`/basvuru reddet` komutunu kullanın."
                ),
                inline=False,
            )
            embed.set_footer(text="RAVN Official • Ban Appeals")
            await thread.send(embed=embed, allowed_mentions=discord.AllowedMentions.none())
        except discord.Forbidden:
            log.warning("Appeal welcome message could not be sent (missing permissions) in thread %s", thread.id)
        except Exception:
            log.exception("Failed to send appeal welcome message")


bot = RavnBot()


# ---------------------------------------------------------------------------
# Permission and decision helpers
# ---------------------------------------------------------------------------
async def has_appeals_permission(interaction: discord.Interaction) -> bool:
    user = interaction.user
    allowed_role_ids = {APPEALS_MANAGER_ROLE_ID, APPEALS_STAFF_ROLE_ID}

    # Staff roles live in the Ban Appeals guild. Check membership there even if
    # the command is used from another server.
    appeals_guild = bot.get_guild(APPEALS_GUILD_ID)
    if appeals_guild is not None:
        member = appeals_guild.get_member(user.id)
        if member is None:
            # Members intent is intentionally disabled; fall back to a REST lookup
            # so staff can still run the command in uncached guilds.
            try:
                member = await appeals_guild.fetch_member(user.id)
            except (discord.NotFound, discord.HTTPException):
                member = None
        if member is not None:
            if member.id == appeals_guild.owner_id:
                return True
            if any(role.id in allowed_role_ids for role in member.roles):
                return True
            perms = member.guild_permissions
            if perms.administrator or perms.manage_guild:
                return True

    # Server owner / managers in the guild where the command is used.
    if isinstance(user, discord.Member):
        if user.id == user.guild.owner_id:
            return True
        perms = user.guild_permissions
        if perms.administrator or perms.manage_guild:
            return True
        # Fallback for servers using the same role names.
        if any(role.id in allowed_role_ids or role.name in {"Appeals Manager", "Appeals Staff"} for role in user.roles):
            return True

    return False


def build_log_embed(
    kind: str,
    applicant: discord.abc.User,
    moderator: discord.abc.User,
    reason: str,
    unban_result: str | None,
) -> discord.Embed:
    approved = kind == "approved"
    embed = discord.Embed(
        title="✅ Ban Appeal Approved" if approved else "❌ Ban Appeal Denied",
        description=(
            "Ban itirazı **onaylandı**." if approved else "Ban itirazı **reddedildi**."
        ),
        color=0x2ECC71 if approved else 0xE74C3C,
        timestamp=discord.utils.utcnow(),
    )
    embed.add_field(
        name="Başvuran",
        value=f"{applicant.mention} (`{applicant.id}`)",
        inline=False,
    )
    embed.add_field(
        name="Karar veren",
        value=f"{moderator.mention} (`{moderator.id}`)",
        inline=False,
    )
    embed.add_field(name="Sebep", value=reason[:1024], inline=False)
    if unban_result:
        embed.add_field(name="Ana sunucu işlemi", value=unban_result[:1024], inline=False)
    embed.set_footer(text="RAVN Official • Ban Appeals")
    return embed


def build_dm_embed(
    kind: str,
    reason: str,
    unban_result: str | None,
) -> discord.Embed:
    approved = kind == "approved"
    embed = discord.Embed(
        title="Ban Appeal Kararı",
        color=0x2ECC71 if approved else 0xE74C3C,
        timestamp=discord.utils.utcnow(),
    )
    if approved:
        embed.description = "Ban itirazın **onaylandı**."
        if unban_result:
            embed.add_field(name="Ana sunucu", value=unban_result[:1024], inline=False)
        else:
            embed.add_field(
                name="Ana sunucu",
                value="Yetkili ekip gerekli işlemi tamamlayacak.",
                inline=False,
            )
    else:
        embed.description = "Ban itirazın **reddedildi**."
    embed.add_field(name="Sebep", value=reason[:1024], inline=False)
    embed.set_footer(text="RAVN Official • Ban Appeals")
    return embed


async def process_appeal(
    interaction: discord.Interaction,
    kind: str,
    applicant: discord.User,
    reason: str,
) -> None:
    await interaction.response.defer(ephemeral=True, thinking=True)
    approved = kind == "approved"

    if not await has_appeals_permission(interaction):
        await interaction.followup.send(
            "⛔ Bu komutu yalnızca **Appeals Manager / Appeals Staff** rolleri veya sunucu yöneticileri kullanabilir.",
            ephemeral=True,
        )
        return

    if applicant.bot:
        await interaction.followup.send("❌ Bot hesapları için ban appeal kararı verilemez.", ephemeral=True)
        return

    appeals_guild = bot.get_guild(APPEALS_GUILD_ID)
    if appeals_guild is None:
        await interaction.followup.send(
            f"❌ Ban Appeals sunucusu bulunamadı. Botu sunucuya ekleyin veya `APPEALS_GUILD_ID` değerini kontrol edin. (`{APPEALS_GUILD_ID}`)",
            ephemeral=True,
        )
        return

    log_channel_id = APPROVED_CHANNEL_ID if approved else DENIED_CHANNEL_ID
    log_channel = appeals_guild.get_channel(log_channel_id)
    if not isinstance(log_channel, discord.TextChannel):
        await interaction.followup.send(
            f"❌ Karar kayıt kanalına erişilemiyor (`{log_channel_id}`). Kanal silinmiş olabilir veya botun bu özel kanalda **Kanalları Görüntüle** ve **Mesaj Gönder** izni yok.",
            ephemeral=True,
        )
        return

    # On approval, optionally remove the ban in the main RAVN guild.
    unban_result: str | None = None
    if approved and UNBAN_ON_APPROVE:
        main_guild = bot.get_guild(MAIN_GUILD_ID)
        if main_guild is None:
            unban_result = "Ana sunucu bulunamadı (bot ana sunucuda değil)."
        else:
            try:
                await main_guild.unban(
                    applicant,
                    reason=f"Ban appeal approved by {interaction.user} ({interaction.user.id})",
                )
                unban_result = "Kullanıcının ana sunucudaki banı kaldırıldı."
            except discord.NotFound:
                unban_result = "Kullanıcı ana sunucuda banlı değil veya bulunamadı."
            except discord.Forbidden:
                unban_result = "Botun ana sunucuda `Üyeleri Yasakla` izni yok; ban kaldırılamadı."
            except discord.HTTPException as exc:
                unban_result = f"Ban kaldırma başarısız oldu (HTTP {exc.status})."
            except Exception:
                log.exception("Unexpected error while unbanning applicant %s", applicant.id)
                unban_result = "Ban kaldırma sırasında beklenmeyen bir hata oluştu."

    log_embed = build_log_embed(kind, applicant, interaction.user, reason, unban_result)

    # 1) Write the decision to the private approved/denied log channel.
    try:
        log_message = await log_channel.send(
            embed=log_embed,
            allowed_mentions=discord.AllowedMentions.none(),
        )
    except discord.Forbidden:
        await interaction.followup.send(
            f"❌ {log_channel.mention} kanalına mesaj gönderemiyorum. Bot rolüne bu kanalda **Kanalları Görüntüle** ve **Mesaj Gönder** izni verin.",
            ephemeral=True,
        )
        return
    except discord.HTTPException as exc:
        await interaction.followup.send(
            f"❌ Karar kaydı gönderilemedi (HTTP {exc.status}). Lütfen daha sonra tekrar deneyin.",
            ephemeral=True,
        )
        return

    notes: list[str] = []

    # 2) If used inside a submit-appeal forum thread, mirror the decision and archive+lock it.
    channel = interaction.channel
    if isinstance(channel, discord.Thread) and channel.parent_id == SUBMIT_APPEAL_CHANNEL_ID:
        try:
            await channel.send(embed=log_embed, allowed_mentions=discord.AllowedMentions.none())
        except Exception as exc:
            log.warning("Could not mirror decision to appeal thread %s: %s", channel.id, exc)
            notes.append("Karar başvuru konusuna yazılamadı.")
        try:
            await channel.edit(
                archived=True,
                locked=True,
                reason=f"Ban appeal {kind} by {interaction.user} ({interaction.user.id})",
            )
            notes.append("Başvuru konusu kapatıldı ve arşivlendi.")
        except discord.Forbidden:
            notes.append("Başvuru konusu arşivlenemedi (botun `Alt Başlıkları Yönet` izni yok).")
        except Exception as exc:
            log.warning("Could not archive/lock appeal thread %s: %s", channel.id, exc)
            notes.append("Başvuru konusu arşivlenemedi.")

    # 3) DM the applicant (best effort).
    dm_sent = False
    try:
        await applicant.send(embed=build_dm_embed(kind, reason, unban_result))
        dm_sent = True
    except discord.Forbidden:
        dm_sent = False
    except discord.HTTPException as exc:
        log.warning("Applicant DM failed for %s: HTTP %s", applicant.id, exc.status)
        dm_sent = False

    # 4) Confirm to the staff member who ran the command.
    lines = [
        f"{'✅' if approved else '❌'} Karar kaydedildi: {log_channel.mention}",
        f"👤 Başvuran: {applicant.mention} (`{applicant.id}`)",
        f"✉️ DM: {'gönderildi' if dm_sent else 'gönderilemedi (kullanıcı DM kapalı olabilir)'}",
    ]
    if unban_result:
        lines.append(f"🔓 Ana sunucu: {unban_result}")
    lines.extend(f"ℹ️ {note}" for note in notes)
    lines.append(f"🔗 [Karar kaydı]({log_message.jump_url})")

    await interaction.followup.send("\n".join(lines), ephemeral=True)


# ---------------------------------------------------------------------------
# Slash commands
# ---------------------------------------------------------------------------
def register_commands(client: RavnBot) -> None:
    tree = client.tree

    @tree.command(name="ping", description="Bot ve HTTP sunucusunun gecikmesini gösterir.")
    async def ping(interaction: discord.Interaction) -> None:
        latency = bot_latency_ms(client)
        embed = discord.Embed(
            title="🏓 Pong!",
            color=0x2ECC71,
            timestamp=discord.utils.utcnow(),
        )
        if latency is None:
            embed.description = "Bot çevrimiçi, gateway gecikmesi henüz ölçülemedi."
        else:
            embed.description = f"Gateway gecikmesi: **{latency:.0f} ms**"
        embed.add_field(name="HTTP sunucusu", value="🟢 Çalışıyor", inline=True)
        embed.add_field(name="Süreç çalışma süresi", value=format_uptime(time.time() - PROCESS_STARTED_AT), inline=True)
        embed.set_footer(text="RAVN Official")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tree.command(name="durum", description="RAVN Official ve Ban Appeals yapılandırmasının durumunu gösterir.")
    async def durum(interaction: discord.Interaction) -> None:
        latency = bot_latency_ms(client)
        embed = discord.Embed(
            title="📊 RAVN Official — Sistem Durumu",
            color=0x5865F2,
            timestamp=discord.utils.utcnow(),
        )
        state = "🟢 Çevrimiçi" if client.is_ready() else f"🟡 {client.boot_state}"
        embed.add_field(name="Bot", value=state, inline=True)
        embed.add_field(name="Gecikme", value=f"{latency:.0f} ms" if latency is not None else "—", inline=True)
        embed.add_field(name="Çalışma süresi", value=format_uptime(time.time() - PROCESS_STARTED_AT), inline=True)
        embed.add_field(
            name="Bot kullanıcısı",
            value=f"{client.user.mention}\n`{client.user.id}`" if client.user else "—",
            inline=True,
        )
        embed.add_field(name="Sunucu sayısı", value=str(len(client.guilds)), inline=True)
        embed.add_field(
            name="HTTP",
            value=PUBLIC_URL or f"Port {PORT}",
            inline=False,
        )

        appeals_guild = client.get_guild(APPEALS_GUILD_ID)
        main_guild = client.get_guild(MAIN_GUILD_ID)

        if appeals_guild is None:
            appeals_status = f"❌ Ban Appeals sunucusu yok (`{APPEALS_GUILD_ID}`)"
        else:
            missing: list[str] = []
            for label, channel_id in (
                ("submit-appeal", SUBMIT_APPEAL_CHANNEL_ID),
                ("approved", APPROVED_CHANNEL_ID),
                ("denied", DENIED_CHANNEL_ID),
            ):
                channel = appeals_guild.get_channel(channel_id)
                if channel is None:
                    missing.append(f"{label} (`{channel_id}`)")
            if missing:
                appeals_status = (
                    f"⚠️ Botun erişemediği/eksik kanal(lar): {', '.join(missing)}. "
                    "Özel kanallarda bot rolüne **Kanalları Görüntüle** ve **Mesaj Gönder** izni verin."
                )
            else:
                appeals_status = "🟢 Kanallar hazır"
        embed.add_field(name="Ban Appeals", value=appeals_status, inline=False)
        embed.add_field(
            name="Ana RAVN sunucusu",
            value=f"🟢 {main_guild.name}" if main_guild else f"⚠️ Bulunamadı (`{MAIN_GUILD_ID}`)",
            inline=False,
        )
        embed.set_footer(text="RAVN Official • /yardim")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @tree.command(name="yardim", description="RAVN Official komutlarını listeler.")
    async def yardim(interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="🤖 RAVN Official — Komutlar",
            description="RAVN sunucusunun resmi Discord botu.",
            color=0x5865F2,
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(
            name="Genel",
            value=(
                "`/ping` — Bot ve HTTP gecikmesini gösterir.\n"
                "`/durum` — Bot ve Ban Appeals yapılandırmasını gösterir.\n"
                "`/yardim` — Bu mesajı gösterir."
            ),
            inline=False,
        )
        embed.add_field(
            name="Ban Appeals",
            value=(
                "`/basvuru onayla <kullanıcı> <sebep>` — Başvuruyu onaylar; kaydı `#✅・approved` kanalına yazar, "
                "uygun olan başvuru konusunu arşivler ve ana sunucuda banı kaldırmayı dener.\n"
                "`/basvuru reddet <kullanıcı> <sebep>` — Başvuruyu reddeder; kaydı `#❌・denied` kanalına yazar "
                "ve başvuru konusunu arşivler."
            ),
            inline=False,
        )
        embed.add_field(
            name="Yetki",
            value="Ban appeal komutları yalnızca **Appeals Manager**, **Appeals Staff** rolleri ve sunucu yöneticileri içindir.",
            inline=False,
        )
        embed.set_footer(text="RAVN Official • 7/24")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    basvuru = app_commands.Group(
        name="basvuru",
        description="Ban appeal başvuruları için yetkili karar komutları.",
    )

    @basvuru.command(name="onayla", description="Bir ban appeal başvurusunu onaylar.")
    @app_commands.describe(
        kullanici="Banı kaldırılacak başvuru sahibi",
        sebep="Onay sebebi (kayıt ve DM için)",
    )
    async def basvuru_onayla(
        interaction: discord.Interaction,
        kullanici: discord.User,
        sebep: app_commands.Range[str, 2, 500],
    ) -> None:
        await process_appeal(interaction, "approved", kullanici, sebep)

    @basvuru.command(name="reddet", description="Bir ban appeal başvurusunu reddeder.")
    @app_commands.describe(
        kullanici="Başvurusu reddedilecek kullanıcı",
        sebep="Red sebebi (kayıt ve DM için)",
    )
    async def basvuru_reddet(
        interaction: discord.Interaction,
        kullanici: discord.User,
        sebep: app_commands.Range[str, 2, 500],
    ) -> None:
        await process_appeal(interaction, "denied", kullanici, sebep)

    tree.add_command(basvuru)

    async def on_tree_error(interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.CommandInvokeError):
            original = error.original
            if isinstance(original, (discord.Forbidden, discord.NotFound)):
                log.warning("Command permission/target error: %s", original)
                message = "❌ Bu işlem için gerekli yetki veya hedef bulunamadı."
            else:
                log.error(
                    "Slash command failed: %r",
                    original,
                    exc_info=(type(original), original, original.__traceback__),
                )
                message = "❌ Komut çalıştırılırken beklenmeyen bir hata oluştu. Kayıtlar kontrol edildi."
        elif isinstance(error, app_commands.MissingPermissions):
            message = "⛔ Bu komutu kullanmak için yetkin yok."
        elif isinstance(error, app_commands.CommandOnCooldown):
            message = f"⏳ Bu komutu tekrar kullanmadan önce {error.retry_after:.1f} saniye bekle."
        else:
            log.error(
                "Slash command error: %r",
                error,
                exc_info=(type(error), error, error.__traceback__),
            )
            message = "❌ Komut çalıştırılamadı."

        try:
            if interaction.response.is_done():
                await interaction.followup.send(message, ephemeral=True)
            else:
                await interaction.response.send_message(message, ephemeral=True)
        except Exception:
            log.exception("Could not deliver slash command error message")

    tree.on_error = on_tree_error


# ---------------------------------------------------------------------------
# HTTP health server + lifecycle
# ---------------------------------------------------------------------------
def health_payload() -> dict[str, Any]:
    ready = bot.is_ready()
    if ready:
        state = "online"
    else:
        state = bot.boot_state
    return {
        "status": "ok",
        "service": "ravn-official-bot",
        "time": iso_now(),
        "uptime_seconds": round(time.time() - PROCESS_STARTED_AT, 1),
        "http": "online",
        "bot": {
            "state": state,
            "ready": ready,
            "user": str(bot.user) if bot.user else None,
            "id": getattr(bot.user, "id", None),
            "latency_ms": bot_latency_ms(bot) if ready else None,
            "guilds": len(bot.guilds) if ready else 0,
        },
        "keepalive": {
            "self_ping_enabled": SELF_PING_ENABLED and bool(SELF_PING_URL),
            "interval_seconds": SELF_PING_INTERVAL_SECONDS,
            "external_hint": "UptimeRobot / GitHub Actions (5 min)",
        },
    }


async def handle_health(request: web.Request) -> web.Response:
    return web.json_response(
        health_payload(),
        headers={"Cache-Control": "no-store"},
    )


async def handle_ping(request: web.Request) -> web.Response:
    return web.Response(text="pong", content_type="text/plain", headers={"Cache-Control": "no-store"})


async def handle_favicon(request: web.Request) -> web.Response:
    return web.Response(status=204)


def create_web_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", handle_health, allow_head=True)
    app.router.add_get("/health", handle_health, allow_head=True)
    app.router.add_post("/health", handle_health)
    app.router.add_get("/ping", handle_ping, allow_head=True)
    app.router.add_post("/ping", handle_ping)
    app.router.add_get("/favicon.ico", handle_favicon)
    return app


async def run_bot() -> None:
    global bot

    if not TOKEN:
        bot.boot_state = "not_configured"
        log.warning(
            "DISCORD_TOKEN is missing or still a placeholder. "
            "HTTP server stays online; set a real bot token in Render > Environment to bring the bot online."
        )
        return

    attempt = 0
    while True:
        current = bot
        try:
            current.boot_state = "connecting"
            await current.start(TOKEN)
            # bot.start() only returns after the client has been closed.
            current.boot_state = "stopped"
            return
        except asyncio.CancelledError:
            raise
        except discord.LoginFailure:
            current.boot_state = "auth_failed"
            log.error(
                "Discord login failed (invalid or revoked DISCORD_TOKEN). "
                "HTTP server stays online; update the token in Render > Environment."
            )
            return
        except discord.PrivilegedIntentsRequired:
            current.boot_state = "intents_error"
            log.error(
                "A privileged gateway intent is enabled in the Developer Portal without being requested by the bot. "
                "Disable privileged intents or update the code."
            )
            return
        except Exception:
            attempt += 1
            current.boot_state = "reconnecting"
            delay = min(120, 5 * attempt)
            log.exception("Bot connection error; retrying in %s seconds", delay)
            try:
                if not current.is_closed():
                    await current.close()
            except Exception:
                log.exception("Error while closing failed bot session")
            await asyncio.sleep(delay)
            # A closed discord.py Client cannot safely be started again, so
            # rebuild the client (fresh HTTP session, gateway and command tree).
            bot = RavnBot()
            bot.boot_state = "reconnecting"


async def self_ping_loop() -> None:
    if not (SELF_PING_ENABLED and SELF_PING_URL):
        return
    await asyncio.sleep(45)
    timeout = ClientTimeout(total=30)
    async with ClientSession(timeout=timeout) as session:
        while True:
            target = f"{SELF_PING_URL}/health"
            try:
                async with session.get(
                    target,
                    headers={"User-Agent": "RAVN-Official-KeepAlive/1.0"},
                ) as response:
                    log.info("Self keepalive ping: %s -> HTTP %s", target, response.status)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Self keepalive ping failed: %s (%s)", target, exc)
            await asyncio.sleep(SELF_PING_INTERVAL_SECONDS)


async def main() -> None:
    web_app = create_web_app()
    runner = web.AppRunner(web_app)
    await runner.setup()
    site = web.TCPSite(runner, HOST, PORT)
    await site.start()

    log.info("HTTP health server listening on http://%s:%s", HOST, PORT)
    if PUBLIC_URL:
        log.info("Public health URL: %s/health", PUBLIC_URL)
    log.info("Self-ping: %s (every %ss)", "enabled" if SELF_PING_ENABLED and SELF_PING_URL else "disabled", SELF_PING_INTERVAL_SECONDS)

    bot_task = asyncio.create_task(run_bot(), name="discord-bot")
    self_ping_task = asyncio.create_task(self_ping_loop(), name="self-ping")

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    def request_stop() -> None:
        log.info("Shutdown signal received")
        stop_event.set()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError):
            # Windows does not support asyncio signal handlers; local Ctrl+C still works.
            pass

    try:
        await stop_event.wait()
    finally:
        for task in (self_ping_task, bot_task):
            task.cancel()
        for task in (self_ping_task, bot_task):
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if not bot.is_closed():
            try:
                await bot.close()
            except Exception:
                log.exception("Error closing Discord client")
        try:
            await runner.cleanup()
        except Exception:
            log.exception("Error cleaning up HTTP server")
        log.info("Shutdown complete")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
