#!/usr/bin/env bash
# Our own copies of open models, in a private S3 bucket, in case the originals disappear.
# Each one's model.toml says whether to (`saved`), and where it comes from. So does `archive` in config.toml.
#
#   servers/models.sh save <name>...    copy them in, using a small rented machine (about $0.25/hour)
#   servers/models.sh list              what's saved, and whether a copy is running
#
# The machine deletes itself when it's done, or after 12 hours whatever happens. Its log is then in
# the bucket, under logs/. Saving again carries on from where it stopped.
# To copy a model to a folder or an external drive instead, use save_model.py.
set -euo pipefail
shopt -s inherit_errexit

export AWS_REGION=us-east-2 AWS_PAGER=""
name=self-hosted-ai-model-saver # the machine's tag and role; its timer adds -stop
hours=12
here=$(cd "$(dirname "$0")" && pwd)
# shellcheck source=servers/timer.sh
. "$here/timer.sh"

fail() {
  echo "models.sh: $*" >&2
  exit 1
}

usage() {
  sed -n '2,10s/^# \{0,1\}//p' "$0"
  exit 2
}

find_machine() {
  aws ec2 describe-instances --output text --query 'Reservations[].Instances[].InstanceId' \
    --filters "Name=tag:Name,Values=$name" "Name=instance-state-name,Values=pending,running,stopping,stopped"
}

# The save_model.py command for one line of `ai saved`: name, storage, source.
save_command() { # <name>
  local storage source
  read -r storage source < <(awk -v name="$1" '$1 == name { print $2, $3 }' <<<"$wanted") ||
    fail "$1 isn't marked as saved"
  printf 'python3 /opt/save_model.py %s s3://%s/%s' "$source" "$bucket" "$1"
  [ "$storage" != frozen ] || printf ' --frozen'
}

# What the machine runs, as root. However it ends, it saves its log and deletes itself.
boot_script() { # <save commands>
  cat <<BOOT
#!/bin/bash
export AWS_DEFAULT_REGION=$AWS_REGION
trap 'aws s3 cp /var/log/cloud-init-output.log "s3://$bucket/logs/\$(date -u +%Y-%m-%dT%H-%M-%S).log"; shutdown -h now' EXIT
dnf install -y python3-boto3
cat >/opt/save_model.py <<'PYTHON'
$(cat "$here/save_model.py")
PYTHON
$1
BOOT
}

delete_unprotected() {
  echo "models.sh: that didn't finish, so deleting the machine" >&2
  [ -n "$machine" ] || machine=$(find_machine)
  # shellcheck disable=SC2086 # one word per machine
  [ -z "$machine" ] || aws ec2 terminate-instances --instance-ids $machine >/dev/null ||
    echo "models.sh: COULDN'T DELETE $machine: delete it in the AWS console" >&2
}

# The version of a saved model that's in the bucket, or nothing if there's no complete copy.
version_of() { # <name>
  aws s3 cp "s3://$bucket/$1/SAVED.json" - 2>/dev/null | sed -n 's/^ "source": "\(.*\)",$/\1/p' || true
}

save() { # <name>...
  local model commands="" tags output old
  for model in "$@"; do
    old=$(version_of "$model")
    [ -z "$old" ] || grep -qF " $old" <<<"$(grep "^$model " <<<"$wanted")" ||
      fail "another version of $model is saved ($old). To replace it, first: aws s3 rm --recursive s3://$bucket/$model/"
    commands+="$(save_command "$model")"$'\n'
  done
  machine=$(find_machine)
  [ -z "$machine" ] || fail "a copy is already running ($machine)"

  # The GPU machine's settings (no way in, deletes itself by shutting down) on a cheap machine with
  # a fast network.
  tags="Tags=[{Key=Name,Value=$name},{Key=Repo,Value=amcaughan-personal/self-hosted-ai}]"
  trap delete_unprotected EXIT # until its timer is set
  output=$(aws ec2 run-instances --launch-template LaunchTemplateName=self-hosted-ai-gpu \
    --instance-type c7gn.xlarge --iam-instance-profile "Arn=arn:aws:iam::$account:instance-profile/$name" \
    --image-id resolve:ssm:/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64 \
    --tag-specifications "ResourceType=instance,$tags" "ResourceType=volume,$tags" \
    --user-data "$(boot_script "$commands")" --query 'Instances[0].InstanceId' --output text)
  machine=$(grep -oE 'i-[0-9a-f]+' <<<"$output")
  delete_at "$name-stop" "$machine" $(($(date +%s) + hours * 3600))
  trap - EXIT
  echo "$machine is copying: $*"
  echo "It deletes itself when done. To check: servers/models.sh list"
}

list() {
  local model storage source saved
  while read -r model storage source; do
    case "$(version_of "$model")" in
      "$source") saved=saved ;;
      "") saved="not saved, or not finished" ;;
      *) saved="another version is saved, so this one isn't used" ;;
    esac
    printf '%-22s %-8s %s\n' "$model" "$storage" "$saved"
  done <<<"$wanted"
  machine=$(find_machine)
  [ -z "$machine" ] || echo "$machine is copying now."
}

[ $# -gt 0 ] || usage
wanted=$(ai saved)
account=$(aws sts get-caller-identity --query Account --output text)
bucket=self-hosted-ai-models-$account
case "$1" in
  save)
    shift
    [ $# -gt 0 ] || usage
    save "$@"
    ;;
  list) list ;;
  *) usage ;;
esac
