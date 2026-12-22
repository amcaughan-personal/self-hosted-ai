# shellcheck shell=bash
# Shared by the scripts that rent AWS machines.

# Delete a machine at a set time. It's a timer in AWS, so it works even if the machine or this
# computer doesn't. Setting it again moves it.
delete_at() { # <timer name> <machine> <seconds since 1970>
  local action=create-schedule account names
  names=$(aws scheduler list-schedules --name-prefix "$1" --query 'Schedules[].Name' --output text)
  [ -z "$names" ] || action=update-schedule
  account=$(aws sts get-caller-identity --query Account --output text)
  aws scheduler "$action" --name "$1" \
    --schedule-expression "at($(date -u -d "@$3" +%Y-%m-%dT%H:%M:%S))" \
    --flexible-time-window Mode=OFF --action-after-completion DELETE \
    --target "$(printf '{"Arn":"arn:aws:scheduler:::aws-sdk:ec2:terminateInstances","RoleArn":"arn:aws:iam::%s:role/self-hosted-ai-gpu-stop","Input":"{\\"InstanceIds\\":[\\"%s\\"]}"}' "$account" "$2")" \
    >/dev/null
}
