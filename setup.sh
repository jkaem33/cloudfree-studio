#!/usr/bin/env bash
# Set up Cloudfree Studio: check the tools, install dependencies, download the image engine and the
# models and verify them by sha256. Safe to run again: anything present and verified is skipped,
# interrupted downloads resume.
#
#   ./setup.sh               set up everything (~55 GB download the first time)
#   ./setup.sh --no-extras   chat and images only (no helper model, dictation, knowledge, upscaling)
#   ./setup.sh --verify      download nothing, only verify what is there (sha256 of every model file)
#   ./setup.sh --help        this help
#
# Where: STUDIO_HOME (default ~/Projekte/studio) gets engine/, modelle/, daten/, medien/.
# Only this script needs the network. Cloudfree Studio itself runs fully offline afterwards.
set -euo pipefail

cd "$(dirname "$0")"
REPO="$(pwd)"
STUDIO_HOME="${STUDIO_HOME:-$HOME/Projekte/studio}"
STUDIO_HOME="${STUDIO_HOME/#\~/$HOME}"
MODELS_DIR="$STUDIO_HOME/modelle"
ENGINE_VERSION="v26.1128.0"
ENGINE_SHA256="6e29cdde08ccd07d29b429caf09d5178a5b3d4db30253a680c74ba95f76cc2b3"
ENGINE_URL="https://github.com/drawthingsai/draw-things-community/releases/download/$ENGINE_VERSION/draw-things-cli"
DT_URL="https://static.libnnc.org"

EXTRAS=1
VERIFY_ONLY=0
for arg in "$@"; do
  case "$arg" in
    --no-extras|--ohne-extras) EXTRAS=0 ;;
    --verify|--pruefen) VERIFY_ONLY=1 ;;
    -h|--help|--hilfe) sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $arg (see ./setup.sh --help)" >&2; exit 2 ;;
  esac
done

# ---------------------------------------------------------------- output
if [ -t 1 ]; then B=$'\033[1m'; G=$'\033[32m'; Y=$'\033[33m'; R=$'\033[31m'; N=$'\033[0m'; else B=; G=; Y=; R=; N=; fi
step() { printf '\n%s==> %s%s\n' "$B" "$1" "$N"; }
ok()      { printf '  %s✓%s %s\n' "$G" "$N" "$1"; }
note() { printf '  %s!%s %s\n' "$Y" "$N" "$1"; }
fail()  { printf '  %s✗ %s%s\n' "$R" "$1" "$N" >&2; ERRORS=$((ERRORS + 1)); }
die_with() { printf '\n%sError:%s %s\n' "$R" "$N" "$1" >&2; exit 1; }
ERRORS=0

