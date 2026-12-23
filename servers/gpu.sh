#!/usr/bin/env bash
# The `gpu` backend: a rented AWS machine with a GPU, serving one model with vllm.sh.
# It has no open ports; a tunnel makes it http://localhost:8000 here.
#
#   servers/gpu.sh up <model> [--hours <n>] [-- <agent>...]
#                                      rent one for at most n hours (default 4) and connect. With an
#                                      agent, start it on the model, in this folder, once it's ready:
#                                      servers/gpu.sh up qwen3.8-27b -- opencode
#   servers/gpu.sh connect [-- <agent>...]    connect again to the one that's running
#   servers/gpu.sh extend <n>          n more hours, up to 12 from now
#   servers/gpu.sh status              is one running, and until when?
#   servers/gpu.sh shell               a terminal on the machine
#   servers/gpu.sh down                delete it now
#
# models.yaml says what each model needs; this picks the cheapest machine that has it, and says what
# it costs. A model that makes pictures: ... up z-image-turbo -- image "a red fox"
#
# It's deleted at the deadline, or after 30 minutes without use, even if this computer is off.
set -euo pipefail
shopt -s inherit_errexit # stop on errors inside $(...) too

export AWS_REGION=us-east-2 AWS_PAGER=""
name=self-hosted-ai-gpu # its launch template, tag and role; the timer and its role add -stop
max_hours=12
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=servers/timer.sh
. "$here/timer.sh"

fail() {
  echo "gpu.sh: $*" >&2
  exit 1
}

usage() {
  sed -n '2,18s/^# \{0,1\}//p' "$0"
  exit 2
}

# The machines to choose from, cheapest first: type, GPU memory and memory in GB, cents an hour.
machines="\
g6.xlarge    24  16   80
g6e.xlarge   48  32  186
g6e.2xlarge  48  64  224"

machine_for() { # <GPU memory> <memory>
  awk -v gpu="$1" -v memory="$2" '$2 >= gpu && $3 >= memory { print $1; exit }' <<<"$machines"
}

dollars() { # <hours> <machine type>
  local cents
  cents=$(awk -v type="$2" '$1 == type { print $4 }' <<<"$machines")
  [ -n "$cents" ] || fail "no price for $2"
  printf '$%d.%02d' $(($1 * cents / 100)) $(($1 * cents % 100))
}

# Sets $serving to what the machine needs to know to run a model, and $type to a machine that can.
choose() { # <model>
  local gpu_memory=0 memory=0
  serving=$(ai serving "$1")
  eval "$(grep -E '^(gpu_)?memory=' <<<"$serving")"
  type=$(machine_for "$gpu_memory" "$memory")
  [ -n "$type" ] || fail "$1 needs a bigger machine than any listed here"
}

check_hours() {
  [[ "$1" =~ ^[1-9][0-9]?$ ]] && [ "$1" -le "$max_hours" ] || fail "hours must be a whole number from 1 to $max_hours"
}

# Sets $machine to the machine's ID, or nothing, and $type and $model. Fails if AWS can't be asked.
find_machine() {
  local found
  # shellcheck disable=SC2016 # the backquotes are part of AWS's query language
  found=$(aws ec2 describe-instances --output text \
    --query 'Reservations[].Instances[].[InstanceId, InstanceType, Tags[?Key==`Model`].Value | [0]]' \
    --filters "Name=tag:Name,Values=$name" "Name=instance-state-name,Values=pending,running,stopping,stopped")
  read -r machine type model <<<"$found" || true
}

need_machine() {
  find_machine
  [ -n "$machine" ] || fail "no GPU machine is running"
}

need_plugin() {
  command -v session-manager-plugin >/dev/null ||
    fail "the tunnel needs AWS's Session Manager plugin: https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html"
}

need_ai() {
  command -v ai >/dev/null || fail "this needs the ai command: see Start here in the README"
}

