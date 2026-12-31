#!/usr/bin/env bash
# Build the SQAG internal image, or the Blender helper's, from one exact commit and print one JSON record.
#
#   archive  (laptop, Git Bash, in a clean worktree of the repo)
#     bash scripts/build_internal_image.sh archive --commit <40-hex sha> --out <dir>
#   build    (VPS, as the deploy user)
#     bash build_internal_image.sh build --commit <40-hex sha> --tar <path> --tar-sha256 <hex>
#
#   build-helper  (VPS, as the deploy user; needs Docker's BuildKit)
#     bash build_internal_image.sh build-helper --commit <40-hex sha> --tar <path> --tar-sha256 <hex> --dist <dir>
#
# Options for build and build-helper:
#   --workdir <dir>       default /root/sqag-build-<sha>, /root/sqag-helper-build-<sha>; must not exist yet
#   --dry-run             validate arguments and print the planned commands; run nothing
# For build only:
#   --helper-image <ref>  default docker.io/coollabsio/coolify-helper:1.0.19 (Coolify's builder, not the Blender helper)
# For build-helper only:
#   --dist <dir>          the pinned files, made on the laptop by scripts/fetch_blender_helper_dist.py
#
# Logs go to stderr. The last line on stdout is the JSON record. No secrets are
# read or printed. The build follows the 9f67167 release build: git archive with
# no line-ending conversion, Nixpacks through the Coolify helper image, tag
# sqag-internal:<sha>, then offline checks inside the image with no network.
# build-helper builds blender_helper/ as CI does, tag sqag-blender-helper:<sha>,
# checks it with no network and makes the made-up models of the release's checks
# in <workdir>/models. The image is published nowhere.
set -euo pipefail

DEFAULT_HELPER_IMAGE="docker.io/coollabsio/coolify-helper:1.0.19"
EXPECTED_FONTS=(
  "Calibri=Carlito / Regular"
  "Calibri:style=Bold=Carlito / Bold"
  "Arial=Liberation Sans / Regular"
  "Arial:style=Bold=Liberation Sans / Bold"
)
HELPER_USER="10001:10001"
# The made-up models: the booth in each format, and once just under the largest file staff may add (make_fixtures.py).
HELPER_MODELS=(booth.blend booth.fbx booth.obj booth.3ds booth.glb booth_heavy.blend)
# How the helper runs in service (deploy/blender-helper/compose.yaml), here for making the models, so that Blender
# cannot starve what else runs on the server. A test keeps the two in step.
HELPER_LIMITS=(--read-only --tmpfs /scratch:rw,size=1g,mode=0700,uid=10001,gid=10001 --cap-drop ALL
  --security-opt no-new-privileges --pids-limit 256 --cpus 2 --memory 4g --memory-swap 4g)

log() { printf '%s\n' "build_internal_image: $*" >&2; }
die() { log "error: $*"; exit 1; }

json_escape() {
  local s=${1-}
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//$'\n'/\\n}
  s=${s//$'\r'/\\r}
  s=${s//$'\t'/\\t}
  printf '%s' "$s"
}

json_string() { printf '"%s"' "$(json_escape "${1-}")"; }

json_list() {
  local first=1 item
  printf '['
  for item in "$@"; do
    if [ "$first" -eq 0 ]; then printf ','; fi
    first=0
    json_string "$item"
  done
  printf ']'
}

sha256_of() { sha256sum "$1" | awk '{print $1}'; }

require_sha() {
  [[ "${1-}" =~ ^[0-9a-f]{40}$ ]] || die "--commit must be the full 40-character lowercase commit SHA"
}

usage() { sed -n '2,30p' "$0" >&2; exit 2; }

# Read the commit id that git archive stores in the tar's pax global header.
tar_commit_id() {
  head -c 1024 "$1" | tail -c 512 | tr -d '\000' | sed -n 's/^52 comment=\([0-9a-f]\{40\}\)$/\1/p' | head -n 1
}

cmd_archive() {
  local commit="" out=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --commit) commit=${2-}; shift 2 ;;
      --out) out=${2-}; shift 2 ;;
      *) die "unknown archive option: $1" ;;
    esac
  done
  require_sha "$commit"
  [ -n "$out" ] || die "--out is required"
  git cat-file -e "${commit}^{commit}" 2>/dev/null || die "commit not found in this repository; fetch it first"
  mkdir -p "$out"
  local tar="$out/sqag-${commit:0:7}.tar"
  [ ! -e "$tar" ] || die "$tar already exists; use a fresh --out folder"
  git -c core.autocrlf=false archive --format=tar -o "$tar" "$commit"
  local header_commit file_count digest
  header_commit=$(tar_commit_id "$tar")
  [ "$header_commit" = "$commit" ] || die "archive header commit does not match --commit"
  file_count=$(tar -tf "$tar" | grep -vc '/$' || true)
  digest=$(sha256_of "$tar")
  printf '{"schema":"sqag-image-archive/v1","source_commit":%s,"tar":%s,"tar_sha256":%s,"tar_file_count":%s}\n' \
    "$(json_string "$commit")" "$(json_string "$tar")" "$(json_string "$digest")" "$file_count"
}

