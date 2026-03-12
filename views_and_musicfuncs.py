import discord as dc
import asyncio
import math
import logging
import spotipy
import subprocess
import json
import re
import random
import io
from typing import Union, List, Tuple
from spotipy.oauth2 import SpotifyClientCredentials
from generalmethods import get_general_embed, send_new_info_logging, send_new_error_logging
from datetime import datetime, timedelta, timezone
from objects import bot, genius, all_server_queue, current_playing_view, current_predownload_task, expected_disconnect, SPOTIFY_CLIENT_ID, SPOTIFY_CLIENT_SECRET
from concurrent.futures import ProcessPoolExecutor

YTDLP_PROCESS_EXECUTOR = ProcessPoolExecutor(max_workers=12)
cred = SpotifyClientCredentials(client_id=SPOTIFY_CLIENT_ID, client_secret=SPOTIFY_CLIENT_SECRET)
spotipy_client = spotipy.Spotify(client_credentials_manager=cred)

def remove_old_predownload_task(guild: dc.Guild):
    old_task = current_predownload_task[guild.id]
    if old_task and not old_task.done():
        old_task.cancel()
        asyncio.create_task(send_new_info_logging(bot=bot, message=f"[{guild.name}] 取消了舊的預下載任務。"))
    current_predownload_task.pop(guild.id, None)

def not_playing_process(guild: dc.Guild, expected: bool = True):
    gid = guild.id
    all_server_queue.pop(gid, None)
    current_playing_view.pop(gid, None)
    expected_disconnect[gid] = expected
    remove_old_predownload_task(guild=guild)

async def send_response_message(content: str = "",
                                interaction: dc.Interaction = None, 
                                dc_message: dc.Message = None,
                                edit_original: bool = False,
                                embed: dc.Embed = None,
                                view = None,
                                ) -> dc.Message | None:
    kwargs = {'content': content}
    if embed:
        kwargs['embed'] = embed
    if view:
        kwargs['view'] = view
    
    if edit_original:
        if interaction and interaction.response.is_done():
            kwargs['ephemeral'] = False 
            m = await interaction.edit_original_response(**kwargs)
            return m
        if interaction:
            kwargs['ephemeral'] = False 
            m = await interaction.response.edit_message(**kwargs)
            return m
        if dc_message:
            m = await dc_message.edit(**kwargs)
            return m

    if not interaction: 
        m = await dc_message.channel.send(**kwargs)
        return m
    
    kwargs['ephemeral'] = False
    if interaction.response.is_done():
        await interaction.followup.send(**kwargs)
        return 
    
    await interaction.response.send_message(**kwargs)
    return 

async def send_normal_message_embed(channel: dc.TextChannel, 
                                    message: str, 
                                    color: dc.Color = dc.Color.blue(), 
                                    title: str = None) -> dc.Message:
    e = get_general_embed(message=message, color=color, title=title)
    m = await channel.send(embed=e)
    return m

async def leave(interaction: dc.Interaction = None, 
                message: dc.Message = None):  
    voice_client = interaction.guild.voice_client if interaction else message.guild.voice_client
    if not voice_client:
        e = get_general_embed(
            message="我目前不在語音頻道中喔。\nI'm not connected to any voice channel.",
            color=dc.Color.red()
        )
        await send_response_message(interaction=interaction, dc_message=message, embed=e)
        return
    
    g = interaction.guild if interaction else message.guild
    not_playing_process(g)
    await voice_client.disconnect()

    e = get_general_embed(
        message="已離開語音頻道。\nLeft the voice channel.",
        color=dc.Color.red()
    )
    await send_response_message(embed=e, interaction=interaction, dc_message=message)

    return

async def join(interaction: dc.Interaction = None, 
               message: dc.Message = None):   
    await interaction.response.defer(thinking=True) if interaction else None
    uv = interaction.user.voice if interaction else message.author.voice
    if not uv:
        e = get_general_embed(
            message="你需要先加入一個語音頻道才能使用這個指令。\nYou need to join a voice channel first to use this command.",
            color=dc.Color.red()
        )
        await send_response_message(interaction=interaction, dc_message=message, embed=e)
        return
    
    vc: dc.VoiceClient = interaction.guild.voice_client if interaction else message.guild.voice_client
    vcc = uv.channel
    if vc and vc.channel != vcc:
        await vc.move_to(vcc)
    else:
        await vcc.connect()
    
    e = get_general_embed(
        message="已加入語音頻道。\nJoined the voice channel.",
        color=dc.Color.blue()
    )
    await send_response_message(interaction=interaction, dc_message=message, embed=e)

async def shuffle(interaction: dc.Interaction = None,
                  message: dc.Message = None,
                  hide_view: bool = False,
                  predownload: bool = True):
    g = interaction.guild if interaction else message.guild
    id = g.id
    
    queue = all_server_queue[id]
    if queue.empty():
        embed = get_general_embed(
            message="播放序列是空的喔！\nThe queue is currently empty.",
            color=dc.Color.red(),
        )
        await send_response_message(interaction=interaction, dc_message=message, embed=embed)
        return
    
    remove_old_predownload_task(guild=g)

    temp_list = list(queue._queue)
    random.shuffle(temp_list)
    queue._queue.clear()
    queue._queue.extend(temp_list)

    view = MusicQueueView(guild_id=id) if not hide_view else None
    embed = view.pages[0] if view else get_general_embed(
        message="已打亂播放序列 | Shuffled the play queue."
    )
    await send_response_message(embed=embed, 
                                view=view,
                                interaction=interaction,
                                dc_message=message)
    
    if predownload:
        asyncio.create_task(predownload_next_song(interaction, message))

async def new_view(interaction: dc.Interaction = None, 
                   message: dc.Message = None):
    if interaction:
        await interaction.response.defer(thinking=True)

    gid = interaction.guild.id if interaction else message.guild.id
    view: SoundInfoViewBase = current_playing_view[gid]
    if not view:
        e = get_general_embed(
            message="目前沒有歌曲正在播放 | No song is currently playing.",
            color=dc.Color.red()
        )
        await send_response_message(interaction=interaction, dc_message=message, embed=e)
        return
    
    if view.message:
        try:
            await view.message.delete()
        except Exception:
            pass
        view.message = None

    m = await send_response_message(interaction=interaction, dc_message=message, embed=view.embed, view=view)
    view.message = m
    view.is_deleted = False
    current_playing_view[gid] = view

    return

