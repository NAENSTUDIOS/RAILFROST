# ADR-0006: WebAssembly Rollup Substitution Under Windows Application Control

- **Status:** Proposed (`DEC-PROP-013`)
- **Date:** 2026-12-17

## Context
On Windows workstations protected by Application Control policies, native Node-API addons (`@rollup/rollup-win32-x64-msvc` -> `rollup.win32-x64-msvc.node`) fail to load with `ERR_DLOPEN_FAILED`, blocking both `vitest run` and `vite build`. Disabling OS security controls or upgrading major toolchain versions risks breaking environment guarantees.

## Decision
Pin `"overrides": { "rollup": "npm:@rollup/wasm-node@4.71.1" }` in `frontend/package.json` alongside `"amazon-cognito-identity-js": "10.0.3"`, preserving React `18.3.1`, TypeScript `5.9.3`, Vite `5.4.21`, and Vitest `2.1.9` exact versions without modifying Windows security policy.

## Consequences
- **Positive:** Enables clean local `typecheck`, `vitest run` (`12/12`), and production `vite build` under Windows Application Control with SHA-512 lockfile verification (`package-lock.json`).
- **Trade-off:** Pure WebAssembly bundling runs slightly slower than native C++ bindings (still completes production builds in `~1s` locally and poses zero compatibility risk on Linux/Amplify CI builds).
