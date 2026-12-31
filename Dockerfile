FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Непривилегированный пользователь + каталог для data.json
RUN useradd -m -u 1000 saveuser \
    && mkdir -p /app/data \
    && chown -R saveuser:saveuser /app
USER saveuser

ENV DATA_FILE=/app/data/data.json

CMD ["python", "main.py"]