# What both builds ask of their arguments: commit, tar, its sha256 and the work folder.
require_build_inputs() {
  require_sha "$1"
  [ -n "$2" ] || die "--tar is required"
  [[ "$3" =~ ^[0-9a-f]{64}$ ]] || die "--tar-sha256 must be 64 lowercase hex characters"
  case "$4" in
    /|/root|/home|/var|/tmp|"") die "--workdir must be a dedicated folder" ;;
  esac
}

plan_unpack() {
  printf 'PLAN sha256sum %s (expect %s)\n' "$2" "$3"
  printf 'PLAN check the archive header commit equals %s\n' "$1"
  printf 'PLAN mkdir %s && tar -xf %s -C %s\n' "$4" "$2" "$4"
}

# Check the archive (commit, tar, its sha256) and unpack it into the new work folder. Sets ARCHIVE_SHA and FILE_COUNT.
unpack_archive() {
  local commit=$1 tar=$2 tar_sha=$3 workdir=$4 header_commit
  command -v docker >/dev/null || die "docker is not available"
  [ -f "$tar" ] || die "--tar file not found"
  [ ! -e "$workdir" ] || die "$workdir already exists; remove it or pass a fresh --workdir"
  ARCHIVE_SHA=$(sha256_of "$tar")
  [ "$ARCHIVE_SHA" = "$tar_sha" ] || die "tar sha256 does not match --tar-sha256"
  header_commit=$(tar_commit_id "$tar")
  [ "$header_commit" = "$commit" ] || die "archive header commit does not match --commit"
  mkdir -p "$workdir"
  tar -xf "$tar" -C "$workdir"
  FILE_COUNT=$(find "$workdir" -type f | wc -l | tr -d ' ')
}

# Run one command string inside the image with no network. The image
# entrypoint is `bash -l -c`, so the command is passed as one string.
in_image() {
  docker run --rm --network none "$IMAGE_TAG" "$1"
}

