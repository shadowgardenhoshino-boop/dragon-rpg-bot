import logging
import traceback
import uuid
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ค่าคงที่
# ---------------------------------------------------------------------------
AVATAR_DIR = Path("player_avatars")  # โฟลเดอร์เก็บรูปตัวโรลที่แนบมา (ลิงก์ของ Discord หมดอายุ จึงเก็บไฟล์เอง)
MAX_AVATAR_BYTES = 8 * 1024 * 1024
ALLOWED_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

DIVIDER = "━━━━━━━━━━━━━━━━━━━━"
INV_PAGE_SIZE = 10

CLASS_CHOICES = [
    app_commands.Choice(name="Warrior (นักรบ) — ถนัด: ดาบ, โล่", value="warrior"),
    app_commands.Choice(name="Mage (จอมเวท) — ถนัด: คฑา", value="mage"),
    app_commands.Choice(name="Rogue (นักฆ่า) — ถนัด: มีดสั้น", value="rogue"),
    app_commands.Choice(name="Paladin (อัศวินศักดิ์สิทธิ์) — ถนัด: ดาบ, โล่", value="paladin"),
    app_commands.Choice(name="Artificer (นักประดิษฐ์) — ถนัด: อุปกรณ์ (ปืน/เครื่องจักร)", value="artificer"),
]

STAT_CHOICES = [
    app_commands.Choice(name="ATK (พลังโจมตี +2)", value="atk"),
    app_commands.Choice(name="DEF (พลังป้องกัน +2)", value="def"),
    app_commands.Choice(name="HP (พลังชีวิตสูงสุด +15)", value="hp"),
    app_commands.Choice(name="MP (มานาสูงสุด +12)", value="mp"),
    app_commands.Choice(name="SPD (ความเร็ว +2)", value="spd"),
    app_commands.Choice(name="REF (ปฏิกิริยาหลบหลีก +2)", value="ref"),
    app_commands.Choice(name="LUK (โชค/คริติคอล +2)", value="luk"),
]

# สเตตัส: (ชื่อแสดง, อีโมจิ, ค่าที่เพิ่มต่อ 1 แต้ม)
STAT_INFO = {
    "atk": ("ATK", "⚔️", 2),
    "def": ("DEF", "🛡️", 2),
    "hp": ("HP", "❤️", 15),
    "mp": ("MP", "💧", 12),
    "spd": ("SPD", "💨", 2),
    "ref": ("REF", "🌀", 2),
    "luk": ("LUK", "🍀", 2),
}
STAT_ORDER = ["atk", "def", "hp", "mp", "spd", "ref", "luk"]

# อีโมจิและสีประจำสายอาชีพ
CLASS_STYLE = {
    "warrior": ("⚔️", discord.Color.from_rgb(220, 70, 60)),
    "mage": ("🔮", discord.Color.from_rgb(80, 120, 240)),
    "rogue": ("🗡️", discord.Color.from_rgb(60, 170, 110)),
    "paladin": ("🛡️", discord.Color.from_rgb(240, 200, 70)),
    "artificer": ("⚙️", discord.Color.from_rgb(235, 140, 50)),
}
DEFAULT_STYLE = ("✦", discord.Color.from_rgb(138, 43, 226))

CATEGORY_ORDER = ["weapon", "armor", "consumable", "other"]
CATEGORY_TITLES = {
    "weapon": "⚔️ อาวุธ",
    "armor": "🛡️ ชุดเกราะ",
    "consumable": "🧪 ไอเทมใช้งาน",
    "other": "📦 อื่นๆ",
}

IMPORTANT_COMMANDS_TEXT = (
    "• `/profile` — ดูบัตรตัวละครและข้อมูลโรล\n"
    "• `/edit_profile` — แก้ไขชื่อ ชุด นิสัย หรือรูปตัวโรล\n"
    "• `/equip` / `/unequip` — สวมใส่หรือถอดอาวุธ/เกราะ\n"
    "• `/inventory` / `/use_item` — เปิดกระเป๋าหรือใช้ไอเทม\n"
    "• `/upgrade_stat` — อัปแต้มสเตตัสเมื่อเลเวลอัป\n"
    "• `/shop` / `/buy` — ดูร้านค้าและซื้อของ"
)


