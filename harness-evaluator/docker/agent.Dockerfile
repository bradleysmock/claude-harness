# Agent image: pinned Claude Code CLI plus the harness's Python dependencies,
# pre-installed so a run never needs package-registry access (FR-1).
FROM node:22-bookworm-slim

ARG CLAUDE_CODE_VERSION
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3 python3-venv git ca-certificates ripgrep \
 && rm -rf /var/lib/apt/lists/*
RUN npm install -g "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" && npm cache clean --force

# Concatenated requirements.txt of every plugin in the revision (may be empty).
# Plugins that bootstrap `<plugin>/.venv` find it symlinked to this venv.
COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /opt/harness-venv \
 && /opt/harness-venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

# uid 1000 is the image's `node` user; runs use --user 1000:1000.
WORKDIR /work
