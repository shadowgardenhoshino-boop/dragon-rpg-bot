import asyncio
import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data  # ถ้า data.py อยู่ในโฟลเดอร์อื่น เช่น utils ให้ใช้ `from utils import data`

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ตั้งค่าคลังรูป
# ---------------------------------------------------------------------------
IMAGE_DIR = Path("monster_images")  # โฟลเดอร์เก็บไฟล์รูป (เปลี่ยนได้)
GALLERY_KEY = "monster_images"  # ชื่อ json ที่เก็บรายการรูปในคลัง
MAX_IMAGE_BYTES = 8 * 1024 * 1024
ALLOWED_TYPES = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
NO_IMAGE = "__none__"


# ---------------------------------------------------------------------------
# เช็กสิทธิ์ผู้ดูแล
# ---------------------------------------------------------------------------
ADMINS_KEY = "admins"  # ชื่อ json ใน data (สำรอง ถ้าหาใน data.py ไม่เจอ)

# ชื่อตัวแปร/ฟังก์ชันใน data.py ที่ระบบจะลองหาให้อัตโนมัติ
# ถ้าของคุณใช้ชื่ออื่น ให้เพิ่มชื่อนั้นลงในลิสต์นี้
ADMIN_FUNC_NAMES = ("is_admin", "is_owner")
ADMIN_VAR_NAMES = (
    "ADMIN_IDS", "ADMINS", "ADMIN_UIDS", "ADMIN_LIST", "ADMIN_ID",
    "OWNER_IDS", "OWNER_ID", "admin_ids", "admins", "admin_uids",
)


