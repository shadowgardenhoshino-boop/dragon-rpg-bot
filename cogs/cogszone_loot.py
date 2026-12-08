import random
from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data

OBJECTS_KEY = "world_objects"
PLAYERS_KEY = "players"

RARITY_BASE_WEIGHTS = {
    "common": 1.0,
    "uncommon": 0.65,
    "rare": 0.35,
    "epic": 0.15,
    "legendary": 0.05,
}

RARITY_LUCK_SCALING = {
    "common": 0.0,
    "uncommon": 0.015,
    "rare": 0.03,
    "epic": 0.05,
    "legendary": 0.08,
}


def _load_objects() -> dict:
    raw = data._load_json(OBJECTS_KEY, {})
    return raw if isinstance(raw, dict) else {}


def _load_players() -> dict:
    raw = data._load_json(PLAYERS_KEY, {})
    return raw if isinstance(raw, dict) else {}


def _save_players(players: dict) -> None:
    data._save_json(PLAYERS_KEY, players)


def _get_player_luck(player: dict) -> float:
    for key in ("luck", "LUCK", "luk", "LUK"):
        if key in player:
            try:
                return max(0.0, float(player[key]))
            except (TypeError, ValueError):
                pass

    for container_key in ("stats", "attributes", "base_stats"):
        sub = player.get(container_key)
        if isinstance(sub, dict):
            for key in ("luck", "LUCK", "luk", "LUK"):
                if key in sub:
                    try:
                        return max(0.0, float(sub[key]))
                    except (TypeError, ValueError):
                        pass
    return 0.0


def _get_player_zone(player: dict, explicit_zone: Optional[str]) -> Optional[str]:
    if explicit_zone and explicit_zone.strip():
        return explicit_zone.strip()
    for field in ("zone", "current_zone", "location"):
        val = player.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _add_item_to_inventory(player: dict, item_name: str, qty: int) -> None:
    if qty <= 0:
        return
    inv = player.setdefault("inventory", {})
    if isinstance(inv, dict):
        inv[item_name] = int(inv.get(item_name, 0)) + qty
    elif isinstance(inv, list):
        for entry in inv:
            if isinstance(entry, dict) and entry.get("name") == item_name:
                entry["qty"] = int(entry.get("qty", 0)) + qty
                return
        inv.append({"name": item_name, "qty": qty})


class ZoneLootLuckCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="zone_loot", description="ค้นหาและสุ่มดรอปไอเทมตาม Zone โดยอิงค่า LUCK ของผู้เล่น")
    @app_commands.describe(
        zone="ชื่อโซนที่ต้องการหาของ (ถ้าเว้นว่างจะใช้โซนปัจจุบันของผู้เล่น)",
        rolls="จำนวนครั้งที่สุ่มหาของ (1 - 5)",
    )
    async def zone_loot(
        self,
        interaction: discord.Interaction,
        zone: Optional[str] = None,
        rolls: int = 1,
    ):
        players = _load_players()
        uid = str(interaction.user.id)
        player = players.setdefault(uid, {"name": interaction.user.display_name, "inventory": {}, "luck": 0})

        target_zone = _get_player_zone(player, zone)
        if not target_zone:
            await interaction.response.send_message(
                "❌ กรุณาระบุชื่อ `zone` เช่น `/zone_loot zone:ป่าหมอก` ครับ",
                ephemeral=True,
            )
            return

        objs = _load_objects()
        zone_lower = target_zone.lower()
        pool = [
            o for o in objs.values()
            if isinstance(o, dict)
            and any(str(z).strip().lower() == zone_lower for z in o.get("zones", []))
        ]

        if not pool:
            await interaction.response.send_message(
                f"🗺️ โซน **{target_zone}** ยังไม่มีไอเทมที่ผูกไว้เลยครับ ใช้ `/obj_create` หรือ `/obj_zones` เพื่อเพิ่มก่อนได้",
                ephemeral=True,
            )
            return

        luck = _get_player_luck(player)
        # โอกาสได้ของแถม +1 ชิ้นจาก luck (สูงสุด 60%)
        bonus_chance = min(0.60, luck * 0.015)

        roll_count = min(5, max(1, int(rolls)))
        obtained: dict[str, int] = {}
        bonus_hits = 0

        for _ in range(roll_count):
            weights = []
            for item in pool:
                rarity = str(item.get("rarity", "common")).lower()
                base_w = RARITY_BASE_WEIGHTS.get(rarity, 0.5)
                luck_scale = RARITY_LUCK_SCALING.get(rarity, 0.02)
                luck_mult = 1.0 + (luck * luck_scale)

                zone_seed = sum(ord(c) for c in zone_lower + str(item.get("name", "")))
                zone_mod = 1.0 + ((zone_seed % 7) - 3) * 0.08
                weights.append(max(0.02, base_w * luck_mult * zone_mod))

            picked = random.choices(pool, weights=weights, k=1)[0]
            item_name = str(picked["name"])
            qty = random.randint(1, 2) if str(picked.get("rarity", "")).lower() == "common" else 1

            if bonus_chance > 0 and random.random() < bonus_chance:
                qty += 1
                bonus_hits += 1

            obtained[item_name] = obtained.get(item_name, 0) + qty
            _add_item_to_inventory(player, item_name, qty)

        _save_players(players)

        loot_lines = "\n".join(f"• **{name}** x{qty}" for name, qty in obtained.items())
        bonus_note = f"\n🍀 โชคช่วยเพิ่มของแถมให้ **{bonus_hits}** ครั้ง!" if bonus_hits > 0 else ""

        embed = discord.Embed(
            title=f"🎒 สำรวจโซน: {target_zone}",
            description=f"🍀 ค่า LUCK ของคุณ: `{luck:g}` | สุ่ม `{roll_count}` รอบ\n\n{loot_lines}{bonus_note}",
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ZoneLootLuckCog(bot))