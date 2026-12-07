import random
from datetime import datetime, timezone
import discord
from discord import app_commands
from discord.ext import commands
from data import (
    CLASSES,
    load_players,
    save_players,
    get_total_stats,
    get_skill_multiplier,
    get_luck_bonuses,
    get_reflex_dodge,
)
from ui_frame import make_frame


DEFAULT_CLASS_SPD = {"warrior": 10, "mage": 12, "rogue": 18, "paladin": 8}
DEFAULT_CLASS_REF = {"warrior": 8, "mage": 10, "rogue": 16, "paladin": 6}
DEFAULT_CLASS_LUK = {"warrior": 5, "mage": 8, "rogue": 14, "paladin": 7}

STAT_SPECS = {
    "hp": ("max_hp", 20, "hp", "❤️ HP"),
    "mp": ("max_mp", 15, "mp", "🔷 MP"),
    "atk": ("atk", 3, None, "⚔️ ATK"),
    "def": ("def", 2, None, "🛡️ DEF"),
    "spd": ("spd", 2, None, "⚡ SPD"),
    "ref": ("ref", 2, None, "💨 REF"),
    "luk": ("luk", 2, None, "🍀 LUK"),
}


def _bar(current: int, maximum: int, length: int = 10, fill: str = "🟩", empty: str = "⬛") -> str:
    if maximum <= 0:
        return empty * length
    ratio = max(0.0, min(1.0, current / maximum))
    filled = int(round(ratio * length))
    return (fill * filled) + (empty * (length - filled))


def _is_valid_url(url: str | None) -> bool:
    if not url:
        return False
    cleaned = url.strip()
    return cleaned.startswith("https://") or cleaned.startswith("http://")


def _build_stats_embed(p: dict, target: discord.abc.User) -> discord.Embed:
    total_atk, total_def = get_total_stats(p)
    need_xp = p["level"] * 100
    w_text = f"`{p['weapon']} (+{p.get('weapon_plus', 0)})`" if p.get("weapon") else "`ไม่มี`"
    a_text = f"`{p['armor']} (+{p.get('armor_plus', 0)})`" if p.get("armor") else "`ไม่มี`"
    c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
    s_lvl = p.get("skill_level", 1)
    s_mult = get_skill_multiplier(p)

    spd = p.get("spd", 10)
    ref = p.get("ref", 8)
    luk = p.get("luk", 5)
    dodge_chance = get_reflex_dodge(p)
    crit_chance, drop_bonus = get_luck_bonuses(p)

    rp_name = p.get("rp_name") or p["name"]
    quote = p.get("quote") or "ยังไม่ได้ตั้งคำโปรยตัวละคร"

    embed = discord.Embed(
        title=f"🛡️ {rp_name}",
        description=f"*{quote}*\n**Lv.{p['level']} {p['class']}** • กิลด์: **{p.get('guild') or 'ไม่มีกิลด์'}**",
        color=discord.Color.from_rgb(138, 43, 226),
    )

    avatar_url = p.get("avatar_url") if _is_valid_url(p.get("avatar_url")) else target.display_avatar.url
    embed.set_thumbnail(url=avatar_url)

    hp_bar = _bar(p["hp"], p["max_hp"], fill="🟥", empty="⬛")
    mp_bar = _bar(p["mp"], p["max_mp"], fill="🟦", empty="⬛")
    xp_bar = _bar(p["xp"], need_xp, fill="🟨", empty="⬛")

    embed.add_field(name="❤️ พลังชีวิต (HP)", value=f"{hp_bar}\n`{p['hp']:,} / {p['max_hp']:,}`", inline=False)
    embed.add_field(name="🔷 มานา (MP)", value=f"{mp_bar}\n`{p['mp']:,} / {p['max_mp']:,}`", inline=False)
    embed.add_field(
        name="✨ ค่าประสบการณ์ (XP)",
        value=f"{xp_bar}\n`{p['xp']:,} / {need_xp:,}` • แต้มอัป: `{p['stat_points']}`",
        inline=False,
    )

    embed.add_field(name="⚔️ ATK รวม", value=f"`{total_atk}` *(ฐาน {p['atk']})*", inline=True)
    embed.add_field(name="🛡️ DEF รวม", value=f"`{total_def}` *(ฐาน {p['def']})*", inline=True)
    embed.add_field(name="⚡ SPD (ความเร็ว)", value=f"`{spd}`", inline=True)

    embed.add_field(
        name="💨 REF (ความไวตอบสนอง)",
        value=f"`{ref}` *(หลบหลีก {dodge_chance}%)*",
        inline=True,
    )
    embed.add_field(
        name="🍀 LUK (โชค)",
        value=f"`{luk}` *(คริ {crit_chance}% | ดรอป +{drop_bonus}%)*",
        inline=True,
    )
    embed.add_field(name="💰 ทอง", value=f"`{p['gold']:,}`", inline=True)

    embed.add_field(name="🗡️ อาวุธ", value=w_text, inline=True)
    embed.add_field(name="🦺 ชุดเกราะ", value=a_text, inline=True)

    embed.add_field(
        name="🔮 สกิลประจำอาชีพ",
        value=f"**{c_info['skill']}** `Lv.{s_lvl}` *(ตัวคูณ x{s_mult} | ใช้ {c_info['skill_mp']} MP)*",
        inline=False,
    )
    embed.set_footer(text=f"ผู้เล่น: {target.display_name} • ชัยชนะ: {p.get('wins', 0)} ครั้ง")
    return embed


