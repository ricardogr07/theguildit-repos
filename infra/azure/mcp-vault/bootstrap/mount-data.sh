#!/usr/bin/env bash
# Only the attached, retained Azure LUN 0 may hold demo state.
set -euo pipefail
disk=/dev/disk/azure/scsi1/lun0
root=/srv/guildit-demo
for ((attempt=0; attempt<120; attempt++)); do
    [[ -b "$disk" ]] && break
    sleep 2
done
[[ -b "$disk" ]] || { echo 'Required Azure data LUN 0 is missing' >&2; exit 1; }
[[ $(lsblk -dn -o TYPE "$disk") == disk ]] || exit 1
[[ $(lsblk -nr -o NAME "$disk" | wc -l) == 1 ]] || {
    echo 'Partitioned LUN 0 is not managed by this bootstrap' >&2; exit 1;
}
fresh=false
fstype=$(blkid -p -s TYPE -o value "$disk" || true)
if [[ -z "$fstype" ]]; then
    # Missing recognizable signatures alone does NOT prove a disk is blank.
    [[ -z $(wipefs --no-act --noheadings --output TYPE "$disk") ]] || exit 1
    size=$(blockdev --getsize64 "$disk")
    cmp --silent --bytes="$size" "$disk" /dev/zero || {
        echo 'Refusing to format nonzero or unreadable LUN 0' >&2; exit 1;
    }
    mkfs.ext4 -q -L GUILDIT_DEMO "$disk"
    fresh=true
else
    [[ "$fstype" == ext4 && $(blkid -s LABEL -o value "$disk") == GUILDIT_DEMO ]] || {
        echo 'Refusing unknown filesystem on LUN 0' >&2; exit 1;
    }
    [[ $(wipefs --no-act --noheadings --output TYPE "$disk" | sort -u) == ext4 ]] || {
        echo 'Refusing additional unknown signatures on LUN 0' >&2; exit 1;
    }
fi
uuid=$(blkid -s UUID -o value "$disk")
[[ "$uuid" =~ ^[0-9a-fA-F-]{36}$ ]] || exit 1
mkdir -p "$root"
if mountpoint -q "$root"; then
    [[ $(findmnt -n -o UUID --target "$root") == "$uuid" ]] || exit 1
else
    # Do not hide accidental writes made while the retained disk was absent.
    [[ -z $(find "$root" -mindepth 1 -maxdepth 1 -print -quit) ]] || exit 1
    mount -t ext4 -o defaults "UUID=$uuid" "$root"
fi
if "$fresh"; then
    printf '%s\n' 'guildit-demo-v1' > "$root/.guildit-managed"
fi
if [[ $(cat "$root/.guildit-managed" 2>/dev/null) != guildit-demo-v1 ]]; then
    umount "$root"
    echo 'Filesystem lacks the managed demo marker' >&2
    exit 1
fi
entry="UUID=$uuid $root ext4 defaults 0 2"
if grep -Eq '[[:space:]]/srv/guildit-demo[[:space:]]' /etc/fstab; then
    grep -Fxq "$entry" /etc/fstab || exit 1
else
    printf '%s\n' "$entry" >> /etc/fstab
fi
chmod 0755 "$root"
install -d -o root -g root -m 0700 "$root/secrets" "$root/state"
install -d -m 0755 "$root/data"
