# API sketch

Bind: with `GOBLIN_PROXY_ENABLED=true`, operators use `https://$GOBLIN_BIND_IP/` (Caddy). Hop stays on `http://$GOBLIN_BIND_IP:8088` (+ `GET /ca.crt`). Never `0.0.0.0`. Auth: operator token (HTTPS only when proxied) or hop token (Amastan sidecar).

Hop may create/list/destroy pack sessions and list images. Hop may **not** pull images, read audit, or probe sandbox. Hop never launches Tor.

## `GET /v1/images`

Operator or hop. Pack default (Tor off). `digest` is from the catalog (not live registry). `pulled` is true when the node has the exact `repo@digest`.

```json
{
  "max_sessions": 10,
  "product_max_sessions": 100,
  "images": [
    {
      "id": "firefox",
      "label": "Firefox",
      "off_path": false,
      "digest": "sha256:415730ef9e3c35d850fdbbb95aa150cb9eda0b9c260c61d1974fb3af39cb71c3",
      "pulled": false
    }
  ]
}
```

## `POST /v1/images/{id}/pull`

Operator only. **202**. Pulls `repo@digest`. Does not `apt` in a live session.

## `POST /v1/sessions`

```json
{
  "image_id": "firefox",
  "url": "https://example.com",
  "ttl_minutes": 30,
  "created_by": "alice"
}
```

Hop `created_by` is stored as `amastan:<name>`. Operator is always `operator`. Audit `source` is `amastan_hop` or `operator`. Never `verdict=rbi`.

**201** includes `connect_url` with a one-time `?t=` ticket when the front proxy is enabled (no `session_password` in JSON or UI). Legacy (proxy off) may still return `session_password` once.

`POST /v1/sessions/{id}/ticket` (operator or hop) mints a fresh ticket for a running session; **201** with `connect_url` and `expires_at`.

**422** unknown `image_id`, disabled Tor image, or **`detail`: `image is not pinned`** when `GOBLIN_REQUIRE_DIGEST=true` and the catalog row has no digest.

**429** when bundled cap (`GOBLIN_MAX_SESSIONS`, default 10, ceiling 100) **or** RAM/CPU cannot fit another image.

## `GET /v1/sessions` / `DELETE /v1/sessions/{id}`

Operator or hop.

## Out of scope here

Sidecar hop client, Ksar page, HMAC one-time tokens, deleting Kasm.