def _build_rp_embed(p: dict, target: discord.abc.User) -> discord.Embed:
    rp_name = p.get("rp_name") or p["name"]
    quote = p.get("quote") or "ไม่ได้ระบุคำโปรย"
    appearance = p.get("appearance") or "*ยังไม่ได้ระบุรายละเอียดรูปลักษณ์/นิสัยตัวละคร*"

    embed = discord.Embed(
        title=f"🎭 แฟ้มโรลเพลย์: {rp_name}",
        description=f"> *\"{quote}\"*\n\n**📖 เรื่องราว / ลักษณะเด่น**\n{appearance}",
        color=discord.Color.from_rgb(75, 0, 130),
    )

    avatar_url = p.get("avatar_url") if _is_valid_url(p.get("avatar_url")) else target.display_avatar.url
    embed.set_thumbnail(url=avatar_url)

    rp_image_url = p.get("rp_image_url")
    if _is_valid_url(rp_image_url):
        embed.set_image(url=rp_image_url.strip())

    embed.add_field(name="อาชีพ / เลเวล", value=f"`Lv.{p['level']} {p['class']}`", inline=True)
    embed.add_field(name="สังกัดกิลด์", value=f"`{p.get('guild') or 'อิสระ (ไม่มีกิลด์)'}`", inline=True)
    embed.set_footer(text=f"เจ้าของตัวละคร: {target.display_name}")
    return embed


def _build_alloc_panel_embed(p: dict, last_note: str = "") -> discord.Embed:
    rp_name = p.get("rp_name") or p["name"]
    dodge_c = get_reflex_dodge(p)
    crit_c, drop_b = get_luck_bonuses(p)
    note_block = f"\n\n{last_note}" if last_note else ""
    desc = (
        f"กดปุ่มด้านล่างเพื่ออัปแต้มทีละ 1 แต้มได้ทันที\n"
        f"**แต้มสเตตัสคงเหลือ: `{p['stat_points']}` แต้ม**\n\n"
        f"• ❤️ **HP สูงสุด:** `{p['max_hp']:,}` *(+20/แต้ม)*\n"
        f"• 🔷 **MP สูงสุด:** `{p['max_mp']:,}` *(+15/แต้ม)*\n"
        f"• ⚔️ **ATK ฐาน:** `{p['atk']}` *(+3/แต้ม)*\n"
        f"• 🛡️ **DEF ฐาน:** `{p['def']}` *(+2/แต้ม)*\n"
        f"• ⚡ **SPD (ความเร็วเปิดเทิร์น):** `{p.get('spd', 10)}` *(+2/แต้ม)*\n"
        f"• 💨 **REF (ความไวตอบสนอง):** `{p.get('ref', 8)}` *(+2/แต้ม | หลบ {dodge_c}%)*\n"
        f"• 🍀 **LUK (โชค):** `{p.get('luk', 5)}` *(+2/แต้ม | คริ {crit_c}% | ดรอป +{drop_b}%)*"
        f"{note_block}"
    )
    return make_frame(
        title=f"⚡ แผงอัปสเตตัสของ {rp_name}",
        description=desc,
        footer="กดปุ่มเพื่ออัปแต้มได้เลย • ปุ่มจะหมดอายุหลัง 3 นาที",
        color=discord.Color.from_rgb(46, 204, 113),
    )