# ---------------------------------------------------------------- models (source, revision, file, size, sha256)
# Hugging Face: repo@revision → folder in modelle/. The weight files are verified.
HF_REQUIRED=(
  "mlx-community/Qwen3.6-35B-A3B-4bit|38740b847e4cb78f352aba30aa41c76e08e6eb46|Qwen3.6-35B-A3B-4bit"
)
HF_EXTRAS=(
  "mlx-community/Qwen3.5-4B-4bit|0e7ffd5c629ef7719d4cbc04069232580bfa9d9c|Qwen3.5-4B-4bit"
  "mlx-community/whisper-large-v3-turbo-q4|660c343bbf4e52ac257f0b7d952e5388e6f93bef|whisper-large-v3-turbo-q4"
  "mlx-community/Qwen3-Embedding-0.6B-8bit|407ad2329cd30702720aafe83f74a1ba30fdfbca|Qwen3-Embedding-0.6B-8bit"
)
# path under modelle/ | size in bytes | sha256
CHECKSUMS_REQUIRED=(
  "Qwen3.6-35B-A3B-4bit/model-00001-of-00004.safetensors|5288196018|09f3e6ecb0b7af6e6a38bc8169a134c821b0924c2679b2bb8f4426ad38d032b8"
  "Qwen3.6-35B-A3B-4bit/model-00002-of-00004.safetensors|5368472749|31dcdb1c49eebdb1505bd14e3cb33f9cf900bd2546b638f2464694ae763a033f"
  "Qwen3.6-35B-A3B-4bit/model-00003-of-00004.safetensors|5368324139|3e66de06a1f03dade16a612a368cfce4a4c9caa4efd7d28185454384082cec03"
  "Qwen3.6-35B-A3B-4bit/model-00004-of-00004.safetensors|4377211365|a5d0cf03519c26f8b506df6b0ba60526e5c08c8cea22d0c21ce92950e58a5422"
)
CHECKSUMS_EXTRAS=(
  "Qwen3.5-4B-4bit/model.safetensors|3034300695|5fb9acd0246866381cf8c5c354c6db1019f6498eec4ccb4f5edcc71ffeacb2db"
  "whisper-large-v3-turbo-q4/weights.npz|463664664|862bbc832b05f3f4ec19dd632b701d61a6d3f5c7906360a10d72a79870642a80"
  "Qwen3-Embedding-0.6B-8bit/model.safetensors|633152041|fe956e8d346b4f08215a3cfc48a874354f900c20a59e965b75df0d9d77c54b28"
)
# Draw Things models: straight from the engine's model server (static.libnnc.org)
DT_REQUIRED=(
  "qwen_image_2.1_turbo_i8x.ckpt|7174447104|4957916ad1667db7a8fed7c9481fe39c17f4f6e8ffaba31fcf4c55e503f684d3"
  "qwen_image_2.1_i8x.ckpt|7174447104|28a7b9509a9d136fa61b94a4fbe5c042eecac3141d3d0cb9d049a777b82d4b70"
  "qwen_3_vl_8b_instruct_i8x.ckpt|8778221824|1eaaa773bbcaa47bebd1ad21e8281d4eb44186f26c8e9b895dfe94f041227558"
  "qwen_image_2.1_vae_f16.ckpt|662470656|d14e579a446b7a2d08284987e10f9283d7b424cf208a7ed01019ce03148db332"
)
DT_EXTRAS=(
  "realesrgan_x2plus_f16.ckpt|33710080|98ce77870b5ca059ec004fe8572182dc67ac8d6a2bba8a938df0ba44fbaccc66"
  "realesrgan_x4plus_f16.ckpt|33697792|3db00086d999e590e313dbf45f0701cdf0e3bca3a66a201a3078423501cb58fd"
)

# ---------------------------------------------------------------- helpers
size_of() { stat -f %z "$1" 2>/dev/null || echo 0; }
sha() { shasum -a 256 "$1" | cut -d' ' -f1; }
gb() { awk -v b="$1" 'BEGIN { if (b >= 1e9) printf "%.1f GB", b / 1e9; else printf "%d MB", b / 1e6 }'; }

# Checks a file: size always, sha256 only with --verify or right after a download.
file_ok() { # rel size_of sha256 [full]
  local rel="$1" want_size="$2" want_sha="$3" full="${4:-$VERIFY_ONLY}"
  [ -f "$rel" ] || return 1
  [ "$(size_of "$rel")" = "$want_size" ] || return 1
  if [ "$full" = 1 ]; then [ "$(sha "$rel")" = "$want_sha" ] || return 2; fi
  return 0
}

download() { # url target size sha256 – resumable, then sha256 check
  local url="$1" target="$2" want_size="$3" want_sha="$4" part="$2.part"
  mkdir -p "$(dirname "$target")"
  echo "    downloading $(basename "$target") ($(gb "$want_size")) …"
  curl -fL --retry 5 --retry-delay 3 -C - --progress-bar -o "$part" "$url" || { fail "download failed: $url"; return 1; }
  if [ "$(size_of "$part")" != "$want_size" ] || [ "$(sha "$part")" != "$want_sha" ]; then
    mv "$part" "$part.broken-$(date +%s)"
    fail "checksum mismatch: $(basename "$target") (file set aside as .broken-…)"
    return 1
  fi
  mv "$part" "$target"
  ok "$(basename "$target") verified"
}

