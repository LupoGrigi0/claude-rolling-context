#!/usr/bin/env bash
# Install Ferry (rolling context, curation=ferry) for ONE mind, AS THAT USER.
#
# Config: ~/preferences.json "ferry" block, the ONE source -- see
# hooks/ferry_config.py. A port is REQUIRED; there is no shared default.
# Honours CLAUDE_CONFIG_DIR for settings.json and the plugin link.
# No root, no service manager: Claude Code's SessionStart hook starts the proxy.
#
# Pure stdlib — no pip install needed. Just requires Python 3.7+.

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROXY_DIR="$SCRIPT_DIR/proxy"

echo "=== Ferry Installer ==="
echo ""

# 1. Check Python is available
echo "[1/4] Checking Python..."
if command -v python3 &>/dev/null; then PY_CMD="python3"
elif command -v python &>/dev/null; then PY_CMD="python"
else
    echo "  ERROR: Python not found. Install Python 3.7+ and try again."
    exit 1
fi
echo "  Found $($PY_CMD --version 2>&1) (pure stdlib — no pip install needed)"
CONF="$PY_CMD $SCRIPT_DIR/hooks/ferry_config.py"

# 2. Resolve config from the one declared source. Refuses (writes nothing) with
# no port, or if settings.json already routes this mind away from Anthropic and
# preferences.json does not name ferry "upstream".
echo "[2/4] Resolving Ferry config (~/preferences.json \"ferry\")..."
$CONF install || { echo "  Install NOT complete."; exit 1; }
CONFIG_OUT=$($CONF env)     # set -e: a resolver that crashed stops the install
eval "$CONFIG_OUT"
CLAUDE_DIR="$FERRY_CONFIG_DIR"

# 3. Register the SessionStart hook in settings.json -- that is what restarts a
# dead proxy. (A plugin symlink is NOT loaded by this Claude Code: Cairn measured
# it, 2026-11-16. An old link from an earlier install is removed if it is ours.)
echo "[3/4] Registering Ferry's SessionStart hook..."
$CONF register-hook || { echo "  could not register the hook"; exit 1; }
PLUGIN_LINK="$CLAUDE_DIR/plugins/rolling-context"
if [ -L "$PLUGIN_LINK" ] && [ -f "$(readlink -f "$PLUGIN_LINK")/hooks/start-proxy.sh" ]; then
    rm -f "$PLUGIN_LINK"
    echo "  removed the old, unloaded plugin link"
fi
# Every curated prefix tells the mind to run a bare `ferry-fetch`.
mkdir -p "$HOME/.local/bin"
ln -sf "$SCRIPT_DIR/bin/ferry-fetch" "$HOME/.local/bin/ferry-fetch"
echo "  ferry-fetch linked at $HOME/.local/bin/ferry-fetch"
case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) echo "  WARNING: $HOME/.local/bin is not on PATH -- add it, or the mind's"
       echo "           ferry-fetch (named in every curated prefix) is 'command not found'." ;;
esac

# 4. Start + verify the proxy, through the ONE launcher (the SessionStart hook).
# It points ANTHROPIC_BASE_URL at the port only after its own pid holds it.
echo "[4/4] Starting proxy on port $ROLLING_CONTEXT_PORT..."
bash "$SCRIPT_DIR/hooks/start-proxy.sh" || { echo "  Install NOT complete."; exit 1; }
echo "  Proxy verified on port $ROLLING_CONTEXT_PORT; ANTHROPIC_BASE_URL points at it."

echo ""
echo "=== Installation Complete ==="
echo ""
echo "  ROLLING_CONTEXT_PORT     = $ROLLING_CONTEXT_PORT"
echo "  ROLLING_CONTEXT_UPSTREAM = $ROLLING_CONTEXT_UPSTREAM"
echo "  FERRY_DATA               = $FERRY_DATA"
echo "  settings.json            = $($CONF settings-path 2>/dev/null || echo "$CLAUDE_DIR/settings.json")"
echo ""
if [ -z "${FERRY_ALERT_TO:-}" ]; then
    echo "  NOTE: no \"alert_to\" in your ferry block. Watchdog alerts will reach only this"
    echo "        mind -- which, if its Ferry is broken, may not be able to act. Name a human"
    echo "        steward (their HACS id) as \"alert_to\"."
fi
if [ -n "${FERRY_UPSTREAM_KEY_FILE:-}" ]; then
    # The FORMAT, never the value (Forge, 2026-12-10).
    if grep -qE '^[A-Za-z_][A-Za-z0-9_.-]*=' "$FERRY_UPSTREAM_KEY_FILE" 2>/dev/null; then
        echo "  upstream key file: NAME=key format (Ferry sends only the part after '=')"
    else
        echo "  upstream key file: bare key format"
    fi
fi
if [ -n "${FERRY_UPSTREAM_KEY_FILE:-}" ] && [ -n "$(find "$FERRY_UPSTREAM_KEY_FILE" -perm /044 2>/dev/null)" ]; then
    echo "  WARNING: $FERRY_UPSTREAM_KEY_FILE is readable by other users. It is a secret: chmod 600 it."
fi
echo "Prove it once:  python3 $SCRIPT_DIR/tools/ferry-canary"
echo "No restart needed: the running session re-reads settings.json; check tail $FERRY_DATA/metrics.csv."
