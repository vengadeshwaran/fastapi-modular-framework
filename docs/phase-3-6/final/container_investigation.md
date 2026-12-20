# Phase 3.6 – investigation of 8 unlabelled exited containers (read-only investigation; containers later removed on owner approval)

Run with the rootless Docker daemon (`unix:///run/user/1000/docker.sock`). Commands used: `docker ps -a`, `docker inspect`, `docker images -a`, `docker image history` only.

| Container ID (short) | Name | Image ID (short) | Created (UTC) | Exit | Mounts/volumes | Labels |
|---|---|---|---|---|---|---|
| 6ef6b4a51e17 | naughty_joliot | ef46d84dad7f | 2026-12-20 05:04:35 | 2 | none | none |
| 292c40d4f158 | vigilant_allen | ef46d84dad7f | 2026-12-19 21:21:10 | 2 | none | none |
| e1f5f72eb6f8 | quirky_lumiere | ef46d84dad7f | 2026-12-19 21:20:36 | 2 | none | none |
| 3613293711f4 | determined_engelbart | ef46d84dad7f | 2026-12-19 21:20:00 | 2 | none | none |
| d493195a554a | clever_cerf | ef46d84dad7f | 2026-12-19 21:19:21 | 2 | none | none |
| f6c49434e742 | bold_tu | ef46d84dad7f | 2026-12-19 21:18:46 | 2 | none | none |
| aebd9d016fd1 | beautiful_pare | ef46d84dad7f | 2026-12-19 14:32:03 | 100 | none | none |
| 382803a6fe1c | wizardly_lehmann | ef46d84dad7f | 2026-12-19 14:31:36 | 2 | none | none |

Full IDs: see `docker ps -a --no-trunc` (64 hex characters; the short IDs above are unique prefixes).

Image `sha256:ef46d84dad7f…` has no repository/tag (`<none>:<none>`), created 2026-12-19 18:31:36 +04, parent `9b293087d4ce…`. Its history shows
`ARG PGBOUNCER_SHA256` on top of `ARG PGBOUNCER_VERSION` on top of `debian:bookworm-slim@sha256:8fc23199…`, i.e. an intermediate layer of
`tests/integration/docker/Dockerfile.pgbouncer`. Every container's command is the Dockerfile's `RUN apt-get update && apt-get install … build-essential
… curl -fsSL -o /tmp/pgbouncer.tar.gz …` step.

**Conclusion:** they are the failed `RUN` step containers of my own Phase 3.6 PgBouncer image build attempts (classic builder keeps them):
exit 100 = the transient apt DNS failure, exit 2 = the `make` failures (pandoc / missing rule) fixed afterwards; the 05:04 UTC container is the last
failed 1.20.1 build before the successful builds. Timestamps match those attempts. They carry no `fmf_test` label or name because the classic builder
creates them. They have no mounts or volumes (`docker volume ls` is empty) and hold no data.

Related, also unlabelled and unreferenced by any tag: dangling intermediate images `ef46d84dad7f`, `9b293087d4ce` (and the successful builds' layers
`d3393e13f994`, `e8e69045b101`, `40cf33f9214d`, `051c0d0cc4b1`, which are parents of the tagged `fmf_test_pgbouncer:*` images and must NOT be removed).

**Proposed removal (awaiting owner approval, by id only, no prune):**
`docker rm 6ef6b4a51e17 292c40d4f158 e1f5f72eb6f8 3613293711f4 d493195a554a f6c49434e742 aebd9d016fd1 382803a6fe1c`
then optionally `docker rmi ef46d84dad7f 9b293087d4ce` (only after the containers are gone; both are failed-build layers, not parents of the tagged images).

**Update:** removed by id on owner approval (`docker rm` of the 8 ids); `docker ps -a` is now empty. Images were left untouched.