class Fm_Radio():
    def __init__(self,
                 frequency: str, 
                 name: str, 
                 url: str, 
                 fetch_required: bool = False, 
                 code: str = None):
        self.frequency = frequency
        self.name = name
        self.url = url
        self.fetch_required = fetch_required
        self.code = code
    
class PaginatedViewBase(dc.ui.View):
    def __init__(self, timeout=120):
        super().__init__(timeout=timeout)
        self.pages: list[dc.Embed] = []  # 子類別需填寫
        self.current = 0

    @dc.ui.button(label="上一頁 | Previous page", style=dc.ButtonStyle.gray, row=0)
    async def previous(self, interaction: dc.Interaction, button: dc.ui.Button):
        self.current = (self.current - 1) % len(self.pages)
        await interaction.response.edit_message(embed=self.pages[self.current], view=self)

    @dc.ui.button(label="下一頁 | Next page", style=dc.ButtonStyle.gray, row=0)
    async def next(self, interaction: dc.Interaction, button: dc.ui.Button):
        self.current = (self.current + 1) % len(self.pages)
        await interaction.response.edit_message(embed=self.pages[self.current], view=self) 

class MusicQueueView(PaginatedViewBase):
    def __init__(self, guild_id: int):
        super().__init__(timeout=120)
        self.guild_id = guild_id
        self.pages = self.generate_embeds()
        return None
    
    def generate_embeds(self) -> List[dc.Embed]:
        queue = all_server_queue[self.guild_id]
        if queue.empty():
            return [
                get_general_embed("播放序列是空的喔！| The queue is currently empty.", 
                                  dc.Color.blue(), 
                                  "播放序列與載入狀態 | Queue & Loading Status")]

        queue_items = list(queue._queue)
        
        embeds = []
        songs_per_page = 10
        total_pages = math.ceil(len(queue_items) / songs_per_page)

        for i in range(total_pages):
            start_index = i * songs_per_page
            end_index = start_index + songs_per_page
            current_page_songs = queue_items[start_index:end_index]
            
            description = "\n".join(f"{start_index + j + 1}. {"✅" if view.url else "❌"} {view.title}" 
                                    for j, view in enumerate(current_page_songs))
            
            embed = get_general_embed(
                message=description,
                color=dc.Color.blue(),
                title=f"播放序列與載入狀態 | Queue & Loading Status ({i+1}/{total_pages})"
            )
            embeds.append(embed)
        return embeds   

class SoundInfoViewBase(dc.ui.View):
    def __init__(self, guild_id: int, message: dc.Message = None):
        super().__init__(timeout=18000)

        self.guild_id = guild_id
        self.is_deleted = False
        self.playing = True
        self.message = message
        self.embed = None

    class ChannelListSelect(dc.ui.Select):
        def __init__(self, channel_list: List[Union[dc.StageChannel, dc.VoiceChannel]]):
            options = [
                dc.SelectOption(label="⏹️ 離開語音 | Leave", value="leave_vc", description="離開語音頻道 | Leave the voice channel.")
            ] + [
                dc.SelectOption(label=f"{channel.name}", value=channel.id, description=f"ID: {channel.id}") 
                for channel in channel_list
            ]
            super().__init__(placeholder="📂 切換頻道 | Switch channel", options=options, row=2)

        async def callback(self, interaction: dc.Interaction):
            await interaction.response.defer()
            channel_id = self.values[0]
            view: SoundInfoViewBase = self.view
            if channel_id == "leave_vc":
                await leave(interaction=interaction)
                try:
                    await view.message.delete()
                except Exception:
                    pass
                return

            # the channel to switch to
            channel: Union[dc.VoiceChannel, dc.StageChannel] = interaction.guild.get_channel(int(channel_id))
            vc: dc.VoiceClient = interaction.guild.voice_client

            if vc.is_playing():
                playing_view: SoundInfoViewBase = current_playing_view[interaction.guild.id]
                await add_infoview(interaction=interaction, view=playing_view, interrupt=True)
            
            if not channel or vc.channel.id == channel.id:
                return
            else:
                await vc.move_to(channel)
                if isinstance(channel, dc.StageChannel):
                    await channel.guild.me.edit(suppress=False)
                return

