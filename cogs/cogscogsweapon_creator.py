from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data


class WeaponCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="create_weapon",
        description="สร้างอาวุธใหม่ เลือกหมวดอาวุธ และแนบรูปหรือใส่ลิงก์รูปได้",
    )
    @app_commands.describe(
        name="ชื่ออาวุธ เช่น Arc Pistol หรือ Twin Sawblades",
        category="เลือกหมวดอาวุธ (ดาบ / โล่ / คฑา / มีดสั้น / อุปกรณ์)",
        atk_bonus="โบนัสพลังโจมตี (ATK)",
        price="ราคาไอเทม (Gold)",
        image_file="แนบไฟล์รูปอาวุธจากเครื่อง (ถ้าแนบไฟล์ ระบบจะใช้รูปนี้เป็นหลัก)",
        image_url="ลิงก์รูปอาวุธ (https://...)",
        desc="คำอธิบายอาวุธ",
    )
    @app_commands.choices(
        category=[
            app_commands.Choice(name="ดาบ", value="ดาบ"),
            app_commands.Choice(name="โล่", value="โล่"),
            app_commands.Choice(name="คฑา", value="คฑา"),
            app_commands.Choice(name="มีดสั้น", value="มีดสั้น"),
            app_commands.Choice(name="อุปกรณ์", value="อุปกรณ์"),
        ]
    )
    async def create_weapon(
        self,
        interaction: discord.Interaction,
        name: str,
        category: str,
        atk_bonus: int = 10,
        price: int = 200,
        image_file: Optional[discord.Attachment] = None,
        image_url: Optional[str] = None,
        desc: Optional[str] = None,
    ):
        if interaction.user.id not in data.get_all_admins():
            await interaction.response.send_message(
                "คำสั่งนี้สำหรับแอดมินเท่านั้นครับ",
                ephemeral=True,
            )
            return

        clean_name = name.strip()
        if not clean_name:
            await interaction.response.send_message(
                "กรุณาใส่ชื่ออาวุธด้วยครับ",
                ephemeral=True,
            )
            return

        if category not in data.WEAPON_CATEGORIES:
            await interaction.response.send_message(
                "หมวดอาวุธไม่ถูกต้องครับ",
                ephemeral=True,
            )
            return

        resolved_url = ""
        if image_file is not None:
            if image_file.content_type and not image_file.content_type.startswith("image/"):
                await interaction.response.send_message(
                    "ไฟล์ที่แนบต้องเป็นไฟล์รูปภาพเท่านั้นครับ",
                    ephemeral=True,
                )
                return
            resolved_url = image_file.url
        elif image_url:
            cleaned_url = image_url.strip()
            if cleaned_url.startswith(("http://", "https://")):
                resolved_url = cleaned_url
            else:
                await interaction.response.send_message(
                    "ลิงก์รูปต้องขึ้นต้นด้วย http:// หรือ https:// ครับ",
                    ephemeral=True,
                )
                return

        fav_classes = [
            info.get("label", key)
            for key, info in data.CLASSES.items()
            if category in info.get("fav_weapons", [])
        ]
        fav_text = ", ".join(fav_classes) if fav_classes else "ทุกคลาส"

        item_data = {
            "label": f"{clean_name} ({category})",
            "type": "weapon",
            "weapon_type": category,
            "price": max(0, int(price)),
            "atk_bonus": int(atk_bonus),
            "desc": (desc or "").strip() or f"อาวุธหมวด {category}",
            "image_url": resolved_url,
        }

        data.ITEMS[clean_name] = item_data
        custom_items = data.load_custom_items()
        custom_items[clean_name] = item_data
        data.save_custom_items(custom_items)

        embed = discord.Embed(
            title=f"สร้างอาวุธสำเร็จ: {clean_name}",
            description=item_data["desc"],
            color=discord.Color.from_rgb(138, 43, 226),
        )
        embed.add_field(name="หมวดอาวุธ", value=category, inline=True)
        embed.add_field(name="ATK Bonus", value=f"+{int(atk_bonus)}", inline=True)
        embed.add_field(name="ราคา", value=f"{max(0, int(price))} Gold", inline=True)
        embed.add_field(name="คลาสที่ถนัดสายนี้", value=fav_text, inline=False)

        if resolved_url:
            embed.set_image(url=resolved_url)

        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(WeaponCreatorCog(bot))