# ---------------------------------------------------------------------------
# ตัวช่วยทั่วไป
# ---------------------------------------------------------------------------
def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_player_xp(player: dict) -> int:
    """Convert carried XP into levels; return the number of levels gained."""
    level = max(1, _int(player.get("level"), 1))
    xp = max(0, _int(player.get("xp")))
    # Backfill legacy records whose total_xp was never maintained.
    lifetime_floor = ((level - 1) * level // 2) * 100 + xp
    total_xp = max(0, _int(player.get("total_xp")), lifetime_floor)
    gained = 0
    while level < 1_000_000 and xp >= level * 100:
        xp -= level * 100
        level += 1
        gained += 1
    player["level"] = level
    player["xp"] = xp
    player["total_xp"] = total_xp
    if gained:
        player["stat_points"] = max(0, _int(player.get("stat_points"))) + gained * 5
    return gained


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not verify character admin access")
        return False


def _clip(text, limit: int) -> str:
    text = str(text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _bar(current: int, maximum: int, fill: str, length: int = 10) -> str:
    if maximum <= 0:
        return "⬛" * length
    ratio = max(0.0, min(1.0, current / maximum))
    filled = round(ratio * length)
    if current > 0 and filled == 0:
        filled = 1  # ยังมีชีวิตอยู่ ให้เห็นอย่างน้อย 1 ช่อง
    return fill * filled + "⬛" * (length - filled)


def _hp_fill(current: int, maximum: int) -> str:
    ratio = current / maximum if maximum > 0 else 0
    if ratio > 0.5:
        return "🟩"
    if ratio > 0.25:
        return "🟨"
    return "🟥"


def _style(class_key: str):
    return CLASS_STYLE.get(str(class_key), DEFAULT_STYLE)


async def _reply(
    interaction: discord.Interaction,
    content: Optional[str] = None,
    *,
    embed: Optional[discord.Embed] = None,
    file: Optional[discord.File] = None,
    view: Optional[discord.ui.View] = None,
    ephemeral: bool = True,
):
    """ส่งข้อความตอบกลับ ไม่ว่าจะตอบครั้งแรกหรือหลัง defer แล้ว"""
    kwargs = {"ephemeral": ephemeral}
    if content is not None:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    if file is not None:
        kwargs["file"] = file
    if view is not None:
        kwargs["view"] = view
    if interaction.response.is_done():
        return await interaction.followup.send(**kwargs)
    return await interaction.response.send_message(**kwargs)


# ---------------------------------------------------------------------------
# รูปตัวโรล (เก็บเป็นไฟล์ในเครื่อง)
# ---------------------------------------------------------------------------
async def _resolve_avatar(
    uid: str,
    avatar_file: Optional[discord.Attachment],
    avatar_url: Optional[str],
) -> tuple[dict, Optional[str]]:
    """คืนค่า (ฟิลด์ที่ต้องอัปเดต, ข้อความ error)

    ถ้าไม่ได้ส่งรูปมาเลย จะคืน {} แปลว่าไม่ต้องเปลี่ยนอะไร
    """
    if avatar_file is not None:
        content_type = (avatar_file.content_type or "").split(";")[0].lower()
        ext = ALLOWED_TYPES.get(content_type)
        if ext is None:
            return {}, "ไฟล์รูปตัวโรลต้องเป็น PNG, JPG, WEBP หรือ GIF เท่านั้นครับ"
        if avatar_file.size > MAX_AVATAR_BYTES:
            return {}, "ไฟล์รูปตัวโรลต้องมีขนาดไม่เกิน 8 MB ครับ"

        AVATAR_DIR.mkdir(parents=True, exist_ok=True)
        path = AVATAR_DIR / f"{uid}_{uuid.uuid4().hex[:6]}{ext}"
        try:
            await avatar_file.save(path)
        except (discord.HTTPException, OSError) as e:
            log.warning("บันทึกรูปตัวโรลไม่สำเร็จ: %s", e)
            return {}, "บันทึกรูปไม่สำเร็จ ลองส่งใหม่อีกครั้งครับ"
        # avatar_url เก็บลิงก์ Discord ไว้ให้ cog อื่นที่ยังอ่านฟิลด์นี้ ส่วน avatar_file คือไฟล์จริงที่ไม่หมดอายุ
        return {"avatar_url": avatar_file.url, "avatar_file": path.as_posix()}, None

    if avatar_url:
        cleaned = avatar_url.strip()
        if cleaned.startswith(("http://", "https://")):
            return {"avatar_url": cleaned, "avatar_file": None}, None
        return {}, "ลิงก์รูปตัวโรลต้องขึ้นต้นด้วย http:// หรือ https:// ครับ"

    return {}, None


def _delete_local_avatar(ref: Optional[str]) -> None:
    """ลบไฟล์รูปเก่า (เฉพาะไฟล์ที่อยู่ในโฟลเดอร์ player_avatars เท่านั้น)"""
    if not ref or str(ref).startswith(("http://", "https://")):
        return
    try:
        path = Path(ref)
        if path.is_file() and AVATAR_DIR.resolve() in path.resolve().parents:
            path.unlink()
    except OSError:
        pass


def avatar_payload(player: dict) -> tuple[Optional[discord.File], Optional[str]]:
    """คืนค่า (ไฟล์ที่ต้องแนบ, url สำหรับ embed) ของรูปตัวโรล

    cog อื่นที่แสดงรูปตัวโรลควรเรียกฟังก์ชันนี้ แทนการอ่าน avatar_url ตรงๆ
    """
    ref = player.get("avatar_file")
    if ref:
        path = Path(ref)
        if path.is_file():
            return discord.File(path, filename=path.name), f"attachment://{path.name}"
    url = str(player.get("avatar_url") or "")
    if url.startswith(("http://", "https://")):
        return None, url
    return None, None


# ---------------------------------------------------------------------------
# ตรรกะกระเป๋า / อุปกรณ์ (ใช้ร่วมกันทั้งคำสั่งและปุ่มในกระเป๋า)
# ---------------------------------------------------------------------------
def _category(item_name: str) -> str:
    info = data.ITEMS.get(item_name, {})
    kind = str(info.get("type", "")).lower() if isinstance(info, dict) else ""
    return kind if kind in ("weapon", "armor", "consumable") else "other"


def _inventory_entries(player: dict) -> list[tuple[str, int, str]]:
    entries = []
    for name, qty in (player.get("inventory") or {}).items():
        amount = _int(qty)
        if amount > 0:
            entries.append((str(name), amount, _category(str(name))))
    order = {key: i for i, key in enumerate(CATEGORY_ORDER)}
    entries.sort(key=lambda e: (order[e[2]], e[0].lower()))
    return entries


def _find_item(player: dict, name: str) -> Optional[str]:
    needle = name.strip().lower()
    for key, qty in (player.get("inventory") or {}).items():
        if str(key).lower() == needle and _int(qty) > 0:
            return str(key)
    return None


def _take_one(inv: dict, key: str) -> None:
    inv[key] = _int(inv.get(key)) - 1
    if inv[key] <= 0:
        del inv[key]


def _apply_equip(player: dict, key: str) -> tuple[list[str], Optional[str]]:
    """สวมใส่ไอเทม (แก้ข้อมูล player ตรงๆ) คืนค่า (บรรทัดคำอธิบาย, url รูปไอเทม)"""
    item_type = _category(key)
    inv = player.setdefault("inventory", {})
    _take_one(inv, key)

    old_item = player.get(item_type)
    if old_item:
        inv[old_item] = _int(inv.get(old_item)) + 1
    player[item_type] = key

    c_info = data.get_class_info(player) or {}
    w_cat = data.get_weapon_category(key)
    total_atk, total_def = data.get_total_stats(player)

    lines = [f"สวมใส่ **{key}** เรียบร้อยแล้ว!"]
    if w_cat:
        lines.append(f"หมวด: **{w_cat}**")
    if item_type == "weapon":
        if data.is_using_fav_weapon(player):
            lines.append(
                f"✅ **ตรงสายที่ถนัด ({c_info.get('label', '-')})!** "
                f"โบนัส +{c_info.get('fav_weapon_atk_bonus', 0)} ATK / +{c_info.get('fav_weapon_def_bonus', 0)} DEF"
            )
        else:
            fav_str = ", ".join(c_info.get("fav_weapons", [])) or "-"
            lines.append(f"ℹ️ สายของคุณถนัดหมวด: **{fav_str}**")
    lines.append(f"พลังรบรวม: ATK **{total_atk}** | DEF **{total_def}**")
    return lines, data.get_item_image(key)


def _apply_use(player: dict, key: str) -> str:
    """ใช้ไอเทมฟื้นฟู (แก้ข้อมูล player ตรงๆ) คืนข้อความสรุป"""
    info = data.ITEMS.get(key, {})
    heal_hp = _int(info.get("heal_hp"))
    heal_mp = _int(info.get("heal_mp"))

    max_hp = _int(player.get("max_hp"), 100)
    max_mp = _int(player.get("max_mp"), 50)
    player["hp"] = min(max_hp, _int(player.get("hp")) + heal_hp)
    player["mp"] = min(max_mp, _int(player.get("mp")) + heal_mp)
    _take_one(player.setdefault("inventory", {}), key)

    gains = []
    if heal_hp:
        gains.append(f"+{heal_hp} HP")
    if heal_mp:
        gains.append(f"+{heal_mp} MP")
    gain_text = f" ({' '.join(gains)})" if gains else ""
    return f"ใช้ **{key}**{gain_text} • HP **{player['hp']}/{max_hp}** | MP **{player['mp']}/{max_mp}**"


def _stat_value(player: dict, stat: str) -> int:
    if stat == "hp":
        return _int(player.get("max_hp"), 100)
    if stat == "mp":
        return _int(player.get("max_mp"), 50)
    return _int(player.get(stat), 5)


def _apply_stat(player: dict, stat: str, points: int) -> None:
    gain = STAT_INFO[stat][2] * points
    if stat == "hp":
        player["max_hp"] = _int(player.get("max_hp"), 100) + gain
        player["hp"] = _int(player.get("hp"), 100) + gain
    elif stat == "mp":
        player["max_mp"] = _int(player.get("max_mp"), 50) + gain
        player["mp"] = _int(player.get("mp"), 50) + gain
    else:
        player[stat] = _int(player.get(stat), 5) + gain
    player["stat_points"] = _int(player.get("stat_points")) - points


def _inventory_choices(user_id: int, current: str, kinds: tuple) -> list[app_commands.Choice[str]]:
    player = data.load_players().get(str(user_id))
    if not player:
        return []
    needle = current.strip().lower()
    choices = []
    for name, qty, cat in _inventory_entries(player):
        if cat not in kinds:
            continue
        if needle and needle not in name.lower():
            continue
        choices.append(app_commands.Choice(name=f"{name} (x{qty})"[:100], value=name[:100]))
        if len(choices) >= 25:
            break
    return choices


# ---------------------------------------------------------------------------
# สร้าง Embed
# ---------------------------------------------------------------------------
def build_new_player_embed(player: dict, c_key: str) -> tuple[discord.Embed, Optional[discord.File]]:
    emoji, color = _style(c_key)
    c_info = data.CLASSES[c_key]
    fav_str = ", ".join(c_info.get("fav_weapons", [])) or "-"

    embed = discord.Embed(
        title=f"{emoji} สร้างตัวละครสำเร็จ: {player['name']}",
        description=(
            f"สายอาชีพ **{c_info.get('label', '-')}** • Lv.**1** • XP **0 / 100**\n"
            f"{DIVIDER}"
        ),
        color=color,
    )
    embed.add_field(name="👗 ลักษณะการแต่งตัว", value=_clip(player.get("outfit") or "-", 300), inline=True)
    embed.add_field(name="💭 นิสัย", value=_clip(player.get("personality") or "-", 300), inline=True)
    embed.add_field(
        name="📊 ค่าสถานะเริ่มต้น",
        value=(
            f"❤️ HP **{c_info.get('hp', 0)}** • 💧 MP **{c_info.get('mp', 0)}**\n"
            f"⚔️ ATK **{c_info.get('atk', 0)}** • 🛡️ DEF **{c_info.get('def', 0)}**\n"
            f"💨 SPD **{c_info.get('spd', 0)}** • 🌀 REF **{c_info.get('ref', 0)}** • 🍀 LUK **{c_info.get('luk', 0)}**"
        ),
        inline=False,
    )
    embed.add_field(
        name="🎯 ความถนัดและสกิล",
        value=(
            f"อาวุธที่ถนัด: **{fav_str}**\n"
            f"สกิล: **{c_info.get('skill', '-')}** ({c_info.get('skill_mp', 0)} MP)"
        ),
        inline=False,
    )
    embed.add_field(
        name=f"🔮 บัพประจำสาย: {c_info.get('perk_name', '-')}",
        value=_clip(c_info.get("perk_desc", "-"), 1000),
        inline=False,
    )
    embed.add_field(name="📌 คำสั่งสำคัญที่ควรรู้", value=IMPORTANT_COMMANDS_TEXT, inline=False)
    embed.set_footer(text="เห็นเฉพาะคุณ • เริ่มด้วย /profile เพื่อดูบัตรตัวละคร")

    file, url = avatar_payload(player)
    if url:
        embed.set_image(url=url)
    return embed, file


PROFILE_TABS = [
    ("overview", "ภาพรวม", "📋"),
    ("stats", "สเตตัส", "⚔️"),
    ("equip", "อุปกรณ์", "🎒"),
    ("help", "คำสั่ง", "📌"),
]


def build_profile(player: dict, target, tab: str) -> tuple[discord.Embed, Optional[discord.File]]:
    c_key = str(player.get("class_key", "warrior"))
    emoji, color = _style(c_key)
    c_info = data.get_class_info(player) or {}
    char_name = player.get("name") or target.display_name
    lvl = max(1, _int(player.get("level"), 1))
    gold = _int(player.get("gold"))
    stat_pts = _int(player.get("stat_points"))
    tab_name = next((label for key, label, _ in PROFILE_TABS if key == tab), "")

    embed = discord.Embed(color=color)
    embed.set_author(name=f"ผู้เล่น: {target.display_name}", icon_url=target.display_avatar.url)
    embed.title = f"{emoji} {char_name}" if tab == "overview" else f"{emoji} {char_name} · {tab_name}"
    embed.description = (
        f"**{c_info.get('label', '-')}** • Lv.**{lvl}** • 💰 **{gold:,} G**\n{DIVIDER}"
    )
    file: Optional[discord.File] = None

    if tab == "overview":
        hp, max_hp = _int(player.get("hp")), max(1, _int(player.get("max_hp"), 100))
        mp, max_mp = _int(player.get("mp")), max(1, _int(player.get("max_mp"), 50))
        xp = _int(player.get("xp"))
        next_xp = max(1, lvl * 100)
        rem_xp = max(0, next_xp - xp)
        total_xp = _int(player.get("total_xp"), xp)
        xp_pct = round(min(100.0, (xp / next_xp) * 100), 1)

        embed.add_field(
            name="📊 พลังชีวิต • มานา • XP",
            value=(
                f"❤️ **HP** `{hp}/{max_hp}`\n{_bar(hp, max_hp, _hp_fill(hp, max_hp))}\n"
                f"💧 **MP** `{mp}/{max_mp}`\n{_bar(mp, max_mp, '🟦')}\n"
                f"✨ **XP** `{xp}/{next_xp}` ({xp_pct}%)\n{_bar(xp, next_xp, '🟪')}\n"
                f"*อีก **{rem_xp}** XP เลเวลอัป • สะสม **{total_xp:,}** XP*"
            ),
            inline=False,
        )
        embed.add_field(
            name="🎭 ข้อมูลตัวละครโรลเพลย์",
            value=(
                f"> **การแต่งตัว:** {_clip(player.get('outfit') or '-', 300)}\n"
                f"> **นิสัย:** {_clip(player.get('personality') or '-', 300)}"
            ),
            inline=False,
        )
    elif tab == "stats":
        total_atk, total_def = data.get_total_stats(player)
        crit_chance, drop_bonus = data.get_luck_bonuses(player)
        dodge_chance = data.get_reflex_dodge(player)
        skill_mult = data.get_skill_multiplier(player)

        embed.add_field(
            name="⚔️ พลังรบรวม",
            value=(
                f"• **ATK** **{total_atk}** *(ฐาน {_int(player.get('atk'), 10)})*\n"
                f"• **DEF** **{total_def}** *(ฐาน {_int(player.get('def'), 5)})*\n"
                f"• **SPD** **{_int(player.get('spd'), 10)}** • **REF** **{_int(player.get('ref'), 8)}** • **LUK** **{_int(player.get('luk'), 5)}**"
            ),
            inline=True,
        )
        embed.add_field(
            name="🎯 โบนัส & สกิล",
            value=(
                f"• **CRIT** **{crit_chance}%**\n"
                f"• **หลบหลีก** **{dodge_chance}%**\n"
                f"• **ดรอป** **+{drop_bonus}%**\n"
                f"• **สกิล** **x{skill_mult}** *(Lv.{_int(player.get('skill_level'), 1)})*"
            ),
            inline=True,
        )
        fav_list = c_info.get("fav_weapons", [])
        embed.add_field(
            name=f"🔮 บัพประจำสาย: {c_info.get('perk_name', '-')}",
            value=f"**สายที่ถนัด:** `{', '.join(fav_list) if fav_list else '-'}`\n{_clip(c_info.get('perk_desc', '-'), 900)}",
            inline=False,
        )

    elif tab == "equip":
        weapon_name = player.get("weapon")
        armor_name = player.get("armor")

        if weapon_name:
            w_cat = data.get_weapon_category(weapon_name)
            cat_tag = f" `[{w_cat}]`" if w_cat else ""
            w_plus = _int(player.get("weapon_plus"))
            plus_tag = f" **+{w_plus}**" if w_plus > 0 else ""
            if data.is_using_fav_weapon(player):
                atk_b = c_info.get("fav_weapon_atk_bonus", 0)
                def_b = c_info.get("fav_weapon_def_bonus", 0)
                fav_tag = f"\n└ ✨ **ตรงสายถนัด!** บัพ `+{atk_b} ATK` / `+{def_b} DEF`"
            else:
                fav_tag = "\n└ *ไม่ตรงสายอาวุธที่ถนัด*"
            weapon_text = f"**{weapon_name}**{plus_tag}{cat_tag}{fav_tag}"
        else:
            weapon_text = "*ไม่ได้สวมใส่*"

        if armor_name:
            a_cat = data.get_weapon_category(armor_name)
            a_cat_tag = f" `[{a_cat}]`" if a_cat else ""
            a_plus = _int(player.get("armor_plus"))
            a_plus_tag = f" **+{a_plus}**" if a_plus > 0 else ""
            armor_text = f"**{armor_name}**{a_plus_tag}{a_cat_tag}"
        else:
            armor_text = "*ไม่ได้สวมใส่*"

        embed.add_field(name="⚔️ อาวุธ", value=weapon_text, inline=False)
        embed.add_field(name="🛡️ ชุดเกราะ / โล่", value=armor_text, inline=False)
        embed.add_field(
            name="💡 เคล็ดลับ",
            value="ใช้ `/inventory` แล้วเลือกไอเทมจากเมนู เพื่อสวมใส่ได้ในคลิกเดียว",
            inline=False,
        )
        weapon_img = data.get_item_image(weapon_name) if weapon_name else None
        if weapon_img:
            embed.set_thumbnail(url=weapon_img)

    else:  # help
        embed.add_field(name="📌 คำสั่งสำคัญ", value=IMPORTANT_COMMANDS_TEXT, inline=False)

    footer = ["เห็นเฉพาะคุณ"]
    if stat_pts > 0:
        footer.append(f"มีแต้มอัปสเตตัส {stat_pts} แต้ม (/upgrade_stat)")
    embed.set_footer(text=" • ".join(footer))
    file, url = avatar_payload(player)
    if url:
        embed.set_image(url=url)
    return embed, file


def build_inventory_embed(player: dict, page: int, total_pages: int, notice: str = "") -> discord.Embed:
    entries = _inventory_entries(player)
    chunk = entries[page * INV_PAGE_SIZE:(page + 1) * INV_PAGE_SIZE]

    lines: list[str] = []
    last_cat = None
    for name, qty, cat in chunk:
        if cat != last_cat:
            lines.append(f"\n**{CATEGORY_TITLES[cat]}**")
            last_cat = cat
        info = data.ITEMS.get(name, {})
        w_type = info.get("weapon_type") if isinstance(info, dict) else None
        tag = f" `[{w_type}]`" if w_type else ""
        lines.append(f"• **{name}**{tag} ×{qty}")

    equipped = (
        f"⚔️ {player.get('weapon') or '—'}  •  🛡️ {player.get('armor') or '—'}"
    )
    parts = []
    if notice:
        parts.append(notice)
    parts.append(f"**สวมใส่อยู่:** {equipped}")
    parts.append(DIVIDER)
    parts.append("\n".join(lines).strip() if lines else "*กระเป๋าว่างเปล่า*")

    embed = discord.Embed(
        title=f"🎒 กระเป๋าของ {player.get('name', 'ผู้เล่น')}",
        description="\n".join(parts)[:4000],
        color=discord.Color.gold(),
    )
    embed.set_footer(
        text=f"หน้า {page + 1}/{total_pages} • 💰 {_int(player.get('gold')):,} G • เลือกไอเทมจากเมนูเพื่อสวมใส่/ใช้"
    )
    return embed


def build_upgrade_embed(player: dict, notice: str = "") -> discord.Embed:
    points = max(0, _int(player.get("stat_points")))
    emoji, color = _style(str(player.get("class_key", "")))
    status = "เลือกปุ่มเพื่อใช้ 1 แต้ม หรือเลือกเมนูเพื่อใช้หลายแต้มพร้อมกัน" if points else "เลเวลอัปเพื่อรับแต้มเพิ่ม"
    head = f"\n{notice}" if notice else ""
    embed = discord.Embed(
        title=f"{emoji} แผงอัปสเตตัส · {player.get('name', 'ผู้เล่น')}",
        description=f"🎯 แต้มคงเหลือ **{points:,}**\n{status}{head}",
        color=color,
    )
    for title, stats in (
        ("⚔️ การต่อสู้", ("atk", "def", "luk")),
        ("❤️ พลังชีวิต", ("hp", "mp")),
        ("💨 การเคลื่อนไหว", ("spd", "ref")),
    ):
        lines = []
        for stat in stats:
            label, icon, gain = STAT_INFO[stat]
            lines.append(f"{icon} **{label}** · {_stat_value(player, stat):,} → +{gain}/แต้ม")
        embed.add_field(name=title, value="\n".join(lines), inline=False)
    embed.set_footer(text="เห็นเฉพาะคุณ · ปุ่มใช้ 1 แต้ม · เมนูเลือกใช้หลายแต้ม")
    return embed


# ---------------------------------------------------------------------------
# View พื้นฐาน (เช็กเจ้าของ + จัดการ error + ปิดปุ่มเมื่อหมดเวลา)
# ---------------------------------------------------------------------------
class OwnedView(discord.ui.View):
    def __init__(self, owner_id: int, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.origin: Optional[discord.Interaction] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("❌ ปุ่มนี้ไม่ใช่ของคุณครับ", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if self.origin is None:
            return
        for child in self.children:
            child.disabled = True
        try:
            await self.origin.edit_original_response(view=self)
        except discord.HTTPException:
            pass

    async def on_error(self, interaction: discord.Interaction, error: Exception, item) -> None:
        log.error("View error: %s", "".join(traceback.format_exception(type(error), error, error.__traceback__)))
        try:
            await _reply(interaction, "❌ เกิดข้อผิดพลาดภายในระบบ ลองกดใหม่อีกครั้งครับ")
        except discord.HTTPException:
            pass

    async def _gone(self, interaction: discord.Interaction):
        """ใช้เมื่อข้อมูลตัวละครหายไประหว่างใช้งาน"""
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="❌ ไม่พบข้อมูลตัวละคร",
                description="ใช้ `/start` เพื่อสร้างตัวละครก่อนครับ",
                color=discord.Color.red(),
            ),
            view=None,
            attachments=[],
        )


# ---------------------------------------------------------------------------
# /profile — แท็บภาพรวม / สเตตัส / อุปกรณ์ / คำสั่ง
# ---------------------------------------------------------------------------
class TabButton(discord.ui.Button):
    def __init__(self, tab: str, label: str, emoji: str):
        super().__init__(label=label, emoji=emoji, style=discord.ButtonStyle.secondary)
        self.tab = tab

    async def callback(self, interaction: discord.Interaction):
        view: "ProfileView" = self.view  # type: ignore[assignment]
        view.tab = self.tab
        await view.refresh(interaction)


class ProfileUpgradeButton(discord.ui.Button):
    def __init__(self):
        super().__init__(label="อัปสเตตัส", emoji="🎯", style=discord.ButtonStyle.success, row=1)

    async def callback(self, interaction: discord.Interaction):
        profile = self.view
        if not isinstance(profile, ProfileView) or interaction.user.id != profile.target.id:
            return await interaction.response.send_message("อัปสเตตัสได้เฉพาะตัวละครของคุณครับ", ephemeral=True)
        player = data.load_players().get(str(interaction.user.id))
        if not isinstance(player, dict):
            return await interaction.response.send_message("ไม่พบตัวละคร ใช้ /start ก่อนครับ", ephemeral=True)
        panel = UpgradeView(interaction.user.id)
        await interaction.response.send_message(embed=panel.render(player), view=panel, ephemeral=True)
        panel.origin = interaction


class ProfileView(OwnedView):
    def __init__(self, viewer_id: int, target):
        super().__init__(viewer_id, timeout=300)
        self.target = target
        self.tab = "overview"
        for key, label, emoji in PROFILE_TABS:
            self.add_item(TabButton(key, label, emoji))
        if viewer_id == target.id:
            self.add_item(ProfileUpgradeButton())
        self._sync()

    def _sync(self):
        for child in self.children:
            if isinstance(child, TabButton):
                child.style = (
                    discord.ButtonStyle.primary if child.tab == self.tab else discord.ButtonStyle.secondary
                )

    def render(self) -> Optional[tuple[discord.Embed, Optional[discord.File]]]:
        players = data.load_players()
        player = players.get(str(self.target.id))
        if not player:
            return None
        before = tuple(_int(player.get(key)) for key in ("level", "xp", "total_xp", "stat_points"))
        _normalize_player_xp(player)
        after = tuple(_int(player.get(key)) for key in ("level", "xp", "total_xp", "stat_points"))
        if after != before:
            try:
                data.save_players(players)
            except Exception:
                log.exception("Could not save normalized XP progression for player %s", self.target.id)
        return build_profile(player, self.target, self.tab)

    async def refresh(self, interaction: discord.Interaction):
        built = self.render()
        if built is None:
            await self._gone(interaction)
            return
        self._sync()
        embed, file = built
        await interaction.response.edit_message(
            embed=embed, view=self, attachments=[file] if file else []
        )


# ---------------------------------------------------------------------------
# /inventory — แบ่งหมวด แบ่งหน้า เลือกไอเทมเพื่อสวมใส่/ใช้ได้ทันที
# ---------------------------------------------------------------------------
class ItemSelect(discord.ui.Select):
    def __init__(self, chunk: list[tuple[str, int, str]]):
        options = []
        for name, qty, cat in chunk:
            if cat not in ("weapon", "armor", "consumable"):
                continue
            verb = "ใช้" if cat == "consumable" else "สวมใส่"
            icon = {"weapon": "⚔️", "armor": "🛡️", "consumable": "🧪"}[cat]
            options.append(
                discord.SelectOption(
                    label=f"{verb} {name}"[:100],
                    value=name[:100],
                    description=f"มี {qty} ชิ้น"[:100],
                    emoji=icon,
                )
            )
        super().__init__(
            placeholder="🎯 เลือกไอเทมเพื่อสวมใส่ / ใช้",
            options=options,
            min_values=1,
            max_values=1,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        view: "InventoryView" = self.view  # type: ignore[assignment]
        await view.perform(interaction, self.values[0])


class InventoryView(OwnedView):
    def __init__(self, owner_id: int):
        super().__init__(owner_id, timeout=300)
        self.uid = str(owner_id)
        self.page = 0
        self.total_pages = 1
        self.notice = ""
        self.item_select: Optional[ItemSelect] = None

    def _sync(self, player: dict):
        entries = _inventory_entries(player)
        self.total_pages = max(1, -(-len(entries) // INV_PAGE_SIZE))
        self.page = max(0, min(self.page, self.total_pages - 1))
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1
        self.page_label.label = f"{self.page + 1}/{self.total_pages}"

        if self.item_select is not None:
            self.remove_item(self.item_select)
            self.item_select = None
        chunk = entries[self.page * INV_PAGE_SIZE:(self.page + 1) * INV_PAGE_SIZE]
        select = ItemSelect(chunk)
        if select.options:
            self.item_select = select
            self.add_item(select)

    def render(self, player: dict) -> discord.Embed:
        self._sync(player)
        embed = build_inventory_embed(player, self.page, self.total_pages, self.notice)
        self.notice = ""
        return embed

    async def refresh(self, interaction: discord.Interaction, player: Optional[dict] = None):
        player = player or data.load_players().get(self.uid)
        if not player:
            await self._gone(interaction)
            return
        await interaction.response.edit_message(embed=self.render(player), view=self)

    async def perform(self, interaction: discord.Interaction, item_name: str):
        data.sync_items_with_custom()
        players = data.load_players()  # โหลดใหม่ทุกครั้งที่กด กันข้อมูลเก่า
        player = players.get(self.uid)
        if not player:
            await self._gone(interaction)
            return

        key = _find_item(player, item_name)
        if key is None:
            self.notice = f"❌ ไม่พบ **{_clip(item_name, 40)}** ในกระเป๋าแล้ว"
        else:
            cat = _category(key)
            if cat in ("weapon", "armor"):
                _apply_equip(player, key)
                data.save_players(players)
                atk, df = data.get_total_stats(player)
                self.notice = f"✅ สวมใส่ **{key}** แล้ว • ATK **{atk}** | DEF **{df}**"
            elif cat == "consumable":
                text = _apply_use(player, key)
                data.save_players(players)
                self.notice = f"🧪 {text}"
            else:
                self.notice = f"❌ **{key}** ใช้หรือสวมใส่ไม่ได้ครับ"
        await self.refresh(interaction, player)

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        await self.refresh(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def page_label(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(self.total_pages - 1, self.page + 1)
        await self.refresh(interaction)


# ---------------------------------------------------------------------------
# /upgrade_stat — แผงปุ่มอัปสเตตัส
# ---------------------------------------------------------------------------
class StatButton(discord.ui.Button):
    def __init__(self, stat: str, row: int):
        label, icon, gain = STAT_INFO[stat]
        super().__init__(
            label=f"{label} +{gain}", emoji=icon, style=discord.ButtonStyle.primary, row=row
        )
        self.stat = stat

    async def callback(self, interaction: discord.Interaction):
        view: "UpgradeView" = self.view  # type: ignore[assignment]
        await view.spend(interaction, self.stat)


class StatAmountModal(discord.ui.Modal, title="เลือกจำนวนแต้มที่ใช้"):
    amount = discord.ui.TextInput(
        label="จำนวนแต้ม", placeholder="เช่น 3", min_length=1, max_length=9
    )

    def __init__(self, view: "UpgradeView", stat: str):
        super().__init__(timeout=180)
        self.panel = view
        self.stat = stat

    async def on_submit(self, interaction: discord.Interaction):
        if interaction.user.id != self.panel.owner_id:
            return await interaction.response.send_message("ปุ่มนี้ไม่ใช่ของคุณครับ", ephemeral=True)
        raw = str(self.amount.value).strip()
        if not raw.isascii() or not raw.isdigit() or int(raw) < 1:
            return await interaction.response.send_message("กรุณาใส่จำนวนเต็มตั้งแต่ 1 ขึ้นไปครับ", ephemeral=True)
        await self.panel.spend(interaction, self.stat, int(raw))


class StatAmountSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(
                label=STAT_INFO[stat][0], value=stat, emoji=STAT_INFO[stat][1],
                description=f"เพิ่ม {STAT_INFO[stat][2]} ต่อ 1 แต้ม",
            )
            for stat in STAT_ORDER
        ]
        super().__init__(placeholder="เลือกสเตตัสเพื่อใช้หลายแต้ม…", options=options, row=2)

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(StatAmountModal(self.view, self.values[0]))


class UpgradeView(OwnedView):
    def __init__(self, owner_id: int):
        super().__init__(owner_id, timeout=180)
        self.uid = str(owner_id)
        self.notice = ""
        for i, stat in enumerate(STAT_ORDER):
            self.add_item(StatButton(stat, row=0 if i < 4 else 1))
        self.add_item(StatAmountSelect())

    def sync(self, player: dict):
        disabled = _int(player.get("stat_points")) <= 0
        for child in self.children:
            child.disabled = disabled

    def render(self, player: dict) -> discord.Embed:
        self.sync(player)
        embed = build_upgrade_embed(player, self.notice)
        self.notice = ""
        return embed

    async def spend(self, interaction: discord.Interaction, stat: str, points: int = 1):
        players = data.load_players()
        player = players.get(self.uid)
        if not player:
            await self._gone(interaction)
            return

        if stat not in STAT_INFO or points < 1:
            return await interaction.response.send_message("ข้อมูลการอัปสเตตัสไม่ถูกต้องครับ", ephemeral=True)
        if _int(player.get("stat_points")) < points:
            self.notice = "❌ แต้มอัปสเตตัสไม่พอครับ"
        else:
            _apply_stat(player, stat, points)
            try:
                data.save_players(players)
            except Exception:
                log.exception("Could not save stat upgrade for %s", self.uid)
                return await interaction.response.send_message("บันทึกสเตตัสไม่สำเร็จ กรุณาลองใหม่ครับ", ephemeral=True)
            label, _, gain = STAT_INFO[stat]
            self.notice = f"✅ อัป **{label}** +{gain * points:,} แล้ว · ใช้ {points:,} แต้ม"
        await interaction.response.edit_message(embed=self.render(player), view=self)


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------
class CharacterCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self):
        # โหลดไอเทมกำหนดเองครั้งเดียวตอนเริ่ม เพื่อให้ autocomplete เห็นไอเทมครบ
        try:
            data.sync_items_with_custom()
        except Exception:
            log.exception("sync_items_with_custom ล้มเหลวตอนโหลด cog")

    @app_commands.command(name="admin_player_adjust", description="ผู้ดูแลเพิ่ม ลด หรือตั้งค่าสถานะตัวละครผู้เล่น")
    @app_commands.guild_only()
    @app_commands.describe(
        member="ผู้เล่นเจ้าของตัวละครที่ต้องการปรับ (ปรับตัวเองไม่ได้)",
        field="เลือกค่าสถานะหรือทรัพยากรที่ต้องการปรับ",
        operation="เลือกเพิ่ม ลด หรือกำหนดค่าใหม่",
        amount="จำนวนที่ต้องการเพิ่ม/ลด หรือค่าใหม่",
    )
    @app_commands.choices(
        field=[
            app_commands.Choice(name="⚔️ ATK · พลังโจมตี", value="atk"),
            app_commands.Choice(name="🛡️ DEF · พลังป้องกัน", value="def"),
            app_commands.Choice(name="❤️ HP · พลังชีวิตปัจจุบัน", value="hp"),
            app_commands.Choice(name="❤️ Max HP · พลังชีวิตสูงสุด", value="max_hp"),
            app_commands.Choice(name="💧 MP · มานาปัจจุบัน", value="mp"),
            app_commands.Choice(name="💧 Max MP · มานาสูงสุด", value="max_mp"),
            app_commands.Choice(name="💨 SPD · ความเร็ว", value="spd"),
            app_commands.Choice(name="🌀 REF · หลบหลีก", value="ref"),
            app_commands.Choice(name="🍀 LUK · โชค", value="luk"),
            app_commands.Choice(name="💰 Gold", value="gold"),
            app_commands.Choice(name="✨ XP ในเลเวลปัจจุบัน", value="xp"),
            app_commands.Choice(name="🏆 XP สะสมทั้งหมด", value="total_xp"),
            app_commands.Choice(name="📈 เลเวล", value="level"),
            app_commands.Choice(name="🎯 แต้มอัปสเตตัส", value="stat_points"),
            app_commands.Choice(name="🔮 เลเวลสกิล", value="skill_level"),
        ],
        operation=[
            app_commands.Choice(name="เพิ่ม", value="add"),
            app_commands.Choice(name="ลด", value="subtract"),
            app_commands.Choice(name="ตั้งเป็นค่านี้", value="set"),
        ],
    )
    async def admin_player_adjust(
        self,
        interaction: discord.Interaction,
        member: discord.Member,
        field: str,
        operation: str,
        amount: app_commands.Range[int, 0, 2_000_000_000],
    ):
        if not _is_admin(interaction.user.id):
            return await _reply(interaction, "🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ")
        if member.id == interaction.user.id:
            return await _reply(interaction, "เลือกผู้เล่นคนอื่นครับ คำสั่งนี้ใช้ปรับตัวละครของตัวเองไม่ได้")
        if member.bot:
            return await _reply(interaction, "เลือกผู้เล่นที่มีตัวละคร ไม่ใช่บอทครับ")

        players = data.load_players()
        uid = str(member.id)
        player = players.get(uid)
        if not isinstance(player, dict):
            return await _reply(interaction, f"**{member.display_name}** ยังไม่มีตัวละครในระบบครับ")

        defaults = {
            "atk": 5, "def": 5, "hp": 0, "max_hp": 100,
            "mp": 0, "max_mp": 50, "spd": 5, "ref": 5, "luk": 5,
            "gold": 0, "xp": 0, "total_xp": 0, "level": 1,
            "stat_points": 0, "skill_level": 1,
        }
        labels = {
            "atk": "ATK", "def": "DEF", "hp": "HP ปัจจุบัน", "max_hp": "Max HP",
            "mp": "MP ปัจจุบัน", "max_mp": "Max MP", "spd": "SPD", "ref": "REF",
            "luk": "LUK", "gold": "Gold", "xp": "XP", "total_xp": "XP สะสม",
            "level": "เลเวล", "stat_points": "แต้มอัปสเตตัส", "skill_level": "เลเวลสกิล",
        }
        old_value = _int(player.get(field), defaults[field])
        if operation == "add":
            new_value = old_value + int(amount)
        elif operation == "subtract":
            new_value = old_value - int(amount)
        else:
            new_value = int(amount)

        minimum = 1 if field in {"max_hp", "max_mp", "level", "skill_level"} else 0
        new_value = max(minimum, new_value)
        if field == "hp":
            new_value = min(new_value, max(1, _int(player.get("max_hp"), 100)))
        elif field == "mp":
            new_value = min(new_value, max(1, _int(player.get("max_mp"), 50)))

        player[field] = new_value
        levels_gained = _normalize_player_xp(player) if field == "xp" else 0
        if field == "xp":
            new_value = player["xp"]
        # If a maximum resource is reduced below the current amount, clamp the current resource.
        if field == "max_hp":
            player["hp"] = min(max(0, _int(player.get("hp"))), new_value)
        elif field == "max_mp":
            player["mp"] = min(max(0, _int(player.get("mp"))), new_value)

        try:
            data.save_players(players)
        except Exception:
            log.exception("Could not adjust %s for player %s", field, uid)
            return await _reply(interaction, "❌ บันทึกการปรับตัวละครไม่สำเร็จ กรุณาลองใหม่ครับ")

        operation_text = {"add": "เพิ่ม", "subtract": "ลด", "set": "ตั้งค่า"}[operation]
        embed = discord.Embed(
            title="🛠️ ปรับตัวละครผู้เล่นสำเร็จ",
            description=f"👤 **{member.display_name}** · {labels[field]}\n`{old_value:,}` → `{new_value:,}`",
            color=discord.Color.orange(),
        )
        embed.add_field(name="คำสั่งที่ทำ", value=f"{operation_text} `{amount:,}`", inline=True)
        if levels_gained:
            embed.add_field(
                name="เลเวลอัป",
                value=f"ขึ้น {levels_gained} เลเวล · ตอนนี้ Lv.{player['level']} · ได้ {levels_gained * 5} แต้มสเตตัส",
                inline=False,
            )
        if field in {"hp", "max_hp"}:
            embed.add_field(name="HP ปัจจุบัน", value=f"{_int(player.get('hp')):,}/{_int(player.get('max_hp'), 100):,}", inline=True)
        elif field in {"mp", "max_mp"}:
            embed.add_field(name="MP ปัจจุบัน", value=f"{_int(player.get('mp')):,}/{_int(player.get('max_mp'), 50):,}", inline=True)
        embed.set_footer(text="ปรับเฉพาะค่าสถานะพื้นฐาน โบนัสจากอาวุธและเกราะยังคำนวณตามปกติ")
        await _reply(interaction, embed=embed)

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ):
        original = getattr(error, "original", error)
        if isinstance(error, app_commands.CommandOnCooldown):
            msg = f"⏳ ใจเย็นๆ ครับ ลองใหม่ในอีก {error.retry_after:.0f} วินาที"
        else:
            log.error(
                "คำสั่ง /%s ผิดพลาด:\n%s",
                interaction.command.name if interaction.command else "?",
                "".join(traceback.format_exception(type(original), original, original.__traceback__)),
            )
            msg = "❌ เกิดข้อผิดพลาดภายในระบบ ลองใหม่อีกครั้งครับ ถ้ายังไม่หาย แจ้งผู้ดูแลได้เลย"
        try:
            await _reply(interaction, msg)
        except discord.HTTPException:
            pass

    # ---- สร้างตัวละคร ----
    async def _handle_register(
        self,
        interaction: discord.Interaction,
        name: str,
        class_key: str,
        outfit: Optional[str],
        personality: Optional[str],
        avatar_file: Optional[discord.Attachment],
        avatar_url: Optional[str],
    ):
        c_key = class_key.lower()
        if c_key not in data.CLASSES:
            await _reply(interaction, "ไม่พบสายอาชีพที่เลือกครับ")
            return

        uid = str(interaction.user.id)
        already = (
            "คุณมีตัวละครอยู่แล้วครับ ใช้ `/profile` เพื่อดูข้อมูลตัวละคร "
            "หรือ `/edit_profile` เพื่อแก้ไขได้เลย"
        )
        if uid in data.load_players():
            await _reply(interaction, already)
            return

        # ดาวน์โหลดรูป (ต้องทำก่อนโหลด/บันทึกข้อมูล เพื่อไม่ให้เขียนทับข้อมูลที่เปลี่ยนระหว่างรอ)
        if avatar_file is not None:
            await interaction.response.defer(ephemeral=True)
        avatar_fields, err = await _resolve_avatar(uid, avatar_file, avatar_url)
        if err:
            await _reply(interaction, err)
            return

        players = data.load_players()
        if uid in players:  # มีคนสร้างซ้ำระหว่างรอดาวน์โหลด
            _delete_local_avatar(avatar_fields.get("avatar_file"))
            await _reply(interaction, already)
            return

        c_info = data.CLASSES[c_key]
        new_player = {
            "name": name.strip() or interaction.user.display_name,
            "class_key": c_key,
            "outfit": (outfit or "").strip() or "ชุดนักผจญภัยทั่วไป",
            "personality": (personality or "").strip() or "สุขุม รอบคอบ",
            "avatar_url": "",
            "avatar_file": None,
            "level": 1,
            "xp": 0,
            "total_xp": 0,
            "gold": 250,
            "hp": c_info["hp"],
            "max_hp": c_info["hp"],
            "mp": c_info["mp"],
            "max_mp": c_info["mp"],
            "atk": c_info["atk"],
            "def": c_info["def"],
            "spd": c_info["spd"],
            "ref": c_info["ref"],
            "luk": c_info["luk"],
            "stat_points": 0,
            "skill_level": 1,
            "weapon": None,
            "armor": None,
            "weapon_plus": 0,
            "armor_plus": 0,
            "inventory": {"HP Potion": 3, "MP Potion": 2},
        }
        new_player.update(avatar_fields)
        players[uid] = new_player
        data.save_players(players)

        embed, file = build_new_player_embed(new_player, c_key)
        await _reply(interaction, embed=embed, file=file)

    @app_commands.command(name="start", description="ลงทะเบียนสร้างตัวละครโรลเพลย์และเลือกสายอาชีพ")
    @app_commands.describe(
        name="ชื่อตัวละครของคุณ",
        class_key="เลือกสายอาชีพ",
        outfit="ลักษณะการแต่งตัวของตัวละคร",
        personality="นิสัยหรือบุคลิกของตัวละคร",
        avatar_file="แนบไฟล์รูปตัวโรลจากเครื่อง",
        avatar_url="ลิงก์รูปตัวโรล (https://...)",
    )
    @app_commands.choices(class_key=CLASS_CHOICES)
    async def start(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 32],
        class_key: str,
        outfit: Optional[app_commands.Range[str, 1, 300]] = None,
        personality: Optional[app_commands.Range[str, 1, 300]] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        await self._handle_register(
            interaction, name, class_key, outfit, personality, avatar_file, avatar_url
        )

    @app_commands.command(name="create_char", description="สร้างตัวละครใหม่และเลือกสายอาชีพ")
    @app_commands.describe(
        name="ชื่อตัวละครของคุณ",
        class_key="เลือกสายอาชีพ",
        outfit="ลักษณะการแต่งตัวของตัวละคร",
        personality="นิสัยหรือบุคลิกของตัวละคร",
        avatar_file="แนบไฟล์รูปตัวโรลจากเครื่อง",
        avatar_url="ลิงก์รูปตัวโรล (https://...)",
    )
    @app_commands.choices(class_key=CLASS_CHOICES)
    async def create_char(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 32],
        class_key: str,
        outfit: Optional[app_commands.Range[str, 1, 300]] = None,
        personality: Optional[app_commands.Range[str, 1, 300]] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        await self._handle_register(
            interaction, name, class_key, outfit, personality, avatar_file, avatar_url
        )

    # ---- แก้ไขโปรไฟล์ ----
    @app_commands.command(name="edit_profile", description="แก้ไขชื่อ ลักษณะการแต่งตัว นิสัย หรือรูปตัวโรล")
    @app_commands.describe(
        name="ชื่อตัวละครใหม่ (เว้นว่างถ้าไม่เปลี่ยน)",
        outfit="ลักษณะการแต่งตัวใหม่",
        personality="นิสัยใหม่",
        avatar_file="แนบไฟล์รูปตัวโรลใหม่",
        avatar_url="ลิงก์รูปตัวโรลใหม่ (https://...)",
    )
    async def edit_profile(
        self,
        interaction: discord.Interaction,
        name: Optional[app_commands.Range[str, 1, 32]] = None,
        outfit: Optional[app_commands.Range[str, 1, 300]] = None,
        personality: Optional[app_commands.Range[str, 1, 300]] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        uid = str(interaction.user.id)
        if uid not in data.load_players():
            await _reply(interaction, "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)")
            return

        if avatar_file is not None:
            await interaction.response.defer(ephemeral=True)
        avatar_fields, err = await _resolve_avatar(uid, avatar_file, avatar_url)
        if err:
            await _reply(interaction, err)
            return

        players = data.load_players()  # โหลดใหม่หลังดาวน์โหลดเสร็จ
        player = players.get(uid)
        if not player:
            _delete_local_avatar(avatar_fields.get("avatar_file"))
            await _reply(interaction, "ไม่พบข้อมูลตัวละครแล้วครับ")
            return

        changes = []
        if name and name.strip():
            player["name"] = name.strip()
            changes.append("ชื่อ")
        if outfit and outfit.strip():
            player["outfit"] = outfit.strip()
            changes.append("การแต่งตัว")
        if personality and personality.strip():
            player["personality"] = personality.strip()
            changes.append("นิสัย")

        old_avatar_file = player.get("avatar_file")
        if avatar_fields:
            player.update(avatar_fields)
            changes.append("รูปตัวโรล")

        if not changes:
            await _reply(interaction, "ไม่มีอะไรให้เปลี่ยนครับ ใส่ข้อมูลที่ต้องการแก้อย่างน้อย 1 ช่อง")
            return

        data.save_players(players)
        if avatar_fields and old_avatar_file != avatar_fields.get("avatar_file"):
            _delete_local_avatar(old_avatar_file)

        embed = discord.Embed(
            title="✅ อัปเดตข้อมูลตัวโรลแล้ว",
            description=f"แก้ไข: **{', '.join(changes)}**\nใช้ `/profile` เพื่อตรวจสอบได้เลย",
            color=discord.Color.green(),
        )
        embed.set_footer(text="เห็นเฉพาะคุณ")
        await _reply(interaction, embed=embed)

    # ---- โปรไฟล์ ----
    @app_commands.command(name="profile", description="ดูบัตรประจำตัวตัวละคร XP ข้อมูลโรล และคำสั่งสำคัญ (เห็นเฉพาะคุณ)")
    @app_commands.describe(member="เลือกดูโปรไฟล์ผู้เล่นอื่น (เว้นว่างไว้เพื่อดูของตัวเอง)")
    async def profile(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        data.sync_items_with_custom()
        target = member or interaction.user

        view = ProfileView(interaction.user.id, target)
        built = view.render()
        if built is None:
            await _reply(
                interaction,
                f"ไม่พบข้อมูลตัวละครของ {target.display_name} ครับ (ใช้ `/start` เพื่อสร้างตัวละคร)",
            )
            return

        embed, file = built
        await _reply(interaction, embed=embed, file=file, view=view)
        view.origin = interaction

    # ---- สวมใส่ / ถอด ----
    @app_commands.command(name="equip", description="สวมใส่อาวุธหรือชุดเกราะจากกระเป๋า (เห็นเฉพาะคุณ)")
    @app_commands.describe(item_name="เลือกอาวุธหรือเกราะในกระเป๋า")
    async def equip(self, interaction: discord.Interaction, item_name: str):
        data.sync_items_with_custom()
        players = data.load_players()
        player = players.get(str(interaction.user.id))
        if not player:
            await _reply(interaction, "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)")
            return

        key = _find_item(player, item_name)
        if key is None:
            await _reply(
                interaction,
                f"ไม่พบ `{_clip(item_name, 50)}` ในกระเป๋าครับ ลองพิมพ์ให้เมนูช่วยเลือก หรือใช้ `/inventory`",
            )
            return
        if _category(key) not in ("weapon", "armor"):
            await _reply(interaction, f"`{key}` ไม่ใช่อาวุธหรือชุดเกราะที่สวมใส่ได้ครับ")
            return

        lines, img_url = _apply_equip(player, key)
        data.save_players(players)

        embed = discord.Embed(
            title="🎽 เปลี่ยนอุปกรณ์สวมใส่",
            description="\n".join(lines),
            color=discord.Color.green(),
        )
        embed.set_footer(text="เห็นเฉพาะคุณ")
        if img_url:
            embed.set_thumbnail(url=img_url)
        await _reply(interaction, embed=embed)

    @equip.autocomplete("item_name")
    async def equip_autocomplete(self, interaction: discord.Interaction, current: str):
        return _inventory_choices(interaction.user.id, current, ("weapon", "armor"))

    @app_commands.command(name="unequip", description="ถอดอาวุธหรือชุดเกราะเก็บเข้ากระเป๋า (เห็นเฉพาะคุณ)")
    @app_commands.describe(slot="เลือกช่องที่ต้องการถอด")
    @app_commands.choices(
        slot=[
            app_commands.Choice(name="อาวุธ (Weapon)", value="weapon"),
            app_commands.Choice(name="ชุดเกราะ/โล่ (Armor)", value="armor"),
        ]
    )
    async def unequip(self, interaction: discord.Interaction, slot: str):
        if slot not in ("weapon", "armor"):
            await _reply(interaction, "ช่องที่เลือกไม่ถูกต้องครับ")
            return

        players = data.load_players()
        player = players.get(str(interaction.user.id))
        if not player:
            await _reply(interaction, "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)")
            return

        current_item = player.get(slot)
        if not current_item:
            await _reply(interaction, "ช่องนี้ไม่ได้สวมใส่อะไรอยู่ครับ")
            return

        inv = player.setdefault("inventory", {})
        inv[current_item] = _int(inv.get(current_item)) + 1
        player[slot] = None
        data.save_players(players)

        atk, df = data.get_total_stats(player)
        embed = discord.Embed(
            title="📦 ถอดอุปกรณ์แล้ว",
            description=(
                f"เก็บ **{current_item}** เข้ากระเป๋าเรียบร้อย\n"
                f"พลังรบรวม: ATK **{atk}** | DEF **{df}**"
            ),
            color=discord.Color.light_grey(),
        )
        embed.set_footer(text="เห็นเฉพาะคุณ")
        await _reply(interaction, embed=embed)

    # ---- กระเป๋า / ใช้ไอเทม ----
    @app_commands.command(name="inventory", description="เปิดดูกระเป๋า เลือกสวมใส่หรือใช้ไอเทมได้ทันที (เห็นเฉพาะคุณ)")
    async def inventory(self, interaction: discord.Interaction):
        data.sync_items_with_custom()
        player = data.load_players().get(str(interaction.user.id))
        if not player:
            await _reply(interaction, "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)")
            return

        view = InventoryView(interaction.user.id)
        embed = view.render(player)
        await _reply(interaction, embed=embed, view=view)
        view.origin = interaction

    @app_commands.command(name="use_item", description="ใช้ไอเทมฟื้นฟูจากกระเป๋า (เห็นเฉพาะคุณ)")
    @app_commands.describe(item_name="เลือกไอเทม เช่น HP Potion หรือ MP Potion")
    async def use_item(self, interaction: discord.Interaction, item_name: str):
        data.sync_items_with_custom()
        players = data.load_players()
        player = players.get(str(interaction.user.id))
        if not player:
            await _reply(interaction, "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)")
            return

        key = _find_item(player, item_name)
        if key is None:
            await _reply(interaction, f"ไม่มี `{_clip(item_name, 50)}` ในกระเป๋าครับ")
            return
        if _category(key) != "consumable":
            await _reply(
                interaction,
                f"`{key}` ไม่ใช่ไอเทมกดใช้ฟื้นฟูครับ (ถ้าเป็นอาวุธ/เกราะให้ใช้ `/equip`)",
            )
            return

        text = _apply_use(player, key)
        data.save_players(players)

        embed = discord.Embed(title="🧪 ใช้ไอเทมสำเร็จ", description=text, color=discord.Color.green())
        embed.set_footer(text="เห็นเฉพาะคุณ")
        await _reply(interaction, embed=embed)

    @use_item.autocomplete("item_name")
    async def use_item_autocomplete(self, interaction: discord.Interaction, current: str):
        return _inventory_choices(interaction.user.id, current, ("consumable",))

    # ---- อัปสเตตัส ----
    @app_commands.command(name="upgrade_stat", description="ใช้แต้ม Stat Points อัปเกรดค่าสถานะตัวละคร (เห็นเฉพาะคุณ)")
    @app_commands.describe(
        stat="(ไม่บังคับ) เลือกสเตตัสที่จะอัปทันที หรือเว้นไว้เพื่อเปิดแผงปุ่ม",
        points="จำนวนแต้มที่ใช้ (ใช้คู่กับ stat)",
    )
    @app_commands.choices(stat=STAT_CHOICES)
    async def upgrade_stat(
        self,
        interaction: discord.Interaction,
        stat: Optional[str] = None,
        points: app_commands.Range[int, 1, 100] = 1,
    ):
        players = data.load_players()
        player = players.get(str(interaction.user.id))
        if not player:
            await _reply(interaction, "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)")
            return

        view = UpgradeView(interaction.user.id)

        if stat is not None:
            if stat not in STAT_INFO:
                await _reply(interaction, "ค่าสถานะไม่ถูกต้องครับ")
                return
            available = _int(player.get("stat_points"))
            if available < points:
                await _reply(interaction, f"แต้มอัปสเตตัสไม่พอครับ (มี {available} แต้ม)")
                return
            _apply_stat(player, stat, points)
            data.save_players(players)
            label, _, gain = STAT_INFO[stat]
            view.notice = f"✅ อัป **{label}** +{gain * points} (ใช้ {points} แต้ม)"

        embed = view.render(player)
        await _reply(interaction, embed=embed, view=view)
        view.origin = interaction


async def setup(bot: commands.Bot):
    await bot.add_cog(CharacterCog(bot))
