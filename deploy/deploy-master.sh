#!/bin/bash
# Install outside the checkout as /usr/local/sbin/ybot-deploy (root-owned).
set -euo pipefail
umask 077

if [[ ! ${SSH_ORIGINAL_COMMAND:-} =~ ^deploy\ ([0-9a-f]{40})$ ]]; then
    echo 'Expected: deploy <full commit SHA>' >&2
    exit 2
fi
sha=${BASH_REMATCH[1]}
state=/var/lib/ybot-deploy
app=/opt/ybot
exec 9>"$state/lock"
flock -w 300 9

repo=(git --git-dir="$state/repo.git" --work-tree="$app")
"${repo[@]}" fetch -q --no-tags origin +refs/heads/master:refs/remotes/origin/master
if [[ $("${repo[@]}" rev-parse refs/remotes/origin/master) != "$sha" ]]; then
    echo 'Omitido: hay otra revisión en master.'
    exit 0
fi

# Never let a checkout replace host-managed credentials or media.
for path in .env sound_effects; do
    if [[ -n $("${repo[@]}" ls-tree "$sha" -- "$path") ]]; then
        echo "El repositorio no debe versionar $path" >&2
        exit 1
    fi
done
cd "$app"
test -s .env
"${repo[@]}" checkout -q --detach --force "$sha"
docker compose config --quiet
# Build before replacing the running bot. Never stop or remove its Redis volume.
docker compose build bot
docker compose up -d

cid=$(docker compose ps -q bot)
test -n "$cid"
for ((i=0; i<60; i++)); do
    started=$(docker inspect --format '{{.State.StartedAt}}' "$cid")
    if [[ $(docker inspect --format '{{.State.Running}}' "$cid") == true ]] &&
        docker logs --since "$started" "$cid" 2>&1 | grep -F 'Ybot conectado a Discord' >/dev/null; then
        printf '%s\n' "$sha" >"$state/deployed-sha"
        echo "Desplegado y conectado a Discord: $sha"
        exit 0
    fi
    sleep 1
done
echo 'El bot no confirmó la conexión a Discord. Revisa los logs en el VPS.' >&2
exit 1
