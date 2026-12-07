import random
import discord
from discord.ext import commands
from data import (
    CLASSES,
    MONSTERS,
    BOSSES,
    load_players,
    save_players,
    get_total_stats,
    get_skill_multiplier,
    get_luck_bonuses,
    get_reflex_dodge,
)
from ui_frame import make_frame


def _pick_enemy(level: int, is_boss: bool = False) -> dict:
    pool = BOSSES if is_boss else MONSTERS
    if not pool:
        return {
            "name": "Shadow Slime",
            "level": max(1, level),
            "hp": 80 + level * 20,
            "atk": 12 + level * 3,
            "def": 4 + level * 2,
            "spd": 8 + level,
            "xp": 45 + level * 15,
            "gold": 50 + level * 20,
            "drop": "HP Potion",
        }
    suitable = [m for m in pool if abs(m.get("level", 1) - level) <= (5 if is_boss else 3)]
    chosen = random.choice(suitable or pool).copy()
    scale = 1.0 + max(0, level - chosen.get("level", 1)) * 0.12
    chosen["hp"] = int(chosen["hp"] * scale)
    chosen["atk"] = int(chosen["atk"] * scale)
    chosen["def"] = int(chosen["def"] * scale)
    chosen["xp"] = int(chosen["xp"] * scale)
    chosen["gold"] = int(chosen["gold"] * scale)
    return chosen


def _apply_xp_and_levelup(p: dict, gained_xp: int) -> list[str]:
    messages = []
    p["xp"] += gained_xp
    while p["xp"] >= p["level"] * 100:
        p["xp"] -= p["level"] * 100
        p["level"] += 1
        p["stat_points"] += 3
        p["max_hp"] += 25
        p["max_mp"] += 15
        p["hp"] = p["max_hp"]
        p["mp"] = p["max_mp"]
        messages.append(
            f"🎉 **เลเวลอัปเป็น Lv.{p['level']}!** ได้รับ `+3` แต้มสเตตัส และฟื้นฟู HP/MP เต็ม!"
        )
    return messages


def _run_battle(p: dict, enemy: dict, is_boss: bool = False) -> tuple[bool, list[str], dict]:
    p_name = p.get("rp_name") or p["name"]
    e_name = enemy["name"]
    total_atk, total_def = get_total_stats(p)
    p_spd = p.get("spd", 10)
    e_spd = enemy.get("spd", 8)

    c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
    skill_name = c_info["skill"]
    skill_mp = c_info["skill_mp"]
    skill_mult = get_skill_multiplier(p)

    crit_chance, drop_bonus = get_luck_bonuses(p)
    dodge_chance = get_reflex_dodge(p)

    e_hp = enemy["hp"]
    e_atk = enemy["atk"]
    e_def = enemy["def"]

    logs: list[str] = []
    player_first = p_spd >= e_spd

    for turn in range(1, 16):
        if p["hp"] <= 0 or e_hp <= 0:
            break

        order = ["player", "enemy"] if player_first else ["enemy", "player"]
        for actor in order:
            if p["hp"] <= 0 or e_hp <= 0:
                break

            if actor == "player":
                is_crit = (random.random() * 100) < crit_chance
                crit_mult = 1.5 if is_crit else 1.0
                crit_tag = " 💥**CRIT!**" if is_crit else ""

                if p["mp"] >= skill_mp and turn % 2 == 1:
                    p["mp"] -= skill_mp
                    raw = total_atk * skill_mult * crit_mult
                    dmg = max(1, int(raw - (e_def * 0.4)))
                    e_hp = max(0, e_hp - dmg)
                    logs.append(
                        f"• เทิร์น {turn}: **{p_name}** ใช้ **{skill_name}**{crit_tag} สร้างดาเมจ `{dmg}` *(MP {p['mp']}/{p['max_mp']})*"
                    )
                else:
                    raw = total_atk * random.uniform(0.95, 1.15) * crit_mult
                    dmg = max(1, int(raw - (e_def * 0.5)))
                    e_hp = max(0, e_hp - dmg)
                    logs.append(f"• เทิร์น {turn}: **{p_name}** โจมตี{crit_tag} สร้างดาเมจ `{dmg}`")
            else:
                if (random.random() * 100) < dodge_chance:
                    counter_dmg = max(1, int(total_atk * 0.45))
                    e_hp = max(0, e_hp - counter_dmg)
                    logs.append(
                        f"• เทิร์น {turn}: 💨 **{p_name}** ตอบสนองไวหลบการโจมตีของ **{e_name}** พ้น และสวนกลับ `{counter_dmg}`!"
                    )
                else:
                    raw = e_atk * random.uniform(0.9, 1.12)
                    dmg = max(1, int(raw - (total_def * 0.5)))
                    p["hp"] = max(0, p["hp"] - dmg)
                    logs.append(f"• เทิร์น {turn}: **{e_name}** โจมตีใส่ **{p_name}** ดาเมจ `{dmg}`")

    if e_hp <= 0:
        p["wins"] = p.get("wins", 0) + 1
        gained_xp = enemy["xp"]
        gained_gold = enemy["gold"]
        p["gold"] += gained_gold

        drop_item = enemy.get("drop")
        dropped_text = ""
        base_drop_chance = 85.0 if is_boss else 45.0
        final_drop_chance = min(100.0, base_drop_chance + drop_bonus)
        if drop_item and (random.random() * 100) < final_drop_chance:
            p["inventory"][drop_item] = p["inventory"].get(drop_item, 0) + 1
            dropped_text = f"\n🎁 ดรอปไอเทม: **{drop_item} x1** *(โอกาส {final_drop_chance:.1f}%)*"

        lvl_msgs = _apply_xp_and_levelup(p, gained_xp)
        return True, logs, {
            "won": True,
            "xp": gained_xp,
            "gold": gained_gold,
            "dropped_text": dropped_text,
            "lvl_msgs": lvl_msgs,
        }

    if p["hp"] <= 0:
        p["hp"] = 1

    return False, logs, {"won": False, "xp": 0, "gold": 0, "dropped_text": "", "lvl_msgs": []}


class CombatCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _fight_flow(self, ctx: commands.Context, is_boss: bool):
        await ctx.defer()
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ยังไม่มีตัวละคร",
                    "กรุณาสร้างตัวละครด้วย `/start` ก่อนออกล่าครับ",
                    color=discord.Color.orange(),
                )
            )

        p = players[uid]
        if p["hp"] <= 1:
            return await ctx.send(
                embed=make_frame(
                    "🩸 พลังชีวิตต่ำเกินไป",
                    "HP ของคุณเหลือน้อยเกินไป ใช้ `/rest` เพื่อพักฟื้น หรือ `/use HP Potion` ก่อนครับ",
                    color=discord.Color.red(),
                )
            )

        enemy = _pick_enemy(p["level"], is_boss=is_boss)
        won, logs, reward = _run_battle(p, enemy, is_boss=is_boss)
        save_players(players)

        p_name = p.get("rp_name") or p["name"]
        header_icon = "👑" if is_boss else "⚔️"
        title = f"{header_icon} {'ศึกบอส' if is_boss else 'การล่า'}: {p_name} ปะทะ {enemy['name']} (Lv.{enemy.get('level', 1)})"

        shown_logs = "\n".join(logs[-10:]) if logs else "ไม่มีบันทึกการต่อสู้"
        if won:
            lvl_text = ("\n" + "\n".join(reward["lvl_msgs"])) if reward["lvl_msgs"] else ""
            desc = (
                f"{shown_logs}\n\n"
                f"🏆 **ชัยชนะ!** ได้รับ `+{reward['xp']:,} XP` และ `+{reward['gold']:,} ทอง`"
                f"{reward['dropped_text']}{lvl_text}"
            )
            color = discord.Color.gold() if is_boss else discord.Color.green()
        else:
            desc = (
                f"{shown_logs}\n\n"
                f"💀 **พ่ายแพ้!** พลังชีวิตฟื้นกลับที่ `1 HP` ใช้ `/rest` เพื่อพักฟื้นก่อนสู้ต่อครับ"
            )
            color = discord.Color.red()

        footer = (
            f"HP: {p['hp']:,}/{p['max_hp']:,} • MP: {p['mp']:,}/{p['max_mp']:,} • ทอง: {p['gold']:,}"
        )
        await ctx.send(embed=make_frame(title=title, description=desc, footer=footer, color=color))

    @commands.hybrid_command(name="hunt", description="ออกล่ามอนสเตอร์เก็บ XP ทอง และไอเทม")
    async def hunt(self, ctx: commands.Context):
        await self._fight_flow(ctx, is_boss=False)

    @commands.hybrid_command(name="boss", description="ท้าสู้บอสประจำระดับเลเวลเพื่อลุ้นของดรอปหายาก")
    async def boss(self, ctx: commands.Context):
        await self._fight_flow(ctx, is_boss=True)

    @commands.hybrid_command(name="rest", description="พักฟื้นพลังชีวิต (HP) และมานา (MP) ให้เต็ม")
    async def rest(self, ctx: commands.Context):
        await ctx.defer()
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ยังไม่มีตัวละคร",
                    "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ",
                    color=discord.Color.orange(),
                )
            )

        p = players[uid]
        p["hp"] = p["max_hp"]
        p["mp"] = p["max_mp"]
        save_players(players)

        p_name = p.get("rp_name") or p["name"]
        await ctx.send(
            embed=make_frame(
                "🏕️ พักฟื้นเรียบร้อย",
                f"**{p_name}** พักผ่อนจนฟื้นฟู **HP (`{p['max_hp']:,}`)** และ **MP (`{p['max_mp']:,}`)** เต็มแล้ว!",
                footer="พร้อมออกผจญภัยต่อได้ทันที",
                color=discord.Color.teal(),
            )
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(CombatCog(bot))