cmd_build() {
  local commit="" tar="" tar_sha="" workdir="" helper="$DEFAULT_HELPER_IMAGE" dry_run=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --commit) commit=${2-}; shift 2 ;;
      --tar) tar=${2-}; shift 2 ;;
      --tar-sha256) tar_sha=${2-}; shift 2 ;;
      --workdir) workdir=${2-}; shift 2 ;;
      --helper-image) helper=${2-}; shift 2 ;;
      --dry-run) dry_run=1; shift ;;
      *) die "unknown build option: $1" ;;
    esac
  done
  workdir=${workdir:-/root/sqag-build-${commit:0:7}}
  require_build_inputs "$commit" "$tar" "$tar_sha" "$workdir"
  [[ "$helper" =~ ^[a-z0-9./-]+:[A-Za-z0-9._-]+(@sha256:[0-9a-f]{64})?$ ]] || die "--helper-image must name a tag"
  IMAGE_TAG="sqag-internal:${commit}"
  local container="sqag-nixpacks-build-${commit:0:7}"
  local nixpacks=(docker run --rm --name "$container" -v "$workdir:$workdir" -v /var/run/docker.sock:/var/run/docker.sock
    -w "$workdir" --entrypoint nixpacks "$helper" build "$workdir" --name "$IMAGE_TAG")

  if [ "$dry_run" -eq 1 ]; then
    plan_unpack "$commit" "$tar" "$tar_sha" "$workdir"
    printf 'PLAN %s\n' "${nixpacks[*]}"
    printf 'PLAN docker image inspect %s\n' "$IMAGE_TAG"
    printf 'PLAN offline checks in %s with --network none: python version, server import, soffice, fc-match x%s, CR count\n' "$IMAGE_TAG" "${#EXPECTED_FONTS[@]}"
    return 0
  fi

  unpack_archive "$commit" "$tar" "$tar_sha" "$workdir"
  local expected_python
  expected_python=$(tr -d '[:space:]' < "$workdir/.python-version")
  log "unpacked $FILE_COUNT files to $workdir; building $IMAGE_TAG with $helper"

  local build_log="$workdir.nixpacks.log"
  if ! "${nixpacks[@]}" > "$build_log" 2>&1; then
    die "nixpacks build failed; see $build_log"
  fi
  grep -q "Successfully Built" "$build_log" || die "nixpacks log has no success line; see $build_log"

  local inspect image_id image_created image_size
  inspect=$(docker image inspect --format '{{.Id}} {{.Created}} {{.Size}}' "$IMAGE_TAG")
  read -r image_id image_created image_size <<< "$inspect"
  local env_names=()
  while IFS= read -r line; do
    [ -n "$line" ] && env_names+=("${line%%=*}")
  done < <(docker image inspect --format '{{range .Config.Env}}{{println .}}{{end}}' "$IMAGE_TAG")

  local failures=()
  local python_version import_ok soffice fcmatch cr_count soffice_version
  python_version=$(in_image 'python --version' 2>&1 | tail -n 1 | awk '{print $2}') || true
  [ "$python_version" = "$expected_python" ] || failures+=("python version is not $expected_python")
  import_ok=$(in_image 'cd /app && python -B -c "import sys;sys.path.insert(0,\"webapp\");import server;print(\"import-ok\")"' 2>/dev/null | tail -n 1) || true
  [ "$import_ok" = "import-ok" ] || failures+=("server import failed")
  soffice=$(in_image 'command -v soffice' 2>/dev/null | tail -n 1) || true
  [ -n "$soffice" ] || failures+=("soffice missing")
  soffice_version=$(in_image 'soffice --version | head -n 1' 2>/dev/null | tail -n 1) || true
  fcmatch=$(in_image 'command -v fc-match' 2>/dev/null | tail -n 1) || true
  [ -n "$fcmatch" ] || failures+=("fc-match missing")
  local font_results=() pair query expected got
  for pair in "${EXPECTED_FONTS[@]}"; do
    query=${pair%=*}
    expected=${pair##*=}
    got=$(in_image "fc-match -f '%{family[0]} / %{style[0]}' '$query'" 2>/dev/null | tail -n 1) || true
    font_results+=("$query => $got")
    [ "$got" = "$expected" ] || failures+=("fc-match $query is not $expected")
  done
  cr_count=$(in_image "tr -cd '\\r' < /app/webapp/server.py | wc -c" 2>/dev/null | tail -n 1 | tr -d ' ') || true
  [ "$cr_count" = "0" ] || failures+=("webapp/server.py has CR line endings")

  local result="pass"
  [ "${#failures[@]}" -eq 0 ] || result="fail"
  printf '{"schema":"sqag-image-build/v1","result":%s,"failures":%s,"source_commit":%s,"tar_sha256":%s,"tar_file_count":%s,' \
    "$(json_string "$result")" "$(json_list "${failures[@]+"${failures[@]}"}")" "$(json_string "$commit")" \
    "$(json_string "$ARCHIVE_SHA")" "$FILE_COUNT"
  printf '"workdir":%s,"build_log":%s,"helper_image":%s,"image_tag":%s,"image_id":%s,"image_created":%s,"image_size":%s,' \
    "$(json_string "$workdir")" "$(json_string "$build_log")" "$(json_string "$helper")" "$(json_string "$IMAGE_TAG")" \
    "$(json_string "$image_id")" "$(json_string "$image_created")" "${image_size:-0}"
  printf '"python_version":%s,"server_import":%s,"soffice":%s,"soffice_version":%s,"fc_match":%s,"fonts":%s,"server_py_cr_count":%s,"image_env_names":%s}\n' \
    "$(json_string "$python_version")" "$(json_string "$import_ok")" "$(json_string "$soffice")" \
    "$(json_string "$soffice_version")" "$(json_string "$fcmatch")" "$(json_list "${font_results[@]}")" \
    "$(json_string "$cr_count")" "$(json_list "${env_names[@]+"${env_names[@]}"}")"
  [ "$result" = "pass" ]
}

