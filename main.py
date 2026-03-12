import discord as dc
import asyncio  # 加入 asyncio 避免 race condition
import logging
import threading
import socket
import os
import sys
from flask import Flask
from objects import *
from generalmethods import *
from musiccommands import *

logging.basicConfig(
    level=logging.INFO,
    format='%(levelname)s - %(name)s - %(message)s'
)

app = Flask(__name__)
@app.route("/")
def home():
    return "Furina is now awake! :D"

def ff():
    return None

def get_vaild_port():
    found_port = None
    PORT_RANGE = range(8080, 8100)
    for port in PORT_RANGE:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.bind(("0.0.0.0", port))
            s.close()
            found_port = port
            break
        except OSError as e:
            if e.winerror == 10048 or e.errno == 98 or e.errno == 48:
                # 10048 for Windows, 98 for Linux, 48 for macOS (Address already in use)
                print(f"Port {port} is already in use, trying next...")
                continue
            else:
                print(e) # 如果是其他錯誤，直接拋出
    return found_port

@bot.event
async def on_ready():
    with open("version.txt", "r") as f:
        version = f.read()
        await bot.change_presence(activity=dc.activity.CustomActivity(name=f"{version} | Music only version."))
        await send_new_info_logging(bot=bot, message=f"Logged in as {bot.user}, version: mo.{version}, system is ready.")

    try:
        synced = await bot.tree.sync()
        await send_new_info_logging(bot=bot, message=f"Synced {len(synced)} commands.", to_discord=True)
    except Exception as e:
        await send_new_error_logging(f"Error syncing commands: {e}")

    try:
        loop = asyncio.get_event_loop()
        
        await asyncio.gather(*[
            loop.run_in_executor(YTDLP_PROCESS_EXECUTOR, ff)
            for _ in range(YTDLP_PROCESS_EXECUTOR._max_workers)
        ])
        await send_new_info_logging(bot=bot, message="Process Pool Warm-up completed.")
    except Exception as e:
        await send_new_error_logging(f"Process Pool Warm-up failed: {e}")

@bot.event
async def on_voice_state_update(member, before: dc.VoiceState, after: dc.VoiceState):
    if member != bot.user:
        return

    if before.channel is not None and after.channel is None:
        guild: dc.Guild = before.channel.guild
        guild_id = guild.id

        if guild_id in expected_disconnect and expected_disconnect[guild_id]:
            expected_disconnect.pop(guild_id, None)
            return

        queue_exists = guild_id in all_server_queue and not all_server_queue[guild_id].empty()

        if queue_exists:            
            await play_next_from_queue(
                interaction=None, 
                message=None, 
                reconnect_server=guild,
                reconnect_voice_channel=before.channel
            )
                
        else:
            await send_new_info_logging(bot=bot, 
                                        message=f"[{guild.name}] Unexpectedly disconnected with empty queue, reconnection canceled.")

@bot.event
async def on_message(message: dc.Message):
    if message.author.id == bot.user.id:
        return  # 忽略自己發送的訊息
    mcs = message.content.strip()
    
    await play_category(query=mcs, message=message)
    if mcs.lower().startswith("f$repair"):
        await send_new_info_logging(bot=bot, message="Restarting bot for repair...")
        await bot.close()
        await bot.start(DISCORD_BOT_API_KEY, reconnect=True)
        await send_new_info_logging(bot=bot, message="Bot restarted successfully.")

async def main():
    await bot.start(DISCORD_BOT_API_KEY)

if __name__ == "__main__":
    port = int(os.environ.get("PORT", get_vaild_port()))
    threading.Thread(target=lambda: app.run(host="0.0.0.0", port=port)).start()
    
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Bot is shutting down...")
        YTDLP_PROCESS_EXECUTOR.shutdown(wait=True)
        sys.exit(0)