import random
import discord
from discord.ext import commands
from data import (
    CLASSES,
    get_all_monsters,
    get_all_bosses,
    load_players,
    save_players,
    get_total_stats,
    get_skill_multiplier,
)


def process_level_up(p: dict) -> list[str]:
    notes = []
    while p["xp"] >= p["level"] * 100:
        p["xp"] -= p["level"] * 100
        p["level"] += 1
        p["stat_points"] += 3
        p["max_hp"] += 18
        p["max_mp"] += 12
        p["hp"] = p["max_hp"]
        p["mp"] = p["max_mp"]
        notes.append(f"🎉 **LEVEL UP!** เลเวลขึ้นเป็น **{p['level']}** และได้รับ `+3` แต้มอัปสเตตัส!")
    return notes


class CombatCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _fight(self, ctx: commands.Context, enemy: dict, is_boss: bool = False):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        if p["hp"] <= 10:
            return await ctx.send("HP ต่ำเกินไปครับ ใช้ `/use HP Potion` หรือ `/rest` พักฟื้นก่อน")

        p_atk, p_def = get_total_stats(p)
        c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
        s_mult = get_skill_multiplier(p)
        e_hp = enemy["hp"]
        turns = 0
        battle_log = []

        while p["hp"] > 0 and e_hp > 0 and turns < 18:
            turns += 1
            if p["mp"] >= c_info["skill_mp"] and turns % 2 == 1:
                p["mp"] -= c_info["skill_mp"]
                raw = int(p_atk * s_mult)
                dmg = max(8, raw - enemy["def"] + random.randint(-2, 5))
                e_hp -= dmg
                battle_log.append(f"T{turns}: ใช้สกิล **{c_info['skill']}** ใส่ {enemy['name']} แรง `{dmg}`! (ศัตรูเหลือ `{max(0, e_hp)}`)")
            else:
                dmg = max(5, p_atk - enemy["def"] + random.randint(-3, 5))
                e_hp -= dmg
                battle_log.append(f"T{turns}: โจมตี {enemy['name']} แรง `{dmg}` (ศัตรูเหลือ `{max(0, e_hp)}`)")

            if e_hp <= 0:
                break

            edmg = max(2, enemy["atk"] - p_def + random.randint(-2, 4))
            p["hp"] = max(0, p["hp"] - edmg)
            battle_log.append(f"T{turns}: {enemy['name']} โจมตีสวน `{edmg}` (คุณเหลือ `{p['hp']}` HP)")

        if e_hp <= 0:
            p["xp"] += enemy["xp"]
            p["gold"] += enemy["gold"]
            p["wins"] += 1
            drop_text = ""
            drop_rate = 0.70 if is_boss else 0.35
            if enemy.get("drop") and random.random() <= drop_rate:
                d_item = enemy["drop"]
                p["inventory"][d_item] = p["inventory"].get(d_item, 0) + 1
                drop_text = f"\n💎 ดรอปไอเทม: **{d_item} x1**"

            lvl_msgs = process_level_up(p)
            save_players(players)
            extra = ("\n" + "\n".join(lvl_msgs)) if lvl_msgs else ""
            await ctx.send(
                f"⚔️ ชนะ **{enemy['name']}**! ได้รับ `{enemy['xp']}` XP และ `{enemy['gold']:,}` ทอง{drop_text}{extra}\n"
                f"```text\n" + "\n".join(battle_log[-6:]) + "\n```"
            )
        else:
            save_players(players)
            await ctx.send(
                f"💀 พ่ายแพ้ต่อ **{enemy['name']}**! ใช้ `/use HP Potion` หรือ `/rest` เพื่อฟื้นพลัง\n"
                f"```text\n" + "\n".join(battle_log[-6:]) + "\n```"
            )

    @commands.hybrid_command(name="hunt", description="ออกล่ามอนสเตอร์ตามระดับเลเวล")
    async def hunt(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")
        lvl = players[uid]["level"]
        all_m = get_all_monsters()
        available = [m for m in all_m if m["min_lvl"] <= lvl] or [all_m[0]]
        await self._fight(ctx, dict(random.choice(available)), is_boss=False)

    @commands.hybrid_command(name="boss", description="ท้าสู้บอสมังกรประจำระดับเลเวล")
    async def boss(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")
        lvl = players[uid]["level"]
        all_b = get_all_bosses()
        available = [b for b in all_b if b["min_lvl"] <= lvl] or [all_b[0]]
        await self._fight(ctx, dict(random.choice(available)), is_boss=True)

    @commands.hybrid_command(name="rest", description="พักฟื้น HP และ MP เต็ม 100% (เสีย 30 ทอง)")
    async def rest(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")
        p = players[uid]
        if p["gold"] < 30:
            return await ctx.send("ต้องใช้ `30` ทองในการพักฟื้นครับ")
        p["gold"] -= 30
        p["hp"] = p["max_hp"]
        p["mp"] = p["max_mp"]
        save_players(players)
        await ctx.send("🏕️ พักฟื้นที่แคมป์เรียบร้อย! ฟื้นฟู HP และ MP เต็มแล้ว (จ่าย `30` ทอง)")


async def setup(bot: commands.Bot):
    await bot.add_cog(CombatCog(bot))