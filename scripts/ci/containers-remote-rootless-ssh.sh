#!/usr/bin/env bash
set -Eeuo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
user="$(id -un)"
uid="$(id -u)"
port="${LOCALZET_REMOTE_TEST_PORT:-2222}"
runtime="${XDG_RUNTIME_DIR:-/run/user/$uid}"
socket="$runtime/docker.sock"
fixture_name="localzet-rootless-ci"
fixture_id=""
[[ "$uid" -gt 0 && "$port" =~ ^[0-9]+$ && "$port" -ge 1 && "$port" -le 65535 ]]

real_home="$HOME"
ssh_dir="$real_home/.ssh"
authorized_keys="$ssh_dir/authorized_keys"
identity="$ssh_dir/id_ed25519"
known_hosts="$ssh_dir/known_hosts"
work="$(mktemp -d)"
client_line=""
docker=(/usr/bin/docker --host "unix://$socket")

mkdir -p "$ssh_dir"
chmod 0700 "$ssh_dir"
if [[ -e "$identity" || -e "$identity.pub" || -e "$known_hosts" ]]; then
    echo "Refusing to overwrite a pre-existing SSH identity or known_hosts file in the CI runner home" >&2
    exit 2
fi
touch "$authorized_keys"
chmod 0600 "$authorized_keys"

cleanup() {
    if [[ -n "$fixture_id" && -S "$socket" ]]; then
        "${docker[@]}" container rm --force "$fixture_id" >/dev/null 2>&1 || true
    fi
    if [[ -s "$work/sshd.pid" ]]; then
        sudo kill "$(cat "$work/sshd.pid")" 2>/dev/null || true
    fi
    if [[ -n "$client_line" && -f "$authorized_keys" ]]; then
        grep -Fvx -- "$client_line" "$authorized_keys" > "$work/authorized_keys.cleaned" || true
        install -m 0600 "$work/authorized_keys.cleaned" "$authorized_keys"
    fi
    rm -f -- "$identity" "$identity.pub" "$known_hosts" "$known_hosts.tmp"
    HOME="$real_home" XDG_RUNTIME_DIR="$runtime" DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus" \
        PYTHONPATH="$repo/src" python3 -c 'from localzet.rootless_docker import change; print(change("stop"))' >/dev/null 2>&1 || true
    rm -rf -- "$work"
}
trap cleanup EXIT

export XDG_RUNTIME_DIR="$runtime"
export DBUS_SESSION_BUS_ADDRESS="unix:path=$runtime/bus"
export PYTHONPATH="$repo/src"
python3 -c 'from localzet.rootless_docker import change; print(change("start"))'
for attempt in $(seq 1 30); do
    [[ -S "$socket" ]] && break
    sleep 1
done
[[ -S "$socket" ]] || { echo "Rootless Docker socket did not appear: $socket" >&2; exit 2; }

# The preceding lifecycle job deliberately leaves only the immutable local
# fixture image and stops the daemon. Create a test-owned named container here
# so the remote adapter can exercise a real exited -> running -> exited cycle.
# Never replace a pre-existing container with the reserved test name.
if "${docker[@]}" container inspect "$fixture_name" >/dev/null 2>&1; then
    echo "Refusing to replace an existing $fixture_name container" >&2
    exit 2
fi
fixture_id="$("${docker[@]}" container run --detach --name "$fixture_name" --network none localzet-rootless-compose:fixture)"
[[ "$fixture_id" =~ ^[0-9a-f]{64}$ ]] || {
    echo "Docker did not return a full container ID for the remote SSH fixture" >&2
    exit 2
}
"${docker[@]}" container stop "$fixture_id" >/dev/null
fixture_state="$("${docker[@]}" container inspect --format '{{.State.Status}}' "$fixture_id")"
[[ "$fixture_state" == "exited" ]] || {
    echo "Remote SSH fixture did not enter the expected exited state" >&2
    exit 2
}

ssh-keygen -q -t ed25519 -N '' -C "localzet-rootless-ssh-client" -f "$identity"
client_line="$(cat "$identity.pub")"
printf '%s\n' "$client_line" >> "$authorized_keys"
ssh-keygen -q -t ed25519 -N '' -C "localzet-rootless-ssh-host" -f "$work/ssh_host_ed25519"

sudo install -d -m 0755 /run/sshd
cat > "$work/sshd_config" <<EOF
Port $port
ListenAddress 127.0.0.1
AddressFamily inet
HostKey $work/ssh_host_ed25519
PidFile $work/sshd.pid
AuthorizedKeysFile .ssh/authorized_keys
PubkeyAuthentication yes
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
AllowUsers $user
StrictModes yes
UsePAM yes
AllowTcpForwarding no
X11Forwarding no
PermitTunnel no
PermitTTY no
PermitUserEnvironment no
PrintMotd no
LogLevel VERBOSE
EOF
sudo /usr/sbin/sshd -t -f "$work/sshd_config"
sudo /usr/sbin/sshd -f "$work/sshd_config"

for attempt in $(seq 1 30); do
    if ssh-keyscan -T 1 -t ed25519 -p "$port" 127.0.0.1 > "$known_hosts.tmp" 2>/dev/null \
        && grep -Fq "[127.0.0.1]:$port" "$known_hosts.tmp"; then
        mv "$known_hosts.tmp" "$known_hosts"
        chmod 0600 "$known_hosts"
        break
    fi
    sleep 1
done
test -s "$known_hosts"
expected_fingerprint="$(ssh-keygen -lf "$work/ssh_host_ed25519.pub" | awk '{print $2}')"
actual_fingerprints="$(ssh-keygen -lf "$known_hosts" | awk '{print $2}' | sort -u)"
[[ "$actual_fingerprints" == "$expected_fingerprint" ]] || {
    echo "The scanned SSH host key does not match the generated test host key" >&2
    exit 2
}

unset SSH_AUTH_SOCK || true
ssh -F /dev/null -T -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10 \
    -o "UserKnownHostsFile=$known_hosts" -o GlobalKnownHostsFile=/dev/null \
    -o ClearAllForwardings=yes -o ForwardAgent=no -o ForwardX11=no \
    -p "$port" -l "$user" -- 127.0.0.1 \
    "/usr/bin/env -i PATH=/usr/bin:/bin LC_ALL=C.UTF-8 /usr/bin/docker --host unix://$socket container ls --all --no-trunc --format '{{json .}}'"

export LOCALZET_REMOTE_USER="$user" LOCALZET_REMOTE_PORT="$port"
python3 "$repo/scripts/ci/containers-remote-rootless-smoke.py"
