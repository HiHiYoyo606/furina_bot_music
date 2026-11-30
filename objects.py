import asyncio
import discord as dc
import os
import lyricsgenius
from dotenv import load_dotenv
from discord.ext import commands
from collections import defaultdict
from discord.ui import View

load_dotenv()
DISCORD_BOT_API_KEY = os.getenv("DISCORD_BOT_API_KEY")
LOGGING_CHANNEL_ID = int(os.getenv("LOGGING_CHANNEL_ID")) # Log sending channel
GEMINI_VERSION = os.getenv("GEMINI_VERSION")
SPOTIFY_CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID")
SPOTIFY_CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET")
GENIUS_API_TOKEN = os.getenv("GENIUS_API_TOKEN")
OLLAMA_URL = os.getenv("OLLAMA_URL")
MODEL_NAME = os.getenv("MODEL_NAME")

with open("version.txt", "r") as f:
    VERSION = f.read().strip()

developers_id = [
    802714733219414047,
    985858138542600212,
]

def set_bot():
    intents = dc.Intents.default()
    intents.message_content = True  
    intents.members = True 
    bot = commands.Bot(command_prefix=None, intents=intents)
    return bot

def set_genius_client():
    genius_client = lyricsgenius.Genius(GENIUS_API_TOKEN)
    return genius_client

bot = set_bot()
genius = set_genius_client()
all_server_queue = defaultdict(asyncio.Queue) # MusicInfoView
expected_disconnect = defaultdict(lambda: False) # Guild ID -> bool
current_playing_view: dict[int, View] = defaultdict(lambda: None) # Guild ID -> SoundInfoViewBase
current_predownload_task: dict[int, asyncio.Task] = defaultdict(lambda: None)


if __name__ == "__main__":
    pass