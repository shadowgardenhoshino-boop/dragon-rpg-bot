import logging
import random
import time
import uuid
from pathlib import Path
from typing import Dict, Optional
from urllib.parse import urlsplit
import discord
from discord import app_commands
from discord.ext import commands

import data
from cogs.cogszone_spawns import get_zone_for_channel, pick_zone_monster, resolve_zone_key

ACTIVE_BATTLES: Dict[str, dict] = {}
log = logging.getLogger(__name__)
DEFAULT_ACTION_COOLDOWN = 3.0
ACTION_COOLDOWN_SECONDS = DEFAULT_ACTION_COOLDOWN


def _get_player_action_cooldown(player: dict) -> float:
    """ดึงคูลดาวน์การตีจากอาวุธที่ผู้เล่นถืออยู่"""
    try:
        cd = float(player.get("action_cooldown", DEFAULT_ACTION_COOLDOWN))
        return max(0.3, min(10.0, cd))
    except (TypeError, ValueError):
        return DEFAULT_ACTION_COOLDOWN


def _consume_battle_action_cooldown(battle: dict, user_id: int, player: dict) -> float:
    """Consume a short per-player action cooldown; return remaining seconds if blocked."""
    now = time.monotonic()
    cooldowns = battle.setdefault("action_cooldowns", {})
    if not isinstance(cooldowns, dict):
        cooldowns = battle["action_cooldowns"] = {}
    uid = str(user_id)
    previous = cooldowns.get(uid)
    cooldown_seconds = _get_player_action_cooldown(player)
    remaining = cooldown_seconds - (now - previous) if isinstance(previous, (int, float)) else 0.0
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
    return expired


def _calc_damage(atk: float, defense: float, multiplier: float = 1.0) -> int:
    raw = (atk * multiplier) - (defense * 0.4)
    return max(1, int(round(raw)))


def _roll_dodge_score(ref: int, spd: int) -> float:
    base = (ref * 0.15) + (spd * 0.05) + random.uniform(0.0, 4.0)
    return round(base, 2)


def _check_dodge_success(dodge_score: float, dodge_req: float) -> bool:
    return dodge_score > dodge_req


def _valid_image_url(value) -> Optional[str]:
    if not isinstance(value, str):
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


def _monster_image_file(image_ref: object) -> Optional[discord.File]:
    if not isinstance(image_ref, str) or not image_ref.strip():
        return None
    try:
        base = Path("monster_images").resolve()
        path = Path(image_ref).resolve()
        if path == base or base not in path.parents or not path.is_file():
            return None
        return discord.File(path, filename=path.name)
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
    return None


