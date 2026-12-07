import discord
from discord import app_commands
from discord.ext import commands
from data import (
    get_all_admins,
    load_custom_monsters,
    save_custom_monsters,
)
from ui_frame import make_frame


def _get_monster_label(m: dict) -> str:
    kind_raw = str(m.get("kind", "")).lower()
    is_boss = bool(m.get("is_boss")) or kind_raw == "boss"
    return "👑 บอส" if is_boss else "👹 มอนสเตอร์"


def _get_monster_level(m: dict) -> int:
    return int(m.get("min_lvl", m.get("level", 1)))


def _get_monster_def(m: dict) -> int:
    return int(m.get("def", m.get("defense", 0)))


def _is_valid_image_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    if cleaned.startswith("https://") or cleaned.startswith("http://"):
        return cleaned
    return None


class MonsterCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(
        name="create_monster",
        description="สร้างมอนสเตอร์หรือบอสใหม่ แนบรูปและกำหนด SPD / REF ได้",
    )
    @app_commands.choices(
        kind=[
            app_commands.Choice(name="Monster (มอนสเตอร์ทั่วไป)", value="monster"),
            app_commands.Choice(name="Boss (บอสประจำระดับ)", value="boss"),
        ]
    )
    @app_commands.describe(
        kind="ประเภท: monster หรือ boss",
        name="ชื่อมอนสเตอร์หรือบอส",
        min_lvl="เลเวลเริ่มต้นของมอนสเตอร์/บอส",
        hp="พลังชีวิต (HP)",
        atk="พลังโจมตี (ATK)",
        defense="พลังป้องกัน (DEF)",
        spd="ความเร็วเปิดเทิร์น (SPD) ค่าเริ่มต้น 10",
        ref="ความไวตอบสนอง/หลบหลีก (REF) ค่าเริ่มต้น 8",
        xp="ค่าประสบการณ์ (XP) เมื่อปราบได้ (เว้นว่างคำนวณอัตโนมัติ)",
        gold="ทองรางวัลเมื่อปราบได้ (เว้นว่างคำนวณอัตโนมัติ)",
        drop="ชื่อไอเทมที่ดรอป เช่น HP Potion, Dragon Scale",
        image="อัปโหลดรูปภาพมอนสเตอร์หรือบอส (ไม่บังคับ)",
    )
    async def create_monster(
        self,
        ctx: commands.Context,
        kind: str,
        name: str,
        min_lvl: int,
        hp: int,
        atk: int,
        defense: int,
        spd: int = 10,
        ref: int = 8,
        xp: int = None,
        gold: int = None,
        drop: str = None,
        image: discord.Attachment = None,
    ):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)

        if ctx.author.id not in get_all_admins():
            return await ctx.send(
                embed=make_frame(
                    "⛔ ไม่มีสิทธิ์ใช้งาน",
                    "คำสั่งนี้สำหรับแอดมินของบอทเท่านั้นครับ",
                    color=discord.Color.red(),
                ),
                ephemeral=is_slash,
            )

        kind_clean = kind.strip().lower()
        if kind_clean not in {"monster", "boss"}:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ประเภทไม่ถูกต้อง",
                    "เลือกได้เฉพาะ `monster` หรือ `boss` ครับ",
                    color=discord.Color.orange(),
                ),
                ephemeral=is_slash,
            )

        if min_lvl < 1 or hp < 1 or atk < 1 or defense < 0:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ค่าสถานะไม่ถูกต้อง",
                    "เลเวล, HP และ ATK ต้องมากกว่า `0` และ DEF ต้องไม่ติดลบครับ",
                    color=discord.Color.orange(),
                ),
                ephemeral=is_slash,
            )

        if spd < 1 or spd > 999 or ref < 1 or ref > 999:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ค่า SPD / REF ไม่ถูกต้อง",
                    "ค่า `spd` และ `ref` ต้องอยู่ระหว่าง `1` ถึง `999` ครับ",
                    color=discord.Color.orange(),
                ),
                ephemeral=is_slash,
            )

        image_url = None
        if image is not None:
            if not (image.content_type and image.content_type.startswith("image/")):
                return await ctx.send(
                    embed=make_frame(
                        "⚠️ ไฟล์รูปไม่ถูกต้อง",
                        "กรุณาอัปโหลดไฟล์รูปภาพเท่านั้นครับ (เช่น PNG, JPG, WEBP)",
                        color=discord.Color.red(),
                    ),
                    ephemeral=is_slash,
                )
            image_url = image.url

        is_boss = kind_clean == "boss"
        final_xp = xp if xp is not None else (min_lvl * (90 if is_boss else 40))
        final_gold = gold if gold is not None else (min_lvl * (110 if is_boss else 45))

        monster_entry = {
            "name": name.strip()[:60],
            "kind": kind_clean,
            "is_boss": is_boss,
            "level": min_lvl,
            "min_lvl": min_lvl,
            "hp": hp,
            "atk": atk,
            "def": defense,
            "defense": defense,
            "spd": spd,
            "ref": ref,
            "xp": max(1, final_xp),
            "gold": max(0, final_gold),
            "drop": drop.strip() if drop else None,
            "image_url": image_url or "",
        }

        custom_monsters = load_custom_monsters()
        custom_monsters.append(monster_entry)
        save_custom_monsters(custom_monsters)

        drop_text = f"`{monster_entry['drop']}`" if monster_entry["drop"] else "`ไม่มี`"
        img_status = "✅ แนบรูปเรียบร้อย" if image_url else "`ไม่มีรูป`"
        desc = (
            f"สร้าง **{'บอส' if is_boss else 'มอนสเตอร์'}** **{monster_entry['name']}** (`Lv.{min_lvl}`) สำเร็จ!\n\n"
            f"• ❤️ **HP:** `{hp:,}` | ⚔️ **ATK:** `{atk:,}` | 🛡️ **DEF:** `{defense:,}`\n"
            f"• ⚡ **SPD:** `{spd}` | 💨 **REF:** `{ref}`\n"
            f"• ✨ **XP:** `{monster_entry['xp']:,}` | 💰 **ทอง:** `{monster_entry['gold']:,}` | 🎁 **ดรอป:** {drop_text}\n"
            f"• 🖼️ **รูปภาพ:** {img_status}"
        )

        await ctx.send(
            embed=make_frame(
                title="👹 สร้างมอนสเตอร์สำเร็จ!",
                description=desc,
                footer=f"เพิ่มเข้าสู่ระบบต่อสู้เรียบร้อย • สร้างโดย {ctx.author.display_name}",
                color=discord.Color.gold() if is_boss else discord.Color.green(),
                image_url=image_url,
            ),
            ephemeral=is_slash,
        )

    @commands.hybrid_command(
        name="list_monsters",
        description="ดูรายชื่อมอนสเตอร์และบอสที่สร้างไว้ทั้งหมด",
    )
    async def list_monsters(self, ctx: commands.Context):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)

        custom_monsters = load_custom_monsters()
        if not custom_monsters:
            return await ctx.send(
                embed=make_frame(
                    "📋 รายชื่อมอนสเตอร์ที่สร้างเอง",
                    "ยังไม่มีมอนสเตอร์หรือบอสที่สร้างไว้ครับ ใช้ `/create_monster` เพื่อเพิ่มตัวใหม่ได้เลย",
                    color=discord.Color.blue(),
                ),
                ephemeral=is_slash,
            )

        lines = []
        preview_image = None
        for idx, m in enumerate(custom_monsters, start=1):
            label = _get_monster_label(m)
            lvl = _get_monster_level(m)
            m_def = _get_monster_def(m)
            spd = m.get("spd", 10)
            ref = m.get("ref", 8)
            drop_str = f" • 🎁 `{m['drop']}`" if m.get("drop") else ""
            valid_img = _is_valid_image_url(m.get("image_url"))
            if not preview_image and valid_img:
                preview_image = valid_img
            img_tag = " • 🖼️" if valid_img else ""

            lines.append(
                f"**{idx}.** {label} **{m.get('name', 'Unknown')}** (`Lv.{lvl}`){img_tag}\n"
                f"   ↳ ❤️ `{int(m.get('hp', 0)):,}` | ⚔️ `{int(m.get('atk', 0)):,}` | 🛡️ `{m_def:,}` | ⚡ `{spd}` | 💨 `{ref}`{drop_str}"
            )

        chunks = []
        current_chunk = []
        current_len = 0
        for line in lines:
            add_len = len(line) + 2
            if current_len + add_len > 3800:
                chunks.append("\n\n".join(current_chunk))
                current_chunk = [line]
                current_len = add_len
            else:
                current_chunk.append(line)
                current_len += add_len
        if current_chunk:
            chunks.append("\n\n".join(current_chunk))

        total_pages = len(chunks)
        for page_idx, text_block in enumerate(chunks, start=1):
            footer_txt = f"ทั้งหมด {len(custom_monsters)} ตัว • หน้า {page_idx}/{total_pages}"
            await ctx.send(
                embed=make_frame(
                    title="📋 รายชื่อมอนสเตอร์และบอสที่สร้างไว้",
                    description=text_block,
                    footer=footer_txt,
                    color=discord.Color.purple(),
                    image_url=preview_image if page_idx == 1 else None,
                ),
                ephemeral=is_slash,
            )

    @commands.hybrid_command(
        name="delete_monster",
        description="ลบมอนสเตอร์หรือบอสที่สร้างไว้ (ระบุเลขลำดับจาก /list_monsters หรือพิมพ์ชื่อ)",
    )
    @app_commands.describe(
        target="เลขลำดับ (เช่น 1, 2) จาก /list_monsters หรือชื่อมอนสเตอร์/บอสที่ต้องการลบ"
    )
    async def delete_monster(self, ctx: commands.Context, target: str):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)

        if ctx.author.id not in get_all_admins():
            return await ctx.send(
                embed=make_frame(
                    "⛔ ไม่มีสิทธิ์ใช้งาน",
                    "คำสั่งนี้สำหรับแอดมินของบอทเท่านั้นครับ",
                    color=discord.Color.red(),
                ),
                ephemeral=is_slash,
            )

        custom_monsters = load_custom_monsters()
        if not custom_monsters:
            return await ctx.send(
                embed=make_frame(
                    "ℹ️ ไม่มีข้อมูลให้ลบ",
                    "ยังไม่มีมอนสเตอร์หรือบอสที่สร้างไว้ในระบบครับ",
                    color=discord.Color.blue(),
                ),
                ephemeral=is_slash,
            )

        target_clean = target.strip()
        removed = None

        if target_clean.isdigit():
            idx = int(target_clean) - 1
            if 0 <= idx < len(custom_monsters):
                removed = custom_monsters.pop(idx)
        else:
            lower_target = target_clean.lower()
            for i, m in enumerate(custom_monsters):
                if str(m.get("name", "")).strip().lower() == lower_target:
                    removed = custom_monsters.pop(i)
                    break

        if not removed:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ไม่พบเป้าหมายที่ต้องการลบ",
                    f"ไม่พบมอนสเตอร์หรือบอสที่ตรงกับ `{target_clean}` ครับ\nลองใช้ `/list_monsters` เพื่อดูเลขลำดับหรือชื่อที่ถูกต้องก่อนนะ",
                    color=discord.Color.orange(),
                ),
                ephemeral=is_slash,
            )

        save_custom_monsters(custom_monsters)
        label = _get_monster_label(removed)
        lvl = _get_monster_level(removed)

        await ctx.send(
            embed=make_frame(
                title="🗑️ ลบมอนสเตอร์สำเร็จ!",
                description=f"ลบ {label} **{removed.get('name', 'Unknown')}** (`Lv.{lvl}`) ออกจากระบบเรียบร้อยแล้วครับ",
                footer=f"คงเหลือในระบบ {len(custom_monsters)} ตัว • ดำเนินการโดย {ctx.author.display_name}",
                color=discord.Color.green(),
            ),
            ephemeral=is_slash,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(MonsterCreatorCog(bot))