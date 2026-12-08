import logging
from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data
from cogs.cogscombat import ACTIVE_BATTLES, _calc_damage, apply_monster_buff, build_battle_embed, start_battle

log = logging.getLogger(__name__)


def _find_battle_by_target(target_id: int) -> Optional[dict]:
    return next((b for b in ACTIVE_BATTLES.values() if b["player_id"] == target_id), None)


class PuppetControlCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="summon_attack", description="เสกมอนสเตอร์ลงไปโจมตีผู้เล่นและคุมการโจมตีเองได้")
    @app_commands.describe(
        target="ผู้เล่นเป้าหมาย",
        monster_name="ชื่อมอนสเตอร์ที่ต้องการเสก",
        manual_control="ให้ผู้คุมสั่งการฝั่งมอนสเตอร์เองหรือไม่ (True/False)"
    )
    async def summon_attack(
        self,
        interaction: discord.Interaction,
        target: discord.Member,
        monster_name: str,
        manual_control: bool = True,
    ):
        # Acknowledge the command first, then report either success or a clear error.
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            monsters = data._load_json("monsters", {})
            mob = monsters.get(monster_name.strip())
            if not mob:
                await interaction.followup.send(
                    f"❌ ไม่พบมอนสเตอร์ชื่อ `{monster_name}`", ephemeral=True
                )
                return

            battle = await start_battle(
                channel=interaction.channel,
                user=target,
                mob_template=mob,
                source="puppet",
                controlled_by_admin=manual_control,
                admin_id=interaction.user.id,
            )
            await interaction.followup.send(
                f"👑 เสก **{mob['name']}** ลงไปโจมตี {target.mention} แล้ว "
                f"(`Battle ID: {battle['id']}`)",
                ephemeral=True,
            )
        except Exception:
            log.exception("Error in /summon_attack")
            try:
                await interaction.followup.send(
                    "❌ เริ่มการต่อสู้ไม่สำเร็จ ระบบบันทึก error ไว้ในคอนโซลแล้วครับ",
                    ephemeral=True,
                )
            except discord.HTTPException:
                log.exception("Could not send /summon_attack error response")
    @app_commands.command(name="puppet_move", description="สั่งการฝั่งมอนสเตอร์ในฉากต่อสู้ที่กำลังคุมอยู่")
    @app_commands.describe(
        target="ผู้เล่นที่กำลังสู้กับมอนสเตอร์ที่คุมอยู่",
        move_type="เลือก attack (โจมตีปกติ) หรือ skill (ใช้สกิลที่ตั้งไว้)",
        skill_name="ชื่อสกิลของมอนสเตอร์ (กรณีเลือก skill)"
    )
    async def puppet_move(
        self,
        interaction: discord.Interaction,
        target: discord.Member,
        move_type: str = "attack",
        skill_name: Optional[str] = None,
    ):
        battle = _find_battle_by_target(target.id)
        if not battle:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ของผู้เล่นคนนี้ครับ", ephemeral=True)
            return

        mob = battle["mob"]
        player = battle["player"]

        if move_type.lower() == "skill":
            skills = mob.get("skills", [])
            sk = next((s for s in skills if skill_name and s["name"].lower() == skill_name.lower()), None)
            if not sk and skills:
                sk = skills[0]
            if not sk:
                await interaction.response.send_message("มอนสเตอร์ตัวนี้ยังไม่มีสกิลที่สร้างไว้ครับ", ephemeral=True)
                return

            if sk.get("type") == "buff":
                effect = apply_monster_buff(mob, sk)
                battle["last_log"] = f"✨ ผู้คุมสั่ง **{mob['name']}** ใช้สกิลบัพ **{sk['name']}**: {effect}!"
            else:
                radius_m = float(sk.get("radius_m", 2.0))
                dodge_req = float(sk.get("dodge_req", radius_m))
                dmg = _calc_damage(mob["atk"], player["def"], float(sk.get("multiplier", sk.get("power", 1.4))))
                player["hp"] = max(0, player["hp"] - dmg)
                battle["pending_skill"] = sk
                battle["last_log"] = (
                    f"👑 ผู้คุมสั่ง **{mob['name']}** ใช้สกิล **{sk['name']}** "
                    f"(รัศมี `{radius_m}m`, เกณฑ์หลบต้อง `> {dodge_req}` แต้ม) ทำดาเมจ **{dmg}**!"
                )
        else:
            dmg = _calc_damage(mob["atk"], player["def"], 1.0)
            player["hp"] = max(0, player["hp"] - dmg)
            battle["last_log"] = f"👑 ผู้คุมสั่ง **{mob['name']}** โจมตีปกติใส่ **{player['name']}** ทำดาเมจ **{dmg}**!"

        if player["hp"] <= 0:
            battle["last_log"] += f"\n💀 **{player['name']}** พ่ายแพ้แล้ว!"
            ACTIVE_BATTLES.pop(battle["id"], None)

        await interaction.response.send_message(f"✅ สั่งการ **{mob['name']}** เรียบร้อยแล้วครับ", ephemeral=True)
        if interaction.channel:
            await interaction.channel.send(embed=build_battle_embed(battle))

    @app_commands.command(name="puppet_end_turn", description="ส่งเทิร์นกลับให้ผู้เล่นฝั่งตรงข้าม")
    async def puppet_end_turn(self, interaction: discord.Interaction, target: discord.Member):
        battle = _find_battle_by_target(target.id)
        if not battle:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ของผู้เล่นคนนี้ครับ", ephemeral=True)
            return
        battle["turn"] += 1
        battle["last_log"] = f"🔄 ผู้คุมส่งเทิร์นให้ **{battle['player']['name']}** แล้ว!"
        await interaction.response.send_message("ส่งเทิร์นเรียบร้อยแล้วครับ", ephemeral=True)
        if interaction.channel:
            await interaction.channel.send(embed=build_battle_embed(battle))

    @app_commands.command(name="puppet_release", description="คืนการควบคุมมอนสเตอร์ให้บอทเล่นอัตโนมัติ (AI)")
    async def puppet_release(self, interaction: discord.Interaction, target: discord.Member):
        battle = _find_battle_by_target(target.id)
        if not battle:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ของผู้เล่นคนนี้ครับ", ephemeral=True)
            return
        battle["controlled_by_admin"] = False
        battle["pending_skill"] = None
        battle["last_log"] = f"🤖 คืนการควบคุม **{battle['mob']['name']}** ให้ระบบ AI แล้ว"
        await interaction.response.send_message("คืนการควบคุมให้ AI แล้วครับ", ephemeral=True)
        if interaction.channel:
            await interaction.channel.send(embed=build_battle_embed(battle))


async def setup(bot: commands.Bot):
    await bot.add_cog(PuppetControlCog(bot))



