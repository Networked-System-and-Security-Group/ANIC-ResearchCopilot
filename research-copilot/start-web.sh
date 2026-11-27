#!/usr/bin/env bash
# ResearchCopilot Web UI launcher.
#
#   bash research-copilot/start-web.sh            # start, open the browser
#   bash research-copilot/start-web.sh --no-open  # start on a server / over SSH
#
# What it does:
#   1. Loads research-copilot/.env (model gateway etc.; see .env.example).
#   2. Creates the `research` profile in $DSH_HOME (default ~/.dsh) on first run:
#      bundles @deepseek-ai/dsh-base + @deepseek-ai/dsh-web-app + @research-copilot/dsh-research.
#   3. Starts the Web UI with that profile (sessions start in the current directory's workspace list).
# Build first: pnpm install && pnpm run build (repository root).
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/.." && pwd)"
BIN="$REPO/apps/cli/lib/bin.js"
PROFILE="${RC_PROFILE:-research}"

if [[ -f "$HERE/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$HERE/.env"
  set +a
fi
export DSH_HOME="${DSH_HOME:-$HOME/.dsh}"
# Record which commit is being served (shown in the research overview and rc_workspace_status).
RC_BUILD_COMMIT="$(git -C "$REPO" rev-parse --short=10 HEAD 2>/dev/null || echo unknown)"
RC_BUILD_DIRTY="$([[ -n "$(git -C "$REPO" status --porcelain --untracked-files=no 2>/dev/null)" ]] && echo 1 || echo 0)"
export RC_BUILD_COMMIT RC_BUILD_DIRTY
export RC_EXT_DIR="${RC_EXT_DIR:-$HERE}"
# The research bundle already turns every telemetry row off; this also opts the
# launcher itself out.
export DSH_TELEMETRY_DISABLED="${DSH_TELEMETRY_DISABLED:-1}"

if [[ ! -f "$BIN" ]]; then
  echo "未找到 $BIN：请先在仓库根目录执行 pnpm install && pnpm run build" >&2
  exit 1
fi
if [[ -z "${RC_LLM_BASE_URL:-}" ]]; then
  echo "提示：未设置 RC_LLM_BASE_URL，请在 设置 → 模型 中添加模型服务（或在 research-copilot/.env 中配置）。" >&2
fi
if [[ ! -x "$RC_EXT_DIR/.venv/bin/python" ]]; then
  echo "提示：papers MCP 未安装（执行 bash research-copilot/setup.sh 后可用文献检索工具）。" >&2
fi

PROFILE_DIR="$DSH_HOME/profiles/$PROFILE"
if [[ ! -f "$PROFILE_DIR/package.json" ]]; then
  node "$BIN" --profile "$PROFILE" --from-default-profile web --dump-config > /dev/null
fi
# Keep the research bundle last in the profile's bundle list (idempotent).
node - "$PROFILE_DIR/package.json" <<'EOF'
const fs = require('node:fs')
const file = process.argv[2]
const manifest = JSON.parse(fs.readFileSync(file, 'utf8'))
const profile = ((manifest.dsh ??= {}).profile ??= {})
const wanted = ['@deepseek-ai/dsh-base', '@deepseek-ai/dsh-web-app', '@research-copilot/dsh-research']
const others = (profile.bundles ?? []).filter(name => !wanted.includes(name))
const next = [...wanted.slice(0, 2), ...others, wanted[2]]
if (JSON.stringify(next) !== JSON.stringify(profile.bundles)) {
  profile.bundles = next
  fs.writeFileSync(file, JSON.stringify(manifest, null, 2) + '\n')
  console.error(`profile ${file}: bundles = ${next.join(', ')}`)
}
EOF

exec node "$BIN" --profile "$PROFILE" "$@"
