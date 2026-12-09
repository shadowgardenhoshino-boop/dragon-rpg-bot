"""Party formation and shared monster battles for the RPG bot.

Party data is stored inside the existing players JSON through data.load_players
and data.save_players, so this cog does not need a second database file.
"""
import uuid
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data

MAX_PARTY_SIZE = 4


def _party_for_user(players: dict, user_id: int | str) -> tuple[Optional[dict], Optional[str]]:
    uid = str(user_id)
    player = players.get(uid)
    if not isinstance(player, dict):
        return None, None
    party_id = player.get("party_id")
    if not party_id and isinstance(player.get("party"), dict):
        party_id = player["party"].get("id", uid)
    if not party_id:
        return None, None
    for leader_id, leader in players.items():
        if not isinstance(leader, dict) or not isinstance(leader.get("party"), dict):
            continue
        party = leader["party"]
        if str(party.get("id", leader_id)) == str(party_id):
            members = [str(member_id) for member_id in party.get("members", [])]
            if uid in members:
                party["members"] = members
                party.setdefault("leader_id", str(leader_id))
                return party, str(leader_id)
    return None, None


class PartySystemCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _battle_cog(self):
        return self.bot.get_cog("BattleUICog")

    def _party_is_battling(self, party_id: str) -> bool:
        battle_cog = self._battle_cog()
        return bool(battle_cog and battle_cog.party_is_battling(party_id))

    @app_commands.command(name="party_create", description="สร้างปาร์ตี้ใหม่")
    async def party_create(self, interaction: discord.Interaction):
        if interaction.guild_id is None:
            return await interaction.response.send_message("ระบบปาร์ตี้ใช้ได้ภายในเซิร์ฟเวอร์ครับ", ephemeral=True)
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)
        if not isinstance(player, dict):
            return await interaction.response.send_message("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ", ephemeral=True)
        old_party, _ = _party_for_user(players, uid)
        if old_party:
            return await interaction.response.send_message("คุณอยู่ในปาร์ตี้แล้วครับ", ephemeral=True)
        party = {"id": uuid.uuid4().hex[:10], "leader_id": uid, "guild_id": str(interaction.guild_id), "members": [uid]}
        player["party"] = party
        player["party_id"] = party["id"]
        data.save_players(players)
        await interaction.response.send_message(f"🎉 สร้างปาร์ตี้แล้ว! ชวนเพื่อนได้ด้วย `/party_invite` (สูงสุด {MAX_PARTY_SIZE} คน)")

    @app_commands.command(name="party_invite", description="หัวหน้าปาร์ตี้ชวนผู้เล่นเข้าร่วม")
    @app_commands.describe(member="ผู้เล่นที่ต้องการชวน")
    async def party_invite(self, interaction: discord.Interaction, member: discord.Member):
        players = data.load_players()
        uid, target_id = str(interaction.user.id), str(member.id)
        party, leader_id = _party_for_user(players, uid)
        if not party or leader_id != uid:
            return await interaction.response.send_message("มีเพียงหัวหน้าปาร์ตี้ที่ชวนสมาชิกได้ครับ", ephemeral=True)
        if str(party.get("guild_id")) != str(interaction.guild_id):
            return await interaction.response.send_message("ปาร์ตี้นี้สร้างจากเซิร์ฟเวอร์อื่นครับ", ephemeral=True)
        if target_id == uid or target_id in party["members"]:
            return await interaction.response.send_message("ผู้เล่นนี้อยู่ในปาร์ตี้แล้วครับ", ephemeral=True)
        if len(party["members"]) >= MAX_PARTY_SIZE:
            return await interaction.response.send_message(f"ปาร์ตี้เต็มแล้ว (สูงสุด {MAX_PARTY_SIZE} คน)", ephemeral=True)
        if not isinstance(players.get(target_id), dict):
            return await interaction.response.send_message("ผู้เล่นนี้ยังไม่มีตัวละครครับ", ephemeral=True)
        if _party_for_user(players, target_id)[0]:
            return await interaction.response.send_message("ผู้เล่นนี้อยู่ในปาร์ตี้อื่นแล้วครับ", ephemeral=True)
        invites = players[target_id].setdefault("party_invites", [])
        if party["id"] not in invites:
            invites.append(party["id"])
        data.save_players(players)
        await interaction.response.send_message(f"📨 ส่งคำเชิญให้ **{member.display_name}** แล้ว ให้เขาใช้ `/party_join` โดยระบุหัวหน้าปาร์ตี้")

    @app_commands.command(name="party_join", description="เข้าร่วมปาร์ตี้ที่ได้รับคำเชิญ")
    @app_commands.describe(leader="หัวหน้าปาร์ตี้ที่ส่งคำเชิญ")
    async def party_join(self, interaction: discord.Interaction, leader: discord.Member):
        players = data.load_players()
        uid, leader_id = str(interaction.user.id), str(leader.id)
        if not isinstance(players.get(uid), dict):
            return await interaction.response.send_message("ยังไม่มีตัวละคร ใช้ `/start` ก่อนครับ", ephemeral=True)
        if _party_for_user(players, uid)[0]:
            return await interaction.response.send_message("คุณอยู่ในปาร์ตี้แล้วครับ", ephemeral=True)
        party, actual_leader = _party_for_user(players, leader_id)
        if not party or actual_leader != leader_id or str(party.get("guild_id")) != str(interaction.guild_id):
            return await interaction.response.send_message("ไม่พบปาร์ตี้ของหัวหน้าคนนี้ในเซิร์ฟเวอร์ครับ", ephemeral=True)
        invites = players[uid].setdefault("party_invites", [])
        if party["id"] not in invites:
            return await interaction.response.send_message("คุณยังไม่ได้รับคำเชิญจากปาร์ตี้นี้ครับ", ephemeral=True)
        if len(party["members"]) >= MAX_PARTY_SIZE:
            return await interaction.response.send_message("ปาร์ตี้เต็มแล้วครับ", ephemeral=True)
        party["members"].append(uid)
        players[uid]["party_id"] = party["id"]
        players[uid]["party_invites"] = [p for p in invites if p != party["id"]]
        data.save_players(players)
        await interaction.response.send_message(f"🤝 เข้าร่วมปาร์ตี้ของ **{leader.display_name}** แล้ว!")

    @app_commands.command(name="party_leave", description="ออกจากปาร์ตี้")
    async def party_leave(self, interaction: discord.Interaction):
        players = data.load_players()
        uid = str(interaction.user.id)
        party, leader_id = _party_for_user(players, uid)
        if not party:
            return await interaction.response.send_message("คุณไม่ได้อยู่ในปาร์ตี้ครับ", ephemeral=True)
        if self._party_is_battling(str(party["id"])):
            return await interaction.response.send_message("ออกจากปาร์ตี้ระหว่างต่อสู้อยู่ไม่ได้ครับ", ephemeral=True)
        if leader_id == uid:
            return await interaction.response.send_message("หัวหน้าปาร์ตี้ใช้ `/party_disband` เพื่อยุบปาร์ตี้ครับ", ephemeral=True)
        party["members"] = [m for m in party["members"] if m != uid]
        players[uid].pop("party_id", None)
        data.save_players(players)
        await interaction.response.send_message("คุณออกจากปาร์ตี้แล้วครับ")

    @app_commands.command(name="party_disband", description="หัวหน้าปาร์ตี้ยุบปาร์ตี้")
    async def party_disband(self, interaction: discord.Interaction):
        players = data.load_players()
        uid = str(interaction.user.id)
        party, leader_id = _party_for_user(players, uid)
        if not party or leader_id != uid:
            return await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะหัวหน้าปาร์ตี้ครับ", ephemeral=True)
        if self._party_is_battling(str(party["id"])):
            return await interaction.response.send_message("ยุบปาร์ตี้ระหว่างต่อสู้อยู่ไม่ได้ครับ", ephemeral=True)
        for member_id in party["members"]:
            if member_id in players:
                players[member_id].pop("party_id", None)
                if member_id == uid:
                    players[member_id].pop("party", None)
        data.save_players(players)
        await interaction.response.send_message("ปิดปาร์ตี้แล้วครับ")

    @app_commands.command(name="party_info", description="ดูสมาชิกปาร์ตี้")
    async def party_info(self, interaction: discord.Interaction):
        players = data.load_players()
        party, leader_id = _party_for_user(players, interaction.user.id)
        if not party or str(party.get("guild_id")) != str(interaction.guild_id):
            return await interaction.response.send_message("คุณยังไม่ได้อยู่ในปาร์ตี้ของเซิร์ฟเวอร์นี้ครับ", ephemeral=True)
        names = []
        for member_id in party["members"]:
            record = players.get(member_id, {})
            member = interaction.guild.get_member(int(member_id)) if interaction.guild else None
            label = record.get("rp_name") or record.get("name") or (member.display_name if member else member_id)
            names.append(f"{'👑' if member_id == leader_id else '👤'} **{label}**")
        embed = discord.Embed(title="🧭 ปาร์ตี้ของคุณ", description="\n".join(names), color=discord.Color.blurple())
        embed.set_footer(text=f"สมาชิก {len(names)}/{MAX_PARTY_SIZE} คน")
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="party_hunt", description="เริ่มต่อสู้มอนสเตอร์ร่วมกับสมาชิกปาร์ตี้")
    async def party_hunt(self, interaction: discord.Interaction):
        players = data.load_players()
        uid = str(interaction.user.id)
        party, _ = _party_for_user(players, uid)
        if not party or str(party.get("guild_id")) != str(interaction.guild_id):
            return await interaction.response.send_message("เข้าปาร์ตี้ในเซิร์ฟเวอร์นี้ก่อนครับ", ephemeral=True)
        if self._party_is_battling(str(party["id"])):
            return await interaction.response.send_message("ปาร์ตี้กำลังต่อสู้อยู่ครับ", ephemeral=True)
        members = [m for m in party["members"] if m in players and isinstance(players[m], dict) and int(players[m].get("hp", 0)) > 0]
        if not members:
            return await interaction.response.send_message("ไม่มีสมาชิกที่มี HP พร้อมต่อสู้ครับ", ephemeral=True)
        battle_cog = self._battle_cog()
        if not battle_cog:
            return await interaction.response.send_message(
                "ระบบต่อสู้ยังไม่พร้อมครับ ให้โหลด BattleUICog ก่อน PartySystemCog",
                ephemeral=True,
            )
        await battle_cog.start_party_hunt(interaction, members, str(party["id"]))


async def setup(bot: commands.Bot):
    await bot.add_cog(PartySystemCog(bot))