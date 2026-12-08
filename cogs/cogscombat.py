import random
import uuid
from typing import Dict, Optional
import discord
from discord import app_commands
from discord.ext import commands

import data

ACTIVE_BATTLES: Dict[str, dict] = {}


def _calc_damage(atk: float, defense: float, multiplier: float = 1.0) -> int:
    raw = (atk * multiplier) - (defense * 0.4)
    return max(1, int(round(raw)))


def _roll_dodge_score(ref: int, spd: int) -> float:
    # แต้มหลบคำนวณจากค่า REF + โบนัสเล็กน้อยจาก SPD + ลูกเต๋า (0.0 - 4.0)
    base = (ref * 0.15) + (spd * 0.05) + random.uniform(0.0, 4.0)
    return round(base, 2)


def _check_dodge_success(dodge_score: float, dodge_req: float) -> bool:
    # กติกา: แต้มหลบต้อง "มากกว่า" แต้มเงื่อนไขของสกิล เช่น รัศมี 2m ต้องหลบได้ > 2 แต้ม
    return dodge_score > dodge_req


def build_battle_embed(battle: dict) -> discord.Embed:
    mob = battle["mob"]
    player = battle["player"]
    mode_label = "🏹 ล่ามอนสเตอร์ (Hunt)" if battle["source"] == "hunt" else ("⚡ ซุ้มโจมตี (Ambush)" if battle["source"] == "ambush" else "👑 เสกโจมตี (Puppet)")

    embed = discord.Embed(
        title=f"{mode_label} — {player['name']} vs {mob['name']}",
        description=battle.get("last_log", "การต่อสู้เริ่มต้นขึ้นแล้ว! เลือกการกระทำด้านล่าง"),
        color=discord.Color.red() if battle["source"] == "ambush" else discord.Color.gold(),
    )
    embed.add_field(
        name=f"🛡️ {player['name']} (Lv.{player['level']})",
        value=(
            f"HP: **{max(0, player['hp'])}/{player['max_hp']}**\n"
            f"MP: **{max(0, player['mp'])}/{player['max_mp']}**\n"
            f"ATK `{player['atk']}` | DEF `{player['def']}` | SPD `{player['spd']}` | REF `{player['ref']}`"
        ),
        inline=True,
    )
    embed.add_field(
        name=f"👾 {mob['name']} (Lv.{mob['level']})",
        value=(
            f"HP: **{max(0, mob['hp'])}/{mob['max_hp']}**\n"
            f"ATK `{mob['atk']}` | DEF `{mob['def']}` | SPD `{mob.get('spd', 0)}` | REF `{mob.get('ref', 0)}`"
        ),
        inline=True,
    )

    if battle.get("pending_skill"):
        sk = battle["pending_skill"]
        embed.add_field(
            name="⚠️ สกิลที่กำลังเล็งใส่คุณ",
            value=f"**{sk['name']}** | รัศมี `{sk.get('radius_m', 2.0)}m` | ต้องหลบ `> {sk.get('dodge_req', 2.0)}` แต้ม",
            inline=False,
        )

    ctrl_text = "ผู้คุมสั่งการเอง (Manual)" if battle.get("controlled_by_admin") else "อัตโนมัติ (AI)"
    embed.set_footer(text=f"Battle ID: {battle['id']} | เทิร์นที่ {battle['turn']} | โหมดมอนสเตอร์: {ctrl_text}")
    if mob.get("image"):
        embed.set_image(url=mob["image"])
    return embed


