from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data  # <-- เพิ่มบรรทัดนี้ (ถ้า data.py อยู่ในโฟลเดอร์อื่น เช่น utils ให้ใช้ `from utils import data`)


def _parse_drops(raw_drops: Optional[str]) -> list[dict]:
    if not raw_drops or not raw_drops.strip():
        return []

    parsed = []
    for entry in raw_drops.split(","):
        part = entry.strip()
        if not part:
            continue

        pieces = [p.strip() for p in part.split(":")]
        item_name = pieces[0] if len(pieces) >= 1 and pieces[0] else "ไอเทมไม่ระบุชื่อ"

        min_qty = 1
        max_qty = 1
        if len(pieces) >= 2 and pieces[1]:
            if "-" in pieces[1]:
                low_s, high_s = pieces[1].split("-", 1)
                min_qty = max(1, int(low_s.strip()))
                max_qty = max(min_qty, int(high_s.strip()))
            else:
                qty_val = max(1, int(pieces[1]))
                min_qty = qty_val
                max_qty = qty_val

        chance = 1.0
        if len(pieces) >= 3 and pieces[2]:
            pct = float(pieces[2].replace("%", "").strip())
            chance = max(0.0, min(1.0, pct / 100.0 if pct > 1.0 else pct))

        parsed.append(
            {
                "item": item_name,
                "min_qty": min_qty,
                "max_qty": max_qty,
                "chance": chance,
            }
        )
    return parsed


def _parse_skills(raw_skills: Optional[str]) -> list[dict]:
    if not raw_skills or not raw_skills.strip():
        return []

    parsed = []
    for entry in raw_skills.split(","):
        part = entry.strip()
        if not part:
            continue

        pieces = [p.strip() for p in part.split("|")]
        skill_name = pieces[0] if len(pieces) >= 1 and pieces[0] else "สกิลไม่ระบุชื่อ"

        power = 1.2
        if len(pieces) >= 2 and pieces[1]:
            power = float(pieces[1])

        cooldown = 2
        if len(pieces) >= 3 and pieces[2]:
            cooldown = max(0, int(pieces[2]))

        desc = pieces[3] if len(pieces) >= 4 and pieces[3] else "โจมตีด้วยพลังพิเศษ"

        parsed.append(
            {
                "name": skill_name,
                "power": power,
                "cooldown": cooldown,
                "description": desc,
            }
        )
    return parsed


class MonsterCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="monster_create",
        description="สร้างมอนสเตอร์ใหม่พร้อมกำหนดสเตตัส XP ของดรอป รูปภาพ และสกิล",
    )
    @app_commands.describe(
        key="รหัสอ้างอิงมอนสเตอร์ (เช่น goblin_king)",
        name="ชื่อมอนสเตอร์ที่แสดงผล (เช่น ราชาก๊อบลิน)",
        level="ระดับของมอนสเตอร์",
        hp="พลังชีวิต (HP)",
        atk="พลังโจมตี (ATK)",
        defense="พลังป้องกัน (DEF)",
        spd="ความเร็ว (SPD)",
        ref="การตอบสนอง/หลบหลีก (REF)",
        xp="ค่าประสบการณ์ (XP) ที่ได้เมื่อชนะ",
        gold="เงินที่ได้เมื่อชนะ (ค่าเริ่มต้น 0)",
        drops="ของดรอป รูปแบบ: ชื่อ:จำนวน:โอกาส% คั่นด้วยจุลภาค",
        skills="สกิล รูปแบบ: ชื่อ|ตัวคูณ|คูลดาวน์|คำอธิบาย คั่นด้วยจุลภาค",
        image_url="ลิงก์รูปภาพมอนสเตอร์ (URL)",
    )
    async def monster_create(
        self,
        interaction: discord.Interaction,
        key: str,
        name: str,
        level: int,
        hp: int,
        atk: int,
        defense: int,
        spd: int,
        ref: int,
        xp: int,
        gold: int = 0,
        drops: Optional[str] = None,
        skills: Optional[str] = None,
        image_url: Optional[str] = None,
    ):
        clean_key = key.strip()
        clean_name = name.strip()

        if not clean_key or not clean_name:
            await interaction.response.send_message(
                "❌ กรุณาระบุทั้งรหัสและชื่อมอนสเตอร์ครับ",
                ephemeral=True,
            )
            return

        if level < 1 or hp < 1 or xp < 0:
            await interaction.response.send_message(
                "❌ เลเวลและ HP ต้องมากกว่า 0 และ XP ต้องไม่ติดลบครับ",
                ephemeral=True,
            )
            return

        try:
            parsed_drops = _parse_drops(drops)
            parsed_skills = _parse_skills(skills)
        except ValueError:
            await interaction.response.send_message(
                "❌ รูปแบบข้อมูลของดรอปหรือสกิลไม่ถูกต้อง กรุณาตรวจสอบตัวเลขและเครื่องหมายคั่นครับ",
                ephemeral=True,
            )
            return

        monsters = data._load_json("monsters", {})
        if not isinstance(monsters, dict):
            monsters = {}

        monsters[clean_key] = {
            "name": clean_name,
            "level": int(level),
            "hp": int(hp),
            "max_hp": int(hp),
            "atk": int(atk),
            "defense": int(defense),
            "spd": int(spd),
            "ref": int(ref),
            "xp": int(xp),
            "gold": int(gold),
            "image": image_url.strip() if image_url and image_url.strip() else None,
            "drops": parsed_drops,
            "skills": parsed_skills,
        }
        data._save_json("monsters", monsters)

        drops_text = (
            "\n".join(
                f"• {d['item']} (`{d['min_qty']}-{d['max_qty']}`) — `{int(d['chance'] * 100)}%`"
                for d in parsed_drops
            )
            if parsed_drops
            else "ไม่มี"
        )

        skills_text = (
            "\n".join(
                f"• **{s['name']}** (x{s['power']} | CD: {s['cooldown']} เทิร์น) — {s['description']}"
                for s in parsed_skills
            )
            if parsed_skills
            else "ไม่มี"
        )

        embed = discord.Embed(
            title=f"✅ สร้างมอนสเตอร์: {clean_name} (`{clean_key}`)",
            color=discord.Color.dark_purple(),
        )
        embed.add_field(name="ระดับ (Lv.)", value=str(level), inline=True)
        embed.add_field(name="XP ที่ได้", value=f"✨ {xp} XP", inline=True)
        embed.add_field(name="เงินรางวัล", value=f"🪙 {gold}", inline=True)
        embed.add_field(name="HP", value=str(hp), inline=True)
        embed.add_field(name="ATK / DEF", value=f"{atk} / {defense}", inline=True)
        embed.add_field(name="SPD / REF", value=f"{spd} / {ref}", inline=True)
        embed.add_field(name="ของที่ดรอป", value=drops_text[:1024], inline=False)
        embed.add_field(name="สกิลมอนสเตอร์", value=skills_text[:1024], inline=False)

        if monsters[clean_key]["image"]:
            embed.set_thumbnail(url=monsters[clean_key]["image"])

        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(MonsterCreatorCog(bot))