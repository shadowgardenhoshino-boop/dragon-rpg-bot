import logging
import random
from typing import Optional
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)


def _get_zones_dict() -> dict:
    zones = data._load_json("zones", {})
    return zones if isinstance(zones, dict) else {}


def _get_monsters_dict() -> dict:
    monsters = data._load_json("monsters", {})
    return monsters if isinstance(monsters, dict) else {}


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not verify admin access for zone management")
        return False


def _zone_channel_ids(zone: dict) -> list[int]:
    values = [zone.get("channel_id")]
    channels = zone.get("channels", [])
    if isinstance(channels, list):
        values.extend(channels)
    result = []
    for value in values:
        try:
            channel_id = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if channel_id > 0 and channel_id not in result:
            result.append(channel_id)
    return result


def _valid_image_url(value: Optional[str]) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return None
    except ValueError:
        return None
    return value


def get_zone_for_channel(channel_id: int) -> Optional[str]:
    zones = _get_zones_dict()
    for z_key, z_data in zones.items():
        if not isinstance(z_data, dict):
            continue
        ch_id = z_data.get("channel_id")
        if ch_id is not None and str(ch_id) == str(channel_id):
            return z_key
        channels = z_data.get("channels", [])
        if isinstance(channels, list) and any(str(c) == str(channel_id) for c in channels):
            return z_key
    return None


def resolve_zone_key(value: str) -> Optional[str]:
    query = str(value or "").strip().casefold()
    if not query:
        return None
    for key, zone in _get_zones_dict().items():
        if isinstance(zone, dict) and (
            str(key).casefold() == query or str(zone.get("name", "")).casefold() == query
        ):
            return str(key)
    return None


def pick_zone_monster(zone_key: str, monsters: dict) -> Optional[dict]:
    zones = _get_zones_dict()
    zone = zones.get(zone_key)
    if not isinstance(zone, dict):
        return None
    keys = zone.get("monsters", [])
    chances = zone.get("monster_spawn_chances", {})
    if not isinstance(keys, list):
        return None
    if not isinstance(chances, dict):
        chances = {}
    eligible = []
    for key in keys:
        monster = monsters.get(key) if isinstance(monsters, dict) else None
        if not isinstance(monster, dict):
            continue
        try:
            chance = max(0, min(100, int(chances.get(key, 100))))
        except (TypeError, ValueError):
            chance = 100
        if chance >= 100 or (chance > 0 and random.random() * 100 < chance):
            eligible.append(monster)
    return random.choice(eligible) if eligible else None


class ZoneSpawnsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._application_commands_synced = False

    @commands.Cog.listener()
    async def on_ready(self):
        """Sync the complete command tree after all extensions have loaded."""
        if self._application_commands_synced:
            return
        try:
            synced = await self.bot.tree.sync()
        except Exception:
            log.exception("Could not sync Discord application commands")
            return
        self._application_commands_synced = True
        log.info("Synced %d global Discord application commands", len(synced))

    @app_commands.command(
        name="zone_create",
        description="สร้าง Zone ใหม่สำหรับกำหนดมอนสเตอร์ที่เกิดและไอเทมที่ดรอปจากโซน",
    )
    @app_commands.describe(
        zone_key="รหัสอ้างอิง Zone (เช่น misty_forest)",
        name="ชื่อ Zone ที่แสดงผล (เช่น ป่าหมอก)",
        description="คำอธิบายบรรยากาศหรือรายละเอียดของ Zone",
        min_level="เลเวลขั้นต่ำที่แนะนำสำหรับ Zone นี้",
        max_level="เลเวลสูงสุดที่แนะนำสำหรับ Zone นี้",
        image_url="ลิงก์รูปภาพประจำ Zone (ถ้ามี)",
        channel="ห้องของ Zone (ถ้าไม่เลือก จะใช้ห้องที่เรียกคำสั่ง)",
    )
    @app_commands.guild_only()
    async def zone_create(
        self,
        interaction: discord.Interaction,
        zone_key: str,
        name: str,
        description: str = "โซนผจญภัยในโลก RPG",
        min_level: int = 1,
        max_level: int = 10,
        image_url: Optional[str] = None,
        channel: Optional[discord.TextChannel] = None,
    ):
        await interaction.response.defer()
        try:
            clean_key = zone_key.strip()
            clean_name = name.strip()
            if not clean_key or not clean_name:
                await interaction.followup.send("❌ กรุณาระบุทั้งรหัส Zone และชื่อ Zone ครับ", ephemeral=True)
                return
            if min_level < 1 or max_level < min_level:
                await interaction.followup.send(
                    "❌ เลเวลขั้นต่ำต้องอย่างน้อย 1 และเลเวลสูงสุดต้องไม่น้อยกว่าเลเวลขั้นต่ำครับ",
                    ephemeral=True,
                )
                return

            zones = _get_zones_dict()
            existing = zones.get(clean_key, {})
            if not isinstance(existing, dict):
                existing = {}

            if channel is not None and channel.guild.id != interaction.guild_id:
                await interaction.followup.send("❌ เลือกห้องจากเซิร์ฟเวอร์นี้เท่านั้นครับ", ephemeral=True)
                return
            # Attach a new or previously-unassigned zone to the room where the
            # command was run. Existing assignments remain intact on updates.
            effective_channel_id = (
                channel.id if channel is not None
                else existing.get("channel_id") or interaction.channel_id
            )

            image = _valid_image_url(image_url) or _valid_image_url(existing.get("image"))
            zones[clean_key] = {
                "name": clean_name,
                "description": description.strip() or "โซนผจญภัยในโลก RPG",
                "min_level": int(min_level),
                "max_level": int(max_level),
                "image": image,
                "channel_id": effective_channel_id,
                "channels": existing.get("channels", []) if isinstance(existing.get("channels"), list) else [],
                "monsters": existing.get("monsters", []) if isinstance(existing.get("monsters"), list) else [],
                "monster_spawn_chances": existing.get("monster_spawn_chances", {}) if isinstance(existing.get("monster_spawn_chances"), dict) else {},
                "items": existing.get("items", {}) if isinstance(existing.get("items"), dict) else {},
            }
            data._save_json("zones", zones)

            embed = discord.Embed(
                title=f"🗺️ สร้าง/อัปเดต Zone: {clean_name}",
                description=zones[clean_key]["description"],
                color=discord.Color.teal(),
            )
            embed.add_field(name="รหัส", value=f"`{clean_key}`", inline=True)
            embed.add_field(name="ระดับแนะนำ", value=f"Lv. {min_level} - {max_level}", inline=True)
            embed.add_field(name="ห้องของ Zone", value=f"<#{effective_channel_id}>", inline=True)
            if image:
                embed.set_thumbnail(url=image)
            await interaction.followup.send(embed=embed)
        except Exception:
            log.exception("zone_create failed")
            await interaction.followup.send("❌ สร้างโซนไม่สำเร็จ ดู error ในคอนโซลของบอทครับ", ephemeral=True)

    @app_commands.command(name="zone_move", description="ย้ายการผูก Zone จากห้องเดิมไปยังห้องใหม่")
    @app_commands.guild_only()
    @app_commands.describe(
        zone_key="เลือก Zone ที่ต้องการย้าย",
        from_channel="ห้องเดิมที่ผูกกับ Zone",
        to_channel="ห้องใหม่ที่จะย้ายไป",
    )
    async def zone_move(
        self,
        interaction: discord.Interaction,
        zone_key: str,
        from_channel: discord.TextChannel,
        to_channel: discord.TextChannel,
    ):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        if interaction.guild_id is None or from_channel.guild.id != interaction.guild_id or to_channel.guild.id != interaction.guild_id:
            return await interaction.response.send_message("เลือกห้องต้นทางและปลายทางจากเซิร์ฟเวอร์นี้เท่านั้นครับ", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            zones = _get_zones_dict()
            zone = zones.get(z_key)
            if not isinstance(zone, dict):
                return await interaction.followup.send(f"❌ ไม่พบ Zone `{zone_key}` ครับ", ephemeral=True)
            attached = _zone_channel_ids(zone)
            if from_channel.id not in attached:
                return await interaction.followup.send(
                    f"❌ {from_channel.mention} ไม่ได้ผูกอยู่กับ Zone **{zone.get('name', z_key)}** ครับ",
                    ephemeral=True,
                )
            if from_channel.id == to_channel.id:
                return await interaction.followup.send("ห้องต้นทางกับห้องปลายทางเป็นห้องเดียวกันครับ", ephemeral=True)
            for other_key, other_zone in zones.items():
                if other_key != z_key and isinstance(other_zone, dict) and to_channel.id in _zone_channel_ids(other_zone):
                    return await interaction.followup.send(
                        f"❌ {to_channel.mention} ถูกใช้เป็นห้องของ Zone **{other_zone.get('name', other_key)}** อยู่แล้วครับ",
                        ephemeral=True,
                    )

            moved_channels = []
            for channel_id in attached:
                replacement = to_channel.id if channel_id == from_channel.id else channel_id
                if replacement not in moved_channels:
                    moved_channels.append(replacement)
            zone["channel_id"] = moved_channels[0] if moved_channels else None
            zone["channels"] = moved_channels[1:]
            data._save_json("zones", zones)
            embed = discord.Embed(
                title="✅ ย้ายห้อง Zone สำเร็จ",
                description=f"**{zone.get('name', z_key)}** (`{z_key}`)\n{from_channel.mention} → {to_channel.mention}",
                color=discord.Color.green(),
            )
            if len(moved_channels) > 1:
                embed.set_footer(text=f"Zone นี้ยังเชื่อมกับอีก {len(moved_channels) - 1} ห้อง")
            await interaction.followup.send(embed=embed, ephemeral=True)
        except Exception:
            log.exception("zone_move failed")
            await interaction.followup.send("❌ ย้าย Zone ไม่สำเร็จ ดู error ในคอนโซลของบอทครับ", ephemeral=True)

    @zone_move.autocomplete("zone_key")
    async def zone_move_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        needle = current.strip().casefold()
        choices = []
        for key, zone in _get_zones_dict().items():
            if not isinstance(zone, dict):
                continue
            name = str(zone.get("name", key))
            if needle and needle not in str(key).casefold() and needle not in name.casefold():
                continue
            choices.append(app_commands.Choice(name=f"{name} ({key})"[:100], value=str(key)[:100]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(name="zone_delete", description="ลบ Zone และถอดความเชื่อมโยงออกจากมอนสเตอร์")
    @app_commands.guild_only()
    @app_commands.describe(zone_key="เลือก Zone ที่ต้องการลบ")
    async def zone_delete(self, interaction: discord.Interaction, zone_key: str):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            zones = _get_zones_dict()
            zone = zones.pop(z_key, None)
            if not isinstance(zone, dict):
                return await interaction.followup.send(f"❌ ไม่พบ Zone `{zone_key}` ครับ", ephemeral=True)

            monsters = _get_monsters_dict()
            changed = False
            for monster in monsters.values():
                if not isinstance(monster, dict):
                    continue
                spawn_zones = monster.get("spawn_zones", [])
                if isinstance(spawn_zones, list) and z_key in spawn_zones:
                    monster["spawn_zones"] = [key for key in spawn_zones if key != z_key]
                    changed = True
            data._save_json("zones", zones)
            if changed:
                data._save_json("monsters", monsters)
            await interaction.followup.send(
                f"🗑️ ลบ Zone **{zone.get('name', z_key)}** (`{z_key}`) แล้ว และถอดการเชื่อมโยงจากมอนสเตอร์เรียบร้อยครับ",
                ephemeral=True,
            )
        except Exception:
            log.exception("zone_delete failed")
            await interaction.followup.send("❌ ลบ Zone ไม่สำเร็จ ดู error ในคอนโซลของบอทครับ", ephemeral=True)

    @zone_delete.autocomplete("zone_key")
    async def zone_delete_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        needle = current.strip().casefold()
        choices = []
        for key, zone in _get_zones_dict().items():
            if not isinstance(zone, dict):
                continue
            name = str(zone.get("name", key))
            if needle and needle not in str(key).casefold() and needle not in name.casefold():
                continue
            choices.append(app_commands.Choice(name=f"{name} ({key})"[:100], value=str(key)[:100]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(name="zone_add_monster", description="เพิ่มมอนสเตอร์ให้สามารถเกิดใน Zone ที่กำหนด")
    @app_commands.describe(
        zone_key="รหัสหรือชื่อ Zone",
        monster_key="รหัสมอนสเตอร์ที่สร้างไว้",
        spawn_chance="โอกาสที่มอนสเตอร์ตัวนี้จะผ่านการสุ่มเกิด (0-100%)",
    )
    async def zone_add_monster(
        self,
        interaction: discord.Interaction,
        zone_key: str,
        monster_key: str,
        spawn_chance: app_commands.Range[int, 0, 100] = 100,
    ):
        await interaction.response.defer()
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            m_key = monster_key.strip()
            zones = _get_zones_dict()
            if z_key not in zones or not isinstance(zones[z_key], dict):
                await interaction.followup.send(
                    f"❌ ไม่พบ Zone `{zone_key.strip()}` กรุณาสร้าง Zone ก่อนด้วย `/zone_create` ครับ",
                    ephemeral=True,
                )
                return
            monsters = _get_monsters_dict()
            if m_key not in monsters or not isinstance(monsters[m_key], dict):
                await interaction.followup.send(f"❌ ไม่พบมอนสเตอร์ `{m_key}` ในระบบครับ", ephemeral=True)
                return

            zone_monsters = zones[z_key].get("monsters", [])
            if not isinstance(zone_monsters, list):
                zone_monsters = []
            if m_key not in zone_monsters:
                zone_monsters.append(m_key)
            zones[z_key]["monsters"] = zone_monsters
            chances = zones[z_key].get("monster_spawn_chances", {})
            if not isinstance(chances, dict):
                chances = {}
            chances[m_key] = int(spawn_chance)
            zones[z_key]["monster_spawn_chances"] = chances
            data._save_json("zones", zones)

            m_zones = monsters[m_key].get("spawn_zones", [])
            if not isinstance(m_zones, list):
                m_zones = []
            if z_key not in m_zones:
                m_zones.append(z_key)
            monsters[m_key]["spawn_zones"] = m_zones
            data._save_json("monsters", monsters)

            await interaction.followup.send(
                f"✅ ตั้ง **{monsters[m_key].get('name', m_key)}** (`{m_key}`) ใน Zone **{zones[z_key].get('name', z_key)}** (`{z_key}`) แล้ว · โอกาสเกิด `{spawn_chance}%`"
            )
        except Exception:
            log.exception("zone_add_monster failed")
            await interaction.followup.send("❌ เพิ่มมอนสเตอร์ไม่สำเร็จ ดู error ในคอนโซลครับ", ephemeral=True)

    @app_commands.command(name="zone_remove_monster", description="นำมอนสเตอร์ออกจาก Zone ที่กำหนด")
    @app_commands.describe(zone_key="รหัสหรือชื่อ Zone", monster_key="รหัสมอนสเตอร์ที่ต้องการนำออก")
    async def zone_remove_monster(self, interaction: discord.Interaction, zone_key: str, monster_key: str):
        await interaction.response.defer(ephemeral=True)
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            m_key = monster_key.strip()
            zones = _get_zones_dict()
            if z_key not in zones or not isinstance(zones[z_key], dict):
                await interaction.followup.send(f"❌ ไม่พบ Zone `{zone_key.strip()}` ครับ", ephemeral=True)
                return
            zone_monsters = zones[z_key].get("monsters", [])
            if not isinstance(zone_monsters, list) or m_key not in zone_monsters:
                await interaction.followup.send(f"❌ มอนสเตอร์ `{m_key}` ไม่ได้อยู่ใน Zone `{z_key}` ครับ", ephemeral=True)
                return
            zones[z_key]["monsters"] = [m for m in zone_monsters if m != m_key]
            chances = zones[z_key].get("monster_spawn_chances", {})
            if isinstance(chances, dict):
                chances.pop(m_key, None)
                zones[z_key]["monster_spawn_chances"] = chances
            data._save_json("zones", zones)
            monsters = _get_monsters_dict()
            if m_key in monsters and isinstance(monsters[m_key], dict):
                m_zones = monsters[m_key].get("spawn_zones", [])
                if isinstance(m_zones, list):
                    monsters[m_key]["spawn_zones"] = [z for z in m_zones if z != z_key]
                    data._save_json("monsters", monsters)
            await interaction.followup.send(f"🗑️ นำมอนสเตอร์ `{m_key}` ออกจาก Zone `{z_key}` เรียบร้อยแล้วครับ", ephemeral=True)
        except Exception:
            log.exception("zone_remove_monster failed")
            await interaction.followup.send("❌ นำมอนสเตอร์ออกไม่สำเร็จ ดู error ในคอนโซลครับ", ephemeral=True)

    @app_commands.command(name="zone_add_item", description="เพิ่มไอเทมที่ดรอปจาก Zone พร้อมกำหนดจำนวนขั้นต่ำและสูงสุด")
    @app_commands.describe(
        zone_key="รหัสหรือชื่อ Zone",
        item_name="ชื่อไอเทมหรือวัตถุที่ดรอปจาก Zone นี้",
        min_qty="จำนวนขั้นต่ำที่ดรอป",
        max_qty="จำนวนสูงสุดที่ดรอป",
    )
    async def zone_add_item(
        self,
        interaction: discord.Interaction,
        zone_key: str,
        item_name: str,
        min_qty: int = 1,
        max_qty: int = 1,
    ):
        await interaction.response.defer()
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            i_key = item_name.strip()
            if not z_key or not i_key:
                await interaction.followup.send("❌ กรุณาระบุทั้งรหัส Zone และชื่อไอเทมครับ", ephemeral=True)
                return
            if min_qty < 1 or max_qty < min_qty:
                await interaction.followup.send(
                    "❌ จำนวนขั้นต่ำต้องอย่างน้อย 1 และจำนวนสูงสุดต้องไม่น้อยกว่าจำนวนขั้นต่ำครับ",
                    ephemeral=True,
                )
                return
            zones = _get_zones_dict()
            if z_key not in zones or not isinstance(zones[z_key], dict):
                await interaction.followup.send(
                    f"❌ ไม่พบ Zone `{zone_key.strip()}` กรุณาสร้าง Zone ก่อนด้วย `/zone_create` ครับ",
                    ephemeral=True,
                )
                return
            zone_items = zones[z_key].get("items", {})
            if not isinstance(zone_items, dict):
                zone_items = {}
            zone_items[i_key] = {"min_qty": int(min_qty), "max_qty": int(max_qty)}
            zones[z_key]["items"] = zone_items
            data._save_json("zones", zones)
            await interaction.followup.send(
                f"✅ เพิ่มไอเทมดรอป **{i_key}** (`{min_qty}-{max_qty}` ชิ้น) เข้า Zone **{zones[z_key].get('name', z_key)}** (`{z_key}`) แล้วครับ"
            )
        except Exception:
            log.exception("zone_add_item failed")
            await interaction.followup.send("❌ เพิ่มไอเทมไม่สำเร็จ ดู error ในคอนโซลครับ", ephemeral=True)

    @app_commands.command(name="zone_remove_item", description="ลบไอเทมที่ดรอปออกจาก Zone")
    @app_commands.describe(zone_key="รหัสหรือชื่อ Zone", item_name="ชื่อไอเทมที่ต้องการลบออกจาก Zone")
    async def zone_remove_item(self, interaction: discord.Interaction, zone_key: str, item_name: str):
        await interaction.response.defer(ephemeral=True)
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            i_key = item_name.strip()
            zones = _get_zones_dict()
            if z_key not in zones or not isinstance(zones[z_key], dict):
                await interaction.followup.send(f"❌ ไม่พบ Zone `{zone_key.strip()}` ครับ", ephemeral=True)
                return
            zone_items = zones[z_key].get("items", {})
            if not isinstance(zone_items, dict) or i_key not in zone_items:
                await interaction.followup.send(f"❌ ไม่พบไอเทม `{i_key}` ใน Zone `{z_key}` ครับ", ephemeral=True)
                return
            del zone_items[i_key]
            zones[z_key]["items"] = zone_items
            data._save_json("zones", zones)
            await interaction.followup.send(f"🗑️ ลบไอเทม **{i_key}** ออกจาก Zone `{z_key}` เรียบร้อยแล้วครับ", ephemeral=True)
        except Exception:
            log.exception("zone_remove_item failed")
            await interaction.followup.send("❌ ลบไอเทมไม่สำเร็จ ดู error ในคอนโซลครับ", ephemeral=True)

    @app_commands.command(name="zone_info", description="ดูข้อมูล Zone พร้อมรายชื่อมอนสเตอร์ที่เกิดและไอเทมที่ดรอปจากโซน")
    @app_commands.describe(zone_key="รหัสหรือชื่อ Zone ที่ต้องการดู")
    async def zone_info(self, interaction: discord.Interaction, zone_key: str):
        await interaction.response.defer()
        try:
            z_key = resolve_zone_key(zone_key) or zone_key.strip()
            zones = _get_zones_dict()
            z_data = zones.get(z_key)
            if not isinstance(z_data, dict):
                await interaction.followup.send(f"❌ ไม่พบ Zone `{zone_key.strip()}` ครับ", ephemeral=True)
                return

            monsters = _get_monsters_dict()
            z_monsters = z_data.get("monsters", [])
            if isinstance(z_monsters, list) and z_monsters:
                monster_lines = []
                for m_key in z_monsters:
                    m_info = monsters.get(m_key, {})
                    if isinstance(m_info, dict):
                        chances = z_data.get("monster_spawn_chances", {})
                        chance = chances.get(m_key, 100) if isinstance(chances, dict) else 100
                        monster_lines.append(
                            f"• **{m_info.get('name', m_key)}** (`{m_key}`) — Lv.{m_info.get('level', '?')} · `{chance}%`"
                        )
                    else:
                        monster_lines.append(f"• `{m_key}`")
                monsters_text = "\n".join(monster_lines)
            else:
                monsters_text = "ยังไม่มีมอนสเตอร์ใน Zone นี้"

            z_items = z_data.get("items", {})
            if isinstance(z_items, dict) and z_items:
                item_lines = []
                for i_name, info in z_items.items():
                    if isinstance(info, dict):
                        item_lines.append(f"• **{i_name}** — `{info.get('min_qty', 1)}-{info.get('max_qty', 1)}` ชิ้น")
                    else:
                        item_lines.append(f"• **{i_name}**")
                items_text = "\n".join(item_lines)
            else:
                items_text = "ยังไม่มีไอเทมดรอปประจำ Zone นี้"

            embed = discord.Embed(
                title=f"🗺️ {z_data.get('name', z_key)}",
                description=z_data.get("description", ""),
                color=discord.Color.green(),
            )
            embed.add_field(name="รหัส", value=f"`{z_key}`", inline=False)
            embed.add_field(
                name="ระดับแนะนำ",
                value=f"Lv. {z_data.get('min_level', 1)} - {z_data.get('max_level', 10)}",
                inline=False,
            )
            zone_channels = _zone_channel_ids(z_data)
            channels_text = "\n".join(f"• <#{channel_id}>" for channel_id in zone_channels) or "ยังไม่ได้ผูกห้อง"
            embed.add_field(name="ห้องที่ใช้ Zone", value=channels_text, inline=False)
            embed.add_field(name="มอนสเตอร์ที่เกิดใน Zone", value=monsters_text[:1024], inline=False)
            embed.add_field(name="ไอเทมที่ดรอปจาก Zone", value=items_text[:1024], inline=False)
            image = _valid_image_url(z_data.get("image"))
            if image:
                embed.set_thumbnail(url=image)
            await interaction.followup.send(embed=embed)
        except Exception:
            log.exception("zone_info failed")
            await interaction.followup.send("❌ ดูข้อมูลโซนไม่สำเร็จ ดู error ในคอนโซลครับ", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ZoneSpawnsCog(bot))
