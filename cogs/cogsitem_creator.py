from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands


CATEGORY_LABELS = {
    "consumable": "🧪 ยา/ของกดใช้ (Consumable)",
    "material": "🪵 วัตถุดิบ (Material)",
    "quest": "📜 ไอเทมภารกิจ (Quest)",
    "misc": "📦 ไอเทมทั่วไป (Misc)",
}

RARITY_COLORS = {
    "Common": discord.Color.light_grey(),
    "Uncommon": discord.Color.green(),
    "Rare": discord.Color.blue(),
    "Epic": discord.Color.purple(),
    "Legendary": discord.Color.gold(),
}


def _get_items_dict() -> dict:
    items = data._load_json("items", {})
    return items if isinstance(items, dict) else {}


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


class ItemCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="item_create",
        description="สร้างไอเทมใหม่ (ยา วัตถุดิบ ไอเทมภารกิจ ไอเทมทั่วไป)",
    )
    @app_commands.describe(
        item_key="รหัสอ้างอิงไอเทม (เช่น hp_potion, wolf_fang)",
        name="ชื่อไอเทมที่แสดงผล (เช่น ยาฟื้นฟู, เขี้ยวหมาป่า)",
        category="หมวดหมู่ไอเทม",
        rarity="ระดับความหายากของไอเทม",
        description="คำอธิบายรายละเอียดของไอเทม",
        buy_price="ราคาซื้อในร้านค้า (0 = ไม่มีขาย)",
        sell_price="ราคาขายคืนร้านค้า",
        heal_hp="จำนวน HP ที่ฟื้นฟูเมื่อกดใช้ (สำหรับยา/ของกดใช้)",
        recipe="สูตรคราฟต์ เช่น ใบสมุนไพร:2, น้ำบริสุทธิ์:1 (เว้นว่างถ้าคราฟต์ไม่ได้)",
        image_url="ลิงก์รูปภาพไอเทม (URL)",
    )
    @app_commands.choices(
        category=[
            app_commands.Choice(name="ยา/ของกดใช้ (Consumable)", value="consumable"),
            app_commands.Choice(name="วัตถุดิบ (Material)", value="material"),
            app_commands.Choice(name="ไอเทมภารกิจ (Quest)", value="quest"),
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
        recipe: Optional[str] = None,
        image_url: Optional[str] = None,
    ):
        clean_key = item_key.strip()
        clean_name = name.strip()

        if not clean_key or not clean_name:
            await interaction.response.send_message(
                "❌ กรุณาระบุทั้งรหัสไอเทมและชื่อไอเทมครับ",
                ephemeral=True,
            )
            return

        if buy_price < 0 or sell_price < 0 or heal_hp < 0:
            await interaction.response.send_message(
                "❌ ราคาและค่าฟื้นฟูต้องไม่ติดลบครับ",
                ephemeral=True,
            )
            return

        try:
            parsed_recipe = _parse_recipe(recipe)
        except ValueError:
            await interaction.response.send_message(
                "❌ รูปแบบสูตรคราฟต์ไม่ถูกต้อง ตัวอย่าง: `ใบสมุนไพร:2, น้ำบริสุทธิ์:1`",
                ephemeral=True,
            )
            return

        rarity_val = rarity.value if rarity else "Common"
        cat_val = category.value

        items = _get_items_dict()
        items[clean_key] = {
            "name": clean_name,
            "category": cat_val,
            "rarity": rarity_val,
            "description": description.strip() or "ไอเทมในโลก RPG",
            "buy_price": int(buy_price),
            "sell_price": int(sell_price),
            "heal_hp": int(heal_hp),
            "recipe": parsed_recipe,
            "image": image_url.strip() if image_url and image_url.strip() else None,
        }
        data._save_json("items", items)

        recipe_display = (
            "\n".join(f"• {mat} x{qty}" for mat, qty in parsed_recipe.items())
            if parsed_recipe
            else "ไม่สามารถคราฟต์ได้"
        )

        embed = discord.Embed(
            title=f"✅ สร้างไอเทม: {clean_name} (`{clean_key}`)",
            description=items[clean_key]["description"],
            color=RARITY_COLORS.get(rarity_val, discord.Color.blurple()),
        )
        embed.add_field(
            name="หมวดหมู่ / ระดับ",
            value=f"{CATEGORY_LABELS.get(cat_val, cat_val)} | **{rarity_val}**",
            inline=False,
        )
        embed.add_field(
            name="ราคาซื้อ / ขาย",
            value=f"🛒 {buy_price} / 💰 {sell_price}",
            inline=True,
        )
        if heal_hp > 0:
            embed.add_field(
                name="ผลของไอเทม",
                value=f"❤️ ฟื้นฟู HP +{heal_hp}",
                inline=True,
            )
        embed.add_field(
            name="สูตรคราฟต์",
            value=recipe_display[:1024],
            inline=False,
        )

        if items[clean_key]["image"]:
            embed.set_thumbnail(url=items[clean_key]["image"])

        await interaction.response.send_message(embed=embed)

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
                f"❌ ไม่พบไอเทม `{query}` ในระบบครับ",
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
            title=f"🎒 {found_item.get('name', found_key)} (`{found_key}`)",
            description=found_item.get("description", ""),
            color=RARITY_COLORS.get(rarity_val, discord.Color.blurple()),
        )
        embed.add_field(
            name="หมวดหมู่ / ระดับ",
            value=f"{CATEGORY_LABELS.get(cat_val, cat_val)} | **{rarity_val}**",
            inline=False,
        )
        embed.add_field(
            name="ราคาซื้อ / ขาย",
            value=f"🛒 {found_item.get('buy_price', 0)} / 💰 {found_item.get('sell_price', 0)}",
            inline=True,
        )
        if heal_hp > 0:
            embed.add_field(
                name="ผลของไอเทม",
                value=f"❤️ ฟื้นฟู HP +{heal_hp}",
                inline=True,
            )
        embed.add_field(
            name="สูตรคราฟต์",
            value=recipe_display[:1024],
            inline=False,
        )

        if found_item.get("image"):
            embed.set_thumbnail(url=found_item["image"])

        await interaction.response.send_message(embed=embed)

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
            app_commands.Choice(name="ไอเทมภารกิจ (Quest)", value="quest"),
            app_commands.Choice(name="ไอเทมทั่วไป (Misc)", value="misc"),
        ]
    )
    async def item_list(
        self,
        interaction: discord.Interaction,
        category: Optional[app_commands.Choice[str]] = None,
    ):
        items = _get_items_dict()
        if not items:
            await interaction.response.send_message(
                "📭 ยังไม่มีไอเทมในระบบ ใช้ `/item_create` เพื่อสร้างไอเทมแรกได้เลยครับ",
                ephemeral=True,
            )
            return

        filter_cat = category.value if category else None
        lines = []
        for k, v in items.items():
            if not isinstance(v, dict):
                continue
            if filter_cat and v.get("category") != filter_cat:
                continue
            name = v.get("name", k)
            rarity = v.get("rarity", "Common")
            cat_label = CATEGORY_LABELS.get(v.get("category", "misc"), "")
            lines.append(f"• **{name}** (`{k}`) — {cat_label} [{rarity}]")

        if not lines:
            await interaction.response.send_message(
                "📭 ไม่พบไอเทมในหมวดหมู่ที่เลือกครับ",
                ephemeral=True,
            )
            return

        title = (
            f"📚 รายการไอเทม ({CATEGORY_LABELS.get(filter_cat, filter_cat)})"
            if filter_cat
            else "📚 รายการไอเทมทั้งหมดในระบบ"
        )
        embed = discord.Embed(
            title=title,
            description="\n".join(lines)[:4000],
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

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
        clean_key = item_key.strip()
        items = _get_items_dict()

        if clean_key not in items:
            await interaction.response.send_message(
                f"❌ ไม่พบไอเทมรหัส `{clean_key}` ในระบบครับ",
                ephemeral=True,
            )
            return

        removed_name = items[clean_key].get("name", clean_key)
        del items[clean_key]
        data._save_json("items", items)

        await interaction.response.send_message(
            f"🗑️ ลบไอเทม **{removed_name}** (`{clean_key}`) ออกจากระบบเรียบร้อยแล้วครับ"
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(ItemCreatorCog(bot))