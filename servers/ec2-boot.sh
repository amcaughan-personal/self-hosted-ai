# shellcheck shell=bash disable=SC2154
# What a rented GPU machine runs when it first starts, as root. `ai start` sends it, after setting
# $model and saving the scripts it uses (serving.sh is from `ai serving`) in /opt. Its output
# is in /var/log/cloud-init-output.log.

# First, so that it runs whatever goes wrong below.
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

# The "stage:" lines are what `ai start` shows while it waits.
aws configure set default.s3.max_concurrent_requests 40
export SERVING=/opt/serving.sh COPY_TO=/opt/model SAY="stage: "
if bash /opt/gpu.sh up "$model"; then echo "stage: model ready"; else echo "stage: FAILED to start the model"; fi
touch /opt/started # or failed to