def _ids_from(value) -> set:
    if isinstance(value, dict):
        return {str(k) for k in value.keys()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return {str(v) for v in value}
    if isinstance(value, (int, str)):
        return {str(value)}
    return set()


def is_admin(user_id: int) -> bool:
    """เช็กว่า user นี้เป็นผู้ดูแลที่ลงไว้ใน data.py หรือไม่

    ลองตามลำดับ: ฟังก์ชันใน data -> ตัวแปรรายชื่อใน data -> json ชื่อ ADMINS_KEY
    """
    for name in ADMIN_FUNC_NAMES:
        fn = getattr(data, name, None)
        if callable(fn):
            try:
                if fn(user_id):
                    return True
            except Exception:
                pass

    for name in ADMIN_VAR_NAMES:
        value = getattr(data, name, None)
        if value is not None and not callable(value):
            if str(user_id) in _ids_from(value):
                return True

    return str(user_id) in _ids_from(data._load_json(ADMINS_KEY, []))


async def require_admin(interaction: discord.Interaction) -> bool:
    if is_admin(interaction.user.id):
        return True
    await interaction.response.send_message(
        "❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลระบบเท่านั้นครับ",
        ephemeral=True,
    )
    return False


# ---------------------------------------------------------------------------
# ตัวช่วยแปลงข้อมูลดรอป / สกิล
# ---------------------------------------------------------------------------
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
    """Parse legacy attack skills and typed attack/buff skills.

    Legacy: Name|Multiplier|Cooldown|Description
    Attack: Name|attack|Multiplier|Cooldown|Description
    Buff: Name|buff|Stat|Amount|Duration|Cooldown|Description
    Legacy buffs without Duration keep their old battle-long duration.
    """
    if not raw_skills or not raw_skills.strip():
        return []

    parsed = []
    for entry in raw_skills.split(","):
        part = entry.strip()
        if not part:
            continue
        pieces = [p.strip() for p in part.split("|")]
        name = pieces[0] or "สกิลไม่ระบุชื่อ"
        skill_type = pieces[1].lower() if len(pieces) > 1 else ""

        if skill_type in ("buff", "บัพ", "บัฟ"):
            if len(pieces) < 5:
                raise ValueError("สกิลบัพต้องมี ชื่อ|buff|ค่าสถานะ|จำนวน|คูลดาวน์|คำอธิบาย")
            stat_aliases = {"defense": "def", "ป้องกัน": "def", "โจมตี": "atk", "ความเร็ว": "spd", "หลบหลีก": "ref"}
            stat = stat_aliases.get(pieces[2].lower(), pieces[2].lower())
            if stat not in ("atk", "def", "spd", "ref"):
                raise ValueError("สกิลบัพเลือกค่าสถานะได้: atk, def, spd หรือ ref")
            amount = int(pieces[3])
            if not 1 <= amount <= 1000:
                raise ValueError("จำนวนบัพต้องอยู่ระหว่าง 1–1000")
            if len(pieces) >= 7:
                duration = max(1, min(20, int(pieces[4])))
                cooldown = max(0, min(100, int(pieces[5]))) if pieces[5] else 2
                desc = pieces[6] if pieces[6] else f"เพิ่ม {stat.upper()} +{amount} เป็นเวลา {duration} เทิร์น"
            else:
                # Old saved buffs lasted for the whole encounter; preserve that behavior.
                duration = 100
                cooldown = max(0, int(pieces[4])) if pieces[4] else 2
                desc = pieces[5] if len(pieces) > 5 and pieces[5] else f"เพิ่ม {stat.upper()} +{amount} จนจบการต่อสู้"
            parsed.append({"name": name, "type": "buff", "stat": stat, "amount": amount,
                           "power": 1.0, "multiplier": 1.0, "duration_turns": duration,
                           "cooldown": cooldown, "description": desc})
            continue

        if skill_type in ("attack", "โจมตี"):
            power = float(pieces[2]) if len(pieces) > 2 and pieces[2] else 1.2
            cooldown = max(0, int(pieces[3])) if len(pieces) > 3 and pieces[3] else 2
            desc = pieces[4] if len(pieces) > 4 and pieces[4] else "โจมตีด้วยพลังพิเศษ"
            skill_data = {"name": name, "type": "attack", "power": power, "multiplier": power,
                          "cooldown": cooldown, "description": desc}
            if len(pieces) > 5 and pieces[5]:
                status_id = pieces[5].casefold()
                definitions = data._load_json("combat_statuses", {})
                if not isinstance(definitions, dict) or status_id not in definitions:
                    raise ValueError(f"ไม่พบสถานะ `{status_id}` ใช้ `/status_list` ตรวจรหัสก่อนครับ")
                chance = float(pieces[6]) if len(pieces) > 6 and pieces[6] else 100.0
                duration = int(pieces[7]) if len(pieces) > 7 and pieces[7] else 0
                if not 0 <= chance <= 100 or not 0 <= duration <= 20:
                    raise ValueError("โอกาสติดสถานะต้องอยู่ 0–100 และระยะเวลาทับสถานะ 0–20 เทิร์น")
                skill_data.update({"status_id": status_id, "status_chance": chance, "status_turns": duration})
            parsed.append(skill_data)
            continue
        else:
            # Keep old saved skill format working: Name|Multiplier|Cooldown|Description
            power = float(pieces[1]) if len(pieces) > 1 and pieces[1] else 1.2
            cooldown = max(0, int(pieces[2])) if len(pieces) > 2 and pieces[2] else 2
            desc = pieces[3] if len(pieces) > 3 and pieces[3] else "โจมตีด้วยพลังพิเศษ"
        if power <= 0:
            raise ValueError("ตัวคูณพลังโจมตีต้องมากกว่า 0")
        parsed.append({"name": name, "type": "attack", "power": power, "multiplier": power,
                       "cooldown": cooldown, "description": desc})
    return parsed

def _to_int(text: str, label: str, minimum: Optional[int] = None) -> int:
    try:
        value = int(text.strip().replace(",", ""))
    except ValueError:
        raise ValueError(f"{label} ต้องเป็นตัวเลขจำนวนเต็ม")
    if minimum is not None and value < minimum:
        raise ValueError(f"{label} ต้องไม่น้อยกว่า {minimum}")
    return value


def _normalize_lines(text: str) -> str:
    """แปลงข้อความหลายบรรทัดให้เป็นรูปแบบคั่นด้วยจุลภาคที่ parser ใช้"""
    return ",".join(line.strip() for line in text.splitlines() if line.strip())


# ---------------------------------------------------------------------------
# คลังรูป
# ---------------------------------------------------------------------------
def _load_gallery() -> dict:
    images = data._load_json(GALLERY_KEY, {})
    return images if isinstance(images, dict) else {}


def _load_monsters() -> dict:
    monsters = data._load_json("monsters", {})
    return monsters if isinstance(monsters, dict) else {}


async def _store_attachment(
    attachment: discord.Attachment, display_name: Optional[str] = None
) -> tuple[str, dict]:
    """ดาวน์โหลดรูปเก็บลงเครื่อง แล้วเพิ่มเข้าคลัง (ลิงก์ของ Discord หมดอายุ จึงเก็บไฟล์เอง)"""
    content_type = (attachment.content_type or "").split(";")[0].lower()
    ext = ALLOWED_TYPES.get(content_type)
    if ext is None:
        raise ValueError("ไฟล์ต้องเป็นรูป PNG, JPG, WEBP หรือ GIF เท่านั้น")
    if attachment.size > MAX_IMAGE_BYTES:
        raise ValueError("ไฟล์รูปต้องมีขนาดไม่เกิน 8 MB")

    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    image_id = uuid.uuid4().hex[:8]
    path = IMAGE_DIR / f"{image_id}{ext}"
    await attachment.save(path)

    name = (display_name or "").strip() or Path(attachment.filename).stem
    info = {"name": name[:100], "file": path.as_posix()}

    gallery = await asyncio.to_thread(_load_gallery)
    gallery[image_id] = info
    await asyncio.to_thread(data._save_json, GALLERY_KEY, gallery)
    return image_id, info


def image_payload(image_ref: Optional[str]) -> tuple[Optional[discord.File], Optional[str]]:
    """คืนค่า (ไฟล์ที่ต้องแนบ, url สำหรับ thumbnail)

    ใช้ได้ทั้งกับ path ในคลังและลิงก์ http(s) เดิม
    cog อื่นที่แสดงรูปมอนสเตอร์ให้เรียกฟังก์ชันนี้ด้วย monster["image"]
    """
    if not image_ref:
        return None, None
    if image_ref.startswith(("http://", "https://")):
        return None, image_ref
    path = Path(image_ref)
    if path.is_file():
        return discord.File(path, filename=path.name), f"attachment://{path.name}"
    return None, None


# ---------------------------------------------------------------------------
# แบบร่างมอนสเตอร์ และ embed พรีวิว
# ---------------------------------------------------------------------------
@dataclass
class Draft:
    key: str = ""
    name: str = ""
    level: int = 1
    hp: int = 100
    atk: int = 10
    defense: int = 5
    spd: int = 5
    ref: int = 5
    xp: int = 10
    gold: int = 0
    attack_text: str = "พุ่งเข้าโจมตี"
    attack_status_id: str = ""
    attack_status_chance: int = 100
    attack_status_turns: int = 0
    drops_raw: str = ""
    skills_raw: str = ""
    image_id: Optional[str] = None


def _fmt_drops(drops: list[dict]) -> str:
    if not drops:
        return "ไม่มี"
    return "\n".join(
        f"• {d['item']} (`{d['min_qty']}-{d['max_qty']}`) — `{int(d['chance'] * 100)}%`"
        for d in drops
    )[:1024]


def _fmt_skills(skills: list[dict]) -> str:
    if not skills:
        return "ยังไม่มีสกิล · กด **➕ เพิ่มสกิล** เพื่อเพิ่มทีละรายการ"
    lines = []
    for index, skill in enumerate(skills, 1):
        if skill.get("type") == "buff":
            effect = (
                f"🛡️ เพิ่ม {str(skill.get('stat', '?')).upper()} +{skill.get('amount', 0)} "
                f"· {skill.get('duration_turns', 100)} เทิร์น"
            )
        else:
            effect = f"⚔️ พลัง ×{skill.get('multiplier', skill.get('power', 1.2))}"
            if skill.get("status_id"):
                definitions = data._load_json("combat_statuses", {})
                status_def = definitions.get(skill["status_id"], {}) if isinstance(definitions, dict) else {}
                status_name = status_def.get("name", skill["status_id"]) if isinstance(status_def, dict) else skill["status_id"]
                status_turns = skill.get("status_turns") or (status_def.get("duration_turns", 1) if isinstance(status_def, dict) else 1)
                effect += f" · 🧿 ติด **{status_name}** {float(skill.get('status_chance', 100)):g}% · {status_turns} เทิร์น"
        lines.append(f"**{index}. {skill['name']}** · {effect} · คูลดาวน์ {skill.get('cooldown', 0)} เทิร์น\n_{skill.get('description', '')}_")
    summary = "\n".join(lines)
    return summary[:980] + "\n… รายการยาวเกินกว่าจะแสดงครบ" if len(summary) > 980 else summary

def build_preview(
    draft: Draft,
    gallery: dict,
    overwriting: bool = False,
    saved: bool = False,
    editing: bool = False,
) -> tuple[discord.Embed, Optional[discord.File]]:
    drops = _parse_drops(draft.drops_raw)
    skills = _parse_skills(draft.skills_raw)
    ready = bool(draft.key and draft.name)
    shown_name = draft.name or "ยังไม่ตั้งชื่อ"

    if saved:
        embed = discord.Embed(
            title=f"✅ {'แก้ไข' if editing else 'สร้าง'}มอนสเตอร์: {shown_name} ({draft.key})",
            color=discord.Color.dark_purple(),
        )
    else:
        key_line = f"รหัส: `{draft.key}`" if draft.key else "รหัส: *ยังไม่ได้ตั้ง*"
        embed = discord.Embed(
            title=f"🛠️ {'แก้ไข' if editing else 'สร้าง'}มอนสเตอร์: {shown_name}",
            description=(
                f"{key_line}\n"
                "ใช้ปุ่มกรอกข้อมูลทีละส่วน · ตั้งท่าโจมตีด้วย **💬 ข้อความท่าโจมตี** · เพิ่มสกิลได้หลายรายการ\n"
                "มอนสเตอร์จะสุ่มใช้สกิลเองระหว่างต่อสู้ หากไม่ได้เปิดการควบคุมโดยผู้ดูแล\n"
                "ตรวจพรีวิวแล้วกด **✅ บันทึก** เมื่อพร้อม"
            ),
            color=discord.Color.blurple() if ready else discord.Color.light_grey(),
        )

    embed.add_field(
        name="📋 ทั่วไป",
        value=f"**Lv.** {draft.level}\n✨ {draft.xp} XP\n🪙 {draft.gold}",
        inline=True,
    )
    embed.add_field(
        name="⚔️ สเตตัส",
        value=(
            f"❤️ HP `{draft.hp}`\n"
            f"ATK `{draft.atk}` · DEF `{draft.defense}`\n"
            f"SPD `{draft.spd}` · REF `{draft.ref}`"
        ),
        inline=True,
    )
    embed.add_field(name="💬 ข้อความโจมตีปกติ", value=draft.attack_text or "พุ่งเข้าโจมตี", inline=False)
    if draft.attack_status_id:
        definitions = data._load_json("combat_statuses", {})
        status_def = definitions.get(draft.attack_status_id, {}) if isinstance(definitions, dict) else {}
        status_name = status_def.get("name", draft.attack_status_id) if isinstance(status_def, dict) else draft.attack_status_id
        turns = draft.attack_status_turns or (status_def.get("duration_turns", 1) if isinstance(status_def, dict) else 1)
        embed.add_field(name="🧿 สถานะจากการโจมตีปกติ", value=f"**{status_name}** · {draft.attack_status_chance}% · {turns} เทิร์น", inline=False)

    info = gallery.get(draft.image_id) if draft.image_id else None
    if info:
        image_text = f"🖼️ {info.get('name') or draft.image_id}"
    elif not gallery:
        image_text = "คลังยังว่าง\nใช้ `/monster_image_add` เพิ่มรูป"
    else:
        image_text = "ยังไม่ได้เลือก"
    embed.add_field(name="🖼️ รูปภาพ", value=image_text, inline=True)

    embed.add_field(name="🎁 ของที่ดรอป", value=_fmt_drops(drops), inline=False)
    embed.add_field(name=f"✨ สกิลมอนสเตอร์ · {len(skills)} รายการ", value=_fmt_skills(skills), inline=False)

    if not saved:
        embed.set_footer(
            text=(
                "⚠️ รหัสนี้มีอยู่แล้ว การบันทึกจะเขียนทับข้อมูลเดิม"
                if overwriting
                else "ยังไม่ได้บันทึก"
            )
        )

    file, url = image_payload(info.get("file") if info else None)
    if url:
        embed.set_thumbnail(url=url)
    return embed, file


# ---------------------------------------------------------------------------
# Modal (หน้าต่างกรอกข้อมูล)
# ---------------------------------------------------------------------------
class BasicModal(discord.ui.Modal, title="📝 ข้อมูลพื้นฐาน"):
    def __init__(self, panel: "MonsterPanel"):
        super().__init__()
        self.panel = panel
        d = panel.draft
        self.key = discord.ui.TextInput(
            label="รหัสอ้างอิง (เช่น goblin_king)",
            default=d.key or None,
            max_length=40,
        )
        self.name = discord.ui.TextInput(
            label="ชื่อมอนสเตอร์ (เช่น ราชาก๊อบลิน)",
            default=d.name or None,
            max_length=60,
        )
        self.level = discord.ui.TextInput(label="ระดับ (Lv.)", default=str(d.level), max_length=5)
        self.xp = discord.ui.TextInput(label="XP ที่ได้เมื่อชนะ", default=str(d.xp), max_length=9)
        self.gold = discord.ui.TextInput(label="เงินที่ได้เมื่อชนะ", default=str(d.gold), max_length=9)
        for item in (self.key, self.name, self.level, self.xp, self.gold):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            key = self.key.value.strip()
            if not re.fullmatch(r"[\w\-]+", key):
                raise ValueError("รหัสอ้างอิงใช้ได้เฉพาะตัวอักษร ตัวเลข _ และ - (ห้ามเว้นวรรค)")
            name = self.name.value.strip()
            if not name:
                raise ValueError("กรุณาระบุชื่อมอนสเตอร์")
            level = _to_int(self.level.value, "ระดับ", 1)
            xp = _to_int(self.xp.value, "XP", 0)
            gold = _to_int(self.gold.value, "เงิน", 0)
        except ValueError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        d = self.panel.draft
        if self.panel.editing and key != d.key:
            await interaction.response.send_message(
                "❌ แก้รหัสมอนสเตอร์ไม่ได้ เพื่อป้องกันการหลุดจาก Zone และข้อมูลที่อ้างอิงอยู่ครับ",
                ephemeral=True,
            )
            return
        d.key, d.name, d.level, d.xp, d.gold = key, name, level, xp, gold
        await self.panel.refresh_from_modal(interaction, "อัปเดตข้อมูลพื้นฐานแล้ว")


class StatsModal(discord.ui.Modal, title="⚔️ สเตตัส"):
    def __init__(self, panel: "MonsterPanel"):
        super().__init__()
        self.panel = panel
        d = panel.draft
        self.hp = discord.ui.TextInput(label="พลังชีวิต (HP)", default=str(d.hp), max_length=9)
        self.atk = discord.ui.TextInput(label="พลังโจมตี (ATK)", default=str(d.atk), max_length=9)
        self.defense = discord.ui.TextInput(label="พลังป้องกัน (DEF)", default=str(d.defense), max_length=9)
        self.spd = discord.ui.TextInput(label="ความเร็ว (SPD)", default=str(d.spd), max_length=9)
        self.ref = discord.ui.TextInput(label="การหลบหลีก (REF)", default=str(d.ref), max_length=9)
        for item in (self.hp, self.atk, self.defense, self.spd, self.ref):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            hp = _to_int(self.hp.value, "HP", 1)
            atk = _to_int(self.atk.value, "ATK")
            defense = _to_int(self.defense.value, "DEF")
            spd = _to_int(self.spd.value, "SPD")
            ref = _to_int(self.ref.value, "REF")
        except ValueError as e:
            await interaction.response.send_message(f"❌ {e}", ephemeral=True)
            return

        d = self.panel.draft
        d.hp, d.atk, d.defense, d.spd, d.ref = hp, atk, defense, spd, ref
        await self.panel.refresh_from_modal(interaction, "อัปเดตค่าสเตตัสแล้ว")


class MonsterAttackTextModal(discord.ui.Modal, title="💬 ข้อความโจมตีปกติ"):
    def __init__(self, panel: "MonsterPanel"):
        super().__init__()
        self.panel = panel
        self.action_text = discord.ui.TextInput(
            label="มอนสเตอร์ทำอะไรตอนโจมตี?",
            placeholder="เช่น เอาหัวโขกคุณอย่างแรง!",
            default=panel.draft.attack_text or "พุ่งเข้าโจมตี",
            max_length=180,
        )
        self.status_id = discord.ui.TextInput(
            label="รหัสสถานะ (เว้นว่างถ้าไม่ติดสถานะ)",
            placeholder="เช่น frozen · ดูรหัสด้วย /status_list",
            default=panel.draft.attack_status_id or None,
            required=False,
            max_length=32,
        )
        self.status_chance = discord.ui.TextInput(
            label="โอกาสติดสถานะ (0–100%)",
            default=str(panel.draft.attack_status_chance),
            max_length=3,
        )
        self.status_turns = discord.ui.TextInput(
            label="ระยะเวลา (เทิร์น, 0 ใช้ค่าของสถานะ)",
            default=str(panel.draft.attack_status_turns),
            max_length=2,
        )
        for item in (self.action_text, self.status_id, self.status_chance, self.status_turns):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        text = self.action_text.value.strip()
        if not text:
            await interaction.response.send_message("กรุณาใส่ข้อความท่าทางโจมตีครับ", ephemeral=True)
            return
        status_id = self.status_id.value.strip().casefold()
        try:
            chance = _to_int(self.status_chance.value, "โอกาสติดสถานะ", 0)
            duration = _to_int(self.status_turns.value, "ระยะเวลาสถานะ", 0)
            if chance > 100 or duration > 20:
                raise ValueError("โอกาสติดสถานะต้องอยู่ 0–100% และระยะเวลาต้องอยู่ 0–20 เทิร์น")
            if status_id:
                definitions = data._load_json("combat_statuses", {})
                if not isinstance(definitions, dict) or status_id not in definitions:
                    raise ValueError(f"ไม่พบรหัสสถานะ `{status_id}` ใช้ `/status_list` ตรวจสอบก่อนครับ")
        except ValueError as error:
            await interaction.response.send_message(f"❌ {error}", ephemeral=True)
            return
        self.panel.draft.attack_text = text
        self.panel.draft.attack_status_id = status_id
        self.panel.draft.attack_status_chance = chance
        self.panel.draft.attack_status_turns = duration
        await self.panel.refresh_from_modal(interaction, "บันทึกท่าโจมตีและสถานะแล้ว")


class DropsModal(discord.ui.Modal, title="🎁 ตั้งค่าของดรอป"):
    def __init__(self, panel: "MonsterPanel"):
        super().__init__()
        self.panel = panel
        d = panel.draft
        self.drops = discord.ui.TextInput(
            label="ของดรอป (ชื่อ:จำนวน:โอกาส%)",
            style=discord.TextStyle.paragraph,
            placeholder="1 รายการต่อบรรทัด เช่น\nเขี้ยวก๊อบลิน:1-3:80%\nดาบสนิม:1:15%",
            default=d.drops_raw.replace(",", "\n") or None,
            required=False,
            max_length=1000,
        )
        self.add_item(self.drops)

    async def on_submit(self, interaction: discord.Interaction):
        drops_raw = _normalize_lines(self.drops.value or "")
        try:
            _parse_drops(drops_raw)
        except ValueError as error:
            await interaction.response.send_message(
                f"❌ {error}",
                ephemeral=True,
            )
            return

        self.panel.draft.drops_raw = drops_raw
        await self.panel.refresh_from_modal(interaction, "อัปเดตรายการของดรอปแล้ว")


class MonsterSkillModal(discord.ui.Modal, title="✨ เพิ่มสกิลมอนสเตอร์"):
    def __init__(self, panel: "MonsterPanel"):
        super().__init__()
        self.panel = panel
        self.skill_name = discord.ui.TextInput(
            label="ชื่อสกิล",
            placeholder="เช่น ฟาดหาง, เกราะหิน",
            max_length=60,
        )
        self.skill_type = discord.ui.TextInput(
            label="ประเภท: โจมตี หรือ บัพ",
            placeholder="พิมพ์ โจมตี หรือ บัพ",
            default="โจมตี",
            max_length=10,
        )
        self.effect = discord.ui.TextInput(
            label="พลังโจมตี หรือค่าสถานะ:จำนวน:เทิร์น",
            placeholder="โจมตี: 1.5|frozen|70|2 (รหัสจาก /status_list) · บัพ: atk:5:3",
            max_length=90,
        )
        self.cooldown = discord.ui.TextInput(
            label="คูลดาวน์เป็นจำนวนเทิร์น (0-100)",
            default="2",
            max_length=3,
            required=False,
        )
        self.description = discord.ui.TextInput(
            label="ข้อความที่ผู้เล่นเห็นเมื่อใช้สกิล",
            placeholder="เช่น สะบัดหางฟาดคุณจนกระเด็น!",
            max_length=150,
            required=False,
        )
        for field in (self.skill_name, self.skill_type, self.effect, self.cooldown, self.description):
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.skill_name.value.strip().replace(",", "、").replace("|", "｜")
        kind = self.skill_type.value.strip().casefold()
        effect = self.effect.value.strip().casefold()
        cooldown = (self.cooldown.value or "0").strip()
        description = (self.description.value or "").strip().replace(",", "、").replace("|", "｜")
        try:
            if not name:
                raise ValueError("กรุณาใส่ชื่อสกิล")
            if kind in {"โจมตี", "attack", "โจมตีปกติ"}:
                attack_parts = [part.strip() for part in effect.split("|")]
                power = float(attack_parts[0])
                if not 0 < power <= 10:
                    raise ValueError("พลังโจมตีต้องมากกว่า 0 และไม่เกิน 10 เช่น 1.5")
                cd = _to_int(cooldown or "0", "คูลดาวน์", 0)
                status_suffix = ""
                if len(attack_parts) > 1 and attack_parts[1]:
                    status_id = attack_parts[1].casefold()
                    definitions = data._load_json("combat_statuses", {})
                    if not isinstance(definitions, dict) or status_id not in definitions:
                        raise ValueError(f"ไม่พบสถานะ `{status_id}` ใช้ `/status_list` ตรวจรหัสก่อนครับ")
                    chance = float(attack_parts[2]) if len(attack_parts) > 2 and attack_parts[2] else 100.0
                    duration = _to_int(attack_parts[3], "ระยะเวลาสถานะ", 0) if len(attack_parts) > 3 and attack_parts[3] else 0
                    if not 0 <= chance <= 100 or duration > 20:
                        raise ValueError("โอกาสติดสถานะต้องอยู่ 0–100 และระยะเวลาทับสถานะต้องไม่เกิน 20 เทิร์น")
                    status_suffix = f"|{status_id}|{chance:g}|{duration}"
                serialized = f"{name}|attack|{power:g}|{cd}|{description or 'โจมตีด้วยพลังพิเศษ'}{status_suffix}"
            elif kind in {"บัพ", "buff", "บัฟ"}:
                if ":" not in effect:
                    raise ValueError("สกิลบัพใส่รูปแบบ `atk:5:3` (ค่าสถานะ:จำนวนบัพ:ระยะเวลาเทิร์น) ครับ")
                effect_parts = [part.strip() for part in effect.split(":")]
                if len(effect_parts) not in (2, 3):
                    raise ValueError("รูปแบบสกิลบัพคือ `atk:5:3` (ค่าสถานะ:จำนวนบัพ:เทิร์น)")
                stat, amount_text = effect_parts[:2]
                aliases = {"โจมตี": "atk", "ป้องกัน": "def", "ความเร็ว": "spd", "หลบหลีก": "ref", "defense": "def"}
                stat = aliases.get(stat, stat)
                if stat not in {"atk", "def", "spd", "ref"}:
                    raise ValueError("ค่าสถานะบัพเลือกได้: atk, def, spd หรือ ref")
                amount = _to_int(amount_text, "จำนวนบัพ", 1)
                if amount > 1000:
                    raise ValueError("จำนวนบัพต้องไม่เกิน 1000")
                duration = _to_int(effect_parts[2], "ระยะเวลาบัพ", 1) if len(effect_parts) == 3 else 3
                if duration > 20:
                    raise ValueError("ระยะเวลาบัพต้องไม่เกิน 20 เทิร์น")
                cd = _to_int(cooldown or "0", "คูลดาวน์", 0)
                if cd > 100:
                    raise ValueError("คูลดาวน์ต้องไม่เกิน 100 เทิร์น")
                buff_description = description or f"เพิ่ม {stat.upper()} +{amount} เป็นเวลา {duration} เทิร์น"
                serialized = f"{name}|buff|{stat}|{amount}|{duration}|{cd}|{buff_description}"
            else:
                raise ValueError("ประเภทสกิลพิมพ์ `โจมตี` หรือ `บัพ` ครับ")
            current = _parse_skills(self.panel.draft.skills_raw)
            if len(current) >= 25:
                raise ValueError("มอนสเตอร์หนึ่งตัวมีสกิลได้สูงสุด 25 รายการครับ")
            updated = f"{self.panel.draft.skills_raw},{serialized}" if self.panel.draft.skills_raw else serialized
            _parse_skills(updated)
        except ValueError as error:
            await interaction.response.send_message(f"❌ {error}", ephemeral=True)
            return

        self.panel.draft.skills_raw = updated
        await self.panel.refresh_from_modal(interaction, f"เพิ่มสกิล **{name}** แล้ว · ตอนนี้มี {len(current) + 1} รายการ")


# ---------------------------------------------------------------------------
# แผงควบคุมหลัก
# ---------------------------------------------------------------------------
class ImageSelect(discord.ui.Select):
    def __init__(self, options: list[discord.SelectOption], total: int):
        super().__init__(
            placeholder=f"🖼️ เลือกรูปจากคลัง ({total} รูป)",
            options=options,
            min_values=1,
            max_values=1,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        panel: "MonsterPanel" = self.view  # type: ignore[assignment]
        choice = self.values[0]
        panel.draft.image_id = None if choice == NO_IMAGE else choice
        panel.image_changed = True
        await panel.refresh(interaction)


class MonsterPanel(discord.ui.View):
    def __init__(self, owner_id: int, draft: Draft, gallery: Optional[dict] = None, monsters: Optional[dict] = None, editing: bool = False):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.draft = draft
        self.gallery = gallery if isinstance(gallery, dict) else {}
        self.monsters = monsters if isinstance(monsters, dict) else {}
        self.editing = editing
        self.image_changed = False
        self.origin: Optional[discord.Interaction] = None
        self.message: Optional[discord.WebhookMessage] = None
        self.image_select: Optional[ImageSelect] = None
        self._rebuild_select()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("❌ แผงนี้ไม่ใช่ของคุณครับ", ephemeral=True)
            return False
        return await require_admin(interaction)

    async def on_timeout(self):
        if self.message is None:
            return
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(view=self)
        except discord.HTTPException:
            pass

    # ---- ตัวช่วย ----
    def _rebuild_select(self):
        if self.image_select is not None:
            self.remove_item(self.image_select)
            self.image_select = None

        gallery = self.gallery
        if not gallery:
            return

        options = [discord.SelectOption(label="ไม่ใช้รูป", value=NO_IMAGE, emoji="🚫")]
        for image_id, info in reversed(list(gallery.items())[-24:]):  # Discord จำกัด 25 ตัวเลือก
            options.append(
                discord.SelectOption(
                    label=str(info.get("name") or image_id)[:100],
                    value=image_id,
                    emoji="🖼️",
                    default=(image_id == self.draft.image_id),
                )
            )
        self.image_select = ImageSelect(options, total=len(gallery))
        self.add_item(self.image_select)

    def render(self, saved: bool = False):
        gallery = self.gallery
        overwriting = bool(self.draft.key) and self.draft.key in self.monsters
        return build_preview(self.draft, gallery, overwriting, saved, self.editing)

    async def refresh(self, interaction: discord.Interaction):
        self._rebuild_select()
        embed, file = self.render()
        await interaction.response.edit_message(
            embed=embed,
            view=self,
            attachments=[file] if file else [],
        )

    async def refresh_from_modal(self, interaction: discord.Interaction, confirmation: str):
        self._rebuild_select()
        embed, file = self.render()
        await interaction.response.defer(ephemeral=True, thinking=True)
        if self.message is not None:
            await self.message.edit(embed=embed, view=self, attachments=[file] if file else [])
        await interaction.followup.send(f"✅ {confirmation}", ephemeral=True)

    # ---- ปุ่ม ----
    @discord.ui.button(label="ข้อมูลพื้นฐาน", emoji="📝", style=discord.ButtonStyle.primary, row=0)
    async def basic(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BasicModal(self))

    @discord.ui.button(label="สเตตัส", emoji="⚔️", style=discord.ButtonStyle.primary, row=0)
    async def stats(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(StatsModal(self))

    @discord.ui.button(label="ของดรอป", emoji="🎁", style=discord.ButtonStyle.primary, row=0)
    async def drops_skills(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(DropsModal(self))

    @discord.ui.button(label="ข้อความท่าโจมตี", emoji="💬", style=discord.ButtonStyle.primary, row=0)
    async def attack_text(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MonsterAttackTextModal(self))

    @discord.ui.button(label="เพิ่มสกิล", emoji="✨", style=discord.ButtonStyle.primary, row=2)
    async def add_skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(MonsterSkillModal(self))

    @discord.ui.button(label="ถอนสกิลล่าสุด", emoji="↩️", style=discord.ButtonStyle.secondary, row=2)
    async def remove_last_skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        entries = [entry.strip() for entry in self.draft.skills_raw.split(",") if entry.strip()]
        if not entries:
            await interaction.response.send_message("ยังไม่มีสกิลให้ถอนครับ", ephemeral=True)
            return
        removed = entries.pop()
        self.draft.skills_raw = ",".join(entries)
        await interaction.response.edit_message(embed=self.render()[0], view=self)
        await interaction.followup.send(f"ถอนสกิล `{removed.split('|', 1)[0]}` ออกจากแบบร่างแล้ว", ephemeral=True)

    @discord.ui.button(label="บันทึก", emoji="✅", style=discord.ButtonStyle.success, row=2)
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        d = self.draft
        missing = []
        if not d.key:
            missing.append("รหัสอ้างอิง")
        if not d.name:
            missing.append("ชื่อมอนสเตอร์")
        if missing:
            await interaction.response.send_message(
                f"❌ ยังไม่ได้กรอก: {', '.join(missing)} (กดปุ่ม 📝 ข้อมูลพื้นฐาน)",
                ephemeral=True,
            )
            return

        gallery = _load_gallery()
        image_info = gallery.get(d.image_id) if d.image_id else None
        image_ref = image_info.get("file") if image_info else None

        monsters = await asyncio.to_thread(_load_monsters)
        previous = monsters.get(d.key, {})
        updated_monster = dict(previous) if isinstance(previous, dict) else {}
        updated_monster.update({
            "name": d.name,
            "level": int(d.level),
            "hp": int(d.hp),
            "max_hp": int(d.hp),
            "atk": int(d.atk),
            "attack_text": d.attack_text.strip() or "พุ่งเข้าโจมตี",
            "attack_status_id": d.attack_status_id or None,
            "attack_status_chance": int(d.attack_status_chance),
            "attack_status_turns": int(d.attack_status_turns),
            "defense": int(d.defense),
            "spd": int(d.spd),
            "ref": int(d.ref),
            "xp": int(d.xp),
            "gold": int(d.gold),
            "image": image_ref if (image_info or self.image_changed or not self.editing) else updated_monster.get("image"),
            "drops": _parse_drops(d.drops_raw),
            "skills": _parse_skills(d.skills_raw),
        })
        monsters[d.key] = updated_monster
        await asyncio.to_thread(data._save_json, "monsters", monsters)
        self.monsters = monsters

        result_embed, result_file = build_preview(d, gallery, saved=True, editing=self.editing)
        self.stop()

        await interaction.response.edit_message(
            embed=discord.Embed(
                title="✅ บันทึกเรียบร้อย",
                description=f"{'แก้ไข' if self.editing else 'สร้าง'} **{d.name}** (`{d.key}`) แล้ว",
                color=discord.Color.green(),
            ),
            view=None,
            attachments=[],
        )
        kwargs = {"embed": result_embed}
        if result_file:
            kwargs["file"] = result_file
        await interaction.followup.send(**kwargs)

    @discord.ui.button(label="ยกเลิก", emoji="❌", style=discord.ButtonStyle.danger, row=2)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="❌ ยกเลิกการสร้างมอนสเตอร์",
                color=discord.Color.red(),
            ),
            view=None,
            attachments=[],
        )


# ---------------------------------------------------------------------------
# ยืนยันการลบมอนสเตอร์
# ---------------------------------------------------------------------------
class DeleteConfirmView(discord.ui.View):
    def __init__(self, owner_id: int, key: str):
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.key = key
        self.origin: Optional[discord.Interaction] = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("❌ ปุ่มนี้ไม่ใช่ของคุณครับ", ephemeral=True)
            return False
        return await require_admin(interaction)

    async def on_timeout(self):
        if self.origin is None:
            return
        try:
            await self.origin.edit_original_response(
                embed=discord.Embed(
                    title="⌛ หมดเวลายืนยัน",
                    description="ยังไม่มีการลบมอนสเตอร์ ใช้ `/monster_delete` ใหม่ได้ครับ",
                    color=discord.Color.light_grey(),
                ),
                view=None,
                attachments=[],
            )
        except discord.HTTPException:
            pass

    @discord.ui.button(label="ลบเลย", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        monsters = _load_monsters()  # โหลดใหม่ เผื่อมีการเปลี่ยนแปลงระหว่างรอ
        removed = monsters.pop(self.key, None)
        self.stop()
        if removed is None:
            await interaction.response.edit_message(
                embed=discord.Embed(
                    title="❌ ไม่พบมอนสเตอร์นี้แล้ว",
                    description=f"รหัส `{self.key}` อาจถูกลบไปก่อนหน้านี้",
                    color=discord.Color.red(),
                ),
                view=None,
                attachments=[],
            )
            return

        data._save_json("monsters", monsters)
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="🗑️ ลบมอนสเตอร์แล้ว",
                description=f"ลบ **{removed.get('name', self.key)}** (`{self.key}`) เรียบร้อย",
                color=discord.Color.green(),
            ),
            view=None,
            attachments=[],
        )

    @discord.ui.button(label="ยกเลิก", emoji="↩️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="↩️ ยกเลิกการลบ",
                description="มอนสเตอร์ยังอยู่ครบ ไม่มีอะไรเปลี่ยนแปลง",
                color=discord.Color.light_grey(),
            ),
            view=None,
            attachments=[],
        )


