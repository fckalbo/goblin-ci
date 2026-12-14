#!/usr/bin/env bash
# G4 probe: print whether Firecracker/cloud-hypervisor exist. Does not switch the engine.
set -euo pipefail
echo "kvm: $( [[ -e /dev/kvm ]] && echo yes || echo no )"
echo "firecracker: $(command -v firecracker || echo missing)"
echo "cloud-hypervisor: $(command -v cloud-hypervisor || echo missing)"
echo "recommendation: keep_docker (see docs/g4-microvm.md)"
