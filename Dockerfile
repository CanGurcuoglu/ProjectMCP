FROM node:22-slim AS frontend-builder

WORKDIR /frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt requirements-agent.txt ./
RUN pip install --no-cache-dir -r requirements-agent.txt

COPY erp_mcp/ ./erp_mcp/
COPY agent/ ./agent/
COPY docs/policies/ ./docs/policies/
COPY --from=frontend-builder /frontend/dist ./frontend/dist

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000 8001

CMD ["python", "-m", "erp_mcp.server"]
