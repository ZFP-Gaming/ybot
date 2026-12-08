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

CMD ["python", "bot.py"]
