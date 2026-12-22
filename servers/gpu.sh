#!/usr/bin/env bash
# The `gpu` backend: a rented AWS machine with a 24 GB GPU, running vllm.sh. About $0.80 an hour.
# It has no open ports; a tunnel makes it http://localhost:8000 here.
#
#   servers/gpu.sh up [--hours <n>]    rent one, for at most n hours (default 4), and connect
#   servers/gpu.sh extend <n>          n more hours, up to 12 from now
#   servers/gpu.sh status              is one running, and until when?
#   servers/gpu.sh connect             reopen the tunnel
#   servers/gpu.sh shell               a terminal on the machine
#   servers/gpu.sh down                delete it now
#
# It's deleted at the deadline, or after 30 minutes without use, even if this computer is off.
set -euo pipefail
shopt -s inherit_errexit # stop on errors inside $(...) too

export AWS_REGION=us-east-2 AWS_PAGER=""
name=self-hosted-ai-gpu # its launch template, tag and role; the timer and its role add -stop
max_hours=12
cents_per_hour=80
here=$(cd "$(dirname "$0")" && pwd)

fail() {
  echo "gpu.sh: $*" >&2
  exit 1
}

usage() {
  sed -n '2,13s/^# \{0,1\}//p' "$0"
  exit 2
}

check_hours() {
  [[ "$1" =~ ^[1-9][0-9]?$ ]] && [ "$1" -le "$max_hours" ] || fail "hours must be a whole number from 1 to $max_hours"
}

# The machine's ID, or nothing. Fails if AWS can't be asked.
find_machine() {
  aws ec2 describe-instances --output text --query 'Reservations[].Instances[].InstanceId' \
    --filters "Name=tag:Name,Values=$name" "Name=instance-state-name,Values=pending,running,stopping,stopped"
}

need_machine() {
  machine=$(find_machine)
  [ -n "$machine" ] || fail "no GPU machine is running"
}

need_plugin() {
  command -v session-manager-plugin >/dev/null ||
    fail "the tunnel needs AWS's Session Manager plugin: https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-install-plugin.html"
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

# The deadline is a timer in AWS, so it works even if the machine or this computer doesn't.
set_deadline() { # <seconds since 1970>
  local action=create-schedule account names
  names=$(aws scheduler list-schedules --name-prefix "$name-stop" --query 'Schedules[].Name' --output text)
  [ -z "$names" ] || action=update-schedule
  account=$(aws sts get-caller-identity --query Account --output text)
  aws scheduler "$action" --name "$name-stop" \
    --schedule-expression "at($(date -u -d "@$1" +%Y-%m-%dT%H:%M:%S))" \
    --flexible-time-window Mode=OFF --action-after-completion DELETE \
    --target "$(printf '{"Arn":"arn:aws:scheduler:::aws-sdk:ec2:terminateInstances","RoleArn":"arn:aws:iam::%s:role/%s-stop","Input":"{\\"InstanceIds\\":[\\"%s\\"]}"}' "$account" "$name" "$machine")" \
    >/dev/null
  echo "It will be deleted at $(date -d "@$1" '+%a %H:%M'), or after 30 minutes without use."
}

dollars() { # <hours>
  printf '$%d.%02d' $(($1 * cents_per_hour / 100)) $(($1 * cents_per_hour % 100))
}

delete_unprotected() {
  echo "gpu.sh: that didn't finish, so deleting the machine" >&2
  [ -n "$machine" ] || machine=$(find_machine)
  # shellcheck disable=SC2086 # one word per machine
  [ -z "$machine" ] || aws ec2 terminate-instances --instance-ids $machine >/dev/null ||
    echo "gpu.sh: COULDN'T DELETE $machine: delete it in the AWS console" >&2
}

launch() { # <hours>
  local subnets subnet output
  machine=$(find_machine)
  [ -z "$machine" ] || fail "one is already running ($machine): use connect, extend or down"
  subnets=$(aws ec2 describe-subnets --filters Name=default-for-az,Values=true --query 'Subnets[].SubnetId' --output text)

  # From here until its timer is set, any failure (or Ctrl-C) deletes the machine.
  trap delete_unprotected EXIT
  for subnet in $subnets; do
    if output=$(aws ec2 run-instances --launch-template "LaunchTemplateName=$name" --subnet-id "$subnet" \
      --user-data "$(boot_script)" --query 'Instances[0].InstanceId' --output text 2>&1); then
      machine=$(grep -oE 'i-[0-9a-f]+' <<<"$output")
      break
    fi
    # Each subnet is a different data centre: if one has no GPU free, another may.
    [[ "$output" == *InsufficientInstanceCapacity* ]] || fail "$output"
  done
  [ -n "$machine" ] || fail "AWS has no free GPU machine of this type right now; try again later"
  echo "Started $machine: at most $(dollars "$1") for $1 h."
  set_deadline $(($(date +%s) + $1 * 3600))
  trap - EXIT
}

boot_script() {
  printf '#!/bin/bash\ncat >/opt/vllm.sh <<'\''VLLM'\''\n%s\nVLLM\n%s\n' "$(cat "$here/vllm.sh")" "$(cat "$here/gpu-boot.sh")"
}

connect() {
  local running
  echo "Connecting. A new machine takes about 10 minutes to download and load the model."
  echo "Ctrl-C closes the tunnel but leaves the machine running: servers/gpu.sh down deletes it."
  (
    until curl -s --max-time 5 http://localhost:8000/v1/models | grep -q gpt-oss-20b; do sleep 5; done
    echo "Ready: ai opencode --model gpt-oss-20b --on gpu"
  ) &
  # shellcheck disable=SC2064 # this waiter, not a later one
  trap "kill $! 2>/dev/null || true" EXIT
  # Sessions close after a while without traffic, and can't open until the machine has started.
  while true; do
    aws ssm start-session --target "$machine" --document-name AWS-StartPortForwardingSession \
      --parameters portNumber=8000,localPortNumber=8000 >/dev/null 2>&1 || true
    sleep 5
    running=$(find_machine)
    [ -n "$running" ] || fail "the machine has been deleted"
  done
}

case "${1:-}" in
  up)
    hours=4
    if [ $# -gt 1 ]; then
      { [ "$2" = --hours ] && [ $# -eq 3 ]; } || usage
      hours=$3
    fi
    check_hours "$hours"
    need_plugin
    launch "$hours"
    connect
    ;;
  extend)
    check_hours "${2:-}"
    need_machine
    now=$(date +%s)
    until=$(deadline)
    until=$((${until:-$now} + $2 * 3600))
    [ "$until" -le $((now + max_hours * 3600)) ] || fail "that's more than $max_hours hours from now"
    echo "$2 more h: at most $(dollars "$2") more."
    set_deadline "$until"
    ;;
  status)
    machine=$(find_machine)
    [ -n "$machine" ] || { echo "No GPU machine is running."; exit 0; }
    until=$(deadline)
    [ -n "$until" ] || fail "$machine is running WITHOUT a deadline: use extend or down"
    echo "$machine is running until $(date -d "@$until" '+%a %H:%M'), or 30 minutes without use."
    ;;
  connect) need_plugin; need_machine; connect ;;
  shell) need_plugin; need_machine; exec aws ssm start-session --target "$machine" ;;
  down)
    need_machine
    # shellcheck disable=SC2086 # one word per machine
    aws ec2 terminate-instances --instance-ids $machine >/dev/null
    echo "Deleted $machine."
    # Its timer would only try to delete a machine that's gone, but there's no reason to keep it.
    aws scheduler delete-schedule --name "$name-stop" >/dev/null 2>&1 || true
    ;;
  *) usage ;;
esac
