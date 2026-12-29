# syntax=docker/dockerfile:1

# ==========================================
# Stage 1: Builder (cai dependencies bang uv)
# ==========================================
FROM python:3.12-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /code

# Chi nap pyproject.toml + uv.lock de tan dung Docker layer cache khi sua code trong src/
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev

# ==========================================
# Stage 2: Runtime (sieu gon, khong chua uv/dev deps)
# ==========================================
FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Ho_Chi_Minh \
    HF_HOME=/root/.cache/huggingface \
    PATH="/code/.venv/bin:$PATH"

RUN apt-get update && \
    apt-get install -y --no-install-recommends tzdata && \
    ln -snf /usr/share/zoneinfo/Asia/Ho_Chi_Minh /etc/localtime && \
    echo "Asia/Ho_Chi_Minh" > /etc/timezone && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /code

# Chep moi truong ao da cai san va bien dich bytecode tu builder
COPY --from=builder /code/.venv /code/.venv

# Chi chep ma nguon ung dung
COPY src /code/src

EXPOSE 8000

CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