# ---------------------------------------------------------------- 1. system
step "Checking the system"
[ "$(uname -s)" = "Darwin" ] || die_with "Cloudfree Studio runs on macOS only."
[ "$(uname -m)" = "arm64" ] || die_with "Cloudfree Studio needs a Mac with Apple silicon (M1 or later). MLX does not run on Intel."
MACOS="$(sw_vers -productVersion)"
[ "${MACOS%%.*}" -ge 14 ] || die_with "macOS 14 (Sonoma) or later required, found: $MACOS."
ok "macOS $MACOS on Apple silicon"
RAM_GB=$(( $(sysctl -n hw.memsize) / 1073741824 ))
if [ "$RAM_GB" -ge 32 ]; then ok "$RAM_GB GB of memory"
else note "$RAM_GB GB of memory: Qwen3.6 (~20 GB) and the image model need 32 GB. With less, Studio starts, but the models do not fit."; fi
mkdir -p "$STUDIO_HOME"
FREE_GB=$(df -g "$STUDIO_HOME" | awk 'NR==2 {print $4}')
if [ "$VERIFY_ONLY" = 0 ] && [ "$FREE_GB" -lt 60 ]; then
  note "Only $FREE_GB GB free on the target drive; the first setup downloads up to ~55 GB."
else ok "$FREE_GB GB free"; fi

# ---------------------------------------------------------------- 2. tools
step "Checking the tools"
missing=0
if xcode-select -p >/dev/null 2>&1; then ok "Xcode Command Line Tools"; else fail "Xcode Command Line Tools missing: xcode-select --install"; missing=1; fi
if command -v uv >/dev/null 2>&1; then ok "uv $(uv --version | cut -d' ' -f2)"; else fail "uv missing: brew install uv (or https://docs.astral.sh/uv/)"; missing=1; fi
if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
  NODE_MAJOR="$(node --version | sed 's/^v//; s/\..*//')"
  if [ "$NODE_MAJOR" -ge 20 ]; then ok "Node.js $(node --version)"; else fail "Node.js 20 or later required (found $(node --version)): brew install node"; missing=1; fi
else fail "Node.js/npm missing: brew install node"; missing=1; fi
for t in curl shasum; do command -v "$t" >/dev/null 2>&1 || { fail "$t missing"; missing=1; }; done
[ "$missing" = 0 ] || die_with "Please install the missing tools and run ./setup.sh again."

# ---------------------------------------------------------------- 3. dependencies
if [ "$VERIFY_ONLY" = 0 ]; then
  step "Installing dependencies"
  (cd "$REPO/server" && uv sync --frozen) && ok "Python environment (server/.venv)"
  (cd "$REPO/web" && npm ci --no-fund --no-audit --loglevel=error) && ok "Interface: npm packages"
  (cd "$REPO/web" && npm ci --prefix tools/eslint --no-fund --no-audit --loglevel=error) && ok "ESLint (for the checks before each commit)"
  (cd "$REPO/web" && npm run build --silent) >/dev/null && ok "Interface built (server/static)"
  if [ -d "$REPO/.git" ] && [ -x "$REPO/scripts/install-hooks.sh" ]; then
    "$REPO/scripts/install-hooks.sh" >/dev/null && ok "Git hook: checks before every commit"
  fi
fi

mkdir -p "$STUDIO_HOME/daten" "$STUDIO_HOME/medien" "$MODELS_DIR/drawthings" "$STUDIO_HOME/engine"

# ---------------------------------------------------------------- 4. image engine
step "Image engine (draw-things-cli $ENGINE_VERSION)"
ENGINE="$STUDIO_HOME/engine/$ENGINE_VERSION/draw-things-cli"
if [ -f "$ENGINE" ] && [ "$(sha "$ENGINE")" = "$ENGINE_SHA256" ]; then
  ok "present and verified"
elif [ "$VERIFY_ONLY" = 1 ]; then
  fail "missing or wrong checksum: $ENGINE"
else
  download "$ENGINE_URL" "$ENGINE" 294499360 "$ENGINE_SHA256" && chmod +x "$ENGINE"
