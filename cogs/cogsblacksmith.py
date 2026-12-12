import asyncio
import logging
from typing import Optional
from urllib.parse import urlsplit
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
PAGE_SIZE = 10
CATEGORY_NAMES = {
    "weapon": "⚔️ อาวุธ",
    "armor": "🛡️ เกราะ",
}


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not check blacksmith shop admin access")
        return False


def _find_custom_weapon(items: dict, query: str) -> Optional[tuple[str, dict]]:
    query = query.strip().casefold()
    if not query:
        return None
    for key, item in items.items():
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or item.get("category") or "").casefold() != "weapon":
            continue
        label = str(item.get("label") or item.get("name") or key)
        if str(key).casefold() == query or label.casefold() == query:
            return str(key), item
    return None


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
        item_category = str(item.get("type") or item.get("category") or "").strip().lower()
        if item_category not in {"weapon", "armor"}:
            continue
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
            "type": item_category,
            "category": item_category,
            "price": price,
            "buy_price": price,
            "sell_price": max(0, _int(item.get("sell_price", 0))),
            "blacksmith_shop_enabled": bool(item.get("blacksmith_shop_enabled", True)),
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
        category = str(item.get("type") or item.get("category") or "").lower()
        if category not in {"weapon", "armor"}:
            continue
        if item.get("blacksmith_shop_enabled", True) is False:
            continue
        price = max(0, _int(item.get("price", item.get("buy_price", 0))))
        if price <= 0:
            continue
        item["price"] = price
        entries.append((str(key), item))
    entries.sort(key=lambda entry: (str(entry[1].get("type", "weapon")), str(entry[1].get("label", entry[0])).lower()))
    return entries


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
        return None, direct
    try:
        return None, _valid_image_url(data.get_item_image(key))
    except Exception:
        log.exception("Could not resolve image for shop item %s", key)
        return None, None
def _item_stats(info: dict) -> str:
    parts = []
    for key, label in (("atk_bonus", "ATK"), ("def_bonus", "DEF"),
                       ("heal_hp", "HP"), ("heal_mp", "MP")):
        amount = _int(info.get(key))
        if amount:
            parts.append(f"{label} +{amount}")
    weapon_skills = info.get("weapon_skills")
    if not isinstance(weapon_skills, list) or not weapon_skills:
        legacy = info.get("weapon_skill")
        weapon_skills = [legacy] if isinstance(legacy, dict) else []
    for skill in weapon_skills[:3]:
        if isinstance(skill, dict):
            skill_name = str(skill.get("name") or "สกิลอาวุธ")
            crit_bonus = _int(skill.get("crit_chance_bonus"))
            parts.append(f"✨ {skill_name} · ×{skill.get('multiplier', 1.5)} · คริ +{crit_bonus}%")
    if len(weapon_skills) > 3:
        parts.append(f"และอีก {len(weapon_skills) - 3} สกิล")
    return " · ".join(parts) or str(info.get("desc", info.get("description", "ไอเทมในโลก RPG")))


