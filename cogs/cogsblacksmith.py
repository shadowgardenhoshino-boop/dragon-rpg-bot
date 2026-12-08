import logging
from typing import Optional
from urllib.parse import urlsplit
from urllib.parse import urlsplit
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
PAGE_SIZE = 10
CATEGORY_NAMES = {
    "consumable": "🧪 ของใช้",
    "material": "🪵 วัตถุดิบ",
    "quest": "📜 ภารกิจ",
    "misc": "📦 ทั่วไป",
    "weapon": "⚔️ อาวุธ",
    "armor": "🛡️ เกราะ",
}


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _valid_image_url(value) -> Optional[str]:
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return None
        _ = parsed.port
    except ValueError:
        return None
    return value


def _sync_shop_items() -> None:
    """Load the normal catalog, then adapt custom item records to the shop schema."""
    try:
        data.sync_items_with_custom()
    except Exception:
        log.exception("Could not sync custom shop items through data.sync_items_with_custom")

    try:
        custom_items = data._load_json("items", {})
        custom_items = data.load_custom_items()
        if not custom_items:
            legacy = data._load_json("items", {})
            if isinstance(legacy, dict) and legacy:
                custom_items = legacy
                data.save_custom_items(custom_items)
    except Exception:
        log.exception("Could not load custom items")
        custom_items = {}
    if not isinstance(custom_items, dict):
        return

    if not isinstance(getattr(data, "ITEMS", None), dict):
        data.ITEMS = {}
    for key, raw in custom_items.items():
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        item = dict(raw)
        image_value = item.get("image_url") or item.get("image") or ""
        item["image_url"] = image_value
        item["image"] = image_value
        label = str(item.get("label") or item.get("name") or key)
        desc = str(item.get("desc") or item.get("description") or "-")
        price = max(0, _int(item.get("buy_price", item.get("price", 0))))
        item.update({
            "label": label,
            "name": label,
            "desc": desc,
            "description": desc,
            "type": str(item.get("type") or item.get("category") or "misc"),
            "category": str(item.get("category") or item.get("type") or "misc"),
            "price": price,
            "buy_price": price,
            "sell_price": max(0, _int(item.get("sell_price", 0))),
            "heal_hp": max(0, _int(item.get("heal_hp", 0))),
            "heal_mp": max(0, _int(item.get("heal_mp", 0))),
        })
        data.ITEMS[str(key)] = item


def _shop_entries() -> list[tuple[str, dict]]:
    entries = []
    for key, raw in getattr(data, "ITEMS", {}).items():
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        price = max(0, _int(item.get("price", item.get("buy_price", 0))))
        item = dict(raw)
        category = str(item.get("type") or item.get("category") or "misc").lower()
        if category not in {"consumable", "material", "misc", "weapon", "armor"}:
            continue
        price = max(0, _int(item.get("price", item.get("buy_price", 0))))
        if price <= 0:
            continue
        item["price"] = price
        entries.append((str(key), item))
    entries.sort(key=lambda entry: (str(entry[1].get("type", "misc")), str(entry[1].get("label", entry[0])).lower()))
    return entries


def _item_image(key: str, info: dict) -> Optional[str]:
    direct = _valid_image_url(info.get("image"))
def _item_image(key: str, info: dict) -> tuple[Optional[discord.File], Optional[str]]:
    local_path = info.get("image_file")
    if local_path:
        try:
            path = Path(str(local_path))
            resolved = path.resolve()
            base = Path("weapon_images").resolve()
            if path.is_file() and base in resolved.parents:
                return discord.File(path, filename=path.name), f"attachment://{path.name}"
        except OSError:
            log.exception("Could not open local image for shop item %s", key)

    direct = _valid_image_url(info.get("image_url") or info.get("image"))
    if direct:
        return direct
        return None, direct
    try:
        return _valid_image_url(data.get_item_image(key))
        return None, _valid_image_url(data.get_item_image(key))
    except Exception:
        log.exception("Could not resolve image for shop item %s", key)
        return None


        return None, None
