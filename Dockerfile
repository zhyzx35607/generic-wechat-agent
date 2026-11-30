FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    G4W_WORKSPACE_ROOT=/var/lib/g4w \
    G4W_STATE_DIR=/var/lib/g4w/state

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY G4W/ G4W/
RUN pip install --no-cache-dir --default-timeout=120 setuptools fastapi "uvicorn[standard]>=0.30" requests numpy \
    && pip install --no-cache-dir --no-build-isolation --no-deps . \
    && useradd --create-home --uid 10001 g4w \
    && install -d -o g4w -g g4w /var/lib/g4w/state
USER g4w
EXPOSE 8765
CMD ["python", "-m", "G4W", "web", "--host", "0.0.0.0", "--port", "8765"]
