import discord
from discord import app_commands
from discord.ext import commands
import data


class CharacterCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="create_char", description="สร้างข้อมูลตัวละคร RPG เริ่มต้น")
    async def create_char(self, interaction: discord.Interaction):
        player = data.ensure_level_fields(data.get_user(interaction.user.id))
        data.save_data()
        await interaction.response.send_message(
            f"สร้างตัวละครให้ {interaction.user.mention} เรียบร้อยแล้ว! "
            f"(Lv.{player['level']} | HP {player['hp']}/{player['max_hp']} | Gold {player['gold']})"
        )

    @app_commands.command(name="idcard", description="ดูสถานะตัวละครปัจจุบัน")
    async def idcard(self, interaction: discord.Interaction):
        player = data.ensure_level_fields(data.get_user(interaction.user.id))
        embed = discord.Embed(
            title=f"บัตรประจำตัวนักผจญภัย: {interaction.user.display_name}",
            color=discord.Color.purple(),
        )
        embed.add_field(name="Level", value=str(player["level"]), inline=True)
        embed.add_field(name="EXP", value=f"{player['exp']}/{data.exp_for_next_level(player['level'])}", inline=True)
        embed.add_field(name="Gold", value=str(player["gold"]), inline=True)
        embed.add_field(name="HP", value=f"{player['hp']}/{player['max_hp']}", inline=True)
        embed.add_field(name="STR / DEF / SPD", value=f"{player['str']} / {player['def']} / {player['spd']}", inline=True)
        embed.add_field(name="ACC / MAG", value=f"{player['acc']} / {player['mag']}", inline=True)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(CharacterCog(bot))