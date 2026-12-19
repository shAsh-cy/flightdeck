# Publishing

What the build could not exercise on this machine, and how to exercise it. Each step says what you should see.

## 1. Push the repository

```
git remote add origin <your remote>
git push -u origin main --tags
```

You should see the `ci` workflow start on GitHub.

## 2. The three-OS CI run

`.github/workflows/ci.yml` runs unit tests and replay of the committed corpus on Ubuntu, macOS and Windows, and `make check` on Ubuntu. Expected: all green. Replay needs no keys and no network: every response comes from `cassettes/`. If Windows fails, the likely causes are path separators in cassette refs or the stdio transport's line endings; both are covered by tests on Linux only.

## 3. Hosted model runs (optional)

1. Create free accounts on Groq and OpenRouter and create API keys.
2. Locally, export them only in your shell (`export GROQ_API_KEY=...`), or put each in a file outside the repository with `chmod 600` and set `api_key_file` in `flightdeck.toml`.
3. Re-check the free-tier limits on each provider's page and update `[providers.groq.limits]` and `[providers.openrouter.limits]` in `flightdeck.toml`.
4. Run `make exp-groq MODEL=<model id>`. It prints an estimated duration, stops with exit code 75 when a daily limit is reached and continues with the same command the next day.
5. For CI, add the keys as GitHub Actions secrets with the same names. Nothing in the workflow writes them to disk.

## 4. The gate Action

`.github/actions/flightdeck-gate/action.yml` runs `flightdeck gate` in replay-then-live mode. Use it from a workflow:

```yaml
- uses: actions/checkout@v4
- uses: ./.github/actions/flightdeck-gate
  with:
    strategy: sequential-impact
    provider: simulated
```

Expected: exit 0 on pass, a failed job on regression, a neutral notice on inconclusive. It is listed as unexercised in `docs/STATUS.md` until it has run on GitHub.

## 5. Deploy the static site to Cloudflare

The UI is static files: `ui/dist/` plus the data copied from `site/data/` at build time.

```
make ui-build
npx wrangler login
npx wrangler deploy --assets ui/dist --name flightdeck --compatibility-date 2026-12-01
```

This uses Workers static assets on the free plan. Expected: the Diff view opens on the first scenario with its divergence selected. The Content-Security-Policy is in `ui/index.html` as a meta tag; to also send it as a header, add a `_headers` file in `ui/public/` with the same policy before building.
