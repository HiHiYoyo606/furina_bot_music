from objects import *
from views_and_musicfuncs import *
from discord.app_commands import describe, guild_only

@bot.tree.command(name="playyt", description="用Youtube播放一首歌曲 | Play a song with Youtube.")
@guild_only()
@describe(query="關鍵字 | Keyword.")
@describe(skip="是否插播(預設否) | Whether to interrupt current song (default False).")
@describe(startm="開始播放的分鐘數(預設0) | The number of minutes to start playing (default 0).")
@describe(starts="開始播放的秒數(預設0) | The number of seconds to start playing (default 0).")
@describe(repeat="是否重複播放(預設否) | Whether to repeat the song (default False).")
async def slash_playyt(interaction: dc.Interaction, query: str, skip: bool = False, startm: int = 0, starts: int = 0, repeat: bool = False):
    await playyt(interaction=interaction, query=query, skip=skip, startm=startm, starts=starts, repeat=repeat)

@bot.tree.command(name="leave", description="讓機器人離開語音頻道 | Make the bot leave the voice channel.")
@guild_only()
async def slash_leave(interaction: dc.Interaction):
    await leave(interaction=interaction)

@bot.tree.command(name="join", description="讓機器人加入語音頻道 | Make the bot join the voice channel.")
@guild_only()
async def slash_join(interaction: dc.Interaction):
    await join(interaction=interaction)

@bot.tree.command(name="lyrics", description="顯示目前播放歌曲的歌詞 | Show the lyrics of the currently playing song.")
@guild_only()
async def slash_lyrics(interaction: dc.Interaction):
    await lyrics(interaction=interaction)

if __name__ == "__main__":
    pass