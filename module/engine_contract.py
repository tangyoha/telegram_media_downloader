"""Engine contract checked on startup, recovery and heartbeat without a running SDK."""

ENGINE_VERSION = "0.7.0"


def matches_engine(status, schedule):
    return (
        isinstance(status, dict)
        and schedule in ("priority", "single")
        and status.get("schedule") == schedule
        and status.get("engine_version") == ENGINE_VERSION
        and status.get("engine") == "desktop-download"
        and type(status.get("network_part_size")) is int
        and status["network_part_size"] == 128 * 1024
    )