def _item_stats(info: dict) -> str:
    parts = []
    for key, label in (("atk_bonus", "ATK"), ("def_bonus", "DEF"),
                       ("heal_hp", "HP"), ("heal_mp", "MP")):
        amount = _int(info.get(key))
        if amount:
            parts.append(f"{label} +{amount}")
    weapon_skill = info.get("weapon_skill")
    if isinstance(weapon_skill, dict):
        skill_name = str(weapon_skill.get("name") or "สกิลอาวุธ")
        crit_bonus = _int(weapon_skill.get("crit_chance_bonus"))
        parts.append(f"✨ {skill_name} · โอกาสคริ +{crit_bonus}%")
    return " · ".join(parts) or str(info.get("desc", info.get("description", "ไอเทมในโลก RPG")))


def _build_item_embed(key: str, info: dict) -> discord.Embed:
def _build_item_embed(key: str, info: dict) -> tuple[discord.Embed, Optional[discord.File]]:
    label = str(info.get("label") or info.get("name") or key)
    category = str(info.get("type") or info.get("category") or "misc")
    rarity = str(info.get("rarity") or "Common")
    embed = discord.Embed(
        title=f"🛒 {label}",
        description=str(info.get("desc") or info.get("description") or "ไอเทมในโลก RPG")[:4000],
        color=discord.Color.gold(),
    )
    embed.add_field(name="หมวดหมู่", value=CATEGORY_NAMES.get(category, category.title()), inline=True)
    embed.add_field(name="ระดับ", value=rarity, inline=True)
    embed.add_field(name="ราคา", value=f"💰 {_int(info.get('price')):,} Gold", inline=True)
    stats = _item_stats(info)
    embed.add_field(name="ผล/ค่าสถานะ", value=stats[:1024], inline=False)
    recipe = info.get("recipe")
    if isinstance(recipe, dict) and recipe:
        embed.add_field(
            name="สูตรคราฟต์",
            value="\n".join(f"• {name} ×{qty}" for name, qty in recipe.items())[:1024],
            inline=False,
        )
    image = _item_image(key, info)
    if image:
        embed.set_thumbnail(url=image)
    embed.set_footer(text=f"รหัสไอเทม: {key} · ใช้ /buy เพื่อซื้อ")
    return embed
    file, image = _item_image(key, info)
    if image:
        embed.set_thumbnail(url=image)
    embed.set_footer(text=f"รหัสไอเทม: {key} · ใช้ /buy เพื่อซื้อ")
    return embed, file