fi
[ -f "$ENGINE" ] && ln -sfn "$ENGINE_VERSION" "$STUDIO_HOME/engine/aktuell"

# ---------------------------------------------------------------- 5. models
check_list() { # entries "path|size|sha"; $2 = base folder; $3 = URL base or empty
  local base="$2" url="$3" entry rel want_size want_sha status
  local -a items=("${!1}")
  for entry in "${items[@]}"; do
    IFS='|' read -r rel want_size want_sha <<<"$entry"
    status=0; file_ok "$base/$rel" "$want_size" "$want_sha" || status=$?
    if [ "$status" = 0 ]; then ok "$rel"; continue; fi
    if [ "$status" = 2 ]; then fail "$rel: wrong checksum"; continue; fi
    if [ "$VERIFY_ONLY" = 1 ] || [ -z "$url" ]; then fail "$rel missing or incomplete"; continue; fi
    download "$url/$rel" "$base/$rel" "$want_size" "$want_sha" || true
  done
}

hf_download() { # entries "repo|revision|folder"
  local -a items=("${!1}") entry repo rev folder
  for entry in "${items[@]}"; do
    IFS='|' read -r repo rev folder <<<"$entry"
    echo "    $repo @ ${rev:0:12} → modelle/$folder"
    (cd "$REPO/server" && HF_HUB_OFFLINE=0 HF_HUB_DISABLE_TELEMETRY=1 \
      uv run --quiet hf download "$repo" --revision "$rev" --local-dir "$MODELS_DIR/$folder" >/dev/null) \
      || fail "download failed: $repo"
  done
}

step "Text model Qwen3.6 (chat, ~20 GB)"
if [ "$VERIFY_ONLY" = 0 ]; then
  ALL_PRESENT=1; for e in "${CHECKSUMS_REQUIRED[@]}"; do IFS='|' read -r p g s <<<"$e"; file_ok "$MODELS_DIR/$p" "$g" "$s" 0 || ALL_PRESENT=0; done
  [ "$ALL_PRESENT" = 1 ] || hf_download HF_REQUIRED[@]
fi
check_list CHECKSUMS_REQUIRED[@] "$MODELS_DIR" ""

step "Image models Qwen Image 2.1 (draft and final, ~24 GB)"
check_list DT_REQUIRED[@] "$MODELS_DIR/drawthings" "$DT_URL"

if [ "$EXTRAS" = 1 ]; then
  step "Extras: helper model, dictation, knowledge, upscaling (~4 GB)"
  if [ "$VERIFY_ONLY" = 0 ]; then
    ALL_PRESENT=1; for e in "${CHECKSUMS_EXTRAS[@]}"; do IFS='|' read -r p g s <<<"$e"; file_ok "$MODELS_DIR/$p" "$g" "$s" 0 || ALL_PRESENT=0; done
    [ "$ALL_PRESENT" = 1 ] || hf_download HF_EXTRAS[@]
  fi
  check_list CHECKSUMS_EXTRAS[@] "$MODELS_DIR" ""
  check_list DT_EXTRAS[@] "$MODELS_DIR/drawthings" "$DT_URL"
else
  note "Extras skipped (--no-extras): prompt helper, dictation, knowledge and upscaling stay off."
fi

# ---------------------------------------------------------------- result
echo
if [ "$ERRORS" -gt 0 ]; then
  printf '%s%d problem(s).%s The messages above say what is missing; running ./setup.sh again resumes downloads.\n' "$R" "$ERRORS" "$N"
  exit 1
fi
printf '%sDone.%s Data and models are in %s\n\n' "$G" "$N" "$STUDIO_HOME"
if [ "$VERIFY_ONLY" = 0 ]; then
  cat <<EOF
Start:
  ./start.sh                     → http://localhost:8790 in your browser
  ./mac-app/build.sh --install   → Mac app "Cloudfree" in /Applications (optional)
EOF
  if [ "$STUDIO_HOME" != "$HOME/Projekte/studio" ]; then
    echo
    echo "Important: set STUDIO_HOME=$STUDIO_HOME when starting too (e.g. export it in ~/.zprofile)."
  fi
fi
