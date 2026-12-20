# STEP 9 – Phase 3.6: Infrastructure Preparation Report

Status: pins resolved and verified; **Docker is still unavailable, so nothing was pulled, built or started and no PostgreSQL/PgBouncer test ran.** Phase 3.6 is not complete. Evidence files: `docs/phase-3-6/prep/`.

## 1. Docker preflight (only action taken with Docker)
`python tools/run_integration_tests.py --preflight` → **exit 3**: *Permission denied talking to the Docker daemon.*
* Docker CLI `/snap/bin/docker` 29.10.0; active context `default` (`unix:///var/run/docker.sock`, local); `DOCKER_HOST` unset.
* `/var/run/docker.sock` is `root:root 0660`; the user has no access; `systemctl is-active docker` = inactive (snap-provided daemon).
* **Rootless Docker is not available**: no `/run/user/1000/docker.sock`, no `dockerd-rootless*`/`rootlesskit` binaries, `systemctl --user` docker inactive. Prerequisites partly present (`newuidmap`, `/etc/subuid` and `/etc/subgid` ranges 100000:65536). Setting it up means installing software, which I did not do.
* Not done (per your rules): no sudo, no group/socket changes, no daemon started, no container, no connection to `localhost:5432` (never contacted).

## 2. PgBouncer sources (downloaded from `https://www.pgbouncer.org/downloads/files/<v>/pgbouncer-<v>.tar.gz`, HTTP 200)
| Version | Role | Size (bytes) | SHA-256 computed locally | Published `.sha256` | Match |
|---|---|---|---|---|---|
| 1.26.2 | primary | 902960 | `bc3c7241160cda1648d34a89bea317b2a0be5db0a276b4232b4a880d603956d7` | identical | yes |
| 1.20.1 | negative control | 638844 | `24992cf557d73426d7048698dffc7b019e6364d4d8757ae2cf5e2471286a2088` | identical | yes |
Limitation: the checksum is hosted on the same site as the tarball, so it detects corruption, not a compromised site; the `.asc` signature URL returned 404, so no signature check was possible. Files kept in `docs/phase-3-6/prep/` (tarballs, `.sha256`, headers).

## 3. Image digests (Docker Hub registry API, anonymous pull token; multi-platform index digests, amd64 host)
| Image | Index digest | linux/amd64 | linux/arm64 |
|---|---|---|---|
| `postgres:16-bookworm` (primary) | `sha256:13549a9e842d6c688c77087e518976f54fa998fb961eeb642e9f86ff0af27caa` | `sha256:da65aeb3d0418e47f1939a325595e6d33d2679bba09a8b52dbca501ce9f705f6` | `sha256:5ed4c76b6cf3d3e56b8f2472a25d1313f73cf4465ec22ddb0cc1033264cadacd` |
| `postgres:15-bookworm` | `sha256:d779f60c7ab018259d986f11f14f5ab741e76f94d2d8781019d1b946bb4bd4f7` | `sha256:345221c76319d9ebc9a11196356e7d51a19b76d26ad102be2d2258c612eed3e9` | `sha256:9dd1680c1b268dee1c6134a61a42f4b65d2a1178345c216f6cfc8338284bbaf5` |
| `postgres:18-bookworm` | `sha256:d010eedf02d9fddccef1645e12d6ea4154b2b412606e130bc2149740613fcbc0` | `sha256:6cac465fdb2d06f43c6ea5460c735aeab0040349dde4999a13b5f50ac48cf774` | `sha256:cbf115aa75eb3255271dab09143a60428d152d27c182fff6c299c0425dbae7ec` |
| `debian:bookworm-slim` (base) | `sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c` | `sha256:89752e4ca018819124905ecbc6990f385c0e2aab3b7cf7ccb104d7ad3fc5ab5b` | `sha256:898b9f95fe67a02cfcc6bf94ad4876c4294e434edc9052e858cb430c2af40ec5` |
Verification (`verify.py` → `verify.log`): every one of the 12 digests was re-fetched by digest and `sha256(manifest body)` equals the digest (0 failures). The `-bookworm` tags are mutable; the digests are the pins, and tags only moved if the registry is re-queried (minor-version drift happens upstream). PostgreSQL/PgBouncer *minor* versions inside these images are not yet known (they will be recorded with `SELECT version()` at run time).

## 4. `images.lock` updated
`tests/integration/docker/images.lock` now holds the verified values (primary/15/18 image refs by index digest, Debian base digest, PgBouncer 1.26.2 + checksum, control 1.20.1 + checksum). `lock_problems()` reports no problems; the 23 Phase 3.6 infrastructure tests still pass. The Dockerfile takes `PGBOUNCER_VERSION`/`PGBOUNCER_SHA256` as build args, so the control build uses the `CONTROL` pair. No source under `src/` and no revision 0001–0007 was changed.

