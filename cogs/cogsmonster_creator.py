from typing import Optional
import discord
from discord import app_commands


def _parse_drops(drops_text):
    if not drops_text or not str(drops_text).strip():
        return []

    parsed = []
    for chunk in str(drops_text).split(","):
        part = chunk.strip()
        if not part:
            continue
        pieces = [p.strip() for p in part.split(":")]
        item_name = pieces[0]
        if not item_name:
            continue
        qty = max(1, int(pieces[1])) if len(pieces) >= 2 and pieces[1].isdigit() else 1
        try:
            chance = float(pieces[2]) if len(pieces) >= 3 else 1.0
        except ValueError:
            chance = 1.0
        chance = min(1.0, max(0.0, chance))
        parsed.append({"item": item_name, "qty": qty, "chance": chance})
    return parsed


    @app_commands.command(name="monster_create_reward", description="สร้างมอนสเตอร์แบบใส่ XP เงิน ของดรอป และแนบรูปจากเครื่อง")
    @app_commands.describe(
        name="ชื่อมอนสเตอร์",
        level="เลเวล",
        hp="พลังชีวิต (HP)",
        atk="พลังโจมตี (ATK)",
        defense="พลังป้องกัน (DEF)",
        spd="ความเร็ว (SPD)",
        ref="ปฏิกิริยาตอบสนอง (REF)",
        xp="ค่า XP ที่ได้เมื่อชนะ",
        gold="เงิน (Gold) ที่ได้เมื่อชนะ",
        drops="ของดรอป เช่น เขี้ยวหมาป่า:1:0.5, เกล็ดมังกร:2:0.25",
        image_file="เลือกรูปภาพจากเครื่องเพื่อแนบ",
        image_url="ลิงก์รูปภาพสำรอง (กรณีไม่ได้แนบไฟล์)",
    )
    async def monster_create_reward(
        self,
        interaction: discord.Interaction,
        name: str,
        level: int,
        hp: int,
        atk: int,
        defense: int,
        spd: int,
        ref: int,
        xp: int = 25,
        gold: int = 10,
        drops: str = "",
        image_file: discord.Attachment = None,
        image_url: str = "",
    ):
        monsters = _load_monsters()
        key = name.strip()

        chosen_image = ""
        if image_file is not None:
            if image_file.content_type and not image_file.content_type.startswith("image/"):
                await interaction.response.send_message(
                    "❌ ไฟล์ที่แนบต้องเป็นรูปภาพเท่านั้นครับ",
                    ephemeral=True,
                )
                return
            chosen_image = image_file.url
        elif image_url:
            chosen_image = image_url.strip()

        parsed_drops = _parse_drops(drops)

        monsters[key] = {
            "name": key,
            "level": int(level),
            "hp": int(hp),
            "atk": int(atk),
            "defense": int(defense),
            "spd": int(spd),
            "ref": int(ref),
            "xp": int(xp),
            "gold": int(gold),
            "drops": parsed_drops,
            "image": chosen_image,
        }
        _save_monsters(monsters)

        await interaction.response.send_message(
            f"✅ สร้างมอนสเตอร์ **{key}** (Lv.{level}) เรียบร้อยแล้ว! (XP: `{xp}`, Gold: `{gold}`, ดรอป `{len(parsed_drops)}` รายการ)"
        )

    drops_summary = (
        "\n".join(f"• {d['item']} x{d['qty']} ({int(d['chance'] * 100)}%)" for d in parsed_drops)
        if parsed_drops
        else "ไม่มี"
    )

    embed = discord.Embed(
        title=f"✅ สร้างมอนสเตอร์: {key}",
        color=discord.Color.dark_purple(),
    )
        embed.add_field(name="Lv.", value=str(monsters[key]["level"]), inline=True
        )
        embed.add_field(name="HP", value=str(monsters[key]["max_hp"]), inline=True
        )
        embed.add_field(name="ATK / DEF", value=f"{monsters[key]['atk']} / {monsters[key]['def']}", inline=True
        )
        embed.add_field(name="SPD / REF", value=f"{monsters[key]['spd']} / {monsters[key]['ref']}", inline=True
        )
        embed.add_field(name="รางวัล XP / เงิน", value=f"✨ {monsters[key]['xp']} XP | 🪙 {monsters[key]['gold']} Gold", inline=True
        )
        embed.add_field(name="ของที่ดรอป", value=drops_summary, inline=False
        )
        
        if chosen_image:
        embed.set_thumbnail(url=chosen_image)

        await interaction.followup.send(embed=embed)