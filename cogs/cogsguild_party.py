import logging
import re
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
RANKS = [
    (0, "สมาชิกใหม่"),
    (100, "นักผจญภัย"),
    (300, "นักสำรวจ"),
    (600, "ผู้เชี่ยวชาญ"),
    (1000, "หัวกะทิ"),
    (1600, "ยอดฝีมือ"),
    (2500, "ตำนานกิลด์"),
]
VALID_ITEM_TYPES = {"weapon", "armor", "consumable", "material", "misc"}


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not check guild admin access")
        return False


def _find_guild(guilds: dict, name: str) -> tuple[Optional[str], Optional[dict]]:
    needle = str(name or "").strip().casefold()
    for key, value in guilds.items():
        if str(key).casefold() == needle and isinstance(value, dict):
            return str(key), value
    return None, None


def _guild_for_channel(guilds: dict, channel_id: int) -> tuple[Optional[str], Optional[dict]]:
    for key, value in guilds.items():
        if not isinstance(value, dict):
            continue
        try:
            if int(value.get("channel_id") or 0) == int(channel_id):
                _normalize_guild(value)
                return str(key), value
        except (TypeError, ValueError):
            # Ignore malformed legacy channel IDs instead of breaking every guild command.
            continue
    return None, None


def _normalize_guild(guild: dict) -> None:
    guild.setdefault("level", 1)
    guild.setdefault("bank", 0)
    guild.setdefault("members", [])
    guild.setdefault("applications", {})
    guild.setdefault("quests", {})
    guild.setdefault("member_progress", {})
    guild.setdefault("material_sell_prices", {})
    guild.setdefault("rank_points", 0)
    for uid in guild.get("members", []):
        guild["member_progress"].setdefault(str(uid), {"rank_points": 0, "completed_quests": []})


def _rank_for_points(points: int) -> str:
    rank = RANKS[0][1]
    for threshold, label in RANKS:
        if points >= threshold:
            rank = label
    return rank


def _resolve_item_key(query: Optional[str]) -> Optional[str]:
    if not query:
        return None
    data.sync_items_with_custom()
    needle = query.strip().casefold()
    for key, info in data.ITEMS.items():
        label = str(info.get("label", key)) if isinstance(info, dict) else str(key)
        if str(key).casefold() == needle or label.casefold() == needle:
            return str(key)
    return None


def _parse_requirements(raw: str) -> dict[str, int]:
    """Format: item_key:quantity, item_key:quantity"""
    requirements: dict[str, int] = {}
    if not raw or not raw.strip():
        raise ValueError("ต้องระบุไอเทมและจำนวน เช่น `wolf_fang:3, iron_ore:5`")
    for part in raw.split(","):
        if ":" not in part:
            raise ValueError(f"รูปแบบ `{part.strip()}` ไม่ถูกต้อง ใช้ `รหัสไอเทม:จำนวน`")
        raw_key, raw_amount = part.split(":", 1)
        key = _resolve_item_key(raw_key)
        if key is None:
            raise ValueError(f"ไม่พบไอเทม `{raw_key.strip()}` ในคลังไอเทม")
        try:
            amount = int(raw_amount.strip())
        except ValueError as error:
            raise ValueError(f"จำนวนของ `{raw_key.strip()}` ต้องเป็นจำนวนเต็ม") from error
        if amount < 1 or amount > 100000:
            raise ValueError("จำนวนไอเทมต้องอยู่ระหว่าง 1 ถึง 100,000")
        requirements[key] = requirements.get(key, 0) + amount
    return requirements


def _requirements_text(requirements: dict[str, int]) -> str:
    rows = []
    for key, amount in requirements.items():
        info = data.ITEMS.get(key, {})
        label = info.get("label", key) if isinstance(info, dict) else key
        rows.append(f"• **{label}** ×{amount}")
    return "\n".join(rows) or "ไม่มี"


def _guild_channel_check(ctx: commands.Context, guild: dict) -> bool:
    try:
        channel_id = int(guild.get("channel_id") or 0)
    except (TypeError, ValueError):
        return False
    if not channel_id:
        return False
    return int(getattr(ctx.channel, "id", 0)) == channel_id


async def _reply(ctx: commands.Context, content: Optional[str] = None, *, embed: Optional[discord.Embed] = None):
    kwargs = {}
    if content is not None:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    if ctx.interaction and ctx.interaction.response.is_done():
        return await ctx.followup.send(**kwargs)
    return await ctx.send(**kwargs)


def _quest_card(guild_key: str, quest_key: str, quest: dict, player: dict, uid: str) -> discord.Embed:
    requirements = quest.get("requirements", {})
    inventory = player.get("inventory", {})
    lines = []
    for item_key, required in requirements.items():
        info = data.ITEMS.get(item_key, {})
        label = info.get("label", item_key) if isinstance(info, dict) else item_key
        if isinstance(inventory, dict):
            have = int(inventory.get(item_key, 0))
        else:
            have = 0
            if isinstance(inventory, list):
                for entry in inventory:
                    if isinstance(entry, dict) and str(entry.get("key") or entry.get("item_key")) == str(item_key):
                        have += int(entry.get("qty", entry.get("amount", 0)))
        mark = "✅" if have >= int(required) else "▫️"
        lines.append(f"{mark} **{label}** · `{have:,}/{int(required):,}`")

    reward_parts = []
    reward_gold = max(0, int(quest.get("reward_gold", 0)))
    if reward_gold:
        reward_parts.append(f"🪙 {reward_gold:,} Gold")
    reward_xp = max(0, int(quest.get("reward_xp", 0)))
    if reward_xp:
        reward_parts.append(f"✨ {reward_xp:,} XP")
    reward_key = quest.get("reward_item_key")
    if reward_key:
        reward_info = data.ITEMS.get(reward_key, {})
        reward_label = reward_info.get("label", reward_key) if isinstance(reward_info, dict) else reward_key
        reward_parts.append(f"🎁 {reward_label} ×{max(1, int(quest.get('reward_item_amount', 1)))}")
    points = max(0, int(quest.get("rank_points", 0)))
    if points:
        reward_parts.append(f"🏅 แรงก์ +{points}")

    embed = discord.Embed(
        title=f"📜 {quest.get('title', quest_key)}",
        description=(quest.get("description") or "รวบรวมวัตถุดิบตามรายการเพื่อส่งเควส")[:1000],
        color=discord.Color.from_rgb(112, 78, 190),
    )
    embed.set_author(name=f"ภารกิจกิลด์ · {guild_key}")
    embed.add_field(name="🧺 วัตถุดิบที่ต้องส่ง", value="\n".join(lines) or "ไม่มีวัตถุดิบที่ต้องส่ง", inline=False)
    embed.add_field(name="🎖️ รางวัล", value="\n".join(reward_parts) or "ไม่มีรางวัล", inline=False)
    embed.set_footer(text=f"รหัสเควส: {quest_key} · กดปุ่มด้านล่างเพื่อส่งของและรับรางวัล")
    return embed


