import logging
from typing import Optional
import discord
from urllib.parse import urlsplit
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)


CATEGORY_LABELS = {
    "consumable": "\U0001F9EA ยา/ของกดใช้ (Consumable)",
    "material": "\U0001FAB5 วัตถุดิบ (Material)",
    "misc": "\U0001F4E6 ไอเทมทั่วไป (Misc)",
}

RARITY_COLORS = {
    "Common": discord.Color.light_grey(),
    "Uncommon": discord.Color.green(),
    "Rare": discord.Color.blue(),
    "Epic": discord.Color.purple(),
    "Legendary": discord.Color.gold(),
}


def _get_items_dict() -> dict:
    try:
        items = data.load_custom_items()
        # Migrate records created by the earlier cog using the relative "items" path.
        if not items:
            legacy = data._load_json("items", {})
            if isinstance(legacy, dict) and legacy:
                items = legacy
                data.save_custom_items(items)
        return items if isinstance(items, dict) else {}
    except Exception:
        log.exception("Could not load custom item catalog")
        return {}

def _is_admin(user_id: int) -> bool:
    get_all_admins = getattr(data, "get_all_admins", None)
    if callable(get_all_admins):
        try:
            if int(user_id) in {int(value) for value in get_all_admins()}:
                return True
        except Exception:
            log.exception("data.get_all_admins failed")
    checker = getattr(data, "is_admin", None)
    if callable(checker):
        try:
            return bool(checker(user_id))
        except Exception:
            log.exception("data.is_admin failed")
    for attr in ("ADMIN_IDS", "ADMINS", "OWNER_IDS", "admin_ids"):
        value = getattr(data, attr, None)
        if isinstance(value, dict):
            if str(user_id) in {str(k) for k in value}:
                return True
        elif isinstance(value, (list, tuple, set, frozenset)):
            if str(user_id) in {str(v) for v in value}:
                return True
        elif isinstance(value, (int, str)) and str(value) == str(user_id):
            return True
    try:
        raw = data._load_json(getattr(data, "ADMINS_FILE", "save_data/admins.json"), [])
    except Exception:
        raw = []
    ids = raw.keys() if isinstance(raw, dict) else raw if isinstance(raw, (list, tuple, set)) else [raw]
    return str(user_id) in {str(v) for v in ids}


