"""Start the production supervisor or check its Gateway readiness from Docker."""

import os
import sys

from tools.runtime.RunServices import health_ready, main as run_services


def main(argv):
    """Use the same Gateway health port for startup and Docker probing."""
    port = os.environ.get("ARENA_GATEWAY_HEALTH_PORT", "18888")
    if argv == ["--healthcheck"]:
        if port.isascii() and port.isdecimal() and len(port) <= 5 \
                and 0 < int(port) <= 65535 and health_ready(int(port), "gateway", .5, "gateway"):
            return 0
        print("Gateway is not ready. Check the supervisor events and Gateway logs.",
              file=sys.stderr)
        return 1
    return run_services([
        "--repo-root", "/opt/arena",
        "--build-dir", "/opt/arena/build",
        "--python", "/usr/bin/python3",
        "--state-dir", "/var/lib/arena/state",
        "--log-dir", "/var/lib/arena/log",
        *argv, "--gateway-health-port", port,
    ])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
