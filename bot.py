import discord
from discord.ext import commands
import sqlite3
from collections import Counter
import uuid
from datetime import date, timedelta, datetime
import random
import asyncio

# 봇의 접두사 설정
intents = discord.Intents.default()
intents.message_content = True
bot = commands.Bot(command_prefix='!', intents=intents)

# 전역 변수 설정
is_registration_open = False # 참여 신청 가능 여부
current_session_id = None # 현재 진행 중인 거점전 세션 ID
raffle_organizer = None # 추첨 버튼을 누를 수 있는 사용자
date_message_global = "" # 날짜 메시지를 저장할 전역 변수

# 데이터베이스 연결 및 테이블 생성
def connect_db():
    conn = sqlite3.connect('guild_members.db')
    c = conn.cursor()
    # members 테이블 생성
    c.execute('''
        CREATE TABLE IF NOT EXISTS members (
            user_id INTEGER PRIMARY KEY,
            user_name TEXT,
            job TEXT
        )
    ''')
    # nodewars 테이블 생성
    c.execute('''
        CREATE TABLE IF NOT EXISTS nodewars (
            session_id TEXT,
            user_id INTEGER,
            user_name TEXT,
            job TEXT,
            role TEXT,
            raffle_order INTEGER,
            FOREIGN KEY(user_id) REFERENCES members(user_id)
        )
    ''')
    conn.commit()
    return conn

