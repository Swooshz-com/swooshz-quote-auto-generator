#!/usr/bin/env bash
# Run the Blender helper of one app on this server, on a network that holds nothing but that helper and that app.
#
#   start  makes the network, starts the helper and checks both. The signing key comes on stdin, one line:
#            bash scripts/blender_helper_host.sh start --instance <name> --image sha256:<id>
#          With --keep-key it starts the stopped helper again as it is, key included, and reads no stdin.
#   check  compares the helper with deploy/blender-helper/compose.yaml and its network with what start makes:
#            bash scripts/blender_helper_host.sh check --instance <name> --image sha256:<id>
#          To compare, it makes a second container from the compose file, never starts it and removes it.
#   stop   stops the helper and keeps it, so that start --keep-key brings it back. With --remove it deletes the
#          helper and its network, and refuses while any other container still has that network:
#            bash scripts/blender_helper_host.sh stop --instance <name> [--remove]
#
# <name> is a line of deploy/blender-helper/instances.txt: rehearsal, rehearsal-copy or live. Needs Docker 28 or newer
# (a network's gateway mode "isolated", without which a container reaches services on the server itself).
#
# What is wrong goes to stderr in words; the last line on stdout is a JSON record. The key is never printed, and
# neither is any other setting's value: a difference is told by its name. Never run anything inside a helper that
# serves an app (docs/blender-helper.md, Runtime flags).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
COMPOSE_FILE="$ROOT/deploy/blender-helper/compose.yaml"
INSTANCES="$ROOT/deploy/blender-helper/instances.txt"
SERVICE=blender-helper
GATEWAY_MODE=com.docker.network.bridge.gateway_mode_ipv4
MIN_DOCKER=28
READY_SECONDS=60
KEY=""
IMAGE=""
FAULTS=()

log() { printf '%s\n' "blender_helper_host: $*" >&2; }
die() { log "error: $*"; exit 1; }
fault() { FAULTS+=("$1"); log "fault: $1"; }
usage() { sed -n '2,21p' "$0" >&2; exit 2; }

# Every value in the record is a name, an id or this script's own words, so none needs escaping.
record() {
  local command=$1 result=$2 list="" item
  for item in "${FAULTS[@]+"${FAULTS[@]}"}"; do list+="${list:+,}\"$item\""; done
  printf '{"schema":"sqag-blender-helper-host/v1","command":"%s","result":"%s","instance":"%s","network":"%s","image":"%s","container":"%s","app_connected":%s,"faults":[%s]}\n' \
    "$command" "$result" "$INSTANCE" "$NETWORK" "$IMAGE" "$(helper_id | head -n 1)" "$APP_CONNECTED" "$list"
}

read_options() {
  INSTANCE="" NETWORK="" APP_CONNECTED=false KEEP_KEY=0 REMOVE=0
  local command=$1
  shift
  while [ $# -gt 0 ]; do
    case "$command $1" in
      *" --instance") INSTANCE=${2-}; shift 2 || die "--instance needs a name" ;;
      "start --image"|"check --image") IMAGE=${2-}; shift 2 || die "--image needs an image id" ;;
      "start --keep-key") KEEP_KEY=1; shift ;;
      "stop --remove") REMOVE=1; shift ;;
      # Not shown: it may be the key.
      *) die "unknown option for $command (not shown). The key is taken on stdin only" ;;
    esac
  done
  local name subnet closed helper service
  while read -r name subnet closed helper _ service; do
    if [ -n "$name" ] && [ "$name" = "$INSTANCE" ]; then
      NETWORK="sqag-blender-helper-$name" SUBNET=$subnet CLOSED=$closed HELPER_ADDRESS=$helper APP_SERVICE=$service
    fi
  done < <(grep -v '^#' "$INSTANCES")
  [ -n "$NETWORK" ] || die "--instance must be a name from deploy/blender-helper/instances.txt"
  if [ "$command" != stop ]; then
    [[ "$IMAGE" =~ ^sha256:[0-9a-f]{64}$ ]] || die "--image must be the image's id, sha256:<64 hex>"
  fi
}

