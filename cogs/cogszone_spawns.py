import json
import os
import discord
from discord import app_commands
from discord.ext import commands
from data import get_all_admins
from ui_frame import make_frame


ZONES_FILE = "save_data/zones.json"


def load_zones() -> dict:
    if not os.path.exists(ZONES_FILE):
        return {}
    try:
        with open(ZONES_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_zones(zones: dict) -> None:
    with open(ZONES_FILE, "w", encoding="utf-8") as f:
        json.dump(zones, f, ensure_ascii=False, indent=2)


def get_zone_for_channel(channel_id: int) -> dict | None:
    zones = load_zones()
    return zones.get(str(channel_id))


class ZoneSpawnsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(
        name="set_zone",
        description="สร้างหรือแก้ไขพื้นที่เกิดมอนสเตอร์ของห้องแชท (เห็นเฉพาะคนสร้างใน Slash Command)",
    )
    @app_commands.describe(
        zone_name="ชื่อพื้นที่ เช่น ป่าแคนเดอร์เลีย, ถ้ำเงา, ซากวิหาร",
        monsters="รายชื่อมอนสเตอร์ คั่นด้วยจุลภาค , (เว้นว่างเพื่อสุ่มตามเลเวล)",
        channel="ห้องแชทที่ต้องการผูกหรือแก้ไขพื้นที่ (เว้นว่างคือห้องปัจจุบัน)",
    )
    async def set_zone(
        self,
        ctx: commands.Context,
        zone_name: str,
        monsters: str = "",
        channel: discord.TextChannel = None,
    ):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)

        if ctx.author.id not in get_all_admins():
            return await ctx.send(
                embed=make_frame(
                    "⛔ ไม่มีสิทธิ์ใช้งาน",
                    "คำสั่งนี้สำหรับแอดมินของบอทเท่านั้นครับ",
                    color=discord.Color.red(),
                ),
                ephemeral=is_slash,
            )

        target_channel = channel or ctx.channel
        mob_list = [m.strip() for m in monsters.split(",") if m.strip()]

        zones = load_zones()
        key = str(target_channel.id)
        is_update = key in zones

        zones[key] = {
            "zone_name": zone_name.strip()[:80],
            "monsters": mob_list,
        }
        save_zones(zones)

        mobs_display = ", ".join(f"`{m}`" for m in mob_list) if mob_list else "`สุ่มอัตโนมัติตามเลเวลผู้เล่น`"
        action_title = "✏️ แก้ไขพื้นที่เกิดมอนสเตอร์สำเร็จ!" if is_update else "🗺️ สร้างพื้นที่เกิดมอนสเตอร์สำเร็จ!"
        await ctx.send(
            embed=make_frame(
                title=action_title,
                description=(
                    f"• **ห้องแชท:** {target_channel.mention}\n"
                    f"• **ชื่อพื้นที่:** **{zone_name.strip()}**\n"
                    f"• **มอนสเตอร์ประจำพื้นที่:** {mobs_display}"
                ),
                footer="มองเห็นเฉพาะคุณ • ใช้ /set_zone ซ้ำเพื่อแก้ไขพื้นที่นี้ได้ตลอด",
                color=discord.Color.green(),
            ),
            ephemeral=is_slash,
        )

    @commands.hybrid_command(
        name="list_zones",
        description="ดูรายชื่อพื้นที่และมอนสเตอร์ที่ตั้งค่าไว้ทั้งหมด (เห็นเฉพาะคุณ)",
    )
    async def list_zones(self, ctx: commands.Context):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)

        if ctx.author.id not in get_all_admins():
            return await ctx.send(
                embed=make_frame(
                    "⛔ ไม่มีสิทธิ์ใช้งาน",
                    "คำสั่งนี้สำหรับแอดมินของบอทเท่านั้นครับ",
                    color=discord.Color.red(),
                ),
                ephemeral=is_slash,
            )

        zones = load_zones()
        if not zones:
            return await ctx.send(
                embed=make_frame(
                    "🗺️ ยังไม่มีการตั้งค่าพื้นที่",
                    "ยังไม่มีห้องไหนที่ผูกพื้นที่ไว้ครับ ใช้ `/set_zone` เพื่อสร้างพื้นที่แรกได้เลย",
                    color=discord.Color.blue(),
                ),
                ephemeral=is_slash,
            )

        lines = []
        for idx, (ch_id, info) in enumerate(zones.items(), start=1):
            ch = ctx.guild.get_channel(int(ch_id)) if ctx.guild and ch_id.isdigit() else None
            ch_label = ch.mention if ch else f"`ID: {ch_id}`"
            z_name = info.get("zone_name", "ไม่ระบุชื่อ")
            mobs = info.get("monsters", [])
            mobs_txt = ", ".join(f"`{m}`" for m in mobs) if mobs else "`สุ่มตามเลเวล`"
            lines.append(f"**{idx}.** {ch_label} — **{z_name}**\n   ↳ มอนสเตอร์: {mobs_txt}")

        await ctx.send(
            embed=make_frame(
                title="🗺️ รายการพื้นที่เกิดมอนสเตอร์ทั้งหมด",
                description="\n\n".join(lines),
                footer=f"ทั้งหมด {len(zones)} พื้นที่ • มองเห็นเฉพาะคุณ",
                color=discord.Color.purple(),
            ),
            ephemeral=is_slash,
        )

    @commands.hybrid_command(
        name="remove_zone",
        description="ยกเลิกการผูกพื้นที่ของห้องแชทที่ระบุ (เห็นเฉพาะคุณ)",
    )
    @app_commands.describe(
        channel="ห้องแชทที่ต้องการยกเลิกพื้นที่ (เว้นว่างคือห้องปัจจุบัน)"
    )
    async def remove_zone(self, ctx: commands.Context, channel: discord.TextChannel = None):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)

        if ctx.author.id not in get_all_admins():
            return await ctx.send(
                embed=make_frame(
                    "⛔ ไม่มีสิทธิ์ใช้งาน",
                    "คำสั่งนี้สำหรับแอดมินของบอทเท่านั้นครับ",
                    color=discord.Color.red(),
                ),
                ephemeral=is_slash,
            )

        target_channel = channel or ctx.channel
        zones = load_zones()
        key = str(target_channel.id)
        if key not in zones:
            return await ctx.send(
                embed=make_frame(
                    "ℹ️ ไม่พบพื้นที่ในห้องนี้",
                    f"ห้อง {target_channel.mention} ยังไม่ได้ตั้งค่าพื้นที่ไว้ครับ",
                    color=discord.Color.orange(),
                ),
                ephemeral=is_slash,
            )

        removed = zones.pop(key)
        save_zones(zones)
        await ctx.send(
            embed=make_frame(
                title="🗑️ ลบพื้นที่สำเร็จ",
                description=f"ยกเลิกพื้นที่ **{removed.get('zone_name', 'พื้นที่')}** ออกจาก {target_channel.mention} เรียบร้อยแล้วครับ",
                footer="มองเห็นเฉพาะคุณ",
                color=discord.Color.green(),
            ),
            ephemeral=is_slash,
        )

