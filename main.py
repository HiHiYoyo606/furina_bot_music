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
from importlib import util

if util.find_spec("llm") is not None:
    from llm.llm import llm_response_handler 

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
            s.bind(("127.0.0.1", port))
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

    if message.mentions and bot.user in message.mentions and util.find_spec("llm") is not None: 
        """
        Only available for llm-extension version.
        """
        prompt = message.content.replace(f"<@{bot.user.id}>", "").strip()

        # 【新增】檢查使用者有沒有上傳附件檔案
        file_content = ""
        if message.attachments:
            for attachment in message.attachments:
                # 限制只讀取常見的文字或程式碼檔案格式
                allowed_extensions = (
                    ".txt", ".py", ".cpp", ".h", ".md", 
                    ".json", ".js", ".log", ".csv", ".html", 
                    ".css", ".java", ".c", ".sh", ".bat", 
                    ".ini", ".conf", ".yml", ".yaml", ".xml", 
                    ".tex", ".cs", ".r", ".go", ".rs", 
                    ".php", ".pl", ".swift", ".kt", ".lua", 
                    ".sql", ".ts"
                )
                if attachment.filename.lower().endswith(allowed_extensions):
                    try:
                        # 限制檔案大小，避免太大爆 Token（例如限制小於 100 KB）
                        if attachment.size > 100 * 1024:
                            file_content += f"\n\n[系統警告: 檔案 {attachment.filename} 太大，已略過]"
                            continue

                        file_bytes = await attachment.read()
                        text_data = file_bytes.decode("utf-8", errors="ignore")
                        
                        # 【防護罩】字元數硬截斷，最多取前 5000 字
                        MAX_FILE_CHARS = 5000
                        if len(text_data) > MAX_FILE_CHARS:
                            text_data = text_data[:MAX_FILE_CHARS] + "\n\n[系統警告: 檔案過長，已自動截斷前 5000 字]"

                        file_content += f"\n\n--- 附件內容 [{attachment.filename}] ---\n{text_data}"
                    except Exception as e:
                        file_content += f"\n[系統提示: 讀取附件 {attachment.filename} 失敗: {e}]"

        # 將使用者輸入的文字與附件內容結合
        full_prompt = f"{prompt}{file_content}".strip()

        if not full_prompt:
            await message.channel.send("不建議叫我然後不說話，也不給檔案")
            return

        # 傳入組合好的完整 prompt 給你的 LLM 處理器
        await llm_response_handler(full_prompt, message)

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