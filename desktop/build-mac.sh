#!/bin/bash
# 在 Mac 上一键构建 dmg（Apple Silicon 默认，Intel 传 x64）。
# 前置：装好 Node.js 20+（https://nodejs.org）。
set -e
cd "$(dirname "$0")"
ARCH="${1:-arm64}"
if ! command -v node >/dev/null; then
  echo "没找到 Node.js，请先到 https://nodejs.org 安装 LTS 版，再重跑这个脚本。"
  exit 1
fi
npm install --no-audit --no-fund
if [ "$ARCH" = "x64" ]; then
  npm run build:mac-x64
else
  npm run build:mac
fi
echo ""
echo "构建完成，dmg 在 ../dist/ 里。"
echo "未签名提示：第一次打开请右键点应用 → 打开（Gatekeeper 会拦双击）。"
