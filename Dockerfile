# Production image
# Created On 6 November 2026

FROM python:3.13-slim AS build
WORKDIR /src
COPY requirements.lock pyproject.toml README.md LICENSE ./
RUN python -m venv /venv && /venv/bin/pip install --no-cache-dir --require-hashes -r requirements.lock
COPY smartcds ./smartcds
RUN /venv/bin/pip install --no-cache-dir --no-deps .

FROM python:3.13-slim
# production refuses to start with unsafe or missing settings; see .env.example.
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/venv/bin:$PATH \
    ENVIRONMENT=production HOST=0.0.0.0 PORT=8000 METRICS_PORT=9090
COPY --from=build /venv /venv
RUN useradd --system --uid 10001 app
USER 10001
EXPOSE 8000 9090
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/livez')"
CMD ["smartcds"]
