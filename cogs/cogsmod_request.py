from datetime import datetime, timezone
import discord
from discord import app_commands
from discord.ext import commands
from data import (
    ITEMS,
    MOD_REQUEST_CHANNEL_ID,
    get_all_admins,
    add_admin,
    remove_admin,
    load_mod_requests,
    save_mod_requests,
    load_players,
    save_players,
)


class ModRequestCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _is_admin(self, member: discord.abc.User) -> bool:
        if member.id in get_all_admins():
            return True
        if isinstance(member, discord.Member) and member.guild_permissions.administrator:
            return True
        return False

    @commands.hybrid_command(name="request_mod", description="ส่งคำขอเป็นผู้ดูแล")
    @app_commands.describe(reason="เหตุผลหรือประสบการณ์ที่ต้องการเป็นผู้ดูแล")
    async def request_mod(self, ctx: commands.Context, *, reason: str):
        requests_data = load_mod_requests()
        uid = str(ctx.author.id)

        existing = requests_data.get(uid)
        if existing and existing.get("status") == "pending":
            return await ctx.send("คุณมีคำขอเป็นผู้ดูแลที่กำลังรอตรวจสอบอยู่แล้วครับ")

        req_id = f"REQ-{ctx.author.id}"
        created_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        requests_data[uid] = {
            "req_id": req_id,
            "user_id": ctx.author.id,
            "username": str(ctx.author),
            "display_name": ctx.author.display_name,
            "reason": reason,
            "status": "pending",
            "created_at": created_at,
        }
        save_mod_requests(requests_data)

        embed = discord.Embed(
            title="📩 คำขอเป็นผู้ดูแลใหม่",
            description=reason,
            color=discord.Color.orange(),
        )
        embed.add_field(name="ผู้ส่งคำขอ", value=f"{ctx.author.mention} (`{ctx.author.id}`)", inline=False)
        embed.add_field(name="รหัสคำขอ", value=req_id, inline=True)
        embed.add_field(name="สถานะ", value="รออนุมัติ (`pending`)", inline=True)

        sent_noti = False
        if MOD_REQUEST_CHANNEL_ID:
            channel = self.bot.get_channel(MOD_REQUEST_CHANNEL_ID)
            if channel:
                await channel.send(embed=embed)
                sent_noti = True

        admins = get_all_admins()
        if not sent_noti and admins:
            for admin_id in admins:
                try:
                    admin_user = await self.bot.fetch_user(admin_id)
                    await admin_user.send(embed=embed)
                    sent_noti = True
                except discord.Forbidden:
                    continue

        extra = "และส่งแจ้งเตือนไปยังผู้ดูแลเรียบร้อยแล้วครับ" if sent_noti else ""
        await ctx.send(f"✅ บันทึกคำขอเป็นผู้ดูแล (`{req_id}`) เรียบร้อยแล้ว {extra}")

    @commands.hybrid_command(name="mod_status", description="ตรวจสอบสถานะคำขอเป็นผู้ดูแลของคุณ")
    async def mod_status(self, ctx: commands.Context):
        requests_data = load_mod_requests()
        req = requests_data.get(str(ctx.author.id))
        if not req:
            return await ctx.send("คุณยังไม่เคยส่งคำขอเป็นผู้ดูแลครับ ใช้ `/request_mod <เหตุผล>` เพื่อส่งคำขอได้")

        await ctx.send(f"📋 คำขอ `{req['req_id']}` | สถานะ: **{req['status']}** | เหตุผล: {req['reason']}")

    @commands.hybrid_command(name="mod_list", description="ดูรายการคำขอเป็นผู้ดูแลที่รอตรวจสอบ (เฉพาะแอดมิน)")
    async def mod_list(self, ctx: commands.Context):
        if not self._is_admin(ctx.author):
            return await ctx.send("คำสั่งนี้สำหรับผู้ดูแลเท่านั้นครับ")

        requests_data = load_mod_requests()
        pending = [r for r in requests_data.values() if r.get("status") == "pending"]
        if not pending:
            return await ctx.send("ไม่มีคำขอเป็นผู้ดูแลที่ค้างตรวจสอบครับ")

        lines = [
            f"• **{r['display_name']}** (`{r['user_id']}`) — {r['reason']}"
            for r in pending[:15]
        ]
        embed = discord.Embed(title="📋 รายการคำขอเป็นผู้ดูแล (Pending)", description="\n".join(lines), color=discord.Color.gold())
        await ctx.send(embed=embed)

    @commands.hybrid_command(name="mod_review", description="อนุมัติหรือปฏิเสธคำขอเป็นผู้ดูแล (เฉพาะแอดมิน)")
    @app_commands.describe(member="ผู้ที่ส่งคำขอ", decision="เลือก approve หรือ reject")
    async def mod_review(self, ctx: commands.Context, member: discord.Member, decision: str):
        if not self._is_admin(ctx.author):
            return await ctx.send("คำสั่งนี้สำหรับผู้ดูแลเท่านั้นครับ")

        action = decision.lower()
        if action not in ("approve", "reject"):
            return await ctx.send("เลือกได้เฉพาะ `approve` หรือ `reject` ครับ")

        requests_data = load_mod_requests()
        uid = str(member.id)
        if uid not in requests_data:
            return await ctx.send("ไม่พบคำขอของผู้เล่นคนนี้ครับ")

        new_status = "approved" if action == "approve" else "rejected"
        requests_data[uid]["status"] = new_status
        requests_data[uid]["reviewed_by"] = ctx.author.id

        if new_status == "approved":
            add_admin(member.id)
        else:
            remove_admin(member.id)

        save_mod_requests(requests_data)
        await ctx.send(f"✅ อัปเดตคำขอของ **{member.display_name}** เป็น **{new_status}** เรียบร้อยแล้วครับ")

    @commands.hybrid_command(name="admin_give_gold", description="เสกทองให้ผู้เล่น (เฉพาะแอดมิน)")
    @app_commands.describe(member="ผู้เล่นเป้าหมาย", amount="จำนวนทอง")
    async def admin_give_gold(self, ctx: commands.Context, member: discord.Member, amount: int):
        if not self._is_admin(ctx.author):
            return await ctx.send("คำสั่งนี้สำหรับผู้ดูแลเท่านั้นครับ")

        players = load_players()
        uid = str(member.id)
        if uid not in players:
            return await ctx.send("ผู้เล่นคนนี้ยังไม่ได้สร้างตัวละครครับ")

        players[uid]["gold"] += amount
        save_players(players)
        await ctx.send(f"👑 มอบทอง `{amount:,}` ทองให้ **{member.display_name}** เรียบร้อยแล้ว!")

    @commands.hybrid_command(name="admin_give_item", description="เสกไอเทมให้ผู้เล่น (เฉพาะแอดมิน)")
    @app_commands.describe(member="ผู้เล่นเป้าหมาย", item_name="ชื่อไอเทม", amount="จำนวน")
    async def admin_give_item(self, ctx: commands.Context, member: discord.Member, item_name: str, amount: int = 1):
        if not self._is_admin(ctx.author):
            return await ctx.send("คำสั่งนี้สำหรับผู้ดูแลเท่านั้นครับ")

        matched = next((k for k in ITEMS if k.lower() == item_name.lower()), None)
        if not matched or amount <= 0:
            return await ctx.send("ไม่พบชื่อไอเทมนี้ในระบบ หรือจำนวนไม่ถูกต้องครับ")

        players = load_players()
        uid = str(member.id)
        if uid not in players:
            return await ctx.send("ผู้เล่นคนนี้ยังไม่ได้สร้างตัวละครครับ")

        players[uid]["inventory"][matched] = players[uid]["inventory"].get(matched, 0) + amount
        save_players(players)
        await ctx.send(f"👑 มอบ **{matched}** x{amount} ให้ **{member.display_name}** เรียบร้อยแล้ว!")


async def setup(bot: commands.Bot):
    await bot.add_cog(ModRequestCog(bot))