## 5. Remaining blockers / owner actions
1. **Docker access.** Choose one: (a) grant this user access to the existing daemon (e.g. `docker` group — root-equivalent), or (b) install/enable rootless Docker for this user (requires installing packages; the snap docker cannot run rootless), or (c) run the gate yourself on a machine/user with access. Then run `python tools/run_integration_tests.py --preflight` and tell me.
2. Review and approve the pins in §2–§3 (also confirm index-digest pinning vs per-architecture digest).
3. Confirm that pulling `postgres` (3 images) and `debian:bookworm-slim` and building the two PgBouncer images is approved once preflight passes (Q-4 already approved; pins are the new input).

## 6. Rootless Docker setup attempt (owner choice: "Set up rootless")
Done without sudo, entirely under the user's home:
* Downloaded the official static `docker-29.10.0.tgz` and `docker-rootless-extras-29.10.0.tgz` (`download.docker.com`, HTTPS; Docker publishes no checksum file for them, so integrity rests on TLS). SHA-256 recorded: `7c1ebadc65c716cdc6d35fc78759ed0e4317debf43c21dd12f066f2006999def` (docker), `a4ad65be3921ac3e45f3fe69893f5edbd078cb3b4a6499fe13288053553dce25` (rootless extras). Installed to `~/.local/docker-rootless/bin` (docker/dockerd 29.10.0, rootlesskit, runc, containerd).
* Prerequisites present: unprivileged user namespaces (`unshare -Ur` works), `newuidmap`/`newgidmap`, `/etc/subuid` + `/etc/subgid` (100000:65536), systemd user session. No `slirp4netns`/`pasta` (rootlesskit used its `gvisor-tap-vsock` driver).
* `dockerd-rootless-setuptool.sh install` created `~/.config/systemd/user/docker.service`, but the service **failed to start**: `kernel.apparmor_restrict_unprivileged_userns = 1` blocks `rootlesskit` (`fork/exec /proc/self/exe: permission denied`).
* **Remaining blocker:** Ubuntu requires an AppArmor profile for the rootlesskit binary, which needs root (`sudo tee /etc/apparmor.d/home.vengadeshwaran-g..local.docker-rootless.bin.rootlesskit` + `sudo systemctl restart apparmor.service`). I did **not** run sudo or touch AppArmor. The profile text (it only allows `userns` for that one binary; flags=(unconfined)) is printed in the user journal; it is:
```
abi <abi/4.0>,
include <tunables/global>
/home/vengadeshwaran-g/.local/docker-rootless/bin/rootlesskit flags=(unconfined) {
  userns,
  include if exists <local/home.vengadeshwaran-g..local.docker-rootless.bin.rootlesskit>
}
```
* I disabled and reset the failed user unit (`docker.service` is inactive, no socket, no process left running). Preflight with the rootless client would need `PATH=$HOME/.local/docker-rootless/bin:$PATH` and `DOCKER_HOST=unix:///run/user/1000/docker.sock`; it was not run again because no daemon is up. No image pulled, no container started, `localhost:5432` never contacted.
Options: (a) you run the two AppArmor commands above (or authorize me to run exactly those via sudo), then I start the user service and re-run the preflight; (b) add the user to the system `docker` group instead; (c) run the gate where Docker already works. To undo this setup: `~/.local/docker-rootless/bin/dockerd-rootless-setuptool.sh uninstall` and delete `~/.local/docker-rootless`.

## 7. Rootless Docker is now working (preflight passed)
* Owner created `/etc/apparmor.d/home.vengadeshwaran-g..local.docker-rootless.bin.rootlesskit` (abi 5.0, `userns` for our rootlesskit only) and reloaded AppArmor. No sudo was used by me.
* I started the user unit `docker.service` (`systemctl --user start docker.service`) → active; socket `/run/user/1000/docker.sock` (owner = current user, no root).
* Environment for the gate: `PATH=$HOME/.local/docker-rootless/bin:$PATH`, `DOCKER_HOST=unix:///run/user/1000/docker.sock`.
* `python tools/run_integration_tests.py --preflight` → **"Docker is usable." (exit 0)**. Context `default`, endpoint local unix socket. Client 29.10.0, server 29.10.0, linux/amd64, security options `seccomp`, `rootless`, `cgroupns`, storage driver `overlayfs`, data root `~/.local/share/docker`; **0 containers, 0 images** (nothing pulled or built yet).
* The developer PostgreSQL still listens on 127.0.0.1:5432 on the host; it was not contacted. Rootless Docker runs in its own network namespace; test ports are Docker-assigned random ports.
* Still **not started**: image pulls, PgBouncer builds, containers, any PostgreSQL/PgBouncer test — waiting for the owner's review of the pins (§2–§3) and explicit go-ahead.
* The user-level daemon is left running (stop with `systemctl --user stop docker.service`).
