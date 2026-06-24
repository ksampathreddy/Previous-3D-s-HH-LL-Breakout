# Portable image for the strategy visualizer — runs on Render, Railway, or Fly.io.
# It serves visualizer.html + the /api endpoints and talks to *hosted* QuestDB
# over HTTP (configure via the QUESTDB_* env vars below).
FROM python:3.12-slim

WORKDIR /app

# Install deps first for layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App source + the daily reference CSVs (the 1m data lives in QuestDB, not here).
COPY . .

# Headless: never try to open a desktop browser inside the container.
ENV HEADLESS=1
# Default port; PaaS hosts override this with their own $PORT.
ENV PORT=8000

EXPOSE 8000

# QUESTDB_URL / QUESTDB_USER / QUESTDB_PASSWORD are supplied as deploy-time env
# vars (do NOT bake secrets into the image).
CMD ["python", "visualize.py"]
