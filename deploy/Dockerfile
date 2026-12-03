# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend-builder
WORKDIR /src/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    SERVER_MODE=runtime \
    DATA_DIR=/data \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000

WORKDIR /app
COPY backend/requirements-server.txt /app/backend/requirements-server.txt
RUN pip install --no-cache-dir -r /app/backend/requirements-server.txt

COPY backend/app /app/backend/app
COPY --from=frontend-builder /src/frontend/dist /app/frontend/dist

RUN mkdir -p /data
EXPOSE 8000

WORKDIR /app/backend
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