cmd_build_helper() {
  local commit="" tar="" tar_sha="" workdir="" dist="" dry_run=0
  while [ $# -gt 0 ]; do
    case "$1" in
      --commit) commit=${2-}; shift 2 ;;
      --tar) tar=${2-}; shift 2 ;;
      --tar-sha256) tar_sha=${2-}; shift 2 ;;
      --dist) dist=${2-}; shift 2 ;;
      --workdir) workdir=${2-}; shift 2 ;;
      --dry-run) dry_run=1; shift ;;
      *) die "unknown build-helper option: $1" ;;
    esac
  done
  workdir=${workdir:-/root/sqag-helper-build-${commit:0:7}}
  require_build_inputs "$commit" "$tar" "$tar_sha" "$workdir"
  [ -n "$dist" ] || die "--dist is required: the folder made by scripts/fetch_blender_helper_dist.py"
  local image="sqag-blender-helper:${commit}" models="$workdir/models" build_log="$workdir.build.log"
  local build=(docker build --build-context "dist=$dist" -t "$image" "$workdir/blender_helper")
  local make_models=(docker run --rm --network none "${HELPER_LIMITS[@]}" -e HOME=/scratch -e TMPDIR=/scratch
    -v "$workdir/tests/blender_helper:/scripts:ro" -v "$models:/models:rw" --entrypoint /opt/blender/blender "$image"
    -b -Y --factory-startup --offline-mode --python-exit-code 3 --python /scripts/make_fixtures.py
    -- /models /scratch /scratch "${HELPER_MODELS[@]}")

  if [ "$dry_run" -eq 1 ]; then
    plan_unpack "$commit" "$tar" "$tar_sha" "$workdir"
    printf 'PLAN %s\n' "${build[*]}"
    printf "PLAN offline checks in %s with --network none: Blender's version, user %s, no key in the settings or history\n" "$image" "$HELPER_USER"
    printf 'PLAN %s\n' "${make_models[*]}"
    return 0
  fi

  [ -d "$dist" ] || die "--dist folder not found"
  docker buildx version >/dev/null 2>&1 || die "Docker's BuildKit (docker buildx) is missing: the pinned files cannot be handed to the build"
  unpack_archive "$commit" "$tar" "$tar_sha" "$workdir"
  log "unpacked $FILE_COUNT files to $workdir; building $image"
  "${build[@]}" > "$build_log" 2>&1 || die "the image build failed; see $build_log"

  local inspect image_id image_created image_size
  inspect=$(docker image inspect --format '{{.Id}} {{.Created}} {{.Size}}' "$image")
  read -r image_id image_created image_size <<< "$inspect"

  local failures=() expected_blender blender user settings
  expected_blender=$(sed -n 's/.*BLENDER_VERSION=\([0-9.]*\).*/\1/p' "$workdir/blender_helper/Dockerfile")
  blender=$(docker run --rm --network none --entrypoint /opt/blender/blender "$image" --version 2>/dev/null | awk '$1 == "Blender" && !seen {print $2; seen = 1}') || true
  [ -n "$expected_blender" ] && [ "$blender" = "$expected_blender" ] || failures+=("Blender's version is not the Dockerfile's")
  user=$(docker image inspect --format '{{.Config.User}}' "$image") || true
  [ "$user" = "$HELPER_USER" ] || failures+=("the image does not run as user $HELPER_USER")
  # Never shown: what is found here could be the key itself.
  settings=$(docker image inspect --format '{{json .Config}}' "$image" && docker image history --no-trunc --format '{{.CreatedBy}}' "$image") ||
    failures+=("the image's settings and history could not be read")
  if grep -qiE 'signing_key|secret|token|password' <<< "$settings"; then failures+=("the image's settings or history name a key"); fi

  local model_list="" name
  mkdir "$models"
  chmod 0777 "$models"  # the helper's user writes here; the work folder's own place keeps others out
  if "${make_models[@]}" >> "$build_log" 2>&1; then
    for name in "${HELPER_MODELS[@]}"; do
      if [ -s "$models/$name" ]; then
        model_list+="${model_list:+,}$(json_string "$name"):$(json_string "$(sha256_of "$models/$name")")"
      else
        failures+=("the model $name is missing")
      fi
    done
  else
    failures+=("the models could not be made; see $build_log")
  fi

  local result="pass"
  [ "${#failures[@]}" -eq 0 ] || result="fail"
  printf '{"schema":"sqag-blender-helper-build/v1","result":%s,"failures":%s,"source_commit":%s,"tar_sha256":%s,"tar_file_count":%s,' \
    "$(json_string "$result")" "$(json_list "${failures[@]+"${failures[@]}"}")" "$(json_string "$commit")" \
    "$(json_string "$ARCHIVE_SHA")" "$FILE_COUNT"
  printf '"workdir":%s,"build_log":%s,"image_tag":%s,"image_id":%s,"image_created":%s,"image_size":%s,"blender_version":%s,"models":{%s}}\n' \
    "$(json_string "$workdir")" "$(json_string "$build_log")" "$(json_string "$image")" "$(json_string "$image_id")" \
    "$(json_string "$image_created")" "${image_size:-0}" "$(json_string "$blender")" "$model_list"
  [ "$result" = "pass" ]
}

case "${1-}" in
  archive) shift; cmd_archive "$@" ;;
  build) shift; cmd_build "$@" ;;
  build-helper) shift; cmd_build_helper "$@" ;;
  *) usage ;;
esac
