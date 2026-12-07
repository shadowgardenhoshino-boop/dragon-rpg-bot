from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data

MONSTERS_KEY = "monsters"
PLAYERS_KEY = "players"


def _load_monsters() -> dict:
    raw = data._load_json(MONSTERS_KEY, {})
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list):
        converted = {}
        for idx, item in enumerate(raw):
            if isinstance(item, dict):
                name = str(item.get("name") or f"monster_{idx + 1}")
                converted[name] = {**item, "name": name}
        return converted
     return {}


def _save_monsters(monsters: dict) -> None:
    data._save_json(MONSTERS_KEY, monsters)


def _load_players() -> dict:
    return data._load_json(PLAYERS_KEY, {})


def _save_players(players: dict) -> None:
    data._save_json(PLAYERS_KEY, players)


class CreatorAndSkillsCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="monster_create", description="สร้างมอนสเตอร์พร้อมสเตตัส SPD และ REF")
    @app_commands.describe(
        name="ชื่อมอนสเตอร์",
        level="เลเวล",
        hp="พลังชีวิต (HP)",
        atk="พลังโจมตี (ATK)",
        defense="พลังป้องกัน (DEF)",
        spd="ความเร็ว (SPD)",
        ref="ปฏิกิริยาตอบสนอง (REF)",
        image="ลิงก์รูปภาพมอนสเตอร์ (ถ้ามี)"
    )
    async def monster_create(
        self,
        interaction: discord.Interaction,
        name: str,
        level: int,
        hp: int,
        atk: int,
        defense: int,
        spd: int,
        ref: int,
        image: Optional[str] = None,
    ):
        monsters = _load_monsters()
        key = name.strip()
        monsters[key] = {
            "name": key,
            "level": max(1, level),
            "hp": max(1, hp),
            "max_hp": max(1, hp),
            "atk": max(0, atk),
            "def": max(0, defense),
            "spd": max(0, spd),
            "ref": max(0, ref),
            "image": image.strip() if image else "",
            "skills": [],
        }
        _save_monsters(monsters)

        embed = discord.Embed(
            title=f"✅ สร้างมอนสเตอร์: {key}",
            color=discord.Color.dark_purple(),
        )
        embed.add_field(name="Lv.", value=str(monsters[key]["level"]), inline=True)
        embed.add_field(name="HP", value=str(monsters[key]["max_hp"]), inline=True)
        embed.add_field(name="ATK / DEF", value=f"{monsters[key]['atk']} / {monsters[key]['def']}", inline=True)
        embed.add_field(name="SPD / REF", value=f"{monsters[key]['spd']} / {monsters[key]['ref']}", inline=True)
        if monsters[key]["image"]:
            embed.set_thumbnail(url=monsters[key]["image"])
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="monster_add_skill", description="เพิ่มสกิลให้มอนสเตอร์พร้อมรัศมีและแต้มหลบขั้นต่ำ")
    @app_commands.describe(
        monster_name="ชื่อมอนสเตอร์",
        skill_name="ชื่อสกิล",
        multiplier="ตัวคูณดาเมจ เช่น 1.5",
        radius_m="รัศมีสกิล (เมตร) เช่น 2.0",
        dodge_req="แต้มหลบที่ต้องมากกว่า เช่น 2.0",
        chance="โอกาสใช้สกิล (0.0 - 1.0) เช่น 0.4",
        effect="เอฟเฟกต์เพิ่มเติม เช่น burn, stun, none"
    )
    async def monster_add_skill(
        self,
        interaction: discord.Interaction,
        monster_name: str,
        skill_name: str,
        multiplier: float = 1.4,
        radius_m: float = 2.0,
        dodge_req: Optional[float] = None,
        chance: float = 0.35,
        effect: str = "none",
    ):
        monsters = _load_monsters()
        key = monster_name.strip()
        if key not in monsters:
            await interaction.response.send_message(f"❌ ไม่พบมอนสเตอร์ชื่อ `{key}`", ephemeral=True)
            return

        req_val = float(dodge_req) if dodge_req is not None else float(radius_m)
        skill_data = {
            "name": skill_name.strip(),
            "multiplier": max(0.1, float(multiplier)),
            "radius_m": max(0.0, float(radius_m)),
            "dodge_req": max(0.0, req_val),
            "chance": min(1.0, max(0.0, float(chance))),
            "effect": effect.strip() or "none",
        }
        monsters[key].setdefault("skills", []).append(skill_data)
        _save_monsters(monsters)

        await interaction.response.send_message(
            f"⚡ เพิ่มสกิล **{skill_data['name']}** ให้ **{key}** แล้ว | รัศมี `{skill_data['radius_m']}m` | หลบต้อง `> {skill_data['dodge_req']}` แต้ม"
        )

    @app_commands.command(name="monster_list", description="ดูรายชื่อมอนสเตอร์ สเตตัส SPD/REF และสกิลที่มีรัศมี")
    async def monster_list(self, interaction: discord.Interaction):
        monsters = _load_monsters()
        if not monsters:
            await interaction.response.send_message("ยังไม่มีมอนสเตอร์ในระบบครับ", ephemeral=True)
            return

        lines = []
        for mob in monsters.values():
            skills_txt = ", ".join(
                f"{s['name']} ({s['radius_m']}m, หลบ>{s['dodge_req']})"
                for s in mob.get("skills", [])
            ) or "ไม่มีสกิล"
            lines.append(
                f"• **{mob['name']}** (Lv.{mob['level']}) | HP `{mob['max_hp']}` | ATK `{mob['atk']}` | DEF `{mob['def']}` | SPD `{mob.get('spd', 0)}` | REF `{mob.get('ref', 0)}`\n  └ สกิล: {skills_txt}"
            )

        embed = discord.Embed(
            title="📜 รายชื่อมอนสเตอร์ทั้งหมด",
            description="\n".join(lines)[:4000],
            color=discord.Color.purple(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="player_skill_add", description="เพิ่มหรืออัปเดตสกิลของผู้เล่นแบบมีรัศมี")
    @app_commands.describe(
        skill_name="ชื่อสกิลของผู้เล่น",
        multiplier="ตัวคูณดาเมจ เช่น 1.6",
        radius_m="รัศมีสกิล (เมตร) เช่น 3.0",
        dodge_req="เกณฑ์แต้มหลบฝั่งตรงข้าม (ถ้ามี) เช่น 2.0",
        mp_cost="ค่า MP ที่ใช้",
        effect="เอฟเฟกต์ เช่น stun, bleed, none"
    )
    async def player_skill_add(
        self,
        interaction: discord.Interaction,
        skill_name: str,
        multiplier: float = 1.5,
        radius_m: float = 2.5,
        dodge_req: float = 2.0,
        mp_cost: int = 10,
        effect: str = "none",
    ):
        players = _load_players()
        uid = str(interaction.user.id)
        player = players.setdefault(uid, {"name": interaction.user.display_name, "skills": []})

        new_skill = {
            "name": skill_name.strip(),
            "multiplier": max(0.1, float(multiplier)),
            "radius_m": max(0.0, float(radius_m)),
            "dodge_req": max(0.0, float(dodge_req)),
            "mp_cost": max(0, int(mp_cost)),
            "effect": effect.strip() or "none",
        }
        skills = [s for s in player.get("skills", []) if s.get("name") != new_skill["name"]]
        skills.append(new_skill)
        player["skills"] = skills
        _save_players(players)

        await interaction.response.send_message(
            f"✨ บันทึกสกิลผู้เล่น **{new_skill['name']}** แล้ว | รัศมี `{new_skill['radius_m']}m` | MP `{new_skill['mp_cost']}`",
            ephemeral=True,
        )

    @app_commands.command(name="player_skills", description="ดูสกิลของผู้เล่นและรัศมีสกิลแต่ละท่า")
    async def player_skills(self, interaction: discord.Interaction):
        players = _load_players()
        player = players.get(str(interaction.user.id), {})
        skills = player.get("skills", [])
        if not skills:
            await interaction.response.send_message("คุณยังไม่มีสกิลที่ตั้งค่าไว้ ใช้ `/player_skill_add` เพื่อเพิ่มได้เลยครับ", ephemeral=True)
            return

        txt = "\n".join(
            f"• **{s['name']}** — คูณ `{s['multiplier']}x` | รัศมี `{s['radius_m']}m` | MP `{s.get('mp_cost', 0)}`"
            for s in skills
        )
        await interaction.response.send_message(f"⚔️ **สกิลของคุณ**\n{txt}", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(CreatorAndSkillsCog(bot))