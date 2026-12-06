import discord
from discord import app_commands
from discord.ext import commands
from data import (
    ITEMS,
    get_all_admins,
    load_custom_monsters,
    save_custom_monsters,
    get_all_monsters,
    get_all_bosses,
)


class MonsterCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _is_admin(self, member: discord.abc.User) -> bool:
        if member.id in get_all_admins():
            return True
        if isinstance(member, discord.Member) and member.guild_permissions.administrator:
            return True
        return False

    @commands.hybrid_command(name="create_monster", description="สร้างมอนสเตอร์หรือบอสใหม่เข้าระบบ (เฉพาะแอดมิน)")
    @app_commands.describe(
        kind="ประเภท: monster หรือ boss",
        name="ชื่อมอนสเตอร์หรือบอส",
        min_lvl="เลเวลขั้นต่ำที่เจอได้",
        hp="พลังชีวิต (HP)",
        atk="พลังโจมตี (ATK)",
        defense="พลังป้องกัน (DEF)",
        xp="ค่าประสบการณ์ที่ได้รับ",
        gold="ทองที่ได้รับ",
        drop_item="ชื่อไอเทมดรอป (เว้นว่างได้)",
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
        xp: int,
        gold: int,
        drop_item: str = None,
    ):
        if not self._is_admin(ctx.author):
            return await ctx.send("คำสั่งนี้สำหรับผู้ดูแลเท่านั้นครับ")

        kind_key = kind.lower()
        if kind_key not in ("monster", "boss"):
            return await ctx.send("เลือกประเภทได้เฉพาะ `monster` หรือ `boss` ครับ")

        if min_lvl < 1 or hp < 1 or atk < 1 or defense < 0 or xp < 0 or gold < 0:
            return await ctx.send("ค่าสเตตัสและรางวัลต้องเป็นตัวเลขที่ถูกต้องครับ")

        matched_drop = None
        if drop_item:
            matched_drop = next((k for k in ITEMS if k.lower() == drop_item.lower()), None)
            if not matched_drop:
                return await ctx.send(f"ไม่พบไอเทม `{drop_item}` ในระบบร้านค้า (`ITEMS`) ครับ")

        data = load_custom_monsters()
        target_list = data["monsters"] if kind_key == "monster" else data["bosses"]

        if any(m["name"].lower() == name.lower() for m in target_list):
            return await ctx.send(f"มีชื่อ **{name}** อยู่ในรายการ `{kind_key}` แล้วครับ")

        new_entry = {
            "name": name,
            "min_lvl": min_lvl,
            "hp": hp,
            "atk": atk,
            "def": defense,
            "xp": xp,
            "gold": gold,
            "drop": matched_drop,
        }
        target_list.append(new_entry)
        save_custom_monsters(data)

        label = "มอนสเตอร์" if kind_key == "monster" else "บอส"
        await ctx.send(
            f"✅ สร้าง{label} **{name}** (Lv.{min_lvl}+) สำเร็จ!\n"
            f"❤️ HP: `{hp}` | ⚔️ ATK: `{atk}` | 🛡️ DEF: `{defense}` | ✨ XP: `{xp}` | 💰 Gold: `{gold}` | 💎 Drop: `{matched_drop or 'ไม่มี'}`"
        )

    @commands.hybrid_command(name="monster_list", description="ดูรายชื่อมอนสเตอร์และบอสทั้งหมดในเกม")
    async def monster_list(self, ctx: commands.Context):
        monsters = get_all_monsters()
        bosses = get_all_bosses()

        m_lines = [
            f"• **{m['name']}** (Lv.{m['min_lvl']}+) — HP `{m['hp']}` | ATK `{m['atk']}` | DEF `{m['def']}`"
            for m in monsters
        ]
        b_lines = [
            f"• **{b['name']}** (Lv.{b['min_lvl']}+) — HP `{b['hp']}` | ATK `{b['atk']}` | DEF `{b['def']}`"
            for b in bosses
        ]

        embed = discord.Embed(title="🐉 สารานุกรมมอนสเตอร์และบอส", color=discord.Color.red())
        embed.add_field(name="👾 มอนสเตอร์ทั่วไป (`/hunt`)", value="\n".join(m_lines) or "ไม่มี", inline=False)
        embed.add_field(name="👑 บอส (`/boss`)", value="\n".join(b_lines) or "ไม่มี", inline=False)
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="delete_monster", description="ลบมอนสเตอร์หรือบอสที่สร้างเอง (เฉพาะแอดมิน)")
    @app_commands.describe(kind="ประเภท: monster หรือ boss", name="ชื่อมอนสเตอร์หรือบอสที่ต้องการลบ")
    async def delete_monster(self, ctx: commands.Context, kind: str, name: str):
        if not self._is_admin(ctx.author):
            return await ctx.send("คำสั่งนี้สำหรับผู้ดูแลเท่านั้นครับ")

        kind_key = kind.lower()
        if kind_key not in ("monster", "boss"):
            return await ctx.send("เลือกประเภทได้เฉพาะ `monster` หรือ `boss` ครับ")

        data = load_custom_monsters()
        target_list = data["monsters"] if kind_key == "monster" else data["bosses"]
        before = len(target_list)
        target_list[:] = [m for m in target_list if m["name"].lower() != name.lower()]

        if len(target_list) == before:
            return await ctx.send(f"ไม่พบ **{name}** ในรายการที่สร้างเองครับ (ลบได้เฉพาะตัวที่สร้างเพิ่ม)")

        save_custom_monsters(data)
        await ctx.send(f"🗑️ ลบ **{name}** ออกจากระบบเรียบร้อยแล้วครับ")


async def setup(bot: commands.Bot):
    await bot.add_cog(MonsterCreatorCog(bot))