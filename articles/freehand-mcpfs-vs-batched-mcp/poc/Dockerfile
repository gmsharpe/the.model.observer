# Hardened non-root local Docker / WSL2 sandbox image for FreeHand + openai/mcpfs
FROM python:3.12-slim

# Create unprivileged UID 1000 user & isolated directories
RUN groupadd -g 1000 sandbox && useradd -m -u 1000 -g sandbox -s /bin/bash sandbox \
    && mkdir -p /app /workspace /mcpfs \
    && chown -R sandbox:sandbox /workspace

WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY app/ /app/app/

# Enforce non-root execution; pair at runtime with:
#   docker run --rm --read-only --tmpfs /tmp:rw,noexec,nosuid,size=128m \
#     --cap-drop=ALL --security-opt=no-new-privileges:true --network=none \
#     --memory=1g --cpus=1 -v "${PWD}/workspace:/workspace:rw" freehand-mcpfs-sandbox
USER 1000:1000
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MCP_POLICY_GATEWAY=strict_deny_destructive

ENTRYPOINT ["python3", "/app/app/run_benchmark.py"]
CMD ["--mode", "replay"]
