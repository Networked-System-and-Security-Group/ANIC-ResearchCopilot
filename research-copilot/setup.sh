#!/usr/bin/env bash
# 一次性安装：Python 虚拟环境 + 依赖（papers MCP、research-core）+ skill 软链 + 离线单元测试。可重复执行。
#   bash research-copilot/setup.sh
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DSH_HOME_DIR="${DSH_HOME:-$HOME/.dsh}"
PY="${PYTHON:-python3}"

"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
  || { echo "需要 Python >= 3.10（当前 $("$PY" -V 2>&1)）"; exit 1; }
if [[ ! -x "$HERE/.venv/bin/python" ]]; then
  "$PY" -m venv "$HERE/.venv" || { echo "创建虚拟环境失败：Ubuntu 上先执行 apt-get install -y python3-venv"; exit 1; }
fi
"$HERE/.venv/bin/python" -m pip install -q --upgrade pip
"$HERE/.venv/bin/python" -m pip install -q -r "$HERE/mcp-servers/papers/requirements.txt" \
                                           -r "$HERE/mcp-servers/papers/requirements-dev.txt" \
                                           -r "$HERE/research-core/requirements.txt"
command -v tesseract >/dev/null 2>&1 \
  || echo "提示：未找到 tesseract，扫描版 PDF 不做 OCR（Ubuntu：apt-get install -y tesseract-ocr tesseract-ocr-chi-sim）"

mkdir -p "$DSH_HOME_DIR/skills"
for d in "$HERE"/skills/*/; do
  ln -sfn "${d%/}" "$DSH_HOME_DIR/skills/$(basename "$d")"
  echo "skill 已链接：$DSH_HOME_DIR/skills/$(basename "$d")"
done

(cd "$HERE/mcp-servers/papers" && "$HERE/.venv/bin/python" -m pytest -q -p no:cacheprovider)
(cd "$HERE/research-core" && "$HERE/.venv/bin/python" -m pytest -q -p no:cacheprovider)
(cd "$HERE/rc-eval" && "$HERE/.venv/bin/python" -m pytest -q -p no:cacheprovider)

cat <<EOF

安装完成。
联网冒烟测试：  $HERE/.venv/bin/python $HERE/mcp-servers/papers/smoke_live.py
接入 dsh：      dsh --profile headless --patch <模型 overlay> --patch $HERE/cordis.yml "任务"
EOF