# When the timer deletes $machine, in seconds since 1970, or nothing if it has no timer.
deadline() {
  local names timer
  names=$(aws scheduler list-schedules --name-prefix "$name-stop" --query 'Schedules[].Name' --output text)
  [ -n "$names" ] || return 0
  timer=$(aws scheduler get-schedule --name "$name-stop" --query '[ScheduleExpression, Target.Input]' --output text)
  # One left over from an earlier machine doesn't count.
  [[ "$timer" == *"$machine"* ]] || return 0
  timer=${timer#at(}
  date -u -d "${timer%%)*}Z" +%s
}

set_deadline() { # <seconds since 1970>
  delete_at "$name-stop" "$machine" "$1"
  echo "It will be deleted at $(date -d "@$1" '+%a %H:%M'), or after 30 minutes without use."
}

delete_unprotected() {
  echo "gpu.sh: that didn't finish, so deleting the machine" >&2
  [ -n "$machine" ] || find_machine
  [ -z "$machine" ] || aws ec2 terminate-instances --instance-ids "$machine" >/dev/null ||
    echo "gpu.sh: COULDN'T DELETE $machine: delete it in the AWS console" >&2
}

launch() { # <model> <hours>
  local subnets subnet output tags waits=0
  find_machine
  [ -z "$machine" ] || fail "one is already running ($machine, with $model): use connect, extend or down"
  model=$1
  choose "$model"
  subnets=$(aws ec2 describe-subnets --filters Name=default-for-az,Values=true --query 'Subnets[].SubnetId' --output text)
  tags="Tags=[{Key=Name,Value=$name},{Key=Repo,Value=amcaughan-personal/self-hosted-ai},{Key=Model,Value=$model}]"

  # From here until its timer is set, any failure (or Ctrl-C) deletes the machine.
  trap delete_unprotected EXIT
  while [ -z "$machine" ]; do
    for subnet in $subnets; do
      if output=$(aws ec2 run-instances --launch-template "LaunchTemplateName=$name" --instance-type "$type" \
        --subnet-id "$subnet" --tag-specifications "ResourceType=instance,$tags" "ResourceType=volume,$tags" \
        --user-data "$(boot_script)" --query 'Instances[0].InstanceId' --output text 2>&1); then
        machine=$(grep -oE 'i-[0-9a-f]+' <<<"$output")
        break
      fi
      # Each subnet is a different data centre: if one has no GPU free, another may.
      [[ "$output" == *InsufficientInstanceCapacity* ]] || break
    done
    [ -z "$machine" ] || break
    [[ "$output" != *InsufficientInstanceCapacity* ]] || fail "AWS has no free $type right now; try again later"
    # The last machine uses up the account's GPU allowance until AWS has finished deleting it.
    [[ "$output" == *VcpuLimitExceeded* ]] && [ $((waits++)) -lt 20 ] || fail "$output"
    [ "$waits" -gt 1 ] || echo "Waiting for AWS to finish deleting the last machine; this can take several minutes."
    sleep 30
  done
  echo "Started $machine ($type) for $model: at most $(dollars "$2" "$type") for $2 h."
  set_deadline $(($(date +%s) + $2 * 3600))
  trap - EXIT
}

boot_script() {
  local account
  account=$(aws sts get-caller-identity --query Account --output text)
  echo '#!/bin/bash'
  echo "model=$model bucket=self-hosted-ai-models-$account"
  printf "cat >/opt/%s <<'END_OF_FILE'\n%s\nEND_OF_FILE\n" serving.sh "$serving" vllm.sh "$(cat "$here/vllm.sh")"
  cat "$here/gpu-boot.sh"
}

ready() { [[ "$(curl -s --max-time 5 http://localhost:8000/v1/models)" == *"\"$model\""* ]]; }

# Sessions close after a while without traffic, and can't open until the machine has started. One
# opened too early can hang without an error, so each gets 20 seconds to open.
tunnel() {
  local own=$machine log session
  log=$(mktemp)
  while [ "$machine" = "$own" ] && kill -0 $$ 2>/dev/null; do # until this script has ended too
    aws ssm start-session --target "$machine" --document-name AWS-StartPortForwardingSession \
      --parameters portNumber=8000,localPortNumber=8000 >"$log" 2>&1 </dev/null &
    session=$!
    for _ in {1..20}; do
      sleep 1
      if grep -q "Waiting for connections" "$log" || ! kill -0 "$session" 2>/dev/null; then break; fi
    done
    if ! grep -q "Waiting for connections" "$log"; then
      pkill -P "$session" || true # the plugin does the work, as a child of aws
      kill "$session" 2>/dev/null || true
    fi
    wait "$session" || true
    sleep 5
    find_machine
  done
  rm "$log"
  echo "gpu.sh: the machine has been deleted" >&2
}

# What the machine last said it's doing: gpu-boot.sh's "stage:" lines, from AWS's copy of its
# console, which works without the tunnel.
stage() {
  aws ec2 get-console-output --latest --instance-id "$machine" --query Output --output text 2>/dev/null |
    grep -oE 'stage: .*' | tail -n 1 | cut -c8- | tr -d '\r'
}

wait_until_ready() {
  local now="" last="" checks=0 unreachable=0
  until ready; do
    kill -0 "$tunnel" 2>/dev/null || exit 1
    if [ $((checks++ % 6)) -eq 0 ]; then # every 30 seconds
      now=$(stage || true)
      [ -z "$now" ] || [ "$now" = "$last" ] || echo "$(date +%H:%M) $now"
      last=$now
      [[ "$now" != FAILED* ]] || fail "the model didn't start. To look: servers/gpu.sh shell. To delete the machine: servers/gpu.sh down"
      [ "$now" != "model ready" ] || [ $((unreachable++)) -ne 4 ] ||
        fail "the model is ready, but the tunnel isn't getting through. Try: servers/gpu.sh connect"
    fi
    sleep 5
  done
}

connect() { # [<agent>...]
  echo "Connecting to $model. A new machine takes about 10 minutes to load it."
  set -m # gives the tunnel its own process group, so that closing it closes all of it
  tunnel &
  tunnel=$!
  set +m
  trap 'kill -- "-$tunnel" 2>/dev/null || true
    echo "Disconnected. The machine is still running unless it says otherwise: servers/gpu.sh down deletes it."' EXIT
  trap 'exit 1' HUP TERM # the terminal was closed: runs the line above
  wait_until_ready
  if [ $# -gt 0 ]; then
    ai "$@" --model "$model" --on gpu
  else
    echo "Ready, for ai in another terminal: --model $model --on gpu"
    echo "Ctrl-C disconnects, but leaves the machine running."
    wait "$tunnel"
  fi
}

command=${1:-}
[ $# -eq 0 ] || shift
machine="" type="" model="" serving=""
case "$command" in
  up)
    [ $# -gt 0 ] || usage
    wanted=$1 hours=4
    shift
    if [ "${1:-}" = --hours ]; then
      hours=${2:-}
      shift $(($# > 1 ? 2 : 1))
    fi
    check_hours "$hours"
    [ $# -eq 0 ] || { [ "$1" = -- ] && shift; } || usage
    need_plugin
    need_ai
    choose "$wanted" # so that a mistake shows before anything starts
    launch "$wanted" "$hours"
    connect "$@"
    ;;
  connect)
    [ $# -eq 0 ] || { [ "$1" = -- ] && shift; } || usage
    need_plugin
    [ $# -eq 0 ] || need_ai
    need_machine
    connect "$@"
    ;;
  extend)
    check_hours "${1:-}"
    need_machine
    now=$(date +%s)
    until=$(deadline)
    until=$((${until:-$now} + $1 * 3600))
    [ "$until" -le $((now + max_hours * 3600)) ] || fail "that's more than $max_hours hours from now"
    echo "$1 more h: at most $(dollars "$1" "$type") more."
    set_deadline "$until"
    ;;
  status)
    find_machine
    [ -n "$machine" ] || { echo "No GPU machine is running."; exit 0; }
    until=$(deadline)
    [ -n "$until" ] || fail "$machine is running WITHOUT a deadline: use extend or down"
    echo "$machine is running $model until $(date -d "@$until" '+%a %H:%M'), or 30 minutes without use."
    ;;
  shell) need_plugin; need_machine; exec aws ssm start-session --target "$machine" ;;
  down)
    need_machine
    aws ec2 terminate-instances --instance-ids "$machine" >/dev/null
    echo "Deleted $machine."
    # Its timer would only try to delete a machine that's gone, but there's no reason to keep it.
    aws scheduler delete-schedule --name "$name-stop" >/dev/null 2>&1 || true
    ;;
  *) usage ;;
esac
