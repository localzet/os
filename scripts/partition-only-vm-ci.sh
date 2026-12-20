#!/bin/bash
# Direct-kernel scratch proof, not an installer path or UEFI evidence.
set -euo pipefail
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted ]]
: "${RUNNER_TEMP:?}"
work=$(mktemp -d "$RUNNER_TEMP/lz-partition-vm.XXXXXXXX")
make_fixture=$(python3 scripts/build-partition-only-gpt-fixture.py --scratch-parent "$work")
raw="$make_fixture/fixture.raw"
[[ -f $raw && ! -L $raw && $(realpath -- "$raw") == "$work"/partition-only-*/fixture.raw ]]
mapfile -t geometry < <(python3 - "$make_fixture/manifest.json" <<'PY'
import json,sys
m=json.load(open(sys.argv[1]))
assert m['purpose']=='synthetic-gpt-fixture-not-a-bootable-os'
for p in (m['partitions'][1],m['partitions'][3]):
 print(p['uuid'].lower())
 print(p['start'])
 print(p['size'])
PY
)
(( ${#geometry[@]} == 6 ))
protected_uuid=${geometry[0]}
target_uuid=${geometry[3]}
target_start=${geometry[4]}
target_size=${geometry[5]}
fs_build() {
    local role=$1 sectors=$2 target=$3
    mkdir -p "$work/$role"/{bin,sbin,proc,sys,dev,etc}
    install -m 0755 "$(command -v busybox)" "$work/$role/bin/busybox"
    printf '%s\n' "$role" >"$work/$role/etc/lz-fixture-role"
    printf '%s %s %s\n' "$target_uuid" "$target_start" "$target_size" >"$work/$role/etc/lz-fixture-target"
    cat >"$work/$role/sbin/lz-proof-init" <<'INIT'
#!/bin/busybox sh
set -eu
b=/bin/busybox
stop() { "$b" poweroff -f; }
trap stop EXIT
role=$("$b" cat /etc/lz-fixture-role)
echo "LZ_FIXTURE_ROOT=$role"
case " $("$b" cat /proc/cmdline) " in
 *' lz_fixture_write=1 '*)
   [ "$role" = protected ]
   [ "$("$b" cat /sys/class/dmi/id/sys_vendor)" = LocalzetFixture ]
   read -r partuuid start size </etc/lz-fixture-target
   [ "$("$b" readlink -f "/dev/disk/by-partuuid/$partuuid")" = /dev/vda4 ]
   [ "$("$b" cat /sys/class/block/vda4/start)" = "$start" ]
   [ "$("$b" cat /sys/class/block/vda4/size)" = "$size" ]
   [ "$("$b" cat /sys/class/block/vdb/size)" = "$size" ]
   [ "$("$b" cat /sys/class/block/vdb/ro)" = 1 ]
   [ -b /dev/vda4 ] && [ -b /dev/vdb ]
   ! "$b" grep -q '^/dev/vda4 ' /proc/mounts
   [ $(( size % 2048 )) = 0 ]
   "$b" dd if=/dev/vdb of=/dev/vda4 bs=1048576 count=$((size / 2048))
   "$b" sync
   echo LZ_FIXTURE_GUEST_WRITE_OK
   ;;
esac
INIT
    chmod 0755 "$work/$role/sbin/lz-proof-init"
    truncate -s "$(( sectors * 512 ))" "$target"
    mke2fs -q -F -t ext4 -d "$work/$role" "$target"
    e2fsck -fn "$target"
}
fs_build protected "${geometry[2]}" "$work/protected.ext4"
fs_build target "$target_size" "$work/target.ext4"
# Fixture preparation, never a physical drive. Capture baseline only after this setup.
dd if="$work/protected.ext4" of="$raw" bs=512 seek="${geometry[1]}" conv=notrunc status=none
offset=$(( target_start * 512 )); length=$(( target_size * 512 ))
evidence() { python3 scripts/capture-partition-fixture-evidence.py "$raw" "$offset" "$length"; }
evidence >"$work/before.json"
kernel=$(find /boot -maxdepth 1 -name 'vmlinuz-*-generic' -type f | sort -V | tail -1)
[[ -n "$kernel" ]]
initrd="/boot/initrd.img-${kernel##*vmlinuz-}"
sudo install -m 0644 "$kernel" "$work/kernel"
sudo install -m 0644 "$initrd" "$work/initrd"
boot() {
    local label=$1 partuuid=$2
    shift 2
    local mode=on flag=
    local -a payload=()
    if [[ $label == writer ]]; then
        mode=off
        flag='lz_fixture_write=1'
        payload=(-drive "file=$work/target.ext4,format=raw,if=virtio,readonly=on")
    fi
    local log="$RUNNER_TEMP/lz-partition-${label}.log"
    timeout 110s qemu-system-x86_64 -machine accel=kvm:tcg -m 768 -smp 1 \
        -display none -monitor none -serial stdio -no-reboot -nic none \
        -smbios type=1,manufacturer=LocalzetFixture,product=partition-only \
        -kernel "$work/kernel" -initrd "$work/initrd" \
        -append "root=PARTUUID=$partuuid ro rootflags=noload console=ttyS0 init=/sbin/lz-proof-init $flag" \
        -drive "file=$raw,format=raw,if=virtio,readonly=$mode" "${payload[@]}" 2>&1 | tee "$log"
    tr -d '\r' <"$log" >"$work/$label.txt"
}
boot before "$protected_uuid"
grep -Fxq 'LZ_FIXTURE_ROOT=protected' "$work/before.txt"
boot writer "$protected_uuid"
grep -Fxq LZ_FIXTURE_GUEST_WRITE_OK "$work/writer.txt"
evidence >"$work/after.json"
cmp "$work/before.json" "$work/after.json"
cmp -n "$length" -i "$offset:0" "$raw" "$work/target.ext4"
boot target "$target_uuid"
grep -Fxq 'LZ_FIXTURE_ROOT=target' "$work/target.txt"
boot protected "$protected_uuid"
grep -Fxq 'LZ_FIXTURE_ROOT=protected' "$work/protected.txt"
evidence >"$work/final.json"
cmp "$work/before.json" "$work/final.json"
echo LZ_PARTITION_ONLY_SCRATCH_VM_OK
