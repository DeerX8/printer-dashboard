FROM python:3.12-slim

WORKDIR /app

# Install dependencies first for better layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

ENV FLEET_DB_URL=sqlite+aiosqlite:////app/data/fleet.db \
    FLEET_CONFIG=/app/config.yaml \
    GO2RTC_API=http://go2rtc:1984/go2rtc/api

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