# ---------------------------------------------------------------------------
# รายชื่อมอนสเตอร์
# ---------------------------------------------------------------------------
PAGE_SIZE = 8


def _sorted_monsters(search: Optional[str] = None) -> list[tuple[str, dict]]:
    needle = (search or "").strip().lower()
    entries = []
    for key, info in _load_monsters().items():
        if not isinstance(info, dict):
            continue
        if needle and needle not in key.lower() and needle not in str(info.get("name", "")).lower():
            continue
        entries.append((key, info))
    entries.sort(key=lambda e: (e[1].get("level", 0), str(e[1].get("name", e[0]))))
    return entries


def _monster_line(key: str, info: dict) -> str:
    drops = len(info.get("drops") or [])
    skills = len(info.get("skills") or [])
    img = "🖼️" if info.get("image") else "▫️"
    return (
        f"**{str(info.get('name', key))[:40]}** (`{key}`)\n"
        f"Lv.{info.get('level', '?')} · ❤️ {info.get('hp', '?')} · "
        f"⚔️ {info.get('atk', '?')}/{info.get('defense', '?')} · "
        f"✨ {info.get('xp', 0)} XP · 🪙 {info.get('gold', 0)} · "
        f"🎁 {drops} · 🔮 {skills} · {img}"
    )