def _claim_quest_data(user_id: int, channel_id: int, quest_key: str) -> tuple[bool, str]:
    """Validate and complete a guild quest once, shared by slash command and buttons."""
    players = data.load_players()
    uid = str(user_id)
    player = players.get(uid)
    if not isinstance(player, dict) or not player.get("guild"):
        return False, "คุณยังไม่ได้สังกัดกิลด์ครับ"
    guilds = data.load_guilds()
    guild_key, guild = _find_guild(guilds, player["guild"])
    if not guild:
        return False, "ไม่พบกิลด์ครับ"
    _normalize_guild(guild)
    if int(guild.get("channel_id") or 0) != int(channel_id):
        return False, "ส่งเควสได้เฉพาะในห้องกิลด์ครับ"
    quest = guild["quests"].get(quest_key)
    if not isinstance(quest, dict) or not quest.get("active", True):
        return False, "ไม่พบเควสที่เปิดอยู่ครับ อาจถูกปิดไปแล้ว"

    progress = guild["member_progress"].setdefault(uid, {"rank_points": 0, "completed_quests": []})
    completed = progress.setdefault("completed_quests", [])
    if quest_key in completed:
        return False, "คุณรับรางวัลเควสนี้ไปแล้วครับ"
    inventory = player.setdefault("inventory", {})
    if not isinstance(inventory, (dict, list)):
        inventory = {}
        player["inventory"] = inventory

    requirements = quest.get("requirements", {})
    missing = []
    for item_key, required in requirements.items():
        if isinstance(inventory, dict):
            have = int(inventory.get(item_key, 0))
        else:
            have = sum(
                int(entry.get("qty", entry.get("amount", 0)))
                for entry in inventory
                if isinstance(entry, dict) and str(entry.get("key") or entry.get("item_key")) == str(item_key)
            )
        if have < int(required):
            info = data.ITEMS.get(item_key, {})
            label = info.get("label", item_key) if isinstance(info, dict) else item_key
            missing.append(f"• {label}: มี {have}/{int(required)}")
    if missing:
        return False, "ยังส่งของไม่ครบครับ:\n" + "\n".join(missing)

    for item_key, required in requirements.items():
        remaining = int(inventory.get(item_key, 0)) - int(required) if isinstance(inventory, dict) else 0
        if isinstance(inventory, dict):
            if remaining > 0:
                inventory[item_key] = remaining
            else:
                inventory.pop(item_key, None)
        else:
            need_remove = int(required)
            for entry in list(inventory):
                if not isinstance(entry, dict) or str(entry.get("key") or entry.get("item_key")) != str(item_key):
                    continue
                have = int(entry.get("qty", entry.get("amount", 0)))
                taken = min(have, need_remove)
                need_remove -= taken
                left = have - taken
                if left > 0:
                    entry["qty"] = left
                else:
                    inventory.remove(entry)
                if need_remove <= 0:
                    break

    reward_gold = max(0, int(quest.get("reward_gold", 0)))
    player["gold"] = int(player.get("gold", 0)) + reward_gold
    reward_xp = max(0, int(quest.get("reward_xp", 0)))
    if reward_xp:
        current_xp = max(0, int(player.get("xp", 0)))
        total_xp = max(0, int(player.get("total_xp", current_xp)))
        player["xp"] = current_xp + reward_xp
        player["total_xp"] = total_xp + reward_xp
    reward_item = quest.get("reward_item_key")
    reward_amount = max(0, int(quest.get("reward_item_amount", 0)))
    if reward_item and reward_amount:
        if isinstance(inventory, dict):
            inventory[reward_item] = int(inventory.get(reward_item, 0)) + reward_amount
        else:
            inventory.append({"key": reward_item, "qty": reward_amount})
    points = max(0, int(quest.get("rank_points", 0)))
    old_rank = _rank_for_points(int(progress.get("rank_points", 0)))
    progress["rank_points"] = int(progress.get("rank_points", 0)) + points
    progress["rank"] = _rank_for_points(progress["rank_points"])
    completed.append(quest_key)
    guild["rank_points"] = int(guild.get("rank_points", 0)) + points
    guild["level"] = 1 + int(guild["rank_points"]) // 1000
    data.save_players(players)
    data.save_guilds(guilds)

    reward_line = f"\n🎁 ได้รับ **{data.ITEMS.get(reward_item, {}).get('label', reward_item)}** ×{reward_amount}" if reward_item else ""
    rank_line = f"\n🏅 แรงก์สมาชิก: **{progress['rank']}** (+{points} คะแนน)"
    if progress["rank"] != old_rank:
        rank_line += " · เลื่อนแรงก์แล้ว!"
    xp_line = f" · ✨ {reward_xp:,} XP" if reward_xp else ""
    return True, f"✅ ส่งเควส **{quest.get('title', quest_key)}** สำเร็จ! ได้ {reward_gold:,} Gold{xp_line}{reward_line}{rank_line}"


