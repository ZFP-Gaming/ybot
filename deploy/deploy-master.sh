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

connected_to_discord() {
    local cid=$1 started
    started=$(docker inspect --format '{{.State.StartedAt}}' "$cid") &&
        [[ $(docker inspect --format '{{.State.Running}}' "$cid") == true ]] &&
        docker logs --since "$started" "$cid" 2>&1 | grep -F 'Ybot conectado a Discord' >/dev/null
}

wait_for_discord() {
    local cid i
    cid=$(docker compose ps -q bot) || return 1
    [[ -n $cid ]] || return 1
    for ((i=0; i<60; i++)); do
        if connected_to_discord "$cid"; then
            return 0
        fi
        sleep 1
    done
    return 1
}

# Capture the actual image before build moves Compose's local image tag.
previous_sha=
previous_ref=
if [[ -f $state/deployed-sha ]]; then
    read -r previous_sha <"$state/deployed-sha"
    if [[ ! $previous_sha =~ ^[0-9a-f]{40}$ ]] || ! "${repo[@]}" cat-file -e "$previous_sha^{commit}"; then
        echo 'No se encontró el commit confirmado. No se reemplazó el bot.' >&2
        exit 1
    fi
    if [[ $("${repo[@]}" rev-parse HEAD) == "$previous_sha" ]]; then
        previous_cid=$(docker compose ps -q bot)
        if [[ -n $previous_cid ]] && connected_to_discord "$previous_cid"; then
            previous_id=$(docker inspect --format '{{.Image}}' "$previous_cid")
            previous_ref=$(docker inspect --format '{{.Config.Image}}' "$previous_cid")
            docker image tag "$previous_id" ybot-deploy:rollback
        fi
    fi
fi

restore_bot() {
    if [[ -n $previous_ref ]]; then
        docker image tag ybot-deploy:rollback "$previous_ref" || return 1
    else
        # Migration from the old deployer after a failed checkout/replacement.
        docker compose build bot || return 1
    fi
    docker compose up -d --no-build --no-deps --pull never bot && wait_for_discord
}

replacing=0
on_exit() {
    local rc=$?
    if (( rc != 0 )); then
        if [[ -z $previous_sha ]]; then
            echo 'No hay un despliegue confirmado al cual volver.' >&2
        elif ! "${repo[@]}" checkout -q --detach --force "$previous_sha"; then
            echo 'ERROR: no se pudo restaurar el checkout anterior.' >&2
        elif (( replacing )); then
            if restore_bot; then
                echo "Rollback conectado a Discord: $previous_sha" >&2
            else
                echo "ERROR: rollback de $previous_sha no confirmado. Revisa el VPS." >&2
            fi
        fi
    fi
    exit "$rc"
}
trap on_exit EXIT
trap 'exit 1' HUP INT TERM
"${repo[@]}" checkout -q --detach --force "$sha"
docker compose config --quiet
docker compose build bot
replacing=1
docker compose up -d --no-build bot
if ! wait_for_discord; then
    echo 'El bot no confirmó la conexión a Discord. Revisa los logs en el VPS.' >&2
    exit 1
fi
printf '%s\n' "$sha" >"$state/deployed-sha.new"
mv "$state/deployed-sha.new" "$state/deployed-sha"
trap - EXIT HUP INT TERM
echo "Desplegado y conectado a Discord: $sha"