def _weapon_skill_list(item: object) -> list[dict]:
    if not isinstance(item, dict):
        return []
    skills = item.get("weapon_skills")
    if isinstance(skills, list) and skills:
        return [dict(skill) for skill in skills if isinstance(skill, dict)]
    legacy = item.get("weapon_skill")
    return [dict(legacy)] if isinstance(legacy, dict) else []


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
        "สมาชิกแต่ละคนเลือกได้ 1 แอ็กชันต่อรอบ • มอนสเตอร์จะสุ่มสวนกลับเมื่อทุกคนเลือกแล้ว"
        if party_mode else "เลือกการกระทำจากปุ่มด้านล่างเพื่อดำเนินเทิร์นต่อไป"
    )
    embed = discord.Embed(
        title=f"⚔️ {mode_label}",
        description=(
            f"## {player_name}  ⚔️  {mob_name}\n"
            f"{instruction}\n⏱️ คูลดาวน์ขึ้นอยู่กับอาวุธที่ถืออยู่\n\n"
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
            cd = _get_player_action_cooldown(member)
            rows.append(
                f"{status} **{name}** · Lv.{int(member.get('level', 1))}\n"
                f"❤️ HP {_meter(hp, max_hp, filled='🟩', empty='⬛', width=10)} `{max(0, hp)}/{max_hp}` · {_percent(hp, max_hp)}%\n"
                f"💧 MP {_meter(mp, max_mp, filled='🟦', empty='⬛', width=10)} `{max(0, mp)}/{max_mp}` · {_percent(mp, max_mp)}%\n"
                f"⚔️ `{int(member.get('atk', 0))}`  🛡️ `{int(member.get('def', 0))}`  "
                f"💨 `{int(member.get('spd', 0))}`  🌀 `{int(member.get('ref', 0))}`\n"
                f"⏱️ คูลดาวน์ `{cd:g}` วิ"
                + (f"\n✨ บัพ: {active_buffs}" if active_buffs else "")
            )
        roster = "\n\n".join(rows) or "ไม่มีสมาชิกในฉากต่อสู้"
        embed.add_field(name=f"👥 สมาชิกปาร์ตี้ · {len(rows)} คน", value=roster[:1024], inline=True)
    else:
        name = _display_name(player.get("name"))
        hp, max_hp = int(player.get("hp", 0)), max(1, int(player.get("max_hp", 1)))
        mp, max_mp = int(player.get("mp", 0)), max(1, int(player.get("max_mp", 1)))
        active_buffs = _active_buff_text(player)
        cd = _get_player_action_cooldown(player)
        embed.add_field(
            name=f"🧙 ผู้เล่น · Lv.{int(player.get('level', 1))}",
            value=(
                f"**{name}** · {player.get('class_key', 'นักผจญภัย')}\n"
                f"❤️ HP {_meter(hp, max_hp, filled='🟩', empty='⬛', width=10)} `{max(0, hp)}/{max_hp}` · {_percent(hp, max_hp)}%\n"
                f"💧 MP {_meter(mp, max_mp, filled='🟦', empty='⬛', width=10)} `{max(0, mp)}/{max_mp}` · {_percent(mp, max_mp)}%\n\n"
                f"⚔️ ATK `{int(player.get('atk', 0))}`  ·  🛡️ DEF `{int(player.get('def', 0))}`\n"
                f"💨 SPD `{int(player.get('spd', 0))}`  🌀 REF `{int(player.get('ref', 0))}`\n"
                f"⏱️ คูลดาวน์การตี `{cd:g}` วิ"
                + (f"\n✨ บัพที่ทำงาน: {active_buffs}" if active_buffs else "")
            ),
            inline=True,
        )

    mob_hp, mob_max_hp = int(mob.get("hp", 0)), max(1, int(mob.get("max_hp", 1)))
    mob_buffs = _active_buff_text(mob)
    embed.add_field(
        name=f"👾 มอนสเตอร์ · Lv.{int(mob.get('level', 1))}",
        value=(
            f"**{mob_name}**\n"
            f"❤️ HP {_meter(mob_hp, mob_max_hp, filled='🟥', empty='⬛', width=10)} `{max(0, mob_hp)}/{mob_max_hp}` · {_percent(mob_hp, mob_max_hp)}%\n\n"
            f"⚔️ ATK `{int(mob.get('atk', 0))}`  ·  🛡️ DEF `{int(mob.get('def', 0))}`\n"
            f"💨 SPD `{int(mob.get('spd', 0))}`  🌀 REF `{int(mob.get('ref', 0))}`"
            + (f"\n✨ บัพที่ทำงาน: {mob_buffs}" if mob_buffs else "")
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

    embed.set_footer(text=f"⏱️ คูลดาวน์ขึ้นกับอาวุธ  ·  รหัสฉาก {battle.get('id', '—')}")
    image_url = _valid_image_url(mob.get("image"))
    if image_url:
        embed.set_image(url=image_url)
    elif battle.get("monster_image_attachment"):
        embed.set_image(url=f"attachment://{battle['monster_image_attachment']}")
    return embed


def build_battle_event_embed(battle: dict, event_text: str) -> discord.Embed:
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
    skills = mob.get("skills", [])
    if not isinstance(skills, list):
        skills = []
    turn = max(1, int(battle.get("turn", 1)))
    skill_cooldowns = battle.setdefault("mob_skill_cooldowns", {})
    if not isinstance(skill_cooldowns, dict):
        skill_cooldowns = battle["mob_skill_cooldowns"] = {}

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
            return f"💥 **{mob['name']}** {action} ใส่ **{target_name}** (รัศมี `{radius_m}m`, เกณฑ์ `> {dodge_req}`) หลบได้ `{score}` แต้ม (**ไม่พ้นเกณฑ์**) โดน **{dmg}** ดาเมจ!"

        player["hp"] -= dmg
        return f"🔥 **{mob['name']}** {action} ใส่ **{target_name}** (รัศมี `{radius_m}m`, หลบต้อง `> {dodge_req}`) ทำดาเมจ **{dmg}**!"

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
        return f"🛡️ **{mob['name']}** {attack_text} ใส่ **{target_name}** หลบได้ `{score}` แต้ม (`<= 1.5`) โดนครึ่งหนึ่ง **{half_dmg}** ดาเมจ!"

    player["hp"] -= dmg
    return f"👾 **{mob['name']}** {attack_text} ใส่ **{target_name}** ทำดาเมจ **{dmg}**!"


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


def _battle_for_user(user_id: int | str):
    uid = str(user_id)
    return next((battle for battle in ACTIVE_BATTLES.values() if str(battle.get("player_id")) == uid or uid in battle.get("players", {})), None)


class BattleView(discord.ui.View):
    def __init__(self, battle_id: str, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.battle_id = battle_id

    async def on_timeout(self):
        ACTIVE_BATTLES.pop(self.battle_id, None)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        battle = ACTIVE_BATTLES.get(self.battle_id)
        if not battle:
            await interaction.response.send_message("การต่อสู้นี้จบลงหรือหมดอายุแล้วครับ", ephemeral=True)
            return False
        if battle.get("party_mode") and str(interaction.user.id) in battle["players"]:
            member = battle["players"][str(interaction.user.id)]
            if member["hp"] <= 0 or member.get("retreated"):
                await interaction.response.send_message("ตัวละครของคุณหมดสภาพการต่อสู้แล้วครับ", ephemeral=True)
                return False
            return True
        if interaction.user.id != battle["player_id"]:
            await interaction.response.send_message("ปุ่มนี้เฉพาะผู้เล่นที่เป็นเจ้าของฉากต่อสู้ครับ", ephemeral=True)
            return False
        return True

    async def _cooldown_check(self, interaction: discord.Interaction, battle: dict) -> bool:
        player = _actor_state(battle, interaction)
        remaining = _consume_battle_action_cooldown(battle, interaction.user.id, player)
        if remaining > 0:
            await interaction.response.send_message(
                f"⏱️ รออีก **{remaining:.1f} วินาที** แล้วค่อยเลือกการกระทำถัดไปครับ "
                f"(คูลดาวน์อาวุธนี้ `{_get_player_action_cooldown(player):g}` วิ)",
                ephemeral=True,
            )
            return False
        return True

    async def _render_battle(self, interaction: discord.Interaction, battle: dict, *, finished: bool = False):
        message = interaction.message
        if message is not None and message.id == battle.get("message_id"):
            await interaction.response.edit_message(
                embed=build_battle_embed(battle),
                view=None if finished else self,
            )
        else:
            await interaction.response.defer(ephemeral=True, thinking=True)
            channel = interaction.channel
            message_id = battle.get("message_id")
            if channel is None or not message_id:
                await interaction.followup.send("อัปเดตฉากต่อสู้ไม่สำเร็จ ลองเปิดฉากใหม่ครับ", ephemeral=True)
                return
            public_message = await channel.fetch_message(int(message_id))
            await public_message.edit(embed=build_battle_embed(battle), view=None if finished else self)
            await interaction.followup.send("อัปเดตหน้าต่อสู้แล้ว", ephemeral=True)

        channel = interaction.channel
        if channel is not None:
            for line in str(battle.get("last_log") or "").splitlines():
                line = line.strip()
                if line:
                    try:
                        await channel.send(embed=build_battle_event_embed(battle, line))
                    except discord.HTTPException:
                        log.exception("Could not send combat event message for battle %s", battle.get("id"))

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
                    data.save_players(players_db)
                _persist_battle_players(battle)
                battle["last_log"] = f"{log_msg}\n🏆 ปาร์ตี้ชนะ **{mob['name']}**! แบ่ง {reward} Gold ให้สมาชิกแล้ว"
                ACTIVE_BATTLES.pop(self.battle_id, None)
                await self._render_battle(interaction, battle, finished=True)
                return
            if not alive:
                _persist_battle_players(battle)
                escaped = any(state.get("retreated") for state in battle["players"].values())
                battle["last_log"] = f"{log_msg}\n{'🏃 สมาชิกที่เหลือหนีออกจากฉากได้' if escaped else '💀 สมาชิกปาร์ตี้หมดสภาพทั้งหมด พ่ายแพ้ในการต่อสู้'}"
                ACTIVE_BATTLES.pop(self.battle_id, None)
                await self._render_battle(interaction, battle, finished=True)
                return
            living_ids = [pid for pid, state in battle["players"].items() if state["hp"] > 0 and not state.get("retreated")]
            if all(battle["acted"].get(pid) == battle["turn"] for pid in living_ids):
                target = battle["players"][random.choice(living_ids)]
                log_msg += "\n" + await _monster_auto_turn(battle, target)
                expired_buffs = _tick_battle_buffs(battle)
                if expired_buffs:
                    log_msg += "\n⏳ " + " · ".join(expired_buffs)
                battle["turn"] += 1
                battle["acted"] = {}
                if not any(state["hp"] > 0 and not state.get("retreated") for state in battle["players"].values()):
                    _persist_battle_players(battle)
                    escaped = any(state.get("retreated") for state in battle["players"].values())
                    battle["last_log"] = f"{log_msg}\n{'🏃 สมาชิกที่เหลือหนีออกจากฉากได้' if escaped else '💀 สมาชิกปาร์ตี้หมดสภาพทั้งหมด พ่ายแพ้ในการต่อสู้'}"
                    ACTIVE_BATTLES.pop(self.battle_id, None)
                    await self._render_battle(interaction, battle, finished=True)
                    return
            battle["last_log"] = log_msg
            _persist_battle_players(battle)
            await self._render_battle(interaction, battle)
            return

        if mob["hp"] <= 0:
            mob["hp"] = 0
            _persist_battle_players(battle)
            battle["last_log"] = f"{log_msg}\n🏆 **ชนะการต่อสู้!** เอาชนะ **{mob['name']}** ได้สำเร็จ!"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return

        if player["hp"] <= 0:
            player["hp"] = 0
            _persist_battle_players(battle)
            battle["last_log"] = f"{log_msg}\n💀 **พ่ายแพ้!** คุณถูก **{mob['name']}** โค่นลงแล้ว"
            ACTIVE_BATTLES.pop(self.battle_id, None)
            await self._render_battle(interaction, battle, finished=True)
            return

        expired_buffs = _tick_battle_buffs(battle)
        if expired_buffs:
            battle["last_log"] += "\n⏳ " + " · ".join(expired_buffs)
        battle["turn"] += 1
        _persist_battle_players(battle)
        await self._render_battle(interaction, battle)

    @discord.ui.button(label="ตีสวน", style=discord.ButtonStyle.danger, emoji="⚔️")
    async def counter_attack(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้หลบก่อนครับ", ephemeral=True)
            return
        if not await self._cooldown_check(interaction, battle):
            return
        player = _actor_state(battle, interaction)
        mob = battle["mob"]

        dmg = _calc_damage(player["atk"], mob["def"], 1.0)
        mob["hp"] -= dmg
        msg = f"⚔️ **{player['name']}** ตีสวนใส่ **{mob['name']}** ทำดาเมจ **{dmg}**!"

        if mob["hp"] > 0 and not battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += "\n" + await _monster_auto_turn(battle)
        elif mob["hp"] > 0 and battle.get("controlled_by_admin") and not battle.get("party_mode"):
            msg += f"\n🌫️ **{mob['name']}** ตั้งท่ารับมือและเฝ้าดูจังหวะของคุณ..."

        await self._finish_check_and_render(interaction, battle, msg)

    @discord.ui.button(label="หลบ", style=discord.ButtonStyle.primary, emoji="🌀")
    async def dodge_action(self, interaction: discord.Interaction, button: discord.ui.Button):
        battle = ACTIVE_BATTLES[self.battle_id]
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
        damage = _calc_damage(player["atk"], mob["def"], multiplier)
        is_critical = random.random() * 100 < crit_chance
        if is_critical:
            damage *= 2
        mob["hp"] -= damage
        crit_line = f"\n💥 **คริติคอล!** (โอกาส {crit_chance:.1f}%)" if is_critical else f"\nโอกาสติดคริ {crit_chance:.1f}%"
        description = str(skill.get("description") or "")
        desc_line = f"\n_{description}_" if description else ""
        log_msg = (
            f"✨ **{player['name']}** ใช้สกิลอาวุธ **{skill_name}** "
            f"(พลัง ×{multiplier:g}, ใช้ MP {mp_cost}) ทำดาเมจ **{damage}**!{crit_line}{desc_line}"
        )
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
            dmg = _calc_damage(player["atk"], mob["def"], 1.35)
            mob["hp"] -= dmg
            msg = f"✨ **{player['name']}** ใช้ท่าพลังพื้นฐาน (รัศมี `1.5m`) ทำดาเมจ **{dmg}**!"
        else:
            sk = skills[0]
            mp_cost = int(sk.get("mp_cost", 0))
            if player["mp"] < mp_cost:
                await interaction.response.send_message("MP ไม่พอใช้สกิลครับ!", ephemeral=True)
                return
            if not await self._cooldown_check(interaction, battle):
                return
            player["mp"] -= mp_cost
            dmg = _calc_damage(player["atk"], mob["def"], float(sk.get("multiplier", 1.5)))
            mob["hp"] -= dmg
            msg = f"✨ **{player['name']}** ใช้สกิล **{sk['name']}** (รัศมี `{sk.get('radius_m', 2.0)}m`, ใช้ MP `{mp_cost}`) ทำดาเมจ **{dmg}**!"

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
            await interaction.response.edit_message(embed=build_battle_embed(battle), view=None)
            if interaction.channel is not None:
                try:
                    await interaction.channel.send(embed=build_battle_event_embed(battle, battle["last_log"]))
                except discord.HTTPException:
                    log.exception("Could not send retreat event for battle %s", battle.get("id"))
            return

        msg = f"🚫 **{player['name']}** พยายามวิ่งหนีแต่ไม่สำเร็จ!"
        if not battle.get("controlled_by_admin"):
            msg += "\n" + await _monster_auto_turn(battle)
        await self._finish_check_and_render(interaction, battle, msg)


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

    try:
        action_cd = float(weapon_info.get("attack_cooldown", DEFAULT_ACTION_COOLDOWN))
    except (TypeError, ValueError):
        action_cd = DEFAULT_ACTION_COOLDOWN
    action_cd = max(0.3, min(10.0, action_cd))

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
        "image": mob_template.get("image") or mob_template.get("image_url", ""),
        "skills": list(mob_template.get("skills", [])) if isinstance(mob_template.get("skills", []), list) else [],
        "gold": max(0, int(mob_template.get("gold", 0))),
    }

    player_state = {
        "name": p_raw.get("name", user.display_name),
        "class_key": str(p_raw.get("class_key", "warrior")),
        "luk": int(p_raw.get("luk", data.CLASSES.get(str(p_raw.get("class_key", "warrior")), {}).get("luk", 5))),
        "weapon": p_raw.get("weapon"),
        "weapon_skill": weapon_skills[0] if weapon_skills else None,
        "weapon_skills": weapon_skills,
        "action_cooldown": action_cd,
        "level": int(p_raw.get("level", 1)),
        "hp": int(p_raw.get("hp", 150)),
        "max_hp": int(p_raw.get("max_hp", 150)),
        "mp": int(p_raw.get("mp", 60)),
        "max_mp": int(p_raw.get("max_mp", 60)),
        "atk": int(data.get_total_stats(p_raw)[0]) if p_raw else 25,
        "def": int(data.get_total_stats(p_raw)[1]) if p_raw else 10,
        "spd": int(p_raw.get("spd", 12)),
        "ref": int(p_raw.get("ref", 12)),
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

            try:
                action_cd = float(weapon_info.get("attack_cooldown", DEFAULT_ACTION_COOLDOWN))
            except (TypeError, ValueError):
                action_cd = DEFAULT_ACTION_COOLDOWN
            action_cd = max(0.3, min(10.0, action_cd))

            party_states[str(member_id)] = {
                "name": record.get("rp_name") or record.get("name") or str(member_id),
                "class_key": class_key,
                "luk": int(record.get("luk", data.CLASSES.get(class_key, {}).get("luk", 5))),
                "weapon": record.get("weapon"),
                "weapon_skill": weapon_skills[0] if weapon_skills else None,
                "weapon_skills": weapon_skills,
                "action_cooldown": action_cd,
                "level": max(1, int(record.get("level", 1))),
                "hp": max(0, min(max_hp, int(record.get("hp", max_hp)))),
                "max_hp": max_hp,
                "mp": max(0, min(max_mp, int(record.get("mp", max_mp)))),
                "max_mp": max_mp,
                "atk": max(1, int(total_atk)),
                "def": max(0, int(total_def)),
                "spd": max(0, int(record.get("spd", 12))),
                "ref": max(0, int(record.get("ref", 12))),
                "skills": list(record.get("skills", [])) if isinstance(record.get("skills", []), list) else [],
                "dodging_next": False,
                "retreated": False,
            }
    if party_states:
        player_state = party_states.get(str(user.id)) or next(iter(party_states.values()))

    battle = {
        "id": battle_id,
        "channel_id": getattr(channel, "id", None),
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
    }
    ACTIVE_BATTLES[battle_id] = battle

    view = BattleView(battle_id=battle_id)
    try:
        image_url = _valid_image_url(mob_copy.get("image"))
        image_file = None if image_url else _monster_image_file(mob_copy.get("image"))
        if image_file is not None:
            battle["monster_image_attachment"] = image_file.filename
        message = await channel.send(
            embed=build_battle_embed(battle),
            view=view,
            file=image_file,
        )
        battle["message_id"] = message.id
    except Exception:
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

    async def start_party_hunt(self, interaction: discord.Interaction, member_ids: list[str], party_id: str):
        if interaction.guild_id is None:
            return await interaction.response.send_message("ล่าปาร์ตี้ได้เฉพาะในเซิร์ฟเวอร์ครับ", ephemeral=True)
        players_db = data.load_players()
        members = {str(uid): players_db[str(uid)] for uid in member_ids if isinstance(players_db.get(str(uid)), dict)}
        if not members:
            return await interaction.response.send_message("ไม่พบตัวละครสมาชิกในปาร์ตี้ครับ", ephemeral=True)
        if any(
            (battle.get("party_mode") and any(uid in battle.get("players", {}) for uid in members))
            or (not battle.get("party_mode") and str(battle.get("player_id")) in members)
            for battle in ACTIVE_BATTLES.values()
        ):
            return await interaction.response.send_message("มีสมาชิกคนหนึ่งกำลังต่อสู้อยู่แล้วครับ", ephemeral=True)
        monsters = data._load_json("monsters", {})
        if not isinstance(monsters, dict) or not monsters:
            return await interaction.response.send_message("ยังไม่มีมอนสเตอร์ในระบบ ใช้ `/monster_create` ก่อนครับ", ephemeral=True)
        zone_key = get_zone_for_channel(interaction.channel_id) if interaction.channel_id else None
        mob = pick_zone_monster(zone_key, monsters) if zone_key else None
        if zone_key and mob is None:
            return await interaction.response.send_message("รอบนี้ไม่มีมอนสเตอร์เกิดในโซนครับ ลองใหม่อีกครั้งได้", ephemeral=True)
        if mob is None:
            mob = random.choice(list(monsters.values()))
        await interaction.response.defer()
        await start_battle(
            interaction.channel,
            interaction.user,
            mob,
            source="party_hunt",
            party_players=members,
            party_id=str(party_id),
        )
        await interaction.followup.send("👥 เริ่มต่อสู้ในฉากเดียวกันแล้ว สมาชิกใช้ปุ่มโจมตี หลบ สกิล หรือไอเทมบนหน้าจอได้เลย", ephemeral=True)

    @app_commands.command(name="hunt", description="ออกล่ามอนสเตอร์ในโซนปัจจุบัน หรือเลือกโซนเอง")
    @app_commands.describe(zone="เลือกโซนที่จะล่า (ไม่ระบุจะใช้โซนของห้องนี้)")
    async def hunt(self, interaction: discord.Interaction, zone: Optional[str] = None):
        if _battle_for_user(interaction.user.id):
            return await interaction.response.send_message("คุณอยู่ในการต่อสู้อยู่แล้วครับ", ephemeral=True)
        monsters = data._load_json("monsters", {})
        if not monsters:
            await interaction.response.send_message("ยังไม่มีมอนสเตอร์ในระบบ ใช้ `/monster_create` ก่อนครับ", ephemeral=True)
            return
        if zone:
            zone_key = resolve_zone_key(zone)
            if zone_key is None:
                await interaction.response.send_message("ไม่พบโซนนี้ครับ ตรวจชื่อโซนแล้วลองใหม่", ephemeral=True)
                return
        else:
            zone_key = get_zone_for_channel(interaction.channel_id) if interaction.channel_id else None
        mob = pick_zone_monster(zone_key, monsters) if zone_key else None
        if zone_key and mob is None:
            await interaction.response.send_message(
                "🎲 รอบนี้ไม่มีมอนสเตอร์ตัวใดผ่านการสุ่มเกิดในโซนนี้ ลองใช้ `/hunt` อีกครั้งครับ",
                ephemeral=True,
            )
            return
        if mob is None:
            mob = random.choice(list(monsters.values()))
        await interaction.response.defer()
        await start_battle(interaction.channel, interaction.user, mob, source="hunt")
        await interaction.followup.send("🏹 เริ่มฉากล่ามอนสเตอร์แล้ว!", ephemeral=True)

    @hunt.autocomplete("zone")
    async def hunt_zone_autocomplete(self, interaction: discord.Interaction, current: str):
        zones = data._load_json("zones", {})
        if not isinstance(zones, dict):
            return []
        needle = current.strip().casefold()
        choices = []
        for key, info in zones.items():
            if not isinstance(info, dict):
                continue
            name = str(info.get("name", key))
            if needle and needle not in str(key).casefold() and needle not in name.casefold():
                continue
            choices.append(app_commands.Choice(name=f"{name} ({key})"[:100], value=str(key)[:100]))
        return choices[:25]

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
        await interaction.response.send_message(
            embed=build_battle_embed(found),
            file=image_file,
            ephemeral=True,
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
    if bot.get_cog("BattleUICog") is not None:
        log.warning("BattleUICog is already registered; skipping duplicate setup")
        return
    await bot.add_cog(BattleUICog(bot))