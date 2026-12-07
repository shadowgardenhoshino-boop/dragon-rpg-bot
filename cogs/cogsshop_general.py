from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data


class ShopGeneralCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="shop", description="ดูรายการไอเทมและอาวุธในร้านค้า")
    @app_commands.describe(item_name="ระบุชื่อไอเทมเพื่อดูรายละเอียดและรูปภาพ")
    async def shop(self, interaction: discord.Interaction, item_name: Optional[str] = None):
        data.sync_items_with_custom()

        if item_name:
            matched_key = next(
                (k for k in data.ITEMS.keys() if k.lower() == item_name.strip().lower()),
                None,
            )
            if not matched_key:
                await interaction.response.send_message(
                    f"ไม่พบไอเทมชื่อ `{item_name}` ครับ",
                    ephemeral=True,
                )
                return

            info = data.ITEMS[matched_key]
            embed = discord.Embed(
                title=info.get("label", matched_key),
                description=info.get("desc", "-"),
                color=discord.Color.gold(),
            )
            embed.add_field(name="ประเภท", value=str(info.get("type", "item")), inline=True)
            embed.add_field(name="ราคา", value=f"{info.get('price', 0)} Gold", inline=True)

            if info.get("weapon_type"):
                embed.add_field(name="หมวดอาวุธ", value=str(info["weapon_type"]), inline=True)
            if info.get("atk_bonus") is not None:
                embed.add_field(name="โบนัส ATK", value=f"+{info['atk_bonus']}", inline=True)
            if info.get("def_bonus") is not None:
                embed.add_field(name="โบนัส DEF", value=f"+{info['def_bonus']}", inline=True)
            if info.get("heal_hp"):
                embed.add_field(name="ฟื้นฟู HP", value=f"+{info['heal_hp']}", inline=True)
            if info.get("heal_mp"):
                embed.add_field(name="ฟื้นฟู MP", value=f"+{info['heal_mp']}", inline=True)

            img_url = data.get_item_image(matched_key)
            if img_url:
                embed.set_image(url=img_url)

            await interaction.response.send_message(embed=embed)
            return

        embed = discord.Embed(
            title="ร้านค้าไอเทมและอาวุธ",
            description="พิมพ์ `/shop item_name:<ชื่อไอเทม>` เพื่อดูรูปและสเตตัสเต็ม ๆ ได้ครับ",
            color=discord.Color.gold(),
        )

        for name, info in data.ITEMS.items():
            cat_text = f" [{info['weapon_type']}]" if info.get("weapon_type") else ""
            stat_parts = []
            if info.get("atk_bonus"):
                stat_parts.append(f"ATK +{info['atk_bonus']}")
            if info.get("def_bonus"):
                stat_parts.append(f"DEF +{info['def_bonus']}")
            if info.get("heal_hp"):
                stat_parts.append(f"HP +{info['heal_hp']}")
            if info.get("heal_mp"):
                stat_parts.append(f"MP +{info['heal_mp']}")
            stat_line = " | ".join(stat_parts) if stat_parts else info.get("desc", "-")
            embed.add_field(
                name=f"{name}{cat_text} — {info.get('price', 0)}G",
                value=stat_line,
                inline=False,
            )

        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="buy", description="ซื้อไอเทมจากร้านค้า")
    @app_commands.describe(item_name="ชื่อไอเทมที่ต้องการซื้อ", amount="จำนวน")
    async def buy(self, interaction: discord.Interaction, item_name: str, amount: int = 1):
        data.sync_items_with_custom()
        qty = max(1, int(amount))

        matched_key = next(
            (k for k in data.ITEMS.keys() if k.lower() == item_name.strip().lower()),
            None,
        )
        if not matched_key:
            await interaction.response.send_message(f"ไม่พบไอเทม `{item_name}` ครับ", ephemeral=True)
            return

        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)
        if not player:
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ", ephemeral=True)
            return

        unit_price = int(data.ITEMS[matched_key].get("price", 0))
        total_cost = unit_price * qty
        gold = int(player.get("gold", 0))

        if gold < total_cost:
            await interaction.response.send_message(
                f"Gold ไม่พอครับ (ต้องใช้ {total_cost}G แต่มี {gold}G)",
                ephemeral=True,
            )
            return

        player["gold"] = gold - total_cost
        inv = player.setdefault("inventory", {})
        inv[matched_key] = int(inv.get(matched_key, 0)) + qty
        data.save_players(players)

        embed = discord.Embed(
            title="ซื้อไอเทมสำเร็จ",
            description=f"ได้รับ **{matched_key}** x{qty} (จ่าย {total_cost}G)",
            color=discord.Color.green(),
        )
        img_url = data.get_item_image(matched_key)
        if img_url:
            embed.set_thumbnail(url=img_url)

        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(ShopGeneralCog(bot))