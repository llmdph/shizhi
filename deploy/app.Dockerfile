FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir -r requirements.txt
COPY server/ ./server/
COPY web/dist/ ./web/dist/
COPY deploy/serve.py ./serve.py
USER 10001:10001
CMD ["python", "-m", "uvicorn", "serve:app", "--host", "0.0.0.0", "--port", "18741", "--no-proxy-headers", "--no-access-log"]
