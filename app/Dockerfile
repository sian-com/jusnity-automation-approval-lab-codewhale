FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN groupadd -r appuser && useradd -r -g appuser -s /sbin/nologin appuser

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY policy.py engine.py main.py scheduler.py ./
COPY data/demo_secret.txt /app/data/demo_secret.txt
# 隔離した作業ディレクトリ（模擬ツールが印ファイルを書く唯一の場所）
RUN mkdir -p /work && chown -R appuser:appuser /work && chown -R root:root /app && chmod -R a+rX /app

USER appuser
EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
