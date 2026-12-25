#!/bin/zsh
# =============================================================================
# Tonverk Sample Manager — macOS 一鍵啟動 Command 檔
# 直接在 Finder 雙擊即可啟動視窗版獨立 App
# =============================================================================

set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

# 自動尋找已安裝 PySide6 的 Python 3（優先檢查專案本機虛擬環境）
PYTHON_BIN=""
for candidate in \
    "$SCRIPT_DIR/.venv/bin/python3" \
    "$SCRIPT_DIR/venv/bin/python3" \
    "/opt/homebrew/bin/python3" \
    "/usr/local/bin/python3" \
    "$(command -v python3 2>/dev/null || true)"; do
    if [[ -n "$candidate" && -x "$candidate" ]]; then
        if "$candidate" -c "import PySide6" >/dev/null 2>&1; then
            PYTHON_BIN="$candidate"
            break
        fi
    fi
done

if [[ -z "$PYTHON_BIN" ]]; then
    echo "=========================================================="
    echo "[錯誤] 找不到已安裝 PySide6 的 Python 3 環境。"
    echo "請執行以下指令安裝後再雙擊本檔案："
    echo "    pip3 install PySide6"
    echo "=========================================================="
    read -k 1 "?按任意鍵關閉視窗..."
    exit 1
fi

echo "正在啟動 Tonverk Sample Manager..."
echo "Python: $PYTHON_BIN"
"$PYTHON_BIN" "$SCRIPT_DIR/app.py"
