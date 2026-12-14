# Decision log

Authoritative product and deployment choices for agents and engineers. If another doc disagrees with this file, update that doc — not this one.

---

## 2026-11-15 — Goblin is Amastan’s remote-browser engine; Community appliance module

**Decision.** Goblin is **Amastan’s remote-browser engine**. In the **Community** release, **Kasm is removed** from the appliance and Goblin runs **inside the SWG appliance** as a built-in module. Concurrent sessions are capped at **10 or fewer** on the Community SKU (**H6 / appliance-mode** will enforce in builds); **`GOBLIN_MAX_SESSIONS`** defaults to **10** in `.env.example` while code still clamps at **`_PRODUCT_MAX = 100`** today. **RAM and CPU admission** 429 before any cap. **`goblin-01`** (`192.168.122.80`) stays the **development and test farm** (full stack, hop testing, `verify-live.sh`).

**Supersedes** (quoted from `main` at D1; do not repeat outside this section). Retired grep phrases (unit test): Never wire Goblin as; never `verdict=rbi`; Goblin is **not** Amastan; Do not edit `swg-project`.

| Old sentence (exact) | File (`git show main:…`) |
|---|---|
| Goblin is **not** Amastan, **not** a Secure Web Gateway, **not** Kasm, **not** “open safely.” It is a second product on a **second VM**. | `README.md` |
| Offer **unlimited** sessions. Concurrent cap is **100** (`GOBLIN_MAX_SESSIONS`) *and* Goblin-VM RAM/CPU. Goblin does **not** raise Amastan’s live RBI pool. | `README.md` |
| G1 control is in [`control/`](control/). `pytest` then `python -m control` on the Goblin VM. Architecture lives in `docs/`. Do not reverse-engineer Kasm. Do not edit `swg-project`. | `IMPLEMENT.md` |
| Bundled `GOBLIN_MAX_SESSIONS=10`. Product ceiling 100. Effective cap = `min(set, 100, RAM/CPU)`. Either gate → HTTP **429** + `retry_after_seconds`. | `IMPLEMENT.md` |
| Pack: `firefox`, `brave`, `chrome`. Tor lab-only (`GOBLIN_ENABLE_TOR`). Hop never launches Tor. Never `verdict=rbi`. | `IMPLEMENT.md` |
| Wiring to Amastan (Admin hop only, never `verdict=rbi`): [docs/amastan-wiring-report.md](docs/amastan-wiring-report.md). Do not implement the hop in G1. | `IMPLEMENT.md` |
| Run Goblin on the Amastan SWG guest. | `docs/do-not.md` |
| Wire Goblin as Amastan `verdict=rbi` / block-page “Open safely.” | `docs/do-not.md` |
| \| **G3** \| Optional `tor-browser`, `off_path=true`, audit log \| In catalog + `GET /v1/audit`. Never `verdict=rbi`. \| | `docs/slices.md` |
| Implement in **this repo**, on the **Goblin VM**. Do not edit `swg-project` sidecar for Goblin. | `docs/slices.md` |
| Same **hypervisor** as Amastan is fine. Same **guest** is not. | `docs/vm-lab.md` |
| Audit action on Amastan: `goblin.hop`. Goblin audit `source=amastan_hop`. Not a silent `verdict=rbi` rename unless you explicitly cut classify over. | `docs/amastan-hop.md` |
| Isolate X1.2 is untouched. Do not share Envoy, Mongo, Redis, Keycloak, or docker.sock with Goblin. | `docs/kasm-cutover.md` |
| **Verdict in one line:** Goblin is a **second product on a second VM**. It must not become Amastan’s `verdict=rbi` engine. | `docs/amastan-wiring-report.md` |

**Still holds (non-negotiable):**

- Never bind `0.0.0.0` on the host for Goblin listeners (`control/bind.py` and tests stay).
- Session sandboxes: never `privileged`, never mount `docker.sock` into a session, `cap_drop: ALL`, `no-new-privileges`; `spec_is_safe()` rejects violations.
- **One human** per session (Neko object provider; not a room).
- **Tor is never offered through Amastan** classify, block page, or `verdict=rbi` paths; Tor stays off the Community appliance (`GOBLIN_ENABLE_TOR=false`).
- Session containers must **not** reach **Envoy admin, Mongo, Redis, Keycloak, sidecar**, or other gateway internal services; they browse only through the **data proxy** when policy requires it.
- **`goblin-01`** remains the lab farm for Docker, iptables, coturn, and live tests.

**Lab today vs target.** The **two-VM hop** (Amastan sidecar on `.78`/`.79` → Goblin on `.80`) is still how the lab runs until **appliance mode** lands. See [appliance-mode.md](appliance-mode.md), [amastan-hop.md](amastan-hop.md), [kasm-cutover.md](kasm-cutover.md).

---

## 2026-11-15 — Full-disk encryption on the Community appliance

**Decision.** Community appliance images ship with **full-disk encryption** for the gateway guest. Goblin session disks and profiles remain **ephemeral** (TTL destroy); encryption protects **at-rest** appliance state, not long-lived browser profiles inside sessions.

---

## 2026-11-15 — Firefox session memory limit 2560 MiB (measured)

**Decision.** Production Firefox sessions use a **2560 MiB** cgroup hard limit and **1280 MiB** `/dev/shm` (half of hard), based on the measured table in [images.md](images.md#memory-limits-firefox-only--measured-on-goblin-01-2026-11-15). Brave/Chrome use the same placeholder until a measured pass exists.

**Appliance seat formula** (Firefox @ 2560 MiB per session):

```
seats = min(
  10,
  floor((appliance_RAM − 12 GiB gateway reserve − GOBLIN_RAM_RESERVE_MIB) / 2560 MiB)
)
```

With **`GOBLIN_RAM_RESERVE_MIB=1024`** (1 GiB):

| Appliance RAM (GiB) | Seats |
|---|---|
| 16 | **1** |
| 24 | **4** |
| 32 | **7** |
| 40 | **10** |

Live admission still applies **`min(configured GOBLIN_MAX_SESSIONS, code ceiling 100, RAM/CPU)`** until H6 pins appliance builds at 10. On **`goblin-01`** (dedicated farm VM), sizing uses guest RAM only — see [images.md](images.md).