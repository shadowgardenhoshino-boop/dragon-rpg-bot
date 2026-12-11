import logging
import random
import time
import discord
from discord.ext import commands
from data import (
    MONSTERS,
    load_players,
    save_players,
    load_custom_monsters,
    _load_json,
    get_total_stats,
    get_reflex_dodge,
    get_luck_bonuses,
)
from ui_frame import make_frame
from cogs.cogszone_spawns import get_zone_for_channel, pick_zone_monster

log = logging.getLogger(__name__)

WALK_TRIGGERS = {
    "เดิน",
    "เดินต่อ",
    "เดินต่อไป",
    "เดินทาง",
    "เดินทางต่อ",
    "ออกเดินทาง",
    "เริ่มเดิน",
    "กำลังเดิน",
    "เดินเข้าไป",
    "เดินลึกเข้าไป",
    "เดินผ่าน",
    "เดินในป่า",
    "เดินเข้าป่า",
    "เข้าไปในป่า",
    "เดินสำรวจ",
    "สำรวจ",
    "สำรวจป่า",
    "ออกสำรวจ",
    "เข้าไปสำรวจ",
    "สำรวจบริเวณนี้",
    "สำรวจรอบๆ",
    "ลุย",
    "ลุยป่า",
    "ผจญภัย",
    "มุ่งหน้าเข้าป่า",
    "walk",
    "walking",
    "go walking",
    "travel",
    "เดินหน้า",
    "explore",
    "exploring",
    "roam",
}

_SHORT_WALK_TRIGGERS = {"เดิน", "ลุย", "walk", "travel", "explore", "roam"}


def _is_walk_trigger(content: str) -> bool:
    """รับทั้งคำสั่งสั้นและประโยคโรลเพลย์ที่มีวลีออกเดินทาง/สำรวจชัดเจน"""
    normalized = " ".join(str(content or "").lower().split())
    normalized = normalized.strip(" \t\r\n*_~`.,!?。、。，！？”’'\"()[]{}<>:;—-")
    if normalized in WALK_TRIGGERS:
        return True
    # คำสั้นๆ ใช้ได้เฉพาะแบบพิมพ์เดี่ยว ป้องกันข้อความคุยทั่วไปเรียกสุ่มโดยไม่ตั้งใจ
    return any(
        trigger not in _SHORT_WALK_TRIGGERS and trigger in normalized
        for trigger in WALK_TRIGGERS
    )

AMBUSH_COOLDOWN_SECONDS = 10.0


def _party_member_ids(players: dict, uid: str, guild_id: int) -> list[str]:
    """Return this server's registered party members, or the solo player."""
    player = players.get(str(uid), {})
    party_id = player.get("party_id") if isinstance(player, dict) else None
    if not party_id and isinstance(player, dict) and isinstance(player.get("party"), dict):
        party_id = player["party"].get("id", uid)
    if not party_id:
        return [str(uid)]
    for leader_uid, leader in players.items():
        if not isinstance(leader, dict) or not isinstance(leader.get("party"), dict):
            continue
        party = leader["party"]
        if str(party.get("id", leader_uid)) != str(party_id):
            continue
        if str(party.get("guild_id")) != str(guild_id):
            return [str(uid)]
        return [str(member_id) for member_id in party.get("members", []) if str(member_id) in players]
    return [str(uid)]


class AmbushCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_walk_time: dict[str, float] = {}

    async def _start_ambush_battle(self, message: discord.Message, target_uid: str, mob: dict):
        """Open the normal battle UI immediately after a monster ambush."""
        player_user = message.guild.get_member(int(target_uid)) if message.guild else None
        if player_user is None:
            try:
                player_user = await self.bot.fetch_user(int(target_uid))
            except (discord.HTTPException, discord.NotFound):
                log.exception("Could not resolve ambush target user %s", target_uid)
                return

        players = load_players()
        party_member_ids = _party_member_ids(players, target_uid, message.guild.id)
        party_records = {
            member_id: players[member_id]
            for member_id in party_member_ids
            if isinstance(players.get(member_id), dict)
        }
        use_party = len(party_records) > 1
        player_record = players.get(target_uid, {})
        party_info = player_record.get("party", {}) if isinstance(player_record, dict) else {}
        party_id = (
            player_record.get("party_id")
            or (party_info.get("id") if isinstance(party_info, dict) else None)
        )
        try:
            # Import lazily so a combat-cog import problem does not prevent the
            # ambush listener itself from loading and reporting the failure.
            from cogs.cogscombat import start_battle

            await start_battle(
                message.channel,
                player_user,
                mob,
                source="ambush",
                party_players=party_records if use_party else None,
                party_id=str(party_id) if use_party and party_id else None,
            )
        except Exception:
            log.exception("Could not start battle after ambush for player %s", target_uid)
            await message.channel.send("⚠️ มอนสเตอร์เข้าโจมตีแล้ว แต่เปิดหน้าต่อสู้ไม่สำเร็จ กรุณาแจ้งผู้ดูแลครับ")

    def _resolve_player(self, message: discord.Message, players: dict) -> tuple[str | None, dict | None, str]:
        """คืนค่า (uid, player_dict, ชื่อที่แสดงในเหตุการณ์)"""
        # 1. กรณีผู้เล่นพิมพ์เองปกติ
        if not message.author.bot:
            uid = str(message.author.id)
            if uid in players:
                p = players[uid]
                display_label = p.get("rp_name") or p.get("name") or message.author.display_name
                return uid, p, display_label
            return None, None, message.author.display_name

        # 2. กรณีส่งผ่าน Webhook (เช่น Tupperbox)
        if message.webhook_id is None:
            return None, None, message.author.display_name

        tupper_name = (message.author.display_name or "").strip().lower()
        if not tupper_name:
            return None, None, "ตัวละครโรลเพลย์"

        # จับคู่จาก rp_name หรือ name ที่บันทึกไว้ในระบบ
        for uid, p in players.items():
            rp_name = str(p.get("rp_name") or "").strip().lower()
            base_name = str(p.get("name") or "").strip().lower()
            if tupper_name == rp_name or (rp_name and rp_name in tupper_name) or tupper_name == base_name:
                return uid, p, p.get("rp_name") or message.author.display_name

        # สำรอง: ลองเทียบกับสมาชิกในกิลด์เดียวกัน
        if message.guild:
            for member in message.guild.members:
                uid = str(member.id)
                if uid not in players:
                    continue
                if tupper_name in {
                    member.display_name.strip().lower(),
                    member.name.strip().lower(),
                }:
                    p = players[uid]
                    return uid, p, message.author.display_name

        return None, None, message.author.display_name

    def _pick_monster_for_player(self, level, channel_id=None):
        zone_key = get_zone_for_channel(channel_id) if channel_id else None
        if zone_key:
            stored = _load_json("monsters", {})
            stored = stored if isinstance(stored, dict) else {}
            zones = _load_json("zones", {})
            zone = zones.get(zone_key, {}) if isinstance(zones, dict) else {}
            monster_keys = zone.get("monsters", []) if isinstance(zone, dict) else []
            if not isinstance(monster_keys, list):
                monster_keys = []
            spawn_chances = zone.get("monster_spawn_chances", {}) if isinstance(zone, dict) else {}
            if not isinstance(spawn_chances, dict):
                spawn_chances = {}
            pool = []
            for key in monster_keys:
                monster = stored.get(key)
                if (
                    not isinstance(monster, dict)
                    or bool(monster.get("is_boss"))
                    or str(monster.get("kind", "")).lower() == "boss"
                ):
                    continue
                try:
                    spawn_weight = max(0, min(100, int(spawn_chances.get(key, 100))))
                except (TypeError, ValueError, OverflowError):
                    spawn_weight = 100
                if spawn_weight:
                    pool.append((monster, spawn_weight))
            if not pool:
                log.warning("Ambush zone %s has no valid non-boss monsters", zone_key)
                return None

            # Prefer monsters that passed the zone spawn roll. If none passed,
            # still choose a monster assigned to the zone; its separate
            # ambush_chance decides whether it attacks this time.
            zone_monster = pick_zone_monster(zone_key, stored)
            if not isinstance(zone_monster, dict) or bool(zone_monster.get("is_boss")) or str(zone_monster.get("kind", "")).lower() == "boss":
                monsters, weights = zip(*pool)
                zone_monster = random.choices(monsters, weights=weights, k=1)[0]
            return dict(zone_monster)

        # Pick monsters near the chosen target's level.
        custom = [
            m for m in load_custom_monsters()
            if not bool(m.get("is_boss")) and str(m.get("kind", "")).lower() != "boss"
        ]
        pool = list(MONSTERS) + custom
        if not pool:
            return {
                "name": "Forest Slime",
                "level": 1,
                "hp": 70,
                "atk": 10,
                "def": 3,
                "spd": 7,
                "ref": 5,
                "xp": 40,
                "gold": 45,
                "drop": "HP Potion",
            }

        nearby = [
            m for m in pool
            if abs(int(m.get("min_lvl", m.get("level", 1))) - int(level)) <= 3
        ]
        chosen = random.choice(nearby if nearby else pool)
        return dict(chosen)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild:
            return

        # อนุญาตเฉพาะคนพิมพ์เอง หรือข้อความที่เป็น Webhook (เช่น Tupperbox)
        if message.author.bot and message.webhook_id is None:
            return

        if not _is_walk_trigger(message.content):
            return

        players = load_players()
        uid, p, actor_name = self._resolve_player(message, players)
        if not uid or not p:
            return

        battle_cog = self.bot.get_cog("BattleUICog")
        if battle_cog and any(
            battle_cog.player_is_battling(member_id)
            for member_id in _party_member_ids(players, uid, message.guild.id)
        ):
            return

        now = time.monotonic()
        party_key = str(p.get("party_id") or uid)
        last_t = self._last_walk_time.get(party_key, 0.0)
        if now - last_t < AMBUSH_COOLDOWN_SECONDS:
            return
        self._last_walk_time[party_key] = now

        # The ambush chooses one living registered party member at random.
        party_members = _party_member_ids(players, uid, message.guild.id)
        living_members = [
            member_id for member_id in party_members
            if isinstance(players.get(member_id), dict)
            and int(players[member_id].get("hp", 0)) > 0
            and (member_id == uid or message.guild.get_member(int(member_id)) is not None)
        ]
        target_uid = random.choice(living_members or [uid])
        p = players[target_uid]
        target_member = message.guild.get_member(int(target_uid))
        actor_name = (
            p.get("rp_name") or p.get("name")
            or (target_member.display_name if target_member else actor_name)
        )
        p_lvl = int(p.get("level", 1))
        _, total_def = get_total_stats(p)
        p_ref = int(p.get("ref", 8))
        dodge_chance = get_reflex_dodge(p)
        crit_chance, drop_bonus = get_luck_bonuses(p)
        mob = self._pick_monster_for_player(p_lvl, message.channel.id)
        if mob is None:
            await message.reply(
                "⚠️ ห้องนี้ยังไม่มีมอนสเตอร์ทั่วไปในโซนที่ตั้งไว้ ให้ผู้ดูแลตรวจ `/zone_add_monster` ครับ",
                mention_author=False,
            )
            return
        try:
            configured_chance = mob.get("ambush_chance")
            ambush_chance = (
                max(0.0, min(100.0, float(configured_chance)))
                if configured_chance is not None
                else max(15.0, 45.0 - (p_ref * 0.25) - (int(p.get("luk", 5)) * 0.15))
            )
        except (TypeError, ValueError):
            ambush_chance = max(15.0, 45.0 - (p_ref * 0.25) - (int(p.get("luk", 5)) * 0.15))
        if random.random() * 100 >= ambush_chance:
            found_gold = random.randint(5, 15 + p_lvl * 3)
            p["gold"] = int(p.get("gold", 0)) + found_gold
            save_players(players)
            safe_embed = make_frame(
                title="🌿 เดินทางปลอดภัย",
                description=(
                    f"**{actor_name}** พบ **{mob.get('name', 'มอนสเตอร์')}** ระหว่างเดินทาง\n"
                    f"มันยังไม่เข้าโจมตีในครั้งนี้ (โอกาส ambush `{ambush_chance:g}%`)\n"
                    f"เก็บทองระหว่างทางได้ `{found_gold:,}` Gold"
                ),
                color=discord.Color.green(),
            )
            await message.reply(embed=safe_embed, mention_author=False)
            return

        mob_name = mob.get("name", "Wild Monster")
        mob_lvl = int(mob.get("min_lvl", mob.get("level", 1)))
        mob_atk = int(mob.get("atk", 12))
        mob_img = mob.get("image_url") if str(mob.get("image_url", "")).startswith(("http://", "https://")) else None

        if random.random() * 100 < dodge_chance:
            embed = make_frame(
                title="💨 ไหวตัวทัน! หลบการลอบโจมตีได้!",
                description=(
                    f"ขณะ **{actor_name}** กำลังเดินสำรวจป่า "
                    f"**{mob_name}** (`Lv.{mob_lvl}`) พุ่งเข้าลอบโจมตีจากเงามืด!\n"
                    f"แต่ด้วยความไวตอบสนอง (`REF {p_ref}`) คุณพลิกตัวหลบได้อย่างฉิวเฉียดและตั้งท่าพร้อมสู้!"
                ),
                footer=f"โอกาสหลบ REF: {dodge_chance}% • เริ่มการต่อสู้แล้ว",
                color=discord.Color.teal(),
                image_url=mob_img,
            )
            await message.reply(embed=embed, mention_author=False)
            await self._start_ambush_battle(message, target_uid, mob)
            return

        raw_dmg = max(1, mob_atk - int(total_def * 0.5))
        ambush_dmg = int(round(raw_dmg * 1.25))
        p["hp"] = max(1, int(p.get("hp", p["max_hp"])) - ambush_dmg)

        save_players(players)

        desc = (
            f"ขณะที่ **{actor_name}** กำลังเดินอยู่ในป่า "
            f"**{mob_name}** (`Lv.{mob_lvl}`) กระโจนเข้าลอบโจมตี!\n\n"
            f"• 🗡️ **โดนลอบโจมตี:** เสียพลังชีวิต `-{ambush_dmg}` HP *(HP คงเหลือ `{p['hp']:,}/{p['max_hp']:,}`)*"
            f"\nการต่อสู้เริ่มขึ้นแล้ว เตรียมรับมือ!"
        )

        embed = make_frame(
            title="⚠️ ระวัง! มอนสเตอร์ลอบโจมตี!",
            description=desc,
            footer=f"โอกาสหลบ REF: {dodge_chance}% • คริ LUK: {crit_chance}% (+ดรอป {drop_bonus}%)",
            color=discord.Color.red(),
            image_url=mob_img,
        )
        await message.reply(embed=embed, mention_author=False)
        await self._start_ambush_battle(message, target_uid, mob)


async def setup(bot: commands.Bot):
    if not bot.intents.message_content:
        log.error(
            "Ambush needs message_content intent. Enable intents.message_content in the bot and Message Content Intent in the Discord Developer Portal."
        )
    await bot.add_cog(AmbushCog(bot))
