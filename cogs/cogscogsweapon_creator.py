import asyncio
import logging
import uuid
from dataclasses import dataclass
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


def _safe_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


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


def _custom_weapon_items() -> dict[str, dict]:
    custom_items = data.load_custom_items()
    if not isinstance(custom_items, dict):
        return {}
    return {
        str(key): item
        for key, item in custom_items.items()
        if isinstance(item, dict)
        and str(item.get("type") or item.get("category") or "").casefold() == "weapon"
    }


def _parse_weapon_crafting_recipe(raw: str) -> dict[str, int]:
    recipe: dict[str, int] = {}
    if not raw.strip():
        return recipe
    for entry in raw.split(","):
        part = entry.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError("ใช้รูปแบบ รหัสวัตถุดิบ:จำนวน เช่น iron_ore:5, wolf_fang:2")
        key, amount_text = part.split(":", 1)
        key = key.strip()
        try:
            amount = int(amount_text.strip())
        except ValueError as error:
            raise ValueError(f"จำนวนของ `{key}` ต้องเป็นตัวเลขเต็มครับ") from error
        if not key or not 1 <= amount <= 100000:
            raise ValueError("จำนวนวัตถุดิบแต่ละชนิดต้องอยู่ระหว่าง 1–100,000")
        recipe[key] = recipe.get(key, 0) + amount
        if recipe[key] > 100000:
            raise ValueError("จำนวนวัตถุดิบรวมต่อชนิดต้องไม่เกิน 100,000")
    return recipe


def _inventory_amount(inventory, item_key: str) -> int:
    needle = item_key.casefold()
    if isinstance(inventory, dict):
        return max(0, _safe_int(next((qty for key, qty in inventory.items() if str(key).casefold() == needle), 0)))
    if isinstance(inventory, list):
        return sum(
            max(0, _safe_int(entry.get("qty", entry.get("amount", 0))))
            for entry in inventory
            if isinstance(entry, dict) and str(entry.get("key") or entry.get("item_key") or entry.get("name") or "").casefold() == needle
        )
    return 0


def _consume_inventory(inventory, item_key: str, amount: int):
    needle = item_key.casefold()
    if isinstance(inventory, dict):
        actual_key = next((key for key in inventory if str(key).casefold() == needle), item_key)
        left = max(0, _safe_int(inventory.get(actual_key, 0))) - amount
        if left > 0:
            inventory[actual_key] = left
        else:
            inventory.pop(actual_key, None)
        return
    if isinstance(inventory, list):
        need = amount
        for entry in list(inventory):
            if not isinstance(entry, dict) or str(entry.get("key") or entry.get("item_key") or entry.get("name") or "").casefold() != needle:
                continue
            have = max(0, _safe_int(entry.get("qty", entry.get("amount", 0))))
            taken = min(have, need)
            need -= taken
            field = "qty" if "qty" in entry or "amount" not in entry else "amount"
            if have > taken:
                entry[field] = have - taken
            else:
                inventory.remove(entry)
            if need <= 0:
                break


class WeaponRecipeModal(discord.ui.Modal, title="กำหนดสูตรคราฟต์อาวุธ"):
    ingredients = discord.ui.TextInput(
        label="วัตถุดิบ: รหัส:จำนวน (คั่นด้วย ,)",
        placeholder="iron_ore:5, wolf_fang:2",
        required=False,
        max_length=1000,
    )
    gold_cost = discord.ui.TextInput(
        label="Gold ที่ใช้คราฟต์", placeholder="0 หากไม่ใช้ Gold", default="0", min_length=1, max_length=9
    )

    def __init__(self, panel: "WeaponRecipePanelView"):
        super().__init__(timeout=300)
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        try:
            recipe = _parse_weapon_crafting_recipe(str(self.ingredients.value or ""))
            gold_cost = int(str(self.gold_cost.value).strip())
            if not 0 <= gold_cost <= 100000000:
                raise ValueError("Gold ที่ใช้ต้องอยู่ระหว่าง 0–100,000,000")
            data.sync_items_with_custom()
            for material_key in recipe:
                material = data.ITEMS.get(material_key)
                if not isinstance(material, dict) or str(material.get("type") or material.get("category") or "").casefold() != "material":
                    raise ValueError(f"ไม่พบวัตถุดิบ `{material_key}` ตรวจรหัสจากคลังไอเทมก่อนครับ")
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                raise TypeError("custom item store is not a dictionary")
            weapon = custom_items.get(self.panel.weapon_key)
            if not isinstance(weapon, dict) or str(weapon.get("type") or weapon.get("category") or "").casefold() != "weapon":
                raise ValueError("ไม่พบอาวุธสร้างเองนี้แล้ว กรุณาปิดแผงแล้วเปิดใหม่")
            weapon["crafting_recipe"] = recipe
            weapon["crafting_gold_cost"] = gold_cost
            data.save_custom_items(custom_items)
            data.ITEMS[self.panel.weapon_key] = dict(weapon)
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        except Exception:
            log.exception("Could not save weapon crafting recipe for %s", self.panel.weapon_key)
            return await interaction.response.send_message("❌ บันทึกสูตรคราฟต์ไม่สำเร็จ กรุณาลองใหม่ครับ", ephemeral=True)

        label = str(weapon.get("label") or weapon.get("name") or self.panel.weapon_key)
        rows = []
        for key, amount in recipe.items():
            info = data.ITEMS.get(key, {})
            material_name = info.get("label", key) if isinstance(info, dict) else key
            rows.append(f"• **{material_name}** (`{key}`) ×{amount:,}")
        embed = discord.Embed(
            title="⚒️ บันทึกสูตรคราฟต์แล้ว",
            description=f"**{label}**\n" + ("\n".join(rows) if rows else "ไม่ใช้วัตถุดิบ") + f"\n\n💰 ค่าใช้จ่าย: **{gold_cost:,} Gold**",
            color=discord.Color.from_rgb(73, 156, 117),
        )
        embed.set_footer(text="ผู้เล่นดูสูตรและคราฟต์ได้ด้วย /weapon_craft")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class WeaponRecipeSelect(discord.ui.Select):
    def __init__(self, panel: "WeaponRecipePanelView", weapons: dict[str, dict]):
        self.panel = panel
        options = []
        for key, item in list(weapons.items())[:25]:
            label = str(item.get("label") or item.get("name") or key)
            options.append(discord.SelectOption(label=label[:100], value=key[:100], description=f"รหัส: {key}"[:100]))
        super().__init__(placeholder="① เลือกอาวุธที่ต้องการกำหนดสูตร…", options=options, min_values=1, max_values=1)

    async def callback(self, interaction: discord.Interaction):
        self.panel.weapon_key = self.values[0]
        self.panel.configure_button.disabled = False
        item = _custom_weapon_items().get(self.panel.weapon_key, {})
        label = str(item.get("label") or item.get("name") or self.panel.weapon_key)
        embed = discord.Embed(
            title="🧰 ตั้งสูตรคราฟต์อาวุธ",
            description=f"เลือกอาวุธแล้ว: **{label}**\nกดปุ่มตั้งสูตร จากนั้นใส่รหัสวัตถุดิบและจำนวนที่ต้องใช้",
            color=discord.Color.from_rgb(87, 103, 190),
        )
        embed.add_field(name="รูปแบบวัตถุดิบ", value="`iron_ore:5, wolf_fang:2`\nใส่ได้หลายชนิด คั่นด้วยเครื่องหมายจุลภาค", inline=False)
        embed.add_field(name="ลบสูตรเดิม", value="เว้นช่องวัตถุดิบและตั้ง Gold เป็น 0 เพื่อเอาสูตรออก", inline=False)
        await interaction.response.edit_message(embed=embed, view=self.panel)


