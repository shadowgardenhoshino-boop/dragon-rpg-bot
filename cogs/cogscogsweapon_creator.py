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
    except (AttributeError, TypeError, ValueError):
        log.exception("Could not check weapon creator permissions")
        return False


async def _reply(interaction: discord.Interaction, **kwargs):
    if interaction.response.is_done():
        return await interaction.followup.send(**kwargs)
    return await interaction.response.send_message(**kwargs)

class WeaponCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(
        name="create_weapon",
        description="สร้างอาวุธใหม่ พร้อมกำหนดหมวด โบนัส ราคา และรูป",
    )
    @app_commands.describe(
        name="ชื่ออาวุธ (ไม่ซ้ำกับไอเทมเดิม)",
        category="หมวดอาวุธ",
        atk_bonus="โบนัส ATK ตั้งแต่ 0 ขึ้นไป",
        price="ราคาขายในร้าน (Gold); 0 คือยังไม่วางขาย",
        image_file="แนบรูปจากเครื่อง (PNG/JPG/WEBP/GIF ไม่เกิน 8 MB)",
        image_url="ลิงก์รูปถาวร https://... (ใช้เมื่อไม่ได้แนบไฟล์)",
        desc="คำอธิบายอาวุธ",
        skill_name="ชื่อสกิลอาวุธ (เว้นว่างถ้าไม่มี)",
        skill_desc="คำอธิบายสกิล",
        skill_multiplier="ตัวคูณความเสียหายของสกิล",
        skill_mp_cost="MP ที่ใช้",
        skill_crit_bonus="โบนัสโอกาสติดคริของสกิล (%)",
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
        skill_multiplier: app_commands.Range[float, 1, 10] = 1.5,
        skill_mp_cost: app_commands.Range[int, 0, 100] = 10,
        skill_crit_bonus: app_commands.Range[int, 0, 100] = 0,
    ):
        await interaction.response.defer(ephemeral=True)

        if not _is_admin(interaction.user.id):
            await _reply(interaction, "❌ คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return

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
            title=f"⚔️ สร้างอาวุธสำเร็จ: {clean_name}",
            description=f"{description}\n\nพร้อมใช้งานในระบบอุปกรณ์" + (" และวางขายใน `/shop` แล้ว" if price > 0 else ""),
            color=discord.Color.from_rgb(138, 43, 226),
        )
        embed.add_field(name="หมวดอาวุธ", value=category, inline=True)
        embed.add_field(name="โบนัสโจมตี", value=f"⚔️ +{int(atk_bonus)} ATK", inline=True)
        embed.add_field(name="ราคา", value=f"🪙 {int(price):,} Gold" if price else "ยังไม่วางขาย", inline=True)
        embed.add_field(name="คลาสที่ถนัด", value=favorite_text[:1024], inline=False)
        skill_summary = (
            f"✨ **{weapon_skill['name']}** · พลัง ×{weapon_skill['multiplier']} · ใช้ MP {weapon_skill['mp_cost']} · คริ +{weapon_skill['crit_chance_bonus']}%"
            if weapon_skill else "ไม่มีสกิลพิเศษ"
        )
        embed.add_field(name="สกิลอาวุธ", value=skill_summary[:1024], inline=False)
        embed.set_footer(text="บันทึกในคลังไอเทมสร้างเองแล้ว")

        file, attachment_url = _local_image_payload(saved_image)
        shown_url = attachment_url or resolved_url
        if shown_url:
            embed.set_image(url=shown_url)
        kwargs = {"embed": embed, "ephemeral": True}
        if file:
            kwargs["file"] = file
        await _reply(interaction, **kwargs)


async def setup(bot: commands.Bot):
    await bot.add_cog(WeaponCreatorCog(bot))