class GuildQuestClaimView(discord.ui.View):
    def __init__(self, cog: "GuildPartyCog", quest_key: str, owner_id: int):
        super().__init__(timeout=180)
        self.cog = cog
        self.quest_key = quest_key
        self.owner_id = owner_id

    @discord.ui.button(label="ส่งวัตถุดิบและรับรางวัล", style=discord.ButtonStyle.success, emoji="🎁")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("เมนูนี้เป็นของผู้ที่เปิดรายการเท่านั้นครับ", ephemeral=True)
        if interaction.guild is None:
            return await interaction.response.send_message("ใช้ปุ่มนี้ได้ในเซิร์ฟเวอร์กิลด์เท่านั้นครับ", ephemeral=True)
        ok, message = _claim_quest_data(interaction.user.id, interaction.channel_id, self.quest_key)
        await interaction.response.send_message(message, ephemeral=True)
        if ok:
            button.disabled = True
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                log.warning("Could not disable completed guild quest button")


class GuildQuestSelect(discord.ui.Select):
    def __init__(self, cog: "GuildPartyCog", guild_key: str, active: list[tuple[str, dict]], owner_id: Optional[int]):
        self.cog = cog
        self.guild_key = guild_key
        self.owner_id = owner_id
        options = []
        for quest_key, quest in active[:25]:
            label = str(quest.get("title", quest_key))[:100]
            description = str(quest.get("description") or f"เควส {quest_key}").replace("\n", " ")[:100]
            options.append(discord.SelectOption(label=label or quest_key[:100], value=quest_key[:100], description=description or None, emoji="⚒️" if quest.get("type") == "weapon_order" else "📜"))
        super().__init__(placeholder="เลือกเควสเพื่อดูรายละเอียดและส่งของ…", min_values=1, max_values=1, options=options, custom_id=None)

    async def callback(self, interaction: discord.Interaction):
        if self.owner_id is not None and interaction.user.id != self.owner_id:
            return await interaction.response.send_message("เมนูนี้เป็นของผู้ที่เปิดรายการเท่านั้นครับ", ephemeral=True)
        quest_key = self.values[0]
        guilds = data.load_guilds()
        guild_key, guild = _guild_for_channel(guilds, interaction.channel_id)
        if not guild or guild_key != self.guild_key:
            return await interaction.response.send_message("ไม่พบข้อมูลกิลด์ของห้องนี้แล้วครับ", ephemeral=True)
        quest = guild.get("quests", {}).get(quest_key)
        players = data.load_players()
        player = players.get(str(interaction.user.id), {})
        if not isinstance(quest, dict) or not quest.get("active", True):
            return await interaction.response.send_message("เควสนี้ถูกปิดไปแล้วครับ", ephemeral=True)
        embed = _quest_card(guild_key, quest_key, quest, player if isinstance(player, dict) else {}, str(interaction.user.id))
        view = GuildQuestClaimView(self.cog, quest_key, interaction.user.id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class GuildQuestListView(discord.ui.View):
    def __init__(self, cog: "GuildPartyCog", guild_key: str, active: list[tuple[str, dict]], owner_id: Optional[int]):
        super().__init__(timeout=300)
        self.add_item(GuildQuestSelect(cog, guild_key, active, owner_id))


class GuildPartyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # Admin setup can run outside a guild channel. All member/quest commands below are channel-locked.
    @commands.hybrid_command(name="guild_create", description="ผู้ดูแลสร้างกิลด์และกำหนดห้องกิลด์")
    @app_commands.describe(guild_name="ชื่อกิลด์", channel="ห้องที่ใช้ทำกิจกรรมกิลด์")
    async def guild_create(self, ctx: commands.Context, guild_name: str, channel: discord.TextChannel):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        name = guild_name.strip()
        if not 2 <= len(name) <= 40:
            return await _reply(ctx, "ชื่อกิลด์ต้องมีความยาว 2–40 ตัวอักษรครับ")
        guilds = data.load_guilds()
        existing_key, _ = _find_guild(guilds, name)
        if existing_key:
            return await _reply(ctx, "มีกิลด์ชื่อนี้อยู่แล้วครับ")
        if _guild_for_channel(guilds, channel.id)[0]:
            return await _reply(ctx, "ห้องนี้ถูกกำหนดให้กิลด์อื่นแล้วครับ")

        guilds[name] = {
            "leader": str(ctx.author.id),
            "admin_id": str(ctx.author.id),
            "channel_id": channel.id,
            "level": 1,
            "rank_points": 0,
            "bank": 0,
            "members": [],
            "applications": {},
            "quests": {},
            "member_progress": {},
        }
        data.save_guilds(guilds)
        await _reply(ctx, f"🏰 สร้างกิลด์ **{name}** แล้ว\nห้องกิลด์: {channel.mention}\nผู้เล่นสมัครได้ด้วย `/guild_apply` ในห้องนี้")

    @commands.hybrid_command(name="guild_channel_set", description="ผู้ดูแลเปลี่ยนห้องประจำกิลด์")
    @app_commands.describe(guild_name="ชื่อกิลด์", channel="ห้องกิลด์ใหม่")
    async def guild_channel_set(self, ctx: commands.Context, guild_name: str, channel: discord.TextChannel):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        key, guild = _find_guild(guilds, guild_name)
        if not guild:
            return await _reply(ctx, "ไม่พบกิลด์นี้ครับ")
        owner, _ = _guild_for_channel(guilds, channel.id)
        if owner and owner != key:
            return await _reply(ctx, "ห้องนี้ถูกกำหนดให้กิลด์อื่นแล้วครับ")
        guild["channel_id"] = channel.id
        data.save_guilds(guilds)
        await _reply(ctx, f"✅ ตั้งห้องของกิลด์ **{key}** เป็น {channel.mention} แล้ว")

    @commands.hybrid_command(name="guild_apply", description="สมัครเข้าร่วมกิลด์")
    @app_commands.describe(guild_name="ชื่อกิลด์ที่ต้องการสมัคร", message="ข้อความแนะนำตัว (ไม่บังคับ)")
    async def guild_apply(self, ctx: commands.Context, guild_name: str, message: Optional[str] = None):
        players = data.load_players()
        uid = str(ctx.author.id)
        player = players.get(uid)
        if not isinstance(player, dict):
            return await _reply(ctx, "ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")
        if player.get("guild"):
            return await _reply(ctx, "คุณสังกัดกิลด์อยู่แล้วครับ ออกจากกิลด์เดิมก่อนสมัครใหม่")

        guilds = data.load_guilds()
        key, guild = _find_guild(guilds, guild_name)
        if not guild:
            return await _reply(ctx, "ไม่พบกิลด์นี้ครับ")
        _normalize_guild(guild)
        if not _guild_channel_check(ctx, guild):
            return await _reply(ctx, "สมัครได้เฉพาะในห้องของกิลด์นี้ครับ")
        if uid in guild["members"]:
            return await _reply(ctx, "คุณเป็นสมาชิกกิลด์นี้อยู่แล้วครับ")
        if uid in guild["applications"]:
            return await _reply(ctx, "คุณส่งใบสมัครกิลด์นี้ไปแล้ว รอผู้ดูแลตรวจสอบครับ")
        guild["applications"][uid] = {"message": (message or "").strip()[:500], "name": ctx.author.display_name}
        data.save_guilds(guilds)
        await _reply(ctx, f"📨 ส่งใบสมัครเข้ากิลด์ **{key}** แล้ว รอผู้ดูแลอนุมัติครับ")

    @commands.hybrid_command(name="guild_applications", description="ผู้ดูแลดูใบสมัครเข้ากิลด์")
    async def guild_applications(self, ctx: commands.Context):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะในห้องกิลด์ที่ตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        if not guild["applications"]:
            return await _reply(ctx, f"📭 กิลด์ **{key}** ยังไม่มีใบสมัครครับ")

        lines = []
        for uid, application in list(guild["applications"].items())[:20]:
            name = application.get("name", uid) if isinstance(application, dict) else uid
            message = application.get("message", "") if isinstance(application, dict) else str(application)
            lines.append(f"• **{name}** (`{uid}`)" + (f" — {message}" if message else ""))
        embed = discord.Embed(title=f"📨 ใบสมัครกิลด์: {key}", description="\n".join(lines), color=discord.Color.blurple())
        embed.set_footer(text="ใช้ /guild_approve หรือ /guild_reject กับผู้เล่นในรายการ")
        await _reply(ctx, embed=embed)

    @commands.hybrid_command(name="guild_approve", description="ผู้ดูแลอนุมัติสมาชิกกิลด์")
    @app_commands.describe(member="ผู้เล่นที่ต้องการรับเข้ากิลด์")
    async def guild_approve(self, ctx: commands.Context, member: discord.Member):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        players = data.load_players()
        uid = str(member.id)
        if uid not in players:
            return await _reply(ctx, "ผู้เล่นยังไม่มีตัวละครครับ")
        if players[uid].get("guild"):
            return await _reply(ctx, "ผู้เล่นนี้สังกัดกิลด์อื่นอยู่แล้วครับ")
        guilds = data.load_guilds()
        key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "ใช้คำสั่งนี้ได้เฉพาะในห้องกิลด์ที่ตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        if uid not in guild["applications"]:
            return await _reply(ctx, "ไม่พบใบสมัครของผู้เล่นนี้ครับ")

        guild["applications"].pop(uid, None)
        guild["members"].append(uid)
        guild["member_progress"][uid] = {"rank_points": 0, "completed_quests": []}
        players[uid]["guild"] = key
        data.save_players(players)
        data.save_guilds(guilds)
        await _reply(ctx, f"✅ รับ **{member.display_name}** เข้ากิลด์ **{key}** แล้ว")

    @commands.hybrid_command(name="guild_reject", description="ผู้ดูแลปฏิเสธใบสมัครกิลด์")
    @app_commands.describe(member="ผู้เล่นที่ต้องการปฏิเสธ")
    async def guild_reject(self, ctx: commands.Context, member: discord.Member):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "ใช้คำสั่งนี้ได้เฉพาะในห้องกิลด์ที่ตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        if guild["applications"].pop(str(member.id), None) is None:
            return await _reply(ctx, "ไม่พบใบสมัครของผู้เล่นนี้ครับ")
        data.save_guilds(guilds)
        await _reply(ctx, f"❎ ปฏิเสธใบสมัครของ **{member.display_name}** แล้ว")

    @commands.hybrid_command(name="guild_leave", description="ออกจากกิลด์ปัจจุบัน")
    async def guild_leave(self, ctx: commands.Context):
        players = data.load_players()
        uid = str(ctx.author.id)
        player = players.get(uid)
        if not isinstance(player, dict) or not player.get("guild"):
            return await _reply(ctx, "คุณยังไม่ได้อยู่ในกิลด์ครับ")
        guilds = data.load_guilds()
        key, guild = _find_guild(guilds, player["guild"])
        if not guild:
            player.pop("guild", None)
            data.save_players(players)
            return await _reply(ctx, "ล้างข้อมูลกิลด์เก่าจากตัวละครแล้วครับ")
        _normalize_guild(guild)
        if not _guild_channel_check(ctx, guild):
            return await _reply(ctx, "ออกจากกิลด์ได้เฉพาะในห้องกิลด์ครับ")
        if str(guild.get("leader")) == uid:
            return await _reply(ctx, "หัวหน้ากิลด์ไม่สามารถออกเองได้ ให้ผู้ดูแลจัดการกิลด์ก่อนครับ")
        guild["members"] = [member_id for member_id in guild["members"] if str(member_id) != uid]
        guild["member_progress"].pop(uid, None)
        player.pop("guild", None)
        data.save_players(players)
        data.save_guilds(guilds)
        await _reply(ctx, f"คุณออกจากกิลด์ **{key}** แล้วครับ")

    @commands.hybrid_command(name="guild_kick", description="ผู้ดูแลนำสมาชิกออกจากกิลด์")
    @app_commands.describe(member="สมาชิกที่ต้องการนำออก")
    async def guild_kick(self, ctx: commands.Context, member: discord.Member):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        players = data.load_players()
        uid = str(member.id)
        guilds = data.load_guilds()
        key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "ใช้คำสั่งนี้ได้เฉพาะในห้องกิลด์ที่ตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        if uid not in {str(member_id) for member_id in guild["members"]}:
            return await _reply(ctx, "ผู้เล่นนี้ไม่ได้เป็นสมาชิกกิลด์ครับ")
        guild["members"] = [member_id for member_id in guild["members"] if str(member_id) != uid]
        guild["member_progress"].pop(uid, None)
        if uid in players:
            players[uid].pop("guild", None)
            data.save_players(players)
        data.save_guilds(guilds)
        await _reply(ctx, f"🚪 นำ **{member.display_name}** ออกจากกิลด์ **{key}** แล้ว")

    @commands.hybrid_command(name="guild_info", description="ดูข้อมูลกิลด์และแรงก์สมาชิก")
    async def guild_info(self, ctx: commands.Context):
        players = data.load_players()
        uid = str(ctx.author.id)
        player = players.get(uid)
        if not isinstance(player, dict) or not player.get("guild"):
            return await _reply(ctx, "คุณยังไม่มีกิลด์ครับ")
        guilds = data.load_guilds()
        key, guild = _find_guild(guilds, player["guild"])
        if not guild:
            return await _reply(ctx, "ไม่พบข้อมูลกิลด์ของคุณครับ")
        _normalize_guild(guild)
        if not _guild_channel_check(ctx, guild):
            return await _reply(ctx, "ข้อมูลกิลด์ดูได้เฉพาะในห้องกิลด์ครับ")
        progress = guild["member_progress"].get(uid, {"rank_points": 0})
        member_points = int(progress.get("rank_points", 0))
        embed = discord.Embed(
            title=f"🏰 {key} · Lv.{guild['level']}",
            description=(
                f"สมาชิก **{len(guild['members'])} คน** · คะแนนกิลด์ **{guild['rank_points']:,}**\n"
                f"แรงก์ของคุณ: **{_rank_for_points(member_points)}** ({member_points} คะแนน)"
            ),
            color=discord.Color.blue(),
        )
        embed.add_field(name="💰 คลัง", value=f"{int(guild.get('bank', 0)):,} Gold", inline=True)
        embed.add_field(name="📜 เควสที่เปิด", value=str(sum(1 for q in guild["quests"].values() if q.get("active", True))), inline=True)
        embed.set_footer(text="ทำเควสกิลด์เพื่อเพิ่มคะแนนและแรงก์")
        await _reply(ctx, embed=embed)

    @commands.hybrid_command(name="guild_donate", description="บริจาคทองเข้าคลังกิลด์")
    @app_commands.describe(amount="จำนวนทองที่ต้องการบริจาค")
    async def guild_donate(self, ctx: commands.Context, amount: app_commands.Range[int, 1, 100000000]):
        players = data.load_players()
        uid = str(ctx.author.id)
        player = players.get(uid)
        if not isinstance(player, dict) or not player.get("guild"):
            return await _reply(ctx, "คุณยังไม่ได้สังกัดกิลด์ครับ")
        guilds = data.load_guilds()
        key, guild = _find_guild(guilds, player["guild"])
        if not guild:
            return await _reply(ctx, "ไม่พบกิลด์ครับ")
        _normalize_guild(guild)
        if not _guild_channel_check(ctx, guild):
            return await _reply(ctx, "บริจาคได้เฉพาะในห้องกิลด์ครับ")
        if int(player.get("gold", 0)) < amount:
            return await _reply(ctx, "ทองไม่พอครับ")
        player["gold"] = int(player.get("gold", 0)) - amount
        guild["bank"] = int(guild.get("bank", 0)) + amount
        data.save_players(players)
        data.save_guilds(guilds)
        await _reply(ctx, f"💎 บริจาค {amount:,} Gold เข้าคลังกิลด์ **{key}** แล้ว")

    @commands.hybrid_command(name="guild_quest_create", description="ผู้ดูแลสร้างเควสเก็บไอเทมเพื่อเพิ่มแรงก์กิลด์")
    @app_commands.describe(
        quest_key="รหัสเควส เช่น gather_herbs",
        title="ชื่อเควส",
        requirements="รายการที่ต้องเก็บ เช่น herb:5, wolf_fang:2",
        reward_gold="ทองรางวัล",
        reward_xp="EXP ที่ได้รับเมื่อส่งเควสสำเร็จ",
        reward_item_key="ไอเทมรางวัล (ไม่บังคับ)",
        reward_item_amount="จำนวนไอเทมรางวัล",
        rank_points="คะแนนแรงก์ที่สมาชิกได้รับ",
        description="รายละเอียดเควส",
    )
    async def guild_quest_create(
        self,
        ctx: commands.Context,
        quest_key: str,
        title: str,
        requirements: str,
        reward_gold: app_commands.Range[int, 0, 100000000] = 0,
        reward_xp: app_commands.Range[int, 0, 100000000] = 0,
        reward_item_key: Optional[str] = None,
        reward_item_amount: app_commands.Range[int, 1, 1000] = 1,
        rank_points: app_commands.Range[int, 0, 100000] = 100,
        description: Optional[str] = None,
    ):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        guild_key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "สร้างเควสได้เฉพาะในห้องกิลด์ที่ตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        quest_key = quest_key.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{2,40}", quest_key):
            return await _reply(ctx, "รหัสเควสใช้ a-z, 0-9, _ และ - ความยาว 2–40 ตัวครับ")
        if quest_key in guild["quests"]:
            return await _reply(ctx, "มีรหัสเควสนี้แล้วครับ")
        if not title.strip():
            return await _reply(ctx, "กรุณาใส่ชื่อเควสครับ")
        try:
            parsed = _parse_requirements(requirements)
        except ValueError as error:
            return await _reply(ctx, f"❌ {error}")
        reward_key = _resolve_item_key(reward_item_key) if reward_item_key else None
        if reward_item_key and not reward_key:
            return await _reply(ctx, "ไม่พบไอเทมรางวัลนี้ครับ")
        if reward_key:
            info = data.ITEMS.get(reward_key, {})
            if str(info.get("type", "misc")).lower() in {"weapon", "armor"}:
                return await _reply(ctx, "อาวุธ/เกราะต้องใช้ `/guild_weapon_quest_create` ครับ")

        guild["quests"][quest_key] = {
            "title": title.strip()[:100],
            "type": "collect",
            "description": (description or "").strip()[:1000],
            "requirements": parsed,
            "reward_gold": int(reward_gold),
            "reward_xp": int(reward_xp),
            "reward_item_key": reward_key,
            "reward_item_amount": int(reward_item_amount) if reward_key else 0,
            "rank_points": int(rank_points),
            "active": True,
        }
        data.save_guilds(guilds)
        await _reply(
            ctx,
            f"✅ สร้างเควส **{title.strip()}** ในกิลด์ **{guild_key}** แล้ว · "
            f"🪙 {int(reward_gold):,} Gold · ✨ {int(reward_xp):,} XP",
        )

    @commands.hybrid_command(name="guild_weapon_quest_create", description="ผู้ดูแลสร้างเควสสั่งทำอาวุธโดยกำหนดวัตถุดิบ")
    @app_commands.describe(
        quest_key="รหัสเควส",
        title="ชื่อเควสอาวุธ",
        weapon_key="รหัสอาวุธรางวัลจากระบบ create_weapon",
        requirements="วัตถุดิบที่ต้องส่ง เช่น iron_ore:10, wolf_fang:3",
        reward_xp="EXP ที่ได้รับเมื่อส่งเควสอาวุธสำเร็จ",
        rank_points="คะแนนแรงก์ที่สมาชิกได้รับ",
        description="รายละเอียดงานที่ต้องทำ",
    )
    async def guild_weapon_quest_create(
        self,
        ctx: commands.Context,
        quest_key: str,
        title: str,
        weapon_key: str,
        requirements: str,
        reward_xp: app_commands.Range[int, 0, 100000000] = 0,
        rank_points: app_commands.Range[int, 0, 100000] = 200,
        description: Optional[str] = None,
    ):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        guild_key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "สร้างเควสอาวุธได้เฉพาะในห้องกิลด์ที่ตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        quest_key = quest_key.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{2,40}", quest_key):
            return await _reply(ctx, "รหัสเควสใช้ a-z, 0-9, _ และ - ความยาว 2–40 ตัวครับ")
        if quest_key in guild["quests"]:
            return await _reply(ctx, "มีรหัสเควสนี้แล้วครับ")
        if not title.strip():
            return await _reply(ctx, "กรุณาใส่ชื่อเควสครับ")
        resolved_weapon = _resolve_item_key(weapon_key)
        weapon_info = data.ITEMS.get(resolved_weapon, {}) if resolved_weapon else {}
        if not isinstance(weapon_info, dict) or str(weapon_info.get("type", "")).lower() != "weapon":
            return await _reply(ctx, "ไม่พบอาวุธรางวัลนี้ ตรวจสอบรหัสจาก `/shop` หรือคลังอาวุธครับ")
        try:
            parsed = _parse_requirements(requirements)
        except ValueError as error:
            return await _reply(ctx, f"❌ {error}")

        guild["quests"][quest_key] = {
            "title": title.strip()[:100],
            "type": "weapon_order",
            "description": (description or "").strip()[:1000],
            "requirements": parsed,
            "reward_gold": 0,
            "reward_xp": int(reward_xp),
            "reward_item_key": resolved_weapon,
            "reward_item_amount": 1,
            "rank_points": int(rank_points),
            "active": True,
        }
        data.save_guilds(guilds)
        await _reply(
            ctx,
            f"⚒️ สร้างเควสสั่งทำ **{title.strip()}** รับอาวุธ **{weapon_info.get('label', resolved_weapon)}** แล้ว · "
            f"✨ {int(reward_xp):,} XP",
        )

    @commands.hybrid_command(name="guild_quest_delete", description="ผู้ดูแลปิดเควสกิลด์")
    @app_commands.describe(quest_key="รหัสเควสที่ต้องการปิด")
    async def guild_quest_delete(self, ctx: commands.Context, quest_key: str):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "ใช้คำสั่งนี้ได้เฉพาะในห้องกิลด์ครับ")
        _normalize_guild(guild)
        quest = guild["quests"].get(quest_key.strip())
        if not quest:
            return await _reply(ctx, "ไม่พบเควสนี้ครับ")
        quest["active"] = False
        data.save_guilds(guilds)
        await _reply(ctx, f"✅ ปิดเควส **{quest.get('title', quest_key)}** แล้ว")

    @commands.hybrid_command(name="guild_quests", description="ดูเควสกิลด์ที่เปิดอยู่")
    async def guild_quests(self, ctx: commands.Context):
        players = data.load_players()
        player = players.get(str(ctx.author.id), {})
        guild_name = player.get("guild") if isinstance(player, dict) else None
        if not guild_name:
            return await _reply(ctx, "สมัครเข้ากิลด์ก่อนดูเควสครับ")
        guilds = data.load_guilds()
        key, guild = _find_guild(guilds, guild_name)
        if not guild:
            return await _reply(ctx, "ไม่พบกิลด์ครับ")
        _normalize_guild(guild)
        if not _guild_channel_check(ctx, guild):
            return await _reply(ctx, "ดูเควสได้เฉพาะในห้องกิลด์ครับ")
        active = [(qk, q) for qk, q in guild["quests"].items() if isinstance(q, dict) and q.get("active", True)]
        if not active:
            return await _reply(ctx, "📭 ตอนนี้ยังไม่มีเควสกิลด์ครับ")
        progress = guild["member_progress"].get(str(ctx.author.id), {})
        completed = set(progress.get("completed_quests", []))
        quest_lines = []
        for quest_key, quest in active[:8]:
            state = "✅ รับรางวัลแล้ว" if quest_key in completed else "🟢 เปิดรับ"
            kind = "⚒️ สั่งทำอาวุธ" if quest.get("type") == "weapon_order" else "📦 รวบรวมวัตถุดิบ"
            quest_lines.append(f"{kind} **{quest.get('title', quest_key)}** · {state}")
        if len(active) > 8:
            quest_lines.append(f"…และอีก {len(active) - 8} เควส เลือกจากเมนูด้านล่าง")
        embed = discord.Embed(
            title=f"🏰 กระดานภารกิจกิลด์ · {key}",
            description=(
                "เลือกเควสจากเมนูเพื่อดูวัตถุดิบที่ต้องใช้ ความคืบหน้าของคุณ และรางวัล\n"
                "เมื่อของครบ กดปุ่ม **ส่งวัตถุดิบและรับรางวัล** ได้ทันที\n\n"
                + "\n".join(quest_lines)
            )[:4000],
            color=discord.Color.from_rgb(112, 78, 190),
        )
        embed.add_field(name="📜 เควสที่เปิดอยู่", value=f"{len(active)} รายการ", inline=True)
        embed.add_field(name="✅ เควสที่คุณรับรางวัลแล้ว", value=f"{len(completed)} รายการ", inline=True)
        embed.set_footer(text="เมนูเลือกเควสใช้ได้เฉพาะผู้ที่เปิดรายการนี้ · คำสั่งเดิม /guild_quest_claim ยังใช้ได้")
        view = GuildQuestListView(self, key, active, ctx.author.id if ctx.interaction else None)
        if ctx.interaction:
            if ctx.interaction.response.is_done():
                await ctx.followup.send(embed=embed, view=view, ephemeral=True)
            else:
                await ctx.interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        else:
            await ctx.send(embed=embed, view=view)

    @commands.hybrid_command(name="guild_material_price_set", description="ผู้ดูแลกำหนดราคารับซื้อวัตถุดิบของกิลด์")
    @app_commands.describe(item_name="ชื่อหรือรหัสวัตถุดิบ", price="ราคาที่กิลด์รับซื้อต่อชิ้น (0 = ปิดรับซื้อ)")
    async def guild_material_price_set(
        self,
        ctx: commands.Context,
        item_name: str,
        price: app_commands.Range[int, 0, 10000000],
    ):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        guild_key, guild = _guild_for_channel(guilds, getattr(ctx.channel, "id", 0))
        if not guild:
            return await _reply(ctx, "กำหนดราคาได้เฉพาะในห้องกิลด์ที่ผู้ดูแลตั้งค่าไว้ครับ")
        _normalize_guild(guild)

        key = _resolve_item_key(item_name)
        info = data.ITEMS.get(key, {}) if key else {}
        if not isinstance(info, dict):
            return await _reply(ctx, f"ไม่พบวัตถุดิบ `{item_name}` ครับ")
        item_type = str(info.get("type") or info.get("category") or "").strip().casefold()
        if item_type != "material":
            return await _reply(ctx, "กำหนดราคารับซื้อได้เฉพาะไอเทมประเภทวัตถุดิบครับ")

        prices = guild.get("material_sell_prices")
        if not isinstance(prices, dict):
            prices = {}
            guild["material_sell_prices"] = prices
        prices[key] = int(price)
        data.save_guilds(guilds)
        label = str(info.get("label") or info.get("name") or key)
        result = "ปิดรับซื้อ" if price == 0 else f"{price:,} Gold ต่อชิ้น"
        await _reply(ctx, f"✅ ตั้งราคารับซื้อ **{label}** ของกิลด์ **{guild_key}** เป็น {result} แล้ว")

    @commands.hybrid_command(name="guild_material_prices", description="ผู้ดูแลดูราคารับซื้อวัตถุดิบของกิลด์")
    async def guild_material_prices(self, ctx: commands.Context):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        guild_key, guild = _guild_for_channel(guilds, getattr(ctx.channel, "id", 0))
        if not guild:
            return await _reply(ctx, "ดูราคาได้เฉพาะในห้องกิลด์ที่ผู้ดูแลตั้งค่าไว้ครับ")
        _normalize_guild(guild)
        prices = guild.get("material_sell_prices", {})
        lines = []
        if isinstance(prices, dict):
            for key, value in list(prices.items())[:40]:
                info = data.ITEMS.get(key, {})
                label = info.get("label", key) if isinstance(info, dict) else key
                try:
                    amount = max(0, int(value))
                except (TypeError, ValueError, OverflowError):
                    amount = 0
                price_label = "ปิดรับซื้อ" if amount == 0 else f"{amount:,} Gold/ชิ้น"
                lines.append(f"• **{label}** — {price_label}")
        embed = discord.Embed(
            title=f"💰 ราคารับซื้อวัตถุดิบ · {guild_key}",
            description="\n".join(lines) or "ยังไม่มีราคาที่ผู้ดูแลกำหนด\nคำสั่งขายจะใช้ราคากลางของไอเทม (sell_price หรือครึ่งหนึ่งของราคาซื้อ)",
            color=discord.Color.gold(),
        )
        embed.set_footer(text="ใช้ /guild_material_price_set เพื่อเปลี่ยนราคา")
        await _reply(ctx, embed=embed)

    @commands.hybrid_command(name="guild_sell_material", description="ขายวัตถุดิบจากกระเป๋าที่ห้องกิลด์")
    @app_commands.describe(item_name="ชื่อหรือรหัสวัตถุดิบ", amount="จำนวนที่ต้องการขาย")
    async def guild_sell_material(
        self,
        ctx: commands.Context,
        item_name: str,
        amount: app_commands.Range[int, 1, 9999],
    ):
        """Sell only registered material items while in the member's guild channel."""
        uid = str(ctx.author.id)
        players = data.load_players()
        player = players.get(uid)
        if not isinstance(player, dict):
            return await _reply(ctx, "ยังไม่มีตัวละครครับ ใช้ `/start` ก่อน")

        guilds = data.load_guilds()
        guild_key, guild = _guild_for_channel(guilds, getattr(ctx.channel, "id", 0))
        if not guild:
            return await _reply(ctx, "ขายวัตถุดิบได้เฉพาะในห้องกิลด์ที่ผู้ดูแลกำหนดครับ")
        _normalize_guild(guild)
        if uid not in {str(member_id) for member_id in guild.get("members", [])}:
            return await _reply(ctx, "คุณต้องเป็นสมาชิกกิลด์นี้ก่อนจึงจะขายวัตถุดิบได้ครับ")
        if str(player.get("guild", "")).casefold() != guild_key.casefold():
            return await _reply(ctx, "ข้อมูลกิลด์ของตัวละครไม่ตรงกับห้องนี้ ติดต่อผู้ดูแลให้ตรวจสอบครับ")

        key = _resolve_item_key(item_name)
        info = data.ITEMS.get(key, {}) if key else {}
        if not isinstance(info, dict):
            return await _reply(ctx, f"ไม่พบวัตถุดิบ `{item_name}` ครับ")
        item_type = str(info.get("type") or info.get("category") or "").strip().casefold()
        if item_type != "material":
            return await _reply(ctx, "คำสั่งนี้ขายได้เฉพาะวัตถุดิบครับ")

        inventory = player.get("inventory")
        if isinstance(inventory, dict):
            label = str(info.get("label") or info.get("name") or key)
            aliases = {str(key).casefold(), label.casefold()}
            inventory_key = next((
                stored_key for stored_key in inventory
                if str(stored_key).casefold() in aliases
            ), None)
            if inventory_key is None:
                return await _reply(ctx, f"คุณไม่มี **{label}** ในกระเป๋าครับ")
            try:
                owned = max(0, int(inventory.get(inventory_key, 0)))
            except (TypeError, ValueError, OverflowError):
                owned = 0
            if owned < amount:
                return await _reply(ctx, f"มี **{label}** ไม่พอครับ (มี {owned} ชิ้น ต้องการขาย {amount} ชิ้น)")
        elif isinstance(inventory, list):
            label = str(info.get("label") or info.get("name") or key)
            aliases = {str(key).casefold(), label.casefold()}
            entry = next((
                value for value in inventory
                if isinstance(value, dict) and str(value.get("name", "")).casefold() in aliases
            ), None)
            if entry is None:
                return await _reply(ctx, f"คุณไม่มี **{label}** ในกระเป๋าครับ")
            try:
                owned = max(0, int(entry.get("qty", 0)))
            except (TypeError, ValueError, OverflowError):
                owned = 0
            if owned < amount:
                return await _reply(ctx, f"มี **{label}** ไม่พอครับ (มี {owned} ชิ้น ต้องการขาย {amount} ชิ้น)")
        else:
            return await _reply(ctx, "รูปแบบกระเป๋าใช้งานไม่ได้ กรุณาแจ้งผู้ดูแลครับ")

        configured_prices = guild.get("material_sell_prices", {})
        if isinstance(configured_prices, dict) and key in configured_prices:
            try:
                unit_price = max(0, int(configured_prices[key]))
            except (TypeError, ValueError, OverflowError):
                unit_price = 0
        else:
            try:
                unit_price = max(0, int(info.get("sell_price", 0)))
                if unit_price <= 0:
                    base_price = max(0, int(info.get("buy_price", info.get("price", 0))))
                    unit_price = base_price // 2
            except (TypeError, ValueError, OverflowError):
                unit_price = 0
        if unit_price <= 0:
            return await _reply(ctx, "วัตถุดิบนี้ยังไม่มีราคาขายหรือกิลด์ปิดรับซื้อครับ")

        remaining = owned - int(amount)
        if isinstance(inventory, dict):
            if remaining:
                inventory[inventory_key] = remaining
            else:
                inventory.pop(inventory_key, None)
        else:
            if remaining:
                entry["qty"] = remaining
            else:
                inventory.remove(entry)
        total = unit_price * int(amount)
        player["gold"] = max(0, int(player.get("gold", 0))) + total
        data.save_players(players)

        label = str(info.get("label") or info.get("name") or key)
        embed = discord.Embed(
            title="💰 ขายวัตถุดิบสำเร็จ",
            description=f"🏰 กิลด์ **{guild_key}**\nขาย **{label}** ×{amount}",
            color=discord.Color.green(),
        )
        embed.add_field(name="ราคาต่อชิ้น", value=f"{unit_price:,} Gold", inline=True)
        embed.add_field(name="ได้รับ", value=f"+{total:,} Gold", inline=True)
        embed.add_field(name="ยอด Gold", value=f"{player['gold']:,} Gold", inline=True)
        await _reply(ctx, embed=embed)

    @commands.hybrid_command(name="guild_quest_claim", description="ส่งวัตถุดิบเควสและรับรางวัล/แรงก์")
    @app_commands.describe(quest_key="รหัสเควสที่ทำสำเร็จแล้ว")
    async def guild_quest_claim(self, ctx: commands.Context, quest_key: str):
        ok, message = _claim_quest_data(ctx.author.id, ctx.channel.id, quest_key.strip())
        await _reply(ctx, message)

    @commands.hybrid_command(name="guild_info_admin", description="ผู้ดูแลดูรายชื่อสมาชิกและคะแนนกิลด์")
    async def guild_info_admin(self, ctx: commands.Context):
        if not _is_admin(ctx.author.id):
            return await _reply(ctx, "คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        guilds = data.load_guilds()
        key, guild = _guild_for_channel(guilds, ctx.channel.id)
        if not guild:
            return await _reply(ctx, "ใช้คำสั่งนี้ได้เฉพาะในห้องกิลด์ครับ")
        _normalize_guild(guild)
        players = data.load_players()
        lines = []
        for uid in guild["members"][:25]:
            member = players.get(str(uid), {})
            name = member.get("name", str(uid)) if isinstance(member, dict) else str(uid)
            progress = guild["member_progress"].get(str(uid), {})
            points = int(progress.get("rank_points", 0))
            lines.append(f"• **{name}** — {_rank_for_points(points)} ({points} คะแนน)")
        embed = discord.Embed(title=f"👥 สมาชิกกิลด์: {key}", description="\n".join(lines) or "ยังไม่มีสมาชิก", color=discord.Color.blurple())
        await _reply(ctx, embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(GuildPartyCog(bot))