class WeaponRecipePanelView(discord.ui.View):
    def __init__(self, owner_id: int, weapons: dict[str, dict]):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.weapon_key: Optional[str] = None
        self.add_item(WeaponRecipeSelect(self, weapons))
        self.configure_button.disabled = True

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 แผงนี้ใช้ได้เฉพาะผู้ดูแลที่เปิดใช้งานครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="② ตั้งสูตร", style=discord.ButtonStyle.success, emoji="⚒️", row=1)
    async def configure_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.weapon_key:
            return await interaction.response.send_message("เลือกอาวุธก่อนครับ", ephemeral=True)
        await interaction.response.send_modal(WeaponRecipeModal(self))

    @discord.ui.button(label="ปิดแผง", style=discord.ButtonStyle.secondary, emoji="✖️", row=1)
    async def close_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="ปิดแผงสูตรคราฟต์แล้วครับ", embed=None, view=None)


class WeaponCraftConfirmView(discord.ui.View):
    def __init__(self, cog: "WeaponCreatorCog", owner_id: int, weapon_key: str):
        super().__init__(timeout=180)
        self.cog = cog
        self.owner_id = owner_id
        self.weapon_key = weapon_key

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("เมนูคราฟต์นี้เป็นของผู้ที่เปิดเท่านั้นครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="ยืนยันคราฟต์", style=discord.ButtonStyle.success, emoji="⚒️")
    async def craft_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        ok, message = await self.cog._craft_weapon(interaction.user.id, self.weapon_key)
        await interaction.response.send_message(message, ephemeral=True)
        if ok:
            button.disabled = True
            try:
                await interaction.message.edit(view=self)
            except discord.HTTPException:
                log.debug("Could not disable completed weapon crafting button")


def _remove_weapon_image(image_ref: object) -> None:
    if not isinstance(image_ref, str) or not image_ref.strip():
        return
    try:
        base = WEAPON_IMAGE_DIR.resolve()
        path = Path(image_ref).resolve()
        if path.is_file() and base in path.parents:
            path.unlink(missing_ok=True)
    except (OSError, RuntimeError, ValueError):
        log.exception("Could not remove custom weapon image")


def _weapon_skill_lines(skills: list[dict]) -> str:
    if not skills:
        return "ยังไม่มีสกิล · เพิ่มได้ด้วย `/weapon_skill_add`"
    lines = []
    for index, skill in enumerate(skills, 1):
        if str(skill.get("type", "damage")).lower() == "buff":
            stat = str(skill.get("stat", "atk")).upper()
            turns = max(1, min(20, int(skill.get("duration_turns", 3))))
            cooldown = max(0, min(20, int(skill.get("cooldown_turns", 2))))
            effect = f"บัพตัวเอง {stat} +{max(1, int(skill.get('amount', 1)))} · {turns} เทิร์น · CD {cooldown} เทิร์น"
        else:
            effect = f"พลัง ×{float(skill.get('multiplier', 1.5)):g} · คริเพิ่ม {int(skill.get('crit_chance_bonus', 0))}%"
            if skill.get("status_id"):
                effect += f" · ติด `{skill['status_id']}` {int(skill.get('status_chance', 100))}%"
        lines.append(
            f"**{index}. {skill.get('name', 'สกิลอาวุธ')}** — {skill.get('description', 'สกิลพิเศษ')}\n"
            f"{effect} · MP {int(skill.get('mp_cost', 0))}"
        )
    return "\n".join(lines)[:1000]


@dataclass
class WeaponDraft:
    name: str = ""
    category: str = ""
    atk_bonus: int = 10
    attack_cooldown_seconds: float = 3.0
    price: int = 200
    description: str = ""
    image_url: Optional[str] = None
    image_file: Optional[str] = None
    skill_name: str = ""
    skill_desc: str = ""
    skill_multiplier: float = 1.5
    skill_mp_cost: int = 10
    skill_crit_bonus: int = 0
    skill_type: str = "damage"
    skill_buff_stat: str = "atk"
    skill_buff_amount: int = 10
    skill_buff_turns: int = 3
    skill_buff_cooldown_turns: int = 2


def _draft_skill(draft: WeaponDraft) -> Optional[dict]:
    if not draft.skill_name.strip():
        return None
    skill = {
        "name": draft.skill_name.strip(),
        "description": draft.skill_desc.strip() or f"สกิลพิเศษของ {draft.name}",
        "mp_cost": int(draft.skill_mp_cost),
        "type": draft.skill_type,
    }
    if draft.skill_type == "buff":
        skill.update({
            "stat": draft.skill_buff_stat,
            "amount": int(draft.skill_buff_amount),
            "duration_turns": int(draft.skill_buff_turns),
            "cooldown_turns": int(draft.skill_buff_cooldown_turns),
        })
    else:
        skill.update({"multiplier": float(draft.skill_multiplier), "crit_chance_bonus": int(draft.skill_crit_bonus)})
    return skill


def _build_weapon_preview(draft: WeaponDraft, *, saved: bool = False):
    title = "✅ สร้างอาวุธสำเร็จ" if saved else "🛠️ แผงสร้างอาวุธ"
    embed = discord.Embed(
        title=title,
        description=(
            f"## {discord.utils.escape_markdown(draft.name or 'ยังไม่ได้ตั้งชื่อ')}\n"
            f"{discord.utils.escape_markdown(draft.description or 'เพิ่มคำอธิบายอาวุธได้จากปุ่มข้อมูล')}\n\n"
            "กรอกข้อมูลทีละส่วน ตรวจสอบตัวอย่าง แล้วกด **บันทึกอาวุธ**"
            if not saved else f"## {discord.utils.escape_markdown(draft.name)}\n{discord.utils.escape_markdown(draft.description or 'ไม่มีคำอธิบาย')}"
        ),
        color=discord.Color.from_rgb(103, 80, 164),
    )
    embed.set_author(name="คลังอาวุธ  ·  WEAPON WORKSHOP")
    category = draft.category or "ยังไม่ได้เลือก"
    favorite_classes = [
        info.get("label", key)
        for key, info in data.CLASSES.items()
        if draft.category and draft.category in info.get("fav_weapons", [])
    ]
    embed.add_field(
        name="⚔️ คุณสมบัติอาวุธ",
        value=f"**หมวด:** {category}\n**โบนัส ATK:** +{int(draft.atk_bonus)}\n**คลาสถนัด:** {', '.join(favorite_classes) if favorite_classes else 'ทุกคลาส'}",
        inline=True,
    )
    embed.add_field(
        name="🪙 ราคาและสถานะ",
        value=(
            f"**ราคา:** {int(draft.price):,} Gold\n"
            f"**คูลดาวน์ตี:** {float(draft.attack_cooldown_seconds):g} วินาที\n"
            f"**สถานะ:** {'วางขายใน Blacksmith' if draft.price > 0 else 'ยังไม่วางขาย'}"
        ),
        inline=True,
    )
    skill = _draft_skill(draft)
    embed.add_field(
        name="✨ สกิลเริ่มต้น",
        value=(
            (
                f"**{skill['name']}** — {skill['description']}\n"
                + (
                    f"บัพตัวเอง {skill['stat'].upper()} +{skill['amount']} · {skill['duration_turns']} เทิร์น · คูลดาวน์ {skill['cooldown_turns']} เทิร์น · MP {skill['mp_cost']}"
                    if skill.get("type") == "buff"
                    else f"พลัง ×{skill['multiplier']:g} · MP {skill['mp_cost']} · คริเพิ่ม {skill['crit_chance_bonus']}%"
                )
            )
            if skill else "ยังไม่มีสกิล · ตั้งสกิลแรกได้จากปุ่ม **เพิ่มสกิล**"
        )[:1024],
        inline=False,
    )
    embed.add_field(
        name="🖼️ รูปภาพ",
        value="แนบไฟล์แล้ว" if draft.image_file else ("ตั้งค่าลิงก์แล้ว" if draft.image_url else "ยังไม่ได้เพิ่มรูป"),
        inline=False,
    )
    embed.set_footer(text="บันทึกแล้วเพิ่มสกิลอื่นได้ภายหลังด้วย /weapon_skill_add · แผงนี้เห็นเฉพาะผู้ดูแล")
    file, attachment_url = _local_image_payload(draft.image_file)
    shown_url = attachment_url or _valid_image_url(draft.image_url)
    if shown_url:
        embed.set_thumbnail(url=shown_url)
    return embed, file


class WeaponBasicModal(discord.ui.Modal, title="📋 ข้อมูลอาวุธ"):
    def __init__(self, panel: "WeaponCreatorPanel"):
        super().__init__()
        self.panel = panel
        draft = panel.draft
        self.name_input = discord.ui.TextInput(label="ชื่ออาวุธ", default=draft.name or None, max_length=60)
        self.atk_input = discord.ui.TextInput(label="โบนัส ATK (0 ขึ้นไป)", default=str(draft.atk_bonus), max_length=7)
        self.price_input = discord.ui.TextInput(label="ราคา Gold (0 = ยังไม่วางขาย)", default=str(draft.price), max_length=10)
        self.desc_input = discord.ui.TextInput(label="คำอธิบาย", default=draft.description or None, required=False, style=discord.TextStyle.paragraph, max_length=500)
        self.cooldown_input = discord.ui.TextInput(
            label="คูลดาวน์โจมตี (วินาที 0.1–60)",
            default=f"{draft.attack_cooldown_seconds:g}",
            max_length=5,
        )
        for field in (self.name_input, self.atk_input, self.price_input, self.desc_input, self.cooldown_input):
            self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.name_input.value.strip()
        try:
            atk = int(self.atk_input.value.replace(",", "").strip())
            price = int(self.price_input.value.replace(",", "").strip())
            attack_cooldown = float(self.cooldown_input.value.strip())
            if not name:
                raise ValueError("กรุณาใส่ชื่ออาวุธ")
            if atk < 0 or price < 0 or not 0.1 <= attack_cooldown <= 60:
                raise ValueError("โบนัส ATK/ราคาต้องไม่ติดลบ และคูลดาวน์ตีต้องอยู่ระหว่าง 0.1–60 วินาที")
            if atk > 100000 or price > 100000000:
                raise ValueError("ค่า ATK หรือราคาสูงเกินขอบเขตที่กำหนด")
        except ValueError as error:
            message = str(error) if str(error) else "กรุณากรอก ATK และราคาเป็นจำนวนเต็ม"
            await interaction.response.send_message(f"❌ {message}", ephemeral=True)
            return
        self.panel.draft.name = name
        self.panel.draft.atk_bonus = atk
        self.panel.draft.price = price
        self.panel.draft.attack_cooldown_seconds = attack_cooldown
        self.panel.draft.description = self.desc_input.value.strip()
        await self.panel.refresh_from_modal(interaction, "อัปเดตข้อมูลอาวุธแล้ว")


class WeaponSkillModal(discord.ui.Modal, title="✨ สกิลอาวุธ"):
    def __init__(self, panel: "WeaponCreatorPanel", skill_type: str = "damage"):
        super().__init__()
        self.panel = panel
        self.skill_type = skill_type
        draft = panel.draft
        self.name_input = discord.ui.TextInput(label="ชื่อสกิล", default=draft.skill_name or None, max_length=60)
        self.desc_input = discord.ui.TextInput(label="ข้อความ/คำอธิบายสกิล", default=draft.skill_desc or None, required=False, max_length=300)
        self.add_item(self.name_input)
        self.add_item(self.desc_input)
        if skill_type.startswith("buff"):
            self.buff_stat = skill_type.split(":", 1)[1] if ":" in skill_type else draft.skill_buff_stat
            self.amount_input = discord.ui.TextInput(
                label="จำนวนบัพ (1 ถึง 1000)", default=str(draft.skill_buff_amount), max_length=4,
            )
            self.turns_input = discord.ui.TextInput(
                label="ระยะเวลาบัพเป็นเทิร์น (1 ถึง 20)", default=str(draft.skill_buff_turns), max_length=2,
            )
            self.cooldown_input = discord.ui.TextInput(
                label="คูลดาวน์เป็นเทิร์น (0 ถึง 20)", default=str(draft.skill_buff_cooldown_turns), max_length=2,
            )
            for field in (self.amount_input, self.turns_input, self.cooldown_input):
                self.add_item(field)
        else:
            self.multiplier_input = discord.ui.TextInput(label="ตัวคูณพลัง (0.1 ถึง 10)", default=str(draft.skill_multiplier), max_length=5)
            self.mp_input = discord.ui.TextInput(label="MP ที่ใช้ (0 ถึง 100)", default=str(draft.skill_mp_cost), max_length=3)
            self.crit_input = discord.ui.TextInput(label="โอกาสคริเพิ่ม % (0 ถึง 100)", default=str(draft.skill_crit_bonus), max_length=3)
            for field in (self.multiplier_input, self.mp_input, self.crit_input):
                self.add_item(field)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            if not self.name_input.value.strip():
                raise ValueError("กรุณาใส่ชื่อสกิล")
            if self.skill_type.startswith("buff"):
                stat = str(getattr(self, "buff_stat", "atk")).lower()
                amount = int(self.amount_input.value.strip())
                turns = int(self.turns_input.value.strip())
                cooldown = int(self.cooldown_input.value.strip())
                if stat not in {"atk", "def", "spd", "ref"} or not 1 <= amount <= 1000 or not 1 <= turns <= 20 or not 0 <= cooldown <= 20:
                    raise ValueError("จำนวนบัพต้องเป็น 1–1000, ระยะเวลา 1–20 เทิร์น และคูลดาวน์ 0–20 เทิร์น")
                mp = 10
            else:
                mp = int(self.mp_input.value.strip())
                multiplier = float(self.multiplier_input.value.strip())
                crit = int(self.crit_input.value.strip())
                if not 0 <= mp <= 100 or not 0.1 <= multiplier <= 10 or not 0 <= crit <= 100:
                    raise ValueError("MP 0–100, ตัวคูณ 0.1–10 และโอกาสคริต้องอยู่ที่ 0–100")
        except ValueError as error:
            message = str(error) if str(error) else "กรุณากรอกตัวเลขของสกิลให้ถูกต้อง"
            await interaction.response.send_message(f"❌ {message}", ephemeral=True)
            return
        draft = self.panel.draft
        draft.skill_name = self.name_input.value.strip()
        draft.skill_desc = self.desc_input.value.strip()
        draft.skill_mp_cost = mp
        draft.skill_type = "buff" if self.skill_type.startswith("buff") else "damage"
        if draft.skill_type == "buff":
            draft.skill_buff_stat = stat
            draft.skill_buff_amount = amount
            draft.skill_buff_turns = turns
            draft.skill_buff_cooldown_turns = cooldown
            draft.skill_crit_bonus = 0
        else:
            draft.skill_multiplier = multiplier
            draft.skill_crit_bonus = crit
        await self.panel.refresh_from_modal(interaction, "บันทึกสกิลเริ่มต้นแล้ว")


class WeaponSkillTypeSelect(discord.ui.Select):
    def __init__(self, panel: "WeaponCreatorPanel", owner_id: int):
        self.panel = panel
        self.owner_id = owner_id
        super().__init__(
            placeholder="เลือกชนิดสกิล",
            min_values=1,
            max_values=1,
            options=[
                discord.SelectOption(label="สกิลโจมตี", value="damage", description="ทำดาเมจและตั้งโอกาสคริติคอล"),
                discord.SelectOption(label="บัพ ATK", value="buff:atk", description="เพิ่มพลังโจมตี"),
                discord.SelectOption(label="บัพ DEF", value="buff:def", description="เพิ่มพลังป้องกัน"),
                discord.SelectOption(label="บัพ SPD", value="buff:spd", description="เพิ่มความเร็ว"),
                discord.SelectOption(label="บัพ REF", value="buff:ref", description="เพิ่มการหลบหลีก"),
            ],
        )

    async def callback(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("แผงนี้เป็นของผู้สร้างอาวุธคนนี้ครับ", ephemeral=True)
            return
        self.view.stop()
        await interaction.response.send_modal(WeaponSkillModal(self.panel, self.values[0]))


class WeaponSkillTypeView(discord.ui.View):
    def __init__(self, panel: "WeaponCreatorPanel", owner_id: int):
        super().__init__(timeout=60)
        self.add_item(WeaponSkillTypeSelect(panel, owner_id))


class WeaponImageModal(discord.ui.Modal, title="🖼️ ลิงก์รูปอาวุธ"):
    def __init__(self, panel: "WeaponCreatorPanel"):
        super().__init__()
        self.panel = panel
        self.url_input = discord.ui.TextInput(label="URL รูปภาพ (http:// หรือ https://)", default=panel.draft.image_url or None, required=False, max_length=1000)
        self.add_item(self.url_input)

    async def on_submit(self, interaction: discord.Interaction):
        value = self.url_input.value.strip()
        if value and not _valid_image_url(value):
            await interaction.response.send_message("❌ ลิงก์รูปต้องเป็น URL เต็มที่ขึ้นต้นด้วย http:// หรือ https:// ครับ", ephemeral=True)
            return
        draft = self.panel.draft
        old_file = draft.image_file
        draft.image_url = value or None
        if value:
            draft.image_file = None
            if old_file:
                try:
                    Path(old_file).unlink(missing_ok=True)
                except OSError:
                    log.exception("Could not remove replaced weapon image")
        await self.panel.refresh_from_modal(interaction, "อัปเดตรูปอาวุธแล้ว")


class WeaponCategorySelect(discord.ui.Select):
    def __init__(self, panel: "WeaponCreatorPanel"):
        options = [
            discord.SelectOption(label=str(category)[:100], value=str(category), default=category == panel.draft.category)
            for category in data.WEAPON_CATEGORIES
        ][:25]
        super().__init__(placeholder="เลือกหมวดอาวุธ", min_values=1, max_values=1, options=options, row=3)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction):
        self.panel.draft.category = self.values[0]
        await self.panel.refresh_component(interaction, "เลือกหมวดอาวุธแล้ว")


class WeaponCreatorPanel(discord.ui.View):
    def __init__(self, owner_id: int, draft: WeaponDraft):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.draft = draft
        self.message: Optional[discord.WebhookMessage] = None
        self.saved = False
        self.add_item(WeaponCategorySelect(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("แผงนี้เป็นของผู้ดูแลที่เปิดใช้งานครับ", ephemeral=True)
            return False
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return False
        return True

    async def on_timeout(self):
        if not self.saved and self.draft.image_file:
            try:
                Path(self.draft.image_file).unlink(missing_ok=True)
            except OSError:
                log.exception("Could not remove unused weapon image after panel timeout")
        if self.message:
            for child in self.children:
                child.disabled = True
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                log.debug("Timed out weapon panel is no longer editable")

    async def refresh_component(self, interaction: discord.Interaction, notice: str):
        embed, file = _build_weapon_preview(self.draft)
        await interaction.response.edit_message(embed=embed, view=self, attachments=[file] if file else [])

    async def refresh_from_modal(self, interaction: discord.Interaction, notice: str):
        embed, file = _build_weapon_preview(self.draft)
        await interaction.response.defer(ephemeral=True, thinking=True)
        if self.message:
            await self.message.edit(embed=embed, view=self, attachments=[file] if file else [])
        await interaction.followup.send(f"✅ {notice}", ephemeral=True)

    @discord.ui.button(label="ข้อมูลอาวุธ", emoji="📋", style=discord.ButtonStyle.primary, row=0)
    async def basic(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WeaponBasicModal(self))

    @discord.ui.button(label="เพิ่มสกิล", emoji="✨", style=discord.ButtonStyle.primary, row=1)
    async def skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            "เลือกชนิดสกิลที่ต้องการสร้างครับ",
            view=WeaponSkillTypeView(self, interaction.user.id),
            ephemeral=True,
        )

    @discord.ui.button(label="ตั้งรูปลิงก์", emoji="🖼️", style=discord.ButtonStyle.secondary, row=1)
    async def image(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(WeaponImageModal(self))

    @discord.ui.button(label="บันทึกอาวุธ", emoji="✅", style=discord.ButtonStyle.success, row=2)
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        draft = self.draft
        if not draft.name.strip() or draft.category not in data.WEAPON_CATEGORIES:
            await interaction.response.send_message("กรอกชื่อและเลือกหมวดอาวุธก่อนบันทึกครับ", ephemeral=True)
            return
        data.sync_items_with_custom()
        if any(str(key).casefold() == draft.name.casefold() for key in data.ITEMS):
            await interaction.response.send_message("มีไอเทมชื่อนี้อยู่แล้ว กรุณาเปลี่ยนชื่อก่อนบันทึกครับ", ephemeral=True)
            return
        description = draft.description.strip() or f"อาวุธหมวด {draft.category}"
        skill = _draft_skill(draft)
        item = {
            "name": draft.name,
            "label": f"{draft.name} ({draft.category})",
            "type": "weapon",
            "category": "weapon",
            "weapon_type": draft.category,
            "price": int(draft.price),
            "buy_price": int(draft.price),
            "sell_price": 0,
            "atk_bonus": int(draft.atk_bonus),
            "attack_cooldown_seconds": float(draft.attack_cooldown_seconds),
            "desc": description,
            "description": description,
            "image_url": draft.image_url or "",
            "image": draft.image_url,
            "image_file": draft.image_file,
            "weapon_skill": skill,
            "weapon_skills": [skill] if skill else [],
        }
        try:
            custom_items = data.load_custom_items()
            if not isinstance(custom_items, dict):
                custom_items = {}
            custom_items[draft.name] = item
            data.save_custom_items(custom_items)
            data.ITEMS[draft.name] = item
        except Exception:
            log.exception("Failed saving weapon from creator panel")
            await interaction.response.send_message("บันทึกอาวุธไม่สำเร็จ ลองอีกครั้งครับ", ephemeral=True)
            return

        self.saved = True
        self.stop()
        embed, file = _build_weapon_preview(draft, saved=True)
        embed.add_field(name="✅ พร้อมใช้งาน", value=("บันทึกในคลังไอเทมสร้างเองแล้ว" + (" · วางขายใน Blacksmith แล้ว" if draft.price > 0 else " · ตั้งราคาเพื่อวางขายใน Blacksmith") + "\nเพิ่มสกิลอื่นได้ด้วย `/weapon_skill_add`"), inline=False)
        embed.set_footer(text=f"รหัสไอเทม: {draft.name} · แผงนี้เห็นเฉพาะผู้ดูแล")
        await interaction.response.edit_message(embed=embed, view=None, attachments=[file] if file else [])

    @discord.ui.button(label="ยกเลิก", emoji="✖️", style=discord.ButtonStyle.danger, row=2)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.draft.image_file:
            try:
                Path(self.draft.image_file).unlink(missing_ok=True)
            except OSError:
                log.exception("Could not remove canceled weapon image")
        self.stop()
        await interaction.response.edit_message(content="ยกเลิกการสร้างอาวุธแล้วครับ", embed=None, view=None, attachments=[])


class WeaponDeleteConfirmView(discord.ui.View):
    def __init__(self, owner_id: int, weapon_key: str, weapon_label: str):
        super().__init__(timeout=60)
        self.owner_id = owner_id
        self.weapon_key = weapon_key
        self.weapon_label = weapon_label

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or not _is_admin(interaction.user.id):
            await interaction.response.send_message("ปุ่มยืนยันนี้ใช้ได้เฉพาะผู้ดูแลที่เริ่มคำสั่งครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="ยืนยันลบอาวุธ", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        try:
            custom_items = data.load_custom_items()
        except Exception:
            log.exception("Could not load custom weapons during deletion confirmation")
            await interaction.response.edit_message(content="❌ โหลดคลังอาวุธไม่สำเร็จครับ", embed=None, view=None)
            self.stop()
            return
        if not isinstance(custom_items, dict):
            await interaction.response.edit_message(content="❌ โหลดคลังอาวุธไม่สำเร็จครับ", embed=None, view=None)
            self.stop()
            return
        item = custom_items.get(self.weapon_key)
        if not isinstance(item, dict) or str(item.get("type") or item.get("category") or "").casefold() != "weapon":
            await interaction.response.edit_message(content="❌ ไม่พบอาวุธสร้างเองรายการนี้แล้วครับ", embed=None, view=None)
            self.stop()
            return

        custom_items.pop(self.weapon_key, None)
        try:
            data.save_custom_items(custom_items)
        except Exception:
            log.exception("Could not delete custom weapon %s", self.weapon_key)
            await interaction.response.edit_message(content="❌ ลบอาวุธไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ", embed=None, view=None)
            self.stop()
            return

        data.ITEMS.pop(self.weapon_key, None)
        _remove_weapon_image(item.get("image_file"))
        self.stop()
        await interaction.response.edit_message(
            content=f"✅ ลบอาวุธ **{self.weapon_label}** (`{self.weapon_key}`) แล้วครับ",
            embed=None,
            view=None,
        )

    @discord.ui.button(label="ยกเลิก", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="ยกเลิกการลบอาวุธแล้วครับ", embed=None, view=None)


class WeaponCreatorCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._craft_lock = asyncio.Lock()

    async def _craft_weapon(self, user_id: int, weapon_key: str) -> tuple[bool, str]:
        async with self._craft_lock:
            try:
                data.sync_items_with_custom()
                custom_items = data.load_custom_items()
                item = custom_items.get(weapon_key) if isinstance(custom_items, dict) else None
                if not isinstance(item, dict) or str(item.get("type") or item.get("category") or "").casefold() != "weapon":
                    return False, "ไม่พบอาวุธสร้างเองนี้แล้วครับ"
                recipe = item.get("crafting_recipe")
                if not isinstance(recipe, dict) or not recipe:
                    return False, "อาวุธนี้ยังไม่มีสูตรคราฟต์ครับ"
                player_store = data.load_players()
                uid = str(user_id)
                player = player_store.get(uid)
                if not isinstance(player, dict):
                    return False, "ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ"
                inventory = player.get("inventory")
                if not isinstance(inventory, (dict, list)):
                    inventory = {}
                    player["inventory"] = inventory
                missing = []
                for material_key, required_raw in recipe.items():
                    required = max(1, int(required_raw))
                    if _inventory_amount(inventory, str(material_key)) < required:
                        material = data.ITEMS.get(str(material_key), {})
                        label = material.get("label", material_key) if isinstance(material, dict) else material_key
                        missing.append(f"• {label}: มี {_inventory_amount(inventory, str(material_key))}/{required}")
                if missing:
                    return False, "วัตถุดิบยังไม่ครบครับ:\n" + "\n".join(missing)
                gold_cost = max(0, _safe_int(item.get("crafting_gold_cost", 0)))
                gold = max(0, _safe_int(player.get("gold", 0)))
                if gold < gold_cost:
                    return False, f"Gold ไม่พอครับ ต้องใช้ {gold_cost:,} แต่มี {gold:,} Gold"

                for material_key, required in recipe.items():
                    _consume_inventory(inventory, str(material_key), int(required))
                player["gold"] = gold - gold_cost
                if isinstance(inventory, dict):
                    inventory[weapon_key] = max(0, _safe_int(inventory.get(weapon_key, 0))) + 1
                else:
                    inventory.append({"key": weapon_key, "qty": 1})
                data.save_players(player_store)
                weapon_name = str(item.get("label") or item.get("name") or weapon_key)
                return True, f"✅ คราฟต์ **{weapon_name}** สำเร็จ! เพิ่มเข้ากระเป๋าแล้ว · ใช้ {gold_cost:,} Gold"
            except (TypeError, ValueError):
                log.exception("Invalid weapon crafting data for %s", weapon_key)
                return False, "ข้อมูลสูตรหรือกระเป๋าไม่ถูกต้อง กรุณาแจ้งผู้ดูแลครับ"
            except Exception:
                log.exception("Could not craft weapon %s for player %s", weapon_key, user_id)
                return False, "คราฟต์อาวุธไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ"

    @app_commands.command(name="weapon_recipe_panel", description="ผู้ดูแลเปิดแผงสร้างหรือแก้สูตรคราฟต์อาวุธ")
    @app_commands.guild_only()
    async def weapon_recipe_panel(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        try:
            weapons = _custom_weapon_items()
        except Exception:
            log.exception("Could not load weapons for recipe panel")
            return await interaction.response.send_message("❌ โหลดคลังอาวุธไม่สำเร็จครับ", ephemeral=True)
        if not weapons:
            return await interaction.response.send_message("ยังไม่มีอาวุธสร้างเอง ใช้ `/create_weapon` สร้างก่อนครับ", ephemeral=True)
        view = WeaponRecipePanelView(interaction.user.id, weapons)
        embed = discord.Embed(
            title="⚒️ ห้องสร้างสูตรคราฟต์อาวุธ",
            description=(
                "**① เลือกอาวุธ** จากรายการ　→　**② ตั้งสูตร**　→　**③ บันทึก**\n\n"
                "ใส่รหัสวัตถุดิบและจำนวน เช่น `iron_ore:5, wolf_fang:2`\n"
                "ระบบจะตรวจว่ารหัสนั้นเป็นวัตถุดิบที่มีอยู่จริงก่อนบันทึก"
            ),
            color=discord.Color.from_rgb(87, 103, 190),
        )
        embed.add_field(name="💰 ค่าใช้จ่าย", value="กำหนด Gold เพิ่มได้ หรือใส่ 0", inline=True)
        embed.add_field(name="🧹 ล้างสูตร", value="เว้นวัตถุดิบและใส่ Gold 0", inline=True)
        embed.set_footer(text=f"มีอาวุธให้เลือก {len(weapons)} รายการ · ใช้ได้เฉพาะผู้ดูแล")
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @app_commands.command(name="weapon_craft", description="ดูสูตรและคราฟต์อาวุธด้วยวัตถุดิบในกระเป๋า")
    @app_commands.guild_only()
    @app_commands.describe(weapon_name="เลือกอาวุธที่มีสูตรคราฟต์")
    async def weapon_craft(self, interaction: discord.Interaction, weapon_name: str):
        try:
            data.sync_items_with_custom()
            items = _custom_weapon_items()
        except Exception:
            log.exception("Could not load weapon crafting list")
            return await interaction.response.send_message("❌ โหลดสูตรคราฟต์ไม่สำเร็จครับ", ephemeral=True)
        query = weapon_name.strip().casefold()
        found = next(((key, item) for key, item in items.items() if key.casefold() == query or str(item.get("label") or item.get("name") or key).casefold() == query), None)
        if not found:
            return await interaction.response.send_message("ไม่พบอาวุธนี้ในรายการคราฟต์ครับ", ephemeral=True)
        key, item = found
        recipe = item.get("crafting_recipe")
        if not isinstance(recipe, dict) or not recipe:
            return await interaction.response.send_message("อาวุธนี้ยังไม่มีสูตรคราฟต์ครับ", ephemeral=True)
        player = data.load_players().get(str(interaction.user.id))
        if not isinstance(player, dict):
            return await interaction.response.send_message("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ", ephemeral=True)
        inventory = player.get("inventory", {})
        rows = []
        enough = True
        try:
            for material_key, required_raw in recipe.items():
                required = max(1, int(required_raw))
                amount = _inventory_amount(inventory, str(material_key))
                enough = enough and amount >= required
                material = data.ITEMS.get(str(material_key), {})
                label = material.get("label", material_key) if isinstance(material, dict) else material_key
                icon = "✅" if amount >= required else "▫️"
                rows.append(f"{icon} **{label}** ×{required} · มี `{amount}`")
            gold_cost = max(0, _safe_int(item.get("crafting_gold_cost", 0)))
        except (TypeError, ValueError):
            log.exception("Invalid crafting recipe for %s", key)
            return await interaction.response.send_message("สูตรคราฟต์นี้มีข้อมูลไม่ถูกต้อง แจ้งผู้ดูแลให้แก้สูตรครับ", ephemeral=True)
        gold = max(0, _safe_int(player.get("gold", 0)))
        enough = enough and gold >= gold_cost
        embed = discord.Embed(
            title=f"⚒️ สูตรคราฟต์ · {item.get('label') or item.get('name') or key}",
            description="\n".join(rows) + f"\n\n💰 Gold: ต้องใช้ **{gold_cost:,}** · คุณมี **{gold:,}**",
            color=discord.Color.green() if enough else discord.Color.orange(),
        )
        embed.set_footer(text="กดปุ่มยืนยันเพื่อใช้วัตถุดิบและรับอาวุธ 1 ชิ้น" if enough else "วัตถุดิบหรือ Gold ยังไม่ครบ")
        view = WeaponCraftConfirmView(self, interaction.user.id, key) if enough else None
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    @weapon_craft.autocomplete("weapon_name")
    async def weapon_craft_autocomplete(self, interaction: discord.Interaction, current: str):
        try:
            items = _custom_weapon_items()
        except Exception:
            log.exception("Could not autocomplete craftable weapons")
            return []
        query = current.casefold().strip()
        choices = []
        for key, item in items.items():
            if not isinstance(item.get("crafting_recipe"), dict) or not item["crafting_recipe"]:
                continue
            label = str(item.get("label") or item.get("name") or key)
            if query and query not in key.casefold() and query not in label.casefold():
                continue
            choices.append(app_commands.Choice(name=label[:100], value=key[:100]))
            if len(choices) == 25:
                break
        return choices

    @app_commands.command(
        name="create_weapon",
        description="เปิดแผงสร้างอาวุธแบบมีตัวอย่างก่อนบันทึก",
    )
    @app_commands.guild_only()
    @app_commands.describe(
        image_file="แนบรูป PNG/JPG/WEBP/GIF ไม่เกิน 8 MB (ไม่บังคับ)",
        image_url="ลิงก์รูป https://... (ไม่บังคับ)",
    )
    async def create_weapon(
        self,
        interaction: discord.Interaction,
        image_file: Optional[discord.Attachment] = None,
        image_url: Optional[app_commands.Range[str, 1, 1000]] = None,
    ):
        await interaction.response.defer(ephemeral=True, thinking=True)
        draft = WeaponDraft()
        try:
            allowed = await asyncio.wait_for(asyncio.to_thread(_is_admin, interaction.user.id), timeout=8)
            if not allowed:
                await interaction.edit_original_response(
                    content="🔒 คำสั่งสร้างอาวุธใช้ได้เฉพาะผู้ดูแลที่ได้รับสิทธิ์ครับ",
                    embed=None,
                    view=None,
                    attachments=[],
                )
                return

            if image_file is not None:
                draft.image_file = await asyncio.wait_for(_save_attachment(image_file), timeout=20)
            elif image_url:
                draft.image_url = _valid_image_url(image_url)
                if not draft.image_url:
                    await interaction.edit_original_response(
                        content="❌ ลิงก์รูปต้องเป็น URL เต็มที่ขึ้นต้นด้วย http:// หรือ https:// ครับ",
                        embed=None,
                        view=None,
                        attachments=[],
                    )
                    return

            view = WeaponCreatorPanel(interaction.user.id, draft)
            embed, file = _build_weapon_preview(draft)
            view.message = await interaction.edit_original_response(
                embed=embed,
                view=view,
                attachments=[file] if file else [],
            )
        except ValueError as error:
            await interaction.edit_original_response(
                content=f"❌ {error}", embed=None, view=None, attachments=[]
            )
        except asyncio.TimeoutError:
            log.exception("Timed out while preparing weapon creator panel")
            if draft.image_file:
                try:
                    Path(draft.image_file).unlink(missing_ok=True)
                except OSError:
                    log.exception("Could not remove unused weapon image after timeout")
            await interaction.edit_original_response(
                content="เปิดแผงสร้างอาวุธไม่สำเร็จ เพราะโหลดข้อมูลนานเกินไป ลองใหม่ครับ",
                embed=None,
                view=None,
                attachments=[],
            )
        except Exception:
            log.exception("Could not open weapon creator panel")
            if draft.image_file:
                try:
                    Path(draft.image_file).unlink(missing_ok=True)
                except OSError:
                    log.exception("Could not remove unused weapon image")
            await interaction.edit_original_response(
                content="เปิดแผงสร้างอาวุธไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ",
                embed=None,
                view=None,
                attachments=[],
            )

    @app_commands.command(name="weapon_attack_status", description="ตั้งสถานะที่มีโอกาสติดเมื่ออาวุธโจมตีปกติโดน")
    @app_commands.guild_only()
    @app_commands.describe(
        weapon_name="ชื่ออาวุธที่สร้างไว้",
        status_id="รหัสสถานะจาก /status_list (เว้นว่างเพื่อลบสถานะจากการโจมตีปกติ)",
        chance="โอกาสติดสถานะ 0–100 เปอร์เซ็นต์",
        duration_turns="จำนวนเทิร์น (0 ใช้ระยะเวลาของสถานะ)",
    )
    async def weapon_attack_status(
        self,
        interaction: discord.Interaction,
        weapon_name: app_commands.Range[str, 1, 100],
        status_id: Optional[str] = None,
        chance: app_commands.Range[int, 0, 100] = 100,
        duration_turns: app_commands.Range[int, 0, 20] = 0,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        data.sync_items_with_custom()
        query = weapon_name.strip().casefold()
        key = next((k for k, item in data.ITEMS.items() if isinstance(item, dict)
                    and str(item.get("type") or item.get("category") or "").casefold() == "weapon"
                    and (str(k).casefold() == query or str(item.get("label", k)).casefold() == query)), None)
        if key is None:
            await interaction.response.send_message("ไม่พบอาวุธนี้ครับ", ephemeral=True)
            return
        item = dict(data.ITEMS[key])
        if status_id:
            status_key = status_id.strip().casefold()
            definitions = data._load_json("combat_statuses", {})
            if not isinstance(definitions, dict) or status_key not in definitions:
                await interaction.response.send_message("ไม่พบสถานะ ใช้ `/status_list` ดูรหัสก่อนครับ", ephemeral=True)
                return
            item.update({"attack_status_id": status_key, "attack_status_chance": int(chance),
                         "attack_status_turns": int(duration_turns)})
            message = f"✅ ตั้งให้การโจมตีปกติของ **{item.get('label', key)}** มีโอกาสติดสถานะ **{definitions[status_key].get('name', status_key)}** {chance}% · {duration_turns or definitions[status_key].get('duration_turns', 1)} เทิร์นแล้วครับ"
        else:
            for field in ("attack_status_id", "attack_status_chance", "attack_status_turns"):
                item.pop(field, None)
            message = f"✅ ลบสถานะจากการโจมตีปกติของ **{item.get('label', key)}** แล้วครับ"
        custom_items = data.load_custom_items()
        if not isinstance(custom_items, dict):
            custom_items = {}
        custom_items[key] = item
        data.save_custom_items(custom_items)
        data.ITEMS[key] = item
        await interaction.response.send_message(message, ephemeral=True)

    @weapon_attack_status.autocomplete("weapon_name")
    async def weapon_attack_status_weapon_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        data.sync_items_with_custom()
        needle = current.strip().casefold()
        return [app_commands.Choice(name=str(item.get("label", key))[:100], value=str(key)[:100])
                for key, item in data.ITEMS.items() if isinstance(item, dict)
                and str(item.get("type") or item.get("category") or "").casefold() == "weapon"
                and (not needle or needle in str(key).casefold() or needle in str(item.get("label", "")).casefold())][:25]

    @weapon_attack_status.autocomplete("status_id")
    async def weapon_attack_status_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        definitions = data._load_json("combat_statuses", {})
        if not isinstance(definitions, dict):
            return []
        needle = current.strip().casefold()
        return [app_commands.Choice(name=f"{value.get('name', key)} ({key})"[:100], value=str(key)[:32])
                for key, value in definitions.items() if isinstance(value, dict)
                and (not needle or needle in str(key).casefold() or needle in str(value.get("name", "")).casefold())][:25]
    @app_commands.command(name="weapon_skill_add", description="เพิ่มสกิลให้กับอาวุธที่สร้างไว้ (เพิ่มได้หลายสกิล)")
    @app_commands.guild_only()
    @app_commands.describe(
        weapon_name="เลือกอาวุธจากรายการ",
        skill_name="ชื่อสกิล",
        description="อธิบายผลของสกิลให้ผู้เล่นเข้าใจ",
        skill_type="เลือกสกิลโจมตีหรือสกิลบัพตัวเอง",
        multiplier="ตัวคูณพลังโจมตีของสกิล",
        mp_cost="จำนวน MP ที่ใช้",
        crit_bonus="โอกาสติดคริเพิ่มเป็นเปอร์เซ็นต์",
        buff_stat="ค่าสเตตัสที่จะเพิ่มสำหรับสกิลบัพ",
        buff_amount="จำนวนสเตตัสที่เพิ่มสำหรับสกิลบัพ",
        buff_turns="ระยะเวลาที่บัพมีผลเป็นเทิร์น (1-20)",
        cooldown_turns="คูลดาวน์สกิลบัพเป็นเทิร์น (0-20)",
        status_id="รหัสสถานะที่จะติดเป้าหมายเมื่อสกิลโจมตีโดน",
        status_chance="โอกาสติดสถานะเป็นเปอร์เซ็นต์",
        status_turns="ระยะเวลาสถานะที่ทับค่าปกติ (0 = ใช้ค่าที่ตั้งไว้กับสถานะ)",
    )
    @app_commands.choices(
        skill_type=[
            app_commands.Choice(name="สกิลโจมตี", value="damage"),
            app_commands.Choice(name="บัพตัวเอง", value="buff"),
        ],
        buff_stat=[
            app_commands.Choice(name="ATK", value="atk"),
            app_commands.Choice(name="DEF", value="def"),
            app_commands.Choice(name="SPD", value="spd"),
            app_commands.Choice(name="REF", value="ref"),
        ],
    )
    async def weapon_skill_add(
        self,
        interaction: discord.Interaction,
        weapon_name: app_commands.Range[str, 1, 100],
        skill_name: app_commands.Range[str, 1, 60],
        description: Optional[app_commands.Range[str, 1, 300]] = None,
        skill_type: str = "damage",
        multiplier: app_commands.Range[float, 0.1, 10.0] = 1.5,
        mp_cost: app_commands.Range[int, 0, 100] = 10,
        crit_bonus: app_commands.Range[int, 0, 100] = 0,
        buff_stat: str = "atk",
        buff_amount: app_commands.Range[int, 1, 1000] = 10,
        buff_turns: app_commands.Range[int, 1, 20] = 3,
        cooldown_turns: app_commands.Range[int, 0, 20] = 2,
        status_id: Optional[str] = None,
        status_chance: app_commands.Range[int, 0, 100] = 100,
        status_turns: app_commands.Range[int, 0, 20] = 0,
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
            "mp_cost": int(mp_cost),
            "type": skill_type,
        }
        if status_id and skill_type != "damage":
            await interaction.response.send_message("สกิลบัพใช้สถานะโจมตีไม่ได้ครับ เลือกชนิดสกิลโจมตีก่อน", ephemeral=True)
            return
        if status_id and skill_type == "damage":
            clean_status_id = status_id.strip().casefold()
            status_definitions = data._load_json("combat_statuses", {})
            if not isinstance(status_definitions, dict) or clean_status_id not in status_definitions:
                await interaction.response.send_message("ไม่พบสถานะนี้ครับ ใช้ `/status_list` ดูรหัสสถานะ", ephemeral=True)
                return
            skill.update({
                "status_id": clean_status_id,
                "status_chance": int(status_chance),
                "status_turns": int(status_turns),
            })
        if skill_type == "buff":
            if buff_stat not in {"atk", "def", "spd", "ref"}:
                await interaction.response.send_message("เลือกค่าสเตตัสบัพไม่ถูกต้องครับ", ephemeral=True)
                return
            skill.update({
                "stat": buff_stat,
                "amount": int(buff_amount),
                "duration_turns": int(buff_turns),
                "cooldown_turns": int(cooldown_turns),
            })
        else:
            skill.update({"multiplier": float(multiplier), "crit_chance_bonus": int(crit_bonus)})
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
            value=(
                f"บัพตัวเอง {skill['stat'].upper()} +{skill['amount']} · {skill['duration_turns']} เทิร์น · คูลดาวน์ {skill['cooldown_turns']} เทิร์น · ใช้ MP {skill['mp_cost']}"
                if skill_type == "buff"
                else f"พลัง ×{skill['multiplier']:g} · ใช้ MP {skill['mp_cost']} · โอกาสคริเพิ่ม {skill['crit_chance_bonus']}%"
                + (f" · ติดสถานะ `{skill['status_id']}` {skill['status_chance']}%" if skill.get("status_id") else "")
            ),
            inline=False,
        )
        embed.add_field(name=f"สกิลบนอาวุธ · {len(skills)}/25", value=_weapon_skill_lines(skills), inline=False)
        embed.set_footer(text="ผู้เล่นจะเลือกสกิลอาวุธจากเมนูในฉากต่อสู้")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @weapon_skill_add.autocomplete("status_id")
    async def weapon_status_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        definitions = data._load_json("combat_statuses", {})
        if not isinstance(definitions, dict):
            return []
        needle = current.strip().casefold()
        return [
            app_commands.Choice(name=f"{value.get('name', key)} ({key})"[:100], value=str(key)[:100])
            for key, value in definitions.items()
            if isinstance(value, dict) and (not needle or needle in str(key).casefold() or needle in str(value.get("name", "")).casefold())
        ][:25]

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

    @app_commands.command(name="weapon_list", description="ดูรายการอาวุธที่ผู้ดูแลสร้างไว้")
    @app_commands.guild_only()
    @app_commands.describe(search="(ไม่บังคับ) ค้นหาชื่อหรือรหัสอาวุธ")
    async def weapon_list(
        self,
        interaction: discord.Interaction,
        search: Optional[app_commands.Range[str, 1, 100]] = None,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลที่ได้รับสิทธิ์ครับ", ephemeral=True)
            return
        try:
            items = _custom_weapon_items()
        except Exception:
            log.exception("Could not load custom weapon list")
            await interaction.response.send_message("❌ โหลดรายการอาวุธไม่สำเร็จครับ", ephemeral=True)
            return

        needle = (search or "").strip().casefold()
        results = [
            (key, item) for key, item in items.items()
            if not needle
            or needle in key.casefold()
            or needle in str(item.get("label", key)).casefold()
        ]
        results.sort(key=lambda pair: str(pair[1].get("label", pair[0])).casefold())
        if not results:
            await interaction.response.send_message("📭 ไม่พบอาวุธสร้างเองที่ตรงกับคำค้นหาครับ", ephemeral=True)
            return

        embed = discord.Embed(
            title="🗡️ รายการอาวุธที่สร้างไว้",
            description=f"พบ **{len(results)}** รายการ" + (f" สำหรับ `{search.strip()}`" if search and search.strip() else ""),
            color=discord.Color.from_rgb(103, 80, 164),
        )
        for key, item in results[:25]:
            label = str(item.get("label", key))[:100]
            try:
                atk = int(item.get("atk_bonus", 0))
                price = int(item.get("price", 0))
            except (TypeError, ValueError):
                atk, price = 0, 0
            skills = _weapon_skills(item)
            embed.add_field(
                name=label,
                value=f"รหัส `{key}` · ATK +{atk} · {price:,} Gold · {len(skills)} สกิล",
                inline=False,
            )
        if len(results) > 25:
            embed.set_footer(text=f"แสดง 25 จาก {len(results)} รายการ · ใช้ search เพื่อค้นหารายการอื่น")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="weapon_delete", description="ลบอาวุธสร้างเอง (มีหน้าต่างยืนยันก่อนลบ)")
    @app_commands.guild_only()
    @app_commands.describe(weapon_name="เลือกอาวุธสร้างเองจากชื่อหรือรหัส")
    async def weapon_delete(
        self,
        interaction: discord.Interaction,
        weapon_name: app_commands.Range[str, 1, 100],
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลที่ได้รับสิทธิ์ครับ", ephemeral=True)
            return
        try:
            items = _custom_weapon_items()
        except Exception:
            log.exception("Could not load custom weapons for deletion")
            await interaction.response.send_message("❌ โหลดคลังอาวุธไม่สำเร็จครับ", ephemeral=True)
            return

        query = weapon_name.strip().casefold()
        key = next((k for k in items if k.casefold() == query), None)
        if key is None:
            key = next(
                (k for k, item in items.items() if str(item.get("label", k)).casefold() == query),
                None,
            )
        if key is None:
            await interaction.response.send_message("❌ ไม่พบอาวุธสร้างเองรายการนี้ครับ", ephemeral=True)
            return

        item = items[key]
        label = str(item.get("label", key))
        embed = discord.Embed(
            title="⚠️ ยืนยันการลบอาวุธ",
            description=(
                f"ต้องการลบ **{label}** (`{key}`) ใช่ไหมครับ?\n"
                "อาวุธจะถูกนำออกจากคลังไอเทมสร้างเองและร้านค้า หากมีผู้เล่นครอบครอง อาวุธนั้นอาจไม่แสดงคุณสมบัติได้อีก"
            ),
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(
            embed=embed,
            view=WeaponDeleteConfirmView(interaction.user.id, key, label),
            ephemeral=True,
        )

    @weapon_delete.autocomplete("weapon_name")
    async def weapon_delete_autocomplete(
        self, interaction: discord.Interaction, current: str
    ) -> list[app_commands.Choice[str]]:
        if not _is_admin(interaction.user.id):
            return []
        needle = current.strip().casefold()
        try:
            items = _custom_weapon_items()
        except Exception:
            log.exception("Could not autocomplete custom weapon deletion")
            return []
        choices = []
        for key, item in items.items():
            label = str(item.get("label", key))
            if needle and needle not in key.casefold() and needle not in label.casefold():
                continue
            choices.append(app_commands.Choice(name=label[:100], value=key[:100]))
            if len(choices) >= 25:
                break
        return choices


async def setup(bot: commands.Bot):
    await bot.add_cog(WeaponCreatorCog(bot))




