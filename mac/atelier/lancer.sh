#!/bin/bash
# Lance l'app « Atelier » (appelé par atelier.command) : l'icône dans la barre
# des menus, qui ouvre la conversation, et le pont avec l'app Calendrier.
#
# Compile Atelier.swift si besoin, installe l'app hors de ~/Documents (macOS
# refuse de lancer une app rangée dans un dossier protégé : « Launchd job
# spawn failed ») et la démarre si elle ne tourne pas déjà. Au premier
# lancement, macOS demande l'accès à Calendrier : accepter.
# Journal : ~/Library/Logs/Atelier/atelier.log
set -e
ICI="$(cd "$(dirname "$0")" && pwd)"
RACINE="$(cd "$ICI/../.." && pwd)"
CONSTRUITE="$ICI/build/Atelier.app"
BIN="$CONSTRUITE/Contents/MacOS/Atelier"
APP="$HOME/Library/Application Support/Atelier/Atelier.app"
LOG="$HOME/Library/Logs/Atelier/atelier.log"
PORT=8765
VERSION=$(grep -E '^let VERSION = ' "$ICI/Atelier.swift" | awk '{print $4}')

JETON=$(grep -E '^CALENDRIER_TOKEN=' "$RACINE/.env" 2>/dev/null | tail -1 | cut -d= -f2-)
if [ ${#JETON} -lt 16 ]; then
    echo "Atelier : pas de CALENDRIER_TOKEN dans .env, app non lancée."
    exit 0
fi

# 1. Compiler si le source a changé
if [ ! -x "$BIN" ] || [ "$ICI/Atelier.swift" -nt "$BIN" ] || [ "$ICI/Info.plist" -nt "$BIN" ]; then
    echo "Atelier : compilation de l'app…"
    mkdir -p "$CONSTRUITE/Contents/MacOS"
    cp "$ICI/Info.plist" "$CONSTRUITE/Contents/Info.plist"
    OPTIONS=(-O -swift-version 5 "$ICI/Atelier.swift" -o "$BIN"
             -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$ICI/Info.plist")
    if ! swiftc "${OPTIONS[@]}" 2>"$ICI/build/compilation.log"; then
        # Bug connu des Command Line Tools : deux module maps déclarent
        # SwiftBridging. On masque le doublon pour cette compilation seulement.
        DOUBLON=/Library/Developer/CommandLineTools/usr/include/swift/module.modulemap
        : > "$ICI/build/vide.modulemap"
        cat > "$ICI/build/overlay.yaml" <<FIN
{ "version": 0, "case-sensitive": "false", "roots": [ { "type": "directory", "name": "$(dirname "$DOUBLON")", "contents": [ { "type": "file", "name": "module.modulemap", "external-contents": "$ICI/build/vide.modulemap" } ] } ] }
FIN
        swiftc -vfsoverlay "$ICI/build/overlay.yaml" -Xcc -ivfsoverlay -Xcc "$ICI/build/overlay.yaml" \
            "${OPTIONS[@]}" 2>"$ICI/build/compilation.log" || {
            echo "Atelier : la compilation a échoué (voir mac/atelier/build/compilation.log)."
            exit 0
        }
    fi
    codesign --force --sign - "$CONSTRUITE" 2>/dev/null || true
fi

# 2. Déjà lancée, à jour et autorisée : rien à faire
ETAT=$(curl -sf -m 2 -H "X-Atelier-Token: $JETON" "http://127.0.0.1:$PORT/etat" 2>/dev/null || true)
if echo "$ETAT" | grep -q "\"version\":$VERSION" && [ ! "$BIN" -nt "$APP/Contents/MacOS/Atelier" ]; then
    exit 0
fi

# 3. Remplacer ce qui tourne (ancienne version, ancien pont Calendrier seul)
pkill -f "calendrier-atelier" 2>/dev/null || true
pkill -f "Atelier.app/Contents/MacOS/Atelier" 2>/dev/null || true
sleep 1
rm -rf "$HOME/Library/Application Support/Atelier/CalendrierAtelier.app"

if [ ! -d "$APP" ] || [ "$BIN" -nt "$APP/Contents/MacOS/Atelier" ]; then
    mkdir -p "$(dirname "$APP")"
    rm -rf "$APP"
    cp -R "$CONSTRUITE" "$APP"
fi
mkdir -p "$(dirname "$LOG")"
open -g -n "$APP" --env CALENDRIER_TOKEN="$JETON" --env CALENDRIER_PORT="$PORT" \
    --env ATELIER_URL="http://localhost:5173/conversation" --stdout "$LOG" --stderr "$LOG"
echo "Atelier : l'icône est dans la barre des menus (tasse de café). Si macOS demande l'accès à Calendrier, accepte."
