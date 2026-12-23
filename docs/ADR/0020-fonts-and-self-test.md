# ADR 0020: self-hosted B612 and the power-on self-test

Date: 2026-12-23. Status: accepted.

## Context

The interface follows cockpit instruments (`ui/DESIGN_BRIEF.md`), so it needs a typeface made for them, and an opening that fits. The site is static, must load nothing from another origin, and must work under a relative base and under `/flightdeck/`.

## Decision

**B612 and B612 Mono, as files, not packages.** The npm dependencies on Inter and IBM Plex Mono are removed. The regular and bold Latin files of `@fontsource/b612` and `@fontsource/b612-mono` 5.3.1 are committed unchanged in `ui/public/fonts` with their licence, the SIL Open Font License 1.1. Four files need no dependency to keep up to date, and their stable names let `index.html` preload them. They hold no ligatures or contextual substitutions, so identifiers such as `x86_64` are shown as recorded.

**A loading screen that reports real work.** On the first visit of a session it fetches the site metadata, the evidence file and the scenario index, and shows a value read from each. It stays at least 500 ms, so that it can be read, and at most 1.2 s including its fade. When a file is slow or fails, the site opens anyway and the view shows its own loading or error state. It is skipped under reduced motion and when session storage cannot be read.

## Consequences

- The Fontsource Latin files hold up and down arrows but not left and right ones. The browser takes those from a system font.
- The minimum of 500 ms is a delay the first visit pays by design. Later loads in the session have none.
- The site mounts after the fade, so its first render does not slow the loading screen.

## Rejected

- Subsetting the original font files: it would add the two arrows, and a build step with a tool to maintain.
- Mounting the site under the loading screen: with the processor slowed four times, the long frames of the first render fell inside the fade.
