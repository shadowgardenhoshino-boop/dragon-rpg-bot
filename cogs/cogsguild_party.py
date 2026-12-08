import discord
from discord import app_commands
from discord.ext import commands
from data import load_players, save_players, load_guilds, save_guilds


class GuildPartyCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(name="guild_create", description="สร้างกิลด์ใหม่ (ใช้ 500 ทอง)")
    @app_commands.describe(guild_name="ชื่อกิลด์ที่ต้องการตั้ง")
    async def guild_create(self, ctx: commands.Context, guild_name: str):
        players = load_players()
        guilds = load_guilds()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        if p.get("guild"):
            return await ctx.send(f"คุณอยู่ในกิลด์ **{p['guild']}** อยู่แล้วครับ")
        if guild_name in guilds:
            return await ctx.send("มีชื่อกิลด์นี้ในระบบแล้วครับ")
        if p["gold"] < 500:
            return await ctx.send("ต้องใช้ `500` ทองในการก่อตั้งกิลด์ครับ")

        p["gold"] -= 500
        p["guild"] = guild_name
        guilds[guild_name] = {
            "leader": uid,
            "level": 1,
            "bank": 0,
            "members": [uid],
        }
        save_players(players)
        save_guilds(guilds)
        await ctx.send(f"🏰 ก่อตั้งกิลด์ **{guild_name}** สำเร็จ! สมาชิกทุกคนจะได้รับบัฟ `+2 ATK / +2 DEF` ต่อเลเวลกิลด์")

    @commands.hybrid_command(name="guild_join", description="เข้าร่วมกิลด์ที่มีอยู่")
    @app_commands.describe(guild_name="ชื่อกิลด์ที่ต้องการเข้าร่วม")
    async def guild_join(self, ctx: commands.Context, guild_name: str):
        players = load_players()
        guilds = load_guilds()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")
        if players[uid].get("guild"):
            return await ctx.send("คุณมีกิลด์อยู่แล้วครับ")
        if guild_name not in guilds:
            return await ctx.send("ไม่พบชื่อกิลด์นี้ครับ")

        players[uid]["guild"] = guild_name
        if uid not in guilds[guild_name]["members"]:
            guilds[guild_name]["members"].append(uid)
        save_players(players)
        save_guilds(guilds)
        await ctx.send(f"🤝 เข้าร่วมกิลด์ **{guild_name}** เรียบร้อยแล้ว!")

    @commands.hybrid_command(name="guild_donate", description="บริจาคทองเข้าคลังกิลด์เพื่ออัปเลเวลกิลด์")
    @app_commands.describe(amount="จำนวนทองที่ต้องการบริจาค")
    async def guild_donate(self, ctx: commands.Context, amount: int):
        if amount <= 0:
            return await ctx.send("จำนวนทองต้องมากกว่า 0 ครับ")

        players = load_players()
        guilds = load_guilds()
        uid = str(ctx.author.id)
        if uid not in players or not players[uid].get("guild"):
            return await ctx.send("คุณยังไม่ได้สังกัดกิลด์ใดครับ")

        p = players[uid]
        if p["gold"] < amount:
            return await ctx.send("ทองไม่พอครับ")

        g_name = p["guild"]
        g = guilds[g_name]
        p["gold"] -= amount
        g["bank"] += amount

        leveled = False
        while g["bank"] >= g["level"] * 1000:
            g["bank"] -= g["level"] * 1000
            g["level"] += 1
            leveled = True

        save_players(players)
        save_guilds(guilds)
        msg = f"💎 บริจาค `{amount:,}` ทองเข้าคลังกิลด์ **{g_name}** สำเร็จ!"
        if leveled:
            msg += f"\n🎉 **กิลด์อัปเลเวลเป็น Lv.{g['level']}!** สมาชิกทุกคนได้รับบัฟเพิ่มขึ้น!"
        await ctx.send(msg)

    @commands.hybrid_command(name="guild_info", description="ดูข้อมูลกิลด์ของคุณ")
    async def guild_info(self, ctx: commands.Context):
        players = load_players()
        guilds = load_guilds()
        uid = str(ctx.author.id)
        if uid not in players or not players[uid].get("guild"):
            return await ctx.send("คุณยังไม่มีกิลด์ครับ")

        g_name = players[uid]["guild"]
        g = guilds[g_name]
        embed = discord.Embed(
            title=f"🏰 กิลด์: {g_name} (Lv.{g['level']})",
            description=f"บัฟสมาชิก: `+{g['level']*2} ATK` / `+{g['level']*2} DEF`",
            color=discord.Color.blue(),
        )
        embed.add_field(name="👥 จำนวนสมาชิก", value=f"{len(g['members'])} คน", inline=True)
        embed.add_field(name="💰 คลังกิลด์", value=f"{g['bank']:,} / {g['level']*1000:,} ทอง", inline=True)
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(GuildPartyCog(bot))