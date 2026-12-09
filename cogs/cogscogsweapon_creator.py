import logging
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
WEAPON_IMAGE_DIR = Path("weapon_images")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
IMAGE_EXTENSIONS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _valid_image_url(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    value = value.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return None
        _ = parsed.port
    except ValueError:
        return None
    return value


async def _save_attachment(attachment: discord.Attachment) -> str:
    content_type = (attachment.content_type or "").split(";")[0].lower()
    extension = IMAGE_EXTENSIONS.get(content_type)
    if extension is None:
        raise ValueError("รูปอาวุธต้องเป็น PNG, JPG, WEBP หรือ GIF")
    if attachment.size > MAX_IMAGE_BYTES:
        raise ValueError("รูปอาวุธต้องมีขนาดไม่เกิน 8 MB")

    WEAPON_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    path = WEAPON_IMAGE_DIR / f"{uuid.uuid4().hex}{extension}"
    try:
        await attachment.save(path)
    except (discord.HTTPException, OSError) as error:
        log.exception("Failed saving uploaded weapon image")
        raise ValueError("บันทึกรูปไม่สำเร็จ ลองแนบใหม่อีกครั้งครับ") from error
    return path.as_posix()


def _local_image_payload(path_value: Optional[str]) -> tuple[Optional[discord.File], Optional[str]]:
    if not path_value:
        return None, None
    try:
        path = Path(path_value)
        resolved = path.resolve()
        base = WEAPON_IMAGE_DIR.resolve()
        if path.is_file() and base in resolved.parents:
            return discord.File(path, filename=path.name), f"attachment://{path.name}"
    except OSError:
        pass
    return None, None


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not check weapon creator permissions")
        return False


async def _reply(interaction: discord.Interaction, **kwargs):
    if interaction.response.is_done():
        return await interaction.followup.send(**kwargs)
    return await interaction.response.send_message(**kwargs)


def _weapon_skills(item: dict) -> list[dict]:
    skills = item.get("weapon_skills")
    if isinstance(skills, list):
        return [dict(skill) for skill in skills if isinstance(skill, dict)]
    legacy = item.get("weapon_skill")
    return [dict(legacy)] if isinstance(legacy, dict) else []


def _weapon_skill_lines(skills: list[dict]) -> str:
    if not skills:
        return "ยังไม่มีสกิล · เพิ่มได้ด้วย `/weapon_skill_add`"
    lines = []
    for index, skill in enumerate(skills, 1):
        lines.append(
            f"**{index}. {skill.get('name', 'สกิลอาวุธ')}** — {skill.get('description', 'สกิลพิเศษ')}\n"
            f"พลัง ×{float(skill.get('multiplier', 1.5)):g} · MP {int(skill.get('mp_cost', 0))} · คริเพิ่ม {int(skill.get('crit_chance_bonus', 0))}%"
        )
    return "\n".join(lines)[:1000]


class WeaponCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="create_weapon",
        description="สร้างอาวุธใหม่ พร้อมกำหนดหมวด โบนัส ราคา และรูป",
    )
    @app_commands.guild_only()
    @app_commands.describe(
        name="ชื่ออาวุธ (ไม่ซ้ำกับไอเทมเดิม)",
        category="หมวดอาวุธ",
        atk_bonus="โบนัส ATK ตั้งแต่ 0 ขึ้นไป",
        price="ราคาขายในร้าน (Gold); 0 คือยังไม่วางขาย",
        image_file="แนบรูปจากเครื่อง (PNG/JPG/WEBP/GIF ไม่เกิน 8 MB)",
        image_url="ลิงก์รูปถาวร https://... (ใช้เมื่อไม่ได้แนบไฟล์)",
        desc="คำอธิบายอาวุธ",
        skill_name="สกิลแรก (สกิลเพิ่มเติมเพิ่มด้วย /weapon_skill_add)",
        skill_desc="คำอธิบายสกิลแรก",
        skill_multiplier="พลังของสกิลแรก (ตัวคูณดาเมจ)",
        skill_mp_cost="MP ที่สกิลแรกใช้",
        skill_crit_bonus="โอกาสคริเพิ่มของสกิลแรก (%)",
    )
    @app_commands.choices(
        category=[app_commands.Choice(name=category, value=category) for category in data.WEAPON_CATEGORIES]
    )
    async def create_weapon(
        self,
        interaction: discord.Interaction,
        name: app_commands.Range[str, 1, 60],
        category: str,
        atk_bonus: app_commands.Range[int, 0, 100000] = 10,
        price: app_commands.Range[int, 0, 100000000] = 200,
        image_file: Optional[discord.Attachment] = None,
        image_url: Optional[app_commands.Range[str, 1, 1000]] = None,
        desc: Optional[app_commands.Range[str, 1, 1000]] = None,
        skill_name: Optional[app_commands.Range[str, 1, 60]] = None,
        skill_desc: Optional[app_commands.Range[str, 1, 500]] = None,
        skill_multiplier: app_commands.Range[float, 1.0, 10.0] = 1.5,
        skill_mp_cost: app_commands.Range[int, 0, 100] = 10,
        skill_crit_bonus: app_commands.Range[int, 0, 100] = 0,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message(
                "🔒 คำสั่งสร้างอาวุธใช้ได้เฉพาะผู้ดูแลที่ได้รับสิทธิ์ครับ",
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)

        clean_name = name.strip()
        if not clean_name:
            await _reply(interaction, "กรุณาใส่ชื่ออาวุธครับ", ephemeral=True)
            return
        if category not in data.WEAPON_CATEGORIES:
            await _reply(interaction, "หมวดอาวุธไม่ถูกต้องครับ", ephemeral=True)
            return

        data.sync_items_with_custom()
        existing_key = next((key for key in data.ITEMS if str(key).casefold() == clean_name.casefold()), None)
        if existing_key is not None:
            await _reply(interaction, 
                f"❌ มีไอเทมชื่อ `{existing_key}` อยู่แล้ว กรุณาใช้ชื่ออื่นเพื่อป้องกันการเขียนทับข้อมูลเดิมครับ",
                ephemeral=True,
            )
            return

        saved_image = None
        resolved_url = None
        if image_file is not None:
            try:
                saved_image = await _save_attachment(image_file)
            except ValueError as error:
                await _reply(interaction, f"❌ {error}", ephemeral=True)
                return
        elif image_url:
            resolved_url = _valid_image_url(image_url)
            if not resolved_url:
                await _reply(interaction, 
                    "❌ ลิงก์รูปต้องเป็น URL เต็มที่ขึ้นต้นด้วย http:// หรือ https:// ครับ",
                    ephemeral=True,
                )
                return

        favorite_classes = [
            info.get("label", key)
            for key, info in data.CLASSES.items()
            if category in info.get("fav_weapons", [])
        ]
        favorite_text = ", ".join(favorite_classes) if favorite_classes else "ทุกคลาส"
        description = (desc or "").strip() or f"อาวุธหมวด {category}"
        skill_label = (skill_name or "").strip()
        weapon_skill = ({
            "name": skill_label,
            "description": (skill_desc or "").strip() or f"สกิลพิเศษของ {clean_name}",
            "multiplier": float(skill_multiplier),
            "mp_cost": int(skill_mp_cost),
            "crit_chance_bonus": int(skill_crit_bonus),
        } if skill_label else None)
        weapon_skills = [weapon_skill] if weapon_skill else []
        item_data = {
            "name": clean_name,
            "label": f"{clean_name} ({category})",
            "type": "weapon",
            "category": "weapon",
            "weapon_type": category,
            "price": int(price),
            "buy_price": int(price),
            "sell_price": 0,
            "atk_bonus": int(atk_bonus),
            "desc": description,
            "description": description,
            "image_url": resolved_url or "",
            "image": resolved_url,
            "image_file": saved_image,
            "weapon_skill": weapon_skill,
            "weapon_skills": weapon_skills,
        }

        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                custom_items = {}
            custom_items[clean_name] = item_data
            data.save_custom_items(custom_items)
            data.ITEMS[clean_name] = item_data
        except Exception:
            if saved_image:
                try:
                    Path(saved_image).unlink(missing_ok=True)
                except OSError:
                    log.exception("Could not remove unreferenced weapon image")
            log.exception("Failed saving weapon item")
            await _reply(interaction, "❌ บันทึกอาวุธไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
            return

        embed = discord.Embed(
            title=f"⚔️ สร้างอาวุธสำเร็จ",
            description=f"## {clean_name}\n{description}",
            color=discord.Color.from_rgb(103, 80, 164),
        )
        embed.set_author(name="คลังอาวุธ · รายการใหม่")
        embed.add_field(
            name="📋 ข้อมูลอาวุธ",
            value=f"**หมวด:** {category}\n**พลังโจมตี:** +{int(atk_bonus)} ATK",
            inline=True,
        )
        embed.add_field(
            name="🪙 การวางขาย",
            value=f"**ราคา:** {int(price):,} Gold\n**สถานะ:** {'วางขายใน Blacksmith แล้ว' if price > 0 else 'ยังไม่วางขาย'}",
            inline=True,
        )
        embed.add_field(name="🧙 คลาสที่ถนัด", value=favorite_text[:1024], inline=False)
        embed.add_field(
            name=f"✨ สกิลอาวุธ · {len(weapon_skills)} รายการ",
            value=_weapon_skill_lines(weapon_skills),
            inline=False,
        )
        embed.add_field(
            name="✅ พร้อมใช้งาน",
            value=("บันทึกในคลังไอเทมสร้างเองแล้ว" + (" · วางขายใน Blacksmith แล้ว ใช้ `/blacksmith_shop` หรือ `/blacksmith_buy`" if price > 0 else " · ตั้งราคาเพื่อวางขายใน Blacksmith")
                   + "\nเพิ่มสกิลได้หลายรายการด้วย `/weapon_skill_add`"),
            inline=False,
        )
        embed.set_footer(text=f"รหัสไอเทม: {clean_name} · ผลลัพธ์นี้เห็นเฉพาะผู้ดูแลที่สร้าง")

        file, attachment_url = _local_image_payload(saved_image)
        shown_url = attachment_url or resolved_url
        if shown_url:
            embed.set_image(url=shown_url)
        kwargs = {"embed": embed, "ephemeral": True}
        if file:
            kwargs["file"] = file
        await _reply(interaction, **kwargs)

    @app_commands.command(name="weapon_skill_add", description="เพิ่มสกิลให้กับอาวุธที่สร้างไว้ (เพิ่มได้หลายสกิล)")
    @app_commands.guild_only()
    @app_commands.describe(
        weapon_name="เลือกอาวุธจากรายการ",
        skill_name="ชื่อสกิล",
        description="อธิบายผลของสกิลให้ผู้เล่นเข้าใจ",
        multiplier="ตัวคูณพลังโจมตีของสกิล",
        mp_cost="จำนวน MP ที่ใช้",
        crit_bonus="โอกาสติดคริเพิ่มเป็นเปอร์เซ็นต์",
    )
    async def weapon_skill_add(
        self,
        interaction: discord.Interaction,
        weapon_name: app_commands.Range[str, 1, 100],
        skill_name: app_commands.Range[str, 1, 60],
        description: Optional[app_commands.Range[str, 1, 300]] = None,
        multiplier: app_commands.Range[float, 0.1, 10.0] = 1.5,
        mp_cost: app_commands.Range[int, 0, 100] = 10,
        crit_bonus: app_commands.Range[int, 0, 100] = 0,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลที่ได้รับสิทธิ์ครับ", ephemeral=True)
            return

        data.sync_items_with_custom()
        query = weapon_name.strip().casefold()
        key = next(
            (item_key for item_key, item in data.ITEMS.items()
             if isinstance(item, dict)
             and str(item.get("type") or item.get("category") or "").casefold() == "weapon"
             and (str(item_key).casefold() == query or str(item.get("label", item_key)).casefold() == query)),
            None,
        )
        if key is None:
            await interaction.response.send_message("ไม่พบอาวุธนี้ครับ เลือกอาวุธที่สร้างไว้ก่อน", ephemeral=True)
            return

        item = dict(data.ITEMS[key])
        skills = _weapon_skills(item)
        if len(skills) >= 25:
            await interaction.response.send_message("อาวุธหนึ่งชิ้นมีสกิลได้สูงสุด 25 รายการครับ", ephemeral=True)
            return
        clean_skill_name = skill_name.strip()
        if not clean_skill_name:
            await interaction.response.send_message("กรุณาใส่ชื่อสกิลครับ", ephemeral=True)
            return
        if any(str(skill.get("name", "")).casefold() == clean_skill_name.casefold() for skill in skills):
            await interaction.response.send_message("อาวุธชิ้นนี้มีสกิลชื่อนี้แล้ว ลองตั้งชื่ออื่นครับ", ephemeral=True)
            return

        skill = {
            "name": clean_skill_name,
            "description": (description or "").strip() or f"สกิลพิเศษของ {clean_skill_name}",
            "multiplier": float(multiplier),
            "mp_cost": int(mp_cost),
            "crit_chance_bonus": int(crit_bonus),
        }
        skills.append(skill)
        item["weapon_skills"] = skills
        # Keep the old single-skill field populated for older cogs and saved records.
        item["weapon_skill"] = skills[0]

        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                custom_items = {}
            custom_items[key] = item
            data.save_custom_items(custom_items)
            data.ITEMS[key] = item
        except Exception:
            log.exception("Could not save skill for weapon %s", key)
            await interaction.response.send_message("บันทึกสกิลไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
            return

        embed = discord.Embed(
            title="✨ เพิ่มสกิลให้อาวุธแล้ว",
            description=f"**{item.get('label', key)}**\nสกิลใหม่: **{clean_skill_name}**\n{skill['description']}",
            color=discord.Color.from_rgb(103, 80, 164),
        )
        embed.add_field(
            name="ผลของสกิล",
            value=f"พลัง ×{skill['multiplier']:g} · ใช้ MP {skill['mp_cost']} · โอกาสคริเพิ่ม {skill['crit_chance_bonus']}%",
            inline=False,
        )
        embed.add_field(name=f"สกิลบนอาวุธ · {len(skills)}/25", value=_weapon_skill_lines(skills), inline=False)
        embed.set_footer(text="ผู้เล่นจะเลือกสกิลอาวุธจากเมนูในฉากต่อสู้")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @weapon_skill_add.autocomplete("weapon_name")
    async def weapon_skill_add_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not _is_admin(interaction.user.id):
            return []
        data.sync_items_with_custom()
        needle = current.strip().casefold()
        choices = []
        for key, item in data.ITEMS.items():
            if not isinstance(item, dict) or str(item.get("type") or item.get("category") or "").casefold() != "weapon":
                continue
            label = str(item.get("label", key))
            if needle and needle not in str(key).casefold() and needle not in label.casefold():
                continue
            choices.append(app_commands.Choice(name=label[:100], value=str(key)[:100]))
        return choices[:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(WeaponCreatorCog(bot))




