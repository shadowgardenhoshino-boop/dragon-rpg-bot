import asyncio
import logging
import math
import random
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
OBJECTS_KEY = "world_objects"
MAX_EFFECTIVE_LUCK = 1000.0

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
    # Use the same canonical player store as character, battle, and inventory cogs.
    raw = data.load_players()
    return raw if isinstance(raw, dict) else {}


def _save_players(players: dict) -> None:
    data.save_players(players)


def _finite_nonnegative(value: object) -> Optional[float]:
    try:
        parsed = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(parsed):
        return None
    return max(0.0, parsed)


def _get_player_luck(player: dict) -> float:
    for key in ("luck", "LUCK", "luk", "LUK"):
        if key in player:
            value = _finite_nonnegative(player[key])
            if value is not None:
                return min(MAX_EFFECTIVE_LUCK, value)

    for container_key in ("stats", "attributes", "base_stats"):
        sub = player.get(container_key)
        if isinstance(sub, dict):
            for key in ("luck", "LUCK", "luk", "LUK"):
                if key in sub:
                    value = _finite_nonnegative(sub[key])
                    if value is not None:
                        return min(MAX_EFFECTIVE_LUCK, value)
    return 0.0


def _get_player_zone(player: dict, explicit_zone: Optional[str]) -> Optional[str]:
    if isinstance(explicit_zone, str) and explicit_zone.strip():
        return explicit_zone.strip()[:100]
    for field in ("zone", "current_zone", "location"):
        val = player.get(field)
        if isinstance(val, str) and val.strip():
            return val.strip()[:100]
    return None


def _zones_for_object(item: dict) -> list[str]:
    raw = item.get("zones", [])
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple, set)):
        return []
    return [zone.strip().casefold() for zone in raw if isinstance(zone, str) and zone.strip()]


def _object_name(key: object, item: dict) -> str:
    name = item.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()[:100]
    return str(key).strip()[:100] or "ไอเทมไม่ระบุชื่อ"


def _add_item_to_inventory(player: dict, item_name: str, qty: int) -> None:
    if qty <= 0:
        return
    inventory = player.get("inventory")
    if isinstance(inventory, dict):
        try:
            current = max(0, int(inventory.get(item_name, 0)))
        except (TypeError, ValueError, OverflowError):
            current = 0
        inventory[item_name] = current + qty
        return
    if isinstance(inventory, list):
        for entry in inventory:
            if isinstance(entry, dict) and str(entry.get("name", "")).casefold() == item_name.casefold():
                try:
                    current = max(0, int(entry.get("qty", 0)))
                except (TypeError, ValueError, OverflowError):
                    current = 0
                entry["qty"] = current + qty
                return
        inventory.append({"name": item_name, "qty": qty})
        return
    # Repair an invalid legacy inventory container without touching unrelated player fields.
    player["inventory"] = {item_name: qty}


class ZoneLootLuckCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._players_lock = asyncio.Lock()

    @app_commands.command(name="zone_loot", description="ค้นหาและสุ่มไอเทมตามโซน โดยใช้ค่า LUCK ของตัวละคร")
    @app_commands.describe(
        zone="ชื่อโซน (ไม่ใส่จะใช้โซนปัจจุบันของตัวละคร)",
        rolls="จำนวนรอบที่ค้นหา (1–5)",
    )
    async def zone_loot(
        self,
        interaction: discord.Interaction,
        zone: Optional[app_commands.Range[str, 1, 100]] = None,
        rolls: app_commands.Range[int, 1, 5] = 1,
    ):
        uid = str(interaction.user.id)
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self._players_lock:
            try:
                players = _load_players()
            except Exception:
                log.exception("Could not load player data for zone loot")
                await interaction.followup.send("โหลดข้อมูลตัวละครไม่สำเร็จ ลองใหม่อีกครั้งครับ", ephemeral=True)
                return
            player = players.get(uid)
            if not isinstance(player, dict):
                await interaction.followup.send(
                    "ยังไม่มีตัวละครครับ ใช้ `/start` เพื่อสร้างตัวละครก่อนค้นหาไอเทม",
                    ephemeral=True,
                )
                return

            target_zone = _get_player_zone(player, zone)
            if not target_zone:
                await interaction.followup.send(
                    "กรุณาระบุชื่อ `zone` เช่น `/zone_loot zone:ป่าหมอก` หรือกำหนดโซนในตัวละครก่อนครับ",
                    ephemeral=True,
                )
                return

            zone_key = target_zone.casefold()
            try:
                objects = _load_objects()
            except Exception:
                log.exception("Could not load object data for zone loot")
                await interaction.followup.send("โหลดข้อมูลไอเทมไม่สำเร็จ ลองใหม่อีกครั้งครับ", ephemeral=True)
                return
            pool = []
            for key, raw in objects.items():
                if not isinstance(raw, dict) or zone_key not in _zones_for_object(raw):
                    continue
                pool.append((key, raw, _object_name(key, raw)))

            if not pool:
                await interaction.followup.send(
                    f"🗺️ โซน **{discord.utils.escape_markdown(target_zone)}** ยังไม่มีไอเทมที่ผูกไว้ "
                    "ผู้ดูแลเพิ่มได้ด้วย `/obj_create` หรือ `/obj_zones` ครับ",
                    ephemeral=True,
                )
                return

            luck = _get_player_luck(player)
            bonus_chance = min(0.60, luck * 0.015)
            roll_count = int(rolls)
            obtained: dict[str, int] = {}
            bonus_hits = 0

            try:
                for _ in range(roll_count):
                    weights = []
                    for key, item, name in pool:
                        rarity = str(item.get("rarity") or "common").strip().casefold()
                        base_weight = RARITY_BASE_WEIGHTS.get(rarity, 0.5)
                        luck_scale = RARITY_LUCK_SCALING.get(rarity, 0.02)
                        luck_multiplier = 1.0 + luck * luck_scale
                        zone_seed = sum(ord(char) for char in zone_key + name.casefold() + str(key))
                        zone_modifier = 1.0 + ((zone_seed % 7) - 3) * 0.08
                        weights.append(max(0.02, base_weight * luck_multiplier * zone_modifier))

                    picked_index = random.choices(range(len(pool)), weights=weights, k=1)[0]
                    _, picked, item_name = pool[picked_index]
                    rarity = str(picked.get("rarity") or "common").strip().casefold()
                    qty = random.randint(1, 2) if rarity == "common" else 1
                    if bonus_chance > 0 and random.random() < bonus_chance:
                        qty += 1
                        bonus_hits += 1
                    obtained[item_name] = obtained.get(item_name, 0) + qty
                    _add_item_to_inventory(player, item_name, qty)

                _save_players(players)
            except Exception:
                log.exception("Zone loot failed for player %s in zone %s", uid, target_zone)
                await interaction.followup.send(
                    "สุ่มหรือบันทึกไอเทมไม่สำเร็จครับ ยังไม่ยืนยันว่าได้รับของ ลองใหม่อีกครั้ง",
                    ephemeral=True,
                )
                return

        loot_lines = "\n".join(
            f"• **{discord.utils.escape_markdown(name)}** ×{qty}"
            for name, qty in obtained.items()
        )
        bonus_note = f"\n🍀 LUCK ช่วยเพิ่มของแถม **{bonus_hits}** ครั้ง" if bonus_hits else ""
        embed = discord.Embed(
            title=f"🎒 ค้นหาในโซน: {discord.utils.escape_markdown(target_zone)}",
            description=(
                f"🍀 LUCK: `{luck:g}` · ค้นหา `{roll_count}` รอบ\n\n"
                f"{loot_lines}{bonus_note}"
            ),
            color=discord.Color.gold(),
        )
        await interaction.followup.send(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ZoneLootLuckCog(bot))