class ShopView(discord.ui.View):
    def __init__(self, entries: list[tuple[str, dict]]):
        super().__init__(timeout=180)
        self.entries = entries
        self.page = 0
        self.total_pages = max(1, (len(entries) + PAGE_SIZE - 1) // PAGE_SIZE)
        self._sync()

    def _sync(self):
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1
        self.page_button.label = f"หน้า {self.page + 1}/{self.total_pages}"

    def build_embed(self) -> discord.Embed:
        start = self.page * PAGE_SIZE
        current = self.entries[start:start + PAGE_SIZE]
        embed = discord.Embed(
            title="🏪 ร้านค้านักผจญภัย",
            description="เลือกดูรายละเอียดด้วย `/shop item_name:<ชื่อหรือรหัส>` แล้วซื้อด้วย `/buy`\n\n"
                        + "\n".join(
                            f"**{info.get('label', info.get('name', key))}** — **{_int(info.get('price')):,} G**\n"
                            f"{CATEGORY_NAMES.get(str(info.get('type', 'misc')), str(info.get('type', 'misc')).title())} · {_item_stats(info)[:120]}"
                            for key, info in current
                        ),
            color=discord.Color.gold(),
        )
        embed.set_footer(text=f"แสดง {len(current)} จาก {len(self.entries)} รายการ · หน้า {self.page + 1}/{self.total_pages}")
        return embed

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="หน้า 1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def page_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(self.total_pages - 1, self.page + 1)
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class ShopGeneralCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="shop", description="เปิดร้านค้า ดูไอเทมและราคาพร้อมแบ่งหน้า")
    @app_commands.describe(item_name="ชื่อหรือรหัสไอเทม (เว้นว่างเพื่อเปิดรายการร้านค้า)")
    async def shop(self, interaction: discord.Interaction, item_name: Optional[str] = None):
        _sync_shop_items()
        entries = _shop_entries()
        if item_name:
            query = item_name.strip().casefold()
            found = next(
                ((key, info) for key, info in entries
                 if key.casefold() == query or str(info.get("label", info.get("name", key))).casefold() == query),
                None,
            )
            if not found:
                await interaction.response.send_message(f"ไม่พบไอเทม `{item_name}` ที่วางขายในร้านครับ", ephemeral=True)
                return
            embed, image_file = _build_item_embed(*found)
            kwargs = {"embed": embed}
            if image_file:
                kwargs["file"] = image_file
            await interaction.response.send_message(embed=_build_item_embed(*found))
            await interaction.response.send_message(**kwargs)
            return

        if not entries:
            await interaction.response.send_message("🏪 ตอนนี้ยังไม่มีไอเทมวางขายครับ", ephemeral=True)
            return
        view = ShopView(entries)
        await interaction.response.send_message(embed=view.build_embed(), view=view)

    @app_commands.command(name="buy", description="ซื้อไอเทมจากร้านค้า")
    @app_commands.describe(item_name="ชื่อหรือรหัสไอเทมที่ต้องการซื้อ", amount="จำนวนที่ต้องการซื้อ")
    async def buy(self, interaction: discord.Interaction, item_name: str, amount: app_commands.Range[int, 1, 99] = 1):
        _sync_shop_items()
        query = item_name.strip().casefold()
        matched = next(
            ((key, info) for key, info in _shop_entries()
             if key.casefold() == query or str(info.get("label", info.get("name", key))).casefold() == query),
            None,
        )
        if not matched:
            await interaction.response.send_message(f"ไม่พบไอเทม `{item_name}` ที่วางขายครับ", ephemeral=True)
            return

        key, info = matched
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)
        if not isinstance(player, dict):
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ ใช้ `/start` เพื่อสร้างก่อน", ephemeral=True)
            return

        unit_price = _int(info.get("price"))
        total_cost = unit_price * amount
        gold = max(0, _int(player.get("gold")))
        if gold < total_cost:
            await interaction.response.send_message(
                f"Gold ไม่พอครับ ต้องใช้ {total_cost:,}G แต่มี {gold:,}G", ephemeral=True
            )
            return

        inventory = player.setdefault("inventory", {})
        if not isinstance(inventory, dict):
            inventory = {}
            player["inventory"] = inventory
        player["gold"] = gold - total_cost
        inventory[key] = max(0, _int(inventory.get(key))) + amount
        data.save_players(players)

        embed = discord.Embed(
            title="✅ ซื้อไอเทมสำเร็จ",
            description=f"ได้รับ **{info.get('label', info.get('name', key))}** ×{amount}\nจ่าย **{total_cost:,} Gold** · คงเหลือ **{player['gold']:,} Gold**",
            color=discord.Color.green(),
        )
        image = _item_image(key, info)
        if image:
            embed.set_thumbnail(url=image)
        await interaction.response.send_message(embed=embed, ephemeral=True)
        image_file, image = _item_image(key, info)
        if image:
            embed.set_thumbnail(url=image)
        kwargs = {"embed": embed, "ephemeral": True}
        if image_file:
            kwargs["file"] = image_file
        await interaction.response.send_message(**kwargs)


async def setup(bot: commands.Bot):
    await bot.add_cog(ShopGeneralCog(bot))