class MusicInfoView(SoundInfoViewBase):
    def __init__(self, message: dc.Message = None,
                 guild_id: int = None, 
                 original_query: str = None,
                 title: str = None, 
                 thumbnail: str = None, 
                 uploader: str = None, 
                 duration: Union[int, str] = None,
                 url: str = None, 
                 lyrics: str = None, 
                 start_m: int = 0, 
                 start_s: int = 0, 
                 repeat: bool = False,
                 is_preloading: bool = False):
        super().__init__(guild_id=guild_id, message=message)
        self.original_query =   original_query
        self.uploader =         uploader
        self.duration =         duration
        self.title =            title
        self.thumbnail =        thumbnail
        self.url =              url
        self.lyrics =           lyrics
        self.start_m =          start_m
        self.start_s =          start_s
        self.played_seconds =   start_m * 60 + start_s
        self.repeat =           repeat
        self.is_preloading =    is_preloading
        self.embed =            self.generate_embed(title=title, thumbnail=thumbnail, uploader=uploader, duration=duration)

        self.add_item(self.PlayControlSelect())
        self.add_item(self.QueueManagementSelect())
        self.add_item(self.ChannelListSelect(channel_list=(bot.get_guild(guild_id).voice_channels + 
                                                           bot.get_guild(guild_id).stage_channels)))

    def generate_embed(self, title: str, thumbnail: str, uploader: str, duration: int = None):
        duration_str = f"{duration//3600:02d}:{duration%3600//60:02d}:{duration%60:02d}" if isinstance(duration, int) else duration
        
        embed = get_general_embed(
            message=f"**{title}**\n",
            color=dc.Color.blue(),
            title="🎶 正在播放 | Now Playing",
        )
        embed.set_thumbnail(url=thumbnail)
        embed.add_field(name="📤 上傳者 | Uploader", value=uploader, inline=False)
        embed.add_field(name="⏱️ 時長 | Duration", value=duration_str, inline=False)
        embed.add_field(name="🎛️ 狀態 | Status", value="🔊 播放中 | Playing" if self.playing else "⏸️ 暫停中 | Paused", inline=False)
        embed.add_field(name="🔂 循環 | Repeat", value="✅ 是 | Yes" if self.repeat else "❌ 否 | No", inline=False)

        return embed

    class PlayControlSelect(dc.ui.Select):
        def __init__(self):
            dic = {
                "pause": ("⏸️ 暫停 | Pause", "暫停當前歌曲 | Pause the current song."),
                "resume": ("▶️ 恢復 | Resume", "恢復當前歌曲 | Resume the current song."),
                "skip": ("⏭️ 跳過 | Skip", "跳過當前歌曲 | Skip the current song."),
                "repeat": ("🔁 循環 | Repeat", "切換清單循環 | Toggle the queue repeat."),
            }
            options = [
                dc.SelectOption(label=label, value=value, description=description) 
                for value, (label, description) in dic.items()
            ]
            super().__init__(placeholder="🎵 播放控制 | Playback control", options=options, row=0)

        async def callback(self, interaction: dc.Interaction):
            await interaction.response.defer()
            view: MusicInfoView = self.view
            action = self.values[0]
            voice_client: dc.VoiceClient = interaction.guild.voice_client
            
            if not voice_client or not voice_client.is_connected():
                e = get_general_embed(
                    message="我目前不在語音頻道中喔 | I'm not connected to any voice channel.",
                    color=dc.Color.red()
                )
                await send_response_message(
                    interaction=interaction, 
                    dc_message=view.message,
                    embed=e
                )
                
            elif action == "pause" and voice_client.is_playing():
                voice_client.pause()
                view.playing = False
                
            elif action == "resume" and not voice_client.is_playing():
                voice_client.resume()
                view.playing = True

            elif action == "skip":
                remove_old_predownload_task(guild=interaction.guild)
                if view.message:
                    await view.message.delete()
                    view.message = None
                    view.is_deleted = True
                
                voice_client.stop()
                return

            elif action == "repeat":
                view.repeat = not view.repeat

            view.embed = view.generate_embed(title=view.title, thumbnail=view.thumbnail, uploader=view.uploader, duration=view.duration)
            await interaction.edit_original_response(embed=view.embed, view=view)

    class QueueManagementSelect(dc.ui.Select):
        def __init__(self):
            dic = {
                "lyrics": ("📄 查看歌詞 | View Lyrics", "查看當前歌曲歌詞 | View the lyrics of the current song."),
                "view_queue": ("🔍 查看序列 | View Queue", "確認當前播放序列 | View the current play queue."),
                "shuffle_queue": ("🔀 隨機序列 | Shuffle Queue", "隨機排序歌曲序列 | Shuffle the play queue."),
                "clear_all": ("🗑️ 清空序列 | Clear All", "移除序列所有歌曲 | Clear all songs from the queue."),
                "pop_front": ("🔜 移除首曲 | Pop Front", "移除下一首歌曲 | Pop the next song from the queue."),
                "pop_back": ("🔚 移除末曲 | Pop Back", "移除最後一首歌曲 | Pop the last song from the queue."),
            }
            options = [
                dc.SelectOption(label=label, value=value, description=description) 
                for value, (label, description) in dic.items()
            ]
            super().__init__(placeholder="🛠️ 序列管理 | Queue management", options=options, row=1)

        async def callback(self, interaction: dc.Interaction):
            await interaction.response.defer()
            view: MusicInfoView = self.view
            action = self.values[0]
            voice_client: dc.VoiceClient = interaction.guild.voice_client
            guild_id = interaction.guild.id
            queue = all_server_queue[guild_id]
            
            m: str | None = None
            c: str | None = None
            if not voice_client or not voice_client.is_connected():
                m = "我目前不在語音頻道中喔 | I'm not connected to any voice channel."
                c = dc.Color.red()

            elif action == "lyrics":
                temp_message = await interaction.channel.send(
                    embed=get_general_embed(
                        message="正在取得歌詞...\nFetching lyrics...",
                        color=dc.Color.blue()
                    )
                )
                
                if not view.lyrics:
                    loop = asyncio.get_running_loop()
                    lyrics_text, song_title = await loop.run_in_executor(
                        YTDLP_PROCESS_EXECUTOR, 
                        fetch_lyrics,
                        view.title,
                        view.original_query,
                        view.uploader
                    )

                    if not lyrics_text:
                        embed=get_general_embed(
                            message="找不到歌詞喔。\nLyrics not found.",
                            color=dc.Color.red()
                        )  
                        await temp_message.edit(embed=embed)
                        view.lyrics = "N/A"
                    else:
                        view.lyrics = lyrics_text

                if view.lyrics and view.lyrics != "N/A":
                    embed = get_general_embed(
                        title=song_title,
                        message=view.lyrics,
                        color=dc.Color.blue()
                    )
                    await temp_message.edit(embed=embed)
                else:
                    embed = get_general_embed(
                        message="找不到歌詞喔。\nLyrics not found.",
                        color=dc.Color.red()
                    )  
                    await temp_message.edit(embed=embed)

            elif action == "view_queue":
                qview = MusicQueueView(guild_id=guild_id)
                embed = qview.pages[0]
                m = f"> **當前播放 | Now Playing:**\n> - **{view.title}**"
                await interaction.followup.send(content=m, embed=embed, view=qview, ephemeral=True)
                m = None
            
            elif action == "shuffle_queue":
                await shuffle(interaction=interaction)

            elif action == "clear_all":
                if queue.empty():
                    m = "播放序列是空的喔 | The queue is currently empty."
                    c = dc.Color.red()
                else:
                    cleared = 0
                    while not queue.empty():
                        queue.get_nowait()
                        cleared += 1

                    m = f"已清空播放序列，共移除 {cleared} 首歌曲 | Cleared queue ({cleared} songs removed)."

            elif action == "pop_front":
                if queue.empty():
                    m = "> 播放序列是空的喔 | The queue is currently empty."
                    c = dc.Color.red()
                else:
                    poped_song: MusicInfoView = queue.get_nowait()
                    title = poped_song.title
                    m = f"已將 {title} 移出播放序列 | Removed {title} from the queue."
                    await predownload_next_song(interaction=interaction, message=view.message)
            
            elif action == "pop_back":
                if queue.empty():
                    m = "播放序列是空的喔 | The queue is currently empty."
                    c = dc.Color.red()
                else:
                    poped_song: MusicInfoView = queue._queue.pop()
                    title = poped_song.title
                    m = f"已將 {title} 移出播放序列 | Removed {title} from the queue."

            elif action == "leave_vc":
                await leave(interaction=interaction)
                view.is_deleted = True
                try:
                    await view.message.delete()
                except Exception:
                    pass
                return

            view.embed = view.generate_embed(
                title=view.title, 
                thumbnail=view.thumbnail, 
                uploader=view.uploader, 
                duration=view.duration
            )
            await interaction.edit_original_response(embed=view.embed, view=view)
            if m:
                c = dc.Color.blue() if not c else c
                e = get_general_embed(message=m, color=c)
                await interaction.followup.send(ephemeral=True, embed=e)
       
