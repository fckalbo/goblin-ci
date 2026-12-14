#!/usr/bin/env bash
# G0: new libvirt guest on the same hypervisor as Amastan, not the same guest.
# IP default 192.168.122.80 — never .78 / .79.
set -euo pipefail

NAME="${GOBLIN_VM_NAME:-goblin-01}"
GOBLIN_IP="${GOBLIN_IP:-192.168.122.80}"
GOBLIN_MAC="${GOBLIN_MAC:-52:54:00:60:b1:10}"
RAM_MIB="${GOBLIN_RAM_MIB:-8192}"
VCPUS="${GOBLIN_VCPUS:-4}"
DISK_GB="${GOBLIN_DISK_GB:-40}"
BRIDGE_NET="${GOBLIN_NET:-default}"
SSH_PUB="${SSH_PUBKEY_FILE:-$HOME/.ssh/swg-vm-ed25519.pub}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMG_DIR="$ROOT/var/images"
SEED="$IMG_DIR/${NAME}-seed.iso"
CLOUD="$IMG_DIR/noble-server-cloudimg-amd64.img"
DISK="$IMG_DIR/${NAME}.qcow2"

if [[ "$GOBLIN_IP" == "192.168.122.78" || "$GOBLIN_IP" == "192.168.122.79" ]]; then
  echo "refusing Amastan lab IP $GOBLIN_IP" >&2
  exit 1
fi
if [[ "$GOBLIN_IP" == "0.0.0.0" ]]; then
  echo "refusing wildcard bind IP" >&2
  exit 1
fi

mkdir -p "$IMG_DIR"
if [[ ! -s "$CLOUD" ]]; then
  echo "downloading Ubuntu 24.04 cloud image…"
  curl -L --fail --retry 3 -C - -o "$CLOUD" \
    https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
fi

if [[ ! -f "$SSH_PUB" ]]; then
  echo "missing SSH pubkey $SSH_PUB" >&2
  exit 1
fi
PUB="$(cat "$SSH_PUB")"

if virsh dominfo "$NAME" >/dev/null 2>&1; then
  echo "domain $NAME already exists"
  virsh domifaddr "$NAME" --source lease || true
  exit 0
fi

qemu-img create -f qcow2 -F qcow2 -b "$CLOUD" "$DISK" "${DISK_GB}G"

WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT
cat >"$WORKDIR/user-data" <<EOF
#cloud-config
hostname: ${NAME}
manage_etc_hosts: true
users:
  - name: goblin
    sudo: ALL=(ALL) NOPASSWD:ALL
    groups: [sudo, docker]
    shell: /bin/bash
    ssh_authorized_keys:
      - ${PUB}
package_update: true
packages:
  - docker.io
  - python3
  - python3-venv
  - python3-pip
  - git
write_files:
  - path: /etc/motd
    permissions: "0644"
    content: |
      Goblin G0: no SWG stack. Do not install Envoy/Kasm/Mongo.
runcmd:
  - [systemctl, enable, --now, docker]
  - [usermod, -aG, docker, goblin]
EOF
cat >"$WORKDIR/meta-data" <<EOF
instance-id: ${NAME}
local-hostname: ${NAME}
EOF
cat >"$WORKDIR/network-config" <<EOF
network:
  version: 2
  ethernets:
    id0:
      match:
        macaddress: "${GOBLIN_MAC}"
      dhcp4: false
      addresses: [${GOBLIN_IP}/24]
      routes:
        - to: default
          via: 192.168.122.1
      nameservers:
        addresses: [1.1.1.1, 9.9.9.9]
EOF
# NIC name may be ens3 on some virt-install models; duplicate via dhcp fallback:
# If static fails, DHCP reservation below still hands .80.

genisoimage -quiet -output "$SEED" -volid cidata -joliet -rock \
  "$WORKDIR/user-data" "$WORKDIR/meta-data" "$WORKDIR/network-config"

# DHCP reservation so we never collide with Amastan .78/.79 even if cloud-init NIC name differs.
if ! virsh net-dumpxml "$BRIDGE_NET" | grep -q "$GOBLIN_MAC"; then
  virsh net-update "$BRIDGE_NET" add ip-dhcp-host \
    "<host mac='${GOBLIN_MAC}' name='${NAME}' ip='${GOBLIN_IP}'/>" --live --config || true
fi

virt-install \
  --name "$NAME" \
  --memory "$RAM_MIB" \
  --vcpus "$VCPUS" \
  --cpu host \
  --os-variant ubuntu24.04 \
  --disk "path=${DISK},format=qcow2,bus=virtio" \
  --disk "path=${SEED},device=cdrom" \
  --network "network=${BRIDGE_NET},mac=${GOBLIN_MAC},model=virtio" \
  --graphics none \
  --import \
  --noautoconsole

echo "created $NAME expected ${GOBLIN_IP}"
echo "wait for cloud-init, then: ping -c 2 ${GOBLIN_IP} && ssh -i ${SSH_PUB%.pub} goblin@${GOBLIN_IP}"
echo "Amastan .78/.79 must stay unchanged."
