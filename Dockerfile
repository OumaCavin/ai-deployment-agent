# The image of the deployment agent itself.
#
# The agent is a Python package, so the build stage turns the repository into
# a wheel and the runtime stage installs that wheel with its dependencies and
# nothing else. The image runs the portal, which is the same orchestrator the
# command line uses.
FROM python:3.11-slim AS build

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /src

COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m pip install --upgrade pip setuptools wheel \
 && pip wheel --wheel-dir /wheels .

FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

RUN useradd --create-home --uid 1000 app

WORKDIR /app

COPY --from=build /wheels /wheels

RUN pip install --no-index --find-links=/wheels ai-deployment-agent \
 && rm -rf /wheels

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/api/health', timeout=4)" || exit 1

CMD ["deploy-agent", "serve", "--host", "0.0.0.0", "--port", "8000"]