class RadioInfoView(SoundInfoViewBase):
    def __init__(self, 
                 radio: Fm_Radio,
                 guild_id: int,
                 message: dc.Message = None):
        super().__init__(guild_id=guild_id, message=message)
        self.radio = radio
        self.embed = self.generate_embed(radio)        
        
        self.add_item(self.PlayControlSelect())
        self.add_item(self.ChannelListSelect(channel_list=(bot.get_guild(guild_id).voice_channels + 
                                                           bot.get_guild(guild_id).stage_channels)))
    
    def generate_embed(self, radio: Fm_Radio):
        embed = get_general_embed(message="", title="📻 電台資訊 | Radio Information", color=dc.Color.purple())
        embed.add_field(name="📡 名稱 | Name", value=radio.name, inline=False)
        embed.add_field(name="📻 頻率 | Frequency", value=radio.frequency, inline=False)
        embed.add_field(name="🎛️ 狀態 | Status", value="🔊 播放中 | Playing" if self.playing else "⏸️ 暫停中 | Paused", inline=False)

        return embed
    
    class PlayControlSelect(dc.ui.Select):
        def __init__(self):
            dic = {
                "pause": ("⏸️ 暫停 | Pause", "暫停播放電台 | Pause the current playing radio."),
                "resume": ("▶️ 恢復 | Resume", "恢復播放電台 | Resume the current playing radio."),
                "skip": ("⏭️ 跳過 | Skip", "結束播放電台 | Skip the current playing radio."),
            }
            options = [
                dc.SelectOption(label=label, value=value, description=description) 
                for value, (label, description) in dic.items()
            ]

            super().__init__(placeholder="📻 播放控制 | Playback control", options=options, row=0)

        async def callback(self, interaction: dc.Interaction):
            await interaction.response.defer()
            view: RadioInfoView = self.view
            action = self.values[0]
            voice_client: dc.VoiceClient = interaction.guild.voice_client
            
            if not voice_client or not voice_client.is_connected():
                m = "> 我目前不在語音頻道中喔 | I'm not connected to any voice channel."
                await interaction.followup.send(m, ephemeral=True)

            elif action == "pause" and voice_client.is_playing():
                voice_client.pause()
                view.playing = False
                
            elif action == "resume" and not voice_client.is_playing():
                voice_client.resume()
                view.playing = True

            elif action == "skip":
                remove_old_predownload_task(guild=interaction.guild)
                if view.message:
                    await view.message.delete()
                    view.message = None
                    view.is_deleted = True
                
                voice_client.stop()
                return

            view.embed = view.generate_embed(radio=view.radio)
            await interaction.edit_original_response(embed=view.embed, view=view)

def extract_info(query: str, is_fm_radio: bool = False):    
    base_args = [
        "yt-dlp.exe",
    ]

    show_logs = True # for test
    if show_logs:
        base_args.append('-v')

    query = re.sub(r'[\!@\#$%&*]+', ' ', query)
    is_single_link = re.match(r'^(https?://)?(www\.)?(youtube\.com|youtu\.be)/', query)
    yt_playlist = is_single_link and 'playlist' in query

    # print(is_single_link, yt_playlist)

    if not is_single_link and not is_fm_radio:
        query = f"ytsearch1:{query}"
        base_args += ['--no-playlist']
    
    flag = False
    options = {
        is_fm_radio: ['-g'],
        yt_playlist: ['--dump-json', '--skip-download', '--cookies', './cookies.txt', '--no-progress', '--flat-playlist'],
    }
    for condition, args in options.items():
        if condition:
            # print(condition, args)
            base_args += args
            flag = True
            break
    if not flag:
        base_args += ['--dump-json', '--skip-download', '--cookies', './cookies.txt', '--no-progress', '-x']
    
    # return # for test

    full_command = base_args + [query]
    try:
        process = subprocess.Popen(
            full_command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE if show_logs else subprocess.DEVNULL,
            text=True
        )
        
        stdout_data, stderr_data = process.communicate()
        returncode = process.returncode

        if show_logs and stderr_data:
            for log_line in filter(None, stderr_data.split('\n')):
                logging.info(f"[yt-dlp] {log_line}")

    except OSError as e:
        logging.error(f"Failed to execute yt-dlp.exe: {e}")
        return None
    except Exception as e:
        logging.error(f"An error occurred during yt-dlp execution: {e}")
        return None
    
    if returncode != 0:
        logging.error(f"yt-dlp process failed with return code {returncode}. Stderr: {stderr_data}")
        return None
    
    combined_results = {'entries': []}
    lines = stdout_data.split('\n')
    for line in filter(None, lines):
        if is_fm_radio:
            combined_results['entries'].append(line.strip())
            continue
        
        try:
            entry = json.loads(line.strip())
            combined_results['entries'].append(entry)
        except json.JSONDecodeError:
            logging.warning(f"Skipped non-JSON line from yt-dlp stdout: {line[:50]}...")
                
    return combined_results

