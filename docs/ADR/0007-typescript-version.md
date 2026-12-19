# ADR 0007: TypeScript 6.0 instead of 7.1

Status: accepted, 2026-12-19.

TypeScript 7.1.2 is the latest release, but typescript-eslint 8.76.0 (latest) declares a peer range of `>=4.8.4 <6.1.0`, and the type-aware lint rules depend on it. The UI pins TypeScript 6.0.3. Revisit when typescript-eslint supports 7.x.
