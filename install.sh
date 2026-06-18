#!/usr/bin/env bash
# LLCode 一键安装脚本（Linux / macOS）
# 用法：
#   curl -fsSL https://raw.githubusercontent.com/l18803855650-lgtm/llcode/main/install.sh | bash
#
# 或本地：
#   ./install.sh
#
# 安装目标：
#   - 仓库克隆到 ~/.llcode/repo
#   - 独立 venv 在 ~/.llcode/venv
#   - llcode 命令软链到 ~/.local/bin/llcode
#
# 卸载：rm -rf ~/.llcode && rm -f ~/.local/bin/llcode

set -euo pipefail

REPO_URL="${LLCODE_REPO_URL:-https://github.com/l18803855650-lgtm/llcode.git}"
BRANCH="${LLCODE_BRANCH:-main}"
INSTALL_ROOT="${LLCODE_HOME:-$HOME/.llcode}"
REPO_DIR="$INSTALL_ROOT/repo"
VENV_DIR="$INSTALL_ROOT/venv"
BIN_DIR="${LLCODE_BIN_DIR:-$HOME/.local/bin}"
LINK_PATH="$BIN_DIR/llcode"

c_red()    { printf '\033[31m%s\033[0m\n' "$*"; }
c_green()  { printf '\033[32m%s\033[0m\n' "$*"; }
c_yellow() { printf '\033[33m%s\033[0m\n' "$*"; }
c_cyan()   { printf '\033[36m%s\033[0m\n' "$*"; }
c_dim()    { printf '\033[2m%s\033[0m\n' "$*"; }

step() { c_cyan ""; c_cyan "==> $*"; }

abort() { c_red "✗ $*"; exit 1; }

# ---------- 1. 检测 Python ----------
step "检查 Python (>=3.11)"

PY=""
for cand in python3.13 python3.12 python3.11 python3 python; do
  if command -v "$cand" >/dev/null 2>&1; then
    ver=$("$cand" -c 'import sys; print("{0}.{1}".format(sys.version_info[0], sys.version_info[1]))' 2>/dev/null || echo "0.0")
    major=${ver%%.*}
    minor=${ver##*.}
    if [ "$major" -ge 3 ] && [ "$minor" -ge 11 ]; then
      PY="$cand"
      c_green "✓ 找到 $cand (Python $ver)"
      break
    fi
  fi
done

if [ -z "$PY" ]; then
  abort "未找到 Python >= 3.11。请先安装：
  Ubuntu/Debian:  sudo apt install python3.11 python3.11-venv
  macOS (brew):   brew install python@3.11
  其他:           https://www.python.org/downloads/"
fi

# ---------- 2. 检测 git ----------
step "检查 git"
if ! command -v git >/dev/null 2>&1; then
  abort "未找到 git。请先安装："
fi
c_green "✓ git $(git --version | awk '{print $3}')"

# ---------- 3. 准备目录 ----------
step "准备安装目录: $INSTALL_ROOT"
mkdir -p "$INSTALL_ROOT" "$BIN_DIR"

# ---------- 4. 克隆 / 更新仓库 ----------
if [ -d "$REPO_DIR/.git" ]; then
  step "更新仓库 (git pull)"
  git -C "$REPO_DIR" fetch origin "$BRANCH" --quiet
  git -C "$REPO_DIR" reset --hard "origin/$BRANCH" --quiet
  c_green "✓ 已同步到最新 $BRANCH"
else
  step "克隆仓库 $REPO_URL"
  git clone --branch "$BRANCH" --depth 1 "$REPO_URL" "$REPO_DIR" --quiet || \
    git clone "$REPO_URL" "$REPO_DIR" --quiet
  c_green "✓ 克隆完成"
fi

# ---------- 5. 创建/升级 venv ----------
if [ ! -x "$VENV_DIR/bin/python" ] && [ ! -x "$VENV_DIR/Scripts/python.exe" ]; then
  step "创建独立 venv: $VENV_DIR"
  "$PY" -m venv "$VENV_DIR"
  c_green "✓ venv 已创建"
else
  c_dim "✓ 复用现有 venv"
fi

if [ -x "$VENV_DIR/bin/python" ]; then
  VENV_PY="$VENV_DIR/bin/python"
  VENV_BIN="$VENV_DIR/bin/llcode"
else
  VENV_PY="$VENV_DIR/Scripts/python.exe"
  VENV_BIN="$VENV_DIR/Scripts/llcode"
fi

# ---------- 6. 安装依赖 ----------
step "安装依赖 (pip install -e .[all])"
"$VENV_PY" -m pip install --upgrade pip --quiet
"$VENV_PY" -m pip install -e "$REPO_DIR"[all] --quiet
c_green "✓ 依赖装齐"

# ---------- 7. 软链到 PATH ----------
step "建立命令软链: $LINK_PATH"
ln -sf "$VENV_BIN" "$LINK_PATH"
c_green "✓ llcode 命令已软链到 $LINK_PATH"

# 检查 PATH
if ! echo "$PATH" | tr ':' '\n' | grep -qx "$BIN_DIR"; then
  c_yellow "⚠️  $BIN_DIR 不在 PATH 中。请把下面这行追加到你的 shell 配置:"
  echo
  echo "    export PATH=\"$BIN_DIR:\$PATH\""
  echo
  c_dim "(bash → ~/.bashrc, zsh → ~/.zshrc, fish → config.fish)"
fi

# ---------- 8. 首次体检 + 初始化 ----------
step "首次体检"
"$LINK_PATH" doctor || true

step "首次初始化 (交互式向导)"
c_dim "提示：填 LLM provider/key，留空可后面再用 \`llcode models add\` 补"
"$LINK_PATH" init --wizard || c_yellow "向导跳过或失败，可稍后手动跑 \`llcode init --wizard\`"

# ---------- 9. 完成 ----------
echo
c_green "════════════════════════════════════════"
c_green "  ✓ LLCode 安装完成"
c_green "════════════════════════════════════════"
echo
echo "  开始用："
echo "    llcode chat        # 进入终端聊天"
echo "    llcode ui          # 启动本地 API 服务"
echo "    llcode doctor      # 一键体检"
echo "    llcode --help      # 查看所有命令"
echo
echo "  升级："
echo "    llcode upgrade     # 拉最新代码并重装依赖"
echo
echo "  卸载："
echo "    rm -rf $INSTALL_ROOT && rm -f $LINK_PATH"
echo