def spotify_query(link: str) -> Tuple[Union[str, List[str]], str]:
    # link is a string starts with https://
    query = None
    if link.startswith("https://open.spotify.com/track/"):
        try:
            track_id = link.split("track/")[1].split("?")[0]
            track_info = spotipy_client.track(track_id)
            track_name = track_info['name']
            n = track_name
            artist = ", ".join([a['name'] for a in track_info['artists']])
            query = f"{track_name} {artist}"
        except Exception as e:
            raise Exception(f"Error fetching Spotify track info: {e}")
        
    elif link.startswith("https://open.spotify.com/playlist/"):
        try:
            playlist_id = link.split("playlist/")[1].split("?")[0]
            playlist_info = spotipy_client.playlist(playlist_id)
            tracks = playlist_info['tracks']
            n = playlist_info['name']
            spotify_queries = []

            while True:
                for item in tracks['items']:
                    track = item['track']
                    if track:
                        track_name = track['name']
                        artist = ", ".join([a['name'] for a in track['artists']])
                        spotify_queries.append(f"{track_name}-{artist}")
                        
                if not tracks['next']:
                    break
                tracks = spotipy_client.next(tracks)

            if not spotify_queries:
                raise Exception("> 此 Spotify 清單中沒有找到歌曲 | No tracks found in this Spotify playlist.")
            
            query = spotify_queries
        except Exception as e:
            raise Exception(f"Error fetching Spotify playlist info: {e}")
    
    elif link.startswith("https://open.spotify.com/album/"):
        try:
            album_id = link.split("album/")[1].split("?")[0]
            album_info = spotipy_client.album(album_id)
            tracks = album_info['tracks']
            n = album_info['name']
            spotify_queries = []

            for item in tracks['items']:
                track_name = item['name']
                artist = ", ".join([a['name'] for a in item['artists']])
                spotify_queries.append(f"{track_name}-{artist}")

            if not spotify_queries:
                raise Exception("> 此 Spotify 清單中沒有找到歌曲 | No tracks found in this Spotify playlist.")
            
            query = spotify_queries
        except Exception as e:
            raise Exception(f"Error fetching Spotify playlist info: {e}")

    return query, n

def fetch_lyrics(title: str = None,
                 original_query: str = None, 
                 uploader: str = None, 
                 view: MusicInfoView = None) -> tuple[str | None, str | None]:
    genius.remove_section_headers = True
    title = title if title else (view.title if view else original_query)
    artist = uploader if uploader else view.uploader
    original_title = original_query if original_query else view.original_query

    try:
        remove_words = ["official", "video", "audio", "hd", "lyrics", "lyric"]
        for word in remove_words:
            title = re.sub(rf'\b{word}\b', '', title, flags=re.IGNORECASE)
            original_title = re.sub(rf'\b{word}\b', '', original_title, flags=re.IGNORECASE)
        if 'release' in title.lower() and '-' in title and 'topic' in title.lower():
            # 把 "release-topic" 或 "Release - Topic" 移掉
            title = re.sub(r'release\s*[-]?\s*topic', '', title, flags=re.IGNORECASE).strip()

        params = [
            [title, artist],
            [title],
            [title.split("-")[0].strip()],
            [title.split("-")[0].strip(), artist],
            [original_title, artist],
            [original_title],
            [original_title.split("-")[0].strip()],
            [original_title.split("-")[0].strip(), artist]
        ]
        for p in params:
            song = genius.search_song(title=p[0], artist=p[1] if len(p) > 1 else None, get_full_info=False)
            if song:
                return song.lyrics, song.title
        
        return None, None
    except Exception as e:
        logging.error(f"Error fetching lyrics for {title}: {e}")
        return None, None

async def predownload_next_song(interaction: dc.Interaction = None, message: dc.Message = None):
    async def fetch_next_audio_url(next_view: MusicInfoView):
        new_view = await get_ytdlp_infoview(
            interaction=interaction, 
            query=next_view.original_query,
            quiet=True,
            start_m=next_view.start_m, 
            start_s=next_view.start_s, 
            message=message,
            repeat=next_view.repeat
        )
        queue._queue[0] = new_view[0]
    
    try:
        guild = interaction.guild if interaction else message.guild
        id = guild.id
        queue = all_server_queue[id]
        if queue.empty():
            return
        
        remove_old_predownload_task(guild=guild)
        next_view: SoundInfoViewBase = queue._queue[0]
        if not isinstance(next_view, MusicInfoView):
            return
        if next_view.url:
            return
        
        task = asyncio.create_task(fetch_next_audio_url(next_view))
        current_predownload_task[id] = task
        def clean_up_task(future):
            if current_predownload_task.get(id) == task:
                current_predownload_task.pop(id)
        task.add_done_callback(clean_up_task)

    except asyncio.CancelledError:
        await send_new_info_logging(bot, f"Predownload task cancelled for server: {guild.name}", to_discord=False)
        raise

    except Exception as e:
        await send_new_error_logging(bot, f"Error in predownload_next_song: {e}", to_discord=True)
        pass

async def play_connection_check(interaction: dc.Interaction = None, 
                                message: dc.Message = None) -> dc.Message | None:
    g = interaction.guild if interaction else message.guild
    c = interaction.channel if interaction else message.channel
    uv = interaction.user.voice if interaction else message.author.voice
    uvc = uv.channel if uv else None
    
    if interaction:
        await interaction.response.defer()
        await interaction.channel.typing()

    c = interaction.followup if interaction else c
    if uv is None:
        await send_normal_message_embed(
            channel=c,
            message="我不知道我要在哪裡放音樂...\nI don't know where to put the music...",
            color=dc.Color.red()
        )
        return None

    voice_client = dc.utils.get(bot.voice_clients, guild=g)
    if voice_client and voice_client.channel != uvc:
        await voice_client.disconnect()
    if g.voice_client:
        m = await send_normal_message_embed(
            channel=c,
            message="讓我找一下資源...\nGive me a second...",
            color=dc.Color.blue()
        )
        return m

    await uvc.connect()
    if isinstance(uvc, dc.StageChannel):
        await uvc.guild.me.edit(suppress=False)
    
    m = await send_normal_message_embed(
        channel=c,
        message="我進來了~讓我找一下資源...\nI joined the channel! Give me a second...",
        color=dc.Color.blue()
    )
    return m

async def add_infoview(interaction: dc.Interaction = None, 
                       view: SoundInfoViewBase = None, 
                       interrupt: bool = False, 
                       message: dc.Message = None):
    id = interaction.guild.id if interaction else message.guild.id
    
    queue = all_server_queue[id]
    if interrupt:
        queue._queue.insert(0, view)
        return
    queue.put_nowait(view)

