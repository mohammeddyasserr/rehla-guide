# Rate limiting

`services/rate_limit.py` protects the expensive endpoints:

- `POST /chats` — per verified user, default 60 requests/minute.
- `POST /auth/signup` and `POST /auth/login` — per client IP, default 20 requests/minute.

Rejected requests return **429** with a `Retry-After` header. Rate limiting is
checked **after** authentication for `/chats`, so the key is the verified
`auth.users.id`, not a client-supplied id.

## Deployment architectures

### Single process / local development (default)

```env
RATE_LIMIT_BACKEND=memory
```

`InMemoryRateLimiter` keeps counters in process memory. It is simple and has no
extra dependency, but each worker/process has its own counters. This is fine
for local testing, and is the backend used by the test suite.

### Multi-worker / multi-replica (required for production)

```env
RATE_LIMIT_BACKEND=redis
REDIS_URL=redis://...
```

Install the optional client:

```bash
pip install -r backend/requirements-rate-limit.txt
```

`RedisRateLimiter` uses one atomic Redis `INCR` + `EXPIRE` Lua script per key,
so all workers share the same fixed-window counter. The app fails fast at
startup if `RATE_LIMIT_BACKEND=redis` is set without a reachable `REDIS_URL`.

If Redis fails while the app is running, the default is a **503** response
(fail closed). Set `RATE_LIMIT_FAIL_OPEN=true` only if you prefer availability
over abuse protection and accept the logging/traffic risk.

## Safe local testing strategy

1. Keep `RATE_LIMIT_BACKEND=memory` (the default) for normal local runs.
2. Run the focused tests:

   ```bash
   cd backend
   python -m unittest test_rate_limit -v
   ```

3. To exercise Redis locally without changing application code:

   ```bash
   docker run --rm -p 6379:6379 redis:7
   RATE_LIMIT_BACKEND=redis REDIS_URL=redis://localhost:6379/0 \
     python -m unittest test_rate_limit -v
   ```

   The Redis test is intentionally skipped/absent unless a local Redis is
   available; the in-memory algorithm and the HTTP 429 path are covered
   unconditionally.

## Proxy note

Keys use the socket peer address (`request.client.host`) by default. Do not
blindly trust `X-Forwarded-For`: a client can spoof it unless a trusted proxy
strips and rewrites the header. If you deploy behind a proxy, terminate and
normalize the header at the edge, then extend `_client_ip` deliberately.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `RATE_LIMIT_BACKEND` | `memory` | `memory` or `redis` |
| `REDIS_URL` | unset | Required for `redis` |
| `RATE_LIMIT_FAIL_OPEN` | `false` | Allow traffic if Redis errors |
| `RATE_LIMIT_CHAT_PER_MINUTE` | `60` | Per-user chat sends |
| `RATE_LIMIT_AUTH_PER_MINUTE` | `20` | Per-IP signup/login attempts |