require_docker() {
  local version
  version=$(docker version --format '{{.Server.Version}}') || die "Docker does not answer"
  [[ "$version" =~ ^([0-9]+)\. ]] && [ "${BASH_REMATCH[1]}" -ge "$MIN_DOCKER" ] ||
    die "Docker $MIN_DOCKER or newer is needed: an older one cannot keep the helper from this server's own services"
  docker compose version >/dev/null 2>&1 || die "Docker Compose is missing"
  docker image inspect "$IMAGE" >/dev/null 2>&1 || die "the image is not on this server; build it first (build_internal_image.sh build-helper)"
}

# docker compose for one project, with the values the compose file asks for. The key is in this one process's environment.
compose() {
  local project=$1
  shift
  SQAG_HELPER_IMAGE=$IMAGE SQAG_HELPER_NETWORK=$NETWORK SQAG_HELPER_ADDRESS=$HELPER_ADDRESS HELPER_SIGNING_KEY=$KEY \
    docker compose -p "$project" -f "$COMPOSE_FILE" "$@"
}

container_of() { docker ps -aq --no-trunc --filter "label=com.docker.compose.project=$1" --filter "label=com.docker.compose.service=$SERVICE"; }
# One id a line. There are two while Docker Compose replaces the helper, and they stay when that is cut off.
helper_id() { container_of "$NETWORK"; }
label_of() { docker inspect --format "{{index .Config.Labels \"$2\"}}" "$1"; }
name_of() { docker inspect --format '{{.Name}}' "$1" | tr -d '/'; }

check_network() {
  local driver internal ipv6 mode ipam
  read -r driver internal ipv6 mode ipam < <(docker network inspect \
    --format "{{.Driver}} {{.Internal}} {{.EnableIPv6}} {{printf \"%q\" (index .Options \"$GATEWAY_MODE\")}} {{json .IPAM.Config}}" "$NETWORK") || true
  # Docker writes an empty line for a network that is not there.
  if [ -z "${driver-}" ]; then fault "the network $NETWORK is missing"; return 0; fi
  [ "$driver" = bridge ] && [ "$internal" = true ] || fault "the network is not internal"
  [ "$ipv6" = false ] || fault "the network has IPv6"
  [ "$mode" = '"isolated"' ] || fault "the network is not isolated from this server"
  case "$ipam" in *'},{'*) fault "the network has a second address range" ;; esac
  case "$ipam" in *"\"Subnet\":\"$SUBNET\""*) ;; *) fault "the network's addresses are not those of $INSTANCE" ;; esac
  case "$ipam" in
    *"\"IPRange\":\"$CLOSED/32\""*"\"AuxiliaryAddresses\":{\"closed\":\"$CLOSED\"}"*) ;;
    *) fault "the network has free addresses, so anything can join it" ;;
  esac
}

# The second container that check_container makes. It stays when the server stops in that moment.
drop_comparison() {
  local left
  left=$(container_of "$NETWORK-compare")
  if [ -n "$left" ]; then docker rm -f $left >/dev/null; fi
}

require_one_helper() { [ "$(printf '%s' "$1" | grep -c .)" -eq 1 ] || { fault "there is not exactly one helper for $INSTANCE"; return 1; }; }

# Everything that has the network, running or not.
check_members() {
  local helper=$1 id apps=()
  drop_comparison
  for id in $(docker ps -aq --no-trunc --filter "network=$NETWORK"); do
    if grep -qxF "$id" <<< "$helper"; then continue; fi
    if [ "$(label_of "$id" com.docker.compose.service)" = "$APP_SERVICE" ]; then
      APP_CONNECTED=true
      apps+=("$(name_of "$id")")
    else
      fault "another container is on the network: $(name_of "$id")"
    fi
  done
  [ "${#apps[@]}" -le 1 ] || fault "more than one container is on the network as the app: ${apps[*]}"
}

