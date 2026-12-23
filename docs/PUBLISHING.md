# Publishing

What runs on GitHub after a push to `main`, how the site gets online, how to use the gate in a workflow, and what has not been exercised yet. The repository is https://github.com/shAsh-cy/flightdeck and the site is https://shash-cy.github.io/flightdeck/.

## 1. Continuous integration

`.github/workflows/ci.yml` runs on every push to `main` and on every pull request. It needs no key: every model and tool response comes from `cassettes/`.

| Job | Systems | What it runs |
|---|---|---|
| `test` | Ubuntu, macOS, Windows | the unit tests without the end-to-end ones (not on Windows), then `flightdeck replay --corpus sim --all --json`, which must match 744 of 744, and `flightdeck gate --baseline loop --candidate loop --json`, which must pass by replay |
| `checks` | Ubuntu | `make check`: lint, types, coverage, import rules, duplication, the secret scan, schemas, and the UI's tests, build and size limit |

The tests need no network once the packages are installed. A test that opens a connection to anything but the local machine fails.

On Windows only the replay and the gate are checked. Many unit tests use Unix features (named pipes, symbolic links, file modes, resource limits), and the end-to-end tests, which start real processes, are run on Linux only (`make e2e`).

## 2. The site

`.github/workflows/pages.yml` builds the UI and deploys it to GitHub Pages. This is the way the site is published. The build sets `SITE_BASE=/flightdeck/`, because the site lives in a folder of the domain and not at its root.

1. In the repository settings, under Pages, set the source to "GitHub Actions". This is needed once.
2. Push to `main`, or start the workflow by hand from the Actions tab.
3. Open https://shash-cy.github.io/flightdeck/. The flight replay opens on the first scenario. An address that does not exist shows the site's own 404 page.

The site is static files only: the build in `ui/dist/` with a copy of `site/data/`. The workflow does not run any experiment. To change a number on the site, regenerate the data and commit it: `uv run flightdeck report --readme`.

To look at the same build locally:

```
make ui-build
uv run flightdeck ui
```

The Content-Security-Policy is a meta tag in `ui/index.html`, so it applies on any host. GitHub Pages does not let a project set response headers. `flightdeck ui` also sends the policy as a header.

## 3. The gate as an Action

`.github/actions/flightdeck-gate/action.yml` runs `flightdeck gate` on the code that the workflow checked out and compares it with the baseline recorded in the corpus.

```yaml
permissions:
  contents: read

jobs:
  gate:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: ./.github/actions/flightdeck-gate
        with:
          strategy: sequential-impact
          provider: simulated
```

| Decision | Exit code of the gate | Job |
|---|---|---|
| pass | 0 | succeeds |
| regression | 1 | fails |
| inconclusive | 2 | succeeds, with a notice that no decision was reached. GitHub has no neutral result for a step, so read the notice or the `decision` output |
| error | 3 or other | fails |

The output `decision` holds the decision for later steps. The Action posts nothing outside the job log.

**Secrets.** The simulated provider needs none. For a hosted provider, add the key under Settings, Secrets and variables, Actions, and pass it as an input of the Action, which cannot read secrets by itself:

```yaml
        with:
          provider: groq
          model: <model id>
          groq-api-key: ${{ secrets.GROQ_API_KEY }}
```

The other input is `openrouter-api-key`. A key that is already an environment variable of the job (`GROQ_API_KEY`, `OPENROUTER_API_KEY`) works too. Keys are never written to a file. The gate runs the agent's code in the same process, with that environment (docs/THREAT_MODEL.md), so do not pass a key to a job that runs code from forks. GitHub withholds secrets from `pull_request` runs of forks; do not work around that with `pull_request_target`.

A hosted provider also needs a baseline recorded with the same provider and model. The committed corpus was recorded with the simulated model.

## 4. Hosted model runs from your own machine

1. Create a key with the provider, then export it in your shell (`export GROQ_API_KEY=...`), or put it in a file outside the repository with `chmod 600` and set `api_key_file` in `flightdeck.toml`.
2. Check the provider's current limits and update `[providers.groq.limits]` or `[providers.openrouter.limits]` in `flightdeck.toml`.
3. Run `make exp-groq MODEL=<model id>`. It prints an estimated duration first, stops with exit code 75 at a quota limit, and continues with the same command later.

## 5. Not exercised yet

- The gate Action in a pull request of another repository. The Pages deployment and CI on Ubuntu and Windows have passed; the macOS job has not yet (`docs/STATUS.md`).
- The gate Action with a hosted provider and a real secret.
- Hosted providers in general: tested against a local fake of the OpenAI-compatible API only.
- The Streamable HTTP proxy with a server that is not built on the MCP SDK.
