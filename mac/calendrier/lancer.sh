#!/bin/bash
# Lance le pont avec l'app Calendrier (appelé par atelier.command).
#
# Compile Calendrier.swift si besoin, puis démarre le petit serveur en
# arrière-plan s'il ne répond pas déjà. Au premier lancement, macOS demande
# l'accès à Calendrier : accepter. Journal : ~/Library/Logs/Atelier/calendrier.log
set -e
ICI="$(cd "$(dirname "$0")" && pwd)"
RACINE="$(cd "$ICI/../.." && pwd)"
# Une petite app (sans icône dans le Dock) plutôt qu'un simple binaire : macOS
# attribue alors la demande d'accès à « Calendrier de l'atelier » elle-même,
# d'où qu'on la lance. Lancé depuis une autre app (ex. Claude), un binaire nu
# se voyait refuser l'accès sans qu'aucune fenêtre ne s'affiche.
# Compilée dans build/, puis installée hors de ~/Documents : macOS refuse de
# lancer une app rangée dans un dossier protégé (« Launchd job spawn failed »).
CONSTRUITE="$ICI/build/CalendrierAtelier.app"
APP="$HOME/Library/Application Support/Atelier/CalendrierAtelier.app"
BIN="$CONSTRUITE/Contents/MacOS/calendrier-atelier"
LOG="$HOME/Library/Logs/Atelier/calendrier.log"
PORT=8765

JETON=$(grep -E '^CALENDRIER_TOKEN=' "$RACINE/.env" 2>/dev/null | tail -1 | cut -d= -f2-)
if [ ${#JETON} -lt 16 ]; then
    echo "Calendrier : pas de CALENDRIER_TOKEN dans .env, pont non lancé."
    exit 0
fi

ETAT=$(curl -sf -m 2 -H "X-Atelier-Token: $JETON" "http://127.0.0.1:$PORT/etat" 2>/dev/null || true)
if echo "$ETAT" | grep -q '"autorise"'; then
    exit 0   # déjà lancé, accès accordé
fi
# Lancé mais sans accès (ou ancienne version) : on le remplace pour redemander
pkill -f "calendrier-atelier" 2>/dev/null && sleep 1 || true

if [ ! -x "$BIN" ] || [ "$ICI/Calendrier.swift" -nt "$BIN" ] || [ "$ICI/Info.plist" -nt "$BIN" ]; then
    echo "Calendrier : compilation du pont…"
    mkdir -p "$CONSTRUITE/Contents/MacOS"
    cp "$ICI/Info.plist" "$CONSTRUITE/Contents/Info.plist"
    OPTIONS=(-O -swift-version 5 "$ICI/Calendrier.swift" -o "$BIN"
             -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker "$ICI/Info.plist")
    if ! swiftc "${OPTIONS[@]}" 2>"$ICI/build/compilation.log"; then
        # Bug connu des Command Line Tools : deux module maps déclarent
        # SwiftBridging. On masque le doublon pour cette compilation seulement.
        DOUBLON=/Library/Developer/CommandLineTools/usr/include/swift/module.modulemap
        : > "$ICI/build/vide.modulemap"
        cat > "$ICI/build/overlay.yaml" <<EOF
{ "version": 0, "case-sensitive": "false", "roots": [ { "type": "directory", "name": "$(dirname "$DOUBLON")", "contents": [ { "type": "file", "name": "module.modulemap", "external-contents": "$ICI/build/vide.modulemap" } ] } ] }
EOF
        swiftc -vfsoverlay "$ICI/build/overlay.yaml" -Xcc -ivfsoverlay -Xcc "$ICI/build/overlay.yaml" \
            "${OPTIONS[@]}" 2>"$ICI/build/compilation.log" || {
            echo "Calendrier : la compilation a échoué (voir mac/calendrier/build/compilation.log)."
            exit 0
        }
    fi
    codesign --force --sign - "$CONSTRUITE" 2>/dev/null || true
fi

# Installer (ou mettre à jour) la copie lancée
if [ ! -d "$APP" ] || [ "$BIN" -nt "$APP/Contents/MacOS/calendrier-atelier" ]; then
    mkdir -p "$(dirname "$APP")"
    rm -rf "$APP"
    cp -R "$CONSTRUITE" "$APP"
fi
mkdir -p "$(dirname "$LOG")"

open -g -n "$APP" --env CALENDRIER_TOKEN="$JETON" --env CALENDRIER_PORT="$PORT" \
    --stdout "$LOG" --stderr "$LOG" --args --demander
echo "Calendrier : pont lancé. Si macOS demande l'accès de « Calendrier de l'atelier » à tes calendriers, accepte."
