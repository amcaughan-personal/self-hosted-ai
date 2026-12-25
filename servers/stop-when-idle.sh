#!/bin/bash
# Deletes a rented machine that isn't being used, by shutting it down (see the launch template).
# ec2-boot.sh starts it before anything else, so that it works whatever goes wrong after that.
#
# Once the model answers: after 30 minutes without work. Until then: after 30 in which nothing
# happened on the machine, or 90 altogether. It looks once a minute.
server=http://localhost:8000
root=${ROOT:-} # only for tests, like CONSOLE

doing() { # bytes received, blocks read and written, and hundredths of a second spent computing
  cat "$root"/sys/class/net/*/statistics/rx_bytes | awk '{ n += $1 } END { printf "%.0f\n", n }'
  awk '{ n += $6 + $10 } END { printf "%.0f\n", n }' "$root/proc/diskstats"
  awk '/^cpu / { printf "%.0f\n", $2 + $3 + $4 }' "$root/proc/stat"
}

# In a container, that's not where to look (pod-boot.sh).
# shellcheck source=/dev/null
[ -z "${DOING:-}" ] || . "$DOING"

say() { # what `ai start` shows while it waits
  [ -e "$root/opt/started" ] || echo "stage: $*" >>"${CONSOLE:-/dev/console}"
}

ready="" work="" idle=0 waited=0
mapfile -t was < <(doing)
while sleep 60; do
  idle=$((idle + 1))
  if [ -z "$ready" ] && curl -sf --max-time 10 -o /dev/null "$server/health"; then
    ready=yes idle=0
  elif [ -n "$ready" ]; then
    # Tokens for a model that writes, finished requests for one that makes something else.
    metrics=$(curl -s --max-time 10 "$server/metrics")
    now=$(grep -E '^[a-z_]+:(prompt_tokens|generation_tokens|requests_success)_total' <<<"$metrics")
    # Or it's in the middle of something: a video can take longer than 30 minutes.
    if [ "$now" != "$work" ] || grep -qE '^[a-z_]+:num_requests_(running|waiting).*} [1-9]' <<<"$metrics"; then
      work=$now idle=0
    fi
  else
    waited=$((waited + 1))
    mapfile -t now < <(doing)
    # In a minute: 60 MB, or half a processor.
    if ((now[0] - was[0] > 60000000 || now[1] - was[1] > 120000 || now[2] - was[2] > 3000)); then
      ((idle < 6)) || say "it's working again"
      idle=0
    elif [ "$idle" = 5 ]; then
      say "nothing has happened for 5 minutes, so it may be stuck. After 30, it's deleted"
    fi
    was=("${now[@]}")
  fi
  if [ "$idle" -ge 30 ] || { [ -z "$ready" ] && [ "$waited" -ge 90 ]; }; then
    shutdown -h now
  fi
done
