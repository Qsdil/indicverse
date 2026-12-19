#!/usr/bin/env bash
# Load the embedding model into the ollama volume. The ollama service must run.
#   scripts/load-models.sh                    Download the model from the internet.
#   scripts/load-models.sh --export FILE      Write the models of the volume to a tar file.
#   scripts/load-models.sh --from-file FILE   Read the models from a tar file. No internet.
set -euo pipefail

usage() {
  sed -n '2,5s/^# \{0,1\}//p' "${BASH_SOURCE[0]}" >&2
  exit 2
}

list_model() {
  # This command fails if the model of the settings is not there.
  docker compose exec -T ollama sh -c 'ollama show "$JG_EMBED_MODEL" >/dev/null && ollama list'
}

export_models() { # <tar file>
  if [[ -e "$1" ]]; then
    echo "The file exists: $1. The script does not overwrite it." >&2
    exit 1
  fi
  list_model
  part="$1.part"
  trap 'rm -f "$part"' EXIT
  # Copy only the models. The volume also has a private key of the Ollama server.
  docker compose exec -T ollama tar -cf - -C /root/.ollama models >"$part"
  mv -- "$part" "$1"
  echo "Wrote the models to $1."
}

import_models() { # <tar file>
  if [[ ! -f "$1" ]]; then
    echo "The file does not exist: $1" >&2
    exit 1
  fi
  docker compose exec -T ollama tar -xf - --no-same-owner -C /root/.ollama models <"$1"
  list_model
}

# A relative file name is relative to the current directory of the user.
file="${2:-}"
[[ -z "$file" || "$file" == /* ]] || file="$PWD/$file"
cd "$(dirname "${BASH_SOURCE[0]}")/.."

case "$#:${1:-}" in
  0:)
    docker compose exec -T ollama sh -c 'ollama pull "$JG_EMBED_MODEL"'
    list_model
    ;;
  2:--export) export_models "$file" ;;
  2:--from-file) import_models "$file" ;;
  *) usage ;;
esac
