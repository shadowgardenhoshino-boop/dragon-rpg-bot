"""Admin-opened, party-style boss encounters with private boss controls."""
import asyncio
import logging
from pathlib import Path
import random
import re
import time
import uuid
from typing import Optional
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands, tasks

import data

log = logging.getLogger(__name__)
MAX_BOSS_PARTICIPANTS = 8
BOSS_IMAGE_DIR = Path("boss_images")
MAX_BOSS_IMAGE_BYTES = 8 * 1024 * 1024
BOSS_IMAGE_TYPES = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}


async def _store_boss_image(image: discord.Attachment) -> str:
    content_type = (image.content_type or "").split(";")[0].lower()
    extension = BOSS_IMAGE_TYPES.get(content_type)
    if extension is None or image.size > MAX_BOSS_IMAGE_BYTES:
        raise ValueError("รูปต้องเป็น PNG, JPG, WEBP หรือ GIF ขนาดไม่เกิน 8 MB")
    BOSS_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    path = BOSS_IMAGE_DIR / f"{uuid.uuid4().hex}{extension}"
    await image.save(path)
    return path.as_posix()


def _boss_image_path(record: dict) -> Optional[Path]:
    reference = record.get("image_file")
    if not isinstance(reference, str) or not reference:
        return None
    try:
        path = Path(reference).resolve()
        if BOSS_IMAGE_DIR.resolve() in path.parents and path.is_file():
            return path
    except (OSError, ValueError):
        pass
    return None


def _boss_image_url(record: dict) -> Optional[str]:
    path = _boss_image_path(record)
    return f"attachment://{path.name}" if path else _valid_image_url(record.get("image_url"))


def _boss_image_file(record: dict) -> Optional[discord.File]:
    path = _boss_image_path(record)
    return discord.File(path, filename=path.name) if path else None


def _image_send_kwargs(record: dict) -> dict:
    file = _boss_image_file(record)
    return {"file": file} if file else {}


def _image_edit_kwargs(record: dict) -> dict:
    file = _boss_image_file(record)
    return {"attachments": [file] if file else []}


def _zones() -> dict:
    value = data._load_json("zones", {})
    return value if isinstance(value, dict) else {}


def _zone_channels(zone: dict) -> list[int]:
    values = [zone.get("channel_id")]
    if isinstance(zone.get("channels"), list):
        values.extend(zone["channels"])
    return list(dict.fromkeys(
        _safe_int(value) for value in values if _safe_int(value) > 0
    ))


def _schedules() -> dict:
    value = data._load_json("boss_schedules", {})
    return value if isinstance(value, dict) else {}


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except Exception:
        log.exception("Could not check boss admin permissions")
        return False


def _boss_templates() -> dict:
    value = data._load_json("bosses", {})
    return value if isinstance(value, dict) else {}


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


def _bar(value: int, maximum: int, width: int = 12) -> str:
    maximum = max(1, int(maximum))
    value = max(0, min(maximum, int(value)))
    filled = round(value / maximum * width)
    return "🟥" * filled + "⬛" * (width - filled)


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _grant_player_xp(player: dict, amount: int) -> int:
    level = max(1, _safe_int(player.get("level"), 1))
    xp = max(0, _safe_int(player.get("xp")))
    lifetime_floor = ((level - 1) * level // 2) * 100 + xp
    total_xp = max(0, _safe_int(player.get("total_xp")), lifetime_floor)
    amount = max(0, _safe_int(amount))
    xp += amount
    total_xp += amount
    gained = 0
    while level < 1_000_000 and xp >= level * 100:
        xp -= level * 100
        level += 1
        gained += 1
    player["level"] = level
    player["xp"] = xp
    player["total_xp"] = total_xp
    if gained:
        player["stat_points"] = max(0, _safe_int(player.get("stat_points"))) + gained * 5
    return gained


def _death_rest_guidance(user_id: int | str, guild_id: int | str) -> str:
    try:
        record = data.load_players().get(str(user_id), {})
    except Exception:
        record = {}
    last_rest = record.get("last_rest_channel_by_guild", {}) if isinstance(record, dict) else {}
    channel_id = last_rest.get(str(guild_id)) if isinstance(last_rest, dict) else None
    if not channel_id and isinstance(record, dict):
        channel_id = record.get("last_rest_channel_id")
    if channel_id:
        return f"☠️ คุณตายแล้ว พิมพ์ `/rest` ที่พักล่าสุด <#{channel_id}> เพื่อฟื้นฟู HP/MP"
    return "☠️ คุณตายแล้ว พิมพ์ `/rest` ในห้องพักที่ผู้ดูแลกำหนด เพื่อฟื้นฟู HP/MP"


def _status_definitions() -> dict:
    value = data._load_json("combat_statuses", {})
    return value if isinstance(value, dict) else {}


def _apply_status(target: dict, status_id: object, chance: object = 100, turns_override: object = 0, round_no: int = 1) -> Optional[str]:
    key = str(status_id or "").strip().casefold()
    definition = _status_definitions().get(key)
    if not isinstance(definition, dict):
        return None
    try:
        chance_value = max(0.0, min(100.0, float(chance)))
    except (TypeError, ValueError):
        chance_value = 100.0
    if random.random() * 100 >= chance_value:
        return None
    try:
        turns = int(turns_override) or int(definition.get("duration_turns", 2))
    except (TypeError, ValueError):
        turns = int(definition.get("duration_turns", 2))
    status = {
        "id": key, "name": str(definition.get("name") or key)[:60],
        "effect": str(definition.get("effect") or "block_attack"),
        "potency": max(0, _safe_int(definition.get("potency"))),
        "repeat_count": max(1, min(20, _safe_int(definition.get("repeat_count"), 1))),
        "remaining_turns": max(1, min(20, turns)), "applied_round": max(1, int(round_no)),
    }
    active = target.setdefault("custom_statuses", [])
    if not isinstance(active, list):
        active = target["custom_statuses"] = []
    existing = next((s for s in active if isinstance(s, dict) and s.get("id") == key), None)
    if existing is None:
        active.append(status)
    else:
        existing.update(status)
    duration_label = (
        f"ตี {status['repeat_count']} ครั้ง/เทิร์น · {status['remaining_turns']} เทิร์น"
        if status["effect"] == "damage_over_time"
        else f"{status['remaining_turns']} เทิร์น"
    )
    return f"**{status['name']}** ({duration_label})"


def _active_status_text(target: dict) -> str:
    active = target.get("custom_statuses", [])
    if not isinstance(active, list):
        return ""
    return " · ".join(
        (
            f"{s.get('name', s.get('id', 'สถานะ'))} ({max(1, min(20, _safe_int(s.get('repeat_count'), 1)))} ฮิต/เทิร์น · เหลือ {_safe_int(s.get('remaining_turns'))} เทิร์น)"
            if s.get("effect") == "damage_over_time"
            else f"{s.get('name', s.get('id', 'สถานะ'))} ({_safe_int(s.get('remaining_turns'))} เทิร์น)"
        )
        for s in active if isinstance(s, dict) and _safe_int(s.get("remaining_turns")) > 0
    )


def _blocked_by_status(target: dict, action: str) -> Optional[str]:
    blocked_actions = {"freeze": {"attack", "skill"}, "block_attack": {"attack"},
                       "silence": {"skill"}, "stun": {"attack", "skill", "dodge"}}
    active = target.get("custom_statuses", [])
    if not isinstance(active, list):
        return None
    for status in active:
        if isinstance(status, dict) and action in blocked_actions.get(str(status.get("effect")), set()):
            return f"**{status.get('name', 'สถานะผิดปกติ')}** (เหลือ {_safe_int(status.get('remaining_turns'), 1)} เทิร์น)"
    return None


class BossBattleView(discord.ui.View):
    def __init__(self, cog: "BossSystemCog", encounter_key: int):
        super().__init__(timeout=3600)
        self.cog = cog
        self.encounter_key = encounter_key

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        encounter = self.cog.active_bosses.get(self.encounter_key)
        if not encounter or encounter.get("status") != "active":
            await interaction.response.send_message("การต่อสู้บอสนี้จบแล้วครับ", ephemeral=True)
            return False
        if interaction.guild_id != encounter.get("guild_id"):
            await interaction.response.send_message("ปุ่มนี้ใช้ได้เฉพาะเซิร์ฟเวอร์ที่เปิดบอสครับ", ephemeral=True)
            return False
        if interaction.message is None or interaction.message.id != encounter.get("message_id"):
            await interaction.response.send_message("แผงการต่อสู้นี้หมดอายุแล้วครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="เข้าร่วม", emoji="🤝", style=discord.ButtonStyle.success, row=0)
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.encounter_key]
        ok, message = self.cog._add_participant(encounter, interaction.user.id, interaction.user.display_name)
        if not ok:
            await interaction.response.send_message(message, ephemeral=True)
            return
        await interaction.response.send_message(message, ephemeral=True)
        await self.cog._refresh_public(encounter)

    @discord.ui.button(label="โจมตี", emoji="⚔️", style=discord.ButtonStyle.danger, row=0)
    async def attack_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.encounter_key]
        player = encounter["players"].get(str(interaction.user.id))
        if not player:
            await interaction.response.send_message("เข้าร่วมการต่อสู้ก่อนครับ", ephemeral=True)
            return
        if not await self.cog._can_player_act(encounter, player, interaction):
            return

        stats = data.load_players().get(str(interaction.user.id), {})
        damage = max(1, _safe_int(player.get("atk")) - int(_safe_int(encounter.get("def")) * 0.4))
        encounter["hp"] = max(0, _safe_int(encounter.get("hp")) - damage)
        weapon = data.ITEMS.get(stats.get("weapon"), {}) if isinstance(stats, dict) else {}
        if _safe_int(encounter.get("hp")) > 0 and isinstance(weapon, dict) and weapon.get("attack_status_id"):
            status_line = _apply_status(encounter, weapon.get("attack_status_id"), weapon.get("attack_status_chance", 100), weapon.get("attack_status_turns", 0), _safe_int(encounter.get("round"), 1))
        else:
            status_line = None
        player["acted_round"] = encounter["round"]
        player["actions"] = _safe_int(player.get("actions")) + 1
        self.cog._save_player_hp(interaction.user.id, _safe_int(player.get("hp")), stats)
        lines = [f"⚔️ **{player['name']}** โจมตี **{encounter['name']}** สร้างความเสียหาย `{damage}` หน่วย"]
        if status_line:
            lines.append(f"🧿 **{encounter['name']}** ติดสถานะ {status_line} จากการโจมตีปกติของ **{player['name']}**")

        phase_message = self.cog._update_phase(encounter)
        if phase_message:
            lines.append(phase_message)
        if encounter["hp"] <= 0:
            encounter["status"] = "victory"
            lines.extend(self.cog._award_victory(encounter))
            self.cog.active_bosses.pop(self.encounter_key, None)
            await interaction.response.edit_message(embed=self.cog._build_embed(encounter, extra="\n".join(lines)), view=None, **_image_edit_kwargs(encounter))
            await interaction.channel.send(embed=self.cog._build_event_embed(encounter, "\n".join(lines)), **_image_send_kwargs(encounter))
            return

        self.cog._update_boss_turn_ready(encounter, lines)
        await interaction.response.edit_message(
            embed=self.cog._build_embed(encounter, extra="\n".join(lines)),
            view=self,
            **_image_edit_kwargs(encounter),
        )
        await interaction.channel.send(embed=self.cog._build_event_embed(encounter, "\n".join(lines)), **_image_send_kwargs(encounter))

    @discord.ui.button(label="ตั้งท่าหลบ", emoji="🌀", style=discord.ButtonStyle.secondary, row=0)
    async def dodge_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.encounter_key]
        player = encounter["players"].get(str(interaction.user.id))
        if not player:
            await interaction.response.send_message("เข้าร่วมการต่อสู้ก่อนครับ", ephemeral=True)
            return
        if not await self.cog._can_player_act(encounter, player, interaction, action="dodge"):
            return
        player["dodging"] = True
        player["acted_round"] = encounter["round"]
        player["actions"] = _safe_int(player.get("actions")) + 1
        lines = [f"🌀 **{player['name']}** ตั้งท่ารอหลบการโจมตีของบอส"]
        self.cog._update_boss_turn_ready(encounter, lines)
        await interaction.response.edit_message(embed=self.cog._build_embed(encounter, extra="\n".join(lines)), view=self, **_image_edit_kwargs(encounter))
        await interaction.channel.send(embed=self.cog._build_event_embed(encounter, "\n".join(lines)), **_image_send_kwargs(encounter))


