# csdemo web

React + Vite + TypeScript frontend for csdemo. Implements `../API_CONTRACT.md` (v0).

## Development

```sh
cd web
npm install
npm run dev          # http://localhost:5173, proxies /api -> http://localhost:8000
npm run dev:mock     # same, but with the in-browser mock backend (VITE_USE_MOCKS=1)
```

Mock mode serves fixtures from `src/mocks/fixtures/` (a 22-round MR12 Mirage match, a 29-round
Ancient match with overtime, and a failed upload). Uploading any `.dem*` file in mock mode
simulates upload progress and then `queued -> parsing -> parsed`. Regenerate fixtures with
`node scripts/gen-mocks.mjs`. Mock code is tree-shaken out of normal builds.

## Checks

```sh
npm run typecheck    # tsc --noEmit
npm run build        # typecheck + production build into dist/
```

## Production (Docker)

`web/Dockerfile` builds the app and serves `dist/` with nginx; `/api/` is proxied to
`http://api:8000` with `client_max_body_size 4g` and request buffering off (see `nginx.conf`).

Add this service to the root `docker-compose.yml` (the backend service must be named `api`
and listen on port 8000):

```yaml
  web:
    build: ./web
    depends_on:
      - api
    ports:
      - "${CSDEMO_WEB_PORT:-8080}:80"
    restart: unless-stopped
```

Then open http://localhost:8080.
