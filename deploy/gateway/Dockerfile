FROM python:3.12-slim

WORKDIR /app

COPY pyproject.toml ./
COPY arkon_gateway ./arkon_gateway
COPY examples ./examples

RUN pip install --no-cache-dir . \
    && mkdir -p /opt/arkon \
    && cp examples/echo_server.py /opt/arkon/echo_server.py

ENV ARKON_GATEWAY_DB=/data/gateway.db \
    ARKON_GATEWAY_AUDIT_DB=/data/audit.db \
    ARKON_GATEWAY_KEYFILE=/data/master.key

EXPOSE 9200

CMD ["uvicorn", "arkon_gateway.main:app", "--host", "0.0.0.0", "--port", "9200"]