# --- 직업 설정 모달 클래스 ---
class JobSettingModal(discord.ui.Modal, title='직업 설정'):
    job_name = discord.ui.TextInput(
        label='자신의 직업을 입력해주세요.',
        placeholder='예시) 워리어',
        max_length=20,
        required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        conn = connect_db()
        c = conn.cursor()
        user = interaction.user
        job = self.job_name.value
        
        try:
            # 기존 직업 정보 업데이트 또는 새로운 직업 정보 삽입
            c.execute("REPLACE INTO members (user_id, user_name, job) VALUES (?, ?, ?)",
                      (user.id, user.display_name, job))
            conn.commit()
            await interaction.response.send_message(f"✅ {user.mention}님의 직업이 **{job}**으로 저장되었습니다.", ephemeral=True, delete_after=10)
        except Exception as e:
            await interaction.response.send_message(f"오류가 발생했습니다: {e}", ephemeral=True, delete_after=10)
        finally:
            conn.close()

# --- 취소 확인 모달 클래스 ---
class CancellationModal(discord.ui.Modal, title='참여 취소 확인'):
    confirm_text = discord.ui.TextInput(
        label='참여를 취소하려면 "취소"라고 입력해주세요.',
        placeholder='여기에 "취소"라고 입력해주세요',
        required=True
    )
    
    async def on_submit(self, interaction: discord.Interaction):
        global current_session_id
        user = interaction.user
        
        if self.confirm_text.value.strip().lower() == '취소':
            conn = connect_db()
            c = conn.cursor()
            
            c.execute("DELETE FROM nodewars WHERE session_id = ? AND user_id = ?",
                      (current_session_id, user.id))
            conn.commit()
            
            if c.rowcount > 0:
                c.execute("SELECT COUNT(*) FROM nodewars WHERE session_id = ?", (current_session_id,))
                count = c.fetchone()[0]
                await interaction.response.send_message(f"❌ {user.mention}님, 참여 신청이 취소되었습니다. 현재 참여 인원: **{count}명**", ephemeral=True, delete_after=10)
            else:
                await interaction.response.send_message(f"{user.mention}, 참여 신청 내역이 없습니다.", ephemeral=True, delete_after=10)
            conn.close()
        else:
            await interaction.response.send_message("잘못된 입력입니다. 참여 신청이 취소되지 않았습니다.", ephemeral=True, delete_after=10)

# --- 거점전 참여 관련 버튼 클래스 ---
class NodeWarButtons(discord.ui.View):
    def __init__(self, session_id, date_message, organizer_id):
        super().__init__(timeout=None)
        self.session_id = session_id
        self.date_message = date_message
        self.organizer_id = organizer_id
        
    async def _add_participant(self, interaction: discord.Interaction, user_role: str):
        global is_registration_open, current_session_id
        user = interaction.user

        if not is_registration_open or self.session_id != current_session_id:
            await interaction.response.send_message("아직 참여 신청 시간이 아닙니다.", ephemeral=True, delete_after=10)
            return

        conn = connect_db()
        c = conn.cursor()
        
        # 이미 참여 신청이 되어 있는지 확인
        c.execute("SELECT user_id FROM nodewars WHERE session_id = ? AND user_id = ?", (self.session_id, user.id))
        if c.fetchone():
            await interaction.response.send_message("❌ 이미 참여 신청이 되어 있습니다. 상태를 변경하려면 '참여 취소' 후 다시 신청해주세요.", ephemeral=True, delete_after=10)
            conn.close()
            return

        c.execute("SELECT COUNT(*) FROM nodewars WHERE session_id = ? AND role IN ('일반', '오더', '수비조')", (self.session_id,))
        confirmed_count = c.fetchone()[0]
        
        final_role = user_role
        success_message = ""
        
        if user_role == '일반':
            if confirmed_count >= 10:
                final_role = '예비'
                success_message = "현재 확정 인원이 가득 찼습니다. 예비 인원으로 자동 신청되었습니다! ✅"
            else:
                success_message = "참여 신청이 완료되었습니다! ✅"
        elif user_role == '수비조':
            c.execute("SELECT COUNT(*) FROM nodewars WHERE session_id = ? AND role = '수비조'", (self.session_id,))
            defense_count = c.fetchone()[0]

            if defense_count < 6 and confirmed_count >= 10:
                # raffle_order를 사용하여 가장 마지막에 신청한 일반 참여자 찾기
                c.execute("SELECT user_id, user_name FROM nodewars WHERE session_id = ? AND role = '일반' ORDER BY raffle_order DESC LIMIT 1", (self.session_id,))
                latest_regular = c.fetchone()
                
                if latest_regular:
                    latest_regular_id, latest_regular_name = latest_regular
                    c.execute("UPDATE nodewars SET role = '예비' WHERE session_id = ? AND user_id = ?", (self.session_id, latest_regular_id))
                    success_message = f"수비조 신청이 완료되었고, 인원 조정으로 **{latest_regular_name}**님이 예비 인원으로 변경되었습니다! ✅"
                else:
                    success_message = "수비조 신청이 완료되었지만, 인원 조정 대상인 일반 참여자가 없습니다. ✅"
                final_role = '수비조'
            elif defense_count >= 6:
                final_role = '일반'
                success_message = "수비조 인원이 초과되어 일반 참여자로 자동 신청되었습니다! ✅"
                if confirmed_count >= 10:
                    final_role = '예비'
                    success_message = "수비조 인원이 초과되고 확정 인원도 가득 찼습니다. 예비 인원으로 자동 신청되었습니다! ✅"
            else:
                success_message = "수비조 참여 신청이 완료되었습니다! ✅"
                final_role = '수비조'
        elif user_role == '오더':
             if confirmed_count >= 10:
                final_role = '예비'
                success_message = "현재 확정 인원이 가득 찼습니다. 예비 인원으로 자동 신청되었습니다! ✅"
             else:
                success_message = "오더 참여 신청이 완료되었습니다! ✅"

        c.execute("SELECT job FROM members WHERE user_id = ?", (user.id,))
        job_data = c.fetchone()
        user_job = job_data[0] if job_data else "직업 미선택"

        # 참여 인원을 세고 순위 번호(raffle_order)를 부여합니다.
        c.execute("SELECT COUNT(*) FROM nodewars WHERE session_id = ?", (self.session_id,))
        current_raffle_order = c.fetchone()[0] + 1
        
        c.execute("INSERT INTO nodewars (session_id, user_id, user_name, job, role, raffle_order) VALUES (?, ?, ?, ?, ?, ?)",
                  (self.session_id, user.id, user.display_name, user_job, final_role, current_raffle_order))
        conn.commit()
        
        c.execute("SELECT COUNT(*) FROM nodewars WHERE session_id = ?", (self.session_id,))
        total_count = c.fetchone()[0]
        conn.close()
        
        await interaction.response.send_message(f"✅ {user.mention}님, {success_message} 현재 총 신청 인원: **{total_count}명**", ephemeral=True, delete_after=10)

    @discord.ui.button(label="참여", style=discord.ButtonStyle.green, custom_id="join_button")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._add_participant(interaction, '일반')
    
    @discord.ui.button(label="오더", style=discord.ButtonStyle.red, custom_id="commander_button")
    async def commander_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._add_participant(interaction, '오더')

    @discord.ui.button(label="수비조", style=discord.ButtonStyle.red, custom_id="defense_button")
    async def defense_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._add_participant(interaction, '수비조')

    @discord.ui.button(label="참여 취소", style=discord.ButtonStyle.gray, custom_id="cancel_button")
    async def cancel_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        global is_registration_open
        if not is_registration_open or self.session_id != current_session_id:
            await interaction.response.send_message("아직 참여 신청 시간이 아닙니다.", ephemeral=True, delete_after=10)
            return

        await interaction.response.send_modal(CancellationModal())

    @discord.ui.button(label="목록 확인", style=discord.ButtonStyle.blurple, custom_id="list_button")
    async def list_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        conn = connect_db()
        c = conn.cursor()
        
        # nodewars 테이블과 members 테이블을 LEFT JOIN하여 최신 직업 정보를 가져옵니다.
        c.execute("""
            SELECT 
                n.user_id, 
                n.user_name, 
                m.job, 
                n.role, 
                n.raffle_order 
            FROM 
                nodewars n
            LEFT JOIN 
                members m 
            ON 
                n.user_id = m.user_id 
            WHERE 
                n.session_id = ?
            ORDER BY 
                CASE n.role
                    WHEN '오더' THEN 1
                    WHEN '수비조' THEN 2
                    WHEN '일반' THEN 3
                    ELSE 4
                END,
                n.raffle_order
        """, (self.session_id,))
        all_participants = c.fetchall()
        
        # [레카]와 [Sin]이 포함된 인원을 각각 카운트
        leca_count = 0
        sin_count = 0
        
        commander_list = ""
        defense_list = ""
        regular_list = ""
        reserve_list = ""
        
        current_rank = 1
        
        for user_id, user_name, user_job, user_role, raffle_order in all_participants:
            if '[레카]' in user_name:
                leca_count += 1
            if '[Sin]' in user_name:
                sin_count += 1
                
            job_name = user_job if user_job else "직업 미선택"
            line = f"{current_rank}. {user_name} ({job_name})\n"
            if user_role == '오더':
                commander_list += line
            elif user_role == '수비조':
                defense_list += line
            elif user_role == '일반':
                regular_list += line
            elif user_role == '예비':
                reserve_list += line
            current_rank += 1
        
        embed = discord.Embed(
            title=f"📝 {self.date_message} 확인 목록",
            color=discord.Color.blue()
        )
        
        if commander_list:
            embed.add_field(name=f"👑 오더 명단 ({len([p for p in all_participants if p[3] == '오더'])}명)", value=commander_list, inline=False)
        if defense_list:
            embed.add_field(name=f"🛡️ 수비조 명단 ({len([p for p in all_participants if p[3] == '수비조'])}명)", value=defense_list, inline=False)
        if regular_list:
            embed.add_field(name=f"✅ 일반 참여자 ({len([p for p in all_participants if p[3] == '일반'])}명)", value=regular_list, inline=False)
        if reserve_list:
            embed.add_field(name=f"🟡 예비 참여자 ({len([p for p in all_participants if p[3] == '예비'])}명)", value=reserve_list, inline=False)

        total_participants_count = len(all_participants)
        if total_participants_count == 0:
            embed.add_field(name="명단 없음", value="아직 참여 신청한 인원이 없습니다.", inline=False)
        
        # 총 참여 인원과 특별 이름 포함 인원을 함께 표시
        footer_text = f"총 참여 신청 인원: {total_participants_count}명 | [레카]: {leca_count}명 | [Sin]: {sin_count}명"
        embed.set_footer(text=footer_text)
        
        conn.close()
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="직업 설정", style=discord.ButtonStyle.secondary, custom_id="job_setting_button")
    async def job_setting_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(JobSettingModal())

    @discord.ui.button(label="참여 직업 통계", style=discord.ButtonStyle.secondary, custom_id="job_stats_button")
    async def job_stats_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        conn = connect_db()
        c = conn.cursor()
        # 모든 참여자의 직업을 가져옵니다.
        c.execute("""
            SELECT 
                m.job
            FROM 
                nodewars n
            LEFT JOIN 
                members m 
            ON 
                n.user_id = m.user_id 
            WHERE 
                n.session_id = ?
        """, (self.session_id,))
        jobs = [row[0] for row in c.fetchall()]
        conn.close()

        job_counts = Counter(jobs)
        
        embed = discord.Embed(
            title="📊 거점전 참여 직업 통계",
            color=discord.Color.purple()
        )
        
        if job_counts:
            stats_list = ""
            # '직업 미선택'을 포함한 모든 직업을 통계에 추가합니다.
            for job, count in job_counts.items():
                job_name = job if job else "직업 미선택" # None 값을 '직업 미선택'으로 변환
                stats_list += f"**{job_name}**: {count}명\n"
            embed.add_field(name="직업별 참여 인원", value=stats_list, inline=False)
        else:
            embed.add_field(name="통계 없음", value="아직 참여 신청한 인원이 없습니다.", inline=False)
            
        await interaction.response.send_message(embed=embed, ephemeral=True)
    
    @discord.ui.button(label="추첨", style=discord.ButtonStyle.blurple, custom_id="raffle_button")
    async def raffle_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        global raffle_organizer
        if interaction.user.id != raffle_organizer:
            await interaction.response.send_message("이 버튼은 거점전 알림을 시작한 사용자만 사용할 수 있습니다.", ephemeral=True, delete_after=10)
            return
        
        conn = connect_db()
        c = conn.cursor()
        # raffle_order 기준으로 예비 인원 목록을 가져옵니다.
        c.execute("SELECT user_id, user_name, job FROM nodewars WHERE session_id = ? AND role = '예비' ORDER BY raffle_order", (self.session_id,))
        reserve_participants = c.fetchall()
        conn.close()

        if not reserve_participants:
            await interaction.response.send_message("추첨할 예비 인원이 없습니다.", ephemeral=True)
            return
        
        self.children[7].disabled = True
        await interaction.message.edit(view=self)

        # 추첨 시작 메시지를 모두가 볼 수 있게 전송
        await interaction.response.send_message("� 예비 인원 룰렛을 시작합니다!", ephemeral=False)
        
        # 추첨 결과를 담을 메시지 생성
        message = await interaction.original_response()

        # 순위를 누적하여 표시
        cumulative_list_str = ""
        for i, (user_id, user_name, user_job) in enumerate(reserve_participants):
            cumulative_list_str += f"**{i+1}위.** {user_name} ({user_job})\n"
            
            new_embed = discord.Embed(
                title=f"🏆 현재까지의 순위 ({i+1}명)",
                description=cumulative_list_str,
                color=discord.Color.gold()
            )
            
            if i < len(reserve_participants) - 1:
                new_embed.set_footer(text=f"{i+2}위 발표 중...")
            else:
                new_embed.set_footer(text="룰렛이 모두 종료되었습니다.")

            await message.edit(embed=new_embed)
            await asyncio.sleep(1.5)

        final_embed = discord.Embed(
            title="🏆 최종 순위 발표!",
            description=cumulative_list_str,
            color=discord.Color.gold()
        )
        final_embed.set_footer(text="확정 인원에 변동이 생길 경우, 이 순서대로 충원됩니다.")
        await message.edit(embed=final_embed)
        
