#!/bin/sh
# Sauvegarde quotidienne de la base (service db-backup de docker-compose.yml).
#
# Ce que l'ancienne boucle faisait mal (déc. 2026) : quand Docker Desktop
# relançait les conteneurs tous ensemble, pg_dump partait avant que Postgres
# accepte les connexions (« Connection refused »). `pg_dump | gzip > f && …` ne
# regardait que le code de sortie de gzip : un fichier vide de 20 octets prenait
# le nom d'une sauvegarde, et la purge à 14 jours effaçait quand même les bonnes.
#
# Maintenant :
#   - on attend que Postgres réponde avant de lancer le dump ;
#   - le dump s'écrit dans un fichier temporaire, gardé seulement si pg_dump a
#     réussi, que l'archive est lisible et que le dump se termine normalement ;
#   - on ne purge qu'après une sauvegarde valide, et jamais les GARDER_MIN
#     sauvegardes valides les plus récentes ;
#   - un échec est retenté une heure plus tard au lieu du lendemain.
#
# UNE_FOIS=1 : une seule passe (tests), code de sortie 0 si la sauvegarde est valide.

set -u

DOSSIER="${DOSSIER:-/backups}"
PGHOST="${PGHOST:-postgres}"
PGUSER="${PGUSER:-orchestrator_user}"
PGDATABASE="${PGDATABASE:-orchestrator}"
GARDER_JOURS="${GARDER_JOURS:-14}"
GARDER_MIN="${GARDER_MIN:-3}"
ATTENTE_MAX="${ATTENTE_MAX:-300}"      # secondes d'attente de Postgres
PAUSE_OK="${PAUSE_OK:-86400}"
PAUSE_ECHEC="${PAUSE_ECHEC:-3600}"
export PGHOST PGUSER PGDATABASE

journal() { echo "backup: $*"; }

attendre_postgres() {
    attendu=0
    until pg_isready -q -h "$PGHOST" -U "$PGUSER" -d "$PGDATABASE"; do
        if [ "$attendu" -ge "$ATTENTE_MAX" ]; then
            return 1
        fi
        sleep 5
        attendu=$((attendu + 5))
    done
}

# Une sauvegarde valide : archive lisible, et pg_dump a écrit sa ligne de fin.
est_valide() {
    gunzip -t "$1" 2>/dev/null || return 1
    gunzip -c "$1" | tail -n 20 | grep -q -- '-- PostgreSQL database dump complete'
}

sauvegarder() {
    cible="$DOSSIER/orchestrator-$(date +%Y%m%d-%H%M).sql.gz"
    tmp="$DOSSIER/.en-cours.sql.gz.tmp"
    rm -f "$tmp"

    if ! attendre_postgres; then
        journal "ÉCHEC — Postgres injoignable après ${ATTENTE_MAX} s ; rien n'est purgé"
        return 1
    fi
    if ! (set -o pipefail; pg_dump --no-password | gzip > "$tmp"); then
        rm -f "$tmp"
        journal "ÉCHEC — pg_dump a échoué ; rien n'est purgé"
        return 1
    fi
    if ! est_valide "$tmp"; then
        rm -f "$tmp"
        journal "ÉCHEC — dump incomplet ou illisible ; rien n'est purgé"
        return 1
    fi
    mv "$tmp" "$cible"
    journal "$cible ($(wc -c < "$cible") octets)"
}

# Les sauvegardes valides, de la plus récente à la plus ancienne.
valides_recentes() {
    ls -1t "$DOSSIER"/orchestrator-*.sql.gz 2>/dev/null | while read -r f; do
        est_valide "$f" && echo "$f"
    done
}

purger() {
    # Sauvegardes valides : au-delà des GARDER_MIN plus récentes, celles de plus de GARDER_JOURS jours
    valides_recentes | tail -n +"$((GARDER_MIN + 1))" | while read -r f; do
        if [ -n "$(find "$f" -mtime +"$GARDER_JOURS")" ]; then
            rm -f "$f" && journal "purge : $f"
        fi
    done
    # Fichiers ratés laissés par l'ancienne boucle (archives vides de 20 octets)
    for f in "$DOSSIER"/orchestrator-*.sql.gz; do
        [ -e "$f" ] || continue
        if ! est_valide "$f" && [ -n "$(find "$f" -mtime +"$GARDER_JOURS")" ]; then
            rm -f "$f" && journal "purge (invalide) : $f"
        fi
    done
}

passe() {
    if sauvegarder; then
        purger
        return 0
    fi
    return 1
}

if [ "${UNE_FOIS:-0}" = "1" ]; then
    passe
    exit $?
fi

while true; do
    if passe; then
        sleep "$PAUSE_OK"
    else
        journal "nouvel essai dans $((PAUSE_ECHEC / 60)) min"
        sleep "$PAUSE_ECHEC"
    fi
done
