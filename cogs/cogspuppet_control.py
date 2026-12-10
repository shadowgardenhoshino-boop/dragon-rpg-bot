import logging
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

import data
from cogs.cogscombat import (
    ACTIVE_BATTLES,
    _calc_damage,
    _check_dodge_success,
    _consume_battle_action_cooldown,
    _persist_battle_players,
    _roll_dodge_score,
    apply_monster_buff,
    build_battle_embed,
    build_battle_event_embed,
    start_battle,
)

log = logging.getLogger(__name__)


def _is_admin(user_id: int) -> bool:
    try:
        return int(user_id) in {int(value) for value in data.get_all_admins()}
    except (TypeError, ValueError):
        log.exception("Could not read admin IDs")
        return False


def _find_battle_by_target(target_id: int, channel_id: Optional[int] = None) -> Optional[dict]:
    return next(
        (
            battle for battle in ACTIVE_BATTLES.values()
            if int(battle.get("player_id", 0)) == int(target_id)
            and battle.get("source") == "puppet"
            and (channel_id is None or int(battle.get("channel_id", 0)) == int(channel_id))
        ),
        None,
    )


def _active_puppet_battles(channel_id: int):
    return [
        battle for battle in ACTIVE_BATTLES.values()
        if battle.get("source") == "puppet"
        and not battle.get("finished")
        and int(battle.get("channel_id", 0)) == int(channel_id)
    ][:25]


async def _refresh_battle_message(interaction: discord.Interaction, battle: dict) -> bool:
    channel = interaction.channel
    message_id = battle.get("message_id")
    if channel is None or not message_id:
        log.warning("Battle %s has no stored public message", battle.get("id"))
        return False
    try:
        message = await channel.fetch_message(int(message_id))
        if battle.get("finished"):
            await message.edit(embed=build_battle_embed(battle), view=None)
        else:
            await message.edit(embed=build_battle_embed(battle))
        for line in str(battle.get("last_log") or "").splitlines():
            line = line.strip()
            if line:
                try:
                    await channel.send(embed=build_battle_event_embed(battle, line))
                except discord.HTTPException:
                    log.exception("Could not send puppet battle event for battle %s", battle.get("id"))
        return True
    except (discord.NotFound, discord.Forbidden, discord.HTTPException, TypeError, ValueError):
        log.exception("Could not update battle message %s", message_id)
        return False


def _panel_embed(channel_id: int, selected: Optional[dict] = None):
    embed = discord.Embed(
        title="🎭 แผงควบคุมฉากมอนสเตอร์",
        description=(
            "เลือกผู้เล่นและมอนสเตอร์เพื่อเริ่มฉากใหม่ หรือเลือกฉากที่กำลังเล่นเพื่อสั่งการมอนสเตอร์\n"
            "แผงนี้เห็นเฉพาะผู้ดูแลที่เปิดใช้งาน"
        ),
        color=discord.Color.dark_teal(),
    )
    active = _active_puppet_battles(channel_id)
    embed.add_field(name="ฉากที่กำลังเล่นในห้องนี้", value=f"{len(active)} ฉาก", inline=True)
    if selected:
        player = selected.get("player", {})
        mob = selected.get("mob", {})
        mode = "ควบคุมเอง" if selected.get("controlled_by_admin") else "อัตโนมัติ"
        embed.add_field(
            name="ฉากที่เลือก",
            value=f"{discord.utils.escape_markdown(str(player.get('name', 'ผู้เล่น')))} vs "
                  f"{discord.utils.escape_markdown(str(mob.get('name', 'มอนสเตอร์')))} · {mode}",
            inline=False,
        )
    else:
        embed.add_field(name="ฉากที่เลือก", value="ยังไม่ได้เลือก", inline=False)
    embed.set_footer(text="คำสั่งจากแผงนี้จะอัปเดตข้อความต่อสู้เดิม")
    return embed