def build_detail_embed(key: str, info: dict) -> tuple[discord.Embed, Optional[discord.File]]:
    embed = discord.Embed(
        title=f"👹 {info.get('name', key)} ({key})",
        color=discord.Color.dark_purple(),
    )
    embed.add_field(
        name="📋 ทั่วไป",
        value=f"**Lv.** {info.get('level', '?')}\n✨ {info.get('xp', 0)} XP\n🪙 {info.get('gold', 0)}",
        inline=True,
    )
    embed.add_field(
        name="⚔️ สเตตัส",
        value=(
            f"❤️ HP `{info.get('hp', '?')}`\n"
            f"ATK `{info.get('atk', '?')}` · DEF `{info.get('defense', '?')}`\n"
            f"SPD `{info.get('spd', '?')}` · REF `{info.get('ref', '?')}`"
        ),
        inline=True,
    )
    embed.add_field(name="🎁 ของที่ดรอป", value=_fmt_drops(info.get("drops") or []), inline=False)
    embed.add_field(name="✨ สกิลมอนสเตอร์", value=_fmt_skills(info.get("skills") or []), inline=False)

    file, url = image_payload(info.get("image"))
    if url:
        # Show the selected monster artwork prominently in the detail card.
        embed.set_image(url=url)
    return embed, file


