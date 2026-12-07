import discord
from discord import app_commands
from discord.ext import commands
from data import ITEMS, load_players, save_players


class ShopGeneralCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(name="shop", description="เปิดร้านค้าทั่วไป")
    async def shop(self, ctx: commands.Context):
        embed = discord.Embed(
            title="🏪 ร้านค้าทั่วไป (General Shop)",
            description="ใช้ `/buy <ชื่อไอเทม> [จำนวน]` เพื่อซื้อ | `/equip <ชื่ออุปกรณ์>` เพื่อสวมใส่",
            color=discord.Color.green(),
        )
        for name, info in ITEMS.items():
            embed.add_field(
                name=f"{name} — 💰 {info['price']:,} ทอง",
                value=f"{info['desc']} *(ขายคืน {info['sell']:,} ทอง)*",
                inline=False,
            )
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="bag", description="เปิดดูกระเป๋าไอเทม")
    async def bag(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        inv = p.get("inventory", {})
        lines = [f"• **{k}** x{v}" for k, v in inv.items() if v > 0]
        embed = discord.Embed(
            title=f"🎒 กระเป๋าของ {p['name']}",
            description="\n".join(lines) if lines else "กระเป๋าว่างเปล่า",
            color=discord.Color.teal(),
        )
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="buy", description="ซื้อไอเทมจากร้านค้า")
    @app_commands.describe(item_name="ชื่อไอเทม", amount="จำนวน")
    async def buy(self, ctx: commands.Context, item_name: str, amount: int = 1):
        matched = next((k for k in ITEMS if k.lower() == item_name.lower()), None)
        if not matched or amount <= 0:
            return await ctx.send("ไม่พบไอเทมนี้ในร้านค้า หรือจำนวนไม่ถูกต้องครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        cost = ITEMS[matched]["price"] * amount
        if p["gold"] < cost:
            return await ctx.send(f"ทองไม่พอครับ (ต้องการ `{cost:,}` ทอง แต่มี `{p['gold']:,}` ทอง)")

        p["gold"] -= cost
        p["inventory"][matched] = p["inventory"].get(matched, 0) + amount
        save_players(players)
        await ctx.send(f"🛒 ซื้อ **{matched}** x{amount} สำเร็จ! จ่ายไป `{cost:,}` ทอง")

    @commands.hybrid_command(name="sell", description="ขายไอเทมในกระเป๋า")
    @app_commands.describe(item_name="ชื่อไอเทม", amount="จำนวน")
    async def sell(self, ctx: commands.Context, item_name: str, amount: int = 1):
        matched = next((k for k in ITEMS if k.lower() == item_name.lower()), None)
        if not matched or amount <= 0:
            return await ctx.send("ระบุชื่อไอเทมหรือจำนวนให้ถูกต้องครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        have = p["inventory"].get(matched, 0)
        if have < amount:
            return await ctx.send(f"มี **{matched}** ไม่พอขาย (มีอยู่ `{have}` ชิ้น)")

        earned = ITEMS[matched]["sell"] * amount
        p["inventory"][matched] = have - amount
        p["gold"] += earned
        save_players(players)
        await ctx.send(f"💰 ขาย **{matched}** x{amount} ได้รับ `{earned:,}` ทอง")

    @commands.hybrid_command(name="use", description="ใช้ไอเทมฟื้นฟู HP หรือ MP")
    @app_commands.describe(item_name="ชื่อไอเทมฟื้นฟู")
    async def use(self, ctx: commands.Context, item_name: str):
        matched = next((k for k in ITEMS if k.lower() == item_name.lower()), None)
        if not matched or ITEMS[matched]["type"] != "consumable":
            return await ctx.send("ไอเทมนี้ไม่สามารถกดใช้ได้ครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        if p["inventory"].get(matched, 0) <= 0:
            return await ctx.send(f"ไม่มี **{matched}** ในกระเป๋าครับ")

        info = ITEMS[matched]
        p["inventory"][matched] -= 1
        old_hp, old_mp = p["hp"], p["mp"]
        p["hp"] = min(p["max_hp"], p["hp"] + info["hp"])
        p["mp"] = min(p["max_mp"], p["mp"] + info["mp"])
        save_players(players)
        await ctx.send(f"🧪 ใช้ **{matched}** แล้ว! HP: `{old_hp} -> {p['hp']}` | MP: `{old_mp} -> {p['mp']}`")

    @commands.hybrid_command(name="equip", description="สวมใส่อาวุธหรือชุดเกราะจากกระเป๋า")
    @app_commands.describe(item_name="ชื่ออาวุธหรือชุดเกราะ")
    async def equip(self, ctx: commands.Context, item_name: str):
        matched = next((k for k in ITEMS if k.lower() == item_name.lower()), None)
        if not matched or ITEMS[matched]["type"] not in ("weapon", "armor"):
            return await ctx.send("ไอเทมนี้ไม่ใช่อาวุธหรือชุดเกราะครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        if p["inventory"].get(matched, 0) <= 0:
            return await ctx.send(f"คุณไม่มี **{matched}** ในกระเป๋าครับ")

        slot = ITEMS[matched]["type"]
        old_item = p.get(slot)
        p["inventory"][matched] -= 1
        if old_item:
            p["inventory"][old_item] = p["inventory"].get(old_item, 0) + 1

        p[slot] = matched
        p[f"{slot}_plus"] = 0
        save_players(players)
        await ctx.send(f"⚔️ สวมใส่ **{matched}** เรียบร้อยแล้ว!")


async def setup(bot: commands.Bot):
    await bot.add_cog(ShopGeneralCog(bot))