class PuppetControlPanel(discord.ui.View):
    def __init__(self, cog: "PuppetControlCog", owner_id: int, channel_id: int):
        super().__init__(timeout=240)
        self.cog = cog
        self.owner_id = owner_id
        self.channel_id = channel_id
        self.target_id: Optional[int] = None
        self.monster_key: Optional[str] = None
        self.selected_battle_id: Optional[str] = None
        self._build_controls()

    def _build_controls(self):
        self.clear_items()
        self.add_item(PanelTargetSelect(self))
        self.add_item(PanelMonsterSelect(self))
        self.add_item(PanelStartButton(self))
        battles = _active_puppet_battles(self.channel_id)
        if battles:
            self.add_item(PanelBattleSelect(self, battles))
        battle = ACTIVE_BATTLES.get(self.selected_battle_id) if self.selected_battle_id else None
        if battle and battle.get("source") == "puppet":
            self.add_item(PanelActionSelect(self, battle))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("แผงนี้เป็นของผู้ดูแลที่เปิดใช้งานครับ", ephemeral=True)
            return False
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return False
        return True

    async def refresh(self, interaction: discord.Interaction, notice: Optional[str] = None):
        self._build_controls()
        await interaction.response.edit_message(
            content=notice,
            embed=_panel_embed(self.channel_id, ACTIVE_BATTLES.get(self.selected_battle_id)),
            view=self,
        )


class PanelTargetSelect(discord.ui.UserSelect):
    def __init__(self, panel: PuppetControlPanel):
        super().__init__(placeholder="① เลือกผู้เล่นเป้าหมาย", min_values=1, max_values=1, row=0)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction):
        self.panel.target_id = self.values[0].id
        await self.panel.refresh(interaction, "เลือกผู้เล่นแล้ว เลือกมอนสเตอร์เพื่อเริ่มฉาก")


class PanelMonsterSelect(discord.ui.Select):
    def __init__(self, panel: PuppetControlPanel):
        self.panel = panel
        try:
            monsters = data._load_json("monsters", {})
        except Exception:
            log.exception("Could not load monsters for control panel")
            monsters = {}
        options = [
            discord.SelectOption(label=str(key)[:100], value=str(key)[:100])
            for key, mob in list(monsters.items())[:25]
            if isinstance(mob, dict) and str(key).strip()
        ] if isinstance(monsters, dict) else []
        super().__init__(placeholder="② เลือกมอนสเตอร์", min_values=1, max_values=1, options=options or [discord.SelectOption(label="ยังไม่มีมอนสเตอร์", value="__none__")], row=1)

    async def callback(self, interaction: discord.Interaction):
        self.panel.monster_key = self.values[0]
        await self.panel.refresh(interaction, "เลือกมอนสเตอร์แล้ว กดปุ่มเริ่มฉากได้เลย")


class PanelStartButton(discord.ui.Button):
    def __init__(self, panel: PuppetControlPanel):
        super().__init__(label="เริ่มฉากต่อสู้", emoji="⚔️", style=discord.ButtonStyle.success, row=2)
        self.panel = panel

    async def callback(self, interaction: discord.Interaction):
        panel = self.panel
        if not panel.target_id or not panel.monster_key or panel.monster_key == "__none__":
            await interaction.response.send_message("เลือกผู้เล่นและมอนสเตอร์ก่อนครับ", ephemeral=True)
            return
        if interaction.channel is None:
            await interaction.response.send_message("ใช้แผงนี้ในห้องเซิร์ฟเวอร์ครับ", ephemeral=True)
            return
        target = interaction.guild.get_member(panel.target_id) if interaction.guild else None
        if target is None:
            try:
                target = await interaction.guild.fetch_member(panel.target_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException, AttributeError):
                target = None
        if target is None or not data.load_players().get(str(panel.target_id)):
            await interaction.response.send_message("ไม่พบผู้เล่นนี้หรือยังไม่มีตัวละครครับ", ephemeral=True)
            return
        if _find_battle_by_target(target.id, interaction.channel_id):
            await interaction.response.send_message("ผู้เล่นนี้มีฉากต่อสู้อยู่ในห้องนี้แล้วครับ", ephemeral=True)
            return
        try:
            monsters = data._load_json("monsters", {})
            mob = monsters.get(panel.monster_key) if isinstance(monsters, dict) else None
            if not isinstance(mob, dict):
                await interaction.response.send_message("ไม่พบข้อมูลมอนสเตอร์แล้ว ลองเปิดแผงใหม่ครับ", ephemeral=True)
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            battle = await start_battle(
                channel=interaction.channel,
                user=target,
                mob_template=mob,
                source="puppet",
                controlled_by_admin=True,
                admin_id=interaction.user.id,
            )
            panel.selected_battle_id = str(battle.get("id"))
            panel._build_controls()
            await interaction.edit_original_response(
                content="ฉากเริ่มแล้ว เลือกฉากด้านล่างเพื่อควบคุมเทิร์นมอนสเตอร์",
                embed=_panel_embed(panel.channel_id, battle),
                view=panel,
            )
        except Exception:
            log.exception("Error starting controlled battle from panel")
            if interaction.response.is_done():
                await interaction.followup.send("เริ่มฉากไม่สำเร็จ ตรวจสอบข้อมูลมอนสเตอร์แล้วลองอีกครั้งครับ", ephemeral=True)
            else:
                await interaction.response.send_message("เริ่มฉากไม่สำเร็จ ตรวจสอบข้อมูลมอนสเตอร์แล้วลองอีกครั้งครับ", ephemeral=True)