# Every flag, the image and the settings of a container, one a line; of the key only its name. Docker writes four flags
# that nobody set in two ways, which are one here; any other value still differs. OomKillDisable becomes false when the
# container starts, and the three DNS lists become empty ones when Docker itself was restarted. The paths Docker hides or
# makes read-only stand in another order after an update of Docker, so each is put on a line with its list's name, sorted.
describe() {
  docker inspect --format '{{json .HostConfig}}
Image:{{.Image}}
User:{{json .Config.User}}
Entrypoint:{{json .Config.Entrypoint}}
Command:{{json .Config.Cmd}}
WorkingDir:{{json .Config.WorkingDir}}
Healthcheck:{{json .Config.Healthcheck}}
ExposedPorts:{{json .Config.ExposedPorts}}
Mounts:{{json .Mounts}}
{{range .Config.Env}}Setting {{println .}}{{end}}' "$1" |
    sed '1{s/^{//; s/"OomKillDisable":false/"OomKillDisable":null/
      s/"Dns":\[\]/"Dns":null/; s/"DnsOptions":\[\]/"DnsOptions":null/; s/"DnsSearch":\[\]/"DnsSearch":null/; s/,"/\n"/g}; s/^Setting HELPER_SIGNING_KEY=.*/Setting HELPER_SIGNING_KEY=/' |
    awk '/^"(MaskedPaths|ReadonlyPaths)":\["/ { list = $0; sub(/^"/, "", list); sub(/".*/, "", list); sub(/^[^[]*\[/, "") }
      list == "" { print; next }
      { last = /\]}?$/; sub(/\]}?$/, ""); print list ": " $0 | "LC_ALL=C sort"; if (last) list = "" }
      END { fflush(); close("LC_ALL=C sort") }'
}

check_container() {
  local helper=$1 networks reference wanted got names name
  networks=$(docker inspect --format '{{range $name, $_ := .NetworkSettings.Networks}}{{println $name}}{{end}}' "$helper" | sed '/^$/d')
  [ "$networks" = "$NETWORK" ] || fault "the helper is not on its own network alone"
  trap 'drop_comparison 2>/dev/null || true' EXIT
  KEY="only-for-the-comparison" compose "$NETWORK-compare" create --pull never --no-build "$SERVICE" >/dev/null 2>&1 ||
    die "the compose file gives no container to compare with"
  reference=$(container_of "$NETWORK-compare")
  wanted=$(describe "$reference")
  got=$(describe "$helper")
  drop_comparison
  trap - EXIT
  names=$(diff <(printf '%s\n' "$wanted") <(printf '%s\n' "$got") | sed -n 's/^[<>] \(Setting \)\{0,1\}"\{0,1\}\([A-Za-z_]*\).*/\1\2/p' | sort -u) || true
  while IFS= read -r name; do
    [ -z "$name" ] || fault "the helper differs from the compose file: $name"
  done <<< "$names"
  # Any difference counts, also one that gives no name.
  [ "$wanted" = "$got" ] || [ -n "$names" ] || fault "the helper differs from the compose file"
}

run_checks() {
  local helper
  helper=$(helper_id)
  check_network
  check_members "$helper"
  require_one_helper "$helper" || return 0
  check_container "$helper"
  [ "$(docker inspect --format '{{.State.Status}}' "$helper")" = running ] || fault "the helper is not running"
}

read_key() {
  [ ! -t 0 ] || die "give the key on stdin, from the script that makes it"
  local more=""
  IFS= read -r KEY || true
  KEY=${KEY%$'\r'}
  IFS= read -r more || true
  [ -z "$more" ] && [[ "$KEY" =~ ^[A-Za-z0-9_-]{48,128}$ ]] ||
    die "the key on stdin must be one line of 48 to 128 letters, digits, - and _"
}

