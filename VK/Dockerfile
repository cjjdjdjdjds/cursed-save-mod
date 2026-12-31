FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd -m -u 1000 vkuser \
    && mkdir -p /app/data \
    && chown -R vkuser:vkuser /app
USER vkuser

ENV VK_DATA_FILE=/app/data/data.json

CMD ["python", "main.py"]
