import random
import discord
from discord import app_commands
from discord.ext import commands
from data import CRAFT_RECIPES, load_players, save_players


class BlacksmithCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(name="recipes", description="ดูสูตรคราฟต์อาวุธและไอเทมพิเศษ")
    async def recipes(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🔨 โรงตีเหล็ก — สูตรคราฟต์",
            description="ใช้ `/craft <ชื่อไอเทม>` เพื่อสร้างอุปกรณ์",
            color=discord.Color.orange(),
        )
        for name, req in CRAFT_RECIPES.items():
            gold_cost = req.get("gold", 0)
            materials_dict = req.get("materials", {})
            mats = ", ".join(f"{m} x{q}" for m, q in materials_dict.items()) or "ไม่มี"
            embed.add_field(
            name=f"{name} (ค่าตี `{gold_cost:,}` ทอง)",
            value=f"วัตถุดิบ: {mats}",
            inline=False,
        )
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="craft", description="คราฟต์ไอเทมหรืออาวุธจากวัตถุดิบ")
    @app_commands.describe(item_name="ชื่อไอเทมตามสูตรใน /recipes")
    async def craft(self, ctx: commands.Context, item_name: str):
        matched = next((k for k in CRAFT_RECIPES if k.lower() == item_name.lower()), None)
        if not matched:
            return await ctx.send("ไม่พบสูตรคราฟต์นี้ ลองเช็กด้วย `/recipes` ครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        req = CRAFT_RECIPES[matched]
        if p["gold"] < req["gold"]:
            return await ctx.send(f"ทองไม่พอครับ ต้องการ `{req['gold']:,}` ทอง")

        for mat, qty in req["materials"].items():
            if p["inventory"].get(mat, 0) < qty:
                return await ctx.send(f"วัตถุดิบ **{mat}** ไม่พอครับ (ต้องการ `{qty}` ชิ้น)")

        p["gold"] -= req["gold"]
        for mat, qty in req["materials"].items():
            p["inventory"][mat] -= qty

        p["inventory"][matched] = p["inventory"].get(matched, 0) + 1
        save_players(players)
        await ctx.send(f"🔥 ตีสร้าง **{matched}** สำเร็จ! ไอเทมถูกเก็บเข้ากระเป๋าแล้ว")

    @commands.hybrid_command(name="upgrade", description="ตีบวกอาวุธหรือชุดเกราะที่สวมใส่อยู่ (weapon / armor)")
    @app_commands.describe(slot="เลือกส่วนที่ต้องการตีบวก: weapon หรือ armor")
    async def upgrade(self, ctx: commands.Context, slot: str = "weapon"):
        slot = slot.lower()
        if slot not in ("weapon", "armor"):
            return await ctx.send("ระบุได้เฉพาะ `weapon` หรือ `armor` ครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        item = p.get(slot)
        if not item:
            return await ctx.send(f"คุณยังไม่ได้สวมใส่ `{slot}` ครับ")

        cur_plus = p.get(f"{slot}_plus", 0)
        if cur_plus >= 10:
            return await ctx.send(f"**{item}** ตีบวกถึงระดับสูงสุด `+10` แล้วครับ!")

        cost_gold = (cur_plus + 1) * 120
        if p["gold"] < cost_gold or p["inventory"].get("Iron Ore", 0) < 1:
            return await ctx.send(f"ต้องใช้ `{cost_gold:,}` ทอง และ **Iron Ore x1** เพื่อตีบวก +{cur_plus + 1}")

        p["gold"] -= cost_gold
        p["inventory"]["Iron Ore"] -= 1

        chance = max(0.30, 0.90 - cur_plus * 0.06)
        if random.random() <= chance:
            p[f"{slot}_plus"] = cur_plus + 1
            save_players(players)
            await ctx.send(f"✨ ตีบวกสำเร็จ! **{item}** อัปเกรดเป็น **+{cur_plus + 1}** (โอกาสสำเร็จ {int(chance*100)}%)")
        else:
            save_players(players)
            await ctx.send(f"💥 ตีบวกล้มเหลว! **{item}** ยังอยู่ที่ **+{cur_plus}** (เสียทองและแร่เหล็ก)")


async def setup(bot: commands.Bot):
    await bot.add_cog(BlacksmithCog(bot))