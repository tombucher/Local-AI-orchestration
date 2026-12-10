#!/bin/bash
# Lance le pont avec l'app Calendrier (appelé par atelier.command).
#
# Compile Calendrier.swift si besoin, puis démarre le petit serveur en
# arrière-plan s'il ne répond pas déjà. Au premier lancement, macOS demande
# l'accès à Calendrier : accepter. Journal : mac/calendrier/build/calendrier.log
set -e
ICI="$(cd "$(dirname "$0")" && pwd)"
RACINE="$(cd "$ICI/../.." && pwd)"
BIN="$ICI/build/calendrier-atelier"
PORT=8765

JETON=$(grep -E '^CALENDRIER_TOKEN=' "$RACINE/.env" 2>/dev/null | tail -1 | cut -d= -f2-)
if [ ${#JETON} -lt 16 ]; then
    echo "Calendrier : pas de CALENDRIER_TOKEN dans .env, pont non lancé."
    exit 0
fi

if curl -sf -m 2 -H "X-Atelier-Token: $JETON" "http://127.0.0.1:$PORT/etat" >/dev/null 2>&1; then
    exit 0   # déjà lancé
fi

if [ ! -x "$BIN" ] || [ "$ICI/Calendrier.swift" -nt "$BIN" ] || [ "$ICI/Info.plist" -nt "$BIN" ]; then
    echo "Calendrier : compilation du pont…"
    mkdir -p "$ICI/build"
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
fi

CALENDRIER_TOKEN="$JETON" CALENDRIER_PORT="$PORT" nohup "$BIN" --demander >> "$ICI/build/calendrier.log" 2>&1 &
echo "Calendrier : pont lancé (si macOS demande l'accès à Calendrier, accepte)."
