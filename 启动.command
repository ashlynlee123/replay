#!/bin/bash
cd "$(dirname "$0")"
echo "============================================"
echo "  Replay 启动中..."
echo "============================================"

# 找 Python（python3 优先）
PY=$(command -v python3 || command -v python)
if [ -z "$PY" ]; then
    echo "[错误] 没找到 Python。"
    echo "请先安装 Python：https://www.python.org/downloads/"
    echo "或用 Homebrew：brew install python"
    read -p "按回车关闭..."
    exit 1
fi

# 建虚拟环境
if [ ! -f ".venv/bin/python" ]; then
    echo "[1/4] 首次运行，正在创建虚拟环境..."
    "$PY" -m venv .venv
    if [ $? -ne 0 ]; then
        echo "[错误] 创建虚拟环境失败。"
        read -p "按回车关闭..."
        exit 1
    fi
fi

# 装依赖
echo "[2/4] 检查依赖..."
.venv/bin/python -m pip install -r requirements.txt -q

# 启动
echo "[3/3] 启动..."
echo ""
echo "注意：首次使用全局热键，macOS 会要求在"
echo "系统设置 > 隐私与安全性 > 辅助功能 中授权终端/Python。"
echo "不授权也能用——直接在网页上传截图或录音即可。"
echo ""
.venv/bin/python app.py
read -p "按回车关闭..."