async def _require_admin(interaction: discord.Interaction) -> bool:
    if _is_admin(interaction.user.id):
        return True
    await interaction.response.send_message("\u274C คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
    return False


def _valid_image_url(value: Optional[str]) -> Optional[str]:
    if not value or any(ch.isspace() for ch in value.strip()):
        return None
    try:
        parsed = urlsplit(value.strip())
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return None
        _ = parsed.port
    except ValueError:
        return None
    return value.strip()


def _parse_recipe(raw_recipe: Optional[str]) -> dict:
    if not raw_recipe or not raw_recipe.strip():
        return {}

    recipe = {}
    for entry in raw_recipe.split(","):
        part = entry.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError("Invalid recipe format")

        mat_name, qty_s = part.split(":", 1)
        clean_mat = mat_name.strip()
        qty = int(qty_s.strip())
        if not clean_mat or qty < 1:
            raise ValueError("Invalid recipe quantity")

        recipe[clean_mat] = qty
    return recipe


class ItemListView(discord.ui.View):
    def __init__(self, owner_id: int, title: str, lines: list[str]):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.title = title
        self.lines = lines
        self.page = 0
        self.total_pages = max(1, (len(lines) + 12 - 1) // 12)
        self._sync()

    def _sync(self):
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1
        self.page_button.label = f"หน้า {self.page + 1}/{self.total_pages}"

    def build_embed(self) -> discord.Embed:
        start = self.page * 12
        page_lines = self.lines[start:start + 12]
        embed = discord.Embed(
            title=self.title,
            description="\n".join(page_lines)[:4000],
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=f"รายการ {start + 1}–{min(start + len(page_lines), len(self.lines))} จาก {len(self.lines)} · เฉพาะผู้ดูแล")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or not _is_admin(interaction.user.id):
            await interaction.response.send_message("\u274C รายการนี้ใช้ได้เฉพาะผู้ดูแลที่เปิดคำสั่งครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(emoji="\u25c0\ufe0f", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    @discord.ui.button(label="หน้า 1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def page_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(emoji="\u25b6\ufe0f", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(self.total_pages - 1, self.page + 1)
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)


class MaterialCreateModal(discord.ui.Modal, title="สร้างวัตถุดิบใหม่"):
    item_key = discord.ui.TextInput(
        label="รหัสอ้างอิง (อังกฤษ)", placeholder="ตัวอย่าง: wolf_fang", min_length=2, max_length=64
    )
    name = discord.ui.TextInput(
        label="ชื่อวัตถุดิบ", placeholder="ตัวอย่าง: เขี้ยวหมาป่า", min_length=1, max_length=100
    )
    description = discord.ui.TextInput(
        label="รายละเอียด / ใช้ทำอะไร", placeholder="บอกที่มาและประโยชน์ของวัตถุดิบ", required=False, max_length=1000,
        style=discord.TextStyle.paragraph,
    )
    recipe = discord.ui.TextInput(
        label="สูตรคราฟต์ (ถ้ามี)", placeholder="ใบสมุนไพร:2, น้ำบริสุทธิ์:1", required=False, max_length=1000,
    )
    sell_price = discord.ui.TextInput(
        label="ราคาขายคืน (Gold)", placeholder="0 หากยังไม่กำหนด", default="0", min_length=1, max_length=9
    )

    async def on_submit(self, interaction: discord.Interaction):
        if not await _require_admin(interaction):
            return

        clean_key = str(self.item_key.value).strip()
        clean_name = str(self.name.value).strip()
        try:
            sell_price = int(str(self.sell_price.value).strip())
            parsed_recipe = _parse_recipe(str(self.recipe.value or ""))
        except ValueError:
            return await interaction.response.send_message(
                "\u274C ตรวจราคาขายและสูตรคราฟต์ครับ ใช้รูปแบบ `ชื่อวัตถุดิบ:จำนวน` เช่น `ใบสมุนไพร:2`",
                ephemeral=True,
            )

        if not clean_key or not clean_name:
            return await interaction.response.send_message("\u274C กรุณากรอกรหัสและชื่อวัตถุดิบครับ", ephemeral=True)
        if len(clean_key) > 64 or len(clean_name) > 100:
            return await interaction.response.send_message("\u274C รหัสยาวได้ไม่เกิน 64 ตัว และชื่อไม่เกิน 100 ตัวครับ", ephemeral=True)
        if sell_price < 0:
            return await interaction.response.send_message("\u274C ราคาขายคืนต้องไม่ติดลบครับ", ephemeral=True)

        items = _get_items_dict()
        if any(str(key).casefold() == clean_key.casefold() for key in items):
            return await interaction.response.send_message(
                f"\u274C มีรหัส `{clean_key}` อยู่แล้ว กรุณาใช้รหัสอื่นเพื่อไม่เขียนทับข้อมูลเดิมครับ",
                ephemeral=True,
            )

        description = str(self.description.value or "").strip() or "วัตถุดิบสำหรับการผจญภัย"
        item = {
            "name": clean_name,
            "label": clean_name,
            "category": "material",
            "type": "material",
            "rarity": "Common",
            "description": description,
            "desc": description,
            "buy_price": 0,
            "price": 0,
            "sell_price": sell_price,
            "heal_hp": 0,
            "heal_mp": 0,
            "recipe": parsed_recipe,
            "image": "",
            "image_url": "",
        }
        items[clean_key] = item
        try:
            data.save_custom_items(items)
        except Exception:
            log.exception("Could not save material %s", clean_key)
            return await interaction.response.send_message("\u274C บันทึกวัตถุดิบไม่สำเร็จ กรุณาลองใหม่ครับ", ephemeral=True)

        embed = discord.Embed(
            title="\U0001F33F สร้างวัตถุดิบสำเร็จ",
            description=f"## {clean_name}\n{description}",
            color=discord.Color.from_rgb(73, 156, 117),
        )
        embed.add_field(name="\U0001FAAA รหัส", value=f"`{clean_key}`", inline=True)
        embed.add_field(name="\U0001F48E ระดับ", value="Common", inline=True)
        embed.add_field(name="\U0001F4B0 ราคาขายคืน", value=f"{sell_price:,} Gold", inline=True)
        embed.add_field(
            name="\U0001F9EA สูตรคราฟต์",
            value="\n".join(f"• {material} ×{amount}" for material, amount in parsed_recipe.items()) if parsed_recipe else "ยังไม่ได้กำหนดสูตร",
            inline=False,
        )
        embed.add_field(
            name="\U0001F4CC ขั้นต่อไป",
            value="นำรหัสนี้ไปใช้ในสูตรคราฟต์หรือระบบดรอปได้ · ใช้ `/item_info` ดูข้อมูล · ใช้ `/shop_add` หากต้องการวางขาย",
            inline=False,
        )
        embed.set_footer(text="วัตถุดิบถูกบันทึกในคลังไอเทมสร้างเองแล้ว")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class MaterialCreatorView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=180)
        self.owner_id = owner_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or not _is_admin(interaction.user.id):
            await interaction.response.send_message("\U0001F512 แผงนี้ใช้ได้เฉพาะผู้ดูแลที่เปิดใช้งานครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="กรอกข้อมูลวัตถุดิบ", style=discord.ButtonStyle.success, emoji="\U0001F33F")
    async def create_material(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MaterialCreateModal())

    @discord.ui.button(label="ปิดแผง", style=discord.ButtonStyle.secondary, emoji="\u2716\ufe0f")
    async def close_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(title="ปิดแผงสร้างวัตถุดิบแล้ว", color=discord.Color.dark_grey()),
            view=None,
        )

class ItemCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="material_panel", description="เปิดแผงสร้างวัตถุดิบแบบกรอกข้อมูลเป็นขั้นตอน")
    @app_commands.guild_only()
    async def material_panel(self, interaction: discord.Interaction):
        if not await _require_admin(interaction):
            return
        embed = discord.Embed(
            title="\U0001F33F ห้องสร้างวัตถุดิบ",
            description=(
                "สร้างวัตถุดิบสำหรับคราฟต์ ระบบดรอป และกิจกรรม RPG\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                "กดปุ่มด้านล่าง แล้วกรอก **รหัส · ชื่อ · รายละเอียด · สูตรคราฟต์ · ราคาขายคืน**\n\n"
                "**ตัวอย่างสูตร:** `ใบสมุนไพร:2, น้ำบริสุทธิ์:1`\n"
                "เว้นสูตรว่างได้ · ไอเทมใหม่จะยังไม่วางขายจนกว่าจะใช้ `/shop_add`"
            ),
            color=discord.Color.from_rgb(73, 156, 117),
        )
        embed.add_field(name="① ระบุรหัส", value="ใช้อังกฤษและ `_` เช่น `wolf_fang`", inline=True)
        embed.add_field(name="② ใส่ข้อมูล", value="ตั้งชื่อและอธิบายประโยชน์", inline=True)
        embed.add_field(name="③ สร้าง", value="บันทึกแล้วแสดงสรุปข้อมูล", inline=True)
        embed.set_footer(text="แผงนี้เห็นเฉพาะผู้ดูแลที่เปิดใช้งาน")
        await interaction.response.send_message(embed=embed, view=MaterialCreatorView(interaction.user.id), ephemeral=True)

    @app_commands.command(
        name="item_create",
        description="สร้างไอเทมใหม่สำหรับระบบไอเทมและร้านค้า",
    )
    @app_commands.describe(
        item_key="รหัสภาษาอังกฤษ ไม่มีเว้นวรรค เช่น wolf_fang หรือ herb_leaf",
        name="ชื่อที่จะแสดงให้ผู้เล่นเห็น เช่น เขี้ยวหมาป่า",
        category="เลือกประเภท วัตถุดิบใช้กับสูตรคราฟต์/ระบบอื่นได้",
        rarity="ความหายาก ใช้กำหนดสีในการแสดงผล",
        description="บอกที่มา ลักษณะ หรือประโยชน์ของไอเทม",
        buy_price="ราคาซื้อจากร้าน Gold (ใส่ 0 หากยังไม่ต้องการวางขาย)",
        sell_price="ราคาที่ผู้เล่นขายคืน/ขายให้ระบบได้ (Gold)",
        heal_hp="HP ที่ฟื้นเมื่อใช้ เหมาะกับหมวดยา (วัตถุดิบใส่ 0)",
        heal_mp="MP ที่ฟื้นเมื่อใช้ เหมาะกับหมวดยา (วัตถุดิบใส่ 0)",
        recipe="ส่วนผสมที่ต้องใช้ เช่น ใบสมุนไพร:2, น้ำบริสุทธิ์:1; เว้นว่างถ้าไม่มีสูตร",
        image_url="URL รูปภาพสาธารณะ เริ่มด้วย https:// (เว้นว่างได้)",
    )
    @app_commands.choices(
        category=[
            app_commands.Choice(name="ยา/ของกดใช้ (Consumable)", value="consumable"),
            app_commands.Choice(name="วัตถุดิบ (Material)", value="material"),
            app_commands.Choice(name="ไอเทมทั่วไป (Misc)", value="misc"),
        ],
        rarity=[
            app_commands.Choice(name="Common", value="Common"),
            app_commands.Choice(name="Uncommon", value="Uncommon"),
            app_commands.Choice(name="Rare", value="Rare"),
            app_commands.Choice(name="Epic", value="Epic"),
            app_commands.Choice(name="Legendary", value="Legendary"),
        ],
    )
    async def item_create(
        self,
        interaction: discord.Interaction,
        item_key: str,
        name: str,
        category: app_commands.Choice[str],
        rarity: Optional[app_commands.Choice[str]] = None,
        description: str = "ไอเทมในโลก RPG",
        buy_price: int = 0,
        sell_price: int = 0,
        heal_hp: int = 0,
        heal_mp: int = 0,
        recipe: Optional[str] = None,
        image_url: Optional[str] = None,
    ):
        if not await _require_admin(interaction):
            return

        clean_key = item_key.strip()
        clean_name = name.strip()

        if not clean_key or not clean_name:
            await interaction.response.send_message(
                "\u274C กรุณาระบุทั้งรหัสไอเทมและชื่อไอเทมครับ",
                ephemeral=True,
            )
            return

        if len(clean_key) > 64 or len(clean_name) > 100:
            await interaction.response.send_message(
                "\u274C รหัสไอเทมต้องไม่เกิน 64 ตัวอักษร และชื่อต้องไม่เกิน 100 ตัวอักษรครับ",
                ephemeral=True,
            )
            return

        if buy_price < 0 or sell_price < 0 or heal_hp < 0 or heal_mp < 0:
            await interaction.response.send_message(
                "\u274C ราคาและค่าฟื้นฟูต้องไม่ติดลบครับ",
                ephemeral=True,
            )
            return

        try:
            parsed_recipe = _parse_recipe(recipe)
        except ValueError:
            await interaction.response.send_message(
                "\u274C รูปแบบสูตรคราฟต์ไม่ถูกต้อง ตัวอย่าง: `ใบสมุนไพร:2, น้ำบริสุทธิ์:1`",
                ephemeral=True,
            )
            return

        image = _valid_image_url(image_url) if image_url else None
        if image_url and not image:
            await interaction.response.send_message(
                "\u274C URL รูปภาพไม่ถูกต้อง กรุณาใช้ลิงก์สาธารณะที่ขึ้นต้นด้วย https:// ครับ",
                ephemeral=True,
            )
            return

        rarity_val = rarity.value if rarity else "Common"
        cat_val = category.value
        clean_description = description.strip() or "ไอเทมในโลก RPG"

        items = _get_items_dict()
        items[clean_key] = {
            "name": clean_name,
            "label": clean_name,
            "category": cat_val,
            "type": cat_val,
            "rarity": rarity_val,
            "description": clean_description,
            "desc": clean_description,
            "buy_price": int(buy_price),
            "price": int(buy_price),
            "sell_price": int(sell_price),
            "heal_hp": int(heal_hp),
            "heal_mp": int(heal_mp),
            "recipe": parsed_recipe,
            "image": image,
            "image_url": image or "",
        }
        try:
            data.save_custom_items(items)
        except Exception:
            log.exception("Could not save created item %s", clean_key)
            await interaction.response.send_message("\u274C บันทึกไอเทมไม่สำเร็จ กรุณาลองใหม่ครับ", ephemeral=True)
            return

        recipe_display = (
            "\n".join(f"• {mat} x{qty}" for mat, qty in parsed_recipe.items())
            if parsed_recipe
            else "ไม่สามารถคราฟต์ได้"
        )

        embed = discord.Embed(
            title=f"\u2705 สร้างไอเทมสำเร็จ",
            description=f"## {clean_name}\n{clean_description}",
            color=RARITY_COLORS.get(rarity_val, discord.Color.blurple()),
        )
        embed.add_field(name="\U0001FAAA รหัสไอเทม", value=f"`{clean_key}`", inline=True)
        embed.add_field(name="\U0001F9ED ประเภท", value=CATEGORY_LABELS.get(cat_val, cat_val), inline=True)
        embed.add_field(name="\U0001F48E ความหายาก", value=rarity_val, inline=True)
        embed.add_field(name="\U0001F6D2 ราคาในร้าน", value=f"{buy_price:,} Gold" if buy_price else "ยังไม่วางขาย", inline=True)
        embed.add_field(name="\U0001F4B0 ราคาขายคืน", value=f"{sell_price:,} Gold", inline=True)

        effects = []
        if heal_hp:
            effects.append(f"\u2764\ufe0f ฟื้นฟู HP +{heal_hp}")
        if heal_mp:
            effects.append(f"\U0001F4A7 ฟื้นฟู MP +{heal_mp}")
        if effects:
            embed.add_field(name="\u2728 ผลเมื่อใช้", value="\n".join(effects), inline=False)

        if parsed_recipe:
            embed.add_field(name="\U0001F9EA สูตรคราฟต์", value=recipe_display[:1024], inline=False)
        elif cat_val == "material":
            embed.add_field(
                name="\U0001F9E9 การใช้งาน",
                value="วัตถุดิบนี้พร้อมใช้เป็นส่วนผสมในสูตรคราฟต์หรือระบบอื่นที่อ้างอิงรหัสไอเทม",
                inline=False,
            )
        else:
            embed.add_field(name="\U0001F9EA สูตรคราฟต์", value="ไม่มีสูตรคราฟต์", inline=False)

        if image:
            embed.set_thumbnail(url=image)
        embed.set_footer(text="ตรวจรหัสให้ตรงเวลานำไปใช้ในสูตร/ระบบอื่น · ดูข้อมูลภายหลังด้วย /item_info")

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="item_info",
        description="ดูรายละเอียดของไอเทมในระบบ",
    )
    @app_commands.describe(
        item_key="รหัสหรือชื่อไอเทมที่ต้องการดู",
    )
    async def item_info(
        self,
        interaction: discord.Interaction,
        item_key: str,
    ):
        query = item_key.strip()
        items = _get_items_dict()

        found_key = None
        found_item = None
        if query in items:
            found_key = query
            found_item = items[query]
        else:
            for k, v in items.items():
                if isinstance(v, dict) and v.get("name", "").lower() == query.lower():
                    found_key = k
                    found_item = v
                    break

        if not isinstance(found_item, dict):
            await interaction.response.send_message(
                f"\u274C ไม่พบไอเทม `{query}` ในระบบครับ",
                ephemeral=True,
            )
            return

        rarity_val = found_item.get("rarity", "Common")
        cat_val = found_item.get("category", "misc")
        heal_hp = found_item.get("heal_hp", 0)

        recipe = found_item.get("recipe", {})
        recipe_display = (
            "\n".join(f"• {mat} x{qty}" for mat, qty in recipe.items())
            if isinstance(recipe, dict) and recipe
            else "ไม่สามารถคราฟต์ได้"
        )

        embed = discord.Embed(
            title=f"\U0001F392 {found_item.get('name', found_key)} (`{found_key}`)",
            description=str(found_item.get("description", ""))[:4000],
            color=RARITY_COLORS.get(rarity_val, discord.Color.blurple()),
        )
        embed.add_field(
            name="หมวดหมู่ / ระดับ",
            value=f"{CATEGORY_LABELS.get(cat_val, cat_val)} | **{rarity_val}**",
            inline=False,
        )
        embed.add_field(
            name="ราคาซื้อ / ขาย",
            value=f"\U0001F6D2 {found_item.get('buy_price', 0)} / \U0001F4B0 {found_item.get('sell_price', 0)}",
            inline=True,
        )
        if heal_hp > 0:
            embed.add_field(
                name="ผลของไอเทม",
                value=f"\u2764\ufe0f ฟื้นฟู HP +{heal_hp}",
                inline=True,
            )
        embed.add_field(
            name="สูตรคราฟต์",
            value=recipe_display[:1024],
            inline=False,
        )

        image_url = _valid_image_url(found_item.get("image"))
        if image_url:
            embed.set_thumbnail(url=image_url)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="item_list",
        description="แสดงรายการไอเทมทั้งหมดที่สร้างไว้ในระบบ",
    )
    @app_commands.describe(
        category="กรองตามหมวดหมู่ไอเทม (ไม่เลือก = แสดงทั้งหมด)",
    )
    @app_commands.choices(
        category=[
            app_commands.Choice(name="ยา/ของกดใช้ (Consumable)", value="consumable"),
            app_commands.Choice(name="วัตถุดิบ (Material)", value="material"),
            app_commands.Choice(name="ไอเทมทั่วไป (Misc)", value="misc"),
        ]
    )
    async def item_list(
        self,
        interaction: discord.Interaction,
        category: Optional[app_commands.Choice[str]] = None,
    ):
        if not await _require_admin(interaction):
            return

        items = _get_items_dict()
        if not items:
            await interaction.response.send_message(
                "\U0001F4ED ยังไม่มีไอเทมในระบบ ใช้ `/item_create` เพื่อสร้างไอเทมแรกได้เลยครับ",
                ephemeral=True,
            )
            return

        filter_cat = category.value if category else None
        lines = []
        for k, v in items.items():
            if not isinstance(v, dict):
                continue
            if str(v.get("category", v.get("type", "misc"))).lower() not in {"consumable", "material", "misc"}:
                continue
            if filter_cat and v.get("category") != filter_cat:
                continue
            name = v.get("name", k)
            rarity = v.get("rarity", "Common")
            cat_label = CATEGORY_LABELS.get(v.get("category", "misc"), "")
            lines.append(f"• **{name}** (`{k}`) — {cat_label} [{rarity}]")

        if not lines:
            await interaction.response.send_message(
                "\U0001F4ED ไม่พบไอเทมในหมวดหมู่ที่เลือกครับ",
                ephemeral=True,
            )
            return

        title = f"\U0001F4DA คลังวัตถุสร้างเอง ({len(lines)} รายการ)"
        view = ItemListView(interaction.user.id, title, lines)
        await interaction.response.send_message(embed=view.build_embed(), view=view, ephemeral=True)

    @app_commands.command(
        name="item_delete",
        description="ลบไอเทมออกจากระบบ",
    )
    @app_commands.describe(
        item_key="รหัสไอเทมที่ต้องการลบ",
    )
    async def item_delete(
        self,
        interaction: discord.Interaction,
        item_key: str,
    ):
        if not await _require_admin(interaction):
            return

        clean_key = item_key.strip()
        items = _get_items_dict()

        if clean_key not in items:
            await interaction.response.send_message(
                f"\u274C ไม่พบไอเทมรหัส `{clean_key}` ในระบบครับ",
                ephemeral=True,
            )
            return

        record = items[clean_key]
        if not isinstance(record, dict):
            await interaction.response.send_message("\u274C ข้อมูลไอเทมนี้ไม่ถูกต้องครับ", ephemeral=True)
            return
        if str(record.get("type", record.get("category", "misc"))).lower() in {"weapon", "armor"}:
            await interaction.response.send_message("\u2694\uFE0F รายการนี้จัดการแยกในระบบอาวุธครับ", ephemeral=True)
            return
        removed_name = record.get("name", clean_key)
        del items[clean_key]
        data.save_custom_items(items)

        await interaction.response.send_message(
            f"\U0001F5D1\uFE0F ลบไอเทม **{removed_name}** (`{clean_key}`) ออกจากระบบเรียบร้อยแล้วครับ"
        )


    @app_commands.command(name="shop_add", description="นำไอเทมที่สร้างไว้เข้าร้านค้าและกำหนดราคา")
    @app_commands.describe(item_key="รหัสไอเทมที่สร้างไว้", price="ราคาขายในร้าน (Gold)")
    async def shop_add(self, interaction: discord.Interaction, item_key: str, price: app_commands.Range[int, 1, 100000000]):
        if not await _require_admin(interaction):
            return
        items = _get_items_dict()
        item = items.get(item_key.strip())
        if not isinstance(item, dict):
            await interaction.response.send_message("\u274C ไม่พบไอเทมรหัสนี้ครับ", ephemeral=True)
            return
        if str(item.get("category", item.get("type", "misc"))).lower() not in {"consumable", "material", "misc"}:
            await interaction.response.send_message("\u274C ไอเทมหมวดนี้ไม่สามารถนำเข้าร้านได้ครับ", ephemeral=True)
            return
        item["buy_price"] = int(price)
        item["price"] = int(price)
        data.save_custom_items(items)
        embed = discord.Embed(
            title="\U0001F6D2 เพิ่มไอเทมเข้าร้านแล้ว",
            description=f"**{item.get('name', item_key)}** วางขายในราคา **{price:,} Gold**",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="shop_remove", description="นำไอเทมที่สร้างเองออกจากร้านค้า")
    @app_commands.describe(item_key="รหัสไอเทมที่ต้องการหยุดขาย")
    async def shop_remove(self, interaction: discord.Interaction, item_key: str):
        if not await _require_admin(interaction):
            return
        items = _get_items_dict()
        item = items.get(item_key.strip())
        if not isinstance(item, dict):
            await interaction.response.send_message("\u274C ไม่พบไอเทมรหัสนี้ครับ", ephemeral=True)
            return
        item["buy_price"] = 0
        item["price"] = 0
        data.save_custom_items(items)
        await interaction.response.send_message(
            f"\u2705 นำ **{item.get('name', item_key)}** ออกจากร้านแล้ว (ไอเทมยังอยู่ในระบบ)",
            ephemeral=True,
        )
async def setup(bot: commands.Bot):
    await bot.add_cog(ItemCreatorCog(bot))












