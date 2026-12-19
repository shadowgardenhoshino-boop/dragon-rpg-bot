import asyncio
import logging
import random
import re
import time
import uuid
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlsplit
import discord
from discord import app_commands
from discord.ext import commands

import data
from cogs.cogszone_spawns import get_zone_for_channel, pick_zone_monster

ACTIVE_BATTLES: Dict[str, dict] = {}
log = logging.getLogger(__name__)
ACTION_COOLDOWN_SECONDS = 3.0
IDLE_MONSTER_TURN_SECONDS = 10.0


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except (AttributeError, TypeError, ValueError):
        log.exception("Could not check combat admin permissions")
        return False


def _consume_battle_action_cooldown(battle: dict, user_id: int, cooldown_seconds: Optional[float] = None) -> float:
    """Consume a short per-player action cooldown; return remaining seconds if blocked."""
    now = time.monotonic()
    cooldowns = battle.setdefault("action_cooldowns", {})
    if not isinstance(cooldowns, dict):
        cooldowns = battle["action_cooldowns"] = {}
    uid = str(user_id) if cooldown_seconds is None else f"{user_id}:weapon_attack"
    previous = cooldowns.get(uid)
    cooldown = ACTION_COOLDOWN_SECONDS if cooldown_seconds is None else max(0.1, min(60.0, float(cooldown_seconds)))
    remaining = cooldown - (now - previous) if isinstance(previous, (int, float)) else 0.0
    if remaining > 0:
        return remaining
    cooldowns[uid] = now
    return 0.0


def apply_monster_buff(mob: dict, skill: dict, current_turn: int) -> str:
    """Apply a monster stat buff for its configured number of battle turns."""
    aliases = {"defense": "def"}
    stat = aliases.get(str(skill.get("stat", "")).lower(), str(skill.get("stat", "")).lower())
    if stat not in ("atk", "def", "spd", "ref"):
        raise ValueError(f"Unsupported monster buff stat: {stat}")
    amount = max(1, min(1000, int(skill.get("amount", 1))))
    old_value = max(0, int(mob.get(stat, 0)))
    new_value = min(10000, old_value + amount)
    applied = new_value - old_value
    mob[stat] = new_value
    active = mob.setdefault("active_buffs", [])
    if not isinstance(active, list):
        active = mob["active_buffs"] = []
    turns = max(1, min(100, int(skill.get("duration_turns", 100))))
    active.append({
        "name": str(skill.get("name") or "สกิลบัพ")[:60],
        "stat": stat,
        "amount": applied,
        "remaining_turns": turns,
        "applied_turn": int(current_turn),
    })
    return f"เพิ่ม {stat.upper()} +{applied} อีก {turns} เทิร์น"


def apply_player_buff(player: dict, skill: dict, current_turn: int) -> str:
    """Apply a weapon skill's positive stat bonus for the current battle only."""
    aliases = {"defense": "def"}
    stat = aliases.get(str(skill.get("stat", "")).lower(), str(skill.get("stat", "")).lower())
    if stat not in ("atk", "def", "spd", "ref"):
        raise ValueError(f"Unsupported weapon buff stat: {stat}")
    amount = max(1, min(1000, int(skill.get("amount", 1))))
    old_value = max(0, int(player.get(stat, 0)))
    new_value = min(10000, old_value + amount)
    applied = new_value - old_value
    player[stat] = new_value
    active = player.setdefault("active_buffs", [])
    if not isinstance(active, list):
        active = player["active_buffs"] = []
    turns = max(1, min(20, int(skill.get("duration_turns", 3))))
    active.append({
        "name": str(skill.get("name") or "สกิลบัพ")[:60],
        "stat": stat,
        "amount": applied,
        "remaining_turns": turns,
        "applied_turn": int(current_turn),
    })
    return f"เพิ่ม {stat.upper()} +{applied} อีก {turns} เทิร์น"


def _active_buff_text(player: dict) -> str:
    active = player.get("active_buffs", [])
    if not isinstance(active, list):
        return ""
    return " · ".join(
        f"{str(buff.get('stat', '')).upper()} +{int(buff.get('amount', 0))} ({int(buff.get('remaining_turns', 0))} เทิร์น)"
        for buff in active
        if isinstance(buff, dict)
        and buff.get("stat") in {"atk", "def", "spd", "ref"}
        and int(buff.get("amount", 0)) > 0
        and int(buff.get("remaining_turns", 0)) > 0
    )


def _tick_battle_buffs(battle: dict) -> list[str]:
    """Advance player and monster buffs after a full turn and remove expired bonuses."""
    states = battle.get("players", {}) if battle.get("party_mode") else {
        str(battle.get("player_id")): battle.get("player", {})
    }
    buff_targets = [state for state in states.values() if isinstance(state, dict)]
    if isinstance(battle.get("mob"), dict):
        buff_targets.append(battle["mob"])
    turn = max(1, int(battle.get("turn", 1)))
    expired = []
    for state in buff_targets:
        active = state.get("active_buffs", [])
        if not isinstance(active, list):
            continue
        remaining_buffs = []
        for buff in active:
            if not isinstance(buff, dict):
                continue
            stat = str(buff.get("stat", "")).lower()
            if stat not in {"atk", "def", "spd", "ref"}:
                continue
            if int(buff.get("applied_turn", turn)) >= turn:
                remaining_buffs.append(buff)
                continue
            amount = max(0, int(buff.get("amount", 0)))
            turns_left = max(0, int(buff.get("remaining_turns", 0)) - 1)
            if turns_left:
                buff["remaining_turns"] = turns_left
                remaining_buffs.append(buff)
            else:
                state[stat] = max(0, int(state.get(stat, 0)) - amount)
                actor_name = state.get("name") or "มอนสเตอร์/ผู้เล่น"
                expired.append(f"{actor_name} หมดบัพ {stat.upper()} +{amount}")
        state["active_buffs"] = remaining_buffs
    expired.extend(_tick_custom_statuses(battle))
    return expired


def _status_definitions() -> dict:
    try:
        raw = data._load_json("combat_statuses", {})
    except Exception:
        log.exception("Could not load combat status definitions")
        return {}
    return raw if isinstance(raw, dict) else {}


def _safe_int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


STATUS_EFFECT_INFO = {
    "freeze": ("❄️ แช่แข็ง", "เป้าหมายโจมตีและใช้สกิลไม่ได้"),
    "block_attack": ("🛡️ ปิดผนึกการโจมตี", "เป้าหมายโจมตีปกติไม่ได้ แต่ยังใช้สกิลได้"),
    "silence": ("🔇 ใบ้เวท", "เป้าหมายใช้สกิลไม่ได้ แต่ยังโจมตีปกติได้"),
    "stun": ("💫 สตัน", "เป้าหมายทำแอ็กชันไม่ได้"),
    "poison": ("☠️ พิษ", "เป้าหมายเสีย HP ทุกเทิร์นตามค่าความแรงที่กำหนด"),
    "damage_over_time": ("💥 โจมตีซ้ำ", "โจมตีหลายครั้งในเทิร์นเดียว แล้วทำซ้ำตามจำนวนเทิร์นที่กำหนด"),
}


def _store_custom_status(
    status_id: str,
    name: str,
    effect: str,
    duration: int,
    potency: int,
    repeat_count: int = 1,
) -> tuple[str, dict]:
    key = status_id.strip().casefold()
    clean_name = name.strip()
    if not re.fullmatch(r"[a-z0-9_-]{2,32}", key):
        raise ValueError("รหัสสถานะต้องเป็น a-z, 0-9, _ หรือ - และยาว 2–32 ตัว")
    if not clean_name or len(clean_name) > 60:
        raise ValueError("ชื่อสถานะต้องมีความยาว 1–60 ตัวอักษร")
    if effect not in STATUS_EFFECT_INFO:
        raise ValueError("ชนิดสถานะไม่ถูกต้อง กรุณาเลือกจากรายการ")
    if not 1 <= int(duration) <= 20:
        raise ValueError("ระยะเวลาต้องอยู่ระหว่าง 1–20 เทิร์น")
    if effect in {"poison", "damage_over_time"} and not 1 <= int(potency) <= 100000:
        raise ValueError("ความเสียหายต่อครั้งต้องอยู่ระหว่าง 1–100,000 HP")
    if effect == "damage_over_time" and not 1 <= int(repeat_count) <= 20:
        raise ValueError("จำนวนครั้งที่โจมตีต่อเทิร์นต้องอยู่ระหว่าง 1–20 ครั้ง")

    definitions = _status_definitions()
    definitions[key] = {
        "name": clean_name,
        "effect": effect,
        "duration_turns": int(duration),
        "potency": int(potency) if effect in {"poison", "damage_over_time"} else 0,
        "repeat_count": int(repeat_count) if effect == "damage_over_time" else 1,
    }
    data._save_json("combat_statuses", definitions)
    return key, definitions[key]


def _status_preview_embed(effect: Optional[str] = None) -> discord.Embed:
    lines = [f"{label} — {description}" for label, description in STATUS_EFFECT_INFO.values()]
    chosen = STATUS_EFFECT_INFO.get(effect) if effect else None
    embed = discord.Embed(
        title="✦ 🧿 ห้องปรุงแต่งสถานะต่อสู้ ✦",
        description=(
            "สร้างเอฟเฟกต์สำหรับสกิลอาวุธ มอนสเตอร์ และบอส\n"
            "━━━━━━━━━━━━━━━━━━━━\n"
            "**วิธีใช้งาน**　① เลือกเอฟเฟกต์　② กรอกข้อมูล　③ บันทึก"
        ),
        color=discord.Color.from_rgb(124, 76, 205),
    )
    embed.add_field(name="📚 เอฟเฟกต์ที่เลือกได้", value="\n".join(lines), inline=False)
    if chosen:
        embed.add_field(name="🎯 เอฟเฟกต์ที่เลือก", value=f"**{chosen[0]}**\n{chosen[1]}", inline=False)
        if effect == "damage_over_time":
            embed.add_field(
                name="💥 วิธีคิดดาเมจซ้ำ",
                value="ตั้งจำนวนครั้งที่ตีในหนึ่งเทิร์น + ดาเมจต่อครั้ง แล้วกำหนดว่าสถานะอยู่กี่เทิร์น",
                inline=False,
            )
    embed.set_footer(text="จำนวนครั้ง = ฮิตในหนึ่งเทิร์น · ระยะเวลา = จำนวนเทิร์นที่สถานะคงอยู่")
    return embed


