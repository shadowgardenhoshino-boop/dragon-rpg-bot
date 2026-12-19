import logging
import random

import discord
from discord import app_commands
from discord.ext import commands

import data
from data import load_players, save_players

log = logging.getLogger(__name__)
MINE_CONFIG_FILE = "save_data/mine_config.json"
DEFAULT_MINE_LOOT = [
    {"key": "Iron Ore", "label": "Iron Ore", "chance": 55, "min_amount": 1, "max_amount": 1},
    {"key": "Magic Crystal", "label": "Magic Crystal", "chance": 15, "min_amount": 1, "max_amount": 1},
]


def _integer(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not verify admin access for mine configuration")
        return False


def _load_mine_config() -> dict:
    try:
        raw = data._load_json(MINE_CONFIG_FILE, {})
    except Exception:
        log.exception("Could not load mine configuration")
        return {}
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for guild_id, record in raw.items():
        if not isinstance(record, dict):
            continue
        try:
            parsed_guild_id = str(int(guild_id))
        except (TypeError, ValueError, OverflowError):
            continue
        channel_id = record.get("channel_id")
        try:
            channel_id = int(channel_id) if channel_id is not None else None
            if channel_id is not None and channel_id <= 0:
                channel_id = None
        except (TypeError, ValueError, OverflowError):
            channel_id = None

        loot_source = record.get("loot", DEFAULT_MINE_LOOT)
        loot = []
        if isinstance(loot_source, list):
            for entry in loot_source[:25]:
                if not isinstance(entry, dict):
                    continue
                key = str(entry.get("key") or "").strip()[:100]
                label = str(entry.get("label") or key).strip()[:100]
                chance = max(0, min(100, _integer(entry.get("chance"), -1)))
                minimum = _integer(entry.get("min_amount"), 0)
                maximum = _integer(entry.get("max_amount"), 0)
                if not key or not label or chance < 0 or minimum < 1 or maximum < minimum:
                    continue
                loot.append({"key": key, "label": label, "chance": chance, "min_amount": minimum, "max_amount": maximum})
        cleaned[parsed_guild_id] = {"channel_id": channel_id, "loot": loot}
    return cleaned


def _save_mine_config(config: dict) -> None:
    data._save_json(MINE_CONFIG_FILE, config)


def _resolve_catalog_item(query: str) -> tuple[str, str] | None:
    try:
        data.sync_items_with_custom()
    except Exception:
        log.exception("Could not sync item catalog before mine loot lookup")
    needle = query.strip().casefold()
    for key, info in data.ITEMS.items():
        if not isinstance(info, dict):
            continue
        label = str(info.get("label") or info.get("name") or key)
        if str(key).casefold() == needle or label.casefold() == needle:
            return str(key), label
    return None


def _add_inventory_item(player: dict, item_key: str, label: str, amount: int) -> None:
    """Add loot without discarding inventories stored in either supported shape."""
    inventory = player.get("inventory")
    aliases = {item_key.casefold(), label.casefold()}
    if isinstance(inventory, dict):
        stored_key = next((str(key) for key in inventory if str(key).casefold() in aliases), item_key)
        inventory[stored_key] = max(0, _integer(inventory.get(stored_key))) + amount
        return
    if isinstance(inventory, list):
        for entry in inventory:
            if not isinstance(entry, dict):
                continue
            entry_aliases = {
                str(entry.get("key") or "").casefold(),
                str(entry.get("item_key") or "").casefold(),
                str(entry.get("name") or "").casefold(),
            }
            if aliases.intersection(entry_aliases):
                entry["qty"] = max(0, _integer(entry.get("qty", entry.get("amount", 0)))) + amount
                return
        inventory.append({"key": item_key, "name": label, "qty": amount})
        return
    player["inventory"] = {item_key: amount}


class EconomyMinigameCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="gold_give", description="ผู้ดูแลเสกทองเพิ่มให้ตัวละครผู้เล่น")
    @app_commands.guild_only()
    @app_commands.describe(member="ผู้เล่นที่จะได้รับทอง", amount="จำนวนทองที่ต้องการเสก (1–1,000,000,000)")
    async def gold_give(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        amount: app_commands.Range[int, 1, 1_000_000_000],
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message(
                "❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลระบบเท่านั้นครับ", ephemeral=True
            )
            return
        if member.bot:
            await interaction.response.send_message(
                "❌ เลือกผู้เล่นที่ไม่ใช่บอทครับ", ephemeral=True
            )
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            players = load_players()
            if not isinstance(players, dict):
                raise TypeError("player storage is not a dictionary")
            player = players.get(str(member.id))
            if not isinstance(player, dict):
                await interaction.followup.send(
                    f"❌ **{member.display_name}** ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ",
                    ephemeral=True,
                )
                return

            old_gold = max(0, _integer(player.get("gold")))
            player["gold"] = old_gold + int(amount)
            save_players(players)
        except Exception:
            log.exception(
                "Admin gold grant failed: admin=%s recipient=%s amount=%s",
                interaction.user.id,
                member.id,
                amount,
            )
            await interaction.followup.send(
                "⚠️ เสกทองไม่สำเร็จ ระบบบันทึกข้อมูลขัดข้อง กรุณาลองใหม่ครับ",
                ephemeral=True,
            )
            return

        await interaction.followup.send(
            f"✅ เพิ่มทองให้ **{discord.utils.escape_markdown(member.display_name)}** แล้ว\n"
            f"💰 ได้รับ `{int(amount):,}` ทอง · ยอดใหม่ `{player['gold']:,}` ทอง",
            ephemeral=True,
        )

    @commands.hybrid_command(name="pay", description="โอนทองให้ผู้เล่นอื่น")
    @app_commands.describe(member="ผู้รับทอง", amount="จำนวนทอง")
    async def pay(self, ctx: commands.Context, member: discord.Member, amount: int):
        if member.bot or member.id == ctx.author.id or amount <= 0:
            return await ctx.send("ระบุผู้รับและจำนวนทองให้ถูกต้องครับ")

        players = load_players()
        sender_id, target_id = str(ctx.author.id), str(member.id)
        if sender_id not in players or target_id not in players:
            return await ctx.send("ทั้งผู้ส่งและผู้รับต้องสร้างตัวละครก่อนครับ")

        sender = players[sender_id]
        recipient = players[target_id]
        if not isinstance(sender, dict) or not isinstance(recipient, dict):
            return await ctx.send("ข้อมูลตัวละครไม่ถูกต้อง กรุณาแจ้งผู้ดูแลครับ")

        sender_gold = max(0, _integer(sender.get("gold")))
        if sender_gold < amount:
            return await ctx.send("ทองไม่พอโอนครับ")

        sender["gold"] = sender_gold - amount
        recipient["gold"] = max(0, _integer(recipient.get("gold"))) + amount
        save_players(players)
        await ctx.send(f"💸 โอน `{amount:,}` ทองให้ **{member.display_name}** สำเร็จ!")

    @commands.hybrid_command(name="mine", description="ขุดเหมืองหาทองและแร่เหล็ก")
    async def mine(self, ctx: commands.Context):
        if ctx.guild is None:
            return await ctx.send("ใช้ระบบเหมืองได้ภายในเซิร์ฟเวอร์เท่านั้นครับ")
        await ctx.defer()
        config = _load_mine_config()
        settings = config.get(str(ctx.guild.id))
        if not isinstance(settings, dict) or not settings.get("channel_id"):
            return await ctx.send("ผู้ดูแลยังไม่ได้ตั้งห้องขุดเหมือง ใช้ `/mine_channel_set` เพื่อตั้งค่าก่อนครับ")
        if int(ctx.channel.id) != int(settings["channel_id"]):
            return await ctx.send(f"ใช้คำสั่งขุดเหมืองได้ที่ <#{settings['channel_id']}> เท่านั้นครับ")

        try:
            players = load_players()
            if not isinstance(players, dict):
                raise TypeError("player storage is not a dictionary")
            uid = str(ctx.author.id)
            player = players.get(uid)
            if not isinstance(player, dict):
                return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

            found_gold = random.randint(25, 75)
            player["gold"] = max(0, _integer(player.get("gold"))) + found_gold
            found_items = []
            try:
                drop_bonus = max(0.0, min(500.0, float(data.get_luck_bonuses(player)[1])))
            except (AttributeError, IndexError, TypeError, ValueError):
                drop_bonus = 0.0
            for entry in settings.get("loot", []):
                if not isinstance(entry, dict):
                    continue
                base_chance = max(0, min(100, _integer(entry.get("chance"))))
                chance = min(100.0, base_chance * (1.0 + drop_bonus / 100.0))
                if random.random() * 100 >= chance:
                    continue
                item_key = str(entry.get("key") or "").strip()
                label = str(entry.get("label") or item_key).strip()
                if not item_key:
                    continue
                amount = random.randint(
                    max(1, _integer(entry.get("min_amount"), 1)),
                    max(1, _integer(entry.get("max_amount"), 1)),
                )
                _add_inventory_item(player, item_key, label, amount)
                found_items.append(f"**{discord.utils.escape_markdown(label)} ×{amount}**")

            save_players(players)
            message = f"⛏️ ขุดเหมืองได้ทอง `{found_gold}` ทอง"
            if drop_bonus:
                message += f"\n🍀 LUK เพิ่มโอกาสพบวัตถุดิบ `{drop_bonus:g}%`"
            if found_items:
                message += "\nพบ: " + " · ".join(found_items)
            elif not settings.get("loot"):
                message += "\nวันนี้ยังไม่พบวัตถุดิบเพิ่มเติม"
            await ctx.send(message)
        except Exception:
            log.exception("Mine command failed for user %s in guild %s", ctx.author.id, ctx.guild.id)
            await ctx.send("⚠️ ระบบเหมืองขัดข้องชั่วคราว ข้อมูลยังไม่ได้รับการยืนยัน กรุณาลองอีกครั้งครับ")

    @app_commands.command(name="mine_channel_set", description="ผู้ดูแลกำหนดห้องที่ใช้คำสั่งขุดเหมือง")
    @app_commands.describe(channel="ห้องที่อนุญาตให้ใช้ /mine")
    async def mine_channel_set(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        if interaction.guild_id is None or channel.guild.id != interaction.guild_id:
            return await interaction.response.send_message("เลือกห้องจากเซิร์ฟเวอร์นี้เท่านั้นครับ", ephemeral=True)
        config = _load_mine_config()
        settings = config.setdefault(str(interaction.guild_id), {"channel_id": None, "loot": [dict(item) for item in DEFAULT_MINE_LOOT]})
        settings["channel_id"] = channel.id
        try:
            _save_mine_config(config)
        except Exception:
            log.exception("Could not save mine channel for guild %s", interaction.guild_id)
            return await interaction.response.send_message("❌ บันทึกห้องเหมืองไม่สำเร็จ ลองใหม่อีกครั้งครับ", ephemeral=True)
        await interaction.response.send_message(f"✅ ตั้งห้องขุดเหมืองเป็น {channel.mention} แล้ว", ephemeral=True)

    @app_commands.command(name="mine_channel_show", description="ดูห้องที่ตั้งไว้สำหรับขุดเหมือง")
    async def mine_channel_show(self, interaction: discord.Interaction):
        if interaction.guild_id is None:
            return await interaction.response.send_message("ใช้คำสั่งนี้ในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
        settings = _load_mine_config().get(str(interaction.guild_id), {})
        channel_id = settings.get("channel_id") if isinstance(settings, dict) else None
        text = f"ห้องขุดเหมืองที่ตั้งไว้: <#{channel_id}>" if channel_id else "ยังไม่ได้ตั้งห้องขุดเหมือง ใช้ `/mine_channel_set` ครับ"
        await interaction.response.send_message(text, ephemeral=True)

    @app_commands.command(name="mine_loot_add", description="ผู้ดูแลเพิ่มหรือแก้ไอเทมที่ขุดพบได้")
    @app_commands.describe(item_key="เลือกไอเทมจากคลังระบบ", chance="โอกาสพบเป็นเปอร์เซ็นต์", min_amount="จำนวนต่ำสุด", max_amount="จำนวนสูงสุด")
    async def mine_loot_add(
        self,
        interaction: discord.Interaction,
        item_key: str,
        chance: app_commands.Range[int, 0, 100],
        min_amount: app_commands.Range[int, 1, 100] = 1,
        max_amount: app_commands.Range[int, 1, 100] = 1,
    ):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        if interaction.guild_id is None:
            return await interaction.response.send_message("ใช้คำสั่งนี้ในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
        if min_amount > max_amount:
            return await interaction.response.send_message("จำนวนต่ำสุดต้องไม่มากกว่าจำนวนสูงสุดครับ", ephemeral=True)
        resolved = _resolve_catalog_item(item_key)
        if not resolved:
            return await interaction.response.send_message("ไม่พบไอเทมนี้ในคลังระบบ เลือกจากรายการแนะนำของช่องไอเทมครับ", ephemeral=True)
        resolved_key, label = resolved
        config = _load_mine_config()
        settings = config.setdefault(str(interaction.guild_id), {"channel_id": None, "loot": [dict(item) for item in DEFAULT_MINE_LOOT]})
        loot = settings.setdefault("loot", [])
        existing = next((entry for entry in loot if str(entry.get("key", "")).casefold() == resolved_key.casefold()), None)
        record = {"key": resolved_key, "label": label, "chance": int(chance), "min_amount": int(min_amount), "max_amount": int(max_amount)}
        if existing:
            existing.update(record)
            action = "อัปเดต"
        else:
            if len(loot) >= 25:
                return await interaction.response.send_message("กำหนดของขุดได้สูงสุด 25 ชนิดครับ", ephemeral=True)
            loot.append(record)
            action = "เพิ่ม"
        try:
            _save_mine_config(config)
        except Exception:
            log.exception("Could not save mine loot for guild %s", interaction.guild_id)
            return await interaction.response.send_message("❌ บันทึกของดรอปไม่สำเร็จ ลองใหม่อีกครั้งครับ", ephemeral=True)
        await interaction.response.send_message(
            f"✅ {action} **{label}** ในตารางขุดเหมืองแล้ว · โอกาส `{chance}%` · จำนวน `{min_amount}–{max_amount}` ชิ้น",
            ephemeral=True,
        )

    @mine_loot_add.autocomplete("item_key")
    async def mine_loot_item_autocomplete(self, interaction: discord.Interaction, current: str):
        try:
            data.sync_items_with_custom()
        except Exception:
            log.exception("Could not sync item catalog for mine loot autocomplete")
        needle = current.strip().casefold()
        choices = []
        for key, info in data.ITEMS.items():
            if not isinstance(info, dict):
                continue
            label = str(info.get("label") or info.get("name") or key)
            if needle and needle not in str(key).casefold() and needle not in label.casefold():
                continue
            choices.append(app_commands.Choice(name=f"{label} ({key})"[:100], value=str(key)[:100]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(name="mine_loot_remove", description="ผู้ดูแลนำไอเทมออกจากตารางขุดเหมือง")
    @app_commands.describe(item_key="รหัสไอเทมที่ต้องการนำออก")
    async def mine_loot_remove(self, interaction: discord.Interaction, item_key: str):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        if interaction.guild_id is None:
            return await interaction.response.send_message("ใช้คำสั่งนี้ในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
        config = _load_mine_config()
        settings = config.get(str(interaction.guild_id))
        if not isinstance(settings, dict):
            return await interaction.response.send_message("เซิร์ฟเวอร์นี้ยังไม่มีการตั้งค่าของขุดครับ", ephemeral=True)
        loot = settings.get("loot", [])
        removed = [entry for entry in loot if str(entry.get("key", "")).casefold() == item_key.strip().casefold()]
        if not removed:
            return await interaction.response.send_message("ไม่พบไอเทมนี้ในตารางขุดครับ", ephemeral=True)
        settings["loot"] = [entry for entry in loot if str(entry.get("key", "")).casefold() != item_key.strip().casefold()]
        try:
            _save_mine_config(config)
        except Exception:
            log.exception("Could not remove mine loot for guild %s", interaction.guild_id)
            return await interaction.response.send_message("❌ บันทึกการลบไม่สำเร็จ ลองใหม่อีกครั้งครับ", ephemeral=True)
        await interaction.response.send_message(f"✅ นำ **{removed[0].get('label', item_key)}** ออกจากตารางขุดแล้ว", ephemeral=True)

    @app_commands.command(name="mine_loot_list", description="ผู้ดูแลดูไอเทมและโอกาสที่ขุดพบได้")
    async def mine_loot_list(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        if interaction.guild_id is None:
            return await interaction.response.send_message("ใช้คำสั่งนี้ในเซิร์ฟเวอร์เท่านั้นครับ", ephemeral=True)
        settings = _load_mine_config().get(str(interaction.guild_id), {})
        loot = settings.get("loot", []) if isinstance(settings, dict) else []
        embed = discord.Embed(title="⛏️ ตารางของที่ขุดพบ", color=discord.Color.dark_gold())
        if not loot:
            embed.description = "ไม่มีไอเทมในตารางขุด"
        else:
            embed.description = "\n".join(
                f"• **{entry['label']}** — `{entry['chance']}%` · `{entry['min_amount']}–{entry['max_amount']}` ชิ้น"
                for entry in loot[:25]
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @commands.hybrid_command(name="leaderboard", description="ดูอันดับผู้เล่นเลเวลสูงสุด 10 อันดับ")
    async def leaderboard(self, ctx: commands.Context):
        # Acknowledge slash interactions before reading and sorting the player store.
        await ctx.defer()
        try:
            players = load_players()
            ranked = []
            if isinstance(players, dict):
                for uid, player in players.items():
                    if not isinstance(player, dict):
                        continue
                    ranked.append((str(uid), player))

            if not ranked:
                return await ctx.send("ยังไม่มีข้อมูลผู้เล่นในระบบครับ")

            ranked.sort(
                key=lambda row: (
                    _integer(row[1].get("level"), 1),
                    _integer(row[1].get("xp")),
                    _integer(row[1].get("gold")),
                ),
                reverse=True,
            )
            lines = []
            for rank, (uid, player) in enumerate(ranked[:10], start=1):
                name = str(player.get("name") or player.get("rp_name") or f"ผู้เล่น {uid}")
                level = max(1, _integer(player.get("level"), 1))
                player_class = str(player.get("class") or "ไม่ระบุ")
                gold = max(0, _integer(player.get("gold")))
                lines.append(f"**{rank}. {discord.utils.escape_markdown(name)}** — Lv.{level} · {discord.utils.escape_markdown(player_class)} · 💰 {gold:,}")

            embed = discord.Embed(
                title="🏆 อันดับนักผจญภัย · Dragon RPG",
                description="\n".join(lines),
                color=discord.Color.purple(),
            )
            embed.set_footer(text="จัดอันดับตามเลเวล · XP · Gold")
            await ctx.send(embed=embed)
        except Exception:
            log.exception("Failed to build leaderboard")
            await ctx.send("⚠️ เปิดอันดับผู้เล่นไม่สำเร็จ กรุณาลองใหม่อีกครั้งครับ")


async def setup(bot: commands.Bot):
    await bot.add_cog(EconomyMinigameCog(bot))