def _build_item_embed(key: str, info: dict) -> tuple[discord.Embed, Optional[discord.File]]:
    label = str(info.get("label") or info.get("name") or key)
    category = str(info.get("type") or info.get("category") or "weapon")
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
    file, image = _item_image(key, info)
    if image:
        embed.set_thumbnail(url=image)
    embed.set_footer(text=f"รหัสไอเทม: {key} · ใช้ /blacksmith_buy เพื่อซื้อ")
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
            title="⚒️ ร้านช่างตีเหล็ก",
            description="ดูรายละเอียดด้วย `/blacksmith_shop item_name:<ชื่อหรือรหัส>` แล้วซื้อด้วย `/blacksmith_buy`\n\n"
                        + "\n".join(
                            f"**{info.get('label', info.get('name', key))}** — **{_int(info.get('price')):,} G**\n"
                            f"{CATEGORY_NAMES.get(str(info.get('type', 'weapon')), str(info.get('type', 'weapon')).title())} · {_item_stats(info)[:120]}"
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


class BlacksmithCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._economy_lock = asyncio.Lock()

    @app_commands.command(name="blacksmith_shop", description="เปิดร้านช่างตีเหล็ก ดูเฉพาะอาวุธและเกราะ")
    @app_commands.describe(item_name="ชื่อหรือรหัสอาวุธ/เกราะ (เว้นว่างเพื่อดูรายการทั้งหมด)")
    async def blacksmith_shop(self, interaction: discord.Interaction, item_name: Optional[str] = None):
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
                return await interaction.response.send_message("ไม่พบอาวุธหรือเกราะชื่อนี้ในร้านช่างตีเหล็กครับ", ephemeral=True)
            embed, image_file = _build_item_embed(*found)
            kwargs = {"embed": embed}
            if image_file:
                kwargs["file"] = image_file
            return await interaction.response.send_message(**kwargs, ephemeral=True)

        if not entries:
            return await interaction.response.send_message("ตอนนี้ยังไม่มีอาวุธหรือเกราะวางขายครับ", ephemeral=True)
        view = ShopView(entries)
        await interaction.response.send_message(embed=view.build_embed(), view=view, ephemeral=True)

    @app_commands.command(name="blacksmith_buy", description="ซื้ออาวุธหรือเกราะจากร้านช่างตีเหล็ก")
    @app_commands.describe(item_name="ชื่อหรือรหัสอาวุธ/เกราะ", amount="จำนวนที่ต้องการซื้อ")
    async def blacksmith_buy(
        self,
        interaction: discord.Interaction,
        item_name: str,
        amount: app_commands.Range[int, 1, 99] = 1,
    ):
        async with self._economy_lock:
            _sync_shop_items()
            query = item_name.strip().casefold()
            matched = next(
                ((key, info) for key, info in _shop_entries()
                 if key.casefold() == query or str(info.get("label", info.get("name", key))).casefold() == query),
                None,
            )
            if not matched:
                return await interaction.response.send_message("ร้านช่างตีเหล็กขายเฉพาะอาวุธและเกราะครับ", ephemeral=True)

            key, info = matched
            players = data.load_players()
            uid = str(interaction.user.id)
            player = players.get(uid)
            if not isinstance(player, dict):
                return await interaction.response.send_message("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ", ephemeral=True)

            unit_price = max(0, _int(info.get("price")))
            total_cost = unit_price * amount
            gold = max(0, _int(player.get("gold")))
            if gold < total_cost:
                return await interaction.response.send_message(
                    f"Gold ไม่พอครับ ต้องใช้ {total_cost:,} Gold แต่คุณมี {gold:,} Gold", ephemeral=True
                )
            inventory = player.setdefault("inventory", {})
            if not isinstance(inventory, dict):
                inventory = {}
                player["inventory"] = inventory
            player["gold"] = gold - total_cost
            inventory[key] = max(0, _int(inventory.get(key))) + amount
            try:
                data.save_players(players)
            except Exception:
                log.exception("Could not save blacksmith purchase for player %s", uid)
                return await interaction.response.send_message("บันทึกการซื้อไม่สำเร็จ กรุณาตรวจ Gold กับคลังก่อนลองใหม่ครับ", ephemeral=True)

        embed = discord.Embed(
            title="✅ ซื้อจากช่างตีเหล็กสำเร็จ",
            description=f"ได้รับ **{info.get('label', info.get('name', key))}** ×{amount}\nจ่าย **{total_cost:,} Gold** · คงเหลือ **{player['gold']:,} Gold**",
            color=discord.Color.green(),
        )
        image_file, image_url = _item_image(key, info)
        if image_url:
            embed.set_thumbnail(url=image_url)
        kwargs = {"embed": embed, "ephemeral": True}
        if image_file:
            kwargs["file"] = image_file
        await interaction.response.send_message(**kwargs)

    @app_commands.command(name="blacksmith_shop_add", description="ผู้ดูแลเพิ่มอาวุธสร้างเองเข้าร้านช่างตีเหล็ก")
    @app_commands.describe(item_key="รหัส/ชื่ออาวุธที่สร้างไว้", price="ราคาขายในร้าน (Gold)")
    async def blacksmith_shop_add(
        self,
        interaction: discord.Interaction,
        item_key: str,
        price: app_commands.Range[int, 1, 100000000],
    ):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                raise TypeError("custom items data is not a dictionary")
            found = _find_custom_weapon(custom_items, item_key)
            if not found:
                return await interaction.response.send_message(
                    "❌ ไม่พบอาวุธสร้างเองชื่อนี้ ตรวจสอบด้วย `/weapon_list` ครับ", ephemeral=True
                )
            key, item = found
            item["type"] = item["category"] = "weapon"
            item["price"] = item["buy_price"] = int(price)
            item["blacksmith_shop_enabled"] = True
            data.save_custom_items(custom_items)
            _sync_shop_items()
        except Exception:
            log.exception("Could not add weapon to blacksmith shop")
            return await interaction.response.send_message("❌ บันทึกการเพิ่มอาวุธเข้าร้านไม่สำเร็จครับ", ephemeral=True)

        label = str(item.get("label") or item.get("name") or key)
        embed = discord.Embed(
            title="⚔️ เพิ่มอาวุธเข้าร้านแล้ว",
            description=f"**{label}** (`{key}`) วางขายในร้านช่างตีเหล็กราคา **{price:,} Gold**\nผู้เล่นซื้อได้ด้วย `/blacksmith_buy`",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @blacksmith_shop_add.autocomplete("item_key")
    async def blacksmith_shop_add_autocomplete(self, interaction: discord.Interaction, current: str):
        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                return []
            query = current.casefold()
            choices = []
            for key, item in custom_items.items():
                if not isinstance(item, dict) or str(item.get("type") or item.get("category") or "").casefold() != "weapon":
                    continue
                label = str(item.get("label") or item.get("name") or key)
                if query in str(key).casefold() or query in label.casefold():
                    choices.append(app_commands.Choice(name=f"{label} · {key}"[:100], value=str(key)[:100]))
            return choices[:25]
        except Exception:
            log.exception("Could not provide blacksmith weapon autocomplete")
            return []

    @app_commands.command(name="blacksmith_shop_remove", description="ผู้ดูแลนำอาวุธออกจากร้าน โดยไม่ลบอาวุธ")
    @app_commands.describe(item_key="รหัส/ชื่ออาวุธที่ต้องการหยุดขาย")
    async def blacksmith_shop_remove(self, interaction: discord.Interaction, item_key: str):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                raise TypeError("custom items data is not a dictionary")
            found = _find_custom_weapon(custom_items, item_key)
            if not found:
                return await interaction.response.send_message("❌ ไม่พบอาวุธสร้างเองชื่อนี้ครับ", ephemeral=True)
            key, item = found
            item["blacksmith_shop_enabled"] = False
            data.save_custom_items(custom_items)
            if isinstance(getattr(data, "ITEMS", None), dict) and key in data.ITEMS:
                data.ITEMS[key]["blacksmith_shop_enabled"] = False
        except Exception:
            log.exception("Could not remove weapon from blacksmith shop")
            return await interaction.response.send_message("❌ บันทึกการนำอาวุธออกจากร้านไม่สำเร็จครับ", ephemeral=True)

        label = str(item.get("label") or item.get("name") or key)
        await interaction.response.send_message(
            f"✅ นำ **{label}** (`{key}`) ออกจากร้านช่างตีเหล็กแล้วครับ อาวุธยังอยู่ในคลังและสามารถเพิ่มกลับได้",
            ephemeral=True,
        )

    @blacksmith_shop_remove.autocomplete("item_key")
    async def blacksmith_shop_remove_autocomplete(self, interaction: discord.Interaction, current: str):
        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                return []
            query = current.casefold()
            choices = []
            for key, item in custom_items.items():
                if not isinstance(item, dict) or str(item.get("type") or item.get("category") or "").casefold() != "weapon":
                    continue
                if item.get("blacksmith_shop_enabled", True) is False:
                    continue
                label = str(item.get("label") or item.get("name") or key)
                if query in str(key).casefold() or query in label.casefold():
                    choices.append(app_commands.Choice(name=f"{label} · {key}"[:100], value=str(key)[:100]))
            return choices[:25]
        except Exception:
            log.exception("Could not provide blacksmith weapon autocomplete")
            return []

    @app_commands.command(name="blacksmith", description="ดูช่างตีเหล็กและสถานะการตีบวกอาวุธ")
    async def blacksmith(self, interaction: discord.Interaction):
        _sync_shop_items()
        players = data.load_players()
        player = players.get(str(interaction.user.id))
        if not isinstance(player, dict):
            return await interaction.response.send_message("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ", ephemeral=True)

        weapon_key = player.get("weapon")
        weapon = data.ITEMS.get(weapon_key, {}) if isinstance(weapon_key, str) else {}
        if not isinstance(weapon, dict) or str(weapon.get("type", weapon.get("category", ""))).lower() != "weapon":
            return await interaction.response.send_message("ต้องสวมใส่อาวุธก่อนจึงจะใช้บริการช่างตีเหล็กได้ครับ", ephemeral=True)

        plus = max(0, _int(player.get("weapon_plus")))
        total_atk, _ = data.get_total_stats(player)
        weapon_name = str(weapon.get("label") or weapon.get("name") or weapon_key)
        if plus >= 20:
            next_line = "อาวุธถึงระดับตีบวกสูงสุด **+20** แล้ว"
        else:
            next_cost = 200 * (plus + 1)
            next_line = f"ตีบวกครั้งถัดไป: **+{plus + 1}** ใช้ **{next_cost:,} Gold** (สำเร็จแน่นอน)"

        embed = discord.Embed(
            title="⚒️ โรงตีเหล็ก",
            description=f"อาวุธที่สวมใส่: **{weapon_name}**\nระดับตีบวก: **+{plus}/+20**\nATK รวมปัจจุบัน: **{total_atk}**\n\n{next_line}",
            color=discord.Color.orange(),
        )
        embed.add_field(name="ผลการตีบวก", value="เพิ่ม ATK **+3 ต่อระดับ** ตามสูตรสเตตัสของตัวละคร", inline=False)
        embed.set_footer(text="กดปุ่มด้านล่างเพื่อตีบวกอาวุธที่สวมใส่")
        image_file, image_url = _item_image(str(weapon_key), weapon)
        if image_url:
            embed.set_thumbnail(url=image_url)
        kwargs = {"embed": embed}
        if image_file:
            kwargs["file"] = image_file
        view = BlacksmithView(self, interaction.user.id, disabled=plus >= 20)
        await interaction.response.send_message(**kwargs, view=view, ephemeral=True)

    async def _perform_weapon_upgrade(self, interaction: discord.Interaction, *, update_message: bool = False):
        async with self._economy_lock:
            _sync_shop_items()
            players = data.load_players()
            uid = str(interaction.user.id)
            player = players.get(uid)
            if not isinstance(player, dict):
                return await interaction.response.send_message("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ", ephemeral=True)

            weapon_key = player.get("weapon")
            weapon = data.ITEMS.get(weapon_key, {}) if isinstance(weapon_key, str) else {}
            if not isinstance(weapon, dict) or str(weapon.get("type", weapon.get("category", ""))).lower() != "weapon":
                return await interaction.response.send_message("ต้องสวมใส่อาวุธก่อนจึงจะตีบวกได้ครับ", ephemeral=True)

            current_plus = max(0, _int(player.get("weapon_plus")))
            if current_plus >= 20:
                return await interaction.response.send_message("อาวุธนี้ตีบวกถึงระดับสูงสุด +20 แล้วครับ", ephemeral=True)

            next_plus = current_plus + 1
            cost = 200 * next_plus
            gold = max(0, _int(player.get("gold")))
            if gold < cost:
                return await interaction.response.send_message(
                    f"Gold ไม่พอครับ การตีบวก +{next_plus} ใช้ {cost:,} Gold แต่คุณมี {gold:,} Gold",
                    ephemeral=True,
                )

            player["gold"] = gold - cost
            player["weapon_plus"] = next_plus
            try:
                data.save_players(players)
            except Exception:
                log.exception("Could not save weapon refinement for player %s", uid)
                return await interaction.response.send_message(
                    "บันทึกผลการตีบวกขัดข้อง กรุณาใช้ `/blacksmith` ตรวจระดับกับ Gold ก่อนลองซ้ำครับ",
                    ephemeral=True,
                )
            weapon_name = str(weapon.get("label") or weapon.get("name") or weapon_key)

        total_atk, _ = data.get_total_stats(player)
        embed = discord.Embed(
            title="✨ ตีบวกสำเร็จ",
            description=f"**{weapon_name}** เพิ่มเป็น **+{next_plus}** แล้วครับ\nATK รวมตอนนี้: **{total_atk}**\nใช้ไป **{cost:,} Gold** · เหลือ **{player['gold']:,} Gold**",
            color=discord.Color.green(),
        )
        embed.set_footer(text="ตีบวกสำเร็จแน่นอน และเพิ่ม ATK +3 ต่อระดับ")
        if update_message:
            view = BlacksmithView(self, interaction.user.id, disabled=next_plus >= 20)
            await interaction.response.edit_message(embed=embed, view=view)
        else:
            await interaction.response.send_message(embed=embed)

    @app_commands.command(name="weapon_upgrade", description="ตีบวกอาวุธที่สวมใส่และประกาศผลให้ทุกคนเห็น")
    async def weapon_upgrade(self, interaction: discord.Interaction):
        await self._perform_weapon_upgrade(interaction, update_message=False)


class BlacksmithView(discord.ui.View):
    def __init__(self, cog: BlacksmithCog, owner_id: int, *, disabled: bool = False):
        super().__init__(timeout=180)
        self.cog = cog
        self.owner_id = int(owner_id)
        self.upgrade_button.disabled = disabled

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("หน้านี้เปิดให้ผู้ใช้คำสั่งเท่านั้นครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="ตีบวกอาวุธ", style=discord.ButtonStyle.primary, emoji="⚒️")
    async def upgrade_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.cog._perform_weapon_upgrade(interaction, update_message=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(BlacksmithCog(bot))