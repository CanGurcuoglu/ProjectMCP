FROM python:3.12-slim

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY erp_mcp/ ./erp_mcp/

RUN useradd --create-home appuser
USER appuser

EXPOSE 8000 8001

CMD ["python", "-m", "erp_mcp.server"]
