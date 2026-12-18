FROM node:20-slim AS ui-builder
WORKDIR /app/ui
COPY ui/package*.json ./
RUN npm ci
COPY ui/ ./
RUN npm run build

FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY bot/ ./bot/
COPY server/ ./server/
COPY scripts/ ./scripts/
COPY benchmarks/ ./benchmarks/
COPY --from=ui-builder /app/ui/dist ./ui/dist

EXPOSE 8787
CMD ["uvicorn", "server.dashboard:app", "--host", "0.0.0.0", "--port", "8787", "--no-access-log"]
