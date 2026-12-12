"""Admin-opened, party-style boss encounters with private boss controls."""
import logging
import random
from typing import Optional
from urllib.parse import urlsplit

import discord
from discord import app_commands
from discord.ext import commands

import data

log = logging.getLogger(__name__)
MAX_BOSS_PARTICIPANTS = 8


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
    def __init__(self, cog: "BossSystemCog", guild_id: int):
        super().__init__(timeout=3600)
        self.cog = cog
        self.guild_id = guild_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        encounter = self.cog.active_bosses.get(self.guild_id)
        if not encounter or encounter.get("status") != "active":
            await interaction.response.send_message("การต่อสู้บอสนี้จบแล้วครับ", ephemeral=True)
            return False
        if interaction.guild_id != self.guild_id:
            await interaction.response.send_message("ปุ่มนี้ใช้ได้เฉพาะเซิร์ฟเวอร์ที่เปิดบอสครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="เข้าร่วม", emoji="🤝", style=discord.ButtonStyle.success, row=0)
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.guild_id]
        ok, message = self.cog._add_participant(encounter, interaction.user.id, interaction.user.display_name)
        if not ok:
            await interaction.response.send_message(message, ephemeral=True)
            return
        await interaction.response.send_message(message, ephemeral=True)
        await self.cog._refresh_public(encounter)

    @discord.ui.button(label="โจมตี", emoji="⚔️", style=discord.ButtonStyle.danger, row=0)
    async def attack_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.guild_id]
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
            lines.extend(self.cog._award_victory(encounter))
            await interaction.response.edit_message(embed=self.cog._build_embed(encounter, extra="\n".join(lines)), view=None)
            await interaction.channel.send(embed=self.cog._build_event_embed(encounter, "\n".join(lines)))
            self.cog.active_bosses.pop(self.guild_id, None)
            return

        self.cog._update_boss_turn_ready(encounter, lines)
        await interaction.response.edit_message(
            embed=self.cog._build_embed(encounter, extra="\n".join(lines)),
            view=self,
        )
        await interaction.channel.send(embed=self.cog._build_event_embed(encounter, "\n".join(lines)))

    @discord.ui.button(label="ตั้งท่าหลบ", emoji="🌀", style=discord.ButtonStyle.secondary, row=0)
    async def dodge_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.guild_id]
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
        await interaction.response.edit_message(embed=self.cog._build_embed(encounter, extra="\n".join(lines)), view=self)
        await interaction.channel.send(embed=self.cog._build_event_embed(encounter, "\n".join(lines)))


class BossTargetSelect(discord.ui.Select):
    def __init__(self, cog: "BossSystemCog", guild_id: int, action: str, options: list[discord.SelectOption]):
        super().__init__(placeholder="เลือกเป้าหมายของบอส", min_values=1, max_values=1, options=options)
        self.cog = cog
        self.guild_id = guild_id
        self.action = action

    async def callback(self, interaction: discord.Interaction):
        encounter = self.cog.active_bosses.get(self.guild_id)
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งควบคุมบอสสำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
            return
        if not encounter or encounter.get("status") != "active" or not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("ตอนนี้ยังไม่ถึงเทิร์นของบอสแล้วครับ", ephemeral=True)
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
                self.cog.active_bosses.pop(self.guild_id, None)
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
                    flavor += "\n" + _death_rest_guidance(other.get("id", ""), self.guild_id)

        public_line = f"👹 **{encounter['name']}** {flavor} ใส่ **{target_name}**" + (f"\n{public_line}" if public_line else "")
        if dodge_text == "หลบพ้น!":
            public_line += " — 🌀 หลบได้ทัน!"
        elif damage > 0:
            public_line += f" — เสีย HP `{damage}` (เหลือ `{target['hp']}/{target['max_hp']}`)"
        public_line += f"\n💢 ท่าที่ใช้: **{action_name}**"
        if target["hp"] <= 0:
            public_line += f"\n💀 **{target_name}** หมดสภาพในการต่อสู้\n{_death_rest_guidance(target_id, self.guild_id)}"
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
            self.cog.active_bosses.pop(self.guild_id, None)


