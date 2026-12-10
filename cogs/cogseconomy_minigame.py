import random
import discord
from discord import app_commands
from discord.ext import commands
from data import load_players, save_players


class EconomyMinigameCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(name="pay", description="โอนทองให้ผู้เล่นอื่น")
    @app_commands.describe(member="ผู้รับทอง", amount="จำนวนทอง")
    async def pay(self, ctx: commands.Context, member: discord.Member, amount: int):
        if member.bot or member.id == ctx.author.id or amount <= 0:
            return await ctx.send("ระบุผู้รับและจำนวนทองให้ถูกต้องครับ")

        players = load_players()
        sid, tid = str(ctx.author.id), str(member.id)
        if sid not in players or tid not in players:
            return await ctx.send("ทั้งผู้ส่งและผู้รับต้องสร้างตัวละครก่อนครับ")

        if players[sid]["gold"] < amount:
            return await ctx.send("ทองไม่พอโอนครับ")

        players[sid]["gold"] -= amount
        players[tid]["gold"] += amount
        save_players(players)
        await ctx.send(f"💸 โอน `{amount:,}` ทองให้ **{member.display_name}** สำเร็จ!")

    @commands.hybrid_command(name="mine", description="ขุดเหมืองหาทองและแร่เหล็ก")
    async def mine(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        found_gold = random.randint(25, 75)
        p["gold"] += found_gold
        msg = f"⛏️ ขุดเหมืองได้ทอง `{found_gold}` ทอง"

        if random.random() <= 0.55:
            p["inventory"]["Iron Ore"] = p["inventory"].get("Iron Ore", 0) + 1
            msg += " และเจอ **Iron Ore x1**!"
        if random.random() <= 0.15:
            p["inventory"]["Magic Crystal"] = p["inventory"].get("Magic Crystal", 0) + 1
            msg += " แถมเจอ **Magic Crystal x1**!"

        save_players(players)
        await ctx.send(msg)

    @commands.hybrid_command(name="gamble", description="ทอยเต๋าเสี่ยงดวง (เดิมพันทอง 2 เท่า)")
    @app_commands.describe(bet="จำนวนทองที่ลงเดิมพัน")
    async def gamble(self, ctx: commands.Context, bet: int):
        if bet <= 0:
            return await ctx.send("ยอดเดิมพันต้องมากกว่า 0 ครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        if p["gold"] < bet:
            return await ctx.send("ทองไม่พอเดิมพันครับ")

        user_roll = random.randint(1, 100)
        bot_roll = random.randint(1, 100)
        if user_roll > bot_roll:
            p["gold"] += bet
            save_players(players)
            await ctx.send(f"🎲 คุณทอยได้ `{user_roll}` vs บอท `{bot_roll}` — **ชนะ!** รับเพิ่ม `{bet:,}` ทอง")
        else:
            p["gold"] -= bet
            save_players(players)
            await ctx.send(f"🎲 คุณทอยได้ `{user_roll}` vs บอท `{bot_roll}` — **แพ้!** เสีย `{bet:,}` ทอง")

    @commands.hybrid_command(name="leaderboard", description="ดูอันดับผู้เล่นเลเวลสูงสุด 10 อันดับ")
    async def leaderboard(self, ctx: commands.Context):
        players = load_players()
        if not players:
            return await ctx.send("ยังไม่มีข้อมูลผู้เล่นในระบบครับ")

        top = sorted(
            players.values(),
            key=lambda x: (x.get("level", 1), x.get("xp", 0), x.get("gold", 0)),
            reverse=True,
        )[:10]

        lines = [
            f"`#{i}` **{p['name']}** — Lv.{p['level']} ({p['class']}) | 💰 {p['gold']:,}"
            for i, p in enumerate(top, start=1)
        ]
        embed = discord.Embed(title="🏆 อันดับนักผจญภัย Dragon RPG", description="\n".join(lines), color=discord.Color.purple())
        await ctx.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(EconomyMinigameCog(bot))