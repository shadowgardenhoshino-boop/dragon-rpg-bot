from datetime import datetime, timezone
from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data


VALID_STATUSES = {"pending", "approved", "rejected"}


class ModRequestCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def _is_admin(self, user_id: int) -> bool:
        try:
            return int(user_id) in data.get_all_admins()
        except Exception:
            return False

    def _get_requests(self) -> list[dict]:
        try:
            reqs = data.load_mod_requests()
            return reqs if isinstance(reqs, list) else []
        except Exception:
            return []

    def _save_requests(self, reqs: list[dict]) -> None:
        data.save_mod_requests(reqs)

    async def _notify_mod_channel(self, embed: discord.Embed) -> None:
        ch_id = getattr(data, "MOD_REQUEST_CHANNEL_ID", 0)
        if not ch_id:
            return
        channel = self.bot.get_channel(int(ch_id))
        if channel is None:
            try:
                channel = await self.bot.fetch_channel(int(ch_id))
            except Exception:
                return
        if isinstance(channel, (discord.TextChannel, discord.Thread)):
            try:
                await channel.send(embed=embed)
            except Exception:
                pass

    @app_commands.command(
        name="mod_request",
        description="ส่งคำขอสมัครเป็นผู้ดูแล (Mod / Staff)",
    )
    @app_commands.describe(reason="เหตุผลและประสบการณ์ที่อยากสมัครเป็นผู้ดูแล")
    async def mod_request(self, interaction: discord.Interaction, reason: str):
        clean_reason = reason.strip()
        if not clean_reason:
            await interaction.response.send_message(
                "กรุณาระบุเหตุผลในการสมัครด้วยครับ",
                ephemeral=True,
            )
            return

        reqs = self._get_requests()
        uid = int(interaction.user.id)

        for r in reqs:
            if int(r.get("user_id", 0)) == uid and str(r.get("status", "pending")) == "pending":
                await interaction.response.send_message(
                    f"คุณมีคำขอที่รอดำเนินการอยู่แล้วครับ (รหัสคำขอ: `#{r.get('id')}`)",
                    ephemeral=True,
                )
                return

        next_id = max([int(r.get("id", 0)) for r in reqs], default=0) + 1
        now_iso = datetime.now(timezone.utc).isoformat()
        new_entry = {
            "id": next_id,
            "user_id": uid,
            "user_name": interaction.user.display_name,
            "reason": clean_reason,
            "status": "pending",
            "created_at": now_iso,
            "reviewed_by": None,
            "review_note": "",
        }
        reqs.append(new_entry)
        self._save_requests(reqs)

        embed = discord.Embed(
            title="ส่งคำขอเป็นผู้ดูแลสำเร็จ",
            description=f"รหัสคำขอ: **`#{next_id}`**\nสถานะ: **รอดำเนินการ (Pending)**",
            color=discord.Color.blurple(),
        )
        embed.add_field(name="เหตุผลที่สมัคร", value=clean_reason, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

        alert_embed = discord.Embed(
            title=f"คำขอเป็นผู้ดูแลใหม่ #{next_id}",
            description=f"ผู้สมัคร: {interaction.user.mention} (`{uid}`)\nเหตุผล: {clean_reason}",
            color=discord.Color.gold(),
        )
        await self._notify_mod_channel(alert_embed)

    @app_commands.command(
        name="mod_list",
        description="ดูรายการคำขอเป็นผู้ดูแลที่รอตรวจสอบ (เฉพาะแอดมิน)",
    )
    @app_commands.describe(status_filter="กรองสถานะ: pending / approved / rejected / all")
    async def mod_list(
        self,
        interaction: discord.Interaction,
        status_filter: Optional[str] = "pending",
    ):
        if not self._is_admin(interaction.user.id):
            await interaction.response.send_message(
                "คำสั่งนี้สำหรับแอดมินเท่านั้นครับ",
                ephemeral=True,
            )
            return

        reqs = self._get_requests()
        flt = (status_filter or "pending").strip().lower()
        if flt != "all":
            filtered = [r for r in reqs if str(r.get("status", "pending")).lower() == flt]
        else:
            filtered = list(reqs)

        if not filtered:
            await interaction.response.send_message(
                f"ไม่มีรายการคำขอในสถานะ `{flt}` ครับ",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title=f"รายการคำขอเป็นผู้ดูแล ({flt})",
            description=f"พบทั้งหมด {len(filtered)} รายการ (แสดงสูงสุด 10 รายการล่าสุด)",
            color=discord.Color.from_rgb(138, 43, 226),
        )

        for r in filtered[-10:]:
            req_id = r.get("id", "?")
            uname = r.get("user_name") or f"User {r.get('user_id', '?')}"
            uid = r.get("user_id", "?")
            st = str(r.get("status", "pending")).upper()
            reason = str(r.get("reason", "-"))
            if len(reason) > 150:
                reason = reason[:147] + "..."
            embed.add_field(
                name=f"#{req_id} | {uname} (`{uid}`) — [{st}]",
                value=reason,
                inline=False,
            )

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="mod_review",
        description="อนุมัติหรือปฏิเสธคำขอเป็นผู้ดูแล (เฉพาะแอดมิน)",
    )
    @app_commands.describe(
        request_id="หมายเลขคำขอ เช่น 1",
        decision="เลือกอนุมัติหรือปฏิเสธ",
        note="หมายเหตุเพิ่มเติม (ถ้ามี)",
    )
    @app_commands.choices(
        decision=[
            app_commands.Choice(name="อนุมัติ (Approve)", value="approved"),
            app_commands.Choice(name="ปฏิเสธ (Reject)", value="rejected"),
        ]
    )
    async def mod_review(
        self,
        interaction: discord.Interaction,
        request_id: int,
        decision: str,
        note: Optional[str] = None,
    ):
        if not self._is_admin(interaction.user.id):
            await interaction.response.send_message(
                "คำสั่งนี้สำหรับแอดมินเท่านั้นครับ",
                ephemeral=True,
            )
            return

        dec = decision.strip().lower()
        if dec not in ("approved", "rejected"):
            await interaction.response.send_message(
                "ตัวเลือกการพิจารณาไม่ถูกต้องครับ",
                ephemeral=True,
            )
            return

        reqs = self._get_requests()
        target = next((r for r in reqs if int(r.get("id", -1)) == int(request_id)), None)
        if not target:
            await interaction.response.send_message(
                f"ไม่พบคำขอหมายเลข `#{request_id}` ครับ",
                ephemeral=True,
            )
            return

        target["status"] = dec
        target["reviewed_by"] = int(interaction.user.id)
        target["review_note"] = (note or "").strip()
        self._save_requests(reqs)

        status_th = "อนุมัติแล้ว" if dec == "approved" else "ปฏิเสธแล้ว"
        embed = discord.Embed(
            title=f"อัปเดตคำขอ #{request_id} — {status_th}",
            description=(
                f"ผู้สมัคร: <@{target.get('user_id')}>\n"
                f"ผู้ตรวจสอบ: {interaction.user.mention}\n"
                f"หมายเหตุ: {target['review_note'] or '-'}"
            ),
            color=discord.Color.green() if dec == "approved" else discord.Color.red(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(
        name="mod_status",
        description="ตรวจสอบสถานะคำขอเป็นผู้ดูแลของคุณ",
    )
    async def mod_status(self, interaction: discord.Interaction):
        reqs = self._get_requests()
        uid = int(interaction.user.id)
        user_reqs = [r for r in reqs if int(r.get("user_id", 0)) == uid]

        if not user_reqs:
            await interaction.response.send_message(
                "คุณยังไม่เคยส่งคำขอเป็นผู้ดูแลครับ (ใช้ `/mod_request` เพื่อสมัคร)",
                ephemeral=True,
            )
            return

        latest = user_reqs[-1]
        st = str(latest.get("status", "pending")).lower()
        status_map = {
            "pending": "⏳ รอดำเนินการ (Pending)",
            "approved": "✅ ได้รับการอนุมัติ (Approved)",
            "rejected": "❌ ไม่ได้รับการอนุมัติ (Rejected)",
        }

        embed = discord.Embed(
            title=f"สถานะคำขอเป็นผู้ดูแล #{latest.get('id')}",
            description=f"สถานะปัจจุบัน: **{status_map.get(st, st)}**",
            color=discord.Color.teal(),
        )
        embed.add_field(name="เหตุผลที่ส่ง", value=str(latest.get("reason", "-")), inline=False)
        if latest.get("review_note"):
            embed.add_field(name="หมายเหตุจากแอดมิน", value=str(latest["review_note"]), inline=False)

        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(ModRequestCog(bot))