class PanelBattleSelect(discord.ui.Select):
    def __init__(self, panel: PuppetControlPanel, battles):
        self.panel = panel
        options = []
        for battle in battles:
            player = battle.get("player", {})
            mob = battle.get("mob", {})
            label = f"{player.get('name', 'ผู้เล่น')} vs {mob.get('name', 'มอนสเตอร์')}"
            options.append(discord.SelectOption(label=label[:100], value=str(battle.get("id"))))
        super().__init__(placeholder="③ เลือกฉากที่ต้องการควบคุม", min_values=1, max_values=1, options=options, row=3)

    async def callback(self, interaction: discord.Interaction):
        self.panel.selected_battle_id = self.values[0]
        await self.panel.refresh(interaction, "เลือกฉากแล้ว ใช้เมนูการกระทำด้านล่าง")


class PanelActionSelect(discord.ui.Select):
    def __init__(self, panel: PuppetControlPanel, battle: dict):
        self.panel = panel
        self.battle_id = str(battle.get("id"))
        options = [
            discord.SelectOption(label="โจมตีปกติ", value="attack", emoji="🗡️"),
            discord.SelectOption(label="จบเทิร์น", value="end", emoji="🌫️"),
            discord.SelectOption(label="ปล่อยให้ระบบเล่นอัตโนมัติ", value="release", emoji="🤖"),
        ]
        skills = battle.get("mob", {}).get("skills", [])
        if isinstance(skills, list):
            # Leave room for the three fixed actions and the optional pending-skill hint.
            for index, skill in enumerate(skills[:21]):
                if isinstance(skill, dict):
                    options.append(discord.SelectOption(
                        label=f"ใช้สกิล: {skill.get('name', f'สกิล {index + 1}')}",
                        value=f"skill:{index}", emoji="✨",
                    ))
        if battle.get("pending_skill"):
            options.insert(0, discord.SelectOption(label="รอให้ผู้เล่นหลบสกิลก่อน", value="wait", emoji="⏳"))
        super().__init__(placeholder="④ เลือกการกระทำของมอนสเตอร์", min_values=1, max_values=1, options=options, row=4)

    async def callback(self, interaction: discord.Interaction):
        battle = ACTIVE_BATTLES.get(self.battle_id)
        if not battle or battle.get("source") != "puppet":
            await interaction.response.send_message("ฉากนี้จบไปแล้ว เปิดแผงใหม่เพื่อดูฉากที่เหลือครับ", ephemeral=True)
            return
        if battle.get("admin_id") and int(battle["admin_id"]) != interaction.user.id:
            await interaction.response.send_message("ฉากนี้เริ่มโดยผู้ดูแลคนอื่นครับ", ephemeral=True)
            return
        action = self.values[0]
        if action == "wait":
            await interaction.response.send_message("รอให้ผู้เล่นกดหลบสกิลในข้อความต่อสู้ก่อนครับ", ephemeral=True)
            return
        remaining = _consume_battle_action_cooldown(battle, interaction.user.id)
        if remaining > 0:
            await interaction.response.send_message(
                f"⏱️ รออีก **{remaining:.1f} วินาที** แล้วค่อยสั่งการอีกครั้งครับ",
                ephemeral=True,
            )
            return
        if action == "attack":
            await self.panel.cog._move(interaction, battle, None)
        elif action.startswith("skill:"):
            try:
                idx = int(action.partition(":")[2])
                skill = battle.get("mob", {}).get("skills", [])[idx]
            except (IndexError, TypeError, ValueError):
                skill = None
            if not isinstance(skill, dict):
                await interaction.response.send_message("ไม่พบสกิลนี้แล้ว เปิดแผงใหม่ครับ", ephemeral=True)
                return
            await self.panel.cog._move(interaction, battle, skill)
        elif action == "end":
            if not await self.panel.cog._can_control(interaction, battle):
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            battle["last_log"] = f"🌫️ **{battle['mob']['name']}** ถอยกลับไปตั้งหลัก แล้วการต่อสู้ดำเนินต่อ..."
            ok = await _refresh_battle_message(interaction, battle)
            await interaction.followup.send("จบเทิร์นแล้ว" if ok else "อัปเดตข้อความต่อสู้ไม่สำเร็จครับ", ephemeral=True)
        elif action == "release":
            if not await self.panel.cog._can_control(interaction, battle, require_manual=False):
                return
            await interaction.response.defer(ephemeral=True, thinking=True)
            battle["controlled_by_admin"] = False
            battle["pending_skill"] = None
            battle["last_log"] = f"👾 **{battle['mob']['name']}** ตั้งท่าพร้อมโจมตีอีกครั้ง!"
            ok = await _refresh_battle_message(interaction, battle)
            await interaction.followup.send("มอนสเตอร์กลับไปทำงานอัตโนมัติแล้ว" if ok else "อัปเดตข้อความต่อสู้ไม่สำเร็จครับ", ephemeral=True)
        self.panel.selected_battle_id = self.battle_id


class PuppetControlCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _can_control(self, interaction: discord.Interaction, battle: dict, require_manual: bool = True) -> bool:
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return False
        if int(battle.get("channel_id", 0)) != int(interaction.channel_id or 0):
            await interaction.response.send_message("ควบคุมฉากนี้ได้จากห้องที่เริ่มการต่อสู้เท่านั้นครับ", ephemeral=True)
            return False
        if battle.get("admin_id") and int(battle["admin_id"]) != interaction.user.id:
            await interaction.response.send_message("ฉากนี้เริ่มโดยผู้ดูแลคนอื่นครับ", ephemeral=True)
            return False
        if require_manual and not battle.get("controlled_by_admin"):
            await interaction.response.send_message("มอนสเตอร์ฉากนี้กำลังตอบโต้โดยระบบอัตโนมัติครับ", ephemeral=True)
            return False
        return True

    async def _move(self, interaction: discord.Interaction, battle: dict, skill: Optional[dict]):
        if not await self._can_control(interaction, battle):
            return
        if battle.get("pending_skill"):
            await interaction.response.send_message("มอนสเตอร์กำลังร่ายสกิลอยู่ ให้ผู้เล่นหลบก่อนครับ", ephemeral=True)
            return
        mob = battle.get("mob", {})
        player = battle.get("player", {})
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            if skill is not None and skill.get("type") == "buff":
                effect = apply_monster_buff(mob, skill)
                battle["dodging_next"] = False
                flavor = str(skill.get("description") or "").strip()
                action = flavor or f"ใช้สกิล **{skill.get('name', 'เสริมพลัง')}**"
                battle["last_log"] = f"✨ **{mob.get('name', 'มอนสเตอร์')}** {action}: {effect}!"
            elif skill is not None:
                battle["pending_skill"] = skill
                battle["dodging_next"] = False
                radius = float(skill.get("radius_m", 2.0))
                dodge_req = float(skill.get("dodge_req", radius))
                flavor = str(skill.get("description") or "").strip()
                action = flavor or f"กำลังใช้สกิล **{skill.get('name', 'สกิล')}** ใส่คุณ"
                battle["last_log"] = (
                    f"⚠️ **{mob.get('name', 'มอนสเตอร์')}** {action}! "
                    f"เตรียมหลบ (รัศมี `{radius:g}m`, ต้องได้มากกว่า `{dodge_req:g}` แต้ม)"
                )
            else:
                damage = _calc_damage(mob["atk"], player["def"], 1.0)
                attack_text = str(mob.get("attack_text") or "พุ่งเข้าโจมตี").strip()
                if battle.get("dodging_next"):
                    battle["dodging_next"] = False
                    score = _roll_dodge_score(player["ref"], player["spd"])
                    if _check_dodge_success(score, 1.5):
                        battle["last_log"] = f"💨 **{mob['name']}** {attack_text} แต่คุณหลบได้ `{score}` แต้ม (`> 1.5`) และหลบพ้น!"
                    else:
                        damage = max(1, damage // 2)
                        player["hp"] = max(0, int(player["hp"]) - damage)
                        battle["last_log"] = f"🛡️ **{mob['name']}** {attack_text} คุณหลบได้ `{score}` แต้ม (`≤ 1.5`) จึงโดน **{damage}** ดาเมจ"
                else:
                    player["hp"] = max(0, int(player["hp"]) - damage)
                    battle["last_log"] = f"👾 **{mob['name']}** {attack_text} ทำดาเมจ **{damage}**!"
            _persist_battle_players(battle)
            if int(player.get("hp", 0)) <= 0:
                battle["last_log"] += f"\n💀 **{player.get('name', 'ผู้เล่น')}** พ่ายแพ้แล้ว!"
                battle["finished"] = True
                ACTIVE_BATTLES.pop(battle["id"], None)
            refreshed = await _refresh_battle_message(interaction, battle)
            await interaction.followup.send("ดำเนินเทิร์นมอนสเตอร์แล้ว" if refreshed else "อัปเดตข้อความต่อสู้ไม่สำเร็จครับ", ephemeral=True)
        except Exception:
            log.exception("Error performing monster move from control panel")
            await interaction.followup.send("ดำเนินการไม่สำเร็จ ระบบบันทึกข้อผิดพลาดไว้แล้วครับ", ephemeral=True)

    @app_commands.command(name="puppet_panel", description="เปิดแผงเริ่มและควบคุมฉากต่อสู้มอนสเตอร์ (ผู้ดูแล)")
    async def puppet_panel(self, interaction: discord.Interaction):
        if not _is_admin(interaction.user.id):
            await interaction.response.send_message("คำสั่งนี้ใช้ได้เฉพาะผู้ดูแลครับ", ephemeral=True)
            return
        if interaction.guild is None or interaction.channel_id is None:
            await interaction.response.send_message("เปิดแผงนี้ในห้องของเซิร์ฟเวอร์ครับ", ephemeral=True)
            return
        view = PuppetControlPanel(self, interaction.user.id, interaction.channel_id)
        await interaction.response.send_message(embed=_panel_embed(interaction.channel_id), view=view, ephemeral=True)


async def setup(bot: commands.Bot):
    # Avoid duplicate registration if the loader attempts to load this extension twice.
    if bot.get_cog("PuppetControlCog") is None:
        await bot.add_cog(PuppetControlCog(bot))

    # Register the newly added app command with Discord. Without a tree sync,
    # the Cog can load successfully while /puppet_panel remains absent in the UI.
    try:
        synced = await bot.tree.sync()
        log.info("Synced %s global application commands (includes /puppet_panel)", len(synced))
    except discord.HTTPException:
        log.exception("Could not sync application commands after loading puppet_control")