make_network() {
  if docker network inspect "$NETWORK" >/dev/null 2>&1; then
    check_network
    [ "${#FAULTS[@]}" -eq 0 ] || die "a network with the name $NETWORK is there and is not one this script makes; nothing was started"
    # Before the helper is replaced: one that works must not make way for one that cannot serve.
    check_members "$(helper_id)"
    [ "${#FAULTS[@]}" -eq 0 ] || die "take that container off the network first; nothing was changed"
    return 0
  fi
  docker network create --driver bridge --internal --ipv6=false -o "$GATEWAY_MODE=isolated" \
    --subnet "$SUBNET" --ip-range "$CLOSED/32" --aux-address "closed=$CLOSED" "$NETWORK" >/dev/null ||
    die "the network could not be made"
}

wait_until_ready() {
  local helper=$1 since tries
  since=$(docker inspect --format '{{.State.StartedAt}}' "$helper")
  for ((tries = 0; tries < READY_SECONDS; tries++)); do
    if docker logs --since "$since" "$helper" 2>&1 | grep '^helper ready' >/dev/null; then return 0; fi
    sleep 1
  done
  die "the helper did not get ready in $READY_SECONDS seconds; read its log: docker logs $(name_of "$helper")"
}

finish() {
  if [ "${#FAULTS[@]}" -eq 0 ]; then record "$1" pass; else record "$1" fail; exit 1; fi
}

cmd_start() {
  local helper
  read_options start "$@"
  if [ "$KEEP_KEY" -eq 0 ]; then read_key; fi
  require_docker
  if [ "$KEEP_KEY" -eq 1 ]; then
    helper=$(helper_id)
    [ -n "$helper" ] || die "there is no stopped helper for $INSTANCE; a new one needs a key (scripts/set_blender_helper_key.py)"
    check_network
    check_members "$helper"
    if require_one_helper "$helper"; then check_container "$helper"; fi
    [ "${#FAULTS[@]}" -eq 0 ] || die "the stopped helper or its network is not as it should be; it was not started"
    docker start "$helper" >/dev/null
  else
    make_network
    helper=$(helper_id)
    # What a start that was cut off left behind. Neither of the two can stay: only the new key fits what the app gets.
    if [ "$(grep -c . <<< "$helper")" -gt 1 ]; then docker rm -f $helper >/dev/null; fi
    compose "$NETWORK" up -d --pull never --no-build --force-recreate "$SERVICE" >&2 || die "the helper did not start"
  fi
  wait_until_ready "$(helper_id)"
  run_checks
  finish start
}

cmd_check() {
  read_options check "$@"
  require_docker
  run_checks
  finish check
}

cmd_stop() {
  read_options stop "$@"
  local helper own id others=""
  helper=$(helper_id)
  if [ "$REMOVE" -eq 0 ]; then
    [ -n "$helper" ] || die "there is no helper for $INSTANCE"
    docker stop $helper >/dev/null
    finish stop
    return 0
  fi
  own=$(helper_id; container_of "$NETWORK-compare")
  for id in $(docker ps -aq --no-trunc --filter "network=$NETWORK"); do
    if ! grep -qxF "$id" <<< "$own"; then others+=" $(name_of "$id")"; fi
  done
  [ -z "$others" ] || die "the network is still used by$others: delete that first. Nothing was removed"
  if [ -n "$own" ]; then docker rm -f $own >/dev/null; fi
  if docker network inspect "$NETWORK" >/dev/null 2>&1; then docker network rm "$NETWORK" >/dev/null; fi
  finish stop
}

case "${1-}" in
  start) shift; cmd_start "$@" ;;
  check) shift; cmd_check "$@" ;;
  stop) shift; cmd_stop "$@" ;;
  *) usage ;;
esac