async def get_ytdlp_infoview(query: Union[str, List[str]],
                             interaction: dc.Interaction = None,
                             message: dc.Message = None,
                             original_message: dc.Message = None,
                             command: str = "playyt", 
                             quiet: bool = True, 
                             start_m: int = 0, 
                             start_s: int = 0, 
                             repeat: bool = False,
                             list_name: str = None) -> List[MusicInfoView]:
    vc: dc.VoiceClient = interaction.guild.voice_client if interaction else message.guild.voice_client
    id = interaction.guild.id if interaction else message.guild.id
    gn = interaction.guild.name if interaction else message.guild.name
    is_yt_playlist = isinstance(query, str) and re.match(r'^(https?://)?(www\.)?(youtube\.com|youtu\.be)/', query) and 'playlist' in query
    if is_yt_playlist:
        await send_new_info_logging(bot, f"Preloading songs for server: {gn}", to_discord=False)
    else:
        await send_new_info_logging(bot, f"Fetching song info for server: {gn}", to_discord=False)
    
    if isinstance(query, str):
        loop = asyncio.get_event_loop()
        search_result = await loop.run_in_executor(
            YTDLP_PROCESS_EXECUTOR, 
            extract_info,
            query,
            False
        )
        if not search_result:
            await send_new_error_logging(bot, f"Failed to fetch audio url for song {query}", to_discord=True, ping_admin=True)
            raise Exception("Failed to fetch audio url.")
        
        entries: dict = search_result['entries']
        views = []
        for i in range(0, len(entries)):
            info: dict = entries[i]
            audio_url = info.get('url', None) if not is_yt_playlist else None
            title = info.get('title', None) 
            thumbnail = info.get("thumbnail", None)
            duration = info.get("duration", None) or info.get("duration_string", None)
            uploader = info.get("uploader", None)
            list_name = info.get("playlist_title", list_name) if is_yt_playlist else list_name
            original_query = title if is_yt_playlist else query

            view = MusicInfoView(
                guild_id=id, 
                original_query=original_query,
                title=title, 
                thumbnail=thumbnail, 
                uploader=uploader, 
                duration=duration, 
                url=audio_url,
                start_m=start_m, 
                start_s=start_s, 
                repeat=repeat,
            )
            views.append(view)
    else:
        views = []
        for q in query:
            views.append(
                MusicInfoView(
                    guild_id=id, 
                    original_query=q,
                    title=q, 
                    thumbnail=None, 
                    uploader=None, 
                    duration=None, 
                    url=None,
                    start_m=start_m, 
                    start_s=start_s, 
                    repeat=repeat,
                    is_preloading=True
                )
            )

    if not views:
        sender = interaction.followup if interaction else message.channel
        await sender.send(f"未找到歌曲，請改用其他關鍵字或連結 | No songs found, please use another keyword or link.")
        return 
    
    all_song_titles = [v.title for v in views]
    u = interaction.user if interaction else message.author.name
    await send_new_info_logging(bot=bot, message=f"{u} has used {command} with {all_song_titles} added to their queue.")
    if quiet:
        return views
    
    c = interaction.channel if interaction else message.channel
    length = len(all_song_titles)

    if is_yt_playlist or isinstance(query, list):
        embed = get_general_embed(
            title=f"播放清單 | Playlist: {list_name}",
            message=f"共 {length} 首歌曲 | {length} songs.",
            color=dc.Color.blue()
        )
        if original_message:
            await original_message.edit(embed=embed)
            return views
        
        await c.send(embed=embed)
        return views
    
    first_view: MusicInfoView = views[0]
    content = f"已將{length}首歌曲加入序列 | Added {length} songs to queue."
    content += f"\n{list_name}" if list_name or length > 1 else f"\n{first_view.title}"
        
    if vc.is_playing():
        await send_normal_message_embed(
            channel=c,
            message=content,
            color=dc.Color.blue()
        )
        return views
        
    if original_message:
        await original_message.edit(embed=first_view.embed, view=first_view)
        first_view.message = original_message
        return views
    
    sent_message = await c.send(
        embed=first_view.embed,
        view=first_view
    )
    first_view.message = sent_message

    return views   

async def get_playable_radio(radio: Fm_Radio, message: dc.Message) -> Fm_Radio:
    await send_new_info_logging(bot, f"Fetching radio stream URL for server: {message.guild.name}", to_discord=False)
    new_radio = Fm_Radio(
        name=radio.name,
        frequency=radio.frequency,
        url=radio.url,
        code=radio.code,
        fetch_required=radio.fetch_required
    )
    stream_info = await asyncio.get_event_loop().run_in_executor(
        YTDLP_PROCESS_EXECUTOR, 
        extract_info,
        radio.url,
        True
    )
    urls = stream_info['entries']
    if not urls:
        await message.channel.send(content="> 無法取得電台串流網址 | Unable to fetch radio stream URL.")
        return

    if new_radio.code:
        for entry in urls:
            if new_radio.code in entry:
                new_radio.url = entry
                break
    else:
        new_radio.url = urls[0]
        
    return new_radio

