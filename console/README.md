# Reviewer console

```
npm ci
npm run mock      # stand-in API on :8000 (made-up data)
npm run dev       # console on :3000
npm test          # after: npm run test:build (production build against the mock on :8030)
```

`NEXT_PUBLIC_API_URL` (default `http://localhost:8000`) points at the mock or the real service. It is read at build time.
The real service needs `DEV_LOGIN=1` for the demo sign-in and `CORS_ORIGINS` to include the console's origin.
Sign-in lives in `lib/auth.ts`, so another provider can replace it there.

Mock failure switches: `POST /mock/config {"fail":"down"|"500"|null,"chainOk":false}`, `/mock/expire`, `/mock/decide/<id>`, `/mock/reset`.