@app_commands.command(
        name="zone_add_item",
        description="เพิ่มไอเทมเข้าไปใน Zone พร้อมกำหนดจำนวนขั้นต่ำและสูงสุด",
    )
    @app_commands.describe(
        zone="ชื่อโซน เช่น ป่าหมอก, ถ้ำมังกร",
        item_name="ชื่อไอเทมหรือวัตถุที่ต้องการเพิ่มเข้าโซน",
        min_qty="จำนวนขั้นต่ำที่ดรอป",
        max_qty="จำนวนสูงสุดที่ดรอป",
    )
    async def zone_add_item(
        self,
        interaction: discord.Interaction,
        zone: str,
        item_name: str,
        min_qty: int = 1,
        max_qty: int = 1,
    ):
        zone_key = zone.strip()
        item_key = item_name.strip()

        if not zone_key or not item_key:
            await interaction.response.send_message(
                "❌ กรุณาระบุชื่อโซนและชื่อไอเทมให้ครบครับ",
                ephemeral=True,
            )
            return

        if min_qty < 1 or max_qty < min_qty:
            await interaction.response.send_message(
                "❌ จำนวนขั้นต่ำต้องอย่างน้อย 1 และจำนวนสูงสุดต้องไม่น้อยกว่าจำนวนขั้นต่ำครับ",
                ephemeral=True,
            )
            return

        zones = data._load_json("zones", {})
        if not isinstance(zones, dict):
            zones = {}

        zone_data = zones.get(zone_key, {})
        if not isinstance(zone_data, dict):
            zone_data = {}

        loot_table = zone_data.get("items", {})
        if not isinstance(loot_table, dict):
            loot_table = {}

        loot_table[item_key] = {
            "min_qty": int(min_qty),
            "max_qty": int(max_qty),
        }
        zone_data["items"] = loot_table
        zones[zone_key] = zone_data
        data._save_json("zones", zones)

        await interaction.response.send_message(
            f"✅ เพิ่ม **{item_key}** เข้าโซน **{zone_key}** แล้ว (จำนวน `{min_qty}-{max_qty}` ชิ้น)"
        )

    @app_commands.command(
        name="zone_remove_item",
        description="ลบไอเทมหรือวัตถุออกจากรายการของ Zone",
    )
    @app_commands.describe(
        zone="ชื่อโซน เช่น ป่าหมอก, ถ้ำมังกร",
        item_name="ชื่อไอเทมหรือวัตถุที่ต้องการลบออกจากโซน",
    )
    async def zone_remove_item(
        self,
        interaction: discord.Interaction,
        zone: str,
        item_name: str,
    ):
        zone_key = zone.strip()
        item_key = item_name.strip()

        if not zone_key or not item_key:
            await interaction.response.send_message(
                "❌ กรุณาระบุชื่อโซนและชื่อไอเทมให้ครบครับ",
                ephemeral=True,
            )
            return

        zones = data._load_json("zones", {})
        if not isinstance(zones, dict):
            zones = {}

        zone_data = zones.get(zone_key, {})
        if not isinstance(zone_data, dict):
            zone_data = {}

        loot_table = zone_data.get("items", {})
        if not isinstance(loot_table, dict) or item_key not in loot_table:
            await interaction.response.send_message(
                f"❌ ไม่พบ **{item_key}** ในโซน **{zone_key}** ครับ",
                ephemeral=True,
            )
            return

        del loot_table[item_key]
        zone_data["items"] = loot_table
        zones[zone_key] = zone_data
        data._save_json("zones", zones)

        objs = data._load_json("world_objects", {})
        if isinstance(objs, dict) and item_key in objs and isinstance(objs[item_key], dict):
            objs[item_key]["zones"] = [
                z for z in objs[item_key].get("zones", []) if z != zone_key
            ]
            data._save_json("world_objects", objs)

        await interaction.response.send_message(
            f"🗑️ ลบ **{item_key}** ออกจากโซน **{zone_key}** เรียบร้อยแล้วครับ"
        )

    @app_commands.command(
        name="zone_items",
        description="ดูรายการไอเทมหรือวัตถุทั้งหมดที่ตั้งค่าไว้ใน Zone นั้น",
    )
    @app_commands.describe(
        zone="ชื่อโซน เช่น ป่าหมอก, ถ้ำมังกร",
    )
    async def zone_items(
        self,
        interaction: discord.Interaction,
        zone: str,
    ):
        zone_key = zone.strip()

        if not zone_key:
            await interaction.response.send_message(
                "❌ กรุณาระบุชื่อโซนครับ",
                ephemeral=True,
            )
            return

        zones = data._load_json("zones", {})
        if not isinstance(zones, dict):
            zones = {}

        zone_data = zones.get(zone_key, {})
        if not isinstance(zone_data, dict):
            zone_data = {}

        loot_table = zone_data.get("items", {})
        if not isinstance(loot_table, dict) or not loot_table:
            await interaction.response.send_message(
                f"📭 โซน **{zone_key}** ยังไม่มีรายการไอเทม ใช้ `/zone_add_item` เพื่อเพิ่มได้เลยครับ",
                ephemeral=True,
            )
            return

        lines = []
        for item_name, info in loot_table.items():
            if isinstance(info, dict):
                min_qty = info.get("min_qty", 1)
                max_qty = info.get("max_qty", 1)
                lines.append(f"• **{item_name}** — จำนวน `{min_qty}-{max_qty}` ชิ้น")
            else:
                lines.append(f"• **{item_name}**")

        embed = discord.Embed(
            title=f"📦 ไอเทมในโซน: {zone_key}",
            description="\n".join(lines)[:4000],
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

async def setup(bot: commands.Bot):
    await bot.add_cog(ZoneSpawnsCog(bot))