class StatusCreateModal(discord.ui.Modal, title="สร้างสถานะต่อสู้"):
    status_id = discord.ui.TextInput(
        label="รหัสสถานะ (อังกฤษ)", placeholder="เช่น frozen, poison_burn", min_length=2, max_length=32
    )
    name = discord.ui.TextInput(
        label="ชื่อที่ผู้เล่นจะเห็น", placeholder="เช่น แช่แข็ง, คำสาปเพลิง", min_length=1, max_length=60
    )
    duration = discord.ui.TextInput(
        label="ระยะเวลา (จำนวนเทิร์น)", placeholder="1 ถึง 20", default="2", min_length=1, max_length=2
    )
    potency = discord.ui.TextInput(
        label="ดาเมจต่อครั้ง (กรอกเฉพาะพิษ/โจมตีซ้ำ)", placeholder="HP ที่เสียต่อครั้ง", default="5", required=False, max_length=6
    )
    repeat_count = discord.ui.TextInput(
        label="จำนวนฮิตต่อเทิร์น (เฉพาะโจมตีซ้ำ)", placeholder="1–20 ครั้ง เช่น 3 = ตี 3 ฮิตในเทิร์นเดียว", default="", required=False, max_length=2
    )

    def __init__(self, effect: str):
        title = "ตั้งค่าการโจมตีซ้ำ" if effect == "damage_over_time" else "ตั้งค่าสถานะต่อสู้"
        super().__init__(title=title, timeout=300)
        self.effect = effect
        if effect == "damage_over_time":
            self.duration.label = "สถานะอยู่กี่เทิร์น (1–20)"
            self.duration.placeholder = "จำนวนเทิร์นที่โจมตีซ้ำ"
            self.potency.label = "ดาเมจต่อการโจมตี 1 ครั้ง (HP)"
            self.potency.placeholder = "เช่น 10 HP ต่อครั้ง"
            self.repeat_count.label = "โจมตีกี่ครั้งใน 1 เทิร์น (1–20)"
            self.repeat_count.placeholder = "เช่น 3 = ตี 3 ครั้งในเทิร์นเดียว"
        elif effect == "poison":
            self.potency.label = "ความเสียหายจากพิษต่อเทิร์น (HP)"
        self.potency.default = "5" if effect in {"poison", "damage_over_time"} else ""
        self.repeat_count.default = "1" if effect == "damage_over_time" else ""

    async def on_submit(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
        try:
            duration = int(str(self.duration.value).strip())
            potency = int(str(self.potency.value or "0").strip()) if self.effect in {"poison", "damage_over_time"} else 0
            repeat_count = int(str(self.repeat_count.value or "1").strip()) if self.effect == "damage_over_time" else 1
            key, definition = _store_custom_status(
                str(self.status_id.value), str(self.name.value), self.effect, duration, potency, repeat_count
            )
        except ValueError as error:
            return await interaction.response.send_message(f"❌ {error}", ephemeral=True)
        except Exception:
            log.exception("Could not save custom combat status from modal")
            return await interaction.response.send_message("❌ บันทึกสถานะไม่สำเร็จ กรุณาลองใหม่ครับ", ephemeral=True)

        label, effect_description = STATUS_EFFECT_INFO[self.effect]
        embed = discord.Embed(
            title="✅ สร้างสถานะสำเร็จ",
            description=f"**{definition['name']}** (`{key}`)",
            color=discord.Color.green(),
        )
        embed.add_field(name="ผลของสถานะ", value=f"{label}\n{effect_description}", inline=False)
        embed.add_field(name="ระยะเวลาสถานะ", value=f"{duration} เทิร์น", inline=True)
        if self.effect in {"poison", "damage_over_time"}:
            damage_label = "ดาเมจต่อครั้ง" if self.effect == "damage_over_time" else "ดาเมจต่อเทิร์น"
            embed.add_field(name=damage_label, value=f"{potency} HP", inline=True)
            if self.effect == "damage_over_time":
                embed.add_field(name="จำนวนครั้งต่อเทิร์น", value=f"{repeat_count} ครั้ง", inline=True)
                total_damage = duration * potency * repeat_count
                embed.add_field(name="ดาเมจรวมสูงสุด", value=f"{total_damage:,} HP\n_(ถ้าเป้าหมายมี HP เพียงพอ)_", inline=False)
        embed.set_footer(text=f"นำรหัส {key} ไปเลือกใช้ตอนสร้างสกิลอาวุธ มอนสเตอร์ หรือบอส")
        await interaction.response.send_message(embed=embed, ephemeral=True)


class StatusEffectSelect(discord.ui.Select):
    def __init__(self):
        options = [
            discord.SelectOption(label=label, value=effect, description=description, emoji=label.split()[0])
            for effect, (label, description) in STATUS_EFFECT_INFO.items()
        ]
        super().__init__(placeholder="① เลือกชนิดสถานะ…", min_values=1, max_values=1, options=options)

    async def callback(self, interaction: discord.Interaction):
        view = self.view
        if not isinstance(view, StatusCreatorView):
            return await interaction.response.send_message("แผงสร้างสถานะหมดอายุแล้วครับ", ephemeral=True)
        view.selected_effect = self.values[0]
        for child in view.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = False
        await interaction.response.edit_message(embed=_status_preview_embed(view.selected_effect), view=view)


class StatusCreatorView(discord.ui.View):
    def __init__(self, owner_id: int):
        super().__init__(timeout=300)
        self.owner_id = owner_id
        self.selected_effect: Optional[str] = None
        self.add_item(StatusEffectSelect())

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("แผงนี้เป็นของผู้ดูแลที่เปิดใช้งานเท่านั้นครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="กรอกข้อมูลสถานะ", style=discord.ButtonStyle.primary, emoji="📝", disabled=True)
    async def open_form(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.selected_effect:
            return await interaction.response.send_message("เลือกชนิดสถานะก่อนครับ", ephemeral=True)
        await interaction.response.send_modal(StatusCreateModal(self.selected_effect))

    @discord.ui.button(label="ปิดแผง", style=discord.ButtonStyle.secondary, emoji="✖️", row=1)
    async def close_panel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            embed=discord.Embed(
                title="✅ ปิดแผงสร้างสถานะแล้ว",
                description="เปิด `/status_panel` ใหม่ได้ทุกเมื่อครับ",
                color=discord.Color.from_rgb(95, 105, 120),
            ),
            view=None,
        )


def _apply_custom_status(target: dict, status_id: object, duration: Optional[int] = None, current_turn: int = 0) -> Optional[str]:
    key = str(status_id or "").strip().casefold()
    definition = _status_definitions().get(key)
    if not isinstance(definition, dict):
        return None
    configured_turns = int(duration) if duration is not None and int(duration) > 0 else int(definition.get("duration_turns", 2))
    turns = max(1, min(20, configured_turns))
    active = target.setdefault("custom_statuses", [])
    if not isinstance(active, list):
        active = target["custom_statuses"] = []
    # Reapplying a status refreshes its duration instead of stacking duplicate effects.
    existing = next((entry for entry in active if isinstance(entry, dict) and entry.get("id") == key), None)
    payload = {
        "id": key,
        "name": str(definition.get("name") or key)[:60],
        "effect": str(definition.get("effect") or "block_attack"),
        "potency": max(0, int(definition.get("potency", 0))),
        "repeat_count": max(1, min(20, int(definition.get("repeat_count", 1)))),
        "remaining_turns": turns,
        "applied_turn": max(0, int(current_turn)),
    }
    if existing is not None:
        existing.update(payload)
    else:
        active.append(payload)
    duration_label = (
        f"ตี {payload['repeat_count']} ครั้ง/เทิร์น · {turns} เทิร์น"
        if payload["effect"] == "damage_over_time"
        else f"{turns} เทิร์น"
    )
    return f"**{payload['name']}** ({duration_label})"


def _status_action_block(player: dict, action: str) -> Optional[str]:
    labels = {"attack": "โจมตี", "skill": "ใช้สกิล", "item": "ใช้ไอเทม", "dodge": "หลบ", "run": "หนี"}
    statuses = player.get("custom_statuses", [])
    if not isinstance(statuses, list):
        return None
    for status in statuses:
        if not isinstance(status, dict):
            continue
        effect = str(status.get("effect", ""))
        blocked = {
            "freeze": {"attack", "skill"},
            "block_attack": {"attack"},
            "silence": {"skill"},
            "stun": {"attack", "skill", "item", "dodge", "run"},
        }.get(effect, set())
        if action in blocked:
            return f"❄️ **{player.get('name', 'ตัวละคร')}** ติดสถานะ **{status.get('name', 'ผิดปกติ')}** จึง{labels[action]}ไม่ได้ (เหลือ {status.get('remaining_turns', 1)} เทิร์น)"
    return None


def _try_apply_skill_status(target: dict, skill: dict, current_turn: int = 0) -> Optional[str]:
    key = skill.get("status_id")
    if not key:
        return None
    try:
        chance = max(0.0, min(100.0, float(skill.get("status_chance", 100))))
    except (TypeError, ValueError):
        chance = 100.0
    if random.random() * 100 >= chance:
        return None
    try:
        duration = int(skill.get("status_turns", 0)) or None
    except (TypeError, ValueError):
        duration = None
    return _apply_custom_status(target, key, duration, current_turn)


def _tick_custom_statuses(battle: dict) -> list[str]:
    states = battle.get("players", {}) if battle.get("party_mode") else {
        str(battle.get("player_id")): battle.get("player", {})
    }
    targets = [state for state in states.values() if isinstance(state, dict)]
    mob = battle.get("mob")
    if isinstance(mob, dict):
        targets.append(mob)
    lines = []
    for target in targets:
        active = target.get("custom_statuses", [])
        if not isinstance(active, list):
            continue
        remaining = []
        for status in active:
            if not isinstance(status, dict):
                continue
            turns = max(0, int(status.get("remaining_turns", 0)))
            if int(status.get("applied_turn", 0)) >= max(1, int(battle.get("turn", 1))):
                remaining.append(status)
                continue
            if status.get("effect") in {"poison", "damage_over_time"}:
                damage_per_hit = max(1, int(status.get("potency", 1)))
                repeat_count = max(1, min(20, int(status.get("repeat_count", 1)))) if status.get("effect") == "damage_over_time" else 1
                total_damage = damage_per_hit * repeat_count
                current_hp = max(0, int(target.get("hp", 0)))
                actual_damage = min(current_hp, total_damage)
                target["hp"] = current_hp - actual_damage
                icon = "☠️" if status.get("effect") == "poison" else "💥"
                attack_detail = f"`{repeat_count} ครั้ง × {damage_per_hit} HP` รวม " if repeat_count > 1 else ""
                lines.append(f"{icon} **{target.get('name', mob.get('name', 'ผู้เล่น') if target is mob else 'ผู้เล่น')}** ถูกสถานะ **{status.get('name', 'โจมตีซ้ำ')}** {attack_detail}ทำดาเมจ `{actual_damage}`")
            turns -= 1
            if turns > 0:
                status["remaining_turns"] = turns
                remaining.append(status)
            else:
                lines.append(f"✨ สถานะ **{status.get('name', status.get('id', 'สถานะ'))}** ของ {target.get('name', 'เป้าหมาย')} หมดลงแล้ว")
        target["custom_statuses"] = remaining
    return lines


def _active_status_text(target: dict) -> str:
    active = target.get("custom_statuses", [])
    if not isinstance(active, list):
        return ""
    return " · ".join(
        (
            f"{s.get('name', s.get('id'))} ({max(1, min(20, int(s.get('repeat_count', 1))))} ฮิต/เทิร์น · เหลือ {s.get('remaining_turns', 0)} เทิร์น)"
            if s.get("effect") == "damage_over_time"
            else f"{s.get('name', s.get('id'))} ({s.get('remaining_turns', 0)} เทิร์น)"
        )
        for s in active if isinstance(s, dict) and int(s.get("remaining_turns", 0)) > 0
    )

def _calc_damage(atk: float, defense: float, multiplier: float = 1.0) -> int:
    raw = (atk * multiplier) - (defense * 0.4)
    return max(1, int(round(raw)))


def _roll_dodge_score(ref: int, spd: int) -> float:
    # แต้มหลบคำนวณจากค่า REF + โบนัสเล็กน้อยจาก SPD + ลูกเต๋า (0.0 - 4.0)
    base = (ref * 0.15) + (spd * 0.05) + random.uniform(0.0, 4.0)
    return round(base, 2)


def _check_dodge_success(dodge_score: float, dodge_req: float) -> bool:
    # กติกา: แต้มหลบต้อง "มากกว่า" แต้มเงื่อนไขของสกิล เช่น รัศมี 2m ต้องหลบได้ > 2 แต้ม
    return dodge_score > dodge_req


def _monster_dodge_chance(mob: dict) -> float:
    """Calculate monster evasion from its REF and SPD, capped for balance."""
    try:
        ref = max(0.0, float(mob.get("ref", 0)))
        spd = max(0.0, float(mob.get("spd", 0)))
    except (TypeError, ValueError):
        ref = spd = 0.0
    return max(0.0, min(45.0, ref * 1.2 + spd * 0.3))


def _monster_dodges(mob: dict) -> tuple[bool, float]:
    chance = _monster_dodge_chance(mob)
    return random.random() * 100 < chance, chance


def _critical_damage(player: dict, damage: int, *, dodged: bool = False, extra_chance: float = 0) -> tuple[int, str]:
    try:
        base_chance = float(data.get_luck_bonuses(player)[0])
    except (AttributeError, IndexError, TypeError, ValueError):
        base_chance = 0.0
    chance = max(0.0, min(100.0, base_chance + max(0.0, extra_chance)))
    if not dodged and random.random() * 100 < chance:
        return damage * 2, f" 💥 **คริติคอล!** ({chance:g}%)"
    return damage, ""


def _valid_image_url(value) -> Optional[str]:
    """Return an absolute HTTP(S) image URL, or None for invalid stored values."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if not value or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
            return None
        _ = parsed.port  # Raises ValueError for malformed ports.
    except ValueError:
        return None
    return value


def _monster_image_file(image_ref: object) -> Optional[discord.File]:
    """Resolve a local monster image, including older gallery-ID records."""
    if not isinstance(image_ref, str) or not image_ref.strip():
        return None
    try:
        base = (Path(__file__).resolve().parent.parent / "monster_images").resolve()
        ref = Path(image_ref.strip())
        candidates = []
        if ref.is_absolute():
            candidates.append(ref.resolve())
        else:
            candidates.extend([
                (Path.cwd() / ref).resolve(),
                (base / ref.name).resolve(),
            ])

        for path in candidates:
            if path != base and base in path.parents and path.is_file():
                return discord.File(path, filename=path.name)

        # Older monster records may keep the gallery ID rather than the file path.
        gallery = data._load_json("monster_images", {})
        image_info = gallery.get(image_ref.strip()) if isinstance(gallery, dict) else None
        if isinstance(image_info, dict) and isinstance(image_info.get("file"), str):
            path_ref = Path(image_info["file"])
            path = (Path.cwd() / path_ref).resolve() if not path_ref.is_absolute() else path_ref.resolve()
            if path != base and base in path.parents and path.is_file():
                return discord.File(path, filename=path.name)
    except (OSError, RuntimeError, ValueError):
        log.exception("Could not resolve monster image %r", image_ref)
    return None


def _player_avatar_file(player: dict) -> Optional[discord.File]:
    """Open a saved character portrait from the player_avatars directory."""
    ref = player.get("avatar_file")
    if not isinstance(ref, str) or not ref.strip():
        return None
    try:
        base = (Path(__file__).resolve().parent.parent / "player_avatars").resolve()
        path_ref = Path(ref.strip())
        candidates = [path_ref.resolve()] if path_ref.is_absolute() else [
            (Path.cwd() / path_ref).resolve(),
            (base / path_ref.name).resolve(),
        ]
        for path in candidates:
            if path != base and base in path.parents and path.is_file():
                return discord.File(path, filename=f"player_{path.name}")
    except (OSError, RuntimeError, ValueError):
        log.exception("Could not resolve player avatar %r", ref)
    return None


def _weapon_skill_list(item: object) -> list[dict]:
    if not isinstance(item, dict):
        return []
    skills = item.get("weapon_skills")
    if isinstance(skills, list) and skills:
        return [dict(skill) for skill in skills if isinstance(skill, dict)]
    legacy = item.get("weapon_skill")
    return [dict(legacy)] if isinstance(legacy, dict) else []


def _weapon_attack_cooldown(item: object) -> float:
    try:
        value = float(item.get("attack_cooldown_seconds", ACTION_COOLDOWN_SECONDS)) if isinstance(item, dict) else ACTION_COOLDOWN_SECONDS
    except (TypeError, ValueError):
        value = ACTION_COOLDOWN_SECONDS
    return max(0.1, min(60.0, value))

def _meter(value: int, maximum: int, *, filled: str, empty: str, width: int = 8) -> str:
    maximum = max(1, int(maximum))
    value = max(0, min(maximum, int(value)))
    count = round(value / maximum * width)
    return filled * count + empty * (width - count)


def _percent(value: int, maximum: int) -> int:
    return round(max(0, min(maximum, int(value))) / max(1, int(maximum)) * 100)


def _display_name(value: object) -> str:
    name = discord.utils.escape_markdown(str(value or "ตัวละคร"))
    return name.replace("@", "＠")[:80]


def build_battle_embed(battle: dict) -> discord.Embed:
    mob = battle["mob"]
    player = battle["player"]
    party_mode = bool(battle.get("party_mode"))
    source = str(battle.get("source", "hunt"))
    mode_label = "ปาร์ตี้ออกล่า" if party_mode else {
        "hunt": "ออกล่ามอนสเตอร์",
        "ambush": "ซุ้มโจมตี",
        "puppet": "ออกล่ามอนสเตอร์",
    }.get(source, "ฉากต่อสู้")
    color = discord.Color.from_rgb(190, 65, 75) if source == "ambush" else (
        discord.Color.from_rgb(100, 115, 235) if party_mode else discord.Color.from_rgb(190, 135, 55)
    )
    mob_name = _display_name(mob.get("name", "มอนสเตอร์"))
    player_name = _display_name(player.get("name", "ผู้เล่น"))
    instruction = (
        f"สมาชิกเลือกได้คนละ 1 แอ็กชันต่อรอบ • มอนสเตอร์สวนกลับเมื่อทุกคนเลือกแล้ว หรือไม่มีใครกดต่อ {IDLE_MONSTER_TURN_SECONDS:g} วินาที"
        if party_mode else (
            "เลือกการกระทำจากปุ่มด้านล่างเพื่อดำเนินเทิร์นต่อไป"
            if battle.get("controlled_by_admin")
            else f"เลือกแอ็กชันได้จากปุ่มด้านล่าง · หากไม่มีการกดภายใน {IDLE_MONSTER_TURN_SECONDS:g} วินาที มอนสเตอร์จะเริ่มเทิร์นเอง"
        )
    )
    embed = discord.Embed(
        title=f"⚔️ {mode_label}",
        description=(
            f"## {player_name}  ⚔️  {mob_name}\n"
            f"{instruction}\n⏱️ โจมตีใช้คูลดาวน์ตามอาวุธ · แอ็กชันอื่น {ACTION_COOLDOWN_SECONDS:g} วินาที\n\n"
            "📜 *บันทึกการต่อสู้จะปรากฏเป็นการ์ดข้อความใหม่ด้านล่าง*"
        ),
        color=color,
    )
    embed.set_author(name="DRAGON FANTASY  ·  COMBAT")

    turn = max(1, int(battle.get("turn", 1)))
    embed.add_field(
        name=f"📍 เทิร์นที่ {turn}",
        value="เลือกการกระทำจากปุ่มใต้การ์ดนี้" if not battle.get("finished") else "🏁 การต่อสู้สิ้นสุดแล้ว",
        inline=False,
    )

    if party_mode:
        rows = []
        for member in battle.get("players", {}).values():
            if member.get("retreated"):
                status = "🏃 ถอนตัว"
            elif int(member.get("hp", 0)) <= 0:
                status = "💀 หมดสภาพ"
            else:
                status = "🟢 พร้อมสู้"
            name = _display_name(member.get("name"))
            hp, max_hp = int(member.get("hp", 0)), max(1, int(member.get("max_hp", 1)))
            mp, max_mp = int(member.get("mp", 0)), max(1, int(member.get("max_mp", 1)))
            active_buffs = _active_buff_text(member)
            active_statuses = _active_status_text(member)
            rows.append(
                f"{status} **{name}** · Lv.{int(member.get('level', 1))}\n"
                f"❤️ HP {_meter(hp, max_hp, filled='🟩', empty='⬛', width=10)} `{max(0, hp)}/{max_hp}` · {_percent(hp, max_hp)}%\n"
                f"💧 MP {_meter(mp, max_mp, filled='🟦', empty='⬛', width=10)} `{max(0, mp)}/{max_mp}` · {_percent(mp, max_mp)}%\n"
                f"⚔️ `{int(member.get('atk', 0))}`  🛡️ `{int(member.get('def', 0))}`  "
                f"💨 `{int(member.get('spd', 0))}`  🌀 `{int(member.get('ref', 0))}`  ⏱️ ตี `{_weapon_attack_cooldown(data.ITEMS.get(member.get('weapon'), {})):g}s`"
                + (f"\n✨ บัพ: {active_buffs}" if active_buffs else "")
                + (f"\n🧿 สถานะ: {active_statuses}" if active_statuses else "")
            )
        roster = "\n\n".join(rows) or "ไม่มีสมาชิกในฉากต่อสู้"
        embed.add_field(name=f"👥 สมาชิกปาร์ตี้ · {len(rows)} คน", value=roster[:1024], inline=True)
    else:
        name = _display_name(player.get("name"))
        hp, max_hp = int(player.get("hp", 0)), max(1, int(player.get("max_hp", 1)))
        mp, max_mp = int(player.get("mp", 0)), max(1, int(player.get("max_mp", 1)))
        active_buffs = _active_buff_text(player)
        active_statuses = _active_status_text(player)
        embed.add_field(
            name=f"🧙 ผู้เล่น · Lv.{int(player.get('level', 1))}",
            value=(
                f"**{name}** · {player.get('class_key', 'นักผจญภัย')}\n"
                f"❤️ HP {_meter(hp, max_hp, filled='🟩', empty='⬛', width=10)} `{max(0, hp)}/{max_hp}` · {_percent(hp, max_hp)}%\n"
                f"💧 MP {_meter(mp, max_mp, filled='🟦', empty='⬛', width=10)} `{max(0, mp)}/{max_mp}` · {_percent(mp, max_mp)}%\n\n"
                f"⚔️ ATK `{int(player.get('atk', 0))}`  ·  🛡️ DEF `{int(player.get('def', 0))}`\n"
                f"💨 SPD `{int(player.get('spd', 0))}`  🌀 REF `{int(player.get('ref', 0))}`"
                + (f"\n✨ บัพที่ทำงาน: {active_buffs}" if active_buffs else "")
                + (f"\n🧿 สถานะ: {active_statuses}" if active_statuses else "")
            ),
            inline=True,
        )

    mob_hp, mob_max_hp = int(mob.get("hp", 0)), max(1, int(mob.get("max_hp", 1)))
    mob_buffs = _active_buff_text(mob)
    mob_statuses = _active_status_text(mob)
    embed.add_field(
        name=f"👾 มอนสเตอร์ · Lv.{int(mob.get('level', 1))}",
        value=(
            f"**{mob_name}**\n"
            f"❤️ HP {_meter(mob_hp, mob_max_hp, filled='🟥', empty='⬛', width=10)} `{max(0, mob_hp)}/{mob_max_hp}` · {_percent(mob_hp, mob_max_hp)}%\n\n"
            f"⚔️ ATK `{int(mob.get('atk', 0))}`  ·  🛡️ DEF `{int(mob.get('def', 0))}`\n"
            f"💨 SPD `{int(mob.get('spd', 0))}`  🌀 REF `{int(mob.get('ref', 0))}`\n"
            f"🌀 โอกาสหลบ `{_monster_dodge_chance(mob):.1f}%`"
            + (f"\n✨ บัพที่ทำงาน: {mob_buffs}" if mob_buffs else "")
            + (f"\n🧿 สถานะ: {mob_statuses}" if mob_statuses else "")
        ),
        inline=True,
    )

    pending = battle.get("pending_skill")
    if isinstance(pending, dict):
        skill_name = _display_name(pending.get("name", "สกิล"))
        radius = pending.get("radius_m", 2.0)
        dodge_req = pending.get("dodge_req", radius)
        embed.add_field(
            name="⚠️ ระวังสกิลที่กำลังเล็ง",
            value=f"**{skill_name}** · รัศมี `{radius}m` · หลบให้ได้มากกว่า `{dodge_req}` แต้ม",
            inline=False,
        )

    attack_cooldown = _weapon_attack_cooldown(data.ITEMS.get(player.get("weapon"), {}))
    embed.set_footer(text=f"⚔️ คูลดาวน์ตี {attack_cooldown:g} วิ  ·  แอ็กชันอื่น {ACTION_COOLDOWN_SECONDS:g} วิ  ·  ฉาก {battle.get('id', '—')}")
    image_url = _valid_image_url(mob.get("image"))
    if image_url:
        # Show the monster artwork prominently during combat instead of as a small icon.
        embed.set_image(url=image_url)
    elif battle.get("monster_image_attachment"):
        embed.set_image(url=f"attachment://{battle['monster_image_attachment']}")
    player_avatar_url = _valid_image_url(player.get("avatar_url"))
    if player_avatar_url:
        embed.set_thumbnail(url=player_avatar_url)
    elif battle.get("player_avatar_attachment"):
        embed.set_thumbnail(url=f"attachment://{battle['player_avatar_attachment']}")
    return embed


def build_battle_event_embed(battle: dict, event_text: str) -> discord.Embed:
    """Create a compact, color-coded card for one public combat event."""
    line = str(event_text or "").strip()
    icon = line[:2]
    mob_bold = f"**{_display_name(battle.get('mob', {}).get('name'))}**"
    player_bold = f"**{_display_name(battle.get('player', {}).get('name'))}**"
    if line.startswith(("🏆", "💀")):
        color = discord.Color.from_rgb(205, 155, 65)
        title = "สรุปการต่อสู้"
    elif line.startswith("🌫️"):
        color = discord.Color.from_rgb(115, 125, 145)
        title = "สถานะการต่อสู้"
    elif line.startswith(("💨", "🌀", "🚫")):
        color = discord.Color.from_rgb(75, 135, 195)
        title = "ผลการหลบ / เคลื่อนไหว"
    elif mob_bold in line:
        color = discord.Color.from_rgb(190, 70, 75)
        title = "การกระทำของมอนสเตอร์"
    elif player_bold in line or line.startswith(("✨", "⚔️", "🧪", "🏃")):
        color = discord.Color.from_rgb(70, 160, 115)
        title = "การกระทำของผู้เล่น"
    elif line.startswith(("💥", "🔥", "👾", "⚠️", "🛡️")):
        color = discord.Color.from_rgb(190, 70, 75)
        title = "มอนสเตอร์โจมตี"
    else:
        color = discord.Color.from_rgb(120, 105, 175)
        title = "บันทึกการต่อสู้"

    embed = discord.Embed(description=line[:4000], color=color)
    embed.set_author(name=f"{icon}  {title}")
    embed.set_footer(text=f"{_display_name(battle.get('player', {}).get('name'))}  ⚔️  {_display_name(battle.get('mob', {}).get('name'))}")
    return embed


async def _monster_auto_turn(battle: dict, target: Optional[dict] = None) -> str:
    mob = battle["mob"]
    player = target or battle["player"]
    blocked = _status_action_block(mob, "attack")
    if blocked:
        return f"🧿 {blocked} จึงไม่สามารถโจมตีในเทิร์นนี้ได้"
    skills = mob.get("skills", [])
    if not isinstance(skills, list):
        skills = []
    if _status_action_block(mob, "skill"):
        skills = []
    turn = max(1, int(battle.get("turn", 1)))
    skill_cooldowns = battle.setdefault("mob_skill_cooldowns", {})
    if not isinstance(skill_cooldowns, dict):
        skill_cooldowns = battle["mob_skill_cooldowns"] = {}

    # Each ready skill rolls its own chance. If one or more activate, choose
    # randomly so the first skill in the saved list does not always dominate.
    ready_skills = []
    for index, skill in enumerate(skills):
        if not isinstance(skill, dict):
            continue
        ready_at = skill_cooldowns.get(str(index), 0)
        if isinstance(ready_at, (int, float)) and turn < ready_at:
            continue
        try:
            chance = float(skill.get("chance", 0.6))
        except (TypeError, ValueError):
            chance = 0.6
        if chance > 1:
            chance /= 100.0
        chance = max(0.0, min(1.0, chance))
        if random.random() < chance:
            ready_skills.append((index, skill))

    chosen_skill = None
    if ready_skills:
        selected_index, chosen_skill = random.choice(ready_skills)
        try:
            cooldown = max(0, min(100, int(chosen_skill.get("cooldown", 0))))
        except (TypeError, ValueError):
            cooldown = 0
        if cooldown:
            skill_cooldowns[str(selected_index)] = turn + cooldown + 1

    target_name = _display_name(player.get("name", "ผู้เล่น"))

    if chosen_skill and chosen_skill.get("type") == "buff":
        effect = apply_monster_buff(mob, chosen_skill, turn)
        flavor = str(chosen_skill.get("description") or "").strip()
        action = flavor or f"ใช้สกิลบัพ **{chosen_skill['name']}**"
        return f"✨ **{mob['name']}** {action} — {effect}!"

    if chosen_skill:
        radius_m = float(chosen_skill.get("radius_m", 2.0))
        dodge_req = float(chosen_skill.get("dodge_req", radius_m))
        dmg = _calc_damage(mob["atk"], player["def"], float(chosen_skill.get("multiplier", 1.4)))
        flavor = str(chosen_skill.get("description") or "").strip()
        action = flavor or f"ใช้สกิล **{chosen_skill['name']}**"

        if (player.get("dodging_next") if battle.get("party_mode") else battle.get("dodging_next")):
            if battle.get("party_mode"):
                player["dodging_next"] = False
            else:
                battle["dodging_next"] = False
            score = _roll_dodge_score(player["ref"], player["spd"])
            if _check_dodge_success(score, dodge_req):
                return f"🌀 **{mob['name']}** {action} ใส่ **{target_name}** (รัศมี `{radius_m}m`, เกณฑ์ `> {dodge_req}`) แต่หลบได้ `{score}` แต้ม -> **หลบพ้น!**"
            player["hp"] -= dmg
            status_line = _try_apply_skill_status(player, chosen_skill, turn)
            suffix = f"\n🧿 ติดสถานะ {status_line}" if status_line else ""
            return f"💥 **{mob['name']}** {action} ใส่ **{target_name}** (รัศมี `{radius_m}m`, เกณฑ์ `> {dodge_req}`) หลบได้ `{score}` แต้ม (**ไม่พ้นเกณฑ์**) โดน **{dmg}** ดาเมจ!{suffix}"

        player["hp"] -= dmg
        status_line = _try_apply_skill_status(player, chosen_skill, turn)
        suffix = f"\n🧿 ติดสถานะ {status_line}" if status_line else ""
        return f"🔥 **{mob['name']}** {action} ใส่ **{target_name}** (รัศมี `{radius_m}m`, หลบต้อง `> {dodge_req}`) ทำดาเมจ **{dmg}**!{suffix}"

    dmg = _calc_damage(mob["atk"], player["def"], 1.0)
    attack_text = str(mob.get("attack_text") or "พุ่งเข้าโจมตี").strip()
    if (player.get("dodging_next") if battle.get("party_mode") else battle.get("dodging_next")):
        if battle.get("party_mode"):
            player["dodging_next"] = False
        else:
            battle["dodging_next"] = False
        score = _roll_dodge_score(player["ref"], player["spd"])
        if _check_dodge_success(score, 1.5):
            return f"💨 **{mob['name']}** {attack_text} ใส่ **{target_name}** แต่หลบได้ `{score}` แต้ม (`> 1.5`) -> **หลบพ้น!**"
        half_dmg = max(1, dmg // 2)
        player["hp"] -= half_dmg
        status_line = _try_apply_skill_status(player, {
            "status_id": mob.get("attack_status_id"),
            "status_chance": mob.get("attack_status_chance", 100),
            "status_turns": mob.get("attack_status_turns", 0),
        }, turn)
        suffix = f"\n🧿 **{target_name}** ติดสถานะ {status_line}" if status_line else ""
        return f"🛡️ **{mob['name']}** {attack_text} ใส่ **{target_name}** หลบได้ `{score}` แต้ม (`<= 1.5`) โดนครึ่งหนึ่ง **{half_dmg}** ดาเมจ!{suffix}"

    player["hp"] -= dmg
    status_line = _try_apply_skill_status(player, {
        "status_id": mob.get("attack_status_id"),
        "status_chance": mob.get("attack_status_chance", 100),
        "status_turns": mob.get("attack_status_turns", 0),
    }, turn)
    suffix = f"\n🧿 **{target_name}** ติดสถานะ {status_line}" if status_line else ""
    return f"👾 **{mob['name']}** {attack_text} ใส่ **{target_name}** ทำดาเมจ **{dmg}**!{suffix}"


def _actor_state(battle: dict, interaction: discord.Interaction) -> dict:
    return battle["players"][str(interaction.user.id)] if battle.get("party_mode") else battle["player"]


def _persist_battle_players(battle: dict) -> None:
    players_db = data.load_players()
    states = battle.get("players", {}) if battle.get("party_mode") else {str(battle["player_id"]): battle["player"]}
    changed = False
    for uid, state in states.items():
        record = players_db.get(str(uid))
        if not isinstance(record, dict):
            continue
        record["hp"] = max(0, min(int(state["max_hp"]), int(state["hp"])))
        record["mp"] = max(0, min(int(state["max_mp"]), int(state["mp"])))
        changed = True
    if changed:
        data.save_players(players_db)


def _death_rest_guidance(user_id: int | str, guild_id: int | str | None) -> str:
    try:
        record = data.load_players().get(str(user_id), {})
    except Exception:
        record = {}
    last_rest = record.get("last_rest_channel_by_guild", {}) if isinstance(record, dict) else {}
    channel_id = last_rest.get(str(guild_id)) if isinstance(last_rest, dict) and guild_id is not None else None
    if not channel_id and isinstance(record, dict):
        channel_id = record.get("last_rest_channel_id")
    if channel_id:
        return f"☠️ คุณตายแล้ว พิมพ์ `/rest` ที่พักล่าสุด <#{channel_id}> เพื่อฟื้นฟู HP/MP"
    return "☠️ คุณตายแล้ว พิมพ์ `/rest` ในห้องพักที่ผู้ดูแลกำหนด เพื่อฟื้นฟู HP/MP"


def _award_monster_drops(mob: dict, players_db: dict, recipient_ids) -> list[str]:
    """Roll configured monster drops separately for each player, with their LUK bonus."""
    drops = mob.get("drops", [])
    if not isinstance(drops, list) or not drops:
        return []

    awarded: list[str] = []
    for uid in recipient_ids:
        record = players_db.get(str(uid))
        if not isinstance(record, dict):
            continue
        try:
            drop_bonus = max(0.0, min(500.0, float(data.get_luck_bonuses(record)[1])))
        except (AttributeError, IndexError, TypeError, ValueError):
            drop_bonus = 0.0
        inventory = record.get("inventory")
        for drop in drops[:25]:
            if not isinstance(drop, dict):
                continue
            item_name = str(drop.get("item") or "").strip()[:100]
            if not item_name:
                continue
            try:
                base_chance = max(0.0, min(100.0, float(drop.get("chance", 1)) * 100.0))
            except (TypeError, ValueError):
                base_chance = 0.0
            final_chance = min(100.0, base_chance * (1.0 + drop_bonus / 100.0))
            if random.random() * 100 >= final_chance:
                continue
            try:
                minimum = max(1, int(drop.get("min_qty", 1)))
                maximum = max(minimum, int(drop.get("max_qty", minimum)))
            except (TypeError, ValueError, OverflowError):
                minimum = maximum = 1
            quantity = random.randint(minimum, maximum)
            if isinstance(inventory, dict):
                stored_key = next((str(k) for k in inventory if str(k).casefold() == item_name.casefold()), item_name)
                try:
                    inventory[stored_key] = max(0, int(inventory.get(stored_key, 0))) + quantity
                except (TypeError, ValueError, OverflowError):
                    inventory[stored_key] = quantity
            elif isinstance(inventory, list):
                entry = next((x for x in inventory if isinstance(x, dict) and str(x.get("name", x.get("item", ""))).casefold() == item_name.casefold()), None)
                if entry is None:
                    inventory.append({"name": item_name, "qty": quantity})
                else:
                    try:
                        entry["qty"] = max(0, int(entry.get("qty", 0))) + quantity
                    except (TypeError, ValueError, OverflowError):
                        entry["qty"] = quantity
            else:
                inventory = record["inventory"] = {item_name: quantity}
            awarded.append(f"<@{uid}> ได้ **{discord.utils.escape_markdown(item_name)} ×{quantity}**")
    return awarded


def _battle_for_user(user_id: int | str):
    uid = str(user_id)
    return next((battle for battle in ACTIVE_BATTLES.values() if str(battle.get("player_id")) == uid or uid in battle.get("players", {})), None)


def _battle_card_files(battle: dict) -> list[discord.File]:
    """Reopen local artwork when the control card moves to a new message."""
    files = []
    if battle.get("monster_image_attachment"):
        image = _monster_image_file(battle.get("mob", {}).get("image"))
        if image:
            files.append(image)
    if battle.get("player_avatar_attachment"):
        image = _player_avatar_file(battle.get("player", {}))
        if image:
            files.append(image)
    return files


async def _publish_battle_card(battle: dict, channel, lines: list[str], *, finished: bool = False):
    """Publish events first, then move the controls below them."""
    lock = battle.setdefault("ui_lock", asyncio.Lock())
    async with lock:
        battle["ui_publishing"] = True
        try:
            old_message = battle.get("battle_message")
            if old_message is None and battle.get("message_id"):
                try:
                    old_message = await channel.fetch_message(int(battle["message_id"]))
                except discord.HTTPException:
                    log.warning("Could not fetch old battle card %s", battle.get("id"))

            for line in lines:
                if line.strip():
                    try:
                        await channel.send(embed=build_battle_event_embed(battle, line.strip()),
                                           allowed_mentions=discord.AllowedMentions.none())
                    except discord.HTTPException:
                        log.exception("Could not send combat event for battle %s", battle.get("id"))

            view = None if finished else battle.get("view")
            files = _battle_card_files(battle)
            kwargs = {"embed": build_battle_embed(battle), "view": view}
            if files:
                kwargs["files"] = files
            try:
                new_message = await channel.send(**kwargs)
            except discord.HTTPException:
                log.exception("Could not move battle card %s", battle.get("id"))
                if old_message:
                    try:
                        await old_message.edit(embed=build_battle_embed(battle), view=view)
                    except discord.HTTPException:
                        log.exception("Could not update fallback battle card %s", battle.get("id"))
                return
            battle["message_id"] = new_message.id
            battle["battle_message"] = new_message
            if view is not None:
                view.message = new_message
            if old_message and old_message.id != new_message.id:
                try:
                    await old_message.delete()
                except discord.HTTPException:
                    try:
                        await old_message.edit(view=None)
                    except discord.HTTPException:
                        log.warning("Could not retire old battle card %s", old_message.id)
        finally:
            battle["ui_publishing"] = False


class BattleView(discord.ui.View):
    def __init__(self, battle_id: str, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.battle_id = battle_id

    async def on_timeout(self):
        battle = ACTIVE_BATTLES.get(self.battle_id)
        task = battle.get("auto_turn_task") if isinstance(battle, dict) else None
        if task and not task.done():
            task.cancel()
        ACTIVE_BATTLES.pop(self.battle_id, None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        battle = ACTIVE_BATTLES.get(self.battle_id)
        if not battle:
            await interaction.response.send_message("การต่อสู้นี้จบลงหรือหมดอายุแล้วครับ", ephemeral=True)
            return False
        if battle.get("auto_turn_in_progress"):
            await interaction.response.send_message("มอนสเตอร์กำลังทำเทิร์นอยู่ รอสักครู่แล้วค่อยเลือกครับ", ephemeral=True)
            return False
        if battle.get("ui_publishing"):
            await interaction.response.send_message("กำลังอัปเดตฉากต่อสู้ครับ ลองกดอีกครั้ง", ephemeral=True)
            return False
        if (interaction.message and not interaction.message.flags.ephemeral
                and interaction.message.id != battle.get("message_id")):
            await interaction.response.send_message("แผงนี้หมดอายุแล้ว ใช้แผงต่อสู้ล่าสุดครับ", ephemeral=True)
            return False
        if battle.get("party_mode") and str(interaction.user.id) in battle["players"]:
            member = battle["players"][str(interaction.user.id)]
            if member["hp"] <= 0 or member.get("retreated"):
                await interaction.response.send_message("ตัวละครของคุณหมดสภาพการต่อสู้แล้วครับ", ephemeral=True)
                return False
            _schedule_idle_monster_turn(battle)
            return True
        if interaction.user.id != battle["player_id"]:
            await interaction.response.send_message("ปุ่มนี้เฉพาะผู้เล่นที่เป็นเจ้าของฉากต่อสู้ครับ", ephemeral=True)
            return False
        _schedule_idle_monster_turn(battle)
        return True

    async def _cooldown_check(self, interaction: discord.Interaction, battle: dict, *, weapon_attack: bool = False) -> bool:
        cooldown = None
        if weapon_attack:
            actor = _actor_state(battle, interaction)
            try:
                cooldown = float(actor.get("attack_cooldown_seconds", ACTION_COOLDOWN_SECONDS))
            except (TypeError, ValueError):
                cooldown = ACTION_COOLDOWN_SECONDS
        remaining = _consume_battle_action_cooldown(battle, interaction.user.id, cooldown)
        if remaining > 0:
            await interaction.response.send_message(
                f"⏱️ รออีก **{remaining:.1f} วินาที** แล้วค่อยเลือกการกระทำถัดไปครับ",
                ephemeral=True,
            )
            return False
        return True

    async def _status_check(self, interaction: discord.Interaction, battle: dict, action: str) -> bool:
        player = _actor_state(battle, interaction)
        message = _status_action_block(player, action)
        if message:
            await interaction.response.send_message(message, ephemeral=True)
            return False
        return True

    async def _render_battle(self, interaction: discord.Interaction, battle: dict, *, finished: bool = False):
        message = interaction.message
        from_menu = message is None or message.id != battle.get("message_id")
        await interaction.response.defer(ephemeral=from_menu, thinking=from_menu)
        channel = battle.get("channel_object") or interaction.channel
        if channel is None:
            if from_menu:
                await interaction.followup.send("ไม่พบห้องต่อสู้ครับ", ephemeral=True)
            return
        lines = str(battle.get("last_log") or "").splitlines()
        await _publish_battle_card(battle, channel, lines, finished=finished)
        if from_menu:
            await interaction.followup.send("อัปเดตหน้าต่อสู้แล้วครับ", ephemeral=True)

    async def _finish_check_and_render(self, interaction: discord.Interaction, battle: dict, log_msg: str):
        battle["last_log"] = log_msg
        mob = battle["mob"]
        player = battle["player"]

        if battle.get("party_mode"):
            uid = str(interaction.user.id)
            battle["acted"][uid] = battle["turn"]
            alive = [p for p in battle["players"].values() if p["hp"] > 0 and not p.get("retreated")]
            if mob["hp"] <= 0:
                mob["hp"] = 0
                reward = max(0, int(mob.get("gold", 0)))
                players_db = data.load_players()
                recipients = [pid for pid in battle["players"] if isinstance(players_db.get(pid), dict)]
                if recipients:
                    each, remainder = divmod(reward, len(recipients))
                    for index, pid in enumerate(recipients):
                        players_db[pid]["gold"] = max(0, int(players_db[pid].get("gold", 0))) + each + int(index < remainder)
                drop_lines = _award_monster_drops(mob, players_db, recipients)
                if recipients:
                    data.save_players(players_db)
                _persist_battle_players(battle)
                battle["last_log"] = f"{log_msg}\n🏆 ปาร์ตี้ชนะ **{mob['name']}**! แบ่ง {reward} Gold ให้สมาชิกแล้ว"
                if drop_lines:
                    battle["last_log"] += "\n🎁 ของดรอป: " + " · ".join(drop_lines[:12])
                ACTIVE_BATTLES.pop(self.battle_id, None)
                await self._render_battle(interaction, battle, finished=True)
                return
            if not alive:
                _persist_battle_players(battle)
                escaped = any(state.get("retreated") for state in battle["players"].values())
                battle["last_log"] = f"{log_msg}\n{'🏃 สมาชิกที่เหลือหนีออกจากฉากได้' if escaped else '💀 สมาชิกปาร์ตี้หมดสภาพทั้งหมด พ่ายแพ้ในการต่อสู้'}"
                if not escaped:
                    dead_ids = [pid for pid, state in battle["players"].items() if int(state.get("hp", 0)) <= 0]
                    if dead_ids:
                        battle["last_log"] += "\n" + "\n".join(
                            _death_rest_guidance(pid, interaction.guild_id) for pid in dead_ids[:8]
                        )
                ACTIVE_BATTLES.pop(self.battle_id, None)
                await self._render_battle(interaction, battle, finished=True)
                return
            living_ids = [pid for pid, state in battle["players"].items() if state["hp"] > 0 and not state.get("retreated")]
            if all(battle["acted"].get(pid) == battle["turn"] for pid in living_ids):
                target = battle["players"][random.choice(living_ids)]
                log_msg += "\n" + await _monster_auto_turn(battle, target)
                target_id = next((pid for pid, state in battle["players"].items() if state is target), None)
                if target_id is not None and int(target.get("hp", 0)) <= 0:
                    log_msg += "\n" + _death_rest_guidance(target_id, interaction.guild_id)
                expired_buffs = _tick_battle_buffs(battle)
                if expired_buffs:
                    log_msg += "\n⏳ " + " · ".join(expired_buffs)
                if mob["hp"] <= 0:
                    mob["hp"] = 0
                    reward = max(0, int(mob.get("gold", 0)))
                    players_db = data.load_players()
                    recipients = [pid for pid in battle["players"] if isinstance(players_db.get(pid), dict)]
                    if recipients:
                        each, remainder = divmod(reward, len(recipients))
                        for index, pid in enumerate(recipients):
                            players_db[pid]["gold"] = max(0, int(players_db[pid].get("gold", 0))) + each + int(index < remainder)
                    drop_lines = _award_monster_drops(mob, players_db, recipients)
                    if recipients:
                        data.save_players(players_db)
                    _persist_battle_players(battle)
                    battle["last_log"] = f"{log_msg}\n🏆 ปาร์ตี้ชนะ **{mob['name']}** จากผลของสถานะ! แบ่ง {reward} Gold ให้สมาชิกแล้ว"
                    if drop_lines:
                        battle["last_log"] += "\n🎁 ของดรอป: " + " · ".join(drop_lines[:12])
                    ACTIVE_BATTLES.pop(self.battle_id, None)
                    await self._render_battle(interaction, battle, finished=True)
                    return
                battle["turn"] += 1
                battle["acted"] = {}
                if not any(state["hp"] > 0 and not state.get("retreated") for state in battle["players"].values()):
                    _persist_battle_players(battle)
                    escaped = any(state.get("retreated") for state in battle["players"].values())
                    battle["last_log"] = f"{log_msg}\n{'🏃 สมาชิกที่เหลือหนีออกจากฉากได้' if escaped else '💀 สมาชิกปาร์ตี้หมดสภาพทั้งหมด พ่ายแพ้ในการต่อสู้'}"
                    if not escaped:
                        dead_ids = [pid for pid, state in battle["players"].items() if int(state.get("hp", 0)) <= 0]
                        if dead_ids:
                            battle["last_log"] += "\n" + "\n".join(
                                _death_rest_guidance(pid, interaction.guild_id) for pid in dead_ids[:8]
                            )
                    ACTIVE_BATTLES.pop(self.battle_id, None)
                    await self._render_battle(interaction, battle, finished=True)
                    return
            battle["last_log"] = log_msg
            _persist_battle_players(battle)
            await self._render_battle(interaction, battle)
            _schedule_idle_monster_turn(battle)
            return

        if mob["hp"] <= 0:
            mob["hp"] = 0
            players_db = data.load_players()
            drop_lines = _award_monster_drops(mob, players_db, [str(battle.get("player_id"))])
            if drop_lines:
                data.save_players(players_db)
                log_msg += "\n🎁 ของดรอป: " + " · ".join(drop_lines[:12])
            _persist_battle_players(battle)
            battle["last_log"] = f"{log_msg}\n🏆 **ชนะการต่อสู้!** เอาชนะ **{mob['name']}** ได้สำเร็จ!"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return

        if player["hp"] <= 0:
            player["hp"] = 0
            _persist_battle_players(battle)
            guidance = _death_rest_guidance(battle.get("player_id", interaction.user.id), interaction.guild_id)
            battle["last_log"] = f"{log_msg}\n💀 **พ่ายแพ้!** คุณถูก **{mob['name']}** โค่นลงแล้ว\n{guidance}"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return

        expired_buffs = _tick_battle_buffs(battle)
        if expired_buffs:
            battle["last_log"] += "\n⏳ " + " · ".join(expired_buffs)
        if mob["hp"] <= 0:
            mob["hp"] = 0
            _persist_battle_players(battle)
            battle["last_log"] += f"\n🏆 **ชนะการต่อสู้!** เอาชนะ **{mob['name']}** ด้วยผลของสถานะได้สำเร็จ!"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return
        if player["hp"] <= 0:
            player["hp"] = 0
            _persist_battle_players(battle)
            guidance = _death_rest_guidance(battle.get("player_id", interaction.user.id), interaction.guild_id)
            battle["last_log"] += f"\n💀 **พ่ายแพ้!** คุณถูกสถานะผิดปกติโค่นลงแล้ว\n{guidance}"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return
        battle["turn"] += 1
        _persist_battle_players(battle)
        await self._render_battle(interaction, battle)
        _schedule_idle_monster_turn(battle)

    @discord.ui.button(label="ตีสวน", style=discord.ButtonStyle.danger, emoji="⚔️")
    async def counter_attack(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้หลบก่อนครับ", ephemeral=True)
            return
        if not await self._status_check(interaction, battle, "attack"):
            return
        if not await self._cooldown_check(interaction, battle, weapon_attack=True):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]

        dodged, dodge_chance = _monster_dodges(mob)
        dmg = 0 if dodged else _calc_damage(player["atk"], mob["def"], 1.0)
        dmg, crit_line = _critical_damage(player, dmg, dodged=dodged)
        mob["hp"] = max(0, mob["hp"] - dmg)
        msg = (
            f"💨 **{mob['name']}** หลบการโจมตีปกติของ **{player['name']}** ได้ทัน! (โอกาสหลบ {dodge_chance:.1f}%)"
            if dodged else f"⚔️ **{player['name']}** ตีสวนใส่ **{mob['name']}** ทำดาเมจ **{dmg}**!{crit_line}"
        )
        weapon = data.ITEMS.get(player.get("weapon"), {})
        if not dodged and isinstance(weapon, dict) and weapon.get("attack_status_id"):
            status_line = _try_apply_skill_status(mob, {
                "status_id": weapon.get("attack_status_id"),
                "status_chance": weapon.get("attack_status_chance", 100),
                "status_turns": weapon.get("attack_status_turns", 0),
            }, int(battle.get("turn", 1)))
            if status_line:
                msg += f"\n🧿 **{mob['name']}** ติดสถานะ {status_line} จากการโจมตีปกติของ **{player['name']}**"

        if mob["hp"] > 0 and not battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif mob["hp"] > 0 and battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."

        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="หลบ", style=discord.ButtonStyle.primary, emoji="🌀")
    async def dodge_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        if not await self._status_check(interaction, battle, "dodge"):
            return
        if not await self._cooldown_check(interaction, battle):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]

        pending = battle.get("pending_skill")
        if pending:
            radius_m = float(pending.get("radius_m", 2.0))
            dodge_req = float(pending.get("dodge_req", radius_m))
            score = _roll_dodge_score(player["ref"], player["spd"])
            battle["pending_skill"] = None
            if _check_dodge_success(score, dodge_req):
                msg = f"🌀 **{player['name']}** หลบสกิล **{pending['name']}** (รัศมี `{radius_m}m`, ต้อง `> {dodge_req}`) ได้ `{score}` แต้ม -> **หลบพ้น!**"
            else:
                dmg = _calc_damage(mob["atk"], player["def"], float(pending.get("multiplier", 1.4)))
                player["hp"] -= dmg
                msg = f"💥 **{player['name']}** หลบสกิล **{pending['name']}** (รัศมี `{radius_m}m`, ต้อง `> {dodge_req}`) ได้ `{score}` แต้ม (**ไม่พ้นเกณฑ์**) โดน **{dmg}** ดาเมจ!"
            await self._finish_check_and_render(interaction, battle, msg)
            return

        if battle.get("party_mode"):
            player["dodging_next"] = True
        else:
            battle["dodging_next"] = True
        msg = f"🌀 **{player['name']}** เตรียมตัวหลบ! (แต้มหลบต้อง **มากกว่า** เงื่อนไขของสกิล/รัศมี)"
        if not battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."
        await self._finish_check_and_render(interaction, battle, msg)

    async def use_weapon_skill(self, interaction: discord.Interaction, skill: dict):
        battle = ACTIVE_BATTLES.get(self.battle_id)
        if not battle:
            await interaction.response.send_message("การต่อสู้นี้จบลงแล้วครับ", ephemeral=True)
            return
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้หลบก่อนครับ", ephemeral=True)
            return
        if not await self._status_check(interaction, battle, "skill"):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]
        skill_name = str(skill.get("name") or "สกิลอาวุธ")
        mp_cost = max(0, int(skill.get("mp_cost", 0)))
        is_buff_skill = str(skill.get("type", "damage")).lower() == "buff"
        cooldown_turns = 0
        cooldowns = player.setdefault("weapon_skill_cooldowns", {})
        if not isinstance(cooldowns, dict):
            cooldowns = player["weapon_skill_cooldowns"] = {}
        skill_key = skill_name.casefold()
        if is_buff_skill:
            try:
                cooldown_turns = max(0, min(20, int(skill.get("cooldown_turns", 2))))
            except (TypeError, ValueError):
                await interaction.response.send_message("ข้อมูลคูลดาวน์ของสกิลนี้ไม่ถูกต้องครับ", ephemeral=True)
                return
            current_turn = max(1, int(battle.get("turn", 1)))
            ready_at = cooldowns.get(skill_key, 0)
            if isinstance(ready_at, (int, float)) and current_turn < ready_at:
                await interaction.response.send_message(
                    f"⏳ สกิล **{skill_name}** ยังติดคูลดาวน์ เหลืออีก **{int(ready_at - current_turn)} เทิร์น** ครับ",
                    ephemeral=True,
                )
                return
        if player["mp"] < mp_cost:
            await interaction.response.send_message(f"MP ไม่พอใช้สกิล {skill_name} ครับ", ephemeral=True)
            return
        if not await self._cooldown_check(interaction, battle):
            return

        player["mp"] -= mp_cost
        if is_buff_skill:
            try:
                effect = apply_player_buff(player, skill, int(battle.get("turn", 1)))
            except (TypeError, ValueError) as error:
                player["mp"] += mp_cost
                await interaction.response.send_message(f"ข้อมูลสกิลบัพไม่ถูกต้อง: {error}", ephemeral=True)
                return
            if cooldown_turns:
                cooldowns[skill_key] = int(battle.get("turn", 1)) + cooldown_turns + 1
            log_msg = f"✨ **{player['name']}** ใช้สกิลอาวุธ **{skill_name}** — {effect}!"
            if cooldown_turns:
                log_msg += f"\n⏳ คูลดาวน์ {cooldown_turns} เทิร์น"
            description = str(skill.get("description") or "").strip()
            if description:
                log_msg += f"\n_{description}_"
            if mob["hp"] > 0 and not battle.get("controlled_by_admin") and not battle.get("party_mode"):
                log_msg += "\n" + await _monster_auto_turn(battle)
            elif mob["hp"] > 0 and battle.get("controlled_by_admin") and not battle.get("party_mode"):
                log_msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."
            await self._finish_check_and_render(interaction, battle, log_msg)
            return

        base_crit = float(data.get_luck_bonuses(player)[0])
        bonus_crit = max(0.0, float(skill.get("crit_chance_bonus", 0)))
        crit_chance = min(100.0, base_crit + bonus_crit)
        multiplier = max(0.1, float(skill.get("multiplier", 1.5)))
        dodged, dodge_chance = _monster_dodges(mob)
        damage = 0 if dodged else _calc_damage(player["atk"], mob["def"], multiplier)
        is_critical = not dodged and random.random() * 100 < crit_chance
        if is_critical:
            damage *= 2
        mob["hp"] = max(0, mob["hp"] - damage)
        crit_line = (
            f"\n💨 **{mob['name']}** หลบสกิลได้ทัน! (โอกาสหลบ {dodge_chance:.1f}%)"
            if dodged else (f"\n💥 **คริติคอล!** (โอกาส {crit_chance:.1f}%)" if is_critical else f"\nโอกาสติดคริ {crit_chance:.1f}%")
        )
        description = str(skill.get("description") or "")
        desc_line = f"\n_{description}_" if description else ""
        log_msg = (
            f"✨ **{player['name']}** ใช้สกิลอาวุธ **{skill_name}** "
            f"(พลัง ×{multiplier:g}, ใช้ MP {mp_cost}) ทำดาเมจ **{damage}**!{crit_line}{desc_line}"
        )
        status_line = None if dodged else _try_apply_skill_status(mob, skill, int(battle.get("turn", 1)))
        if status_line:
            log_msg += f"\n🧿 **{mob['name']}** ติดสถานะ {status_line}"
        if mob["hp"] > 0 and not battle.get("controlled_by_admin") and not battle.get("party_mode"):
            log_msg += "\n" + await _monster_auto_turn(battle)
        elif mob["hp"] > 0 and battle.get("controlled_by_admin") and not battle.get("party_mode"):
            log_msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."
        await self._finish_check_and_render(interaction, battle, log_msg)

    @discord.ui.button(label="ใช้สกิล", style=discord.ButtonStyle.blurple, emoji="✨")
    async def use_skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้หลบก่อนครับ", ephemeral=True)
            return
        if not await self._status_check(interaction, battle, "skill"):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]
        skills = player.get("skills", [])
        weapon_skills = player.get("weapon_skills")
        if not isinstance(weapon_skills, list) or not weapon_skills:
            legacy = player.get("weapon_skill")
            weapon_skills = [legacy] if isinstance(legacy, dict) else []
        weapon_skills = [skill for skill in weapon_skills if isinstance(skill, dict)]
        if weapon_skills:
            await interaction.response.send_message(
                "✨ เลือกสกิลอาวุธที่ต้องการใช้ครับ",
                view=WeaponSkillChoiceView(self, interaction.user.id, weapon_skills),
                ephemeral=True,
            )
            return
        if not skills:
            if not await self._cooldown_check(interaction, battle):
                return
            dodged, dodge_chance = _monster_dodges(mob)
            dmg = 0 if dodged else _calc_damage(player["atk"], mob["def"], 1.35)
            dmg, crit_line = _critical_damage(player, dmg, dodged=dodged)
            mob["hp"] = max(0, mob["hp"] - dmg)
            msg = (
                f"💨 **{mob['name']}** หลบท่าพลังพื้นฐานของ **{player['name']}** ได้ทัน! (โอกาสหลบ {dodge_chance:.1f}%)"
                if dodged else f"✨ **{player['name']}** ใช้ท่าพลังพื้นฐาน (รัศมี `1.5m`) ทำดาเมจ **{dmg}**!{crit_line}"
            )
        else:
            sk = skills[0]
            mp_cost = int(sk.get("mp_cost", 0))
            if player["mp"] < mp_cost:
                await interaction.response.send_message("MP ไม่พอใช้สกิลครับ!", ephemeral=True)
                return
            if not await self._cooldown_check(interaction, battle):
                return
            player["mp"] -= mp_cost
            dodged, dodge_chance = _monster_dodges(mob)
            dmg = 0 if dodged else _calc_damage(player["atk"], mob["def"], float(sk.get("multiplier", 1.5)))
            dmg, crit_line = _critical_damage(player, dmg, dodged=dodged)
            mob["hp"] = max(0, mob["hp"] - dmg)
            msg = (
                f"💨 **{mob['name']}** หลบสกิล **{sk['name']}** ของ **{player['name']}** ได้ทัน! (โอกาสหลบ {dodge_chance:.1f}%)"
                if dodged else f"✨ **{player['name']}** ใช้สกิล **{sk['name']}** (รัศมี `{sk.get('radius_m', 2.0)}m`, ใช้ MP `{mp_cost}`) ทำดาเมจ **{dmg}**!{crit_line}"
            )
            status_line = None if dodged else _try_apply_skill_status(mob, sk, int(battle.get("turn", 1)))
            if status_line:
                msg += f"\n🧿 **{mob['name']}** ติดสถานะ {status_line}"

        if mob["hp"] > 0 and not battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif mob["hp"] > 0 and battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."

        await self._finish_check_and_render(interaction, battle, msg)


    @discord.ui.button(label="กินยา", style=discord.ButtonStyle.success, emoji="🧪")
    async def drink_potion(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้หลบก่อนครับ", ephemeral=True)
            return
        if not await self._status_check(interaction, battle, "item"):
            return
        if not await self._cooldown_check(interaction, battle):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]

        heal_hp = max(20, int(player["max_hp"] * 0.3))
        heal_mp = max(10, int(player["max_mp"] * 0.25))
        player["hp"] = min(player["max_hp"], player["hp"] + heal_hp)
        player["mp"] = min(player["max_mp"], player["mp"] + heal_mp)

        msg = f"🧪 **{player['name']}** กินยาฟื้นฟู **+{heal_hp} HP** และ **+{heal_mp} MP**!"
        if not battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."

        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="วิ่งหนี", style=discord.ButtonStyle.secondary, emoji="🏃")
    async def run_away(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้หลบก่อนครับ", ephemeral=True)
            return
        if not await self._status_check(interaction, battle, "run"):
            return
        if not await self._cooldown_check(interaction, battle):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]

        if battle.get("party_mode"):
            chance = 0.65 if player["spd"] >= mob.get("spd", 0) else 0.45
            if random.random() <= chance:
                player["retreated"] = True
                msg = f"🏃 **{player['name']}** หนีออกจากฉากต่อสู้ได้สำเร็จ!"
            else:
                player["dodging_next"] = True
                msg = f"🚫 **{player['name']}** หนีไม่สำเร็จ และตั้งท่าหลบการโจมตีถัดไป"
            await self._finish_check_and_render(interaction, battle, msg)
            return

        chance = 0.65 if player["spd"] >= mob.get("spd", 0) else 0.45
        if random.random() <= chance:
            battle["last_log"] = f"🏃 **{player['name']}** วิ่งหนีออกจากฉากต่อสู้สำเร็จ!"
            _persist_battle_players(battle)
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return

        msg = f"🚫 **{player['name']}** พยายามวิ่งหนีแต่ไม่สำเร็จ!"
        if not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        await self._finish_check_and_render(interaction, battle, msg)


def _schedule_idle_monster_turn(battle: dict) -> None:
    if battle.get("controlled_by_admin"):
        return
    old_task = battle.get("auto_turn_task")
    if old_task and not old_task.done():
        old_task.cancel()
    generation = int(battle.get("auto_turn_generation", 0)) + 1
    battle["auto_turn_generation"] = generation
    battle["auto_turn_task"] = asyncio.create_task(
        _run_idle_monster_turn(str(battle.get("id")), int(battle.get("turn", 1)), generation)
    )


async def _run_idle_monster_turn(battle_id: str, expected_turn: int, generation: int) -> None:
    try:
        await asyncio.sleep(IDLE_MONSTER_TURN_SECONDS)
        battle = ACTIVE_BATTLES.get(battle_id)
        if (
            not isinstance(battle, dict)
            or battle.get("controlled_by_admin")
            or int(battle.get("turn", 0)) != expected_turn
            or int(battle.get("auto_turn_generation", 0)) != generation
            or battle.get("pending_skill")
            or battle.get("ui_publishing")
        ):
            return

        battle["auto_turn_task"] = None
        battle["auto_turn_in_progress"] = True
        party_mode = bool(battle.get("party_mode"))
        living = [p for p in battle.get("players", {}).values() if int(p.get("hp", 0)) > 0 and not p.get("retreated")] if party_mode else []
        if party_mode and not living:
            ACTIVE_BATTLES.pop(battle_id, None)
            return
        target = random.choice(living) if party_mode else battle["player"]
        event_lines = [await _monster_auto_turn(battle, target)]
        tick_lines = _tick_battle_buffs(battle)
        if tick_lines:
            event_lines.append("⏳ " + " · ".join(tick_lines))

        finished = False
        mob = battle["mob"]
        player = battle["player"]
        if int(mob.get("hp", 0)) <= 0:
            mob["hp"] = 0
            if party_mode:
                reward = max(0, int(mob.get("gold", 0)))
                players_db = data.load_players()
                recipients = [uid for uid in battle.get("players", {}) if isinstance(players_db.get(uid), dict)]
                if recipients:
                    each, remainder = divmod(reward, len(recipients))
                    for index, uid in enumerate(recipients):
                        players_db[uid]["gold"] = max(0, int(players_db[uid].get("gold", 0))) + each + int(index < remainder)
                    data.save_players(players_db)
                event_lines.append(f"🏆 ปาร์ตี้ชนะ **{mob['name']}**! แบ่ง {reward} Gold ให้สมาชิกแล้ว")
            else:
                event_lines.append(f"🏆 **ชนะการต่อสู้!** เอาชนะ **{mob['name']}** ได้สำเร็จ!")
            finished = True
        elif (not party_mode and int(player.get("hp", 0)) <= 0) or (party_mode and not any(int(p.get("hp", 0)) > 0 and not p.get("retreated") for p in battle.get("players", {}).values())):
            if not party_mode:
                player["hp"] = 0
            event_lines.append(f"💀 **พ่ายแพ้!** {('สมาชิกปาร์ตี้ทั้งหมดถูก' if party_mode else 'คุณถูก')} **{mob['name']}** โค่นลงแล้ว")
            dead_ids = (
                [uid for uid, state in battle.get("players", {}).items() if int(state.get("hp", 0)) <= 0]
                if party_mode else [str(battle.get("player_id"))]
            )
            event_lines.extend(
                _death_rest_guidance(uid, battle.get("guild_id")) for uid in dead_ids[:8]
            )
            finished = True

        battle["turn"] = expected_turn + 1
        if party_mode:
            battle["acted"] = {}
        battle["last_log"] = "\n".join(event_lines)
        _persist_battle_players(battle)
        if finished:
            ACTIVE_BATTLES.pop(battle_id, None)

        channel = battle.get("channel_object")
        if channel is not None:
            lines = [line for event in event_lines for line in str(event).splitlines()]
            await _publish_battle_card(battle, channel, lines, finished=finished)
        battle["auto_turn_in_progress"] = False
        if not finished and battle_id in ACTIVE_BATTLES:
            _schedule_idle_monster_turn(battle)
    except asyncio.CancelledError:
        return
    except Exception:
        log.exception("Idle monster turn failed for battle %s", battle_id)
        battle = ACTIVE_BATTLES.get(battle_id)
        if isinstance(battle, dict):
            battle["auto_turn_in_progress"] = False
        if (
            isinstance(battle, dict)
            and int(battle.get("turn", 0)) >= expected_turn
            and int(battle.get("auto_turn_generation", 0)) == generation
        ):
            _schedule_idle_monster_turn(battle)


class WeaponSkillChoiceView(discord.ui.View):
    def __init__(self, battle_view: BattleView, owner_id: int, skills: list[dict]):
        super().__init__(timeout=90)
        self.battle_view = battle_view
        self.owner_id = owner_id
        self.skills = skills
        options = [
            discord.SelectOption(
                label=str(skill.get("name") or f"สกิล {index + 1}")[:100],
                value=str(index),
                description=(
                    (
                        f"บัพ {str(skill.get('stat', 'atk')).upper()} +{int(skill.get('amount', 1))} · "
                        f"{int(skill.get('duration_turns', 3))} เทิร์น · CD {int(skill.get('cooldown_turns', 2))} · MP {int(skill.get('mp_cost', 0))}"
                    )
                    if str(skill.get("type", "damage")).lower() == "buff"
                    else (
                        f"พลัง ×{float(skill.get('multiplier', 1.5)):g} · MP {int(skill.get('mp_cost', 0))} · "
                        f"คริเพิ่ม {int(skill.get('crit_chance_bonus', 0))}%"
                    )
                )[:100],
                emoji="✨",
            )
            for index, skill in enumerate(skills[:25])
        ]
        self.add_item(WeaponSkillSelect(self, options))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("เมนูนี้เป็นของผู้เล่นที่กดใช้สกิลครับ", ephemeral=True)
            return False
        return await self.battle_view.interaction_check(interaction)


class WeaponSkillSelect(discord.ui.Select):
    def __init__(self, owner_view: WeaponSkillChoiceView, options: list[discord.SelectOption]):
        super().__init__(placeholder="เลือกสกิลอาวุธ", min_values=1, max_values=1, options=options)
        self.owner_view = owner_view

    async def callback(self, interaction: discord.Interaction):
        try:
            index = int(self.values[0])
            skill = self.owner_view.skills[index]
        except (ValueError, IndexError):
            await interaction.response.send_message("สกิลที่เลือกใช้ไม่ได้แล้วครับ", ephemeral=True)
            return
        self.owner_view.stop()
        await self.owner_view.battle_view.use_weapon_skill(interaction, skill)


async def start_battle(
    channel: discord.abc.Messageable,
    user: discord.abc.User,
    mob_template: dict,
    source: str = "hunt",
    controlled_by_admin: bool = False,
    admin_id: Optional[int] = None,
    party_players: Optional[dict[str, dict]] = None,
    party_id: Optional[str] = None,
) -> dict:
    data.sync_items_with_custom()
    players_db = data.load_players()
    p_raw = players_db.get(str(user.id), {})
    p_skills = p_raw.get("skills", [])
    weapon_info = data.ITEMS.get(p_raw.get("weapon"), {})
    weapon_skills = _weapon_skill_list(weapon_info)

    battle_id = uuid.uuid4().hex[:8]
    mob_copy = {
        "name": mob_template.get("name", "มอนสเตอร์"),
        "level": int(mob_template.get("level", 1)),
        "hp": int(mob_template.get("hp", mob_template.get("max_hp", 100))),
        "max_hp": int(mob_template.get("max_hp", mob_template.get("hp", 100))),
        "atk": int(mob_template.get("atk", 15)),
        "def": int(mob_template.get("def", 5)),
        "spd": int(mob_template.get("spd", 10)),
        "ref": int(mob_template.get("ref", 10)),
        "attack_text": str(mob_template.get("attack_text") or "พุ่งเข้าโจมตี"),
        "attack_status_id": mob_template.get("attack_status_id"),
        "attack_status_chance": mob_template.get("attack_status_chance", 100),
        "attack_status_turns": mob_template.get("attack_status_turns", 0),
        "image": mob_template.get("image") or mob_template.get("image_url", ""),
        "skills": list(mob_template.get("skills", [])) if isinstance(mob_template.get("skills", []), list) else [],
        "drops": list(mob_template.get("drops", [])) if isinstance(mob_template.get("drops", []), list) else [],
        "gold": max(0, int(mob_template.get("gold", 0))),
    }

    player_state = {
        "name": p_raw.get("name", user.display_name),
        "class_key": str(p_raw.get("class_key", "warrior")),
        "luk": int(p_raw.get("luk", data.CLASSES.get(str(p_raw.get("class_key", "warrior")), {}).get("luk", 5))),
        "weapon": p_raw.get("weapon"),
        "attack_cooldown_seconds": _weapon_attack_cooldown(weapon_info),
        "weapon_skill": weapon_skills[0] if weapon_skills else None,
        "weapon_skills": weapon_skills,
        "level": int(p_raw.get("level", 1)),
        "hp": int(p_raw.get("hp", 150)),
        "max_hp": int(p_raw.get("max_hp", 150)),
        "mp": int(p_raw.get("mp", 60)),
        "max_mp": int(p_raw.get("max_mp", 60)),
        "atk": int(data.get_total_stats(p_raw)[0]) if p_raw else 25,
        "def": int(data.get_total_stats(p_raw)[1]) if p_raw else 10,
        "spd": int(p_raw.get("spd", 12)),
        "ref": int(p_raw.get("ref", 12)),
        "avatar_url": p_raw.get("avatar_url"),
        "avatar_file": p_raw.get("avatar_file"),
        "skills": p_skills,
    }

    party_states = {}
    if party_players:
        for member_id, record in party_players.items():
            if not isinstance(record, dict):
                continue
            class_key = str(record.get("class_key", "warrior"))
            weapon_info = data.ITEMS.get(record.get("weapon"), {})
            weapon_skills = _weapon_skill_list(weapon_info)
            try:
                total_atk, total_def = data.get_total_stats(record)
            except Exception:
                total_atk, total_def = int(record.get("atk", 25)), int(record.get("def", 10))
            max_hp = max(1, int(record.get("max_hp", 150)))
            max_mp = max(0, int(record.get("max_mp", 60)))
            party_states[str(member_id)] = {
                "name": record.get("rp_name") or record.get("name") or str(member_id),
                "class_key": class_key,
                "luk": int(record.get("luk", data.CLASSES.get(class_key, {}).get("luk", 5))),
                "weapon": record.get("weapon"),
                "attack_cooldown_seconds": _weapon_attack_cooldown(weapon_info),
                "weapon_skill": weapon_skills[0] if weapon_skills else None,
                "weapon_skills": weapon_skills,
                "level": max(1, int(record.get("level", 1))),
                "hp": max(0, min(max_hp, int(record.get("hp", max_hp)))),
                "max_hp": max_hp,
                "mp": max(0, min(max_mp, int(record.get("mp", max_mp)))),
                "max_mp": max_mp,
                "atk": max(1, int(total_atk)),
                "def": max(0, int(total_def)),
                "spd": max(0, int(record.get("spd", 12))),
                "ref": max(0, int(record.get("ref", 12))),
                "avatar_url": record.get("avatar_url"),
                "avatar_file": record.get("avatar_file"),
                "skills": list(record.get("skills", [])) if isinstance(record.get("skills", []), list) else [],
                "dodging_next": False,
                "retreated": False,
            }
    if party_states:
        player_state = party_states.get(str(user.id)) or next(iter(party_states.values()))

    battle = {
        "id": battle_id,
        "channel_id": getattr(channel, "id", None),
        "guild_id": getattr(getattr(channel, "guild", None), "id", None),
        "player_id": user.id,
        "admin_id": admin_id,
        "source": source,
        "turn": 1,
        "controlled_by_admin": controlled_by_admin,
        "dodging_next": False,
        "pending_skill": None,
        "player": player_state,
        "party_mode": bool(party_states),
        "party_id": str(party_id) if party_states and party_id else (next((str(record.get("party_id")) for record in party_players.values() if isinstance(record, dict) and record.get("party_id")), None) if party_states else None),
        "players": party_states,
        "acted": {},
        "mob": mob_copy,
        "last_log": f"เผชิญหน้ากับ **{mob_copy['name']}** แล้ว!",
        "channel_object": channel,
        "auto_turn_generation": 0,
    }
    ACTIVE_BATTLES[battle_id] = battle

    view = BattleView(battle_id=battle_id)
    try:
        image_url = _valid_image_url(mob_copy.get("image"))
        image_file = None if image_url else _monster_image_file(mob_copy.get("image"))
        avatar_url = _valid_image_url(player_state.get("avatar_url"))
        avatar_file = None if avatar_url else _player_avatar_file(player_state)
        if image_file is not None:
            battle["monster_image_attachment"] = image_file.filename
        if avatar_file is not None:
            battle["player_avatar_attachment"] = avatar_file.filename
        attachments = [item for item in (image_file, avatar_file) if item is not None]
        send_kwargs = {"embed": build_battle_embed(battle), "view": view}
        if attachments:
            send_kwargs["files"] = attachments
        message = await channel.send(**send_kwargs)
        battle["message_id"] = message.id
        battle["battle_message"] = message
        view.message = message
        battle["view"] = view
        _schedule_idle_monster_turn(battle)
    except Exception:
        # Don't leave an unreachable battle in memory if Discord rejects the message.
        ACTIVE_BATTLES.pop(battle_id, None)
        raise
    return battle


class BattleUICog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def party_is_battling(self, party_id: str) -> bool:
        return any(battle.get("party_mode") and str(battle.get("party_id")) == str(party_id) for battle in ACTIVE_BATTLES.values())

    def player_is_battling(self, user_id: int | str) -> bool:
        return _battle_for_user(user_id) is not None

    @app_commands.command(name="status_panel", description="เปิดแผงสร้างสถานะต่อสู้แบบเลือกและกรอกฟอร์ม")
    @app_commands.guild_only()
    async def status_panel(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            return await interaction.response.send_message("🔒 แผงสร้างสถานะนี้สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
        view = StatusCreatorView(interaction.user.id)
        await interaction.response.send_message(
            embed=_status_preview_embed(),
            view=view,
            ephemeral=True,
        )

    @app_commands.command(name="status_list", description="ผู้ดูแลดูสถานะผิดปกติที่สร้างไว้")
    @app_commands.guild_only()
    async def status_list(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลใน data ครับ", ephemeral=True)
            return
        definitions = _status_definitions()
        if not definitions:
            await interaction.response.send_message("ยังไม่มีสถานะ ใช้ `/status_panel` เพื่อเปิดแผงสร้างสถานะครับ", ephemeral=True)
            return
        embed = discord.Embed(
            title="🧿 คลังสถานะต่อสู้",
            description=f"มีสถานะที่บันทึกไว้ {len(definitions)} รายการ · ใช้รหัสในวงเล็บตอนผูกสถานะกับสกิล",
            color=discord.Color.from_rgb(105, 74, 180),
        )
        for key, value in list(definitions.items())[:25]:
            if not isinstance(value, dict):
                continue
            effect = str(value.get("effect", "block_attack"))
            label, effect_description = STATUS_EFFECT_INFO.get(effect, (effect, "ผลที่กำหนดเอง"))
            duration = max(1, _safe_int(value.get("duration_turns"), 1))
            if effect == "damage_over_time":
                potency = max(1, _safe_int(value.get("potency"), 1))
                repeat_count = max(1, min(20, _safe_int(value.get("repeat_count"), 1)))
                details = (
                    f"{label}\n{effect_description}\n⏳ อยู่ {duration} เทิร์น\n"
                    f"💥 {repeat_count} ครั้ง/เทิร์น × {potency} HP/ครั้ง\n"
                    f"รวมสูงสุด {duration * repeat_count * potency:,} HP"
                )
            else:
                details = f"{label}\n{effect_description}\n⏳ {duration} เทิร์น"
                if effect == "poison":
                    details += f" · ☠️ {_safe_int(value.get('potency'))} HP/เทิร์น"
            embed.add_field(name=f"{value.get('name', key)} (`{key}`)", value=details, inline=True)
        if len(definitions) > 25:
            embed.add_field(name="รายการเพิ่มเติม", value=f"อีก {len(definitions) - 25} รายการ · แสดง 25 รายการแรก", inline=False)
        embed.set_footer(text="ใช้ /status_panel เพื่อสร้างสถานะ · นำรหัสไปผูกกับสกิลอาวุธ มอนสเตอร์ หรือบอส")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="status_delete", description="ผู้ดูแลลบสถานะผิดปกติที่สร้างไว้")
    @app_commands.guild_only()
    @app_commands.describe(status_id="รหัสสถานะที่ต้องการลบ")
    async def status_delete(self, interaction: discord.Interaction, status_id: str):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลใน data ครับ", ephemeral=True)
            return
        definitions = _status_definitions()
        key = status_id.strip().casefold()
        if key not in definitions:
            await interaction.response.send_message("ไม่พบรหัสสถานะนี้ครับ", ephemeral=True)
            return
        removed = definitions.pop(key)
        try:
            data._save_json("combat_statuses", definitions)
        except Exception:
            log.exception("Could not delete custom combat status %s", key)
            return await interaction.response.send_message("❌ บันทึกการลบไม่สำเร็จ กรุณาลองใหม่ครับ", ephemeral=True)
        removed_name = removed.get("name", key) if isinstance(removed, dict) else key
        await interaction.response.send_message(f"🗑️ ลบสถานะ **{removed_name}** (`{key}`) แล้วครับ", ephemeral=True)

    @app_commands.command(name="ambush_test", description="ทดสอบเปิดฉากซุ้มโจมตี (Ambush)")
    async def ambush_test(self, interaction: discord.Interaction):
        if _battle_for_user(interaction.user.id):
            return await interaction.response.send_message("คุณอยู่ในการต่อสู้อยู่แล้วครับ", ephemeral=True)
        monsters = data._load_json("monsters", {})
        if not monsters:
            await interaction.response.send_message("ยังไม่มีมอนสเตอร์ในระบบครับ", ephemeral=True)
            return
        mob = random.choice(list(monsters.values()))
        await interaction.response.defer()
        await start_battle(interaction.channel, interaction.user, mob, source="ambush")
        await interaction.followup.send("⚡ เปิดฉากซุ้มโจมตีแล้ว!", ephemeral=True)

    @app_commands.command(name="battle_status", description="ดูสถานะการต่อสู้ปัจจุบันของคุณ")
    async def battle_status(self, interaction: discord.Interaction):
        found = _battle_for_user(interaction.user.id)
        if not found:
            await interaction.response.send_message("คุณไม่ได้อยู่ในฉากต่อสู้ครับ", ephemeral=True)
            return
        image_url = _valid_image_url(found.get("mob", {}).get("image"))
        image_file = None if image_url else _monster_image_file(found.get("mob", {}).get("image"))
        player = found.get("player", {})
        avatar_url = _valid_image_url(player.get("avatar_url"))
        avatar_file = None if avatar_url else _player_avatar_file(player)
        attachments = [item for item in (image_file, avatar_file) if item is not None]
        kwargs = {"embed": build_battle_embed(found), "ephemeral": True}
        if attachments:
            kwargs["files"] = attachments
        await interaction.response.send_message(
            **kwargs,
        )

    @app_commands.command(name="battle_forfeit", description="ยกเลิก/ยอมแพ้ฉากต่อสู้ปัจจุบัน")
    async def battle_forfeit(self, interaction: discord.Interaction):
        found = _battle_for_user(interaction.user.id)
        if not found:
            await interaction.response.send_message("ไม่พบฉากต่อสู้ที่กำลังเล่นอยู่ครับ", ephemeral=True)
            return
        ACTIVE_BATTLES.pop(found["id"], None)
        await interaction.response.send_message("🏳️ ยกเลิกฉากต่อสู้เรียบร้อยแล้วครับ")


async def setup(bot: commands.Bot):
    # Make setup safe if this extension is initialized twice by the bot loader.
    if bot.get_cog("BattleUICog") is not None:
        log.warning("BattleUICog is already registered; skipping duplicate setup")
        return
    await bot.add_cog(BattleUICog(bot))
