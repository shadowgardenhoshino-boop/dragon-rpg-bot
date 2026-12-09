import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data
from cogs.cogscombat import (
    ACTIVE_BATTLES,
    _calc_damage,
    _check_dodge_success,
    _persist_battle_players,
    _roll_dodge_score,
    apply_monster_buff,
    build_battle_embed,
    start_battle,
)

log = logging.getLogger(__name__)


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except (TypeError, ValueError):
        log.exception("Could not read admin IDs")
        return False


def _find_battle_by_target(target_id: int, channel_id: Optional[int] = None) -> Optional[dict]:
    return next(
        (
            battle for battle in ACTIVE_BATTLES.values()
            if int(battle.get("player_id", 0)) == int(target_id)
            and battle.get("source") == "puppet"
            and (channel_id is None or battle.get("channel_id") == channel_id)
        ),
        None,
    )


async def _refresh_battle_message(interaction: discord.Interaction, battle: dict) -> bool:
    channel = interaction.channel
    message_id = battle.get("message_id")
    if channel is None or not message_id:
        log.warning("Battle %s has no stored public message", battle.get("id"))
        return False
    try:
        message = await channel.fetch_message(int(message_id))
        # Omitting view preserves the existing battle buttons for an active fight.
        if battle.get("finished"):
            await message.edit(embed=build_battle_embed(battle), view=None)
        else:
            await message.edit(embed=build_battle_embed(battle))
        return True
    except (discord.NotFound, discord.Forbidden, discord.HTTPException, TypeError, ValueError):
        log.exception("Could not update battle message %s", message_id)
        return False


class PuppetControlCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="summon_attack", description="เริ่มการต่อสู้กับมอนสเตอร์")
    @app_commands.describe(
        target="ผู้เล่นเป้าหมาย",
        monster_name="ชื่อมอนสเตอร์",
        manual_control="ควบคุมการกระทำของมอนสเตอร์เองหรือให้ระบบเล่นอัตโนมัติ",
    )
    async def summon_attack(
        self,
        interaction: discord.Interaction,
        target: discord.Member,
        monster_name: str,
        manual_control: bool = True,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        if interaction.channel is None:
            await interaction.response.send_message("ใช้คำสั่งนี้ในช่องเซิร์ฟเวอร์ครับ", ephemeral=True)
            return
        if not data.load_players().get(str(target.id)):
            await interaction.response.send_message("ผู้เล่นนี้ยังไม่มีตัวละครในระบบครับ", ephemeral=True)
            return
        if _find_battle_by_target(target.id, interaction.channel_id):
            await interaction.response.send_message("ผู้เล่นนี้มีฉากต่อสู้อยู่ในช่องนี้แล้วครับ", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            monsters = data._load_json("monsters", {})
            mob = monsters.get(monster_name.strip()) if isinstance(monsters, dict) else None
            if not isinstance(mob, dict):
                await interaction.followup.send(f"ไม่พบมอนสเตอร์ชื่อ `{discord.utils.escape_markdown(monster_name)}`", ephemeral=True)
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
                f"เริ่มการต่อสู้กับ **{discord.utils.escape_markdown(mob.get('name', monster_name))}** แล้ว",
                ephemeral=True,
            )
        except Exception:
            log.exception("Error in /summon_attack")
            await interaction.followup.send("เริ่มการต่อสู้ไม่สำเร็จ ลองตรวจสอบข้อมูลมอนสเตอร์และบันทึกของบอทครับ", ephemeral=True)

    @app_commands.command(name="puppet_move", description="เลือกการกระทำถัดไปของมอนสเตอร์ในฉากต่อสู้")
    @app_commands.describe(
        target="ผู้เล่นที่กำลังต่อสู้อยู่",
        move_type="เลือกโจมตีปกติหรือใช้สกิล",
        skill_name="ชื่อสกิลของมอนสเตอร์ (กรณีเลือกสกิล)",
    )
    @app_commands.choices(move_type=[
        app_commands.Choice(name="โจมตีปกติ", value="attack"),
        app_commands.Choice(name="ใช้สกิล", value="skill"),
    ])
    async def puppet_move(
        self,
        interaction: discord.Interaction,
        target: discord.Member,
        move_type: str = "attack",
        skill_name: Optional[str] = None,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        battle = _find_battle_by_target(target.id, interaction.channel_id)
        if not battle:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ที่ยังเล่นอยู่ในช่องนี้ครับ", ephemeral=True)
            return
        if battle.get("admin_id") and int(battle["admin_id"]) != interaction.user.id:
            await interaction.response.send_message("ฉากต่อสู้นี้เริ่มโดยผู้ดูแลคนอื่นครับ", ephemeral=True)
            return
        if not battle.get("controlled_by_admin"):
            await interaction.response.send_message("มอนสเตอร์ฉากนี้กำลังตอบโต้โดยระบบอัตโนมัติครับ", ephemeral=True)
            return
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้ผู้เล่นหลบก่อนครับ", ephemeral=True)
            return

        mob = battle["mob"]
        player = battle["player"]
        move_type = move_type.lower()
        if move_type not in {"attack", "skill"}:
            await interaction.response.send_message("เลือกโจมตีปกติหรือใช้สกิลครับ", ephemeral=True)
            return
        selected_skill = None
        if move_type == "skill":
            skills = mob.get("skills", [])
            if not isinstance(skills, list):
                skills = []
            selected_skill = next(
                (skill for skill in skills if isinstance(skill, dict) and skill_name and str(skill.get("name", "")).casefold() == skill_name.casefold()),
                None,
            )
            if selected_skill is None and not skill_name and skills:
                selected_skill = next((skill for skill in skills if isinstance(skill, dict)), None)
            if selected_skill is None:
                await interaction.response.send_message("ไม่พบสกิลนี้ในข้อมูลมอนสเตอร์ครับ", ephemeral=True)
                return

        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if selected_skill is not None and selected_skill.get("type") == "buff":
                effect = apply_monster_buff(mob, selected_skill)
                battle["dodging_next"] = False
                battle["last_log"] = f"✨ **{mob['name']}** ใช้สกิล **{selected_skill.get('name', 'เสริมพลัง')}**: {effect}!"
            elif selected_skill is not None:
                battle["pending_skill"] = selected_skill
                battle["dodging_next"] = False
                radius = float(selected_skill.get("radius_m", 2.0))
                dodge_req = float(selected_skill.get("dodge_req", radius))
                battle["last_log"] = (
                    f"⚠️ **{mob['name']}** ร่ายสกิล **{selected_skill.get('name', 'สกิล')}** เข้าหาคุณ! "
                    f"เตรียมหลบ (รัศมี `{radius:g}m`, ต้องได้มากกว่า `{dodge_req:g}` แต้ม)"
                )
            else:
                damage = _calc_damage(mob["atk"], player["def"], 1.0)
                if battle.get("dodging_next"):
                    battle["dodging_next"] = False
                    score = _roll_dodge_score(player["ref"], player["spd"])
                    if _check_dodge_success(score, 1.5):
                        battle["last_log"] = f"💨 **{mob['name']}** โจมตีปกติ แต่คุณหลบได้ `{score}` แต้ม (`> 1.5`) และหลบพ้น!"
                    else:
                        damage = max(1, damage // 2)
                        player["hp"] = max(0, int(player["hp"]) - damage)
                        battle["last_log"] = f"🛡️ **{mob['name']}** โจมตีปกติ คุณหลบได้ `{score}` แต้ม (`≤ 1.5`) จึงโดน **{damage}** ดาเมจ"
                else:
                    player["hp"] = max(0, int(player["hp"]) - damage)
                    battle["last_log"] = f"👾 **{mob['name']}** โจมตีคุณ ทำดาเมจ **{damage}**!"

            _persist_battle_players(battle)
            if int(player.get("hp", 0)) <= 0:
                battle["last_log"] += f"\n💀 **{player['name']}** พ่ายแพ้แล้ว!"
                battle["finished"] = True
                ACTIVE_BATTLES.pop(battle["id"], None)
            refreshed = await _refresh_battle_message(interaction, battle)
            if refreshed:
                await interaction.followup.send("ดำเนินเทิร์นของมอนสเตอร์แล้ว", ephemeral=True)
            else:
                await interaction.followup.send("อัปเดตฉากต่อสู้ไม่สำเร็จ ลองตรวจสอบว่าข้อความต่อสู้ยังอยู่ครับ", ephemeral=True)
        except Exception:
            log.exception("Error in /puppet_move")
            await interaction.followup.send("ดำเนินการต่อสู้ไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ", ephemeral=True)

    @app_commands.command(name="puppet_end_turn", description="จบเทิร์นปัจจุบันของมอนสเตอร์")
    async def puppet_end_turn(self, interaction: discord.Interaction, target: discord.Member):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        battle = _find_battle_by_target(target.id, interaction.channel_id)
        if not battle:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ที่ยังเล่นอยู่ในช่องนี้ครับ", ephemeral=True)
            return
        if battle.get("admin_id") and int(battle["admin_id"]) != interaction.user.id:
            await interaction.response.send_message("ฉากต่อสู้นี้เริ่มโดยผู้ดูแลคนอื่นครับ", ephemeral=True)
            return
        if not battle.get("controlled_by_admin"):
            await interaction.response.send_message("มอนสเตอร์ฉากนี้กำลังตอบโต้โดยระบบอัตโนมัติครับ", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        battle["last_log"] = f"🌫️ **{battle['mob']['name']}** ถอยกลับไปตั้งหลัก แล้วการต่อสู้ดำเนินต่อ..."
        if await _refresh_battle_message(interaction, battle):
            await interaction.followup.send("จบเทิร์นแล้ว", ephemeral=True)
        else:
            await interaction.followup.send("อัปเดตฉากต่อสู้ไม่สำเร็จ ลองตรวจสอบว่าข้อความต่อสู้ยังอยู่ครับ", ephemeral=True)

    @app_commands.command(name="puppet_release", description="ให้มอนสเตอร์ตอบโต้โดยระบบอัตโนมัติ")
    async def puppet_release(self, interaction: discord.Interaction, target: discord.Member):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        battle = _find_battle_by_target(target.id, interaction.channel_id)
        if not battle:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ที่ยังเล่นอยู่ในช่องนี้ครับ", ephemeral=True)
            return
        if battle.get("admin_id") and int(battle["admin_id"]) != interaction.user.id:
            await interaction.response.send_message("ฉากต่อสู้นี้เริ่มโดยผู้ดูแลคนอื่นครับ", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        battle["controlled_by_admin"] = False
        battle["pending_skill"] = None
        battle["last_log"] = f"👾 **{battle['mob']['name']}** ตั้งท่าพร้อมโจมตีอีกครั้ง!"
        if await _refresh_battle_message(interaction, battle):
            await interaction.followup.send("มอนสเตอร์จะดำเนินการต่อโดยระบบต่อสู้แล้ว", ephemeral=True)
        else:
            await interaction.followup.send("อัปเดตฉากต่อสู้ไม่สำเร็จ ลองตรวจสอบว่าข้อความต่อสู้ยังอยู่ครับ", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(PuppetControlCog(bot))
