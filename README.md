# Goblin

Disposable **remote browser** for Amastan. One session = one digest-pinned image = pixels to the user. Destroy at TTL.

**Community target:** Goblin runs **inside the SWG appliance** (Kasm removed), capped at **10** concurrent sessions or fewer when RAM/CPU admission says no. **Today’s lab** still uses a dedicated farm VM and a sidecar hop — see [docs/decisions.md](docs/decisions.md) and [docs/appliance-mode.md](docs/appliance-mode.md).

## What exists now (not the G1 seed)

| Area | State |
|---|---|
| Control API + operator UI | FastAPI on `GOBLIN_BIND_IP`, SQLite session table |
| Catalog | Digest-pinned `firefox`, `brave`, `chrome` (+ optional `tor-browser` on farm) |
| Session network + host firewall | `goblin-sessions` bridge, `GOBLIN-SESSIONS-FWD` + `GOBLIN-SESSIONS-IN` iptables |
| Admission | Per-session cgroup limits, RAM/CPU reservation; `GOBLIN_MAX_SESSIONS` default **10** in `.env.example`, code ceiling **100** (`control/settings.py`); appliance SKU cap **10** is H6 / appliance-mode work |
| Neko policy | Single non-admin `user`, clipboard/files/mic off by default |
| Start URL | Firefox/Brave/Chrome policies overlay (H4) |
| TURN | Per-session credentials + coturn on farm |
| Live verification | `scripts/verify-live.sh` on `goblin-01` |
| Front proxy | **In progress** (H3) |

## What it does

- Operator (or sidecar hop) starts a session from the **catalog**.
- Goblin runs a disposable sandbox and streams **pixels** (WebRTC). Credentials stay off the user’s PC.
- Click and type work. Clipboard, files, mic default **off**.
- Session dies at TTL. No leftover profile on disk.

## What it does not do

- Replace Amastan **policy / classify** (Goblin is the **browser engine**, not the SWG).
- Offer **Tor** on the Community appliance or through Amastan RBI surfaces.
- Offer **unlimited** sessions. Default bundled cap is **10**; code still allows up to **100** until appliance-mode (H6) pins Community at 10; RAM/CPU admission 429s first ([docs/decisions.md](docs/decisions.md)).
- Let a user `apt install` a random browser inside a live session (add a **signed catalog image** instead).

## Docs (read in order)

1. [docs/decisions.md](docs/decisions.md) — product decisions (read first)
2. [docs/do-not.md](docs/do-not.md) — locks
3. [docs/appliance-mode.md](docs/appliance-mode.md) — appliance target (A2: build `goblin-control` then `goblin-runner` **sequentially**, not parallel, on containerd snapshotter hosts)
4. [docs/vm-lab.md](docs/vm-lab.md) — farm VM
5. [docs/architecture.md](docs/architecture.md)
6. [docs/images.md](docs/images.md) — catalog and memory limits
7. [docs/workflow.md](docs/workflow.md)
8. [docs/security.md](docs/security.md)
9. [docs/testing.md](docs/testing.md)
10. [docs/slices.md](docs/slices.md) — delivery history
11. [docs/neko-eval.md](docs/neko-eval.md)
12. [docs/amastan-hop.md](docs/amastan-hop.md) — lab hop (until appliance mode)
13. [docs/g0.md](docs/g0.md) — create `goblin-01`

Playbook: [IMPLEMENT.md](IMPLEMENT.md). Prototype compose: [deploy/docker-compose.example.yml](deploy/docker-compose.example.yml)

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set GOBLIN_BIND_IP + GOBLIN_OPERATOR_TOKEN, mode 600
pytest
python -m control      # http://$GOBLIN_BIND_IP:8088
```

## Licence

Apache-2.0 (compatible with Neko). See [LICENSE](LICENSE).