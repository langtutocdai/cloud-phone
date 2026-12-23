FROM python:3.11-slim

WORKDIR /app

# Install android-tools-adb for real Linux worker mode (SCRCPY_BACKEND=adb)
RUN apt-get update && apt-get install -y --no-install-recommends android-tools-adb curl \
    && rm -rf /var/lib/apt/lists/*

COPY gateway/requirements.txt /app/gateway/requirements.txt
RUN pip install --no-cache-dir -r /app/gateway/requirements.txt

COPY gateway /app/gateway

EXPOSE 8080

CMD ["uvicorn", "--factory", "gateway.main:create_app", "--host", "0.0.0.0", "--port", "8080"]
