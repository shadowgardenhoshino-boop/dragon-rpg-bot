import asyncio
import logging
import math
import time
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
REST_AREAS_FILE = "save_data/rest_areas.json"
REST_HP_RATE = 0.30
REST_MP_RATE = 0.30
REST_COOLDOWN_SECONDS = 60 * 60


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not check rest area admin access")
        return False


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _load_areas() -> dict[str, list[int]]:
    try:
        raw = data._load_json(REST_AREAS_FILE, {})
    except Exception:
        log.exception("Could not load configured rest areas")
        return {}
    if not isinstance(raw, dict):
        return {}
    result = {}
    for guild_id, channel_ids in raw.items():
        if not isinstance(channel_ids, list):
            continue
        valid = []
        for channel_id in channel_ids:
            try:
                parsed = int(channel_id)
            except (TypeError, ValueError):
                continue
            if parsed > 0 and parsed not in valid:
                valid.append(parsed)
        result[str(guild_id)] = valid
    return result


def _save_areas(areas: dict[str, list[int]]) -> None:
    data._save_json(REST_AREAS_FILE, areas)


def _format_remaining(seconds: float) -> str:
    seconds = max(0, int(math.ceil(seconds)))
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} ชม. {minutes} นาที"
    if minutes:
        return f"{minutes} นาที {sec} วินาที"
    return f"{sec} วินาที"


class RestSystemCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._player_lock = asyncio.Lock()

    @app_commands.command(name="rest_area_add", description="ผู้ดูแลเพิ่มพื้นที่ที่ใช้พักผ่อนได้")
    @app_commands.guild_only()
    @app_commands.describe(channel="เลือกห้องแชตที่จะอนุญาตให้ใช้ /rest")
    async def rest_area_add(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("ตั้งพื้นที่พักได้ภายในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
            return
        areas = _load_areas()
        channel_ids = areas.setdefault(str(guild_id), [])
        if channel.id in channel_ids:
            await interaction.response.send_message(f"{channel.mention} เป็นพื้นที่พักอยู่แล้วครับ", ephemeral=True)
            return
        channel_ids.append(channel.id)
        try:
            _save_areas(areas)
        except Exception:
            log.exception("Could not save rest area %s for guild %s", channel.id, guild_id)
            await interaction.response.send_message("บันทึกพื้นที่พักไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
            return
        await interaction.response.send_message(
            f"🌿 เพิ่ม {channel.mention} เป็นพื้นที่พักแล้ว\nตอนนี้มีพื้นที่พัก **{len(channel_ids)} ห้อง**",
            ephemeral=True,
        )

    @app_commands.command(name="rest_area_remove", description="ผู้ดูแลนำพื้นที่พักออก")
    @app_commands.guild_only()
    @app_commands.describe(channel="เลือกห้องที่ไม่ต้องการให้ใช้ /rest แล้ว")
    async def rest_area_remove(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("ตั้งค่าพื้นที่พักได้ภายในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
            return
        areas = _load_areas()
        channel_ids = areas.get(str(guild_id), [])
        if channel.id not in channel_ids:
            await interaction.response.send_message(f"{channel.mention} ไม่ได้ถูกตั้งเป็นพื้นที่พักครับ", ephemeral=True)
            return
        channel_ids.remove(channel.id)
        if channel_ids:
            areas[str(guild_id)] = channel_ids
        else:
            areas.pop(str(guild_id), None)
        try:
            _save_areas(areas)
        except Exception:
            log.exception("Could not remove rest area %s for guild %s", channel.id, guild_id)
            await interaction.response.send_message("บันทึกการเปลี่ยนแปลงไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
            return
        await interaction.response.send_message(f"✅ นำ {channel.mention} ออกจากพื้นที่พักแล้วครับ", ephemeral=True)

    @app_commands.command(name="rest_area_list", description="ดูรายชื่อพื้นที่พักที่ตั้งไว้ในเซิร์ฟเวอร์นี้")
    @app_commands.guild_only()
    async def rest_area_list(self, interaction: discord.Interaction):
        if interaction.guild_id is None:
            await interaction.response.send_message("ดูพื้นที่พักได้ภายในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
            return
        channel_ids = _load_areas().get(str(interaction.guild_id), [])
        if not channel_ids:
            await interaction.response.send_message("ยังไม่ได้ตั้งพื้นที่พักครับ", ephemeral=True)
            return
        names = [f"• <#{channel_id}>" for channel_id in channel_ids]
        embed = discord.Embed(
            title="🌿 พื้นที่พักผ่อน",
            description="\n".join(names)[:4000],
            color=discord.Color.green(),
        )
        embed.set_footer(text=f"มีทั้งหมด {len(channel_ids)} ห้อง")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="rest", description="พักฟื้น HP และ MP ในพื้นที่ที่กำหนด")
    @app_commands.guild_only()
    async def rest(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        if guild_id is None:
            await interaction.response.send_message("ใช้คำสั่งพักผ่อนได้ภายในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
            return
        allowed = _load_areas().get(str(guild_id), [])
        if not allowed:
            await interaction.response.send_message("ผู้ดูแลยังไม่ได้ตั้งพื้นที่พักครับ", ephemeral=True)
            return
        if interaction.channel_id not in allowed:
            areas_text = " ".join(f"<#{channel_id}>" for channel_id in allowed[:20])
            extra = f" และอีก {len(allowed) - 20} ห้อง" if len(allowed) > 20 else ""
            await interaction.response.send_message(
                f"🌿 ใช้ `/rest` ได้เฉพาะพื้นที่พักที่กำหนดไว้: {areas_text}{extra}",
                ephemeral=True,
            )
            return

        async with self._player_lock:
            players = data.load_players()
            if not isinstance(players, dict):
                await interaction.response.send_message("โหลดข้อมูลตัวละครไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
                return
            user_id = str(interaction.user.id)
            player = players.get(user_id)
            if not isinstance(player, dict):
                await interaction.response.send_message("ยังไม่มีตัวละครครับ ใช้ `/start` เพื่อสร้างตัวละครก่อน", ephemeral=True)
                return

            now = time.time()
            try:
                ready_at = max(0.0, float(player.get("rest_ready_at", 0) or 0))
            except (TypeError, ValueError):
                log.warning("Ignoring invalid rest cooldown for player %s", user_id)
                ready_at = 0.0
            if ready_at > now:
                await interaction.response.send_message(
                    f"😴 คุณเพิ่งพักไปครับ พักได้อีกครั้งใน **{_format_remaining(ready_at - now)}**",
                    ephemeral=True,
                )
                return

            max_hp = max(1, _int(player.get("max_hp"), 100))
            max_mp = max(0, _int(player.get("max_mp"), 50))
            current_hp = max(0, min(max_hp, _int(player.get("hp"), max_hp)))
            current_mp = max(0, min(max_mp, _int(player.get("mp"), max_mp)))
            healed_hp = min(max_hp - current_hp, max(1, math.ceil(max_hp * REST_HP_RATE)))
            healed_mp = min(max_mp - current_mp, math.ceil(max_mp * REST_MP_RATE))
            if healed_hp == 0 and healed_mp == 0:
                await interaction.response.send_message("❤️ HP และ 💧 MP เต็มแล้ว ยังไม่จำเป็นต้องพักครับ", ephemeral=True)
                return

            player["hp"] = current_hp + healed_hp
            player["mp"] = current_mp + healed_mp
            player["rest_ready_at"] = now + REST_COOLDOWN_SECONDS
            last_rest_by_guild = player.get("last_rest_channel_by_guild")
            if not isinstance(last_rest_by_guild, dict):
                last_rest_by_guild = {}
            last_rest_by_guild[str(guild_id)] = int(interaction.channel_id)
            player["last_rest_channel_by_guild"] = last_rest_by_guild
            player["last_rest_channel_id"] = int(interaction.channel_id)
            try:
                data.save_players(players)
            except Exception:
                log.exception("Could not save rest result for player %s", user_id)
                await interaction.response.send_message("บันทึกผลการพักไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
                return

        embed = discord.Embed(
            title="🌿 พักผ่อนเรียบร้อย",
            description=(
                f"**{player.get('name', interaction.user.display_name)}** ได้พักฟื้นใน {interaction.channel.mention}\n\n"
                f"❤️ HP **+{healed_hp}** · `{player['hp']}/{max_hp}`\n"
                f"💧 MP **+{healed_mp}** · `{player['mp']}/{max_mp}`\n\n"
                f"พักได้อีกครั้งใน **{_format_remaining(REST_COOLDOWN_SECONDS)}**"
            ),
            color=discord.Color.green(),
        )
        embed.set_footer(text="พักได้ในพื้นที่ที่ผู้ดูแลกำหนดเท่านั้น")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(RestSystemCog(bot))