async def _monster_auto_turn(battle: dict) -> str:
    mob = battle["mob"]
    player = battle["player"]
    skills = mob.get("skills", [])

    chosen_skill = None
    for sk in skills:
        if random.random() <= float(sk.get("chance", 0.35)):
            chosen_skill = sk
            break

    if chosen_skill:
        radius_m = float(chosen_skill.get("radius_m", 2.0))
        dodge_req = float(chosen_skill.get("dodge_req", radius_m))
        dmg = _calc_damage(mob["atk"], player["def"], float(chosen_skill.get("multiplier", 1.4)))

        if battle.get("dodging_next"):
            battle["dodging_next"] = False
            score = _roll_dodge_score(player["ref"], player["spd"])
            if _check_dodge_success(score, dodge_req):
                return f"🌀 **{mob['name']}** ใช้สกิล **{chosen_skill['name']}** (รัศมี `{radius_m}m`, เกณฑ์ `> {dodge_req}`) แต่คุณหลบได้ `{score}` แต้ม -> **หลบพ้น!**"
            player["hp"] -= dmg
            return f"💥 **{mob['name']}** ใช้สกิล **{chosen_skill['name']}** (รัศมี `{radius_m}m`, เกณฑ์ `> {dodge_req}`) คุณหลบได้ `{score}` แต้ม (**ไม่พ้นเกณฑ์**) โดน **{dmg}** ดาเมจ!"

        player["hp"] -= dmg
        return f"🔥 **{mob['name']}** ใช้สกิล **{chosen_skill['name']}** (รัศมี `{radius_m}m`, หลบต้อง `> {dodge_req}`) ทำดาเมจ **{dmg}**!"

    dmg = _calc_damage(mob["atk"], player["def"], 1.0)
    if battle.get("dodging_next"):
        battle["dodging_next"] = False
        score = _roll_dodge_score(player["ref"], player["spd"])
        if _check_dodge_success(score, 1.5):
            return f"💨 **{mob['name']}** โจมตีปกติ แต่คุณหลบได้ `{score}` แต้ม (`> 1.5`) -> **หลบพ้น!**"
        half_dmg = max(1, dmg // 2)
        player["hp"] -= half_dmg
        return f"🛡️ **{mob['name']}** โจมตีปกติ คุณหลบได้ `{score}` แต้ม (`<= 1.5`) โดนครึ่งหนึ่ง **{half_dmg}** ดาเมจ!"

    player["hp"] -= dmg
    return f"👾 **{mob['name']}** โจมตีปกติใส่คุณ ทำดาเมจ **{dmg}**!"


class BattleView(discord.ui.View):
    def __init__(self, battle_id: str, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.battle_id = battle_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        battle = ACTIVE_BATTLES.get(self.battle_id)
        if not battle:
            await interaction.response.send_message("การต่อสู้นี้จบลงหรือหมดอายุแล้วครับ", ephemeral=True)
            return False
        if interaction.user.id != battle["player_id"]:
            await interaction.response.send_message("ปุ่มนี้เฉพาะผู้เล่นที่เป็นเจ้าของฉากต่อสู้ครับ", ephemeral=True)
            return False
        return True

    async def _finish_check_and_render(self, interaction: discord.Interaction, battle: dict, log_msg: str):
        battle["last_log"] = log_msg
        mob = battle["mob"]
        player = battle["player"]

        if mob["hp"] <= 0:
            mob["hp"] = 0
            battle["last_log"] = f"{log_msg}\n🏆 **ชนะการต่อสู้!** เอาชนะ **{mob['name']}** ได้สำเร็จ!"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await interaction.response.edit_message(embed=build_battle_embed(battle), view=None)
            return

        if player["hp"] <= 0:
            player["hp"] = 0
            battle["last_log"] = f"{log_msg}\n💀 **พ่ายแพ้!** คุณถูก **{mob['name']}** โค่นลงแล้ว"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await interaction.response.edit_message(embed=build_battle_embed(battle), view=None)
            return

        battle["turn"] += 1
        await interaction.response.edit_message(embed=build_battle_embed(battle), view=self)

    @discord.ui.button(label="ตีสวน", style=discord.ButtonStyle.danger, emoji="⚔️")
    async def counter_attack(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        player = battle["player"]
        mob = battle["mob"]

        dmg = _calc_damage(player["atk"], mob["def"], 1.0)
        mob["hp"] -= dmg
        msg = f"⚔️ **{player['name']}** ตีสวนใส่ **{mob['name']}** ทำดาเมจ **{dmg}**!"

        if mob["hp"] > 0 and not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif mob["hp"] > 0 and battle.get("controlled_by_admin"):
            msg += "\n👑 *รอผู้คุมสั่งการฝั่งมอนสเตอร์ผ่าน `/puppet_move`*"

        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="หลบ", style=discord.ButtonStyle.primary, emoji="🌀")
    async def dodge_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        player = battle["player"]
        mob = battle["mob"]

        pending = battle.get("pending_skill")
        if pending:
            radius_m = float(pending.get("radius_m", 2.0))
            dodge_req = float(pending.get("dodge_req", radius_m))
            score = _roll_dodge_score(player["ref"], player["spd"])
            battle["pending_skill"] = None
            if _check_dodge_success(score, dodge_req):
                msg = f"🌀 หลบสกิล **{pending['name']}** (รัศมี `{radius_m}m`, ต้อง `> {dodge_req}`) ได้ `{score}` แต้ม -> **หลบพ้น!**"
            else:
                dmg = _calc_damage(mob["atk"], player["def"], float(pending.get("multiplier", 1.4)))
                player["hp"] -= dmg
                msg = f"💥 หลบสกิล **{pending['name']}** (รัศมี `{radius_m}m`, ต้อง `> {dodge_req}`) ได้ `{score}` แต้ม (**ไม่พ้นเกณฑ์**) โดน **{dmg}** ดาเมจ!"
            await self._finish_check_and_render(interaction, battle, msg)
            return

        battle["dodging_next"] = True
        msg = f"🌀 **{player['name']}** เตรียมตัวหลบ! (แต้มหลบต้อง **มากกว่า** เงื่อนไขของสกิล/รัศมี)"
        if not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        else:
            msg += "\n👑 *รอผู้คุมสั่งการฝั่งมอนสเตอร์ผ่าน `/puppet_move`*"
        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="ใช้สกิล", style=discord.ButtonStyle.blurple, emoji="✨")
    async def use_skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        player = battle["player"]
        mob = battle["mob"]
        skills = player.get("skills", [])

        if not skills:
            dmg = _calc_damage(player["atk"], mob["def"], 1.35)
            mob["hp"] -= dmg
            msg = f"✨ **{player['name']}** ใช้ท่าพลังพื้นฐาน (รัศมี `1.5m`) ทำดาเมจ **{dmg}**!"
        else:
            sk = skills[0]
            mp_cost = int(sk.get("mp_cost", 0))
            if player["mp"] < mp_cost:
                await interaction.response.send_message("MP ไม่พอใช้สกิลครับ!", ephemeral=True)
                return
            player["mp"] -= mp_cost
            dmg = _calc_damage(player["atk"], mob["def"], float(sk.get("multiplier", 1.5)))
            mob["hp"] -= dmg
            msg = f"✨ **{player['name']}** ใช้สกิล **{sk['name']}** (รัศมี `{sk.get('radius_m', 2.0)}m`, ใช้ MP `{mp_cost}`) ทำดาเมจ **{dmg}**!"

        if mob["hp"] > 0 and not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif mob["hp"] > 0 and battle.get("controlled_by_admin"):
            msg += "\n👑 *รอผู้คุมสั่งการฝั่งมอนสเตอร์ผ่าน `/puppet_move`*"

        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="กินยา", style=discord.ButtonStyle.success, emoji="🧪")
    async def drink_potion(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        player = battle["player"]

        heal_hp = max(20, int(player["max_hp"] * 0.3))
        heal_mp = max(10, int(player["max_mp"] * 0.25))
        player["hp"] = min(player["max_hp"], player["hp"] + heal_hp)
        player["mp"] = min(player["max_mp"], player["mp"] + heal_mp)

        msg = f"🧪 **{player['name']}** กินยาฟื้นฟู **+{heal_hp} HP** และ **+{heal_mp} MP**!"
        if not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        else:
            msg += "\n👑 *รอผู้คุมสั่งการฝั่งมอนสเตอร์ผ่าน `/puppet_move`*"

        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="วิ่งหนี", style=discord.ButtonStyle.secondary, emoji="🏃")
    async def run_away(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        player = battle["player"]
        mob = battle["mob"]

        chance = 0.65 if player["spd"] >= mob.get("spd", 0) else 0.45
        if random.random() <= chance:
            battle["last_log"] = f"🏃 **{player['name']}** วิ่งหนีออกจากฉากต่อสู้สำเร็จ!"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await interaction.response.edit_message(embed=build_battle_embed(battle), view=None)
            return

        msg = f"🚫 **{player['name']}** พยายามวิ่งหนีแต่ไม่สำเร็จ!"
        if not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        await self._finish_check_and_render(interaction, battle, msg)


async def start_battle(
    channel: discord.abc.Messageable,
    user: discord.abc.User,
    mob_template: dict,
    source: str = "hunt",
    controlled_by_admin: bool = False,
    admin_id: Optional[int] = None,
) -> dict:
    players_db = data._load_json("players", {})
    p_raw = players_db.get(str(user.id), {})
    p_skills = p_raw.get("skills", [])

    battle_id = uuid.uuid4().hex[:8]
    mob_copy = {
        "name": mob_template.get("name", "มอนสเตอร์"),
        "level": int(mob_template.get("level", 1)),
        "hp": int(mob_template.get("hp", mob_template.get("max_hp", 100))),
        "max_hp": int(mob_template.get("max_hp", mob_template.get("hp", 100))),
        "atk": int(mob_template.get("atk", 15)),
        "def": int(mob_template.get("def", 5)),
        "spd": int(mob_template.get("spd", 10)),
        "ref": int(mob_template.get("ref", 10)),
        "image": mob_template.get("image", ""),
        "skills": list(mob_template.get("skills", [])),
    }

    player_state = {
        "name": p_raw.get("name", user.display_name),
        "level": int(p_raw.get("level", 1)),
        "hp": int(p_raw.get("hp", 150)),
        "max_hp": int(p_raw.get("max_hp", 150)),
        "mp": int(p_raw.get("mp", 60)),
        "max_mp": int(p_raw.get("max_mp", 60)),
        "atk": int(p_raw.get("atk", 25)),
        "def": int(p_raw.get("def", 10)),
        "spd": int(p_raw.get("spd", 12)),
        "ref": int(p_raw.get("ref", 12)),
        "skills": p_skills,
    }

    battle = {
        "id": battle_id,
        "channel_id": getattr(channel, "id", None),
        "player_id": user.id,
        "admin_id": admin_id,
        "source": source,
        "turn": 1,
        "controlled_by_admin": controlled_by_admin,
        "dodging_next": False,
        "pending_skill": None,
        "player": player_state,
        "mob": mob_copy,
        "last_log": f"เผชิญหน้ากับ **{mob_copy['name']}** แล้ว!",
    }
    ACTIVE_BATTLES[battle_id] = battle

    view = BattleView(battle_id=battle_id)
    try:
        await channel.send(embed=build_battle_embed(battle), view=view)
    except Exception:
        # Don't leave an unreachable battle in memory if Discord rejects the message.
        ACTIVE_BATTLES.pop(battle_id, None)
        raise
    return battle


class BattleUICog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="hunt", description="ออกล่ามอนสเตอร์และเปิดหน้าจอต่อสู้แบบปุ่มกด")
    async def hunt(self, interaction: discord.Interaction):
        monsters = data._load_json("monsters", {})
        if not monsters:
            await interaction.response.send_message("ยังไม่มีมอนสเตอร์ในระบบ ใช้ `/monster_create` ก่อนครับ", ephemeral=True)
            return
        mob = random.choice(list(monsters.values()))
        await interaction.response.defer()
        await start_battle(interaction.channel, interaction.user, mob, source="hunt")
        await interaction.followup.send("🏹 เริ่มฉากล่ามอนสเตอร์แล้ว!", ephemeral=True)

    @app_commands.command(name="ambush_test", description="ทดสอบเปิดฉากซุ้มโจมตี (Ambush)")
    async def ambush_test(self, interaction: discord.Interaction):
        monsters = data._load_json("monsters", {})
        if not monsters:
            await interaction.response.send_message("ยังไม่มีมอนสเตอร์ในระบบครับ", ephemeral=True)
            return
        mob = random.choice(list(monsters.values()))
        await interaction.response.defer()
        await start_battle(interaction.channel, interaction.user, mob, source="ambush")
        await interaction.followup.send("⚡ เปิดฉากซุ้มโจมตีแล้ว!", ephemeral=True)

    @app_commands.command(name="battle_status", description="ดูสถานะการต่อสู้ปัจจุบันของคุณ")
    async def battle_status(self, interaction: discord.Interaction):
        found = next((b for b in ACTIVE_BATTLES.values() if b["player_id"] == interaction.user.id), None)
        if not found:
            await interaction.response.send_message("คุณไม่ได้อยู่ในฉากต่อสู้ครับ", ephemeral=True)
            return
        await interaction.response.send_message(embed=build_battle_embed(found), ephemeral=True)

    @app_commands.command(name="battle_forfeit", description="ยกเลิก/ยอมแพ้ฉากต่อสู้ปัจจุบัน")
    async def battle_forfeit(self, interaction: discord.Interaction):
        target_id = next((bid for bid, b in ACTIVE_BATTLES.items() if b["player_id"] == interaction.user.id), None)
        if not target_id:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ที่กำลังเล่นอยู่ครับ", ephemeral=True)
            return
        ACTIVE_BATTLES.pop(target_id, None)
        await interaction.response.send_message("🏳️ ยกเลิกฉากต่อสู้เรียบร้อยแล้วครับ")


async def setup(bot: commands.Bot):
    await bot.add_cog(BattleUICog(bot))