# --- 버튼 비활성화를 위한 백그라운드 작업 ---
async def schedule_button_disable(message, view, disable_time):
    """
    특정 시간에 '수비조' 버튼을 비활성화하는 백그라운드 작업을 스케줄링합니다.
    """
    current_time = datetime.now()
    delta = disable_time - current_time

    if delta.total_seconds() > 0:
        print(f"수비조 버튼이 {delta.total_seconds()}초 후에 비활성화될 예정입니다.")
        await asyncio.sleep(delta.total_seconds())
    
    # 메시지를 다시 가져와서 뷰를 업데이트합니다.
    try:
        updated_message = await message.channel.fetch_message(message.id)
        # 뷰의 자식(버튼)들을 순회하며 수비조 버튼을 찾습니다.
        for item in updated_message.components[0].children:
            if item.custom_id == "defense_button":
                item.disabled = True
                break
        
        # 메시지를 업데이트하여 버튼을 비활성화합니다.
        await updated_message.edit(view=view)
        print("수비조 버튼이 비활성화되었습니다.")
    except discord.NotFound:
        print("메시지를 찾을 수 없어 버튼을 비활성화할 수 없습니다.")
    except Exception as e:
        print(f"버튼 비활성화 중 오류 발생: {e}")

# --- 봇 이벤트 및 명령어 ---
@bot.event
async def on_ready():
    print(f'봇이 로그인했습니다: {bot.user.name}')
    await bot.change_presence(activity=discord.Game('!거점전 입력 대기'))
    connect_db()