async def play_next_from_queue(interaction: dc.Interaction = None,
                               message: dc.Message = None, 
                               reconnect_server: dc.Guild = None, 
                               reconnect_voice_channel: dc.VoiceChannel | dc.StageChannel = None):
    # FIXME:
    if interaction:
        g: dc.Guild = interaction.guild
        c: dc.TextChannel = interaction.channel
        vc = interaction.guild.voice_client
    elif message:
        g: dc.Guild = message.guild
        c: dc.TextChannel = message.channel
        vc = message.guild.voice_client
    elif reconnect_server and reconnect_voice_channel:
        g: dc.Guild = reconnect_server
        gid = g.id
        vc = reconnect_server.voice_client
        before_playing_view: SoundInfoViewBase = current_playing_view.pop(gid, None)
        if not before_playing_view or not before_playing_view.message:
            not_playing_process(guild=g)
            return
        
        c = before_playing_view.message.channel
        if not before_playing_view.is_deleted:
            try:
                before_playing_view.is_deleted = True
                await before_playing_view.message.delete()
            except Exception:
                pass
        all_server_queue[gid]._queue.insert(0, before_playing_view)

        m = await send_normal_message_embed(
            channel=c,
            message="正在重新連線...\nReconnecting...",
            color=dc.Color.yellow()
        )
        vcc = reconnect_voice_channel
        try:
            await vcc.connect()
        except Exception as e:
            if isinstance(e, dc.ClientException) and "already connected" in str(e).lower():
                pass
            else:
                await send_new_error_logging(bot, f"Error reconnecting to voice channel: {e}", to_discord=True)
                return
        
        em = get_general_embed(
            message="重新連線成功！\nReconnected successfully!",
            color=dc.Color.green()
        )
        await m.edit(embed=em)
    
    gid = g.id
    queue = all_server_queue[gid]
    if interaction:
        vc = interaction.guild.voice_client
    elif message:
        vc = message.guild.voice_client
    elif reconnect_server:
        vc = reconnect_server.voice_client

    # check if no one is in the voice channel
    if vc and len(vc.channel.members) <= 1:
        not_playing_process(guild=g)
        await send_normal_message_embed(
            channel=c,
            message="語音頻道沒有人了，我先離開囉。\nNo one is in the voice channel, leaving now.",
            color=dc.Color.red()
        )
        await vc.disconnect()
        return

    if queue.empty() and vc and not vc.is_playing():
        not_playing_process(guild=g)
        await send_normal_message_embed(
            channel=c,
            message="播放序列已經空了。\nThe queue is currently empty.",
            color=dc.Color.blue()
        )
        return

    # 拿出下一首 view
    view: SoundInfoViewBase = await queue.get()
    if isinstance(view, RadioInfoView):
        if view.radio.fetch_required:
            new_radio = await get_playable_radio(radio=view.radio, message=message)
            view.radio = new_radio

        audio_url = view.radio.url
        start_time = 0
            
    elif isinstance(view, MusicInfoView):
        audio_url = view.url
    
        if not audio_url or view.is_preloading:
            views = await get_ytdlp_infoview(
                interaction=interaction, 
                query=view.original_query,
                quiet=True,
                start_m=view.start_m, 
                start_s=view.start_s, 
                message=message,
                repeat=view.repeat
            )
            view = views[0]
            audio_url = view.url
        
        start_time = view.start_m*60 + view.start_s
    
    if not view.message or view.is_deleted:
        view.is_deleted = False
        view.message = await c.send(embed=view.embed, view=view)
        message = view.message

    if not vc or not vc.is_connected():
        print("WTF")
        try:
            await vc.disconnect()
            vcc = interaction.user.voice.channel if interaction else message.author.voice.channel
            await vcc.connect()
            vc = interaction.guild.voice_client if interaction else message.guild.voice_client
        except Exception as e:
            await send_new_error_logging(bot, f"Error reconnecting to voice channel: {e}", to_discord=True)    
    
    ffmpeg_options = {
        'before_options': f'-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5 -ss {start_time}',
        'options': '-vn'
    }

    current_playing_view[gid] = view

    def safe_callback_factory():
        def inner_callback(error):
            view: SoundInfoViewBase = current_playing_view.pop(gid, None)
            if not view:
                return
            if view.message or not view.is_deleted:
                try:
                    view.is_deleted = True
                    bot.loop.create_task(view.message.delete())
                except Exception:
                    pass
            
            if isinstance(view, MusicInfoView) and view.repeat and not error:
                queue.put_nowait(view)

            nonlocal message
            if not message:
                message = interaction.message if interaction else None
                
            bot.loop.call_soon_threadsafe(
                lambda: bot.loop.create_task(
                    play_next_from_queue(interaction=interaction, message=message, reconnect_server=g))
            )
        return inner_callback
    
    gn = g.name

    try:
        vc: dc.VoiceClient
        vc.play(
            dc.FFmpegPCMAudio(source=audio_url, **ffmpeg_options, executable="./ffmpeg.exe"),
            after=safe_callback_factory()
        )
    except Exception as e:
        await send_new_error_logging(bot, f"{gn} play 播放失敗: {e}")
    
    remove_old_predownload_task(guild=g)
    asyncio.create_task(predownload_next_song(interaction=interaction, message=message))
    
async def playyt(query: Union[str, List[str]],
                 interaction: dc.Interaction = None, 
                 skip: bool = False, 
                 startm: int = 0, 
                 starts: int = 0, 
                 message: dc.Message = None, 
                 repeat: bool = False):
    check_message = await play_connection_check(interaction=interaction, message=message)
    if not check_message:
        return
    if not message and not interaction:
        message = check_message

    shuf = False
    if "-shuf" in query:
        query = query.replace("-shuf", "").strip()
        shuf = True
    if "-skip" in query:
        query = query.replace("-skip", "").strip()
        skip = True

    name = ""
    if isinstance(query, str) and "https://open.spotify.com/" in query:
        loop = asyncio.get_running_loop()
        query, name = await loop.run_in_executor(
            YTDLP_PROCESS_EXECUTOR, 
            spotify_query,
            query[query.find("https://open.spotify.com/"):].strip()
        )

    vc: dc.VoiceClient = interaction.guild.voice_client if interaction else message.guild.voice_client
    g = interaction.guild if interaction else message.guild

    if vc and vc.is_playing() and skip:
        remove_old_predownload_task(guild=g)
    
    views = await get_ytdlp_infoview(
        interaction=interaction, 
        original_message=check_message,
        query=query,
        quiet=False, 
        start_m=startm, 
        start_s=starts, 
        message=message, 
        repeat=repeat,
        list_name=name
    )
    
    queue = all_server_queue[g.id]
    if not queue.empty() and skip:
        views.reverse()
    
    for view in views:
        await add_infoview(interaction=interaction, view=view, interrupt=skip, message=message)

    predownload_allowed = queue.empty() or skip
    if predownload_allowed:
        await predownload_next_song(interaction=interaction, message=message)

    if shuf:
        await shuffle(interaction=interaction, message=message, hide_view=True, predownload=False)

    vc: dc.VoiceClient = interaction.guild.voice_client if interaction else message.guild.voice_client
    if not vc:
        return
    if not vc.is_playing():
        await play_next_from_queue(interaction=interaction, message=message)

# FIXME: what if uploader is not artist?
async def lyrics(interaction: dc.Interaction = None, 
                 message: dc.Message = None,
                 edit_original: bool = False):
    gid = message.guild.id if message else interaction.guild.id
    channel = message.channel if message else interaction.channel

    current_view: SoundInfoViewBase = current_playing_view.get(gid)
    if not current_view or not isinstance(current_view, MusicInfoView):
        await send_normal_message_embed(
            channel=channel,
            message="目前沒有播放中的歌曲喔。\nThere is no song currently playing.",
            color=dc.Color.red()
        )
        return

    loop = asyncio.get_running_loop()
    lyrics_text, song_title = await loop.run_in_executor( # FIXME: what if uploader is not artist?
        YTDLP_PROCESS_EXECUTOR, 
        fetch_lyrics,
        current_view.title,
        current_view.original_query,
        current_view.uploader,
        current_view
    )
    if not lyrics_text:
        await send_normal_message_embed(
            channel=channel,
            message="找不到歌詞喔。\nLyrics not found.",
            color=dc.Color.red()
        )
        return
    
    current_view.lyrics = lyrics_text
    await send_response_message(
        interaction=interaction,
        dc_message=message,
        edit_original=edit_original,
        embed=get_general_embed(
            title=f"{song_title}",
            message=f"{lyrics_text}",
            color=dc.Color.blue()
        )
    )