class BossTargetSelect(discord.ui.Select):
    def __init__(self, cog: "BossSystemCog", encounter_key: int, action: str, options: list[discord.SelectOption]):
        super().__init__(placeholder="เลือกเป้าหมายของบอส", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.encounter_key = encounter_key
        self.action = action
        encounter = cog.active_bosses[encounter_key]
        self.encounter_id = encounter["id"]
        self.round_no = encounter["round"]

    async def callback(self, interaction: discord.Interaction):
        encounter = self.cog.active_bosses.get(self.encounter_key)
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งควบคุมบอสสำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
            return
        if not encounter or encounter.get("status") != "active" or not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("ตอนนี้ยังไม่ถึงเทิร์นของบอสแล้วครับ", ephemeral=True)
            return
        if encounter.get("id") != self.encounter_id or encounter.get("round") != self.round_no:
            await interaction.response.send_message("เมนูเลือกเป้าหมายหมดอายุแล้ว เปิดแผงใหม่ครับ", ephemeral=True)
            return
        blocked = _blocked_by_status(encounter, self.action)
        if blocked:
            line = f"🧿 **{encounter['name']}** ติดสถานะ {blocked} จึงใช้แอ็กชันนี้ไม่ได้"
            tick_lines = self.cog._finish_boss_turn(encounter)
            if tick_lines:
                line += "\n" + "\n".join(tick_lines)
            if _safe_int(encounter.get("hp")) <= 0:
                encounter["hp"] = 0
                encounter["status"] = "victory"
                line += "\n" + "\n".join(self.cog._award_victory(encounter))
            elif not any(_safe_int(p.get("hp")) > 0 for p in encounter["players"].values()):
                encounter["status"] = "defeat"
                line += "\n🏁 ผู้เข้าร่วมหมดสภาพทั้งหมด บอสชนะการต่อสู้ครั้งนี้"
            await interaction.response.send_message("สถานะของบอสขัดขวางการกระทำนี้", ephemeral=True)
            await self.cog._refresh_public(encounter, event=line, finished=encounter["status"] != "active")
            if encounter["status"] != "active":
                self.cog.active_bosses.pop(self.encounter_key, None)
            return
        target_id = self.values[0]
        target = encounter["players"].get(target_id)
        if not target or _safe_int(target.get("hp")) <= 0:
            await interaction.response.send_message("เป้าหมายนี้หมดสภาพแล้วครับ", ephemeral=True)
            return

        boss_atk = self.cog._phase_attack(encounter)
        base = _safe_int(encounter.get("atk"))
        if self.action == "skill":
            skill = encounter.get("skill", {})
            amount = max(1, _safe_int(skill.get("damage"), base + 10))
            action_name = str(skill.get("name") or "สกิลพิเศษ")
            flavor = str(skill.get("text") or "ปลดปล่อยพลังใส่")
            raw_damage = int(amount * self.cog._phase_multiplier(encounter))
        else:
            action_name = "โจมตีปกติ"
            flavor = "พุ่งเข้าโจมตี"
            raw_damage = boss_atk

        damage, dodge_text = self.cog._damage_player(encounter, target, raw_damage)
        target["hp"] = max(0, _safe_int(target.get("hp")) - damage)
        self.cog._save_player_hp(target_id, target["hp"])
        target["dodging"] = False
        target_name = target.get("name", "ผู้เล่น")
        if damage > 0:
            if self.action == "skill":
                status_config = encounter.get("skill", {})
            else:
                status_config = encounter.get("attack_status", {})
            if isinstance(status_config, dict) and status_config.get("status_id"):
                status_line = _apply_status(
                    target, status_config.get("status_id"), status_config.get("chance", 100),
                    status_config.get("duration_turns", 0), _safe_int(encounter.get("round"), 1),
                )
                if status_line:
                    public_line = f"🧿 **{target_name}** ติดสถานะ {status_line}!"
                else:
                    public_line = ""
            else:
                public_line = ""
        else:
            public_line = ""
        if self.action == "skill" and dodge_text != "หลบพ้น!":
            others = [p for uid, p in encounter["players"].items() if uid != target_id and _safe_int(p.get("hp")) > 0]
            for other in others:
                splash, splash_dodge = self.cog._damage_player(encounter, other, max(1, raw_damage // 2))
                other["hp"] = max(0, _safe_int(other.get("hp")) - splash)
                other["dodging"] = False
                self.cog._save_player_hp(other.get("id"), other["hp"])
                flavor += f"\n• **{other.get('name', 'ผู้เล่น')}** {splash_dodge} เสีย HP `{splash}`"
                if other["hp"] <= 0:
                    flavor += "\n" + _death_rest_guidance(other.get("id", ""), encounter["guild_id"])

        public_line = f"👹 **{encounter['name']}** {flavor} ใส่ **{target_name}**" + (f"\n{public_line}" if public_line else "")
        if dodge_text == "หลบพ้น!":
            public_line += " — 🌀 หลบได้ทัน!"
        elif damage > 0:
            public_line += f" — เสีย HP `{damage}` (เหลือ `{target['hp']}/{target['max_hp']}`)"
        public_line += f"\n💢 ท่าที่ใช้: **{action_name}**"
        if target["hp"] <= 0:
            public_line += f"\n💀 **{target_name}** หมดสภาพในการต่อสู้\n{_death_rest_guidance(target_id, encounter['guild_id'])}"
        tick_lines = self.cog._finish_boss_turn(encounter)
        if tick_lines:
            public_line += "\n" + "\n".join(tick_lines)
        if _safe_int(encounter.get("hp")) <= 0:
            encounter["hp"] = 0
            public_line += "\n" + "\n".join(self.cog._award_victory(encounter))
            encounter["status"] = "victory"
        if encounter["status"] == "active" and not any(_safe_int(p.get("hp")) > 0 for p in encounter["players"].values()):
            encounter["status"] = "defeat"
            public_line += "\n🏁 ผู้เข้าร่วมหมดสภาพทั้งหมด บอสชนะการต่อสู้ครั้งนี้"
        await interaction.response.send_message("สั่งการบอสแล้วครับ", ephemeral=True)
        await self.cog._refresh_public(encounter, event=public_line, finished=encounter["status"] != "active")
        if encounter["status"] != "active":
            self.cog.active_bosses.pop(self.encounter_key, None)


class BossTargetView(discord.ui.View):
    def __init__(self, cog: "BossSystemCog", encounter_key: int, action: str):
        super().__init__(timeout=60)
        encounter = cog.active_bosses[encounter_key]
        options = [
            discord.SelectOption(label=str(p.get("name", uid))[:100], value=uid, description=f"HP {p['hp']}/{p['max_hp']}")
            for uid, p in encounter["players"].items()
            if _safe_int(p.get("hp")) > 0
        ][:25]
        self.add_item(BossTargetSelect(cog, encounter_key, action, options))


class BossControllerView(discord.ui.View):
    def __init__(self, cog: "BossSystemCog", encounter_key: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.encounter_key = encounter_key
        self.encounter_id = cog.active_bosses[encounter_key]["id"]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("แผงนี้สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
            return False
        encounter = self.cog.active_bosses.get(self.encounter_key)
        if not encounter or encounter.get("status") != "active" or encounter.get("id") != self.encounter_id:
            await interaction.response.send_message("การต่อสู้บอสจบแล้วครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="โจมตีปกติ", emoji="⚔️", style=discord.ButtonStyle.danger, row=0)
    async def attack(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.encounter_key]
        if not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("รอให้ผู้เล่นทำแอ็กชันครบก่อน หรือเปิด `/boss_control force:True` เพื่อข้ามคิวครับ", ephemeral=True)
            return
        await interaction.response.send_message("เลือกเป้าหมายที่บอสจะโจมตี", view=BossTargetView(self.cog, self.encounter_key, "attack"), ephemeral=True)

    @discord.ui.button(label="ใช้สกิลบอส", emoji="💥", style=discord.ButtonStyle.primary, row=0)
    async def skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.encounter_key]
        if not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("รอให้ผู้เล่นทำแอ็กชันครบก่อน หรือเปิด `/boss_control force:True` เพื่อข้ามคิวครับ", ephemeral=True)
            return
        await interaction.response.send_message("เลือกเป้าหมายหลักของสกิลบอส", view=BossTargetView(self.cog, self.encounter_key, "skill"), ephemeral=True)

    @discord.ui.button(label="รักษาบอส", emoji="💚", style=discord.ButtonStyle.success, row=0)
    async def heal(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.encounter_key]
        if not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("รอให้ผู้เล่นทำแอ็กชันครบก่อน หรือเปิด `/boss_control force:True` เพื่อข้ามคิวครับ", ephemeral=True)
            return
        amount = max(1, int(encounter["max_hp"] * 0.08))
        before = encounter["hp"]
        encounter["hp"] = min(encounter["max_hp"], encounter["hp"] + amount)
        recovered = encounter["hp"] - before
        line = f"💚 **{encounter['name']}** ฟื้นฟู HP `{recovered}` หน่วย"
        await interaction.response.send_message("สั่งการบอสแล้วครับ", ephemeral=True)
        tick_lines = self.cog._finish_boss_turn(encounter)
        if tick_lines:
            line += "\n" + "\n".join(tick_lines)
        if _safe_int(encounter.get("hp")) <= 0:
            encounter["hp"] = 0
            encounter["status"] = "victory"
            line += "\n" + "\n".join(self.cog._award_victory(encounter))
        elif not any(_safe_int(p.get("hp")) > 0 for p in encounter["players"].values()):
            encounter["status"] = "defeat"
            line += "\n🏁 ผู้เข้าร่วมหมดสภาพทั้งหมด บอสชนะการต่อสู้ครั้งนี้"
        await self.cog._refresh_public(encounter, event=line, finished=encounter["status"] != "active")
        if encounter["status"] != "active":
            self.cog.active_bosses.pop(self.encounter_key, None)


def _numbers(raw: str, count: int, limits: list[tuple[int, int]]) -> list[int]:
    try:
        values = [int(part.strip()) for part in raw.split(",")]
    except ValueError as exc:
        raise ValueError("กรุณาใส่ตัวเลขคั่นด้วยจุลภาค") from exc
    if len(values) != count or any(not lo <= value <= hi for value, (lo, hi) in zip(values, limits)):
        raise ValueError("จำนวนหรือช่วงตัวเลขไม่ถูกต้อง กรุณาดูตัวอย่างในช่องกรอก")
    return values


def _status_setting(raw: str) -> tuple[Optional[str], int]:
    if not raw.strip():
        return None, 100
    parts = raw.strip().casefold().split(":")
    key = parts[0].strip()
    if key not in _status_definitions():
        raise ValueError("ไม่พบรหัสสถานะ ตรวจสอบด้วย /status_list")
    chance = 100 if len(parts) == 1 else _numbers(parts[1], 1, [(0, 100)])[0]
    if len(parts) > 2:
        raise ValueError("สถานะต้องอยู่ในรูป รหัส:เปอร์เซ็นต์")
    return key, chance


class BossBasicsModal(discord.ui.Modal, title="① ข้อมูลและค่าสถานะบอส"):
    boss_id = discord.ui.TextInput(label="รหัสบอส", placeholder="forest_king", max_length=40)
    name = discord.ui.TextInput(label="ชื่อบอส", max_length=80)
    stats = discord.ui.TextInput(label="HP, ATK, DEF, เลเวล", placeholder="10000, 100, 50, 10", max_length=60)
    rewards = discord.ui.TextInput(label="Gold, XP รวม", default="1000, 1000", max_length=40)

    def __init__(self, panel: "BossCreatePanel"):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        if not self.panel.allowed(interaction):
            return await interaction.response.send_message("ใช้แผงนี้ไม่ได้ครับ", ephemeral=True)
        try:
            key = str(self.boss_id.value).strip().casefold()
            name = str(self.name.value).strip()
            if not re.fullmatch(r"[a-z0-9_-]{1,40}", key) or not name:
                raise ValueError("กรอกรหัสภาษาอังกฤษ ตัวเลข _ หรือ - และชื่อบอส")
            hp, atk, defense, level = _numbers(str(self.stats.value), 4, [(100, 2_000_000), (1, 100_000), (0, 100_000), (1, 1000)])
            gold, xp = _numbers(str(self.rewards.value), 2, [(0, 10_000_000), (0, 10_000_000)])
            self.panel.draft.update(boss_id=key, name=name, max_hp=hp, atk=atk, **{"def": defense},
                                    level=level, gold_reward=gold, xp_reward=xp)
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        await interaction.response.edit_message(embed=self.panel.render(), view=self.panel, **_image_edit_kwargs(self.panel.draft))


class BossSkillModal(discord.ui.Modal, title="② สกิลและสถานะบอส"):
    skill_name = discord.ui.TextInput(label="ชื่อสกิล", default="ท่าไม้ตาย", max_length=60)
    damage = discord.ui.TextInput(label="ความเสียหายฐานของสกิล", default="100", max_length=6)
    skill_text = discord.ui.TextInput(label="ข้อความเมื่อใช้สกิล", default="ปลดปล่อยพลังมหาศาล", max_length=200)
    attack_status = discord.ui.TextInput(label="สถานะโจมตีปกติ รหัส:โอกาส%", placeholder="freeze:20", required=False, max_length=100)
    skill_status = discord.ui.TextInput(label="สถานะสกิล รหัส:โอกาส%", placeholder="poison:50", required=False, max_length=100)

    def __init__(self, panel: "BossCreatePanel"):
        super().__init__()
        self.panel = panel

    async def on_submit(self, interaction: discord.Interaction):
        if not self.panel.allowed(interaction):
            return await interaction.response.send_message("ใช้แผงนี้ไม่ได้ครับ", ephemeral=True)
        try:
            damage = _numbers(str(self.damage.value), 1, [(1, 200_000)])[0]
            if not str(self.skill_name.value).strip() or not str(self.skill_text.value).strip():
                raise ValueError("กรุณากรอกชื่อและข้อความสกิลครับ")
            attack_id, attack_chance = _status_setting(str(self.attack_status.value or ""))
            skill_id, skill_chance = _status_setting(str(self.skill_status.value or ""))
            self.panel.draft["skill"] = {"name": str(self.skill_name.value).strip(), "damage": damage,
                                         "text": str(self.skill_text.value).strip(), "status_id": skill_id, "chance": skill_chance}
            self.panel.draft["attack_status"] = {"status_id": attack_id, "chance": attack_chance}
            self.panel.skill_ready = True
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        await interaction.response.edit_message(embed=self.panel.render(), view=self.panel, **_image_edit_kwargs(self.panel.draft))


class BossCreatePanel(discord.ui.View):
    def __init__(self, owner_id: int, image_file: Optional[str] = None, image_url: Optional[str] = None):
        super().__init__(timeout=600)
        self.owner_id = owner_id
        self.draft: dict = {"image_file": image_file, "image_url": image_url}
        self.skill_ready = False
        self.save_button.disabled = True

    def allowed(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner_id and _is_admin(interaction.user.id)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not self.allowed(interaction):
            await interaction.response.send_message("แผงนี้สำหรับผู้ดูแลที่เปิดแผงเท่านั้นครับ", ephemeral=True)
            return False
        return True

    def render(self) -> discord.Embed:
        ready = bool(self.draft.get("boss_id")) and self.skill_ready
        self.save_button.disabled = not ready
        embed = discord.Embed(title="👑 โรงสร้างบอส", description="ตั้งค่าทีละส่วนแล้วตรวจสอบก่อนบันทึก",
                              color=discord.Color.from_rgb(142, 39, 64))
        d = self.draft
        embed.add_field(name="① ข้อมูลบอส", value=(
            f"**{d['name']}** · {d['boss_id']}\n❤️ {d['max_hp']:,} · ⚔️ {d['atk']:,} · 🛡️ {d['def']:,} · Lv.{d['level']}"
            f"\n🪙 {d['gold_reward']:,} · ✨ {d['xp_reward']:,}"
        ) if d.get("boss_id") else "กดปุ่มข้อมูลบอสเพื่อเริ่ม", inline=False)
        skill = d.get("skill", {})
        embed.add_field(name="② สกิลและสถานะ", value=(
            f"**{skill.get('name')}** · พลัง {skill.get('damage')}\n{skill.get('text')}\n"
            f"สถานะโจมตีปกติ · {d.get('attack_status', {}).get('status_id') or 'ไม่มี'}\n"
            f"สถานะสกิล · {skill.get('status_id') or 'ไม่มี'}"
        ) if self.skill_ready else "กดปุ่มสกิลเพื่อตั้งค่า", inline=False)
        image = _boss_image_url(d)
        if image:
            embed.set_image(url=image)
        embed.set_footer(text="③ บันทึกเมื่อข้อมูลครบ · รหัสเดิมจะเขียนทับบอสเดิม")
        return embed

    @discord.ui.button(label="① ข้อมูลบอส", style=discord.ButtonStyle.primary, emoji="📋")
    async def basics(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BossBasicsModal(self))

    @discord.ui.button(label="② สกิลและสถานะ", style=discord.ButtonStyle.primary, emoji="✨")
    async def skills(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(BossSkillModal(self))

    @discord.ui.button(label="③ บันทึกบอส", style=discord.ButtonStyle.success, emoji="💾")
    async def save_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.draft.get("boss_id") or not self.skill_ready:
            return await interaction.response.send_message("กรอกข้อมูลทั้งสองส่วนก่อนครับ", ephemeral=True)
        try:
            bosses = _boss_templates()
            key = self.draft["boss_id"]
            bosses[key] = {k: v for k, v in self.draft.items() if k != "boss_id"}
            data._save_json("bosses", bosses)
        except Exception:
            log.exception("Could not save boss")
            return await interaction.response.send_message("บันทึกบอสไม่สำเร็จครับ", ephemeral=True)
        self.stop()
        embed = self.render()
        embed.title = f"✅ บันทึกบอส {self.draft['name']} แล้ว"
        embed.set_footer(text=f"รหัส {key} · ตั้งเวลาเกิดด้วย /boss_schedule")
        await interaction.response.edit_message(embed=embed, view=None, **_image_edit_kwargs(self.draft))


class BossSystemCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_bosses: dict[int, dict] = {}
        self._open_lock = asyncio.Lock()

    async def cog_load(self):
        self._schedule_loop.start()

    def cog_unload(self):
        self._schedule_loop.cancel()

    def _current_atk(self, encounter: dict) -> int:
        return max(1, _safe_int(encounter.get("atk")))

    def _phase_multiplier(self, encounter: dict) -> float:
        return {1: 1.0, 2: 1.25, 3: 1.5}.get(_safe_int(encounter.get("phase"), 1), 1.0)

    def _phase_attack(self, encounter: dict) -> int:
        return max(1, int(self._current_atk(encounter) * self._phase_multiplier(encounter)))

    async def _status_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        needle = current.strip().casefold()
        return [app_commands.Choice(name=f"{value.get('name', key)} ({key})"[:100], value=str(key)[:32])
                for key, value in _status_definitions().items() if isinstance(value, dict)
                and (not needle or needle in str(key).casefold() or needle in str(value.get("name", "")).casefold())][:25]

    def _update_phase(self, encounter: dict) -> Optional[str]:
        ratio = _safe_int(encounter.get("hp")) / max(1, _safe_int(encounter.get("max_hp"), 1))
        new_phase = 3 if ratio <= 0.25 else 2 if ratio <= 0.5 else 1
        old_phase = _safe_int(encounter.get("phase"), 1)
        if new_phase <= old_phase:
            return None
        encounter["phase"] = new_phase
        return f"🔥 **{encounter['name']}** เข้าสู่เฟส {new_phase}! พลังโจมตีเพิ่มขึ้น"

    def _build_embed(self, encounter: dict, extra: str = "") -> discord.Embed:
        living = [p for p in encounter["players"].values() if _safe_int(p.get("hp")) > 0]
        if encounter.get("boss_turn_ready"):
            turn_text = "ถึงเทิร์นของบอสแล้ว · เตรียมรับมือการโจมตีครั้งถัดไป!"
        else:
            waiting = [p["name"] for p in living if _safe_int(p.get("acted_round")) < _safe_int(encounter.get("round"), 1)]
            turn_text = "รอผู้เล่น: " + (", ".join(waiting[:8]) if waiting else "เข้าร่วมแล้วเลือกการกระทำ")
        phase = max(1, min(3, _safe_int(encounter.get("phase"), 1)))
        phase_titles = {1: "I · ตื่นจากการหลับใหล", 2: "II · ปลดผนึกพลัง", 3: "III · คลั่งทำลายล้าง"}
        phase_colors = {
            1: discord.Color.from_rgb(132, 36, 52),
            2: discord.Color.from_rgb(190, 68, 28),
            3: discord.Color.from_rgb(112, 18, 26),
        }
        ratio = max(0, min(1, _safe_int(encounter.get("hp")) / max(1, _safe_int(encounter.get("max_hp"), 1))))
        mood = "☠️ พ่ายแพ้" if encounter.get("status") in ("defeat", "closed") else ("🔥 คลั่ง" if phase == 3 else "⚔️ กำลังต่อสู้")
        embed = discord.Embed(
            title=f"╔═══ ✦ RAID BOSS ✦ ═══╗\n👑 {encounter['name']} · Lv.{encounter['level']}",
            description=(
                f"**{mood}**　│　**PHASE {phase} — {phase_titles[phase]}**\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"❤️ **พลังชีวิตบอส**　`{encounter['hp']:,} / {encounter['max_hp']:,}` ({ratio:.0%})\n"
                f"{_bar(encounter['hp'], encounter['max_hp'], width=18)}\n"
                f"\n📜 **รอบที่ {encounter['round']}**\n{turn_text}"
            ),
            color=phase_colors[phase],
        )
        image_url = _boss_image_url(encounter)
        if image_url:
            embed.set_image(url=image_url)
        embed.add_field(
            name="⚔️ ภัยคุกคาม",
            value=f"โจมตี `{_safe_int(encounter.get('atk')):,}`　·　ป้องกัน `{_safe_int(encounter.get('def')):,}`　·　ตัวคูณเฟส `×{self._phase_multiplier(encounter):g}`",
            inline=False,
        )
        skill = encounter.get("skill") or {}
        if isinstance(skill, dict):
            embed.add_field(name="💥 ท่าไม้ตาย", value=f"**{str(skill.get('name') or 'สกิลพิเศษ')[:80]}** · ความเสียหายฐาน `{_safe_int(skill.get('damage')):,}`", inline=False)
        rows = []
        for player in encounter["players"].values():
            if _safe_int(player.get("hp")) <= 0:
                marker = "💀"
            elif _safe_int(player.get("acted_round")) >= _safe_int(encounter.get("round"), 1):
                marker = "✅"
            else:
                marker = "🟢"
            status_text = _active_status_text(player)
            rows.append(f"{marker} **{player['name']}** · HP `{player['hp']}/{player['max_hp']}` · ATK `{player['atk']}` · DEF `{player['def']}`" + (f"\n　🧿 {status_text}" if status_text else ""))
        boss_status = _active_status_text(encounter)
        if boss_status:
            embed.add_field(name="🧿 สถานะบอส", value=boss_status[:1024], inline=False)
        embed.add_field(name=f"🛡️ แนวร่วม · {len(encounter['players'])}/{MAX_BOSS_PARTICIPANTS}", value="\n".join(rows)[:1024] or "ยังไม่มีผู้เข้าร่วม · กดปุ่มเข้าร่วมเพื่อรวมทีม", inline=False)
        if extra:
            embed.add_field(name="📜 เหตุการณ์ล่าสุด", value=extra[:1024], inline=False)
        embed.set_footer(text=f"DRAGON FANTASY  •  RAID {encounter.get('id', '—')}  •  ผู้เล่นเลือกได้ 1 แอ็กชันต่อรอบ")
        return embed

    def _build_event_embed(self, encounter: dict, event: str) -> discord.Embed:
        text = str(event or "").strip()[:4000]
        if "พ่ายแพ้" in text or "ชนะการต่อสู้" in text:
            title, color = "🏆  บทสรุปการต่อสู้", discord.Color.gold() if "พ่ายแพ้" in text else discord.Color.dark_red()
        elif "เฟส" in text or "คลั่ง" in text:
            title, color = "🔥  บอสปลดปล่อยพลัง", discord.Color.orange()
        else:
            title, color = "⚡  เหตุการณ์ในสนามรบ", discord.Color.from_rgb(145, 55, 72)
        embed = discord.Embed(
            title=title,
            description=f"**{encounter['name']}**\n\n{text}",
            color=color,
        )
        image_url = _boss_image_url(encounter)
        if image_url:
            embed.set_thumbnail(url=image_url)
        embed.set_footer(text=f"RAID BOSS  •  รอบ {encounter.get('round', 1)}  •  เฟส {encounter.get('phase', 1)}")
        return embed

    def _add_participant(self, encounter: dict, user_id: int, display_name: str) -> tuple[bool, str]:
        uid = str(user_id)
        if encounter.get("status") != "active":
            return False, "บอสไม่ได้เปิดรับผู้เล่นอยู่ครับ"
        if encounter.get("boss_turn_ready"):
            return False, "บอสกำลังจะทำแอ็กชัน รอรอบถัดไปก่อนครับ"
        if uid in encounter["players"]:
            return False, "คุณเข้าร่วมการต่อสู้นี้แล้วครับ"
        if any(other is not encounter and uid in other.get("players", {})
               for other in self.active_bosses.values()):
            return False, "คุณอยู่ในการต่อสู้บอสอีกแห่ง กรุณาออกจากการต่อสู้เดิมก่อนครับ"
        if len(encounter["players"]) >= MAX_BOSS_PARTICIPANTS:
            return False, f"บอสเต็มแล้ว (สูงสุด {MAX_BOSS_PARTICIPANTS} คน)"
        players = data.load_players()
        record = players.get(uid)
        if not isinstance(record, dict):
            return False, "ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ"
        try:
            max_hp = max(1, _safe_int(record.get("max_hp"), 100))
            hp = max(0, min(max_hp, _safe_int(record.get("hp"), max_hp)))
            if hp <= 0:
                return False, "ตัวละครหมดสภาพอยู่ ต้องฟื้น HP ก่อนเข้าร่วมครับ"
            try:
                atk, defense = data.get_total_stats(record)
            except Exception:
                atk, defense = record.get("atk", 20), record.get("def", 5)
            max_mp = max(0, _safe_int(record.get("max_mp"), 0))
            encounter["players"][uid] = {
                "id": uid,
                "name": str(record.get("rp_name") or record.get("name") or display_name)[:80],
                "hp": hp,
                "max_hp": max_hp,
                "mp": max(0, _safe_int(record.get("mp"), max_mp)),
                "max_mp": max_mp,
                "atk": max(1, _safe_int(atk, 20)),
                "def": max(0, _safe_int(defense, 5)),
                "spd": max(0, _safe_int(record.get("spd"), 10)),
                "ref": max(0, _safe_int(record.get("ref"), 10)),
                "acted_round": encounter["round"] if encounter["round"] > 1 else 0,
                "actions": 0,
                "dodging": False,
            }
            return True, f"✅ **{encounter['players'][uid]['name']}** เข้าร่วมสู้กับบอสแล้วครับ"
        except Exception:
            log.exception("Could not add player %s to boss encounter", uid)
            return False, "โหลดข้อมูลตัวละครไม่สำเร็จครับ"

    async def _can_player_act(self, encounter: dict, player: dict, interaction: discord.Interaction, *, action: str = "attack") -> bool:
        if encounter.get("boss_turn_ready"):
            await interaction.response.send_message("ตอนนี้เป็นเทิร์นบอส รอผู้ดูแลสั่งการก่อนครับ", ephemeral=True)
            return False
        if _safe_int(player.get("hp")) <= 0:
            await interaction.response.send_message("ตัวละครหมดสภาพแล้วครับ", ephemeral=True)
            return False
        if _safe_int(player.get("acted_round")) >= _safe_int(encounter.get("round"), 1):
            await interaction.response.send_message("คุณใช้แอ็กชันในรอบนี้ไปแล้วครับ", ephemeral=True)
            return False
        blocked = _blocked_by_status(player, action)
        if blocked:
            await interaction.response.send_message(f"🧿 คุณติดสถานะ {blocked} จึงทำแอ็กชันนี้ไม่ได้ครับ", ephemeral=True)
            return False
        return True

    def _update_boss_turn_ready(self, encounter: dict, lines: list[str]) -> None:
        living = [p for p in encounter["players"].values() if _safe_int(p.get("hp")) > 0]
        if living and all(_safe_int(p.get("acted_round")) >= _safe_int(encounter.get("round"), 1) for p in living):
            encounter["boss_turn_ready"] = True
            lines.append("⏳ ผู้เล่นทำแอ็กชันครบแล้ว ถึงเทิร์นของบอส")

    def _damage_player(self, encounter: dict, player: dict, raw_damage: int) -> tuple[int, str]:
        if player.get("dodging"):
            chance = max(10, min(85, 15 + int(player.get("ref", 0) * 1.4) + int(player.get("spd", 0) * 0.4)))
            if random.random() * 100 < chance:
                return 0, "หลบพ้น!"
            raw_damage = max(1, int(raw_damage * 0.6))
            return max(1, raw_damage - int(_safe_int(player.get("def")) * 0.4)), "หลบไม่พ้น"
        return max(1, int(raw_damage) - int(_safe_int(player.get("def")) * 0.4)), ""

    def _save_player_hp(self, user_id: object, hp: int, known: Optional[dict] = None) -> None:
        uid = str(user_id)
        players = data.load_players()
        record = players.get(uid)
        if not isinstance(record, dict):
            return
        max_hp = max(1, _safe_int(record.get("max_hp"), 1))
        record["hp"] = max(0, min(max_hp, int(hp)))
        data.save_players(players)

    def _finish_boss_turn(self, encounter: dict) -> list[str]:
        lines = []
        targets = [(str(uid), p) for uid, p in encounter.get("players", {}).items()] + [("boss", encounter)]
        current_round = _safe_int(encounter.get("round"), 1)
        for uid, target in targets:
            active = target.get("custom_statuses", [])
            if not isinstance(active, list):
                continue
            remaining = []
            for status in active:
                if not isinstance(status, dict):
                    continue
                if _safe_int(status.get("applied_round"), current_round) >= current_round:
                    remaining.append(status)
                    continue
                if status.get("effect") in {"poison", "damage_over_time"}:
                    damage_per_hit = max(1, _safe_int(status.get("potency"), 1))
                    repeat_count = max(1, min(20, _safe_int(status.get("repeat_count"), 1))) if status.get("effect") == "damage_over_time" else 1
                    total_damage = damage_per_hit * repeat_count
                    current_hp = max(0, _safe_int(target.get("hp")))
                    actual_damage = min(current_hp, total_damage)
                    target["hp"] = current_hp - actual_damage
                    if uid != "boss":
                        self._save_player_hp(uid, target["hp"])
                    icon = "☠️" if status.get("effect") == "poison" else "💥"
                    attack_detail = f"`{repeat_count} ครั้ง × {damage_per_hit} HP` รวม " if repeat_count > 1 else ""
                    lines.append(f"{icon} **{target.get('name', encounter.get('name', 'เป้าหมาย'))}** ถูกสถานะ **{status.get('name', 'โจมตีซ้ำ')}** {attack_detail}ทำดาเมจ `{actual_damage}`")
                turns_left = max(0, _safe_int(status.get("remaining_turns")) - 1)
                if turns_left:
                    status["remaining_turns"] = turns_left
                    remaining.append(status)
                else:
                    lines.append(f"✨ สถานะ **{status.get('name', status.get('id', 'สถานะ'))}** ของ {target.get('name', 'เป้าหมาย')} หมดแล้ว")
            target["custom_statuses"] = remaining
        encounter["round"] += 1
        encounter["boss_turn_ready"] = False
        for player in encounter["players"].values():
            player["dodging"] = False
        return lines

    def _award_victory(self, encounter: dict) -> list[str]:
        active_ids = [uid for uid, player in encounter["players"].items() if _safe_int(player.get("actions")) > 0]
        if not active_ids:
            return ["🏆 บอสพ่ายแพ้ แต่ไม่มีผู้ร่วมกิจกรรมที่ทำแอ็กชันเพื่อรับรางวัล"]
        players = data.load_players()
        gold_each, gold_extra = divmod(max(0, _safe_int(encounter.get("gold_reward"))), len(active_ids))
        xp_each, xp_extra = divmod(max(0, _safe_int(encounter.get("xp_reward"))), len(active_ids))
        level_up_lines = []
        for index, uid in enumerate(active_ids):
            record = players.get(uid)
            if not isinstance(record, dict):
                continue
            record["gold"] = max(0, _safe_int(record.get("gold"))) + gold_each + int(index < gold_extra)
            xp_gain = xp_each + int(index < xp_extra)
            levels_gained = _grant_player_xp(record, xp_gain)
            if levels_gained:
                level_up_lines.append(
                    f"🎉 **{record.get('name', uid)}** เลเวลอัป {levels_gained} ครั้ง เป็น Lv.{record['level']} (+{levels_gained * 5} แต้มสเตตัส)"
                )
        data.save_players(players)
        lines = [f"🏆 **{encounter['name']}** พ่ายแพ้! ผู้ร่วมสู้ {len(active_ids)} คนแบ่งรางวัลรวม `{encounter['gold_reward']}` Gold และ `{encounter['xp_reward']}` XP"]
        return lines + level_up_lines

    async def _refresh_public(self, encounter: dict, event: Optional[str] = None, finished: bool = False):
        channel = self.bot.get_channel(int(encounter["channel_id"]))
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(int(encounter["channel_id"]))
            except (discord.HTTPException, discord.NotFound):
                log.exception("Boss channel is unavailable")
                return
        try:
            message = await channel.fetch_message(int(encounter["message_id"]))
            await message.edit(
                embed=self._build_embed(encounter, extra=event or ""),
                view=None if finished else BossBattleView(self, int(encounter["channel_id"])),
                **_image_edit_kwargs(encounter),
            )
            if event:
                await channel.send(embed=self._build_event_embed(encounter, event), **_image_send_kwargs(encounter))
        except discord.HTTPException:
            log.exception("Could not update public boss encounter")

    async def _open_encounter(self, guild_id: int, channel, boss_id: str, zone_key: Optional[str] = None) -> tuple[bool, str]:
        async with self._open_lock:
            key = int(channel.id)
            if key in self.active_bosses:
                return False, "ห้องนี้มีบอสที่กำลังต่อสู้อยู่แล้วครับ"
            boss = _boss_templates().get(boss_id.strip().casefold())
            if not isinstance(boss, dict):
                return False, "ไม่พบรหัสบอสนี้ ใช้ /boss_list ตรวจสอบครับ"
            encounter = {
                **boss, "id": uuid.uuid4().hex[:10], "boss_id": boss_id.strip().casefold(),
                "guild_id": guild_id, "channel_id": key, "zone_key": zone_key,
                "message_id": None, "hp": _safe_int(boss.get("max_hp")),
                "status": "active", "round": 1, "phase": 1, "boss_turn_ready": False, "players": {},
            }
            self.active_bosses[key] = encounter
            try:
                message = await channel.send(
                    content="🚨 **บอสปรากฏตัว!** กดเข้าร่วมเพื่อรวมทีมรับมือบอส",
                    embed=self._build_embed(encounter), view=BossBattleView(self, key),
                    allowed_mentions=discord.AllowedMentions.none(),
                    **_image_send_kwargs(encounter),
                )
                encounter["message_id"] = message.id
            except Exception:
                self.active_bosses.pop(key, None)
                log.exception("Could not open boss in channel %s", key)
                return False, "ส่งข้อความเปิดบอสไม่ได้ ตรวจสอบสิทธิ์ของบอทในห้องครับ"
            return True, f"✅ เปิดบอส **{boss.get('name', boss_id)}** ใน <#{key}> แล้วครับ"

    def _find_encounter(self, interaction: discord.Interaction) -> Optional[dict]:
        direct = self.active_bosses.get(interaction.channel_id or 0)
        if direct and direct.get("guild_id") == interaction.guild_id:
            return direct
        candidates = [e for e in self.active_bosses.values() if e.get("guild_id") == interaction.guild_id]
        joined = [e for e in candidates if str(interaction.user.id) in e.get("players", {})]
        if len(joined) == 1:
            return joined[0]
        return candidates[0] if len(candidates) == 1 else None

    async def _zone_channel(self, guild_id: int, zone: dict):
        for channel_id in _zone_channels(zone):
            channel = self.bot.get_channel(channel_id)
            if channel is None:
                try:
                    channel = await self.bot.fetch_channel(channel_id)
                except discord.HTTPException:
                    continue
            if isinstance(channel, discord.TextChannel) and channel.guild.id == guild_id:
                return channel
        return None

    @tasks.loop(seconds=15)
    async def _schedule_loop(self):
        try:
            schedules = _schedules()
            zones = _zones()
            now = int(time.time())
            for key, entry in list(schedules.items()):
                if not isinstance(entry, dict) or not entry.get("enabled", True):
                    continue
                if _safe_int(entry.get("next_spawn")) > now:
                    continue
                try:
                    guild_id = _safe_int(entry.get("guild_id"))
                    zone = zones.get(entry.get("zone_key"))
                    if not guild_id or not isinstance(zone, dict):
                        continue
                    channel = await self._zone_channel(guild_id, zone)
                    if channel is None or channel.id in self.active_bosses:
                        continue
                    if _schedules().get(key) != entry:
                        continue
                    ok, _ = await self._open_encounter(guild_id, channel, str(entry.get("boss_id", "")), str(entry["zone_key"]))
                    if ok:
                        latest = _schedules()
                        if latest.get(key) == entry:
                            latest[key]["next_spawn"] = int(time.time()) + max(1, _safe_int(entry.get("minutes"), 30)) * 60
                            data._save_json("boss_schedules", latest)
                except Exception:
                    log.exception("Boss schedule failed: %s", key)
        except Exception:
            log.exception("Boss scheduler failed")

    @_schedule_loop.before_loop
    async def _before_schedule_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="boss_create", description="แนบรูปบอสก่อนเปิดแผงสร้างบอส")
    @app_commands.guild_only()
    @app_commands.describe(image="แนบรูปบอสจากเครื่อง", image_url="ลิงก์รูปบอส ใช้เมื่อไม่ได้แนบไฟล์")
    async def boss_create(self, interaction: discord.Interaction, image: Optional[discord.Attachment] = None,
                          image_url: Optional[str] = None):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            url = None if image else _valid_image_url(image_url)
            if image_url and not image and not url:
                raise ValueError("ลิงก์รูปต้องเป็น URL http หรือ https ที่ถูกต้อง")
            path = await _store_boss_image(image) if image else None
            panel = BossCreatePanel(interaction.user.id, image_file=path, image_url=url)
            file = _boss_image_file(panel.draft)
            await interaction.edit_original_response(embed=panel.render(), view=panel, attachments=[file] if file else [])
        except ValueError as error:
            await interaction.edit_original_response(content=f"❌ {error}")
        except Exception:
            log.exception("Could not open boss creation panel")
            await interaction.edit_original_response(content="เปิดแผงสร้างบอสไม่สำเร็จ กรุณาลองใหม่ครับ")

    @app_commands.command(name="boss_schedule", description="ตั้งเวลาเกิดบอสใน Zone หรือดูตารางที่ตั้งไว้")
    @app_commands.guild_only()
    @app_commands.describe(zone="รหัส Zone เว้นว่างเพื่อดูตาราง", boss_id="รหัสบอส", minutes="ระยะห่างระหว่างการเกิด (นาที)", enabled="เปิดหรือปิดการเกิดอัตโนมัติ")
    async def boss_schedule(self, interaction: discord.Interaction, zone: Optional[str] = None,
                            boss_id: Optional[str] = None, minutes: app_commands.Range[int, 1, 10080] = 30,
                            enabled: bool = True):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
        schedules = _schedules()
        guild_id = interaction.guild_id
        if not zone:
            embed = discord.Embed(title="🕒 ตารางเกิดบอส", color=discord.Color.dark_red())
            rows = []
            for entry in schedules.values():
                if isinstance(entry, dict) and entry.get("guild_id") == guild_id:
                    state = "🟢" if entry.get("enabled", True) else "⚪"
                    rows.append(f"{state} **{entry.get('zone_key')}** · {entry.get('boss_id')} · ทุก {entry.get('minutes')} นาที")
            embed.description = "\n".join(rows)[:4000] or "ยังไม่มีตาราง ใช้คำสั่งนี้พร้อมระบุ Zone และบอส"
            return await interaction.response.send_message(embed=embed, ephemeral=True)
        zones = _zones()
        query = zone.strip().casefold()
        key = next((str(k) for k, v in zones.items() if isinstance(v, dict) and
                    (str(k).casefold() == query or str(v.get("name", "")).casefold() == query)), None)
        if key is None:
            return await interaction.response.send_message("ไม่พบ Zone นี้ครับ", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        target = await self._zone_channel(guild_id, zones[key])
        if target is None:
            return await interaction.followup.send("Zone นี้ไม่มีห้องข้อความที่เข้าถึงได้ในเซิร์ฟเวอร์นี้ครับ", ephemeral=True)
        schedule_key = f"{guild_id}:{key}"
        if not enabled:
            if schedule_key not in schedules:
                return await interaction.followup.send("Zone นี้ยังไม่มีตารางเกิดบอสครับ", ephemeral=True)
            schedules[schedule_key]["enabled"] = False
            data._save_json("boss_schedules", schedules)
            return await interaction.followup.send(f"⏸️ ปิดตารางเกิดบอสใน **{key}** แล้วครับ", ephemeral=True)
        boss_key = (boss_id or "").strip().casefold()
        if not isinstance(_boss_templates().get(boss_key), dict):
            return await interaction.followup.send("กรุณาระบุรหัสบอสที่มีอยู่ครับ", ephemeral=True)
        next_spawn = int(time.time()) + int(minutes) * 60
        schedules[schedule_key] = {"guild_id": guild_id, "zone_key": key, "boss_id": boss_key,
                                   "minutes": int(minutes), "enabled": True, "next_spawn": next_spawn}
        data._save_json("boss_schedules", schedules)
        embed = discord.Embed(title="🕒 ตั้งเวลาเกิดบอสแล้ว", color=discord.Color.green(),
                              description=f"**{boss_key}** · Zone **{key}**\nห้อง {target.mention}")
        embed.add_field(name="เกิดซ้ำ", value=f"ทุก {minutes} นาที", inline=True)
        embed.add_field(name="เกิดครั้งแรก", value=f"<t:{next_spawn}:R>", inline=True)
        await interaction.followup.send(embed=embed, ephemeral=True)

    @boss_schedule.autocomplete("zone")
    async def schedule_zone_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        query = current.casefold()
        return [app_commands.Choice(name=f"{v.get('name', k)} ({k})"[:100], value=str(k)[:100])
                for k, v in _zones().items() if isinstance(v, dict) and
                (query in str(k).casefold() or query in str(v.get("name", "")).casefold())][:25]

    @boss_schedule.autocomplete("boss_id")
    async def schedule_boss_autocomplete(self, interaction: discord.Interaction, current: str):
        if not _is_admin(interaction.user.id):
            return []
        query = current.casefold()
        return [app_commands.Choice(name=f"{v.get('name', k)} ({k})"[:100], value=str(k)[:100])
                for k, v in _boss_templates().items() if isinstance(v, dict) and
                (query in str(k).casefold() or query in str(v.get("name", "")).casefold())][:25]

    @app_commands.command(name="boss_open", description="เปิดกิจกรรมบอสในห้องที่เลือก")
    @app_commands.guild_only()
    @app_commands.describe(boss_id="รหัสบอสที่สร้างไว้", channel="ห้องสำหรับต่อสู้")
    async def boss_open(self, interaction: discord.Interaction, boss_id: str, channel: Optional[discord.TextChannel] = None):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
        target = channel or interaction.channel
        if not isinstance(target, discord.TextChannel) or target.guild.id != interaction.guild_id:
            return await interaction.response.send_message("กรุณาเลือกห้องข้อความในเซิร์ฟเวอร์นี้ครับ", ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        _, message = await self._open_encounter(interaction.guild_id, target, boss_id)
        await interaction.followup.send(message, ephemeral=True)

    @app_commands.command(name="boss_join", description="เข้าร่วมการต่อสู้บอสในห้อง")
    @app_commands.guild_only()
    async def boss_join(self, interaction: discord.Interaction):
        encounter = self.active_bosses.get(interaction.channel_id or 0)
        if not encounter:
            return await interaction.response.send_message("ใช้คำสั่งในห้องที่มีบอสครับ", ephemeral=True)
        ok, message = self._add_participant(encounter, interaction.user.id, interaction.user.display_name)
        await interaction.response.send_message(message, ephemeral=True)
        if ok:
            await self._refresh_public(encounter)

    @app_commands.command(name="boss_leave", description="ถอนตัวจากการต่อสู้บอส")
    @app_commands.guild_only()
    async def boss_leave(self, interaction: discord.Interaction):
        encounter = self._find_encounter(interaction)
        uid = str(interaction.user.id)
        if not encounter or uid not in encounter["players"]:
            return await interaction.response.send_message("ไม่พบการต่อสู้ที่คุณเข้าร่วม กรุณาใช้ในห้องบอสครับ", ephemeral=True)
        if encounter.get("boss_turn_ready"):
            return await interaction.response.send_message("รอให้บอสจบรอบก่อนครับ", ephemeral=True)
        encounter["players"].pop(uid)
        await interaction.response.send_message("ถอนตัวแล้วครับ", ephemeral=True)
        await self._refresh_public(encounter)

    @app_commands.command(name="boss_status", description="ดูสถานะบอสในห้อง")
    @app_commands.guild_only()
    async def boss_status(self, interaction: discord.Interaction):
        encounter = self._find_encounter(interaction)
        if not encounter:
            return await interaction.response.send_message("กรุณาใช้คำสั่งในห้องบอสครับ", ephemeral=True)
        await interaction.response.send_message(embed=self._build_embed(encounter), ephemeral=True, **_image_send_kwargs(encounter))

    @app_commands.command(name="boss_control", description="เปิดแผงควบคุมบอสสำหรับผู้ดูแล")
    @app_commands.guild_only()
    @app_commands.describe(force="เปิดเทิร์นบอสทันที")
    async def boss_control(self, interaction: discord.Interaction, force: bool = False):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
        encounter = self._find_encounter(interaction)
        if not encounter:
            return await interaction.response.send_message("กรุณาใช้คำสั่งในห้องบอสครับ", ephemeral=True)
        if not any(_safe_int(p.get("hp")) > 0 for p in encounter["players"].values()):
            return await interaction.response.send_message("ยังไม่มีผู้เล่นที่มีชีวิตเข้าร่วมครับ", ephemeral=True)
        if force:
            encounter["boss_turn_ready"] = True
        if not encounter.get("boss_turn_ready"):
            return await interaction.response.send_message("ยังไม่ถึงเทิร์นบอสครับ", ephemeral=True)
        embed = discord.Embed(title=f"🎛️ แผงควบคุม · {encounter['name']}",
                              description=f"รอบ {encounter['round']} · เฟส {encounter['phase']}", color=discord.Color.dark_red())
        await interaction.response.send_message(embed=embed, view=BossControllerView(self, encounter["channel_id"]), ephemeral=True)

    @app_commands.command(name="boss_close", description="ปิดกิจกรรมบอสในห้อง")
    @app_commands.guild_only()
    async def boss_close(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
        encounter = self._find_encounter(interaction)
        if not encounter:
            return await interaction.response.send_message("กรุณาใช้คำสั่งในห้องบอสครับ", ephemeral=True)
        encounter["status"] = "closed"
        await interaction.response.send_message("ปิดกิจกรรมบอสแล้วครับ", ephemeral=True)
        await self._refresh_public(encounter, event=f"🏁 กิจกรรมบอส **{encounter['name']}** จบลงแล้ว", finished=True)
        self.active_bosses.pop(encounter["channel_id"], None)


    @app_commands.command(name="boss_list", description="ดูบอสที่ผู้ดูแลสร้างไว้")
    @app_commands.guild_only()
    async def boss_list(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        bosses = _boss_templates()
        if not bosses:
            await interaction.response.send_message("ยังไม่มีบอส ใช้ `/boss_create` เพื่อสร้างบอสครับ", ephemeral=True)
            return
        embed = discord.Embed(title="👹 บอสในระบบ", color=discord.Color.dark_red())
        for key, boss in list(bosses.items())[:25]:
            if not isinstance(boss, dict):
                continue
            embed.add_field(
                name=f"{boss.get('name', key)} (`{key}`)",
                value=f"Lv.{_safe_int(boss.get('level'), 1)} · HP {_safe_int(boss.get('max_hp')):,} · Gold {_safe_int(boss.get('gold_reward')):,} · XP {_safe_int(boss.get('xp_reward')):,}",
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    if bot.get_cog("BossSystemCog") is not None:
        log.warning("BossSystemCog is already registered; skipping duplicate setup")
        return
    await bot.add_cog(BossSystemCog(bot))