@bot.command()
@commands.has_permissions(manage_channels=True)
async def 거점전(ctx):
    global is_registration_open, current_session_id, raffle_organizer, date_message_global
    
    current_session_id = str(uuid.uuid4())
    is_registration_open = True
    raffle_organizer = ctx.author.id
    
    # 거점전 참여일은 당일 자정까지이므로, tomorrow는 다음 날을 의미합니다.
    tomorrow = date.today() + timedelta(days=1)
    korean_weekday = ['월요일', '화요일', '수요일', '목요일', '금요일', '토요일', '일요일']
    tomorrow_weekday = korean_weekday[tomorrow.weekday()]
    
    date_message_global = f"{tomorrow.month}월 {tomorrow.day}일 ({tomorrow_weekday})"
    
    # 버튼이 비활성화될 시간 설정 (당일 자정)
    # 오늘 날짜에 하루를 더하여 다음 날 0시 0분 0초를 정확히 계산합니다.
    disable_time = datetime.combine(date.today() + timedelta(days=1), datetime.min.time())

    embed = discord.Embed(
        title=f"🚨 {date_message_global} 거점전 참여 신청을 받습니다!",
        description="**'오더'**나 **'수비조'**를 누르면 상위 목록에 표시됩니다.\n\n수비조 인원이 6명을 초과하면 자동으로 일반 참여자로 등록됩니다.\n\n참여 상태 변경 시에는 반드시 **참여 취소** 버튼을 먼저 눌러주세요!\n\n아래 버튼을 눌러 참여/취소/명단 확인, 직업 설정 또는 직업 통계를 볼 수 있습니다.",
        color=discord.Color.red()
    )
    
    view = NodeWarButtons(session_id=current_session_id, date_message=date_message_global, organizer_id=ctx.author.id)
    message = await ctx.send(embed=embed, view=view)
    print(f"거점전 알림 및 참여 신청 시작 (Session ID: {current_session_id})")
    
    # 수비조 버튼 비활성화를 위한 백그라운드 작업 시작
    bot.loop.create_task(schedule_button_disable(message, view, disable_time))
    
@거점전.error
async def 거점전_error(ctx, error):
    if isinstance(error, commands.MissingPermissions):
        await ctx.send("❌ 이 명령어는 채널 관리 권한이 있는 사용자만 사용할 수 있습니다.")
    else:
        raise error
# 봇 실행
bot.run('MTQwOTM4MjcxODAzNDI4NDU4Nw.GhNNLC.HgNRCjyAroyLCqROdo1GJ05EH2vZ_Vjk7Bx_6g')
