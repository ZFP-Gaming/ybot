FROM python:3.11-slim

# ffmpeg is required at runtime by discord.FFmpegPCMAudio (voice playback)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Non-root user that can write relative files (downloads, generated images)
RUN useradd --create-home --uid 1000 ybot

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=ybot:ybot . .

RUN chown ybot:ybot /app

USER ybot

# Build-time smoke check: real startup up to cog/command registration.
# No network (--network=none), placeholder creds only for this RUN
# (praw_check_for_updates=false disables praw's PyPI check),
# never calls bot.start or Discord.
RUN --network=none \
    DISCORD_TOKEN=check \
    BOT_PREFIX=y \
    REDDIT_ID=check \
    REDDIT_SECRET=check \
    praw_check_for_updates=false \
    python bot.py --check

CMD ["python", "bot.py"]