async def play_category(query: str, message: dc.Message):
    q = None
    query_lowercase = query.lower()
    if not query_lowercase.startswith("f$"):
        return
    query_lowercase = query_lowercase[2:]
    
    
    if query_lowercase.startswith("shuf"):
        await shuffle(message=message)
        return
    elif query_lowercase.startswith("view"):
        await new_view(message=message)
        return
    elif query_lowercase.startswith("queries"):
        all_views = []

        if current_playing_view.get(message.guild.id):
            all_views.append(current_playing_view[message.guild.id])
            
        queue = all_server_queue[message.guild.id]
        if not queue.empty():
            all_views += [v for v in queue._queue]

        if not all_views:
            return
        queries = [v.original_query for v in all_views if isinstance(v, MusicInfoView)]
        await message.channel.send(file=dc.File(io.StringIO("\n".join(queries)), filename="queries.txt"))
        return
    elif query_lowercase.startswith("lyrics"):
        await lyrics(message=message)
        return
    elif query_lowercase.startswith("j"):
        await join(message=message)
        return
    elif query_lowercase.startswith("l"):
        await leave(message=message)
        return
    
    if query_lowercase.startswith("p "):
        q = query[4:]
        r = False
    elif query_lowercase.startswith("pr "):
        q = query[5:]
        r = True
    elif query_lowercase.startswith("pfm "):
        f = query[6:]
        await play_radio(frequency=f, message=message)
        return
    
    
    SPECIAL_PLAYLISTS = {
        "Robin": [
            "在銀河中孤獨搖擺 Hoyomix",
            "使一顆心免於哀傷 Hoyomix",
            "希望有羽毛和翅膀 Hoyomix",
            "若我不曾見過太陽 Hoyomix"
        ],
        "Mondstadt": [
            "The Wind and The Star Traveler (Full Version) | Genshin Impact",
            "City of Winds and Idylls Disc 1 Genshin Impact",
            "City of Winds and Idylls Disc 2 Genshin Impact",
            "City of Winds and Idylls Disc 3 Genshin Impact",
        ],
        "Liyue": [
            "Jade Moon Upon a Sea of Clouds Disc 1 Genshin Impact",
            "Jade Moon Upon a Sea of Clouds Disc 2 Genshin Impact",
            "Jade Moon Upon a Sea of Clouds Disc 3 Genshin Impact",
            "Jadeite Redolence Disc 1 Genshin Impact",
            "Jadeite Redolence Disc 2 Genshin Impact",
        ],
        "Sumeru": [
            "Forest of Jnana and Vidya Disc 1 Genshin Impact",
            "Forest of Jnana and Vidya Disc 2 Genshin Impact",
            "Forest of Jnana and Vidya Disc 3 Genshin Impact",
            "Forest of Jnana and Vidya Disc 4 Genshin Impact",
            "The Unfathomable Sand Dunes Disc 1 Genshin Impact",
            "The Unfathomable Sand Dunes Disc 2 Genshin Impact",
            "The Unfathomable Sand Dunes Disc 3 Genshin Impact",
        ],
        "Fontain": [
            "Fountain of Belleau Disc 1 Genshin Impact",
            "Fountain of Belleau Disc 2 Genshin Impact",
            "Fountain of Belleau Disc 3 Genshin Impact",
            "Fountain of Belleau Disc 4 Genshin Impact",
            "Pelagic Primaevality Disc 1 Genshin Impact",
            "Pelagic Primaevality Disc 2 Genshin Impact",
            "Pelagic Primaevality Disc 3 Genshin Impact",
        ],
        "Natlan": [
            "Land of Tleyaoyotl Disc 1 Genshin Impact",
            "Land of Tleyaoyotl Disc 2 Genshin Impact",
            "Land of Tleyaoyotl Disc 3 Genshin Impact"
        ]
    }
    for name, playlist in SPECIAL_PLAYLISTS.items():
        c = f"p{name}".lower()
        if not query_lowercase.startswith(c):
            continue
        q = playlist
        r = True
        break

    if q:
        await playyt(query=q, message=message, repeat=r)
        return

async def play_radio(frequency: str, message: dc.Message):
    check_message = await play_connection_check(message=message)
    if not check_message:
        return
    if not message:
        message = check_message

    FM_RADIOS: List[Fm_Radio] = [
        Fm_Radio(
            frequency="90.3", 
            name="好事903電台", 
            url="http://www.bestradio.com.tw/", 
            fetch_required=True, 
            code="RA000010"
        ),
        Fm_Radio(
            frequency="93.5", 
            name="好事935電台", 
            url="http://www.bestradio.com.tw/", 
            fetch_required=True, 
            code="RA000011"
        ),
        Fm_Radio(
            frequency="94.3", 
            name="警廣臺北94.3", 
            url="https://stream.pbs.gov.tw/live/TPS/chunklist_w1934141484.m3u8", 
            fetch_required=False
        ),
        Fm_Radio(
            frequency="98.3",
            name="好事983電台",
            url="http://www.bestradio.com.tw/",
            fetch_required=True,
            code="RA000012"
        ),
        Fm_Radio(
            frequency="98.9",
            name="好事989電台",
            url="http://www.bestradio.com.tw/",
            fetch_required=True,
            code="RA000013"
        ),
        Fm_Radio(
            frequency="100.7",
            name="ICRT",
            url="https://stream.rcs.revma.com/nkdfurztxp3vv",
            fetch_required=True
        )
    ]
    all_frequencies = [f.frequency for f in FM_RADIOS]
    if frequency not in all_frequencies:
        await message.channel.send(
            "> 此電台頻率還未被收錄，請洽HiHiYoyo606 | This radio code has not been recorded, please contact HiHiYoyo606."
            )
        return
    
    radio: Fm_Radio = [r for r in FM_RADIOS if r.frequency == frequency][0]
    view = RadioInfoView(radio=radio, guild_id=message.guild.id)
    await add_infoview(view=view, message=message, interrupt=False)
    await play_next_from_queue(message=message)

    return

if __name__ == "__main__":
    pass