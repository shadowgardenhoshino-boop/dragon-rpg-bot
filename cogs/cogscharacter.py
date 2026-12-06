from datetime import datetime, timezone
import discord
from discord import app_commands
from discord.ext import commands
from data import CLASSES, load_players, save_players, get_total_stats, get_skill_multiplier


class CharacterCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(name="start", description="สร้างตัวละคร RPG (warrior, mage, rogue, paladin)")
    @app_commands.describe(hero_class="เลือกอาชีพ: warrior, mage, rogue, paladin")
    async def start(self, ctx: commands.Context, hero_class: str = "warrior"):
        key = hero_class.lower()
        if key not in CLASSES:
            return await ctx.send("เลือกอาชีพได้เฉพาะ `warrior`, `mage`, `rogue`, หรือ `paladin` ครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid in players:
            return await ctx.send(f"คุณมีตัวละคร **{players[uid]['name']}** (Lv.{players[uid]['level']} {players[uid]['class']}) อยู่แล้วครับ")

        c = CLASSES[key]
        players[uid] = {
            "name": ctx.author.display_name,
            "class_key": key,
            "class": c["label"],
            "level": 1,
            "xp": 0,
            "gold": 300,
            "hp": c["hp"],
            "max_hp": c["hp"],
            "mp": c["mp"],
            "max_mp": c["mp"],
            "atk": c["atk"],
            "def": c["def"],
            "spd": c["spd"],
            "stat_points": 0,
            "skill_level": 1,
            "wins": 0,
            "weapon": None,
            "weapon_plus": 0,
            "armor": None,
            "armor_plus": 0,
            "guild": None,
            "inventory": {"HP Potion": 3, "MP Potion": 2},
            "last_daily": None,
        }
        save_players(players)
        await ctx.send(f"🎉 สร้างตัวละคร **{ctx.author.display_name}** อาชีพ **{c['label']}** สำเร็จ! รับทุนเริ่มต้น `300` ทอง")

    @commands.hybrid_command(name="profile", description="ดูข้อมูลตัวละคร อุปกรณ์ สกิล และสเตตัสรวม")
    @app_commands.describe(member="ผู้เล่นที่ต้องการดู (เว้นว่างเพื่อดูของตัวเอง)")
    async def profile(self, ctx: commands.Context, member: discord.Member = None):
        target = member or ctx.author
        players = load_players()
        uid = str(target.id)
        if uid not in players:
            return await ctx.send(f"**{target.display_name}** ยังไม่ได้สร้างตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        total_atk, total_def = get_total_stats(p)
        need_xp = p["level"] * 100
        w_text = f"{p['weapon']} (+{p.get('weapon_plus', 0)})" if p.get("weapon") else "ไม่มี"
        a_text = f"{p['armor']} (+{p.get('armor_plus', 0)})" if p.get("armor") else "ไม่มี"
        c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
        s_lvl = p.get("skill_level", 1)
        s_mult = get_skill_multiplier(p)

        embed = discord.Embed(
            title=f"🛡️ {p['name']} — Lv.{p['level']} {p['class']}",
            description=f"กิลด์: **{p.get('guild') or 'ไม่มีกิลด์'}** | XP: `{p['xp']}/{need_xp}`",
            color=discord.Color.gold(),
        )
        embed.add_field(name="❤️ HP", value=f"{p['hp']}/{p['max_hp']}", inline=True)
        embed.add_field(name="🔷 MP", value=f"{p['mp']}/{p['max_mp']}", inline=True)
        embed.add_field(name="💰 ทอง", value=f"{p['gold']:,}", inline=True)
        embed.add_field(name="⚔️ ATK รวม", value=f"{total_atk} *(พื้นฐาน {p['atk']})*", inline=True)
        embed.add_field(name="🛡️ DEF รวม", value=f"{total_def} *(พื้นฐาน {p['def']})*", inline=True)
        embed.add_field(name="⚡ SPD", value=str(p["spd"]), inline=True)
        embed.add_field(name="🗡️ อาวุธ", value=w_text, inline=True)
        embed.add_field(name="🦺 ชุดเกราะ", value=a_text, inline=True)
        embed.add_field(name="✨ แต้มอัปสเตตัส", value=f"{p['stat_points']} แต้ม", inline=True)
        embed.add_field(name="🔮 สกิลประจำอาชีพ", value=f"**{c_info['skill']}** (Lv.{s_lvl} | ตัวคูณ `x{s_mult}`)", inline=False)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="skills", description="ดูข้อมูลสกิลประจำอาชีพและเลเวลสกิลปัจจุบัน")
    async def skills(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
        s_lvl = p.get("skill_level", 1)
        s_mult = get_skill_multiplier(p)
        up_cost = s_lvl * 200

        embed = discord.Embed(
            title=f"🔮 สกิลของ {p['name']} ({p['class']})",
            description=f"**{c_info['skill']}** — {c_info['skill_desc']}",
            color=discord.Color.purple(),
        )
        embed.add_field(name="ระดับสกิล", value=f"Lv.{s_lvl}", inline=True)
        embed.add_field(name="ตัวคูณดาเมจ", value=f"`x{s_mult}` ATK", inline=True)
        embed.add_field(name="ค่าใช้ MP", value=f"`{c_info['skill_mp']}` MP", inline=True)
        embed.add_field(name="ค่าอัปสกิลขั้นถัดไป", value=f"`{up_cost:,}` ทอง (`/skill_up`)", inline=False)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="skill_up", description="อัปเลเวลสกิลประจำอาชีพให้แรงขึ้น")
    async def skill_up(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        s_lvl = p.get("skill_level", 1)
        if s_lvl >= 10:
            return await ctx.send("สกิลประจำอาชีพอัปถึงเลเวลสูงสุด `Lv.10` แล้วครับ!")

        cost = s_lvl * 200
        if p["gold"] < cost:
            return await ctx.send(f"ทองไม่พออัปสกิลครับ (ต้องการ `{cost:,}` ทอง แต่มี `{p['gold']:,}` ทอง)")

        p["gold"] -= cost
        p["skill_level"] = s_lvl + 1
        new_mult = get_skill_multiplier(p)
        save_players(players)

        c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
        await ctx.send(
            f"✨ อัปสกิล **{c_info['skill']}** เป็น **Lv.{p['skill_level']}** สำเร็จ! ตัวคูณดาเมจเพิ่มเป็น `x{new_mult}`"
        )

    @commands.hybrid_command(name="alloc", description="อัปแต้มสเตตัส (hp, mp, atk, def, spd)")
    @app_commands.describe(stat="สเตตัส: hp, mp, atk, def, spd", points="จำนวนแต้ม")
    async def alloc(self, ctx: commands.Context, stat: str, points: int = 1):
        stat = stat.lower()
        if points <= 0:
            return await ctx.send("จำนวนแต้มต้องมากกว่า 0 ครับ")

        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        if p["stat_points"] < points:
            return await ctx.send(f"แต้มไม่พอครับ (มี `{p['stat_points']}` แต้ม)")

        mapping = {
            "hp": ("max_hp", 20, "hp"),
            "mp": ("max_mp", 15, "mp"),
            "atk": ("atk", 3, None),
            "def": ("def", 2, None),
            "spd": ("spd", 2, None),
        }
        if stat not in mapping:
            return await ctx.send("เลือกได้เฉพาะ `hp`, `mp`, `atk`, `def`, `spd` ครับ")

        main_k, gain, cur_k = mapping[stat]
        p["stat_points"] -= points
        p[main_k] += gain * points
        if cur_k:
            p[cur_k] = min(p[main_k], p[cur_k] + gain * points)
        save_players(players)
        await ctx.send(f"อัป **{stat.upper()}** +{gain * points} สำเร็จ! (เหลือ `{p['stat_points']}` แต้ม)")

    @commands.hybrid_command(name="daily", description="รับรางวัลรายวัน")
    async def daily(self, ctx: commands.Context):
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ")

        p = players[uid]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if p.get("last_daily") == today:
            return await ctx.send("วันนี้รับรางวัลรายวันไปแล้วครับ พรุ่งนี้ค่อยมารับใหม่นะ")

        gold = 180 + p["level"] * 30
        p["gold"] += gold
        p["last_daily"] = today
        p["inventory"]["HP Potion"] = p["inventory"].get("HP Potion", 0) + 2
        save_players(players)
        await ctx.send(f"🎁 รับรางวัลรายวันสำเร็จ! ได้รับ **{gold:,}** ทอง และ **HP Potion x2**")


async def setup(bot: commands.Bot):
    await bot.add_cog(CharacterCog(bot))