class BossTargetView(discord.ui.View):
    def __init__(self, cog: "BossSystemCog", guild_id: int, action: str):
        super().__init__(timeout=60)
        encounter = cog.active_bosses[guild_id]
        options = [
            discord.SelectOption(label=str(p.get("name", uid))[:100], value=uid, description=f"HP {p['hp']}/{p['max_hp']}")
            for uid, p in encounter["players"].items()
            if _safe_int(p.get("hp")) > 0
        ][:25]
        self.add_item(BossTargetSelect(cog, guild_id, action, options))


class BossControllerView(discord.ui.View):
    def __init__(self, cog: "BossSystemCog", guild_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("แผงนี้สำหรับผู้ดูแลเท่านั้นครับ", ephemeral=True)
            return False
        encounter = self.cog.active_bosses.get(self.guild_id)
        if not encounter or encounter.get("status") != "active":
            await interaction.response.send_message("การต่อสู้บอสจบแล้วครับ", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="โจมตีปกติ", emoji="⚔️", style=discord.ButtonStyle.danger, row=0)
    async def attack(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.guild_id]
        if not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("รอให้ผู้เล่นทำแอ็กชันครบก่อน หรือเปิด `/boss_control force:True` เพื่อข้ามคิวครับ", ephemeral=True)
            return
        await interaction.response.send_message("เลือกเป้าหมายที่บอสจะโจมตี", view=BossTargetView(self.cog, self.guild_id, "attack"), ephemeral=True)

    @discord.ui.button(label="ใช้สกิลบอส", emoji="💥", style=discord.ButtonStyle.primary, row=0)
    async def skill(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.guild_id]
        if not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("รอให้ผู้เล่นทำแอ็กชันครบก่อน หรือเปิด `/boss_control force:True` เพื่อข้ามคิวครับ", ephemeral=True)
            return
        await interaction.response.send_message("เลือกเป้าหมายหลักของสกิลบอส", view=BossTargetView(self.cog, self.guild_id, "skill"), ephemeral=True)

    @discord.ui.button(label="รักษาบอส", emoji="💚", style=discord.ButtonStyle.success, row=0)
    async def heal(self, interaction: discord.Interaction, button: discord.ui.Button):
        encounter = self.cog.active_bosses[self.guild_id]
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
            self.cog.active_bosses.pop(self.guild_id, None)


class BossSystemCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.active_bosses: dict[int, dict] = {}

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
        image_url = _valid_image_url(encounter.get("image_url"))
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
        image_url = _valid_image_url(encounter.get("image_url"))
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
                view=None if finished else BossBattleView(self, int(encounter["guild_id"])),
            )
            if event:
                await channel.send(embed=self._build_event_embed(encounter, event))
        except discord.HTTPException:
            log.exception("Could not update public boss encounter")

    @app_commands.command(name="boss_create", description="ผู้ดูแลสร้างข้อมูลบอสสำหรับกิจกรรม")
    @app_commands.guild_only()
    @app_commands.describe(
        boss_id="รหัสบอส ใช้ตัวอักษรอังกฤษ ตัวเลข _ หรือ -",
        name="ชื่อบอส",
        max_hp="HP สูงสุดของบอส",
        atk="พลังโจมตีพื้นฐาน",
        defense="พลังป้องกัน",
        level="เลเวลบอส",
        gold_reward="Gold รวมที่แจกเมื่อชนะ",
        xp_reward="XP รวมที่แจกเมื่อชนะ",
        skill_name="ชื่อสกิลพิเศษ",
        skill_damage="ความเสียหายฐานของสกิลพิเศษ",
        skill_text="ข้อความที่ผู้เล่นเห็นเมื่อบอสใช้สกิล",
        attack_status_id="รหัสสถานะที่ติดจากโจมตีปกติของบอส (ไม่บังคับ)",
        attack_status_chance="โอกาสติดจากโจมตีปกติเป็นเปอร์เซ็นต์",
        skill_status_id="รหัสสถานะที่ติดจากสกิลบอส (ไม่บังคับ)",
        skill_status_chance="โอกาสติดจากสกิลบอสเป็นเปอร์เซ็นต์",
        image_url="ลิงก์รูปบอส (ไม่บังคับ)",
    )
    async def boss_create(
        self,
        interaction: discord.Interaction,
        # Discord's Range annotation only supports numeric types. Validate text below.
        boss_id: str,
        name: str,
        max_hp: app_commands.Range[int, 100, 2_000_000],
        atk: app_commands.Range[int, 1, 100_000],
        defense: app_commands.Range[int, 0, 100_000],
        level: app_commands.Range[int, 1, 1000] = 10,
        gold_reward: app_commands.Range[int, 0, 10_000_000] = 1000,
        xp_reward: app_commands.Range[int, 0, 10_000_000] = 1000,
        skill_name: str = "ท่าไม้ตาย",
        skill_damage: app_commands.Range[int, 1, 200_000] = 100,
        skill_text: str = "ปลดปล่อยพลังมหาศาลใส่ปาร์ตี้",
        attack_status_id: Optional[str] = None,
        attack_status_chance: app_commands.Range[int, 0, 100] = 100,
        skill_status_id: Optional[str] = None,
        skill_status_chance: app_commands.Range[int, 0, 100] = 100,
        image_url: Optional[str] = None,
    ):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        if not boss_id.strip() or len(boss_id.strip()) > 40:
            await interaction.response.send_message("รหัสบอสต้องยาว 1–40 ตัวอักษรครับ", ephemeral=True)
            return
        if not name.strip() or len(name.strip()) > 80:
            await interaction.response.send_message("ชื่อบอสต้องยาว 1–80 ตัวอักษรครับ", ephemeral=True)
            return
        if not skill_name.strip() or len(skill_name.strip()) > 60 or not skill_text.strip() or len(skill_text.strip()) > 200:
            await interaction.response.send_message("ชื่อสกิลต้องไม่เกิน 60 ตัวอักษร และข้อความสกิลไม่เกิน 200 ตัวอักษรครับ", ephemeral=True)
            return
        key = boss_id.strip().casefold()
        if not all(ch.isalnum() or ch in "_-" for ch in key):
            await interaction.response.send_message("รหัสบอสใช้ได้เฉพาะตัวอักษรอังกฤษ ตัวเลข _ และ - ครับ", ephemeral=True)
            return
        definitions = _status_definitions()
        attack_status_key = attack_status_id.strip().casefold() if attack_status_id else None
        skill_status_key = skill_status_id.strip().casefold() if skill_status_id else None
        if attack_status_key and attack_status_key not in definitions:
            await interaction.response.send_message("ไม่พบสถานะโจมตีปกติ ใช้ `/status_list` ตรวจรหัสสถานะครับ", ephemeral=True)
            return
        if skill_status_key and skill_status_key not in definitions:
            await interaction.response.send_message("ไม่พบสถานะสกิลบอส ใช้ `/status_list` ตรวจรหัสสถานะครับ", ephemeral=True)
            return
        image = _valid_image_url(image_url)
        if image_url and not image:
            await interaction.response.send_message("ลิงก์รูปต้องเป็น URL http:// หรือ https:// ที่ถูกต้องครับ", ephemeral=True)
            return
        bosses = _boss_templates()
        bosses[key] = {
            "name": name.strip(), "level": int(level), "max_hp": int(max_hp),
            "atk": int(atk), "def": int(defense), "gold_reward": int(gold_reward),
            "xp_reward": int(xp_reward), "skill": {
                "name": skill_name.strip(), "damage": int(skill_damage), "text": skill_text.strip(),
                "status_id": skill_status_key, "chance": int(skill_status_chance),
            },
            "attack_status": {"status_id": attack_status_key, "chance": int(attack_status_chance)},
            "image_url": image,
        }
        data._save_json("bosses", bosses)
        embed = discord.Embed(
            title=f"👹 บันทึกบอส: {name.strip()}",
            description=f"รหัส `{key}` · Lv.{level}\n❤️ HP `{max_hp:,}` · ⚔️ ATK `{atk}` · 🛡️ DEF `{defense}`",
            color=discord.Color.dark_red(),
        )
        embed.add_field(name="สกิลพิเศษ", value=f"**{skill_name}** · ดาเมจฐาน `{skill_damage}`\n{skill_text}", inline=False)
        status_details = []
        if attack_status_key:
            status_details.append(f"โจมตีปกติ: **{definitions[attack_status_key].get('name', attack_status_key)}** · {attack_status_chance}%")
        if skill_status_key:
            status_details.append(f"สกิลบอส: **{definitions[skill_status_key].get('name', skill_status_key)}** · {skill_status_chance}%")
        if status_details:
            embed.add_field(name="🧿 สถานะที่บอสทำให้ติด", value="\n".join(status_details), inline=False)
        embed.add_field(name="รางวัลรวม", value=f"{gold_reward:,} Gold · {xp_reward:,} XP", inline=True)
        if image:
            embed.set_image(url=image)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @boss_create.autocomplete("attack_status_id")
    async def boss_attack_status_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._status_autocomplete(interaction, current)

    @boss_create.autocomplete("skill_status_id")
    async def boss_skill_status_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._status_autocomplete(interaction, current)

    @app_commands.command(name="boss_open", description="เปิดกิจกรรมบอสในห้องที่เลือก")
    @app_commands.guild_only()
    @app_commands.describe(boss_id="รหัสบอสที่สร้างไว้", channel="ห้องสำหรับต่อสู้ (ค่าเริ่มต้นคือห้องนี้)")
    async def boss_open(self, interaction: discord.Interaction, boss_id: str, channel: Optional[discord.TextChannel] = None):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        if interaction.guild_id is None:
            await interaction.response.send_message("เปิดบอสได้เฉพาะในเซิร์ฟเวอร์ครับ", ephemeral=True)
            return
        if interaction.guild_id in self.active_bosses:
            await interaction.response.send_message("เซิร์ฟเวอร์นี้มีบอสที่กำลังต่อสู้อยู่แล้วครับ", ephemeral=True)
            return
        boss = _boss_templates().get(boss_id.strip().casefold())
        if not isinstance(boss, dict):
            await interaction.response.send_message("ไม่พบรหัสบอสนี้ ใช้ `/boss_list` ตรวจสอบได้ครับ", ephemeral=True)
            return
        target_channel = channel or interaction.channel
        if target_channel is None or not hasattr(target_channel, "send"):
            await interaction.response.send_message("เลือกห้องข้อความที่บอทส่งข้อความได้ครับ", ephemeral=True)
            return
        encounter = {
            **boss,
            "id": f"{interaction.guild_id}-{random.randrange(100000, 999999)}",
            "boss_id": boss_id.strip().casefold(), "guild_id": interaction.guild_id,
            "channel_id": target_channel.id, "message_id": None,
            "hp": _safe_int(boss.get("max_hp")), "status": "active", "round": 1,
            "phase": 1, "boss_turn_ready": False, "players": {},
        }
        self.active_bosses[interaction.guild_id] = encounter
        try:
            message = await target_channel.send(
                content="🚨 **สัญญาณเตือนภัยดังขึ้น!** รวมทีมแล้วกดปุ่มเข้าร่วมเพื่อรับมือบอสได้ทันที",
                embed=self._build_embed(encounter),
                view=BossBattleView(self, interaction.guild_id),
            )
            encounter["message_id"] = message.id
        except discord.HTTPException:
            self.active_bosses.pop(interaction.guild_id, None)
            await interaction.response.send_message("❌ เปิดบอสในห้องนี้ไม่ได้ครับ ตรวจสิทธิ์การส่งข้อความของบอท", ephemeral=True)
            return
        await interaction.response.send_message(f"✅ เปิดบอส **{boss['name']}** ใน {target_channel.mention} แล้วครับ", ephemeral=True)

    @app_commands.command(name="boss_join", description="เข้าร่วมการต่อสู้บอสที่เปิดอยู่")
    @app_commands.guild_only()
    async def boss_join(self, interaction: discord.Interaction):
        encounter = self.active_bosses.get(interaction.guild_id or 0)
        if not encounter:
            await interaction.response.send_message("ตอนนี้ไม่มีบอสเปิดอยู่ครับ", ephemeral=True)
            return
        ok, message = self._add_participant(encounter, interaction.user.id, interaction.user.display_name)
        if not ok:
            await interaction.response.send_message(message, ephemeral=True)
            return
        await interaction.response.send_message(message, ephemeral=True)
        await self._refresh_public(encounter)

    @app_commands.command(name="boss_leave", description="ถอนตัวจากการต่อสู้บอส")
    @app_commands.guild_only()
    async def boss_leave(self, interaction: discord.Interaction):
        encounter = self.active_bosses.get(interaction.guild_id or 0)
        uid = str(interaction.user.id)
        if not encounter or uid not in encounter.get("players", {}):
            await interaction.response.send_message("คุณไม่ได้เข้าร่วมบอสครับ", ephemeral=True)
            return
        if encounter.get("boss_turn_ready"):
            await interaction.response.send_message("รอให้บอสทำแอ็กชันจบรอบก่อนค่อยถอนตัวครับ", ephemeral=True)
            return
        encounter["players"].pop(uid)
        await interaction.response.send_message("คุณถอนตัวจากการต่อสู้บอสแล้วครับ", ephemeral=True)
        await self._refresh_public(encounter)

    @app_commands.command(name="boss_status", description="ดูสถานะบอสและผู้เข้าร่วม")
    @app_commands.guild_only()
    async def boss_status(self, interaction: discord.Interaction):
        encounter = self.active_bosses.get(interaction.guild_id or 0)
        if not encounter:
            await interaction.response.send_message("ตอนนี้ไม่มีบอสเปิดอยู่ครับ", ephemeral=True)
            return
        await interaction.response.send_message(embed=self._build_embed(encounter), ephemeral=True)

    @app_commands.command(name="boss_control", description="เปิดแผงควบคุมการกระทำของบอส (ผู้ดูแลเท่านั้น)")
    @app_commands.guild_only()
    @app_commands.describe(force="เปิดเทิร์นบอสทันทีโดยไม่รอให้ผู้เล่นทำแอ็กชันครบ")
    async def boss_control(self, interaction: discord.Interaction, force: bool = False):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 แผงควบคุมบอสใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        encounter = self.active_bosses.get(interaction.guild_id or 0)
        if not encounter:
            await interaction.response.send_message("ไม่มีบอสที่กำลังต่อสู้อยู่ครับ", ephemeral=True)
            return
        living = [p for p in encounter["players"].values() if _safe_int(p.get("hp")) > 0]
        if not living:
            await interaction.response.send_message("ยังไม่มีผู้เล่นที่มีชีวิตเข้าร่วมครับ", ephemeral=True)
            return
        if force:
            encounter["boss_turn_ready"] = True
        if not encounter.get("boss_turn_ready"):
            await interaction.response.send_message("ยังไม่ถึงเทิร์นบอสครับ ผู้เล่นที่ยังไม่ได้เลือกแอ็กชันจะแสดงอยู่ใน `/boss_status`", ephemeral=True)
            return
        embed = discord.Embed(
            title=f"🎛️ แผงควบคุมบอส · {encounter['name']}",
            description=(
                f"รอบ {encounter['round']} · เฟส {encounter['phase']}\n"
                f"เลือกการกระทำ บอสจะประกาศในห้องต่อสู้โดยไม่แสดงชื่อผู้ควบคุม"
            ),
            color=discord.Color.dark_red(),
        )
        await interaction.response.send_message(embed=embed, view=BossControllerView(self, interaction.guild_id), ephemeral=True)

    @app_commands.command(name="boss_close", description="ปิดกิจกรรมบอสที่กำลังเปิดอยู่")
    @app_commands.guild_only()
    async def boss_close(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("🔒 คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        encounter = self.active_bosses.get(interaction.guild_id or 0)
        if not encounter:
            await interaction.response.send_message("ไม่มีบอสที่เปิดอยู่ครับ", ephemeral=True)
            return
        encounter["status"] = "closed"
        await interaction.response.send_message(f"ปิดบอส **{encounter['name']}** แล้วครับ", ephemeral=True)
        await self._refresh_public(encounter, event=f"🏁 กิจกรรมบอส **{encounter['name']}** จบลงแล้ว", finished=True)
        self.active_bosses.pop(interaction.guild_id or 0, None)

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
