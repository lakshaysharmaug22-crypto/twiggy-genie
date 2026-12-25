# The whole site in one image: the web app is built with Node, then the Python app serves it.
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web ./
COPY evals/results /evals/results
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
WORKDIR /site
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project
ENV PATH="/site/.venv/bin:$PATH"
COPY app app
COPY data data
COPY --from=web /web/dist web/dist
EXPOSE 8000
# The seed creates the tables and loads the restaurants. It is safe to run on every start.
CMD ["sh", "-c", "python -m app.seed && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
