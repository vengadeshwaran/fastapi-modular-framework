"""Entry point of the PostgreSQL / PgBouncer integration gate (STEP 9 Phase 3.6).

    python tools/run_integration_tests.py [--pg-image IMAGE] [--repeat N] [-k EXPR] [PYTEST ARGS...]
    python tools/run_integration_tests.py --preflight      # check Docker/images only (exit 3 when unusable)
    python tools/run_integration_tests.py --reap [--all]   # remove stale fmf_test_ objects (label AND name prefix; by id; never prune)

Exit status 3 means the gate could not run (Docker, daemon permission, unpinned images): it is a failure, never a skip.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--reap", action="store_true")
    parser.add_argument("--all", action="store_true", help="with --reap: remove every fmf_test_ object, not only stale ones")
    parser.add_argument("--pg-image")
    parser.add_argument("--repeat", type=int, default=1)
    args, extra = parser.parse_known_args(argv)

    from tests.integration.docker_env import DockerCLI, lock_problems, preflight, read_images_lock, reap

    cli = DockerCLI()
    problems = preflight(cli)
    if args.reap:
        if problems:
            print("Cannot reap:\n  - " + "\n  - ".join(problems))
            return 3
        removed = reap(cli, everything=args.all)
        print("\n".join(removed) if removed else "nothing to remove")
        return 0
    if not problems and not args.preflight:
        problems = lock_problems(read_images_lock())
    if problems:
        print("Integration gate cannot run:\n  - " + "\n  - ".join(problems))
        return 3
    if args.preflight:
        print("Docker is usable.")
        return 0
    cmd = [sys.executable, "-m", "pytest", "--run-integration", f"--fmf-repeat={args.repeat}", "-p", "no:cacheprovider"]
    if args.pg_image:
        cmd.append(f"--fmf-pg-image={args.pg_image}")
    cmd += extra
    if not any(a.startswith("tests") for a in extra):  # default selection unless the caller named test paths
        cmd += ["tests/integration", "tests/postgres", "tests/pgbouncer", "-m", "postgres or pgbouncer or docker_infra"]
    return subprocess.call(cmd, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