class DetailSelect(discord.ui.Select):
    def __init__(self, chunk: list[tuple[str, dict]]):
        options = [
            discord.SelectOption(
                label=str(info.get("name", key))[:100],
                value=key[:100],
                description=f"{key} · Lv.{info.get('level', '?')}"[:100],
                emoji="👹",
            )
            for key, info in chunk
        ]
        super().__init__(
            placeholder="🔍 เลือกมอนสเตอร์เพื่อดูรายละเอียด",
            options=options,
            min_values=1,
            max_values=1,
            row=1,
        )

    async def callback(self, interaction: discord.Interaction):
        key = self.values[0]
        info = _load_monsters().get(key)
        if not isinstance(info, dict):
            await interaction.response.send_message(f"❌ ไม่พบมอนสเตอร์รหัส `{key}` แล้ว", ephemeral=True)
            return
        embed, file = build_detail_embed(key, info)
        kwargs = {"embed": embed, "ephemeral": True}
        if file:
            kwargs["file"] = file
        await interaction.response.send_message(**kwargs)


class MonsterListView(discord.ui.View):
    def __init__(self, owner_id: int, entries: list[tuple[str, dict]], search: Optional[str] = None):
        super().__init__(timeout=180)
        self.owner_id = owner_id
        self.entries = entries
        self.search = search
        self.page = 0
        self.total_pages = max(1, -(-len(entries) // PAGE_SIZE))
        self.origin: Optional[discord.Interaction] = None
        self.detail_select: Optional[DetailSelect] = None
        self._sync()

    def _chunk(self) -> list[tuple[str, dict]]:
        return self.entries[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]

    def _sync(self):
        """อัปเดตปุ่มและเมนูเลือกให้ตรงกับหน้าปัจจุบัน"""
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.total_pages - 1
        self.page_label.label = f"{self.page + 1}/{self.total_pages}"

        if self.detail_select is not None:
            self.remove_item(self.detail_select)
            self.detail_select = None
        chunk = self._chunk()
        if chunk:
            self.detail_select = DetailSelect(chunk)
            self.add_item(self.detail_select)

    def build_embed(self) -> discord.Embed:
        title = f"📖 รายชื่อมอนสเตอร์ ({len(self.entries)})"
        if self.search:
            title += f" · ค้นหา \"{self.search.strip()[:30]}\""
        embed = discord.Embed(
            title=title,
            description="\n\n".join(_monster_line(k, i) for k, i in self._chunk()),
            color=discord.Color.blurple(),
        )
        embed.set_footer(text=f"หน้า {self.page + 1}/{self.total_pages} · 🎁 ดรอป · 🔮 สกิล · 🖼️ มีรูป")
        return embed

    async def _update(self, interaction: discord.Interaction):
        self._sync()
        await interaction.response.edit_message(embed=self.build_embed(), view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("❌ รายการนี้ไม่ใช่ของคุณครับ", ephemeral=True)
            return False
        return await require_admin(interaction)

    async def on_timeout(self):
        if self.origin is None:
            return
        for child in self.children:
            child.disabled = True
        try:
            await self.origin.edit_original_response(view=self)
        except discord.HTTPException:
            pass

    @discord.ui.button(emoji="◀️", style=discord.ButtonStyle.secondary, row=0)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = max(0, self.page - 1)
        await self._update(interaction)

    @discord.ui.button(label="1/1", style=discord.ButtonStyle.secondary, disabled=True, row=0)
    async def page_label(self, interaction: discord.Interaction, button: discord.ui.Button):
        pass

    @discord.ui.button(emoji="▶️", style=discord.ButtonStyle.secondary, row=0)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page = min(self.total_pages - 1, self.page + 1)
        await self._update(interaction)


# ---------------------------------------------------------------------------
# Cog
# ---------------------------------------------------------------------------
class MonsterCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="monster_edit",
        description="เปิดแผงแก้ไขข้อมูลมอนสเตอร์ที่สร้างไว้แล้ว",
    )
    @app_commands.describe(key="เลือกมอนสเตอร์จากชื่อหรือรหัส")
    async def monster_edit(self, interaction: discord.Interaction, key: str):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            gallery, monsters = await asyncio.wait_for(
                asyncio.gather(
                    asyncio.to_thread(_load_gallery),
                    asyncio.to_thread(_load_monsters),
                ),
                timeout=12,
            )
            record = monsters.get(key)
            if not isinstance(record, dict):
                await interaction.edit_original_response(
                    content=f"❌ ไม่พบมอนสเตอร์รหัส `{key}` ครับ", embed=None, view=None
                )
                return

            drops = record.get("drops", [])
            if isinstance(drops, list):
                drops_raw = ",".join(
                    f"{d.get('item', '')}:{d.get('min_qty', 1)}-{d.get('max_qty', 1)}:{float(d.get('chance', 1)) * 100:g}"
                    for d in drops if isinstance(d, dict)
                )
            else:
                drops_raw = ""

            skills_raw_entries = []
            for skill in (record.get("skills", []) if isinstance(record.get("skills", []), list) else []):
                if not isinstance(skill, dict):
                    continue
                name = str(skill.get("name", "สกิล"))
                desc = str(skill.get("description", ""))
                if skill.get("type") == "buff":
                    skills_raw_entries.append(
                        f"{name}|buff|{skill.get('stat', 'atk')}|{skill.get('amount', 1)}|{skill.get('duration_turns', 100)}|{skill.get('cooldown', 2)}|{desc}"
                    )
                else:
                    entry = f"{name}|attack|{skill.get('multiplier', skill.get('power', 1.2))}|{skill.get('cooldown', 2)}|{desc}"
                    if skill.get("status_id"):
                        entry += f"|{skill['status_id']}|{skill.get('status_chance', 100)}|{skill.get('status_turns', 0)}"
                    skills_raw_entries.append(entry)

            image_id = next(
                (image_id for image_id, info in gallery.items()
                 if isinstance(info, dict) and info.get("file") == record.get("image")),
                None,
            )
            draft = Draft(
                key=key,
                name=str(record.get("name", key)),
                level=max(1, int(record.get("level", 1))),
                hp=max(1, int(record.get("hp", record.get("max_hp", 100)))),
                atk=int(record.get("atk", 10)),
                defense=int(record.get("defense", 5)),
                spd=int(record.get("spd", 5)),
                ref=int(record.get("ref", 5)),
                xp=max(0, int(record.get("xp", 0))),
                gold=max(0, int(record.get("gold", 0))),
                attack_text=str(record.get("attack_text", "พุ่งเข้าโจมตี")),
                attack_status_id=str(record.get("attack_status_id") or ""),
                attack_status_chance=int(record.get("attack_status_chance", 100)),
                attack_status_turns=int(record.get("attack_status_turns", 0)),
                drops_raw=drops_raw,
                skills_raw=",".join(skills_raw_entries),
                image_id=image_id,
            )
            panel = MonsterPanel(
                interaction.user.id, draft, gallery=gallery, monsters=monsters, editing=True
            )
            panel.origin = interaction
            embed, file = panel.render()
            panel.message = await interaction.edit_original_response(
                content=None, embed=embed, view=panel, attachments=[file] if file else []
            )
        except (ValueError, TypeError) as error:
            await interaction.edit_original_response(
                content=f"❌ ข้อมูลมอนสเตอร์นี้มีรูปแบบที่อ่านไม่ได้: {error}",
                embed=None, view=None, attachments=[],
            )
        except asyncio.TimeoutError:
            log.exception("Timed out while preparing monster editor")
            await interaction.edit_original_response(
                content="เปิดแผงแก้ไขไม่สำเร็จ เพราะโหลดข้อมูลนานเกินไป ลองใหม่ครับ",
                embed=None, view=None, attachments=[],
            )
        except Exception:
            log.exception("Could not open monster editor")
            await interaction.edit_original_response(
                content="เปิดแผงแก้ไขไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ",
                embed=None, view=None, attachments=[],
            )

    @monster_edit.autocomplete("key")
    async def monster_edit_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not is_admin(interaction.user.id):
            return []
        needle = current.strip().casefold()
        choices = []
        for mkey, info in _load_monsters().items():
            if not isinstance(info, dict):
                continue
            name = str(info.get("name", mkey))
            if needle and needle not in str(mkey).casefold() and needle not in name.casefold():
                continue
            choices.append(app_commands.Choice(name=f"{name} ({mkey})"[:100], value=str(mkey)[:100]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(
        name="monster_create",
        description="เปิดแผงสร้างมอนสเตอร์ กดกรอกข้อมูลและเลือกรูปจากคลังได้เลย",
    )
    @app_commands.describe(
        image="(ไม่บังคับ) แนบรูปใหม่จากเครื่อง ระบบจะเก็บเข้าคลังและเลือกให้อัตโนมัติ",
    )
    async def monster_create(
        self,
        interaction: discord.Interaction,
        image: Optional[discord.Attachment] = None,
    ):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = Draft()
        try:
            if image is not None:
                draft.image_id, _ = await asyncio.wait_for(_store_attachment(image), timeout=20)

            # JSON/Mongo-backed helpers are synchronous; keep them off Discord's event loop.
            gallery, monsters = await asyncio.wait_for(
                asyncio.gather(
                    asyncio.to_thread(_load_gallery),
                    asyncio.to_thread(_load_monsters),
                ),
                timeout=12,
            )
            panel = MonsterPanel(interaction.user.id, draft, gallery=gallery, monsters=monsters)
            panel.origin = interaction
            embed, file = panel.render()

            # Edit the deferred response itself so Discord's loading indicator is replaced.
            panel.message = await interaction.edit_original_response(
                embed=embed,
                view=panel,
                attachments=[file] if file else [],
            )
        except ValueError as error:
            await interaction.edit_original_response(
                content=f"❌ {error}", embed=None, view=None, attachments=[]
            )
        except asyncio.TimeoutError:
            log.exception("Timed out while preparing monster creator panel")
            await interaction.edit_original_response(
                content="เปิดแผงสร้างมอนสเตอร์ไม่สำเร็จ เพราะโหลดคลังข้อมูลนานเกินไป ลองใหม่อีกครั้งครับ",
                embed=None,
                view=None,
                attachments=[],
            )
        except Exception:
            log.exception("Could not open monster creator panel")
            await interaction.edit_original_response(
                content="เปิดแผงสร้างมอนสเตอร์ไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ",
                embed=None,
                view=None,
                attachments=[],
            )

    @app_commands.command(
        name="monster_image_add",
        description="เพิ่มรูปมอนสเตอร์เข้าคลังรูป (ไว้เลือกในแผง /monster_create)",
    )
    @app_commands.describe(
        image="ไฟล์รูป (PNG / JPG / WEBP / GIF ไม่เกิน 8 MB)",
        name="ชื่อที่แสดงในคลัง (ไม่ใส่จะใช้ชื่อไฟล์)",
    )
    async def monster_image_add(
        self,
        interaction: discord.Interaction,
        image: discord.Attachment,
        name: Optional[str] = None,
    ):
        if not await require_admin(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        try:
            image_id, info = await _store_attachment(image, name)
        except ValueError as e:
            await interaction.followup.send(f"❌ {e}", ephemeral=True)
            return

        embed = discord.Embed(
            title="🖼️ เพิ่มรูปเข้าคลังแล้ว",
            description=f"**{info['name']}** (`{image_id}`)\nไปเลือกได้ในแผง `/monster_create`",
            color=discord.Color.green(),
        )
        file, url = image_payload(info["file"])
        if url:
            embed.set_thumbnail(url=url)

        kwargs = {"embed": embed, "ephemeral": True}
        if file:
            kwargs["file"] = file
        await interaction.followup.send(**kwargs)

    @app_commands.command(
        name="monster_ambush_chance",
        description="กำหนดโอกาสที่มอนสเตอร์จะสุ่มเข้า ambush ผู้เล่น",
    )
    @app_commands.describe(
        key="เลือกมอนสเตอร์จากชื่อหรือรหัส",
        chance="เปอร์เซ็นต์โอกาสเข้าโจมตี เมื่อผู้เล่นใช้คำเดิน/สำรวจ (0-100)",
    )
    async def monster_ambush_chance(
        self,
        interaction: discord.Interaction,
        key: str,
        chance: app_commands.Range[int, 0, 100],
    ):
        if not await require_admin(interaction):
            return

        monsters = _load_monsters()
        monster = monsters.get(key)
        if not isinstance(monster, dict):
            await interaction.response.send_message(
                f"❌ ไม่พบมอนสเตอร์รหัส `{key}` ครับ",
                ephemeral=True,
            )
            return

        monster["ambush_chance"] = int(chance)
        await asyncio.to_thread(data._save_json, "monsters", monsters)
        await interaction.response.send_message(
            f"✅ ตั้งโอกาส ambush ของ **{monster.get('name', key)}** เป็น `{chance}%` แล้ว\n"
            "ค่านี้ใช้ตอนผู้เล่นพิมพ์คำสั่งเดิน/สำรวจในห้องที่เปิดระบบ ambush; `0%` คือไม่สุ่มเข้าโจมตี และ `100%` คือเข้าโจมตีทุกครั้งที่สุ่มเจอมอนสเตอร์ตัวนี้",
            ephemeral=True,
        )

    @monster_ambush_chance.autocomplete("key")
    async def monster_ambush_chance_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not is_admin(interaction.user.id):
            return []
        needle = current.strip().casefold()
        choices = []
        for mkey, info in _load_monsters().items():
            if not isinstance(info, dict):
                continue
            name = str(info.get("name", mkey))
            if needle and needle not in str(mkey).casefold() and needle not in name.casefold():
                continue
            choices.append(
                app_commands.Choice(name=f"{name} ({mkey})"[:100], value=str(mkey)[:100])
            )
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(
        name="monster_delete",
        description="ลบมอนสเตอร์ออกจากระบบ (มีให้ยืนยันก่อนลบ)",
    )
    @app_commands.describe(key="เลือกมอนสเตอร์ที่ต้องการลบ (พิมพ์ค้นหาจากชื่อหรือรหัสได้)")
    async def monster_delete(self, interaction: discord.Interaction, key: str):
        if not await require_admin(interaction):
            return

        monsters = _load_monsters()
        monster = monsters.get(key)
        if monster is None:
            await interaction.response.send_message(
                f"❌ ไม่พบมอนสเตอร์รหัส `{key}`",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title=f"⚠️ ยืนยันลบ: {monster.get('name', key)} ({key})",
            description="การลบไม่สามารถย้อนกลับได้ กด **🗑️ ลบเลย** เพื่อยืนยัน",
            color=discord.Color.orange(),
        )
        embed.add_field(
            name="📋 ข้อมูล",
            value=(
                f"**Lv.** {monster.get('level', '?')} · ❤️ HP {monster.get('hp', '?')}\n"
                f"✨ {monster.get('xp', 0)} XP · 🪙 {monster.get('gold', 0)}"
            ),
            inline=False,
        )
        embed.set_footer(text="ยืนยันภายใน 60 วินาที")

        file, url = image_payload(monster.get("image"))
        if url:
            embed.set_thumbnail(url=url)

        view = DeleteConfirmView(interaction.user.id, key)
        view.origin = interaction
        kwargs = {"embed": embed, "view": view, "ephemeral": True}
        if file:
            kwargs["file"] = file
        await interaction.response.send_message(**kwargs)

    @monster_delete.autocomplete("key")
    async def monster_delete_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not is_admin(interaction.user.id):
            return []

        needle = current.strip().lower()
        choices = []
        for mkey, info in _load_monsters().items():
            mname = str(info.get("name", mkey)) if isinstance(info, dict) else str(mkey)
            if needle and needle not in mkey.lower() and needle not in mname.lower():
                continue
            choices.append(app_commands.Choice(name=f"{mname} ({mkey})"[:100], value=mkey[:100]))
            if len(choices) >= 25:
                break
        return choices

    @app_commands.command(
        name="monster_list",
        description="ดูรายชื่อมอนสเตอร์ที่สร้างไว้ทั้งหมด",
    )
    @app_commands.describe(search="(ไม่บังคับ) ค้นหาจากชื่อหรือรหัสมอนสเตอร์")
    async def monster_list(
        self,
        interaction: discord.Interaction,
        search: Optional[str] = None,
    ):
        if not await require_admin(interaction):
            return

        entries = _sorted_monsters(search)
        if not entries:
            msg = (
                f"❌ ไม่พบมอนสเตอร์ที่ตรงกับ \"{search.strip()}\""
                if search and search.strip()
                else "📭 ยังไม่มีมอนสเตอร์ในระบบ ใช้ `/monster_create` เพื่อสร้างตัวแรกได้เลยครับ"
            )
            await interaction.response.send_message(msg, ephemeral=True)
            return

        view = MonsterListView(interaction.user.id, entries, search)
        view.origin = interaction
        await interaction.response.send_message(
            embed=view.build_embed(), view=view, ephemeral=True
        )


async def setup(bot: commands.Bot):
    cog = MonsterCreatorCog(bot)
    await bot.add_cog(cog)
    print("[monster_create] โหลดแล้ว:", [c.name for c in cog.get_app_commands()])



