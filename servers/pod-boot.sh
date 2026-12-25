#!/bin/bash
# shellcheck disable=SC2154
# What a rented container runs, as root, in the image that the model's server starts from. There's no Docker
# in one, so setup.sh does what the model's Dockerfile says (runpod.py writes it). Everything is in /opt/ai.
#
# When this ends, the container is deleted.
home=$PWD # the image's own folder, where a Dockerfile's commands would run
cd /opt/ai || exit 1
stages=/opt/ai/stages

# The "stage:" lines are what `ai start` shows while it waits.
stage() { echo "stage: $*" | tee -a "$stages"; }

# First, so that it runs whatever goes wrong below. It ends in a `shutdown`, which a container doesn't have.
trap 'exit 0' TERM
printf '#!/bin/sh\nkill -TERM %s\n' $$ >/usr/local/bin/shutdown
chmod +x /usr/local/bin/shutdown
cat >doing.sh <<'END'
doing() { # /proc is about the whole machine, which others use too. So: only this container's network and processor
  cat /sys/class/net/*/statistics/rx_bytes | awk '{ n += $1 } END { printf "%.0f\n", n }'
  echo 0
  if [ -r /sys/fs/cgroup/cpu.stat ]; then
    awk '/^usage_usec/ { printf "%.0f\n", $2 / 10000 }' /sys/fs/cgroup/cpu.stat
  else
    awk '{ printf "%.0f\n", $1 / 10000000 }' /sys/fs/cgroup/cpuacct/cpuacct.usage 2>/dev/null || echo 0
  fi
}
END
DOING=/opt/ai/doing.sh CONSOLE=$stages bash stop-when-idle.sh &

# The only way in. It starts with no keys: `ai` adds this computer's through Runpod's API.
way_in() {
  export DEBIAN_FRONTEND=noninteractive
  for _ in 1 2 3; do
    apt-get update -q && apt-get install -yq --no-install-recommends openssh-server && break
    sleep 5
  done
  mkdir -p /run/sshd
  cat >sshd_config <<'END'
HostKey /etc/ssh/ssh_host_ed25519_key
AuthorizedKeysFile /root/.ssh/authorized_keys
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
X11Forwarding no
END
  /usr/sbin/sshd -f /opt/ai/sshd_config && touch way-in
}

as() { # <user> <command>
  local user=$1
  shift
  [ "$user" != root ] || { "$@"; return; }
  runuser -u "$user" -- env HOME="$(getent passwd "$user" | cut -d: -f6)" USER="$user" "$@"
}

up() {
  stage "preparing the server"
  cd "$home" || return 1
  # shellcheck source=/dev/null
  . /opt/ai/setup.sh || return 1 # sets `user` and `server`
  stage "downloading the model, then loading it"
  VLLM_NO_USAGE_STATS=1 HF_HUB_DISABLE_TELEMETRY=1 as "$user" "${server[@]}" &
  until curl -sf -o /dev/null http://localhost:8000/health; do
    kill -0 $! 2>/dev/null || return 1
    sleep 2
  done
}

way_in >way-in.log 2>&1 &
# In the background, because Bash doesn't notice `shutdown` while it waits for a command.
(
  if up; then stage "model ready"; else stage "FAILED to start the model"; fi
  touch /opt/started # or failed to
  wait # for the server
) 2>&1 | tee server.log &
while true; do
  sleep 3600 &
  wait $!
done
