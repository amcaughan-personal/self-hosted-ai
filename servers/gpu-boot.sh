# shellcheck shell=bash
# What a rented GPU machine runs when it first starts, as root. gpu.sh sends it, with vllm.sh
# already saved as /opt/vllm.sh. Its output is in /var/log/cloud-init-output.log.

# First, so that it runs whatever goes wrong below: delete the machine once the model has done no
# work for 30 minutes, or never came up. Shutting down deletes it (see the launch template).
cat >/opt/stop-when-idle.sh <<'IDLE'
#!/bin/bash
last=none
while sleep 60; do
  tokens=$(curl -s --max-time 10 http://localhost:8000/metrics | grep -E '^vllm:(prompt|generation)_tokens_total')
  if [ "$tokens" != "$last" ]; then
    last=$tokens
    SECONDS=0
  elif [ "$SECONDS" -ge 1800 ]; then
    shutdown -h now
  fi
done
IDLE
systemd-run --unit=stop-when-idle bash /opt/stop-when-idle.sh

# The image is made for ECS clusters; this machine isn't in one.
systemctl mask --now ecs

# Session Manager's agent: the only way in.
dnf install -y amazon-ssm-agent
systemctl enable --now amazon-ssm-agent

bash /opt/vllm.sh up
