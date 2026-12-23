# shellcheck shell=bash disable=SC2154
# What a rented GPU machine runs when it first starts, as root. `ai ec2` sends it, after setting
# $model and $bucket and saving vllm.sh and serving.sh (from `ai serving`) in /opt. Its output is in
# /var/log/cloud-init-output.log.

# First, so that it runs whatever goes wrong below: delete the machine once the model has done no
# work for 30 minutes, or never came up. Shutting down deletes it (see the launch template).
cat >/opt/stop-when-idle.sh <<'IDLE'
#!/bin/bash
last=none
while sleep 60; do
  # Tokens for a model that writes, finished requests for one that makes pictures.
  metrics=$(curl -s --max-time 10 http://localhost:8000/metrics)
  work=$(grep -E '^vllm(:(prompt|generation)_tokens|_omni:requests_success)_total' <<<"$metrics")
  # Or it's in the middle of something: a video can take longer than 30 minutes.
  if [ "$work" != "$last" ] || grep -qE '^vllm(_omni)?:num_requests_running.*} [1-9]' <<<"$metrics"; then
    last=$work
    SECONDS=0
  elif [ "$SECONDS" -ge 1800 ]; then
    shutdown -h now
  fi
done
IDLE
systemd-run --unit=stop-when-idle bash /opt/stop-when-idle.sh

# Use the machine's own drive, which comes free with it, as extra memory. A model that's bigger than the
# GPU keeps the parts it isn't using in memory, and may not fit there either.
drive=$(lsblk -dpno NAME,MODEL | awk '/Instance Storage/ { print $1; exit }')
[ -z "$drive" ] || { mkswap "$drive" && swapon "$drive"; }
sysctl -w vm.page-cluster=8 # read it back in bigger pieces, which is faster

# The image is made for ECS clusters; this machine isn't in one.
systemctl mask --now ecs

# Session Manager's agent: the only way in.
dnf install -y amazon-ssm-agent awscli-2
systemctl enable --now amazon-ssm-agent

# The "stage:" lines are what `ai ec2` shows while it waits.
# Our saved copy of the model, if there is one; otherwise vllm.sh downloads the original.
if aws s3 ls "s3://$bucket/$model/SAVED.json"; then
  echo "stage: copying the model from our bucket"
  aws configure set default.s3.max_concurrent_requests 40
  aws s3 sync --only-show-errors "s3://$bucket/$model" /opt/model && export MODEL_DIR=/opt/model
fi
echo "stage: downloading the server$([ -n "${MODEL_DIR:-}" ] || echo " and the model"), then loading the model"
export SERVING=/opt/serving.sh
if bash /opt/vllm.sh up "$model"; then echo "stage: model ready"; else echo "stage: FAILED to start the model"; fi
