# shellcheck shell=bash disable=SC2154
# For gpu.sh and container.sh: finds the saved copies of a model and of its server, which `ai backup` made.
# Each comes from the first storage in config.toml that has this version. `ai serving` gives the
# `storages` (their name, address and AWS profile), the model's `source`, and which `build` its server is.
#
# A rented machine, which sets COPY_TO, uses only the buckets at Amazon: it has no other keys. This
# computer uses all but those, because copying out of Amazon costs money.

say() { echo "${SAY:-}$*"; }

# Sets `storage`, `address` and `s3` for one of `storages`, or fails if this machine doesn't use it.
open_storage() { # <name, address and profile>
  local profile rest
  IFS=$'\t' read -r storage address profile <<<"$1"
  s3=(aws s3)
  case "$address" in
    s3://*) [ -n "${COPY_TO:-}" ] ;;
    http://* | https://*)
      rest=${address#*://}
      s3=(aws --endpoint-url "${address%%://*}://${rest%%/*}" ${profile:+--profile "$profile"} s3)
      address=s3://${rest#*/}
      [ -z "${COPY_TO:-}" ]
      ;;
    *)
      address=${address/#\~/$HOME}
      [ -z "${COPY_TO:-}" ]
      ;;
  esac
}

read_saved() { # <path in the storage>
  case "$address" in
    s3://*) "${s3[@]}" cp "$address/$1" - 2>/dev/null ;;
    *) cat "$address/$1" 2>/dev/null ;;
  esac
}

# Sets `folder` to where the model is, if a storage has it.
find_model() { # <model>
  local line listing
  for line in "${storages[@]}"; do
    open_storage "$line" || continue
    listing=$(read_saved "$1/SAVED.json") || listing=""
    if [[ $(head -3 <<<"$listing") == *"\"$source\""* ]]; then
      folder=$address/$1
      [[ "$address" == s3://* ]] || return 0
      folder=${COPY_TO:-$HOME/.cache/self-hosted-ai/$1}
      say "copying the model from $storage"
      ! "${s3[@]}" sync --only-show-errors "$address/$1" "$folder" || return 0
      folder=""
    fi
    say "the model isn't in $storage, so looking further"
  done
  return 1
}

has_server() { # <image>
  [ "$(docker image inspect -f '{{index .Config.Labels "build"}}' "$1" 2>/dev/null)" = "$build" ]
}

# Its parts, one after another, are the file that `docker load` reads. A missing one ends it early, and
# then Docker refuses it.
read_server() { # <list of its parts>
  local part
  grep -o '"[^"]*\.tar\.zst"' <<<"$1" | tr -d '"' | while read -r part; do
    read_saved "servers/$part" </dev/null || return 1
  done
}

build_server() { # <model> <image>
  local folder
  folder=$(mktemp -d)
  base64 -d <<<"$files" | tar -xz -C "$folder"
  docker build -t "$2" --label build="$build" --build-arg NAME="$1" --build-arg SOURCE="$source" "$folder" ||
    { rm -r "$folder"; return 1; }
  rm -r "$folder"
}

# Makes the model's server an image on this machine: it's here already, or in a storage, or is built.
get_server() { # <model> <image>
  local line listing
  ! has_server "$2" || return 0
  for line in "${storages[@]}"; do
    open_storage "$line" || continue
    listing=$(read_saved "servers/$1.json") || listing=""
    if [[ "$listing" == *"\"$build\""* ]]; then
      say "loading the server from $storage"
      if read_server "$listing" | docker load && has_server "$2"; then return 0; fi
    fi
    say "the server isn't in $storage, so looking further"
  done
  say "building the server"
  build_server "$1" "$2"
}