class AllocView(discord.ui.View):
    def __init__(self, uid: str, author_id: int):
        super().__init__(timeout=180)
        self.uid = uid
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=make_frame("⛔ แจ้งเตือน", "แผงอัปสเตตัสนี้กดได้เฉพาะเจ้าของคำสั่งครับ", color=discord.Color.red()),
                ephemeral=True,
            )
            return False
        return True

    async def _apply_stat(self, interaction: discord.Interaction, stat_key: str):
        players = load_players()
        if self.uid not in players:
            return await interaction.response.send_message(
                embed=make_frame("⚠️ ไม่พบตัวละคร", "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ", color=discord.Color.orange()),
                ephemeral=True,
            )

        p = players[self.uid]
        if p["stat_points"] <= 0:
            embed = _build_alloc_panel_embed(p, "⚠️ **แต้มสเตตัสหมดแล้ว!** เก็บเลเวลเพิ่มเพื่อรับแต้มใหม่ครับ")
            return await interaction.response.edit_message(embed=embed, view=self)

        main_k, gain, cur_k, label = STAT_SPECS[stat_key]
        defaults = {"spd": 10, "ref": 8, "luk": 5}
        p["stat_points"] -= 1
        p[main_k] = p.get(main_k, defaults.get(stat_key, 0)) + gain
        if cur_k:
            p[cur_k] = min(p[main_k], p[cur_k] + gain)
        save_players(players)

        embed = _build_alloc_panel_embed(p, f"✅ อัป **{label}** `+{gain}` สำเร็จ! *(เหลือ {p['stat_points']} แต้ม)*")
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="❤️ HP +20", style=discord.ButtonStyle.danger, row=0)
    async def btn_hp(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "hp")

    @discord.ui.button(label="🔷 MP +15", style=discord.ButtonStyle.primary, row=0)
    async def btn_mp(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "mp")

    @discord.ui.button(label="⚔️ ATK +3", style=discord.ButtonStyle.secondary, row=0)
    async def btn_atk(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "atk")

    @discord.ui.button(label="🛡️ DEF +2", style=discord.ButtonStyle.secondary, row=1)
    async def btn_def(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "def")

    @discord.ui.button(label="⚡ SPD +2", style=discord.ButtonStyle.success, row=1)
    async def btn_spd(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "spd")

    @discord.ui.button(label="💨 REF +2", style=discord.ButtonStyle.success, row=1)
    async def btn_ref(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "ref")

    @discord.ui.button(label="🍀 LUK +2", style=discord.ButtonStyle.success, row=2)
    async def btn_luk(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._apply_stat(interaction, "luk")


class ProfileView(discord.ui.View):
    def __init__(self, p: dict, target: discord.abc.User, author_id: int):
        super().__init__(timeout=120)
        self.p = p
        self.target = target
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=make_frame("⛔ แจ้งเตือน", "ปุ่มนี้กดได้เฉพาะผู้เรียกคำสั่งครับ", color=discord.Color.red()),
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="📊 สเตตัส & อุปกรณ์", style=discord.ButtonStyle.primary)
    async def stats_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = _build_stats_embed(self.p, self.target)
        await interaction.response.edit_message(embed=embed, view=self)

    @discord.ui.button(label="🎭 โรลเพลย์ & ภาพฉาก", style=discord.ButtonStyle.secondary)
    async def rp_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed = _build_rp_embed(self.p, self.target)
        await interaction.response.edit_message(embed=embed, view=self)


class CharacterCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @commands.hybrid_command(name="start", description="สร้างตัวละคร RPG และตั้งค่าเริ่มต้น (แยก SPD และความไวตอบสนอง REF)")
    @app_commands.choices(
        hero_class=[
            app_commands.Choice(name="Warrior (นักรบ)", value="warrior"),
            app_commands.Choice(name="Mage (จอมเวท)", value="mage"),
            app_commands.Choice(name="Rogue (นักฆ่า)", value="rogue"),
            app_commands.Choice(name="Paladin (อัศวินศักดิ์สิทธิ์)", value="paladin"),
        ]
    )
    @app_commands.describe(
        hero_class="เลือกอาชีพเริ่มต้น",
        rp_name="ชื่อตัวละครสำหรับโรลเพลย์",
        quote="คำโปรยหรือคติประจำตัว",
        appearance="รายละเอียดรูปลักษณ์ นิสัย หรือประวัติตัวละคร",
        start_spd="ตั้งค่าความเร็วเปิดเทิร์น (SPD) เริ่มต้น (เว้นว่างใช้ค่าตามอาชีพ)",
        start_ref="ตั้งค่าความไวตอบสนอง/หลบหลีก (REF) เริ่มต้น (เว้นว่างใช้ค่าตามอาชีพ)",
        avatar="อัปโหลดรูปโปรไฟล์ตัวละคร (มุมขวาบน)",
        rp_image="อัปโหลดภาพตัวละครเต็มตัว หรือภาพฉากโรล",
    )
    async def start(
        self,
        ctx: commands.Context,
        hero_class: str = "warrior",
        rp_name: str = None,
        quote: str = None,
        appearance: str = None,
        start_spd: int = None,
        start_ref: int = None,
        avatar: discord.Attachment = None,
        rp_image: discord.Attachment = None,
    ):
        await ctx.defer()
        key = hero_class.lower()
        if key not in CLASSES:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ เลือกอาชีพไม่ถูกต้อง",
                    "เลือกได้เฉพาะ `warrior`, `mage`, `rogue`, หรือ `paladin` ครับ",
                    color=discord.Color.orange(),
                )
            )

        if start_spd is not None and (start_spd < 1 or start_spd > 999):
            return await ctx.send(
                embed=make_frame("⚠️ ค่า SPD ไม่ถูกต้อง", "ค่า `start_spd` ต้องอยู่ระหว่าง `1` ถึง `999` ครับ", color=discord.Color.orange())
            )
        if start_ref is not None and (start_ref < 1 or start_ref > 999):
            return await ctx.send(
                embed=make_frame("⚠️ ค่า REF ไม่ถูกต้อง", "ค่าความไวตอบสนอง (`start_ref`) ต้องอยู่ระหว่าง `1` ถึง `999` ครับ", color=discord.Color.orange())
            )

        players = load_players()
        uid = str(ctx.author.id)
        if uid in players:
            existing_name = players[uid].get("rp_name") or players[uid]["name"]
            return await ctx.send(
                embed=make_frame(
                    "ℹ️ มีตัวละครอยู่แล้ว",
                    f"คุณมีตัวละคร **{existing_name}** (`Lv.{players[uid]['level']} {players[uid]['class']}`) อยู่แล้วครับ\nหากต้องการแก้ข้อมูลโรลให้ใช้ `/set_rp`",
                    footer=f"ผู้เล่น: {ctx.author.display_name}",
                    color=discord.Color.blue(),
                )
            )

        avatar_url = avatar.url if (avatar and avatar.content_type and avatar.content_type.startswith("image/")) else ""
        rp_image_url = rp_image.url if (rp_image and rp_image.content_type and rp_image.content_type.startswith("image/")) else ""

        c = CLASSES[key]
        init_spd = start_spd if start_spd is not None else c.get("spd", DEFAULT_CLASS_SPD.get(key, 10))
        init_ref = start_ref if start_ref is not None else c.get("ref", DEFAULT_CLASS_REF.get(key, 8))
        init_luk = c.get("luk", DEFAULT_CLASS_LUK.get(key, 5))
        chosen_rp_name = (rp_name or ctx.author.display_name).strip()[:60]

        players[uid] = {
            "name": ctx.author.display_name,
            "rp_name": chosen_rp_name,
            "quote": (quote or "").strip()[:160],
            "appearance": (appearance or "").strip()[:500],
            "avatar_url": avatar_url,
            "rp_image_url": rp_image_url,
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
            "spd": init_spd,
            "ref": init_ref,
            "luk": init_luk,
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

        embed = _build_rp_embed(players[uid], ctx.author)
        await ctx.send(
            content=(
                f"🎉 สร้างตัวละคร **{chosen_rp_name}** อาชีพ **{c['label']}** สำเร็จ!\n"
                f"⚡ ความเร็ว (`SPD`): `{init_spd}` | 💨 ความไวตอบสนอง (`REF`): `{init_ref}` | 🍀 โชค (`LUK`): `{init_luk}` | 💰 `300` ทอง"
            ),
            embed=embed,
        )

    @commands.hybrid_command(name="set_rp", description="แก้ไขชื่อโรล คำโปรย รูปตัวละคร หรือภาพฉากโรล")
    @app_commands.describe(
        rp_name="ชื่อตัวละครสำหรับโรลเพลย์",
        quote="คำโปรยหรือคติประจำตัว",
        appearance="รายละเอียดรูปลักษณ์ นิสัย หรือประวัติตัวละคร",
        avatar="อัปโหลดรูปโปรไฟล์ตัวละครใหม่",
        rp_image="อัปโหลดภาพตัวละครเต็มตัว หรือภาพฉากโรลใหม่",
    )
    async def set_rp(
        self,
        ctx: commands.Context,
        rp_name: str = None,
        quote: str = None,
        appearance: str = None,
        avatar: discord.Attachment = None,
        rp_image: discord.Attachment = None,
    ):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame("⚠️ ยังไม่มีตัวละคร", "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ", color=discord.Color.orange()),
                ephemeral=is_slash,
            )

        p = players[uid]
        updated = []
        if rp_name is not None:
            p["rp_name"] = rp_name.strip()[:60]
            updated.append("ชื่อโรล")
        if quote is not None:
            p["quote"] = quote.strip()[:160]
            updated.append("คำโปรย")
        if appearance is not None:
            p["appearance"] = appearance.strip()[:500]
            updated.append("รูปลักษณ์/นิสัย")
        if avatar is not None:
            if not (avatar.content_type and avatar.content_type.startswith("image/")):
                return await ctx.send(
                    embed=make_frame("⚠️ ไฟล์ไม่ถูกต้อง", "ไฟล์รูปโปรไฟล์ต้องเป็นไฟล์รูปภาพเท่านั้นครับ", color=discord.Color.red()),
                    ephemeral=is_slash,
                )
            p["avatar_url"] = avatar.url
            updated.append("รูปโปรไฟล์")
        if rp_image is not None:
            if not (rp_image.content_type and rp_image.content_type.startswith("image/")):
                return await ctx.send(
                    embed=make_frame("⚠️ ไฟล์ไม่ถูกต้อง", "ไฟล์ภาพฉากโรลต้องเป็นไฟล์รูปภาพเท่านั้นครับ", color=discord.Color.red()),
                    ephemeral=is_slash,
                )
            p["rp_image_url"] = rp_image.url
            updated.append("ภาพฉากโรล")

        if not updated:
            return await ctx.send(
                embed=make_frame("ℹ️ แจ้งเตือน", "กรุณาเลือกแก้ไขอย่างน้อย 1 อย่างครับ", color=discord.Color.blue()),
                ephemeral=is_slash,
            )

        save_players(players)
        embed = _build_rp_embed(p, ctx.author)
        await ctx.send(
            content=f"✅ อัปเดตข้อมูลโรลเพลย์ ({', '.join(updated)}) เรียบร้อยแล้วครับ!",
            embed=embed,
            ephemeral=is_slash,
        )

    @commands.hybrid_command(name="profile", description="ดูการ์ดตัวละคร สเตตัส และข้อมูลโรลเพลย์")
    @app_commands.describe(member="ผู้เล่นที่ต้องการดู (เว้นว่างเพื่อดูของตัวเอง)")
    async def profile(self, ctx: commands.Context, member: discord.Member = None):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)
        target = member or ctx.author
        players = load_players()
        uid = str(target.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame(
                    "⚠️ ไม่พบข้อมูลตัวละคร",
                    f"**{target.display_name}** ยังไม่ได้สร้างตัวละคร ใช้ `/start` ก่อนครับ",
                    color=discord.Color.orange(),
                ),
                ephemeral=is_slash,
            )

        p = players[uid]
        embed = _build_stats_embed(p, target)
        view = ProfileView(p, target, ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=is_slash)

    @commands.hybrid_command(name="skills", description="ดูข้อมูลสกิลประจำอาชีพและเลเวลสกิลปัจจุบัน")
    async def skills(self, ctx: commands.Context):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame("⚠️ ยังไม่มีตัวละคร", "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ", color=discord.Color.orange()),
                ephemeral=is_slash,
            )

        p = players[uid]
        c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
        s_lvl = p.get("skill_level", 1)
        s_mult = get_skill_multiplier(p)
        up_cost = s_lvl * 200

        embed = discord.Embed(
            title=f"🔮 สกิลของ {p.get('rp_name') or p['name']} ({p['class']})",
            description=f"**{c_info['skill']}** — {c_info['skill_desc']}",
            color=discord.Color.purple(),
        )
        embed.add_field(name="ระดับสกิล", value=f"`Lv.{s_lvl}`", inline=True)
        embed.add_field(name="ตัวคูณดาเมจ", value=f"`x{s_mult}` ATK", inline=True)
        embed.add_field(name="ค่าใช้ MP", value=f"`{c_info['skill_mp']}` MP", inline=True)
        embed.add_field(name="ค่าอัปสกิลขั้นถัดไป", value=f"`{up_cost:,}` ทอง (`/skill_up`)", inline=False)
        embed.set_footer(text=f"ทองคงเหลือ: {p['gold']:,} ทอง")
        await ctx.send(embed=embed, ephemeral=is_slash)

    @commands.hybrid_command(name="skill_up", description="อัปเลเวลสกิลประจำอาชีพให้แรงขึ้น")
    async def skill_up(self, ctx: commands.Context):
        await ctx.defer()
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame("⚠️ ยังไม่มีตัวละคร", "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ", color=discord.Color.orange())
            )

        p = players[uid]
        s_lvl = p.get("skill_level", 1)
        if s_lvl >= 10:
            return await ctx.send(
                embed=make_frame("🏆 เลเวลสูงสุดแล้ว", "สกิลประจำอาชีพอัปถึงเลเวลสูงสุด `Lv.10` แล้วครับ!", color=discord.Color.gold())
            )

        cost = s_lvl * 200
        if p["gold"] < cost:
            return await ctx.send(
                embed=make_frame(
                    "💸 ทองไม่พออัปสกิล",
                    f"ต้องการ `{cost:,}` ทอง แต่คุณมี `{p['gold']:,}` ทอง",
                    color=discord.Color.red(),
                )
            )

        p["gold"] -= cost
        p["skill_level"] = s_lvl + 1
        new_mult = get_skill_multiplier(p)
        save_players(players)

        c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
        await ctx.send(
            embed=make_frame(
                "✨ อัปเกรดสกิลสำเร็จ!",
                f"อัปสกิล **{c_info['skill']}** เป็น **Lv.{p['skill_level']}** สำเร็จ!\nตัวคูณดาเมจเพิ่มเป็น `x{new_mult}`",
                footer=f"ทองคงเหลือ: {p['gold']:,} ทอง",
                color=discord.Color.green(),
            )
        )

    @commands.hybrid_command(name="alloc", description="เปิดแผงกรอบอัปสเตตัสแบบกดปุ่มอัปเองได้เลย")
    async def alloc(self, ctx: commands.Context):
        is_slash = ctx.interaction is not None
        await ctx.defer(ephemeral=is_slash)
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame("⚠️ ยังไม่มีตัวละคร", "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ", color=discord.Color.orange()),
                ephemeral=is_slash,
            )

        p = players[uid]
        embed = _build_alloc_panel_embed(p)
        view = AllocView(uid=uid, author_id=ctx.author.id)
        await ctx.send(embed=embed, view=view, ephemeral=is_slash)

    @commands.hybrid_command(name="daily", description="รับรางวัลรายวัน (มีโอกาสรับโบนัสจากค่าโชค)")
    async def daily(self, ctx: commands.Context):
        await ctx.defer()
        players = load_players()
        uid = str(ctx.author.id)
        if uid not in players:
            return await ctx.send(
                embed=make_frame("⚠️ ยังไม่มีตัวละคร", "กรุณาสร้างตัวละครด้วย `/start` ก่อนครับ", color=discord.Color.orange())
            )

        p = players[uid]
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if p.get("last_daily") == today:
            return await ctx.send(
                embed=make_frame(
                    "⏳ รับรางวัลไปแล้ว",
                    "วันนี้คุณรับรางวัลรายวันไปแล้วครับ พรุ่งนี้ค่อยมารับใหม่นะ",
                    footer=f"ทองปัจจุบัน: {p['gold']:,} ทอง",
                    color=discord.Color.blue(),
                )
            )

        base_gold = 180 + p["level"] * 30
        _, drop_bonus = get_luck_bonuses(p)
        lucky_proc = random.random() * 100 < (15.0 + drop_bonus)
        bonus_gold = random.randint(100, 250) if lucky_proc else 0
        total_gold = base_gold + bonus_gold

        p["gold"] += total_gold
        p["last_daily"] = today
        p["inventory"]["HP Potion"] = p["inventory"].get("HP Potion", 0) + 2
        save_players(players)

        lucky_text = f"\n🍀 **Lucky Bonus!** โชคดีได้รับทองพิเศษเพิ่ม `+{bonus_gold:,}` ทอง!" if lucky_proc else ""
        await ctx.send(
            embed=make_frame(
                "🎁 รางวัลรายวัน (Daily Reward)",
                f"ได้รับ **{total_gold:,}** ทอง และ **HP Potion x2**{lucky_text}",
                footer=f"ทองรวมทั้งหมด: {p['gold']:,} ทอง",
                color=discord.Color.gold(),
            )
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(CharacterCog(bot))