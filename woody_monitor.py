#!/usr/bin/env python3

import sys
import time
import threading
import logging
import os
import socket
import fcntl
import struct
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo, available_timezones
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))

APP_VERSION = "1.0.1"

from fastapi import FastAPI, Query, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import FileResponse, JSONResponse
from maintenance_status import (get_backup_status, get_maintenance_status, disk_status,
                                 record_manual_backup_started, record_manual_backup_finished)
from backup_support import (BackupBusyError, BackupSpaceError, cleanup_backup_workspace,
                            create_backup_workspace, create_manual_backup,
                            read_restored_browser_settings, validate_backup_archive,
                            validate_browser_settings)
from fastapi.middleware.cors import CORSMiddleware
from starlette.background import BackgroundTask
import uvicorn

from Scotteprotocol.protocol import Protocol
from database import Database
from silo_forecast import (SnapshotCache, as_utc, average_per_day, build_forecast_snapshot, detect_verified_refill, downsample_history, normalize_history, stabilize_history, suppress_undocumented_increases, verified_refill_level)
from cleaning_indicator import CleaningAnalyzer, normalize_settings, record_cleaning, chute_safety, cleaning_snapshot, retain_cycle_index
import json
import hashlib
import csv
import io
import paho.mqtt.client as mqtt
import urllib.request
import urllib.error
import sqlite3
import tempfile
import zipfile
import shutil
import subprocess
import copy
import math
from timer_plans import normalize_plans, change_plan, edit_plan, atomic_json
from command_safety import BurnerCommandGuard, CommandNotSent, CommandOutcomeUnknown
from weather_curve_memory import load_selection, save_selection
from home_assistant_client import HomeAssistantClient
from heating_control import (
    time_weighted_temperature,
    HEAT_DEFAULTS, HeatingRuntime, base_decision, validate_timer_config,
    fresh_snapshot, finite_temperature, heat_signal, schedule_window, utc_stamp, next_transition,
)



# ============================================================
# HOME ASSISTANT INTEGRATION
# ============================================================

HOME_ASSISTANT_SETTINGS_FILE = (
    BASE_DIR / "data" / "home_assistant.json"
)

home_assistant_lock = threading.Lock()

home_assistant_settings = {
    "url": "",
    "token": "",
    "indoor_temperature_entity": "",

    # Heating demand from Home Assistant.
    "call_for_heat_entity": "binary_sensor.call_for_heat",
    "heat_demand_temperature_entity":
        "sensor.indoor_temperature_heat_demand"
}


# Runtime state used only for logging state transitions.
heat_demand_log_lock = threading.Lock()
heat_demand_log_initialized = False
heat_demand_last_state = None


def load_home_assistant_settings():

    try:

        if not HOME_ASSISTANT_SETTINGS_FILE.exists():
            return

        with HOME_ASSISTANT_SETTINGS_FILE.open(
            "r",
            encoding="utf-8"
        ) as f:
            data = json.load(f)

        with home_assistant_lock:

            home_assistant_settings["url"] = str(
                data.get("url", "")
            ).strip().rstrip("/")

            home_assistant_settings["token"] = str(
                data.get("token", "")
            ).strip()

            home_assistant_settings[
                "indoor_temperature_entity"
            ] = str(
                data.get(
                    "indoor_temperature_entity",
                    ""
                )
            ).strip()

            home_assistant_settings[
                "call_for_heat_entity"
            ] = str(
                data.get(
                    "call_for_heat_entity",
                    "binary_sensor.call_for_heat"
                )
            ).strip()

            home_assistant_settings[
                "heat_demand_temperature_entity"
            ] = str(
                data.get(
                    "heat_demand_temperature_entity",
                    "sensor.indoor_temperature_heat_demand"
                )
            ).strip()

        logger.info(
            "Home Assistant settings loaded"
        )

    except Exception:
        logger.exception(
            "Could not load Home Assistant settings"
        )


def save_home_assistant_settings():

    HOME_ASSISTANT_SETTINGS_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with home_assistant_lock:

        data = dict(
            home_assistant_settings
        )

    temporary = (
        HOME_ASSISTANT_SETTINGS_FILE
        .with_suffix(".tmp")
    )

    with temporary.open(
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            data,
            f,
            indent=2
        )

    os.chmod(
        temporary,
        0o600
    )

    temporary.replace(
        HOME_ASSISTANT_SETTINGS_FILE
    )

    os.chmod(
        HOME_ASSISTANT_SETTINGS_FILE,
        0o600
    )


# Shared by history collection, dashboards and active heat control.
# Temperature changes slowly; heat demand retains the existing 5-second limit.
home_assistant_client = HomeAssistantClient(timeout=5)


def get_home_assistant_temperature(force=False):
    with home_assistant_lock:
        entity = home_assistant_settings["indoor_temperature_entity"]
    status = get_home_assistant_entity_state(entity, max_age=60, force=force)
    result = {
        "configured": status["configured"],
        "connected": False,
        "entity": status["entity"],
        "temperature": None,
        "unit": None,
        "error": status["error"],
    }
    if status["connected"]:
        try:
            temperature = float(status["state"])
            if not math.isfinite(temperature):
                raise ValueError("Invalid Home Assistant temperature")
            attributes = status["attributes"]
            result.update(connected=True, temperature=temperature,
                          unit=attributes.get("unit_of_measurement", "?C"),
                          friendly_name=attributes.get("friendly_name", entity))
        except (TypeError, ValueError) as error:
            result["error"] = str(error)
    return result


# ============================================================
# HOME ASSISTANT - HEAT DEMAND
# ============================================================

def get_home_assistant_entity_state(entity, max_age=None, force=False):
    with home_assistant_lock:
        url = home_assistant_settings["url"]
        token = home_assistant_settings["token"]
        call_entity = home_assistant_settings.get(
            "call_for_heat_entity", "binary_sensor.call_for_heat")
    # Use the shorter lifetime if the same entity is requested as both a
    # temperature and a heat signal. Never extend the age of cached checked_at.
    if entity == call_entity:
        max_age = 5
    elif max_age is None:
        max_age = 60
    return home_assistant_client.read(url, token, entity, max_age=max_age, force=force)


HEAT_SIGNAL_HEALTH_FILE = BASE_DIR / "data" / "ha_heat_signal_health.json"
_heat_signal_health_lock = threading.Lock()
_heat_signal_health_loaded = False
_heat_signal_health = {"down_since": None, "warned": False}
HEAT_SIGNAL_WARNING_SECONDS = 300


def update_heat_signal_health(configured, connected, now=None):
    """Persist long Home Assistant Heat Call outages as activity events."""
    global _heat_signal_health_loaded
    if not configured:
        return
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    with _heat_signal_health_lock:
        if not _heat_signal_health_loaded:
            try:
                stored = json.loads(HEAT_SIGNAL_HEALTH_FILE.read_text())
                down_since = stored.get("down_since")
                if down_since:
                    utc_stamp(down_since)
                _heat_signal_health.update(down_since=down_since, warned=bool(stored.get("warned")))
            except FileNotFoundError:
                pass
            except Exception:
                logger.exception("Could not load Heat Call outage state")
            _heat_signal_health_loaded = True

        down_since = _heat_signal_health.get("down_since")
        warned = bool(_heat_signal_health.get("warned"))
        changed = False
        if not connected:
            if down_since is None:
                down_since = now.isoformat()
                _heat_signal_health["down_since"] = down_since
                _heat_signal_health["warned"] = False
                changed = True
            elapsed = max(0.0, (now - utc_stamp(down_since)).total_seconds())
            if elapsed >= HEAT_SIGNAL_WARNING_SECONDS and not warned:
                try:
                    db.add_activity(
                        "NETWORK", "Heat Call connection unavailable",
                        "Home Assistant Heat Call has been unavailable for at least 5 minutes",
                        response="OUTAGE"
                    )
                    logger.warning("Home Assistant Heat Call unavailable for %.0f seconds", elapsed)
                    _heat_signal_health["warned"] = True
                    changed = True
                except Exception:
                    logger.exception("Could not record Heat Call outage activity")
        elif down_since is not None:
            elapsed = max(0.0, (now - utc_stamp(down_since)).total_seconds())
            recovery_logged = not warned
            if warned:
                try:
                    db.add_activity(
                        "NETWORK", "Heat Call connection restored",
                        "Home Assistant Heat Call recovered after %.1f minutes" % (elapsed / 60.0),
                        response="RESTORED"
                    )
                    recovery_logged = True
                except Exception:
                    logger.exception("Could not record Heat Call recovery activity")
                    recovery_logged = False
            if recovery_logged:
                _heat_signal_health["down_since"] = None
                _heat_signal_health["warned"] = False
                changed = True

        if changed:
            HEAT_SIGNAL_HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
            temp_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=HEAT_SIGNAL_HEALTH_FILE.parent,
                    prefix=".ha_heat_health.", delete=False
                ) as handle:
                    json.dump(_heat_signal_health, handle, sort_keys=True)
                    handle.flush(); os.fsync(handle.fileno()); temp_path = handle.name
                os.replace(temp_path, HEAT_SIGNAL_HEALTH_FILE)
                dir_fd = os.open(str(HEAT_SIGNAL_HEALTH_FILE.parent), os.O_DIRECTORY)
                try:
                    os.fsync(dir_fd)
                finally:
                    os.close(dir_fd)
            except OSError:
                logger.exception("Could not persist Heat Call outage state")
                if temp_path:
                    try: os.unlink(temp_path)
                    except OSError: pass


def get_home_assistant_heat_demand():

    with home_assistant_lock:

        call_entity = home_assistant_settings.get(
            "call_for_heat_entity",
            "binary_sensor.call_for_heat"
        )

        temperature_entity = (
            home_assistant_settings.get(
                "heat_demand_temperature_entity",
                "sensor.indoor_temperature_heat_demand"
            )
        )

    call_status = get_home_assistant_entity_state(
        call_entity
    )

    temperature_status = (
        get_home_assistant_entity_state(
            temperature_entity
        )
    )

    signal = heat_signal(call_status, datetime.now(timezone.utc))
    update_heat_signal_health(signal.get("configured"), signal.get("connected"))
    active = signal["active"]

    temperature = None

    if temperature_status.get("connected"):

        raw_temperature = (
            temperature_status.get("state")
        )

        try:

            if str(
                raw_temperature
            ).strip().lower() not in (
                "",
                "unknown",
                "unavailable",
                "none"
            ):

                temperature = finite_temperature(raw_temperature, -40, 80)

        except (TypeError, ValueError):
            temperature = None

    attributes = temperature_status.get(
        "attributes",
        {}
    ) or {}

    calling_count = attributes.get(
        "calling_count"
    )

    try:
        calling_count = int(
            calling_count
        )
    except (TypeError, ValueError):
        calling_count = None

    return {
        "configured":
            bool(
                call_status.get("configured")
            ),

        "connected":
            bool(signal["connected"]),

        "active":
            active,

        "call_for_heat_entity":
            call_entity,

        "temperature_entity":
            temperature_entity,

        "temperature":
            temperature,

        "calling_count":
            calling_count,

        "calling_thermostats":
            attributes.get(
                "calling_thermostats"
            ),

        "call_status":
            call_status,

        "temperature_status":
            temperature_status
    }


def log_home_assistant_heat_demand(
    active,
    temperature=None,
    calling_count=None
):
    """
    Log only real OFF -> ON / ON -> OFF transitions.

    Initial state after Woody Monitor restart establishes a baseline
    and is intentionally not logged as a new heat-demand event.
    """

    global heat_demand_log_initialized
    global heat_demand_last_state

    if active is None:
        return

    active = bool(
        active
    )

    with heat_demand_log_lock:

        if not heat_demand_log_initialized:

            heat_demand_last_state = active
            heat_demand_log_initialized = True
            return

        previous = heat_demand_last_state

        if previous == active:
            return

        heat_demand_last_state = active

    details = (
        "Home Assistant · "
        "call_for_heat = "
        + (
            "ON"
            if active
            else "OFF"
        )
    )

    if temperature is not None:

        details += (
            f" · Heat demand temp "
            f"{float(temperature):.1f} °C"
        )

    if calling_count is not None:

        details += (
            f" · {int(calling_count)} "
            f"thermostat"
            + (
                ""
                if int(calling_count) == 1
                else "s"
            )
        )

    db.add_activity(
        "HOUSE",
        (
            "Heat demand started"
            if active
            else "Heat demand ended"
        ),
        details,
        payload=(
            "ON"
            if active
            else "OFF"
        ),
        response="OK"
    )

    logger.info(
        "Home Assistant heat demand changed: %s "
        "(temperature=%s, calling_count=%s)",
        (
            "ON"
            if active
            else "OFF"
        ),
        temperature,
        calling_count
    )


# ============================================================
# NETWORK MONITOR
# ============================================================

NETWORK_INTERFACE = os.environ.get(
    "WOODY_NETWORK_INTERFACE",
    "wlan0"
)

network_log_state = {
    "initialized": False,
    "connected": False,
    "ip": None,
    "changed_monotonic": None,
}


def get_interface_ipv4(interface):

    try:

        sock = socket.socket(
            socket.AF_INET,
            socket.SOCK_DGRAM
        )

        result = fcntl.ioctl(
            sock.fileno(),
            0x8915,
            struct.pack(
                "256s",
                interface[:15].encode()
            )
        )

        sock.close()

        return socket.inet_ntoa(
            result[20:24]
        )

    except Exception:

        return None


def network_interface_is_up(interface):

    try:

        state_file = Path(
            f"/sys/class/net/{interface}/operstate"
        )

        return (
            state_file.read_text().strip()
            == "up"
        )

    except Exception:

        return False


def log_network_state(
    connected,
    ip=None
):

    global network_log_state

    initialized = (
        network_log_state["initialized"]
    )

    previous_connected = (
        network_log_state["connected"]
    )

    previous_ip = (
        network_log_state["ip"]
    )

    if not initialized:

        network_log_state["initialized"] = True
        network_log_state["connected"] = connected
        network_log_state["ip"] = ip
        network_log_state["changed_monotonic"] = time.monotonic()

        if connected:

            db.add_activity(
                "NETWORK",
                "Network connected",
                (
                    f"{NETWORK_INTERFACE}: "
                    f"{ip}"
                ),
                response="OK"
            )

        else:

            db.add_activity(
                "NETWORK",
                "Network disconnected",
                (
                    f"{NETWORK_INTERFACE} "
                    f"is unavailable"
                ),
                response="ERROR"
            )

        return


    if connected != previous_connected:

        network_log_state["connected"] = connected
        network_log_state["ip"] = ip
        network_log_state["changed_monotonic"] = time.monotonic()

        if connected:

            db.add_activity(
                "NETWORK",
                "Network connected",
                (
                    f"{NETWORK_INTERFACE}: "
                    f"{ip}"
                ),
                response="OK"
            )

        else:

            db.add_activity(
                "NETWORK",
                "Network disconnected",
                (
                    f"Connection lost on "
                    f"{NETWORK_INTERFACE}"
                ),
                response="ERROR"
            )

        return


    # Log an IP change while the interface remains connected.
    if (
        connected
        and ip
        and previous_ip
        and ip != previous_ip
    ):

        network_log_state["ip"] = ip

        db.add_activity(
            "NETWORK",
            "IP address changed",
            (
                f"{previous_ip} → {ip} "
                f"on {NETWORK_INTERFACE}"
            ),
            response="OK"
        )


def network_monitor_loop():

    while True:

        try:

            interface_up = (
                network_interface_is_up(
                    NETWORK_INTERFACE
                )
            )

            ip = get_interface_ipv4(
                NETWORK_INTERFACE
            )

            connected = bool(
                interface_up and ip
            )

            log_network_state(
                connected,
                ip
            )

        except Exception:

            logger.exception(
                "Network monitor error"
            )

        time.sleep(1)


# ============================================================
# AUTOMATIC BURNER COMMAND NETWORK GUARD
# ============================================================

AUTOMATIC_COMMAND_NETWORK_STABLE_SECONDS = 60


def automatic_command_network_ready():
    """
    Fail-safe for automatic burner START/STOP commands.

    The configured network interface must:
      - currently be UP,
      - currently have an IPv4 address,
      - be reported connected by the network monitor,
      - have been stable for at least 60 seconds.

    Manual burner commands are intentionally not affected.
    """

    interface_up = network_interface_is_up(
        NETWORK_INTERFACE
    )

    ip = get_interface_ipv4(
        NETWORK_INTERFACE
    )

    # Direct check at the exact time a command is considered.
    if not interface_up or not ip:
        return False, "network unavailable"

    if not network_log_state.get("initialized"):
        return False, "network state not initialized"

    if not network_log_state.get("connected"):
        return False, "network monitor reports disconnected"

    changed = network_log_state.get(
        "changed_monotonic"
    )

    if changed is None:
        return False, "network stability time unknown"

    stable_seconds = (
        time.monotonic() - changed
    )

    if (
        stable_seconds
        < AUTOMATIC_COMMAND_NETWORK_STABLE_SECONDS
    ):
        remaining = max(
            0,
            AUTOMATIC_COMMAND_NETWORK_STABLE_SECONDS
            - stable_seconds
        )

        return (
            False,
            f"network stabilizing "
            f"({remaining:.0f}s remaining)"
        )

    return True, "network stable"




# ============================================================
# NETWORK_REBOOT_WATCHDOG
# ============================================================

NETWORK_WATCHDOG_FILE = (
    BASE_DIR / "data" / "network_watchdog.json"
)

NETWORK_WATCHDOG_INTERVAL = 60
NETWORK_WATCHDOG_REBOOT_AFTER = 30 * 60
NETWORK_WATCHDOG_GRACE = 5 * 60
NETWORK_WATCHDOG_MAX_DAILY = 5

network_watchdog_lock = threading.RLock()

network_watchdog_settings = {
    "enabled": False,
    "reboots": []
}

network_watchdog_state = {
    "status": "disabled",
    "gateway": None,
    "interface": None,
    "local_network": None,
    "internet": None,
    "offline_since": None,
    "offline_seconds": 0,
    "last_check": None,
    "last_online": None,
    "startup_grace": True,
    "reboot_pending": False
}


def load_network_watchdog_settings():

    try:
        if not NETWORK_WATCHDOG_FILE.exists():
            return

        with NETWORK_WATCHDOG_FILE.open(
            "r",
            encoding="utf-8"
        ) as f:
            data = json.load(f)

        with network_watchdog_lock:

            network_watchdog_settings["enabled"] = bool(
                data.get("enabled", False)
            )

            history = data.get("reboots", [])

            network_watchdog_settings["reboots"] = (
                history
                if isinstance(history, list)
                else []
            )

    except Exception:
        logger.exception(
            "Could not load network watchdog settings"
        )


def save_network_watchdog_settings():

    try:
        NETWORK_WATCHDOG_FILE.parent.mkdir(
            parents=True,
            exist_ok=True
        )

        with network_watchdog_lock:
            data = {
                "enabled":
                    network_watchdog_settings["enabled"],
                "reboots":
                    list(
                        network_watchdog_settings["reboots"]
                    )
            }

        tmp = NETWORK_WATCHDOG_FILE.with_suffix(".tmp")

        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

        tmp.replace(NETWORK_WATCHDOG_FILE)

    except Exception:
        logger.exception(
            "Could not save network watchdog settings"
        )


def network_watchdog_route():

    try:
        result = subprocess.run(
            ["ip", "-4", "route", "show", "default"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False
        )

        for line in result.stdout.splitlines():

            parts = line.split()

            if not parts or parts[0] != "default":
                continue

            gateway = None
            interface = None

            if "via" in parts:
                i = parts.index("via")
                if i + 1 < len(parts):
                    gateway = parts[i + 1]

            if "dev" in parts:
                i = parts.index("dev")
                if i + 1 < len(parts):
                    interface = parts[i + 1]

            return gateway, interface

    except Exception:
        logger.exception(
            "Network watchdog route check failed"
        )

    return None, None


def network_watchdog_ping(host):

    if not host:
        return False

    try:
        result = subprocess.run(
            [
                "ping",
                "-n",
                "-c", "1",
                "-W", "3",
                str(host)
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False
        )

        return result.returncode == 0

    except Exception:
        return False


def network_watchdog_internet():

    # Test two public IP addresses without relying on DNS.
    for host in ("1.1.1.1", "8.8.8.8"):

        if network_watchdog_ping(host):
            return True

    # Fallback for networks where ICMP is blocked.
    for target in (
        ("1.1.1.1", 443),
        ("8.8.8.8", 53)
    ):
        try:
            with socket.create_connection(
                target,
                timeout=4
            ):
                return True
        except OSError:
            pass

    return False


def network_watchdog_reboots_today():

    now = datetime.now().astimezone()
    today = now.date()
    cutoff = today - timedelta(days=7)

    valid = []
    count = 0

    with network_watchdog_lock:
        history = list(
            network_watchdog_settings["reboots"]
        )

    for item in history:

        try:
            dt = datetime.fromisoformat(item)

            if dt.tzinfo is None:
                dt = dt.astimezone()

            d = dt.astimezone().date()

            if d >= cutoff:
                valid.append(item)

            if d == today:
                count += 1

        except Exception:
            pass

    if valid != history:

        with network_watchdog_lock:
            network_watchdog_settings["reboots"] = valid

        save_network_watchdog_settings()

    return count


def get_network_watchdog_status():

    with network_watchdog_lock:
        result = dict(network_watchdog_state)
        enabled = network_watchdog_settings["enabled"]

    offline = int(
        result.get("offline_seconds") or 0
    )

    result.update({
        "enabled": enabled,
        "reboots_today":
            network_watchdog_reboots_today(),
        "max_reboots_per_day":
            NETWORK_WATCHDOG_MAX_DAILY,
        "reboot_after_minutes":
            NETWORK_WATCHDOG_REBOOT_AFTER // 60,
        "seconds_until_reboot":
            max(
                0,
                NETWORK_WATCHDOG_REBOOT_AFTER - offline
            )
    })

    return result


def network_watchdog_reboot():

    now = datetime.now().astimezone()

    with network_watchdog_lock:

        network_watchdog_settings[
            "reboots"
        ].append(now.isoformat())

        network_watchdog_state[
            "reboot_pending"
        ] = True

        network_watchdog_state[
            "status"
        ] = "rebooting"

    save_network_watchdog_settings()

    logger.critical(
        "Network watchdog: offline for 30 minutes - "
        "rebooting Raspberry Pi"
    )

    try:
        db.add_activity(
            "SYSTEM",
            "Network watchdog reboot",
            "Network unavailable for 30 minutes. "
            "Rebooting Raspberry Pi.",
            response="WARNING"
        )
    except Exception:
        logger.exception(
            "Could not log network watchdog reboot"
        )

    try:
        subprocess.run(
            ["sync"],
            timeout=10,
            check=False
        )
    except Exception:
        pass

    try:
        result = subprocess.run(
            [
                "sudo",
                "-n",
                "/usr/bin/systemctl",
                "reboot"
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False
        )

        if result.returncode != 0:

            logger.error(
                "Network watchdog reboot failed: %s",
                result.stderr.strip()
            )

            with network_watchdog_lock:
                network_watchdog_state[
                    "reboot_pending"
                ] = False
                network_watchdog_state[
                    "status"
                ] = "reboot_failed"

    except Exception:

        logger.exception(
            "Network watchdog reboot command failed"
        )

        with network_watchdog_lock:
            network_watchdog_state[
                "reboot_pending"
            ] = False
            network_watchdog_state[
                "status"
            ] = "reboot_failed"


def network_reboot_watchdog_loop():

    logger.info(
        "Network reboot watchdog started"
    )

    started = time.monotonic()
    previous_available = None

    while True:

        try:
            now = datetime.now().astimezone()

            with network_watchdog_lock:
                enabled = bool(
                    network_watchdog_settings["enabled"]
                )

            grace = (
                time.monotonic() - started
                < NETWORK_WATCHDOG_GRACE
            )

            gateway, interface = network_watchdog_route()

            local_ok = (
                network_watchdog_ping(gateway)
                if gateway
                else False
            )

            internet_ok = network_watchdog_internet()

            # Both local router access and Internet must work.
            available = local_ok and internet_ok

            with network_watchdog_lock:

                network_watchdog_state["gateway"] = gateway
                network_watchdog_state["interface"] = interface
                network_watchdog_state["local_network"] = local_ok
                network_watchdog_state["internet"] = internet_ok
                network_watchdog_state["last_check"] = (
                    now.isoformat()
                )
                network_watchdog_state["startup_grace"] = grace

            if not enabled:

                with network_watchdog_lock:
                    network_watchdog_state["status"] = "disabled"
                    network_watchdog_state["offline_since"] = None
                    network_watchdog_state["offline_seconds"] = 0
                    network_watchdog_state["reboot_pending"] = False

                previous_available = None

            elif grace:

                with network_watchdog_lock:
                    network_watchdog_state[
                        "status"
                    ] = "startup_grace"
                    network_watchdog_state[
                        "offline_since"
                    ] = None
                    network_watchdog_state[
                        "offline_seconds"
                    ] = 0

                previous_available = None

            elif available:

                if previous_available is False:
                    logger.info(
                        "Network watchdog: connection restored"
                    )

                    try:
                        db.add_activity(
                            "NETWORK",
                            "Network restored",
                            "Router and Internet connectivity restored",
                            response="OK"
                        )
                    except Exception:
                        pass

                with network_watchdog_lock:
                    network_watchdog_state["status"] = "online"
                    network_watchdog_state["offline_since"] = None
                    network_watchdog_state["offline_seconds"] = 0
                    network_watchdog_state["last_online"] = (
                        now.isoformat()
                    )
                    network_watchdog_state["reboot_pending"] = False

                previous_available = True

            else:

                with network_watchdog_lock:

                    offline_since = network_watchdog_state[
                        "offline_since"
                    ]

                    if not offline_since:

                        offline_since = now.isoformat()

                        network_watchdog_state[
                            "offline_since"
                        ] = offline_since

                        logger.warning(
                            "Network watchdog: connectivity lost "
                            "local=%s internet=%s gateway=%s interface=%s",
                            local_ok,
                            internet_ok,
                            gateway,
                            interface
                        )

                    try:
                        dt = datetime.fromisoformat(
                            offline_since
                        )

                        seconds = int(
                            (now - dt).total_seconds()
                        )

                    except Exception:
                        seconds = 0

                    network_watchdog_state[
                        "offline_seconds"
                    ] = max(0, seconds)

                    if not local_ok:
                        network_watchdog_state[
                            "status"
                        ] = "network_unavailable"
                    else:
                        network_watchdog_state[
                            "status"
                        ] = "internet_unavailable"

                previous_available = False

                if seconds >= NETWORK_WATCHDOG_REBOOT_AFTER:

                    count = network_watchdog_reboots_today()

                    if count >= NETWORK_WATCHDOG_MAX_DAILY:

                        with network_watchdog_lock:
                            network_watchdog_state[
                                "status"
                            ] = "daily_limit_reached"

                    else:

                        with network_watchdog_lock:
                            pending = network_watchdog_state[
                                "reboot_pending"
                            ]

                        if not pending:
                            network_watchdog_reboot()

        except Exception:
            logger.exception(
                "Network reboot watchdog error"
            )

        time.sleep(NETWORK_WATCHDOG_INTERVAL)




# ============================================================
# SYSTEMD WATCHDOG
# ============================================================

def systemd_watchdog_loop():

    notify_socket = os.environ.get("NOTIFY_SOCKET")

    if not notify_socket:
        logger.info("systemd watchdog not available")
        return

    if notify_socket.startswith("@"):
        notify_socket = "\0" + notify_socket[1:]

    logger.info("systemd watchdog active")

    while True:

        try:
            sock = socket.socket(
                socket.AF_UNIX,
                socket.SOCK_DGRAM
            )

            sock.connect(notify_socket)
            sock.sendall(b"WATCHDOG=1")
            sock.close()

        except Exception:
            logger.exception(
                "systemd watchdog error"
            )

        time.sleep(10)


# ============================================================
# CONFIG
# ============================================================

DEVICE = os.environ.get("WOODY_SERIAL_DEVICE", "/dev/ttyUSB0")

HOST = os.environ.get("WOODY_HOST", "0.0.0.0")
PORT = int(os.environ.get("WOODY_PORT", "8080"))

LIVE_INTERVAL = 5
HISTORY_INTERVAL = 60

HISTORY_PARAMETERS = {
    "alarm",
    "boiler_temp",
    "boiler_return_temp",
    "chute_temp",
    "hotwater_temp",
    "outside_temp",
    "indoor_temp",
    "smoke_temp",
    "oxygen",
    "light",
    "flow",
    "magazine_content",
    "power",
    "power_kW",
    "feeder_time",
}

# MQTT
MQTT_SETTINGS_FILE = BASE_DIR / "data" / "mqtt.json"
mqtt_settings_lock = threading.RLock()

MQTT_DEFAULTS = {
    "enabled": True,
    "broker": os.environ.get(
        "WOODY_MQTT_BROKER",
        "localhost"
    ),
    "port": int(
        os.environ.get(
            "WOODY_MQTT_PORT",
            "1883"
        )
    ),
    "username": os.environ.get(
        "WOODY_MQTT_USERNAME",
        ""
    ),
    "password": os.environ.get(
        "WOODY_MQTT_PASSWORD",
        ""
    ),
    "topic": os.environ.get(
        "WOODY_MQTT_TOPIC",
        "woodymonitor"
    )
}


def load_mqtt_settings():

    settings = dict(MQTT_DEFAULTS)

    try:

        if MQTT_SETTINGS_FILE.exists():

            data = json.loads(
                MQTT_SETTINGS_FILE.read_text()
            )

            if isinstance(data, dict):

                for key in settings:
                    if key in data:
                        settings[key] = data[key]

    except Exception:
        logger.exception(
            "Could not load MQTT settings"
        )

    try:
        settings["port"] = int(
            settings["port"]
        )
    except Exception:
        settings["port"] = 1883

    settings["enabled"] = bool(
        settings.get("enabled", True)
    )

    settings["broker"] = str(
        settings.get("broker", "")
    ).strip()

    settings["username"] = str(
        settings.get("username", "")
    )

    settings["password"] = str(
        settings.get("password", "")
    )

    settings["topic"] = (
        str(
            settings.get(
                "topic",
                "woodymonitor"
            )
        )
        .strip()
        .strip("/")
    ) or "woodymonitor"

    return settings


mqtt_settings = load_mqtt_settings()

MQTT_ENABLED = mqtt_settings["enabled"]
MQTT_BROKER = mqtt_settings["broker"]
MQTT_PORT = mqtt_settings["port"]
MQTT_USERNAME = mqtt_settings["username"]
MQTT_PASSWORD = mqtt_settings["password"]
MQTT_TOPIC = mqtt_settings["topic"]

MQTT_INTERVAL = 5


def save_mqtt_settings():

    MQTT_SETTINGS_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp_file = MQTT_SETTINGS_FILE.with_suffix(
        ".json.tmp"
    )

    with mqtt_settings_lock:

        data = {
            "enabled": bool(MQTT_ENABLED),
            "broker": MQTT_BROKER,
            "port": int(MQTT_PORT),
            "username": MQTT_USERNAME,
            "password": MQTT_PASSWORD,
            "topic": MQTT_TOPIC
        }

        temp_file.write_text(
            json.dumps(
                data,
                indent=2
            )
        )

        temp_file.replace(
            MQTT_SETTINGS_FILE
        )

    try:
        MQTT_SETTINGS_FILE.chmod(0o600)
    except Exception:
        pass


# ============================================================
# LOGGING
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)

logger = logging.getLogger("woody-monitor")


# ============================================================
# APPLICATION
# ============================================================

app = FastAPI(
    title="Woody Monitor",
    description="Local API for Woody pellet burner monitoring",
    version=APP_VERSION
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============================================================
# DATABASE
# ============================================================

db = Database()

db.add_activity(
    "SYSTEM",
    "Woody Monitor started",
    "Woody Monitor service initialized"
)



# ============================================================
# PELLET CALIBRATION
# ============================================================

# Default calibration:
# 1200 grams in 360 seconds (6 minutes)
DEFAULT_FEEDER_GRAMS = 1200.0
DEFAULT_FEEDER_SECONDS = 360.0

feeder_calibration_lock = threading.Lock()

FEEDER_SETTINGS_FILE = str(BASE_DIR / "data" / "feeder_settings.json")

feeder_calibration = {
    "grams": DEFAULT_FEEDER_GRAMS,
    "seconds": DEFAULT_FEEDER_SECONDS
}


def load_feeder_calibration():

    global feeder_calibration

    try:

        path = Path(FEEDER_SETTINGS_FILE)

        if path.exists():

            with path.open("r") as f:
                data = json.load(f)

            grams = float(data.get(
                "grams",
                DEFAULT_FEEDER_GRAMS
            ))

            if 1 <= grams <= 10000:

                feeder_calibration["grams"] = grams

            logger.info(
                "Loaded feeder calibration: %.1f g / %.0f s",
                feeder_calibration["grams"],
                feeder_calibration["seconds"]
            )

    except Exception:

        logger.exception(
            "Could not load feeder calibration"
        )


def save_feeder_calibration():
    """Atomically and durably persist feeder calibration."""
    import os

    path = Path(FEEDER_SETTINGS_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")

    try:
        with temporary.open("w") as f:
            json.dump(feeder_calibration, f, indent=2)
            f.flush()
            os.fsync(f.fileno())

        os.replace(temporary, path)

        try:
            fd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError:
            pass
    finally:
        if temporary.exists():
            temporary.unlink()


def get_feeder_calibration():

    with feeder_calibration_lock:
        return dict(feeder_calibration)


# ============================================================
# SILO SETTINGS
# ============================================================

DEFAULT_SILO_CAPACITY_KG = 215.0
DEFAULT_LOW_PELLET_ALARM_KG = 25.0

SILO_SETTINGS_FILE = str(
    BASE_DIR / "data" / "silo_settings.json"
)

silo_settings_lock = threading.Lock()

silo_settings = {
    "capacity_kg": DEFAULT_SILO_CAPACITY_KG,
    "low_pellet_alarm_enabled": False,
    "low_pellet_alarm_kg": DEFAULT_LOW_PELLET_ALARM_KG,
    "last_refill_at": None,
    "last_refill_level_kg": None,
    "last_refill_source": None
}

low_pellet_alarm_lock = threading.Lock()

low_pellet_alarm_state = {
    "active": False,
    "level_kg": None,
    "threshold_kg": DEFAULT_LOW_PELLET_ALARM_KG
}


def load_silo_settings():

    try:

        path = Path(SILO_SETTINGS_FILE)

        if not path.exists():
            return

        with path.open(
            "r",
            encoding="utf-8"
        ) as f:
            data = json.load(f)

        capacity = float(
            data.get(
                "capacity_kg",
                DEFAULT_SILO_CAPACITY_KG
            )
        )

        threshold = float(
            data.get(
                "low_pellet_alarm_kg",
                DEFAULT_LOW_PELLET_ALARM_KG
            )
        )

        enabled = bool(
            data.get(
                "low_pellet_alarm_enabled",
                False
            )
        )

        with silo_settings_lock:

            if 1 <= capacity <= 5000:
                silo_settings["capacity_kg"] = capacity

            if 0 < threshold <= 5000:
                silo_settings[
                    "low_pellet_alarm_kg"
                ] = threshold

            silo_settings[
                "low_pellet_alarm_enabled"
            ] = enabled

            last_refill_at = data.get(
                "last_refill_at"
            )

            last_refill_level_kg = data.get(
                "last_refill_level_kg"
            )

            if last_refill_at:
                silo_settings[
                    "last_refill_at"
                ] = str(last_refill_at)

            if last_refill_level_kg is not None:
                try:
                    silo_settings[
                        "last_refill_level_kg"
                    ] = float(
                        last_refill_level_kg
                    )
                except (
                    TypeError,
                    ValueError
                ):
                    pass

            source = data.get("last_refill_source")
            silo_settings["last_refill_source"] = (
                source
                if source in {"operator_confirmed", "controller_history_confirmed"}
                else None
            )

        logger.info(
            "Loaded silo settings: capacity=%.1f kg, "
            "low pellet alarm=%s at %.1f kg",
            silo_settings["capacity_kg"],
            silo_settings["low_pellet_alarm_enabled"],
            silo_settings["low_pellet_alarm_kg"]
        )

    except Exception:

        logger.exception(
            "Could not load silo settings"
        )


def save_silo_settings():

    path = Path(SILO_SETTINGS_FILE)

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary = path.with_suffix(".tmp")

    with temporary.open(
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            silo_settings,
            f,
            indent=2
        )

    temporary.replace(path)


def get_silo_settings():

    with silo_settings_lock:
        result = dict(silo_settings)

    documented = (
        result.get("last_refill_source") in {"operator_confirmed", "controller_history_confirmed"}
        and bool(result.get("last_refill_at"))
        and result.get("last_refill_level_kg") is not None
    )
    result["refill_documented"] = documented
    if not documented:
        # Preserve legacy inferred values on disk for audit/rollback, but do not
        # present them as a real refill.
        result["last_refill_at"] = None
        result["last_refill_level_kg"] = None

    return result


def update_silo_refill_from_history():
    """Compatibility shim: reading settings must never infer or persist refills."""
    return get_silo_settings()


silo_forecast_cache = SnapshotCache(ttl_seconds=10.0)


def _silo_manual_content_edit_times(start_dt, end_dt):
    start_text = start_dt.astimezone(timezone.utc).isoformat()
    end_text = end_dt.astimezone(timezone.utc).isoformat()
    with db.lock:
        conn = db._connect()
        try:
            rows = conn.execute(
                """
                SELECT timestamp FROM activity_log
                WHERE type = 'SETTING'
                  AND event = 'magazine_content'
                  AND timestamp >= ?
                  AND timestamp <= ?
                ORDER BY timestamp
                """,
                (start_text, end_text),
            ).fetchall()
        finally:
            conn.close()
    return [row["timestamp"] for row in rows]


def _silo_consumption_for_period(start_dt, end_dt):
    if start_dt >= end_dt:
        return None
    result = pellet_consumption(
        hours=168,
        start=start_dt.astimezone(timezone.utc).isoformat(),
        end=end_dt.astimezone(timezone.utc).isoformat(),
    )
    total = float(result.get("total_kg", 0) or 0)
    daily = average_per_day(total, start_dt, end_dt)
    if daily is None:
        return None
    return {
        "total_kg": total,
        "daily_kg": daily,
        "start": start_dt,
        "source": "feeder_runtime_since_documented_refill",
    }


def _reconcile_silo_refill_from_history(generated_at):
    """Commit a refill request only after controller history confirms it."""
    settings = get_silo_settings()
    with silo_settings_lock:
        previous_refill_at = silo_settings.get("last_refill_at")

    start_dt = as_utc(previous_refill_at) if previous_refill_at else generated_at - timedelta(days=90)
    start_text = start_dt.astimezone(timezone.utc).isoformat()
    end_text = generated_at.astimezone(timezone.utc).isoformat()

    with db.lock:
        conn = db._connect()
        try:
            events = conn.execute(
                """SELECT timestamp, payload FROM activity_log
                   WHERE type = 'SILO' AND event = 'Refill requested'
                     AND timestamp >= ? AND timestamp <= ?
                   ORDER BY timestamp""",
                (start_text, end_text),
            ).fetchall()
            readings = conn.execute(
                """SELECT timestamp, value FROM measurements
                   WHERE parameter = 'magazine_content'
                     AND timestamp >= ? AND timestamp <= ?
                   ORDER BY timestamp""",
                (start_text, end_text),
            ).fetchall()
        finally:
            conn.close()

    attempts = []
    for event in events:
        try:
            payload = json.loads(event["payload"] or "{}")
            if payload.get("intent") != "refill":
                continue
            attempts.append({
                "timestamp": payload.get("request_timestamp") or event["timestamp"],
                "old_kg": payload.get("old_kg"),
                "requested_kg": payload.get("requested_kg"),
                "intent": "refill",
            })
        except (TypeError, ValueError, AttributeError):
            continue

    candidate = detect_verified_refill(
        [dict(row) for row in readings],
        attempts,
        last_refill_at=previous_refill_at,
    )
    if candidate is None:
        return settings

    with silo_settings_lock:
        # A concurrent request may already have committed this or a newer fill.
        current_refill = silo_settings.get("last_refill_at")
        if current_refill:
            try:
                if as_utc(current_refill) >= as_utc(candidate["timestamp"]):
                    return dict(silo_settings)
            except (TypeError, ValueError):
                pass

        previous = copy.deepcopy(silo_settings)
        silo_settings["last_refill_at"] = candidate["timestamp"]
        silo_settings["last_refill_level_kg"] = candidate["level_kg"]
        silo_settings["last_refill_source"] = "controller_history_confirmed"
        try:
            save_silo_settings()
            db.add_activity(
                "SILO",
                "Pellet refill confirmed from controller history",
                f"Observed {candidate['level_kg']:.1f} kg at {candidate['timestamp']}; "
                f"increase {candidate['increase_kg']:.1f} kg from requested refill level.",
                payload=json.dumps(candidate, sort_keys=True),
                response="VERIFIED",
            )
        except Exception:
            silo_settings.clear()
            silo_settings.update(previous)
            try:
                save_silo_settings()
            except Exception:
                logger.exception("Could not restore silo settings after refill reconciliation failure")
            logger.exception("Could not persist controller-confirmed silo refill")
            return dict(silo_settings)

        return dict(silo_settings)


def _build_silo_forecast_snapshot():
    generated_at = utc_now()

    with state_lock:
        live = copy.deepcopy(live_data)

    values = live.get("values") or {}
    current_kg = values.get("magazine_content")
    current_timestamp = live.get("timestamp")
    current_fresh = False
    try:
        live_dt = as_utc(current_timestamp)
        age_seconds = (generated_at - live_dt).total_seconds()
        current_fresh = (
            bool(live.get("connected"))
            and -30 <= age_seconds <= 120
        )
    except (TypeError, ValueError):
        current_fresh = False

    _reconcile_silo_refill_from_history(generated_at)
    settings = get_silo_settings()
    documented_refill = bool(settings.get("refill_documented"))
    refill_dt = None
    if documented_refill:
        try:
            refill_dt = as_utc(settings.get("last_refill_at"))
            if refill_dt > generated_at:
                documented_refill = False
                refill_dt = None
        except (TypeError, ValueError):
            documented_refill = False
            refill_dt = None

    history_start = generated_at - timedelta(days=90)
    if refill_dt and refill_dt > history_start:
        history_start = refill_dt

    # The forecast only needs a consistent display history. Keep the query
    # bounded to reduce SQLite read pressure on the Pi and to exclude old
    # calibration-era chart spikes from the current trend.
    chart_start = max(history_start, generated_at - timedelta(days=35))
    if documented_refill:
        raw_history = db.get_history(
            ["magazine_content"],
            chart_start.isoformat(),
            generated_at.isoformat(),
            bucket_seconds=3600,
        )
        edit_times = _silo_manual_content_edit_times(chart_start, generated_at)
        history = normalize_history(
            raw_history,
            edit_times,
            edit_window_seconds=120,
            edit_bucket_seconds=3600,
        )
        history = stabilize_history(history, threshold_kg=25.0, confirmations=2)
        history = suppress_undocumented_increases(
            history,
            refill_at=settings.get("last_refill_at"),
            refill_level_kg=settings.get("last_refill_level_kg"),
            threshold_kg=25.0,
        )
        history = downsample_history(history, max_points=120)
    else:
        # Without a documented fill there is no trustworthy start for an
        # actual-content cycle. The chart starts at the current live snapshot.
        history = []

    consumption = None
    if documented_refill and refill_dt and refill_dt < generated_at:
        consumption = _silo_consumption_for_period(refill_dt, generated_at)

    if consumption is None:
        seven_day_start = generated_at - timedelta(days=7)
        weekly = _silo_consumption_for_period(seven_day_start, generated_at)
        if weekly is not None:
            weekly["source"] = "seven_day_feeder_runtime"
            consumption = weekly

    if consumption is None:
        consumption = {
            "total_kg": None,
            "daily_kg": None,
            "start": generated_at - timedelta(days=7),
            "source": "unavailable",
        }

    return build_forecast_snapshot(
        generated_at=generated_at,
        timezone_name=get_timezone_name(),
        current_kg=current_kg,
        current_timestamp=current_timestamp,
        current_fresh=current_fresh,
        history=history,
        daily_consumption=consumption["daily_kg"],
        consumption_total_kg=consumption["total_kg"],
        consumption_period_start=consumption["start"],
        consumption_source=consumption["source"],
        last_refill_at=settings.get("last_refill_at"),
        last_refill_level_kg=settings.get("last_refill_level_kg"),
        refill_documented=documented_refill,
    )


def get_low_pellet_alarm_state():

    with low_pellet_alarm_lock:
        return dict(low_pellet_alarm_state)


def evaluate_low_pellet_alarm(values):

    try:

        raw_level = values.get(
            "magazine_content"
        )

        if raw_level is None:
            return

        level = float(raw_level)

        if not (
            level >= 0 and
            level < 10000
        ):
            return

    except (
        TypeError,
        ValueError,
        AttributeError
    ):
        return

    with silo_settings_lock:

        enabled = bool(
            silo_settings.get(
                "low_pellet_alarm_enabled",
                False
            )
        )

        threshold = float(
            silo_settings.get(
                "low_pellet_alarm_kg",
                DEFAULT_LOW_PELLET_ALARM_KG
            )
        )

    with low_pellet_alarm_lock:

        was_active = bool(
            low_pellet_alarm_state[
                "active"
            ]
        )

        low_pellet_alarm_state[
            "level_kg"
        ] = level

        low_pellet_alarm_state[
            "threshold_kg"
        ] = threshold

        should_be_active = (
            enabled and
            level <= threshold
        )

        low_pellet_alarm_state[
            "active"
        ] = should_be_active

    # Alarm transition: inactive -> active
    if should_be_active and not was_active:

        db.add_activity(
            "ALARM",
            "Low pellet level",
            (
                f"{level:.1f} kg remaining "
                f"(alarm level {threshold:.1f} kg)"
            ),
            response="WARNING"
        )

        logger.warning(
            "Low pellet alarm active: %.1f kg "
            "(threshold %.1f kg)",
            level,
            threshold
        )

    # Alarm transition: active -> cleared
    elif was_active and not should_be_active:

        db.add_activity(
            "ALARM",
            "Low pellet alarm cleared",
            (
                f"{level:.1f} kg remaining "
                f"(alarm level {threshold:.1f} kg)"
            ),
            response="OK"
        )

        logger.info(
            "Low pellet alarm cleared: %.1f kg "
            "(threshold %.1f kg)",
            level,
            threshold
        )


load_silo_settings()


# ============================================================
# CLEANING SETTINGS
# ============================================================

CLEANING_SETTINGS_FILE = str(
    BASE_DIR / "data" / "cleaning_settings.json"
)

DEFAULT_CLEANING_INTERVAL_DAYS = 30

cleaning_settings_lock = threading.Lock()

cleaning_settings = normalize_settings({
    "last_cleaning": None,
    "interval_days": DEFAULT_CLEANING_INTERVAL_DAYS
})
cleaning_analyzer = CleaningAnalyzer(BASE_DIR / "data" / "woody.db")


def load_cleaning_settings():

    global cleaning_settings

    try:

        path = Path(CLEANING_SETTINGS_FILE)

        if not path.exists():
            return

        with path.open("r") as f:
            data = json.load(f)

        interval_days = int(
            data.get(
                "interval_days",
                DEFAULT_CLEANING_INTERVAL_DAYS
            )
        )

        last_cleaning = data.get(
            "last_cleaning"
        )

        if 1 <= interval_days <= 3650:
            cleaning_settings["interval_days"] = interval_days

        if (
            last_cleaning is None or
            isinstance(last_cleaning, str)
        ):
            cleaning_settings["last_cleaning"] = last_cleaning

        # Extend the existing file; retain legacy reminders and unclassified history.
        cleaning_settings = normalize_settings({
            **cleaning_settings,
            "components": data.get("components", {}),
            "history": data.get("history", []),
        })

        logger.info(
            "Loaded cleaning settings: %s / %d days",
            cleaning_settings["last_cleaning"],
            cleaning_settings["interval_days"]
        )

    except Exception:

        logger.exception(
            "Could not load cleaning settings"
        )


def save_cleaning_settings():

    path = Path(CLEANING_SETTINGS_FILE)

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary = path.with_suffix(".tmp")

    with temporary.open("w") as f:
        json.dump(
            cleaning_settings,
            f,
            indent=2
        )

    temporary.replace(path)


def get_cleaning_settings():

    with cleaning_settings_lock:
        return copy.deepcopy(cleaning_settings)



# ============================================================
# ADVANCED TIMER
# ============================================================

ADVANCED_TIMER_FILE = str(
    BASE_DIR / "data" / "advanced_timer.json"
)


advanced_timer_lock = threading.RLock()

ADVANCED_TIMER_DAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


def default_advanced_timer_schedule():

    return {
        day: [False] * 24
        for day in ADVANCED_TIMER_DAYS
    }


advanced_timer_settings = {
    "enabled": False,
    "test_mode": True,
    "schedule": default_advanced_timer_schedule(),
    "last_slot": None,
    "last_action": None,
    "heat_indicator_enabled": True,
    "heat_demand_minutes": 30,
    "auto_timer_enabled": False,
    "auto_timer_mode": "live",
    **HEAT_DEFAULTS,
}


def validate_advanced_timer_schedule(schedule):

    if not isinstance(schedule, dict):
        return False

    for day in ADVANCED_TIMER_DAYS:

        hours = schedule.get(day)

        if (
            not isinstance(hours, list)
            or len(hours) != 24
        ):
            return False

        if not all(
            isinstance(value, bool)
            for value in hours
        ):
            return False

    return True


timer_configuration_error = None


def load_advanced_timer_settings():
    global timer_configuration_error
    try:
        path = Path(ADVANCED_TIMER_FILE)
        if not path.exists():
            return
        validated = validate_timer_config(json.loads(path.read_text()))
        with advanced_timer_lock:
            advanced_timer_settings.update(validated)
        timer_configuration_error = None
    except (OSError, ValueError, TypeError, KeyError) as exc:
        # Never enable a default/all-day plan from a partly valid file.
        with advanced_timer_lock:
            advanced_timer_settings.update(
                enabled=False, test_mode=True, auto_timer_enabled=False,
                schedule=default_advanced_timer_schedule(),
            )
        timer_configuration_error = str(exc)
        logger.error("Automatic heating blocked: invalid timer configuration: %s", exc)


def commit_advanced_timer_settings(candidate):
    validated = validate_timer_config(candidate)
    atomic_json(ADVANCED_TIMER_FILE, validated)
    advanced_timer_settings.clear()
    advanced_timer_settings.update(validated)


def save_advanced_timer_settings():
    commit_advanced_timer_settings(advanced_timer_settings)


def get_advanced_timer_settings():
    with advanced_timer_lock:
        result = validate_timer_config(advanced_timer_settings)
        result.setdefault("last_slot", None)
        result.setdefault("last_action", None)
        result["configuration_error"] = timer_configuration_error
        selected = next((p for p in result["plans"] if p["id"] == result["selected_plan_id"]), None)
        result["active_plan_name"] = (
            "Heat Call Auto" if result["auto_timer_enabled"] else selected["name"] if selected else "Ingen valgt tidsplan"
        )
        return result


# ============================================================
# TIMEZONE SETTINGS
# ============================================================

TIMEZONE_SETTINGS_FILE = str(BASE_DIR / "data" / "timezone_settings.json")

DEFAULT_TIMEZONE = "Europe/Copenhagen"

timezone_settings_lock = threading.Lock()

timezone_settings = {
    "timezone": DEFAULT_TIMEZONE
}


def load_timezone_settings():

    global timezone_settings

    try:

        path = Path(TIMEZONE_SETTINGS_FILE)

        if path.exists():

            with path.open("r") as f:
                data = json.load(f)

            selected = str(
                data.get(
                    "timezone",
                    DEFAULT_TIMEZONE
                )
            ).strip()

            if selected in available_timezones():

                timezone_settings["timezone"] = selected

            else:

                logger.warning(
                    "Invalid timezone '%s', using %s",
                    selected,
                    DEFAULT_TIMEZONE
                )

        logger.info(
            "Loaded timezone: %s",
            timezone_settings["timezone"]
        )

    except Exception:

        logger.exception(
            "Could not load timezone settings"
        )


def save_timezone_settings():

    path = Path(TIMEZONE_SETTINGS_FILE)

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary = path.with_suffix(".tmp")

    with temporary.open("w") as f:

        json.dump(
            timezone_settings,
            f,
            indent=2
        )

    temporary.replace(path)


def get_timezone_name():

    with timezone_settings_lock:
        return timezone_settings["timezone"]


def get_timezone():

    return ZoneInfo(
        get_timezone_name()
    )


def local_now():

    return datetime.now(
        timezone.utc
    ).astimezone(
        get_timezone()
    )


def utc_now():

    return datetime.now(
        timezone.utc
    )


# ============================================================
# CONTROLLER
# ============================================================

burner = None

state_lock = threading.Lock()

live_data = {
    "connected": False,
    "timestamp": None,
    "values": {},
    "errors": {}
}


# ============================================================
# PARAMETERS
# ============================================================

PARAMETERS = [
    "alarm",
    "autocalculation",
    "blower_cleaning",
    "blower_corr_high",
    "blower_corr_low",
    "blower_corr_mid",
    "blower_high",
    "blower_low",
    "blower_mid",
    "blower_off_time",

    "boiler_return_temp",
    "boiler_temp",
    "boiler_temp_diff_down",
    "boiler_temp_diff_up",
    "boiler_temp_min",
    "boiler_temp_set",

    "chute_temp",
    "chute_temp_max",

    "cleaning_interval",
    "cleaning_time",

    "comp_clean_blower",
    "comp_clean_interval",
    "comp_clean_time",
    "comp_clean_wait",

    "el_time",
    "el_time_perm",

    "feed_per_minute",
    "feeder_capacity",
    "feeder_capacity_max",
    "feeder_capacity_min",
    "feeder_high",
    "feeder_low",
    "feeder_time",

    "flow",

    "hotwater_temp",
    "hotwater_temp_diff",
    "hotwater_temp_set",

    "ignition_count",
    "ignition_time",

    "indoor_temp",

    "language",
    "light",
    "light_required",

    "magazine_content",

    "max_power",
    "min_power",
    "mode",
    "model",
    "motor_time",
    "motor_time_perm",

    "outside_temp",

    "oxygen",
    "oxygen_corr_10",
    "oxygen_corr_100",
    "oxygen_corr_50",
    "oxygen_corr_interval",
    "oxygen_desired",
    "oxygen_gain",
    "oxygen_high",
    "oxygen_low",
    "oxygen_mid",
    "oxygen_regulation",
    "oxygen_regulation_D",
    "oxygen_regulation_P",

    "power",
    "power_kW",

    "regulator_D",
    "regulator_I",
    "regulator_P",

    "smoke_temp",

    "time_minutes",

    "timer_heating_period",
    "timer_heating_start_1",
    "timer_heating_start_2",
    "timer_heating_start_3",
    "timer_heating_start_4",

    "timer_hotwater_period",
    "timer_hotwater_start_1",
    "timer_hotwater_start_2",
    "timer_hotwater_start_3",

    "version",
]


# ============================================================
# API: ABOUT
# ============================================================


# ============================================================
# WOODY_UI_SETTINGS_V1
# Persistent web UI settings
# ============================================================

UI_SETTINGS_FILE = Path("/data/ui_settings.json")

DEFAULT_UI_SETTINGS = {
    "burner_card_design": "classic"
}


def load_ui_settings():

    settings = dict(DEFAULT_UI_SETTINGS)

    try:

        if UI_SETTINGS_FILE.exists():

            with UI_SETTINGS_FILE.open(
                "r",
                encoding="utf-8"
            ) as f:

                saved = json.load(f)

            if isinstance(saved, dict):
                settings.update(saved)

    except Exception:

        logger.exception(
            "Could not load UI settings"
        )

    design = settings.get(
        "burner_card_design",
        "classic"
    )

    if design not in (
        "classic",
        "visual"
    ):
        design = "classic"

    settings[
        "burner_card_design"
    ] = design

    return settings


def save_ui_settings(settings):

    UI_SETTINGS_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary_file = (
        UI_SETTINGS_FILE.with_suffix(
            ".json.tmp"
        )
    )

    with temporary_file.open(
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            settings,
            f,
            indent=2
        )

    temporary_file.replace(
        UI_SETTINGS_FILE
    )


@app.get("/api/v1/settings/ui")
def get_ui_settings_api():

    return load_ui_settings()


@app.post("/api/v1/settings/ui")
def set_ui_settings_api(
    burner_card_design: str = Query(...)
):

    design = (
        str(burner_card_design)
        .strip()
        .lower()
    )

    if design not in (
        "classic",
        "visual"
    ):

        raise HTTPException(
            status_code=400,
            detail=(
                "burner_card_design must "
                "be classic or visual"
            )
        )

    settings = load_ui_settings()

    settings[
        "burner_card_design"
    ] = design

    save_ui_settings(
        settings
    )

    logger.info(
        "Burner card design changed to %s",
        design
    )

    return settings


# ============================================================
# API: NETWORK WATCHDOG
# ============================================================

@app.get("/api/v1/settings/network-watchdog")
def get_network_watchdog_api():

    return get_network_watchdog_status()


@app.post("/api/v1/settings/network-watchdog")
def set_network_watchdog_api(enabled: bool):

    with network_watchdog_lock:

        network_watchdog_settings[
            "enabled"
        ] = bool(enabled)

        network_watchdog_state[
            "offline_since"
        ] = None

        network_watchdog_state[
            "offline_seconds"
        ] = 0

        network_watchdog_state[
            "reboot_pending"
        ] = False

        if not enabled:
            network_watchdog_state[
                "status"
            ] = "disabled"

    save_network_watchdog_settings()

    logger.info(
        "Network reboot watchdog %s",
        "enabled" if enabled else "disabled"
    )

    return get_network_watchdog_status()


@app.get("/api/v1/about")
def get_about():

    return {
        "application": "Woody Monitor",
        "version": APP_VERSION,
        "api": "online"
    }


# ============================================================
# PELLET CURRENCY
# ============================================================

PELLET_CURRENCY_FILE = (
    BASE_DIR / "data" / "pellet_currency.json"
)

PELLET_CURRENCIES = {
    "DKK",
    "EUR",
    "SEK",
    "NOK",
    "GBP",
    "USD",
}


def load_pellet_currency():

    try:

        if not PELLET_CURRENCY_FILE.exists():
            return "DKK"

        with PELLET_CURRENCY_FILE.open(
            "r",
            encoding="utf-8"
        ) as f:
            data = json.load(f)

        currency = str(
            data.get("currency", "DKK")
        ).upper()

        if currency not in PELLET_CURRENCIES:
            return "DKK"

        return currency

    except Exception:

        logger.exception(
            "Could not load pellet currency"
        )

        return "DKK"


def save_pellet_currency(currency):

    PELLET_CURRENCY_FILE.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    with PELLET_CURRENCY_FILE.open(
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            {
                "currency": currency
            },
            f,
            indent=2
        )


@app.get("/api/v1/settings/pellet-currency")
def get_pellet_currency():

    return {
        "currency": load_pellet_currency()
    }


@app.post("/api/v1/settings/pellet-currency")
def set_pellet_currency(
    currency: str = Query(...)
):

    currency = currency.upper().strip()

    if currency not in PELLET_CURRENCIES:

        raise HTTPException(
            status_code=400,
            detail="Unsupported currency"
        )

    save_pellet_currency(currency)

    db.add_activity(
        "SETTING",
        "Pellet currency",
        currency,
        response="OK"
    )

    return {
        "currency": currency
    }


# ============================================================
# API: SYSTEM INFORMATION
# ============================================================

SD_STORAGE_WARNING_PERCENT = 80.0

storage_warning_state = {
    "active": False,
}


def _format_duration(seconds):
    try:
        seconds = max(0, int(seconds))
    except (TypeError, ValueError):
        return "--"

    days, seconds = divmod(seconds, 86400)
    hours, seconds = divmod(seconds, 3600)
    minutes, _ = divmod(seconds, 60)

    if days:
        return f"{days}d {hours}h {minutes}m"

    if hours:
        return f"{hours}h {minutes}m"

    return f"{minutes}m"


def _format_bytes(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "--"

    units = ["B", "KB", "MB", "GB", "TB"]

    for unit in units:
        if value < 1024 or unit == units[-1]:
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024

    return "--"


def _directory_size(path, exclude=None):
    total = 0

    try:
        root_path = os.path.abspath(os.fspath(path))
        excluded = os.path.abspath(os.fspath(exclude)) if exclude else None

        def is_excluded(candidate):
            if excluded is None:
                return False
            try:
                return os.path.commonpath((candidate, excluded)) == excluded
            except ValueError:
                return False

        for root, dirs, files in os.walk(root_path):
            dirs[:] = [
                name
                for name in dirs
                if not is_excluded(os.path.abspath(os.path.join(root, name)))
            ]

            for filename in files:
                file_path = os.path.join(root, filename)
                if is_excluded(file_path):
                    continue
                try:
                    if not os.path.islink(file_path):
                        total += os.path.getsize(file_path)
                except (OSError, FileNotFoundError):
                    pass

    except Exception:
        logger.exception("Could not calculate application size")

    return total


def _wifi_uptime_seconds(interface="wlan0"):
    try:
        operstate = Path(
            f"/sys/class/net/{interface}/operstate"
        ).read_text().strip()

        if operstate != "up":
            return None

        result = os.popen(
            f"nmcli -t -f GENERAL.CONNECTION device show {interface} 2>/dev/null"
        ).read().strip()

        if not result:
            return None

        # NetworkManager does not expose a reliable connection-start
        # timestamp through sysfs. Use Woody Monitor's network state
        # transition timestamp when available.
        if (
            network_log_state.get("initialized")
            and network_log_state.get("connected")
            and network_log_state.get("changed_monotonic")
        ):
            return (
                time.monotonic()
                - network_log_state["changed_monotonic"]
            )

    except Exception:
        pass

    return None


@app.get("/api/v1/system/info")
def get_system_info():

    now = datetime.now(timezone.utc)

    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            system_uptime_seconds = float(
                f.read().split()[0]
            )
    except Exception:
        system_uptime_seconds = 0

    boot_time = (
        now - timedelta(seconds=system_uptime_seconds)
    )

    try:
        database_path = BASE_DIR / "data" / "woody.db"
        database_size = database_path.stat().st_size
    except Exception:
        database_size = 0

    maintenance = get_maintenance_status(BASE_DIR)
    application_size = maintenance.get("application_size_bytes") or 0

    try:
        storage = disk_status(BASE_DIR)
        disk_total = storage["total_bytes"]
        disk_free = storage["free_bytes"]
        disk_used = storage["used_bytes"]
        disk_percent = storage["used_percent"]

    except Exception:
        disk_total = 0
        disk_used = 0
        disk_free = 0
        disk_percent = 0

    storage_warning = disk_percent >= SD_STORAGE_WARNING_PERCENT

    # Log only when the storage warning changes from inactive to active.
    # It becomes eligible for a new warning after usage drops below 80%.
    if storage_warning and not storage_warning_state["active"]:
        try:
            db.add_activity(
                "SYSTEM",
                "Storage warning",
                (
                    f"SD card usage is {disk_percent:.1f}% "
                    f"(warning threshold {SD_STORAGE_WARNING_PERCENT:.0f}%)"
                ),
                response="WARNING"
            )
        except Exception:
            logger.exception("Could not log storage warning")

    storage_warning_state["active"] = storage_warning

    wifi_seconds = _wifi_uptime_seconds("wlan0")

    try:
        import subprocess
        wifi_ssid = subprocess.run(
            ["iwgetid", "-r"],
            capture_output=True,
            text=True,
            timeout=3
        ).stdout.strip() or None
    except Exception:
        wifi_ssid = None

    return {
        "system_uptime": _format_duration(
            system_uptime_seconds
        ),
        "system_uptime_seconds": int(
            system_uptime_seconds
        ),
        "last_boot": boot_time.isoformat(),
        "wifi_ssid": wifi_ssid,
        "wifi_uptime": (
            _format_duration(wifi_seconds)
            if wifi_seconds is not None
            else "--"
        ),
        "wifi_uptime_seconds": (
            int(wifi_seconds)
            if wifi_seconds is not None
            else None
        ),
        "application_size": _format_bytes(
            application_size
        ),
        "application_size_bytes": application_size,
        "database_size": _format_bytes(
            database_size
        ),
        "database_size_bytes": database_size,
        "sd_total": _format_bytes(disk_total),
        "sd_used": _format_bytes(disk_used),
        "sd_free": _format_bytes(disk_free),
        "sd_used_percent": round(disk_percent, 1),
        "storage_warning": storage_warning,
        "storage_warning_threshold": SD_STORAGE_WARNING_PERCENT,
        "backup": get_backup_status(BASE_DIR),
        "maintenance": maintenance,
        "storage_critical": disk_percent >= 90,
        "storage_level": "critical" if disk_percent >= 90 else "warning" if disk_percent >= 80 else "cleanup" if disk_percent >= 70 else "normal"
    }


# ============================================================
# CONTROLLER CONNECTION
# ============================================================

def connect_controller():

    global burner

    logger.info(
        "Connecting to pellet controller: %s",
        DEVICE
    )

    try:

        burner = Protocol(
            DEVICE,
            "auto"
        )

        if burner.dummyDevice:

            logger.error(
                "Controller returned dummy device"
            )

            burner = None
            return False

        logger.info(
            "Controller connected "
            "(checksum=%s crlf=%s)",
            burner.checksum,
            burner.frame_term_crlf
        )

        return True

    except Exception:

        logger.exception(
            "Controller connection failed"
        )

        burner = None

        return False


# ============================================================
# CONTROLLER CHANGE LOGGING
# ============================================================

# Only meaningful state changes are logged here.
# Fast-changing values such as temperatures, power and feeder_time
# are deliberately excluded to keep the activity log useful.

controller_log_state = {
    "initialized": False,
    "connected": False,
    "mode": None,
    "alarm": None,
}


def log_controller_changes(
    connected,
    values
):

    global controller_log_state

    previous_initialized = controller_log_state["initialized"]
    previous_connected = controller_log_state["connected"]
    previous_mode = controller_log_state["mode"]
    previous_alarm = controller_log_state["alarm"]

    current_mode = values.get("mode")
    current_alarm = values.get("alarm")

    # --------------------------------------------------------
    # First successful controller read
    # --------------------------------------------------------

    if not previous_initialized:

        controller_log_state["initialized"] = True
        controller_log_state["connected"] = connected
        controller_log_state["mode"] = current_mode
        controller_log_state["alarm"] = current_alarm

        db.add_activity(
            "CONTROLLER",
            "Controller connected",
            f"Initial state: mode={current_mode}, alarm={current_alarm}",
            response="OK"
        )

        return

    # --------------------------------------------------------
    # Connection state
    # --------------------------------------------------------

    if connected != previous_connected:

        if connected:

            db.add_activity(
                "CONTROLLER",
                "Controller connected",
                "Controller connection restored",
                response="OK"
            )

        else:

            db.add_activity(
                "CONTROLLER",
                "Controller disconnected",
                "Connection to pellet controller lost",
                response="ERROR"
            )

    # --------------------------------------------------------
    # Burner mode
    # --------------------------------------------------------

    if (
        current_mode is not None
        and previous_mode is not None
        and str(current_mode) != str(previous_mode)
    ):

        db.add_activity(
            "BURNER",
            "Mode changed",
            f"{previous_mode} → {current_mode}",
            response="OK"
        )

    # --------------------------------------------------------
    # Alarm
    # --------------------------------------------------------

    if (
        current_alarm is not None
        and previous_alarm is not None
        and str(current_alarm).lower()
            != str(previous_alarm).lower()
    ):

        old_alarm = str(previous_alarm)
        new_alarm = str(current_alarm)

        db.add_activity(
            "ALARM",
            "Alarm changed",
            f"{old_alarm} → {new_alarm}",
            response="OK"
        )

    # --------------------------------------------------------
    # Save current state
    # --------------------------------------------------------

    controller_log_state["connected"] = connected
    controller_log_state["mode"] = current_mode
    controller_log_state["alarm"] = current_alarm


# ============================================================
# READ CONTROLLER
# ============================================================

def read_controller():

    global burner

    if burner is None:

        if not connect_controller():

            return

    values = {}
    errors = {}

    for parameter in PARAMETERS:

        try:

            value = burner.getItem(parameter)

            values[parameter] = value

        except Exception as exc:

            errors[parameter] = str(exc)

    timestamp = datetime.now(
        timezone.utc
    ).isoformat()

    # A complete read failure means the controller connection
    # is no longer usable. Individual parameter errors are still
    # allowed without marking the entire controller disconnected.
    if not values and errors:

        with state_lock:

            live_data["connected"] = False
            live_data["timestamp"] = timestamp
            live_data["values"] = {}
            live_data["errors"] = errors

        log_controller_changes(
            False,
            {}
        )

        try:
            if burner is not None:
                burner.close()
        except Exception:
            pass

        burner = None

        return

    with state_lock:

        live_data["connected"] = True
        live_data["timestamp"] = timestamp
        live_data["values"] = values
        live_data["errors"] = errors

    # Register meaningful controller state changes.
    log_controller_changes(
        True,
        values
    )

    return values


# ============================================================
# LIVE COLLECTOR
# ============================================================

def collector_loop():

    while True:

        try:

            values = read_controller()

            if values:

                evaluate_low_pellet_alarm(values)

                logger.info(
                    "Live update: %d/%d parameters",
                    len(values),
                    len(PARAMETERS)
                )

        except Exception:

            logger.exception(
                "Collector error"
            )

            with state_lock:
                live_data["connected"] = False

            # Register controller connection loss.
            log_controller_changes(
                False,
                {}
            )

            time.sleep(10)

        time.sleep(LIVE_INTERVAL)


# ============================================================
# MQTT
# ============================================================

mqtt_client = None
mqtt_connected = False

# MQTT recovery state.
# Access is protected because callbacks run in the Paho
# network thread while the publish loop runs separately.
mqtt_recovery_lock = threading.Lock()
mqtt_last_reconnect_attempt = 0.0
mqtt_last_publish_success = 0.0

MQTT_RECONNECT_MIN_DELAY = 2
MQTT_RECONNECT_MAX_DELAY = 60
MQTT_RECOVERY_INTERVAL = 15

# QoS 1 heartbeat verifies that the broker is actually
# acknowledging MQTT traffic. This detects connections that
# appear alive locally but no longer reach the broker.
MQTT_HEARTBEAT_INTERVAL = 15
MQTT_HEARTBEAT_TIMEOUT = 10

mqtt_log_state = {
    "initialized": False,
    "connected": False,
}


def log_mqtt_connection_state(
    connected,
    details=None
):

    global mqtt_log_state

    previous_initialized = (
        mqtt_log_state["initialized"]
    )

    previous_connected = (
        mqtt_log_state["connected"]
    )

    # First observed MQTT state.
    if not previous_initialized:

        mqtt_log_state["initialized"] = True
        mqtt_log_state["connected"] = connected

        if connected:

            db.add_activity(
                "MQTT",
                "MQTT connected",
                details or "MQTT connection established",
                response="OK"
            )

        else:

            db.add_activity(
                "MQTT",
                "MQTT disconnected",
                details or "MQTT connection unavailable",
                response="ERROR"
            )

        return

    # Only log actual state changes.
    if connected == previous_connected:
        return

    mqtt_log_state["connected"] = connected

    if connected:

        db.add_activity(
            "MQTT",
            "MQTT connected",
            details or "MQTT connection restored",
            response="OK"
        )

    else:

        db.add_activity(
            "MQTT",
            "MQTT disconnected",
            details or "MQTT connection lost",
            response="ERROR"
        )


def mqtt_on_connect(client, userdata, flags, reason_code, properties):
    global mqtt_connected
    global mqtt_last_publish_success

    if reason_code.is_failure:

        mqtt_connected = False

        logger.error(
            "MQTT connection failed: %s",
            reason_code
        )

        log_mqtt_connection_state(
            False,
            f"Connection failed: {reason_code}"
        )

    else:

        mqtt_connected = True

        with mqtt_recovery_lock:
            mqtt_last_publish_success = time.monotonic()

        log_mqtt_connection_state(
            True,
            f"Connected to {MQTT_BROKER}:{MQTT_PORT}"
        )

        command_topic = f"{MQTT_TOPIC}/command/#"

        try:
            client.subscribe(
                command_topic,
                qos=0
            )

            logger.info(
                "MQTT command subscription active: %s",
                command_topic
            )

        except Exception:
            logger.exception(
                "MQTT command subscription failed"
            )

        logger.info(
            "MQTT connected to %s:%s",
            MQTT_BROKER,
            MQTT_PORT
        )


def mqtt_on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
    global mqtt_connected

    mqtt_connected = False

    logger.warning(
        "MQTT disconnected: %s",
        reason_code
    )

    log_mqtt_connection_state(
        False,
        f"MQTT connection lost: {reason_code}"
    )


def mqtt_on_message(client, userdata, message):

    global burner

    topic = message.topic
    prefix = f"{MQTT_TOPIC}/command/"

    if not topic.startswith(prefix):
        return

    parameter = topic[len(prefix):].strip()

    if not parameter:
        logger.warning(
            "MQTT command ignored: empty parameter"
        )
        return

    try:
        value = message.payload.decode("utf-8").strip()
    except Exception:
        logger.warning(
            "MQTT command ignored: invalid UTF-8 payload"
        )
        return

    logger.info(
        "MQTT command received: %s = %s",
        parameter,
        value
    )

    # --------------------------------------------------------
    # Controller must be connected
    # --------------------------------------------------------

    if burner is None:

        db.add_activity(
            "MQTT",
            parameter,
            f"Command rejected: controller not connected",
            payload=value,
            response="Controller not connected"
        )

        return

    # --------------------------------------------------------
    # Only settings explicitly allowed by Woody Monitor
    # --------------------------------------------------------

    allowed = {
        item
        for names in CONTROLLER_SETTING_GROUPS.values()
        for item in names
    }

    if parameter not in allowed:

        db.add_activity(
            "MQTT",
            parameter,
            "Command rejected: unknown or read-only parameter",
            payload=value,
            response="Rejected"
        )

        logger.warning(
            "MQTT command rejected: %s",
            parameter
        )

        return

    controller_database = burner.getDataBase()
    dataparam = controller_database.get(parameter)

    if (
        dataparam is None
        or not hasattr(dataparam, "address")
        or not hasattr(dataparam, "frame")
    ):

        db.add_activity(
            "MQTT",
            parameter,
            "Command rejected: parameter is not writable",
            payload=value,
            response="Rejected"
        )

        return

    # --------------------------------------------------------
    # Read old value
    # --------------------------------------------------------

    old_value = None

    try:
        old_value = burner.getItem(parameter)
    except Exception as exc:
        logger.warning(
            "Could not read old value for MQTT command %s: %s",
            parameter,
            exc
        )

    # --------------------------------------------------------
    # Send through the same PellMon setItem() path
    # --------------------------------------------------------

    try:

        response = send_controller_write(
            parameter,
            value
        )

    except Exception as exc:

        logger.exception(
            "MQTT controller write failed: %s",
            parameter
        )

        db.add_activity(
            "MQTT",
            parameter,
            f"Old: {old_value} -> New: {value}",
            payload=value,
            response=str(exc)
        )

        return

    if str(response) != "OK":

        db.add_activity(
            "MQTT",
            parameter,
            f"Old: {old_value} -> New: {value}",
            payload=value,
            response=str(response)
        )

        logger.warning(
            "MQTT controller write rejected: %s = %s -> %s",
            parameter,
            value,
            response
        )

        return

    # --------------------------------------------------------
    # Force controller read-back
    # --------------------------------------------------------

    readback = None

    try:
        readback = burner.getItem(parameter)
    except Exception as exc:
        logger.warning(
            "MQTT write succeeded but read-back failed: %s: %s",
            parameter,
            exc
        )

    # --------------------------------------------------------
    # Technical serial frame
    # --------------------------------------------------------

    serial_payload = getattr(
        burner,
        "last_write_payload",
        None
    )

    # --------------------------------------------------------
    # Activity log
    #
    # payload = EXACT VALUE SENT FROM HOME ASSISTANT
    # serial frame is kept in details for diagnostics.
    # --------------------------------------------------------

    details = (
        f"Old: {old_value} -> New: {value} | "
        f"Read-back: {readback}"
    )

    if serial_payload:
        details += (
            f" | Serial payload: {serial_payload}"
        )

    db.add_activity(
        "MQTT",
        parameter,
        details,
        payload=value,
        response="OK"
    )

    logger.info(
        "MQTT command completed: %s = %s "
        "(readback=%s, serial=%s)",
        parameter,
        value,
        readback,
        serial_payload
    )



def mqtt_stop():

    global mqtt_client
    global mqtt_connected

    client = mqtt_client

    mqtt_client = None
    mqtt_connected = False

    if client is None:
        return

    try:
        client.disconnect()
    except Exception:
        pass

    try:
        client.loop_stop()
    except Exception:
        pass


def mqtt_apply_settings(
    enabled,
    broker,
    port,
    username,
    password,
    topic
):

    global MQTT_ENABLED
    global MQTT_BROKER
    global MQTT_PORT
    global MQTT_USERNAME
    global MQTT_PASSWORD
    global MQTT_TOPIC
    global mqtt_log_state

    clean_broker = str(
        broker
    ).strip()

    clean_username = str(
        username
    )

    clean_password = str(
        password
    )

    clean_topic = (
        str(topic)
        .strip()
        .strip("/")
    )

    try:
        clean_port = int(port)
    except Exception:
        raise ValueError(
            "MQTT port must be a number"
        )

    if not 1 <= clean_port <= 65535:
        raise ValueError(
            "MQTT port must be between 1 and 65535"
        )

    if enabled and not clean_broker:
        raise ValueError(
            "MQTT broker is required"
        )

    if not clean_topic:
        raise ValueError(
            "MQTT base topic is required"
        )

    mqtt_stop()

    with mqtt_settings_lock:

        MQTT_ENABLED = bool(enabled)
        MQTT_BROKER = clean_broker
        MQTT_PORT = clean_port
        MQTT_USERNAME = clean_username
        MQTT_PASSWORD = clean_password
        MQTT_TOPIC = clean_topic

        save_mqtt_settings()

    mqtt_log_state = {
        "initialized": False,
        "connected": False
    }

    if MQTT_ENABLED:
        mqtt_setup()


def mqtt_setup():

    global mqtt_client
    global mqtt_connected

    if not MQTT_ENABLED:
        mqtt_client = None
        mqtt_connected = False
        logger.info(
            "MQTT disabled"
        )
        return

    try:

        mqtt_client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            protocol=mqtt.MQTTv5
        )

        mqtt_client.username_pw_set(
            MQTT_USERNAME,
            MQTT_PASSWORD
        )

        mqtt_client.on_connect = mqtt_on_connect
        mqtt_client.on_disconnect = mqtt_on_disconnect
        mqtt_client.on_message = mqtt_on_message

        mqtt_client.reconnect_delay_set(
            min_delay=MQTT_RECONNECT_MIN_DELAY,
            max_delay=MQTT_RECONNECT_MAX_DELAY
        )

        mqtt_client.connect(
            MQTT_BROKER,
            MQTT_PORT,
            60
        )

        mqtt_client.loop_start()

        # Give the normal asynchronous MQTT connection callback
        # time to complete before active recovery is allowed.
        global mqtt_last_reconnect_attempt

        with mqtt_recovery_lock:
            mqtt_last_reconnect_attempt = time.monotonic()

        logger.info(
            "MQTT client started"
        )

    except Exception:

        mqtt_client = None

        logger.exception(
            "MQTT setup failed"
        )


def mqtt_try_reconnect():

    global mqtt_client
    global mqtt_last_reconnect_attempt

    if mqtt_client is None:
        return False

    if mqtt_connected:
        return True

    now = time.monotonic()

    with mqtt_recovery_lock:

        if (
            now - mqtt_last_reconnect_attempt
            < MQTT_RECOVERY_INTERVAL
        ):
            return False

        mqtt_last_reconnect_attempt = now

    try:

        logger.warning(
            "MQTT connection unavailable - attempting reconnect"
        )

        result = mqtt_client.reconnect()

        if result != mqtt.MQTT_ERR_SUCCESS:

            logger.warning(
                "MQTT reconnect returned status %s",
                result
            )

            return False

        return True

    except Exception as error:

        logger.warning(
            "MQTT reconnect attempt failed: %s",
            error
        )

        return False


def mqtt_publish_checked(
    topic,
    payload,
    *,
    retain=True
):

    global mqtt_connected
    global mqtt_last_publish_success

    if mqtt_client is None:
        return False

    try:

        info = mqtt_client.publish(
            topic,
            payload,
            qos=0,
            retain=retain
        )

        if info.rc != mqtt.MQTT_ERR_SUCCESS:

            logger.warning(
                "MQTT publish rejected for %s: rc=%s",
                topic,
                info.rc
            )

            mqtt_connected = False

            log_mqtt_connection_state(
                False,
                f"MQTT publish failed with status {info.rc}"
            )

            return False

        with mqtt_recovery_lock:
            mqtt_last_publish_success = time.monotonic()

        return True

    except Exception as error:

        mqtt_connected = False

        logger.warning(
            "MQTT publish failed for %s: %s",
            topic,
            error
        )

        log_mqtt_connection_state(
            False,
            f"MQTT publish error: {error}"
        )

        return False


def mqtt_heartbeat():

    global mqtt_connected
    global mqtt_last_publish_success

    if mqtt_client is None or not mqtt_connected:
        return False

    try:

        info = mqtt_client.publish(
            f"{MQTT_TOPIC}/status/heartbeat",
            str(int(time.time())),
            qos=1,
            retain=False
        )

        if info.rc != mqtt.MQTT_ERR_SUCCESS:

            raise RuntimeError(
                f"publish returned status {info.rc}"
            )

        # QoS 1 requires PUBACK from the broker.
        info.wait_for_publish(
            timeout=MQTT_HEARTBEAT_TIMEOUT
        )

        if not info.is_published():

            raise TimeoutError(
                "broker acknowledgement timeout"
            )

        with mqtt_recovery_lock:
            mqtt_last_publish_success = time.monotonic()

        return True

    except Exception as error:

        mqtt_connected = False

        logger.warning(
            "MQTT heartbeat failed: %s",
            error
        )

        log_mqtt_connection_state(
            False,
            f"MQTT heartbeat failed: {error}"
        )

        # Force the current Paho connection down so that
        # reconnect starts from a clean socket.
        try:
            mqtt_client.disconnect()
        except Exception:
            pass

        return False


def mqtt_publish_loop():

    global mqtt_client

    last_heartbeat = 0.0

    while True:

        try:

            if mqtt_client is None:

                time.sleep(MQTT_INTERVAL)
                continue


            # If Paho has not restored the connection itself,
            # make a rate-limited active reconnect attempt.
            if not mqtt_connected:

                mqtt_try_reconnect()

                time.sleep(MQTT_INTERVAL)
                continue


            now = time.monotonic()

            if (
                now - last_heartbeat
                >= MQTT_HEARTBEAT_INTERVAL
            ):

                last_heartbeat = now

                if not mqtt_heartbeat():

                    mqtt_try_reconnect()

                    time.sleep(MQTT_INTERVAL)
                    continue


            with state_lock:

                connected = live_data["connected"]
                timestamp = live_data["timestamp"]
                values = dict(
                    live_data["values"]
                )


            if connected and values:

                payload = {
                    "connected": connected,
                    "timestamp": timestamp,
                    "values": values
                }


                # Publish the complete dataset first.
                # If this fails, do not queue another 81
                # messages against a dead connection.
                if not mqtt_publish_checked(
                    f"{MQTT_TOPIC}/live",
                    json.dumps(payload),
                    retain=True
                ):

                    mqtt_try_reconnect()

                    time.sleep(MQTT_INTERVAL)
                    continue


                successful_values = 0

                for name, value in values.items():

                    if mqtt_publish_checked(
                        f"{MQTT_TOPIC}/{name}",
                        str(value),
                        retain=True
                    ):

                        successful_values += 1

                    else:

                        # Connection has failed while publishing.
                        # Stop this batch and let recovery handle it.
                        break


                if successful_values == len(values):

                    logger.debug(
                        "MQTT live data published: %d values",
                        len(values)
                    )

                elif not mqtt_connected:

                    mqtt_try_reconnect()


        except Exception:

            logger.exception(
                "MQTT publish loop error"
            )


        time.sleep(MQTT_INTERVAL)


# ============================================================
# DAILY STATISTICS
# ============================================================

_daily_outdoor_temperature_table_ready = False


def ensure_daily_outdoor_temperature_table():

    global _daily_outdoor_temperature_table_ready

    if _daily_outdoor_temperature_table_ready:
        return

    with db.lock:

        conn = db._connect()

        try:

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS
                daily_outdoor_temperature (
                    local_date TEXT PRIMARY KEY,
                    outside_temp_avg REAL,
                    sample_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )

            conn.commit()

        finally:

            conn.close()

    _daily_outdoor_temperature_table_ready = True


def calculate_daily_stats(local_date):

    ensure_daily_outdoor_temperature_table()

    zone = get_timezone()
    timezone_name = get_timezone_name()

    if isinstance(local_date, str):
        local_date = datetime.strptime(
            local_date,
            "%Y-%m-%d"
        ).date()

    # Local midnight -> next local midnight.
    # Converting both boundaries separately to UTC also
    # handles 23/25 hour days around daylight saving time.
    start_local = datetime(
        local_date.year,
        local_date.month,
        local_date.day,
        tzinfo=zone
    )

    next_date = (
        local_date +
        timedelta(days=1)
    )

    end_local = datetime(
        next_date.year,
        next_date.month,
        next_date.day,
        tzinfo=zone
    )

    start_utc = (
        start_local
        .astimezone(timezone.utc)
        .isoformat()
    )

    end_utc = (
        end_local
        .astimezone(timezone.utc)
        .isoformat()
    )

    with db.lock:

        conn = db._connect()

        try:

            pellet_row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(kg), 0) AS pellet_kg
                FROM pellet_consumption_hourly
                WHERE hour_start >= ?
                  AND hour_start < ?
                """,
                (
                    start_utc,
                    end_utc
                )
            ).fetchone()

            # Complete-day outdoor temperature.
            #
            # This is intentionally independent of pellet consumption
            # and is stored separately from outside_temp_avg below,
            # which represents temperature only while pellets are fed.
            all_temperature_row = conn.execute(
                """
                SELECT
                    AVG(value) AS outside_temp_all_avg,
                    COUNT(*) AS sample_count
                FROM measurements
                WHERE timestamp >= ?
                  AND timestamp < ?
                  AND parameter = 'outside_temp'
                """,
                (
                    start_utc,
                    end_utc
                )
            ).fetchone()

            # Temperature and burner output are meaningful for
            # pellet-consumption comparisons only while pellets are
            # actually being fed.
            #
            # feeder_time is a cumulative counter. A positive change
            # therefore marks a real feeder-active measurement interval.
            # The sample immediately before the requested period is
            # included only to calculate the first delta correctly.
            measurement_row = conn.execute(
                """
                SELECT

                    CASE
                        WHEN SUM(outside_temp_samples) > 0
                        THEN
                            SUM(
                                outside_temp_avg *
                                outside_temp_samples
                            ) /
                            SUM(outside_temp_samples)
                    END AS outside_temp_avg,

                    CASE
                        WHEN SUM(power_samples) > 0
                        THEN
                            SUM(
                                power_avg *
                                power_samples
                            ) /
                            SUM(power_samples)
                    END AS power_avg,

                    MAX(power_max)
                        AS power_max,

                    CASE
                        WHEN SUM(power_kw_samples) > 0
                        THEN
                            SUM(
                                power_kw_avg *
                                power_kw_samples
                            ) /
                            SUM(power_kw_samples)
                    END AS power_kw_avg,

                    MAX(power_kw_max)
                        AS power_kw_max

                FROM pellet_consumption_hourly

                WHERE hour_start >= ?
                  AND hour_start < ?
                  AND kg > 0
                """,
                (
                    start_utc,
                    end_utc
                )
            ).fetchone()

        finally:
            conn.close()

    pellet_kg = float(
        pellet_row["pellet_kg"] or 0
    )

    db.upsert_daily_stats(
        local_date=local_date.isoformat(),
        timezone_name=timezone_name,
        pellet_kg=pellet_kg,
        outside_temp_avg=measurement_row["outside_temp_avg"],
        power_avg=measurement_row["power_avg"],
        power_max=measurement_row["power_max"],
        power_kw_avg=measurement_row["power_kw_avg"],
        power_kw_max=measurement_row["power_kw_max"]
    )

    all_temperature_avg = (
        float(
            all_temperature_row[
                "outside_temp_all_avg"
            ]
        )
        if (
            all_temperature_row is not None
            and all_temperature_row[
                "outside_temp_all_avg"
            ] is not None
        )
        else None
    )

    all_temperature_samples = (
        int(
            all_temperature_row[
                "sample_count"
            ] or 0
        )
        if all_temperature_row is not None
        else 0
    )

    with db.lock:

        conn = db._connect()

        try:

            conn.execute(
                """
                INSERT INTO daily_outdoor_temperature (
                    local_date,
                    outside_temp_avg,
                    sample_count,
                    updated_at
                )
                VALUES (?, ?, ?, ?)

                ON CONFLICT(local_date)
                DO UPDATE SET
                    outside_temp_avg =
                        excluded.outside_temp_avg,
                    sample_count =
                        excluded.sample_count,
                    updated_at =
                        excluded.updated_at
                """,
                (
                    local_date.isoformat(),
                    all_temperature_avg,
                    all_temperature_samples,
                    datetime.now(
                        timezone.utc
                    ).isoformat()
                )
            )

            conn.commit()

        finally:

            conn.close()

    logger.info(
        "Daily stats stored: %s -> "
        "%.3f kg, outside avg=%s, "
        "power avg=%s, power_kW avg=%s",
        local_date.isoformat(),
        pellet_kg,
        measurement_row["outside_temp_avg"],
        measurement_row["power_avg"],
        measurement_row["power_kw_avg"]
    )


def backfill_daily_stats():

    zone = get_timezone()
    today_local = datetime.now(zone).date()

    with db.lock:

        conn = db._connect()

        try:

            pellet_rows = conn.execute(
                """
                SELECT hour_start
                FROM pellet_consumption_hourly
                ORDER BY hour_start ASC
                """
            ).fetchall()

            existing_rows = conn.execute(
                """
                SELECT local_date
                FROM daily_stats
                """
            ).fetchall()

        finally:
            conn.close()

    if not pellet_rows:
        logger.info(
            "Daily stats backfill: no pellet history yet"
        )
        return

    existing_dates = {
        row["local_date"]
        for row in existing_rows
    }

    local_dates = sorted({
        datetime.fromisoformat(
            row["hour_start"].replace(
                "Z",
                "+00:00"
            )
        )
        .astimezone(zone)
        .date()
        for row in pellet_rows
    })

    calculated = 0
    skipped = 0

    for local_date in local_dates:

        date_key = local_date.isoformat()

        # Completed historical days are permanent once stored.
        # This prevents old temperature/output statistics from
        # being overwritten after raw measurement retention expires.
        if (
            local_date < today_local
            and date_key in existing_dates
        ):
            skipped += 1
            continue

        try:

            calculate_daily_stats(
                local_date
            )

            calculated += 1

        except Exception:

            logger.exception(
                "Daily stats backfill error for %s",
                local_date
            )

    logger.info(
        "Daily stats backfill completed: "
        "%d calculated, %d existing days preserved",
        calculated,
        skipped
    )


# ============================================================
# HOURLY PELLET CONSUMPTION
# ============================================================

def calculate_pellet_hour(
    hour_start,
    hour_end
):

    calibration = get_feeder_calibration()

    grams = float(calibration["grams"])
    seconds = float(calibration["seconds"])

    if grams <= 0 or seconds <= 0:
        raise ValueError(
            "Invalid feeder calibration"
        )

    kg_per_second = (
        grams /
        seconds /
        1000.0
    )

    start_iso = hour_start.isoformat()
    end_iso = hour_end.isoformat()

    # feeder_time is cumulative. A positive difference between
    # consecutive feeder_time samples identifies a real interval
    # where pellets were fed.
    #
    # Temperature and burner output are stored only for those
    # feeder-active timestamps. Idle/standby periods therefore
    # cannot reduce the averages shown in pellet-consumption charts.

    with db.lock:

        conn = db._connect()

        try:

            previous = conn.execute(
                """
                SELECT timestamp, value
                FROM measurements
                WHERE parameter = 'feeder_time'
                  AND timestamp <= ?
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (start_iso,)
            ).fetchone()

            rows = conn.execute(
                """
                SELECT
                    timestamp,
                    parameter,
                    value
                FROM measurements
                WHERE timestamp > ?
                  AND timestamp <= ?
                  AND parameter IN (
                      'feeder_time',
                      'outside_temp',
                      'power',
                      'power_kW'
                  )
                ORDER BY timestamp ASC
                """,
                (
                    start_iso,
                    end_iso
                )
            ).fetchall()

        finally:

            conn.close()

    if previous is None or not rows:
        return False

    previous_value = float(
        previous["value"]
    )

    feeder_seconds = 0.0
    active_timestamps = set()
    metrics_by_timestamp = {}

    for row in rows:

        timestamp = row["timestamp"]
        parameter = row["parameter"]
        value = float(row["value"])

        if parameter == "feeder_time":

            delta = (
                value -
                previous_value
            )

            if delta > 0:

                feeder_seconds += delta
                active_timestamps.add(
                    timestamp
                )

            previous_value = value

        else:

            metrics_by_timestamp.setdefault(
                timestamp,
                {}
            )[parameter] = value

    outside_values = []
    power_values = []
    power_kw_values = []

    for timestamp in active_timestamps:

        values = metrics_by_timestamp.get(
            timestamp,
            {}
        )

        if "outside_temp" in values:
            outside_values.append(
                values["outside_temp"]
            )

        if "power" in values:
            power_values.append(
                values["power"]
            )

        if "power_kW" in values:
            power_kw_values.append(
                values["power_kW"]
            )

    def avg(values):

        if not values:
            return None

        return (
            sum(values) /
            len(values)
        )

    outside_temp_avg = avg(
        outside_values
    )

    power_avg = avg(
        power_values
    )

    power_max = (
        max(power_values)
        if power_values
        else None
    )

    power_kw_avg = avg(
        power_kw_values
    )

    power_kw_max = (
        max(power_kw_values)
        if power_kw_values
        else None
    )

    kg = (
        feeder_seconds *
        kg_per_second
    )

    db.upsert_pellet_hour(
        hour_start=start_iso,
        feeder_seconds=feeder_seconds,
        kg=kg,
        outside_temp_avg=outside_temp_avg,
        outside_temp_samples=len(
            outside_values
        ),
        power_avg=power_avg,
        power_samples=len(
            power_values
        ),
        power_max=power_max,
        power_kw_avg=power_kw_avg,
        power_kw_samples=len(
            power_kw_values
        ),
        power_kw_max=power_kw_max
    )

    try:

        local_date = (
            hour_start
            .astimezone(get_timezone())
            .date()
        )

        calculate_daily_stats(
            local_date
        )

    except Exception:

        logger.exception(
            "Daily stats update error for pellet hour %s",
            start_iso
        )

    logger.info(
        "Pellet hour stored: %s -> %.3f kg "
        "(%.0f feeder sec, %d active samples)",
        start_iso,
        kg,
        feeder_seconds,
        len(active_timestamps)
    )

    return True

def pellet_hourly_loop():

    last_completed_hour = None

    while True:

        try:

            # Store only completed real elapsed hours.
            # UTC avoids DST ambiguity. The frontend can
            # convert timestamps to the configured local zone.

            hour_end = datetime.now(
                timezone.utc
            ).replace(
                minute=0,
                second=0,
                microsecond=0
            )

            hour_start = (
                hour_end -
                timedelta(hours=1)
            )

            hour_key = (
                hour_start.isoformat()
            )

            if hour_key != last_completed_hour:

                if calculate_pellet_hour(
                    hour_start,
                    hour_end
                ):
                    last_completed_hour = (
                        hour_key
                    )

        except Exception:

            logger.exception(
                "Pellet hourly writer error"
            )

        time.sleep(60)


# ============================================================
# HOURLY HISTORY CACHE
# ============================================================

def history_hourly_loop():

    last_completed_hour = None

    while True:

        try:
            hour_end = datetime.now(
                timezone.utc
            ).replace(
                minute=0,
                second=0,
                microsecond=0
            )

            hour_start = (
                hour_end -
                timedelta(hours=1)
            )

            hour_key = hour_start.isoformat()

            if hour_key != last_completed_hour:

                stored = db.rebuild_history_hour(
                    hour_start,
                    hour_end
                )

                if stored:
                    last_completed_hour = hour_key

                    logger.info(
                        "Hourly history stored: %s (%d parameters)",
                        hour_key,
                        stored
                    )

        except Exception:
            logger.exception(
                "Hourly history writer error"
            )

        time.sleep(60)


# ============================================================
# FEEDER HISTORY RETENTION
# ============================================================

def feeder_retention_loop():

    while True:

        try:

            now = datetime.now(timezone.utc)

            feeder_cutoff = (
                now - timedelta(hours=48)
            ).isoformat()

            feeder_deleted = db.cleanup_feeder_history(
                feeder_cutoff
            )

            logger.info(
                "Feeder history cleanup: %d rows deleted",
                feeder_deleted
            )

            history_cutoff = (
                now - timedelta(days=90)
            ).isoformat()

            history_deleted = db.cleanup_measurement_history(
                history_cutoff
            )

            logger.info(
                "90-day raw history cleanup: %d rows deleted",
                history_deleted
            )

        except Exception:

            logger.exception(
                "Feeder history cleanup error"
            )

        time.sleep(86400)


# ============================================================
# HISTORY WRITER
# ============================================================

def history_loop():

    while True:

        try:

            with state_lock:

                connected = live_data["connected"]
                values = dict(
                    live_data["values"]
                )

            if values or not connected:

                history_values = ({
                    parameter: value
                    for parameter, value in values.items()
                    if parameter in HISTORY_PARAMETERS
                } if connected else {})

                # Indoor temperature is supplied by the optional
                # Home Assistant integration rather than the burner.
                try:
                    ha_status = get_home_assistant_temperature()

                    if (
                        ha_status.get("connected")
                        and ha_status.get("temperature") is not None
                    ):
                        history_values["indoor_temp"] = float(
                            ha_status["temperature"]
                        )

                except Exception:
                    logger.exception(
                        "Home Assistant indoor temperature history error"
                    )

                # Home Assistant heating demand.
                #
                # call_for_heat is stored as 0/1. Therefore the
                # hourly average directly represents the fraction
                # of the hour where the house requested heat.
                #
                # Example:
                #     0.75 = heat demand during 75 % of the hour.
                try:

                    heat_status = (
                        get_home_assistant_heat_demand()
                    )

                    heat_active = (
                        heat_status.get("active")
                    )

                    heat_temperature = (
                        heat_status.get(
                            "temperature"
                        )
                    )

                    calling_count = (
                        heat_status.get(
                            "calling_count"
                        )
                    )

                    if (
                        heat_status.get("connected")
                        and heat_active is not None
                    ):

                        history_values[
                            "call_for_heat"
                        ] = (
                            1.0
                            if heat_active
                            else 0.0
                        )

                        if (
                            heat_temperature
                            is not None
                        ):
                            history_values[
                                "heat_demand_temp"
                            ] = float(
                                heat_temperature
                            )

                        if (
                            calling_count
                            is not None
                        ):
                            history_values[
                                "heat_call_count"
                            ] = float(
                                calling_count
                            )

                        log_home_assistant_heat_demand(
                            heat_active,
                            heat_temperature,
                            calling_count
                        )

                except Exception:

                    logger.exception(
                        "Home Assistant heat demand history error"
                    )

                if history_values:
                    db.insert_measurements(
                        history_values
                    )

                    logger.debug(
                        "History sample stored: %d parameters",
                        len(history_values)
                    )

        except Exception:

            logger.exception(
                "History writer error"
            )

        time.sleep(HISTORY_INTERVAL)


# ============================================================
# API: ROOT
# ============================================================


# ============================================================
# WOODY AI / GEMINI
# ============================================================
# WOODY_AI_ROUTER_V1
from woody_ai import router as woody_ai_router
app.include_router(woody_ai_router)


from frontend_cache import install_frontend
frontend = install_frontend(app, BASE_DIR / "web")


@app.get("/")
def root(request: Request):
    return frontend.page(request)


@app.get("/pellet-system.png")
def pellet_system_image():
    return FileResponse(
        str(BASE_DIR / "web" / "pellet-system.png"),
        media_type="image/png"
    )


@app.get("/burner-card-image.png")
def burner_card_image():
    return FileResponse(
        str(BASE_DIR / "web" / "burner-card-image.png"),
        media_type="image/png"
    )


@app.get("/burner-visual.png")
def burner_visual_image():
    return FileResponse(
        str(BASE_DIR / "web" / "burner-visual.png"),
        media_type="image/png"
    )


@app.get("/woody-icon.svg")
def woody_icon():
    return FileResponse(
        str(BASE_DIR / "web" / "woody-icon.svg"),
        media_type="image/svg+xml"
    )


@app.get("/manifest.webmanifest")
def woody_manifest():
    return FileResponse(
        str(BASE_DIR / "web" / "manifest.webmanifest"),
        media_type="application/manifest+json"
    )


# ============================================================
# API: WOODY MONITOR BACKUP
# ============================================================

BACKUP_CONFIG_FILES = (
    "advanced_timer.json",
    "cleaning_settings.json",
    "feeder_settings.json",
    "silo_settings.json",
    "timezone_settings.json",
    "weather_compensation.json",
)



# ============================================================
# API: WOODY MONITOR RESTORE VALIDATION
# ============================================================

RESTORE_REQUIRED_TABLES = {
    "measurements",
    "history_hourly",
    "pellet_consumption_hourly",
    "pellet_prices",
    "daily_stats",
    "activity_log",
}

RESTORE_MAX_UPLOAD_BYTES = 250 * 1024 * 1024
RESTORE_MAX_DATABASE_BYTES = 1024 * 1024 * 1024


def _backup_member_stage_path(staging_dir, name):
    if name == "woody.db":
        return staging_dir / "woody.db"
    if name == ".env":
        return staging_dir / ".env"
    if name.startswith("data/"):
        return staging_dir / "data" / name[5:]
    return staging_dir / "data" / name


@app.post("/api/v1/system/restore/validate")
async def validate_woody_monitor_restore(
    backup: UploadFile = File(...)
):
    """
    Validate a Woody Monitor backup without changing any
    existing database or configuration files.
    """

    filename = backup.filename or ""

    if not filename.lower().endswith(".zip"):
        raise HTTPException(
            status_code=400,
            detail="Backup file must be a ZIP file"
        )

    restore_dir = create_backup_workspace(BASE_DIR, ".restore-validation-")

    archive_path = restore_dir / "backup.zip"
    extracted_db = restore_dir / "woody.db"

    try:

        # ----------------------------------------------------
        # Store uploaded ZIP with a strict size limit
        # ----------------------------------------------------

        total_size = 0

        with archive_path.open("wb") as output:

            while True:

                chunk = await backup.read(1024 * 1024)

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > RESTORE_MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Backup file is too large"
                    )

                output.write(chunk)

        if total_size == 0:
            raise HTTPException(
                status_code=400,
                detail="Backup file is empty"
            )
        os.chmod(archive_path, 0o600)
        try:
            manifest, validated_names, validated_db_info = validate_backup_archive(
                archive_path, RESTORE_MAX_DATABASE_BYTES
            )
        except (ValueError, OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Backup validation failed: {exc}")

        # ----------------------------------------------------
        # Open ZIP and validate structure
        # ----------------------------------------------------

        try:
            archive = zipfile.ZipFile(
                archive_path,
                "r"
            )
        except zipfile.BadZipFile:
            raise HTTPException(
                status_code=400,
                detail="Invalid or damaged ZIP file"
            )

        with archive:

            names = archive.namelist()

            if len(names) != len(set(names)):
                raise HTTPException(
                    status_code=400,
                    detail="Backup contains duplicate file names"
                )

            allowed_files = {
                "woody.db", "backup_manifest.json", ".env", *BACKUP_CONFIG_FILES,
            }
            unexpected = sorted(
                name for name in names
                if name not in allowed_files
                and not (name.startswith("data/") and "/" not in name[5:]
                         and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", name[5:]))
            )

            if unexpected:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Backup contains unexpected files: " +
                        ", ".join(unexpected)
                    )
                )

            required_files = {
                "woody.db",
                "backup_manifest.json",
            }

            missing_files = sorted(
                required_files - set(names)
            )

            if missing_files:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Backup is missing required files: " +
                        ", ".join(missing_files)
                    )
                )

            # Reject suspicious paths even if future backup
            # formats allow more files.
            for info in archive.infolist():

                name_path = Path(info.filename)

                if (
                    name_path.is_absolute()
                    or ".." in name_path.parts
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="Backup contains an unsafe file path"
                    )

            # ------------------------------------------------
            # Validate manifest
            # ------------------------------------------------

            try:
                manifest = json.loads(
                    archive.read(
                        "backup_manifest.json"
                    ).decode("utf-8")
                )
            except Exception:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid backup manifest"
                )

            if manifest.get("format") != "woody-monitor-backup":
                raise HTTPException(
                    status_code=400,
                    detail="Not a Woody Monitor backup"
                )

            if manifest.get("format_version") not in {1, 2}:
                raise HTTPException(
                    status_code=400,
                    detail="Unsupported backup format version"
                )

            if manifest.get("database") != "woody.db":
                raise HTTPException(
                    status_code=400,
                    detail="Invalid database entry in backup manifest"
                )

            # ------------------------------------------------
            # Validate database size before extracting
            # ------------------------------------------------

            db_info = archive.getinfo("woody.db")

            if db_info.file_size <= 0:
                raise HTTPException(
                    status_code=400,
                    detail="Backup database is empty"
                )

            if db_info.file_size > RESTORE_MAX_DATABASE_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Backup database is too large"
                )
            required_bytes = total_size + db_info.file_size + 64 * 1024 * 1024
            if shutil.disk_usage(restore_dir).free < required_bytes:
                raise HTTPException(
                    status_code=507,
                    detail="Not enough free space to validate this backup. No active files were changed."
                )

            # ------------------------------------------------
            # Extract database only
            # ------------------------------------------------

            with archive.open("woody.db") as source:
                with extracted_db.open("wb") as destination:

                    copied = 0

                    while True:

                        chunk = source.read(1024 * 1024)

                        if not chunk:
                            break

                        copied += len(chunk)

                        if copied > RESTORE_MAX_DATABASE_BYTES:
                            raise HTTPException(
                                status_code=413,
                                detail="Backup database is too large"
                            )

                        destination.write(chunk)

            # ------------------------------------------------
            # Validate SQLite database
            # ------------------------------------------------

            try:

                connection = sqlite3.connect(
                    str(extracted_db)
                )

                try:

                    integrity = connection.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()

                    if (
                        not integrity
                        or integrity[0] != "ok"
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail="Backup database integrity check failed"
                        )

                    tables = {
                        row[0]
                        for row in connection.execute(
                            """
                            SELECT name
                            FROM sqlite_master
                            WHERE type='table'
                            """
                        )
                    }

                finally:
                    connection.close()

            except HTTPException:
                raise

            except sqlite3.DatabaseError:
                raise HTTPException(
                    status_code=400,
                    detail="Backup does not contain a valid SQLite database"
                )

            missing_tables = sorted(
                RESTORE_REQUIRED_TABLES - tables
            )

            if missing_tables:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Backup database is missing required tables: " +
                        ", ".join(missing_tables)
                    )
                )

            # ------------------------------------------------
            # Validate JSON configuration files
            # ------------------------------------------------

            config_files = []
            for config_name in sorted(names):
                if not (config_name.endswith(".json") and config_name != "manifest.json" and (config_name.startswith("data/") or config_name == "browser_settings.json")):
                    continue
                try:
                    json.loads(archive.read(config_name).decode("utf-8"))
                except Exception:
                    raise HTTPException(status_code=400, detail="Invalid JSON configuration file: " + config_name)
                config_files.append(config_name)

        return {
            "valid": True,
            "filename": filename,
            "upload_size_bytes": total_size,
            "database_size_bytes": db_info.file_size,
            "application_version": manifest.get(
                "application_version"
            ),
            "created": manifest.get("created"),
            "config_files": config_files,
            "credentials_included": bool(manifest.get("credentials_included", False)),
            "browser_settings_included": "browser_settings.json" in names,
            "message": (
                "Backup is valid. No files have been restored."
            )
        }

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "Could not validate Woody Monitor backup"
        )

        raise HTTPException(
            status_code=500,
            detail=f"Could not validate backup: {exc}"
        )

    finally:

        try:
            await backup.close()
        except Exception:
            pass

        # Validation must leave no uploaded backup behind.
        shutil.rmtree(
            restore_dir,
            ignore_errors=True
        )



def cleanup_woody_backup_directory(path):
    """
    Remove temporary backup files after FileResponse has
    completed sending the archive.
    """
    try:
        shutil.rmtree(
            str(path),
            ignore_errors=True
        )
    except Exception:
        logger.exception(
            "Could not remove temporary backup directory"
        )


def _backup_failure(exc):
    if isinstance(exc, BackupBusyError):
        return HTTPException(
            status_code=409,
            detail="Another backup is already running. No files were changed; try again shortly."
        )
    if isinstance(exc, BackupSpaceError):
        required = (exc.required_bytes + 1024 * 1024 - 1) // (1024 * 1024)
        available = exc.available_bytes // (1024 * 1024)
        return HTTPException(
            status_code=507,
            detail=(f"Manual backup needs about {required} MiB free in local backup storage; "
                    f"{available} MiB is available. Existing backups and the database were left unchanged.")
        )
    if isinstance(exc, sqlite3.Error):
        code = getattr(exc, "sqlite_errorcode", None)
        if code is not None and code & 0xFF == sqlite3.SQLITE_FULL:
            return HTTPException(
                status_code=507,
                detail="SQLite ran out of space in local backup storage. The database and existing backups were left unchanged."
            )
        return HTTPException(
            status_code=500,
            detail="SQLite could not create a consistent snapshot. Existing data was left unchanged."
        )
    if isinstance(exc, PermissionError):
        return HTTPException(
            status_code=500,
            detail="The local backup area is not writable by Woody Monitor."
        )
    return HTTPException(
        status_code=500,
        detail="Could not create a valid backup. Temporary files were removed and existing backups were left unchanged."
    )


def _create_manual_backup_response(browser_settings=None):
    workspace = None
    response_created = False
    try:
        record_manual_backup_started(BASE_DIR)
        result = create_manual_backup(BASE_DIR, APP_VERSION, browser_settings)
        workspace = result.workspace
        record_manual_backup_finished(BASE_DIR, size_bytes=result.archive_bytes)
        logger.info(
            "Manual backup validated: bytes=%s database_bytes=%s credentials_included=%s",
            result.archive_bytes, result.database_bytes, result.credentials_included
        )
        response = FileResponse(
            str(result.archive),
            media_type="application/zip",
            filename=result.archive.name,
            background=BackgroundTask(cleanup_backup_workspace, result.workspace)
        )
        response_created = True
        return response
    except Exception as exc:
        try:
            record_manual_backup_finished(BASE_DIR, error=exc)
        except Exception:
            logger.exception("Could not record manual backup failure status")
        logger.exception("Could not create Woody Monitor backup")
        raise _backup_failure(exc)
    finally:
        if workspace is not None and not response_created:
            cleanup_backup_workspace(workspace)


@app.get("/api/v1/system/backup")
def download_woody_monitor_backup_legacy():
    """Compatibility endpoint; use the browser form for a display-settings snapshot."""
    return _create_manual_backup_response()


@app.post("/api/v1/system/backup")
def download_woody_monitor_backup(browser_settings: str = Form(default="{}")):
    """Create and stream a complete private backup without buffering it in RAM."""
    try:
        parsed = json.loads(browser_settings)
        safe_settings = validate_browser_settings(parsed)
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=400,
            detail="Browser display settings are invalid or too large."
        )
    return _create_manual_backup_response(safe_settings)


@app.get("/api/v1/system/backup/browser-settings")
def get_restored_browser_settings():
    """Serve the one-time browser preference snapshot from a restored backup."""
    restored = read_restored_browser_settings(BASE_DIR)
    if restored is None:
        raise HTTPException(status_code=404, detail="No restored browser settings are available.")
    return restored



# ============================================================
# API: RESTORE WOODY MONITOR BACKUP
# ============================================================

@app.post("/api/v1/system/restore")
async def restore_woody_monitor_backup(
    backup: UploadFile = File(...)
):
    """
    Validate and restore a Woody Monitor backup.

    Existing data is copied to an emergency backup before any
    active files are replaced. Sensitive credential files are
    never restored.
    """

    filename = backup.filename or ""

    if not filename.lower().endswith(".zip"):
        raise HTTPException(
            status_code=400,
            detail="Backup file must be a ZIP file"
        )

    data_dir = BASE_DIR / "data"

    restore_dir = create_backup_workspace(BASE_DIR, ".restore-")

    archive_path = restore_dir / "backup.zip"
    staging_dir = restore_dir / "staging"

    staging_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    emergency_root = (
        BASE_DIR /
        "data" /
        "restore-emergency"
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d-%H%M%S"
    )

    emergency_dir = (
        emergency_root /
        timestamp
    )

    try:

        # ----------------------------------------------------
        # Receive uploaded ZIP
        # ----------------------------------------------------

        total_size = 0

        with archive_path.open("wb") as output:

            while True:

                chunk = await backup.read(
                    1024 * 1024
                )

                if not chunk:
                    break

                total_size += len(chunk)

                if total_size > RESTORE_MAX_UPLOAD_BYTES:
                    raise HTTPException(
                        status_code=413,
                        detail="Backup file is too large"
                    )

                output.write(chunk)

        if total_size == 0:
            raise HTTPException(
                status_code=400,
                detail="Backup file is empty"
            )
        os.chmod(archive_path, 0o600)
        try:
            manifest, validated_names, validated_db_info = validate_backup_archive(
                archive_path, RESTORE_MAX_DATABASE_BYTES
            )
        except (ValueError, OSError, zipfile.BadZipFile, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=400, detail=f"Backup validation failed: {exc}")

        # ----------------------------------------------------
        # Validate ZIP
        # ----------------------------------------------------

        try:
            archive = zipfile.ZipFile(
                archive_path,
                "r"
            )
        except zipfile.BadZipFile:
            raise HTTPException(
                status_code=400,
                detail="Invalid or damaged ZIP file"
            )

        with archive:

            names = archive.namelist()

            if len(names) != len(set(names)):
                raise HTTPException(
                    status_code=400,
                    detail="Backup contains duplicate file names"
                )

            allowed_files = {
                "woody.db", "backup_manifest.json", ".env", *BACKUP_CONFIG_FILES,
            }
            unexpected = sorted(
                name for name in names
                if name not in allowed_files
                and not (name.startswith("data/") and "/" not in name[5:]
                         and re.fullmatch(r"[A-Za-z0-9._-]{1,128}", name[5:]))
            )

            if unexpected:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Backup contains unexpected files: " +
                        ", ".join(unexpected)
                    )
                )

            required_files = {
                "woody.db",
                "backup_manifest.json",
            }

            missing_files = sorted(
                required_files - set(names)
            )

            if missing_files:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Backup is missing required files: " +
                        ", ".join(missing_files)
                    )
                )

            for info in archive.infolist():

                name_path = Path(info.filename)

                if (
                    name_path.is_absolute()
                    or ".." in name_path.parts
                ):
                    raise HTTPException(
                        status_code=400,
                        detail="Backup contains an unsafe file path"
                    )

            # ------------------------------------------------
            # Manifest
            # ------------------------------------------------

            try:
                manifest = json.loads(
                    archive.read(
                        "backup_manifest.json"
                    ).decode("utf-8")
                )
            except Exception:
                raise HTTPException(
                    status_code=400,
                    detail="Invalid backup manifest"
                )

            if manifest.get("format") != "woody-monitor-backup":
                raise HTTPException(
                    status_code=400,
                    detail="Not a Woody Monitor backup"
                )

            if manifest.get("format_version") not in {1, 2}:
                raise HTTPException(
                    status_code=400,
                    detail="Unsupported backup format version"
                )

            if manifest.get("database") != "woody.db":
                raise HTTPException(
                    status_code=400,
                    detail="Invalid database entry in backup manifest"
                )

            # ------------------------------------------------
            # Extract allowed restore files to staging
            # ------------------------------------------------

            files_to_restore = [
                name for name in names
                if name not in {"backup_manifest.json"}
            ]
            current_db_size = (data_dir / "woody.db").stat().st_size if (data_dir / "woody.db").is_file() else 0
            required_bytes = total_size + 3 * db_info.file_size + current_db_size + 64 * 1024 * 1024
            if shutil.disk_usage(restore_dir).free < required_bytes:
                raise HTTPException(
                    status_code=507,
                    detail="Not enough free space for staging and an emergency copy. Existing files were not changed."
                )

            for name in files_to_restore:

                info = archive.getinfo(name)

                if (
                    name == "woody.db"
                    and info.file_size > RESTORE_MAX_DATABASE_BYTES
                ):
                    raise HTTPException(
                        status_code=413,
                        detail="Backup database is too large"
                    )

                destination = _backup_member_stage_path(staging_dir, name)
                destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

                copied = 0

                with archive.open(name) as source:
                    with destination.open("wb") as output:

                        while True:

                            chunk = source.read(
                                1024 * 1024
                            )

                            if not chunk:
                                break

                            copied += len(chunk)

                            if (
                                name == "woody.db"
                                and copied >
                                RESTORE_MAX_DATABASE_BYTES
                            ):
                                raise HTTPException(
                                    status_code=413,
                                    detail="Backup database is too large"
                                )

                            output.write(chunk)

            # ------------------------------------------------
            # Validate staged database
            # ------------------------------------------------

            staged_db = (
                staging_dir /
                "woody.db"
            )

            try:

                connection = sqlite3.connect(
                    str(staged_db)
                )

                try:

                    integrity = connection.execute(
                        "PRAGMA integrity_check"
                    ).fetchone()

                    if (
                        not integrity
                        or integrity[0] != "ok"
                    ):
                        raise HTTPException(
                            status_code=400,
                            detail="Backup database integrity check failed"
                        )

                    tables = {
                        row[0]
                        for row in connection.execute(
                            """
                            SELECT name
                            FROM sqlite_master
                            WHERE type='table'
                            """
                        )
                    }

                finally:
                    connection.close()

            except HTTPException:
                raise

            except sqlite3.DatabaseError:
                raise HTTPException(
                    status_code=400,
                    detail="Backup does not contain a valid SQLite database"
                )

            missing_tables = sorted(
                RESTORE_REQUIRED_TABLES - tables
            )

            if missing_tables:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "Backup database is missing required tables: " +
                        ", ".join(missing_tables)
                    )
                )

            # ------------------------------------------------
            # Validate staged JSON
            # ------------------------------------------------

            for name in files_to_restore:
                if name in {"woody.db", ".env"} or not name.endswith(".json"):
                    continue
                staged_file = _backup_member_stage_path(staging_dir, name)
                try:
                    value = json.loads(staged_file.read_text(encoding="utf-8"))
                    if name in {"data/browser_settings.json", "browser_settings.json"}:
                        browser_values = value.get("values", value) if isinstance(value, dict) else None
                        validate_browser_settings(browser_values)
                except Exception:
                    raise HTTPException(
                        status_code=400,
                        detail="Invalid JSON configuration file: " + name
                    )

        # ----------------------------------------------------
        # Create emergency backup BEFORE replacement
        # ----------------------------------------------------

        emergency_dir.mkdir(
            parents=True,
            exist_ok=False
        )

        current_db = (
            data_dir /
            "woody.db"
        )

        if not current_db.exists():
            raise HTTPException(
                status_code=500,
                detail="Current Woody Monitor database not found"
            )

        emergency_db = (
            emergency_dir /
            "woody.db"
        )

        source = sqlite3.connect(
            str(current_db),
            timeout=30
        )

        destination = sqlite3.connect(
            str(emergency_db)
        )

        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()

        # Verify emergency database before continuing.
        verify = sqlite3.connect(
            str(emergency_db)
        )

        try:

            result = verify.execute(
                "PRAGMA integrity_check"
            ).fetchone()

            if (
                not result
                or result[0] != "ok"
            ):
                raise RuntimeError(
                    "Emergency database backup failed integrity check"
                )

        finally:
            verify.close()

        for current_file in data_dir.iterdir():
            if (current_file.is_file() and not current_file.is_symlink()
                    and current_file.name not in {"woody.db-wal", "woody.db-shm", ".maintenance.lock"}):
                shutil.copy2(current_file, emergency_dir / current_file.name)
        current_env = BASE_DIR / ".env"
        if current_env.is_file() and not current_env.is_symlink():
            shutil.copy2(current_env, emergency_dir / ".env")
            os.chmod(emergency_dir / ".env", 0o600)

        # ----------------------------------------------------
        # Replace active files
        # ----------------------------------------------------

        replacement_files = list(files_to_restore)
        credentials_restored = ".env" in replacement_files or any(
            name in {"data/home_assistant.json", "data/mqtt.json", "data/ai_settings.json",
                     "home_assistant.json", "mqtt.json", "ai_settings.json"}
            for name in replacement_files
        )
        for name in replacement_files:
            staged_file = _backup_member_stage_path(staging_dir, name)
            if name == ".env":
                active_file = BASE_DIR / ".env"
            else:
                relative_name = name[5:] if name.startswith("data/") else name
                active_file = data_dir / relative_name
            active_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if active_file.is_symlink():
                raise HTTPException(status_code=400, detail="Restore destination contains a symbolic link")
            replacement = active_file.parent / ("." + active_file.name + ".restore-new")
            shutil.copy2(staged_file, replacement)
            os.chmod(replacement, 0o600)
            os.replace(replacement, active_file)

        logger.warning(
            "Woody Monitor restored from backup %s; "
            "emergency backup stored in %s",
            filename,
            emergency_dir
        )

        # ----------------------------------------------------
        # Restart after response has had time to leave server
        # ----------------------------------------------------

        def shutdown_after_restore():
            os._exit(0)

        threading.Timer(
            1.5,
            shutdown_after_restore
        ).start()

        return {
            "ok": True,
            "message": (
                "Backup restored successfully. "
                "Woody Monitor is restarting."
            ),
            "application_version": manifest.get(
                "application_version"
            ),
            "created": manifest.get(
                "created"
            ),
            "emergency_backup": timestamp,
            "credentials_restored": credentials_restored,
            "browser_settings_restored": "data/browser_settings.json" in replacement_files
        }

    except HTTPException:
        raise

    except Exception as exc:

        logger.exception(
            "Could not restore Woody Monitor backup"
        )

        raise HTTPException(
            status_code=500,
            detail=f"Could not restore backup: {exc}"
        )

    finally:

        try:
            await backup.close()
        except Exception:
            pass

        shutil.rmtree(
            restore_dir,
            ignore_errors=True
        )


# ============================================================
# API: RESTART WOODY MONITOR
# ============================================================

@app.post("/api/v1/system/restart")
def restart_woody_monitor():
    """
    Restart Woody Monitor through systemd Restart=always.
    Response is returned before the process exits.
    """

    def shutdown():
        os._exit(0)

    threading.Timer(0.8, shutdown).start()

    return {
        "ok": True,
        "message": "Woody Monitor restarting"
    }


# ============================================================
# API: STATUS
# ============================================================

def get_wifi_signal():
    """
    Read Raspberry Pi WiFi signal from /proc/net/wireless.

    Returns:
        interface: WiFi interface name
        dbm: signal strength in dBm
        percent: approximate signal percentage
    """

    try:
        path = Path("/proc/net/wireless")

        if not path.exists():
            return {
                "interface": None,
                "dbm": None,
                "percent": None
            }

        lines = path.read_text().splitlines()[2:]

        for line in lines:
            if ":" not in line:
                continue

            interface, values = line.split(":", 1)
            interface = interface.strip()

            fields = values.split()

            if len(fields) < 3:
                continue

            # /proc/net/wireless signal level
            dbm = int(float(fields[2].rstrip(".")))

            # Approximate percentage:
            # -100 dBm = 0%
            #  -50 dBm = 100%
            percent = max(
                0,
                min(
                    100,
                    int((dbm + 100) * 2)
                )
            )

            return {
                "interface": interface,
                "dbm": dbm,
                "percent": percent
            }

    except Exception as e:
        logging.debug("WiFi signal read failed: %s", e)

    return {
        "interface": None,
        "dbm": None,
        "percent": None
    }


@app.get("/api/v1/status")
def status():

    wifi = get_wifi_signal()

    with state_lock:

        return {
            "application": "Woody Monitor",
            "connected": live_data["connected"],
            "timestamp": live_data["timestamp"],
            "parameter_count": len(
                live_data["values"]
            ),
            "errors": len(
                live_data["errors"]
            ),
            "history_rows": db.count(),
            "wifi": wifi
        }


# ============================================================
# API: TIMEZONE SETTINGS
# ============================================================



@app.get("/api/v1/settings/mqtt")
def get_mqtt_settings_api():

    with mqtt_settings_lock:

        return {
            "enabled": bool(MQTT_ENABLED),
            "broker": MQTT_BROKER,
            "port": MQTT_PORT,
            "username": MQTT_USERNAME,
            "password_set": bool(
                MQTT_PASSWORD
            ),
            "topic": MQTT_TOPIC,
            "connected": bool(
                mqtt_connected
            )
        }


@app.post("/api/v1/settings/mqtt")
async def set_mqtt_settings_api(
    request: Request
):

    try:
        data = await request.json()
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON request"
        )

    enabled = bool(
        data.get("enabled", True)
    )

    broker = str(
        data.get("broker", "")
    )

    username = str(
        data.get("username", "")
    )

    password = str(
        data.get("password", "")
    )

    topic = str(
        data.get("topic", "woodymonitor")
    )

    try:
        port = int(
            data.get("port", 1883)
        )
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="MQTT port must be a number"
        )

    current_password = MQTT_PASSWORD

    # Blank password means keep the existing password.
    new_password = (
        password
        if password
        else current_password
    )

    try:

        mqtt_apply_settings(
            enabled,
            broker,
            port,
            username,
            new_password,
            topic
        )

    except ValueError as error:

        raise HTTPException(
            status_code=400,
            detail=str(error)
        )

    except Exception:

        logger.exception(
            "Could not apply MQTT settings"
        )

        raise HTTPException(
            status_code=500,
            detail="Could not apply MQTT settings"
        )

    try:
        db.add_activity(
            "SETTING",
            "MQTT",
            "MQTT connection settings updated",
            response="OK"
        )
    except Exception:
        pass

    return {
        "enabled": bool(MQTT_ENABLED),
        "broker": MQTT_BROKER,
        "port": MQTT_PORT,
        "username": MQTT_USERNAME,
        "password_set": bool(
            MQTT_PASSWORD
        ),
        "topic": MQTT_TOPIC,
        "connected": bool(
            mqtt_connected
        )
    }


@app.post("/api/v1/settings/mqtt/test")
async def test_mqtt_settings_api(
    request: Request
):

    try:
        data = await request.json()
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="Invalid JSON request"
        )

    clean_broker = str(
        data.get("broker", "")
    ).strip()

    username = str(
        data.get("username", "")
    )

    password = str(
        data.get("password", "")
    )

    try:
        port = int(
            data.get("port", 1883)
        )
    except Exception:
        raise HTTPException(
            status_code=400,
            detail="MQTT port must be a number"
        )

    if not clean_broker:
        raise HTTPException(
            status_code=400,
            detail="MQTT broker is required"
        )

    if not 1 <= port <= 65535:
        raise HTTPException(
            status_code=400,
            detail="Invalid MQTT port"
        )

    # Blank password means test using the saved password.
    test_password = (
        password
        if password
        else MQTT_PASSWORD
    )

    connected_event = threading.Event()

    result = {
        "connected": False,
        "error": None
    }

    test_client = None

    def on_test_connect(
        client,
        userdata,
        flags,
        reason_code,
        properties
    ):

        if reason_code.is_failure:
            result["error"] = str(
                reason_code
            )
        else:
            result["connected"] = True

        connected_event.set()

    try:

        test_client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            protocol=mqtt.MQTTv5
        )

        if username or test_password:

            test_client.username_pw_set(
                username,
                test_password
            )

        test_client.on_connect = (
            on_test_connect
        )

        test_client.connect(
            clean_broker,
            port,
            10
        )

        test_client.loop_start()

        if not connected_event.wait(5):

            result["error"] = (
                "Connection timed out"
            )

    except Exception as error:

        result["error"] = str(error)

    finally:

        if test_client is not None:

            try:
                test_client.disconnect()
            except Exception:
                pass

            try:
                test_client.loop_stop()
            except Exception:
                pass

    return {
        "connected": bool(
            result["connected"]
        ),
        "error": result["error"]
    }



# Read-only heat demand overlay for the weekly timer.
timer_heat_overlay_cache = None
timer_heat_overlay_lock = threading.Lock()


def build_timer_heat_overlay(rows, start_utc, end_utc, zone):
    cells = {
        day: [
            {"available_seconds": 0.0, "demand_seconds": 0.0}
            for _ in range(24)
        ]
        for day in ADVANCED_TIMER_DAYS
    }
    samples = []
    for row in rows:
        try:
            stamp = datetime.fromisoformat(str(row["timestamp"]).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            value = float(row["value"])
            if value not in (0.0, 1.0):
                continue
            samples.append((stamp.astimezone(timezone.utc), value == 1.0))
        except (KeyError, TypeError, ValueError):
            continue
    samples.sort(key=lambda sample: sample[0])
    for index, (stamp, active) in enumerate(samples):
        following = samples[index + 1][0] if index + 1 < len(samples) else end_utc
        cursor = max(stamp, start_utc)
        end = min(following, stamp + timedelta(seconds=120), end_utc)
        while cursor < end:
            local = cursor.astimezone(zone)
            remaining = 3600 - (local.minute * 60 + local.second + local.microsecond / 1000000)
            boundary = min(end, cursor + timedelta(seconds=remaining))
            seconds = (boundary - cursor).total_seconds()
            cell = cells[ADVANCED_TIMER_DAYS[local.weekday()]][local.hour]
            cell["available_seconds"] += seconds
            if active:
                cell["demand_seconds"] += seconds
            cursor = boundary
    for day in cells:
        for cell in cells[day]:
            available = cell["available_seconds"]
            cell["demand_percent"] = (
                round(100 * cell["demand_seconds"] / available, 1)
                if available else None
            )
            cell["available_seconds"] = round(available, 1)
            cell["demand_seconds"] = round(cell["demand_seconds"], 1)
    return cells


@app.get("/api/v1/advanced-timer/heat-demand")
def get_timer_heat_overlay_api():
    global timer_heat_overlay_cache
    now_utc = datetime.now(timezone.utc)
    zone = get_timezone()
    zone_name = get_timezone_name()
    with timer_heat_overlay_lock:
        cached = timer_heat_overlay_cache
        if (
            cached is None
            or cached["timezone"] != zone_name
            or (now_utc - cached["generated"]).total_seconds() >= 60
        ):
            start = now_utc - timedelta(days=7)
            rows = db.get_history(
                ["call_for_heat"],
                (start - timedelta(seconds=120)).isoformat(),
                now_utc.isoformat()
            )
            cached = {
                "generated": now_utc,
                "timezone": zone_name,
                "start": start.isoformat(),
                "cells": build_timer_heat_overlay(rows, start, now_utc, zone)
            }
            timer_heat_overlay_cache = cached
    current = get_home_assistant_heat_demand()
    local = now_utc.astimezone(zone)
    return {
        "timezone": zone_name,
        "start": cached["start"],
        "end": cached["generated"].isoformat(),
        "cells": cached["cells"],
        "current": {
            "day": ADVANCED_TIMER_DAYS[local.weekday()],
            "hour": local.hour,
            "connected": current.get("connected", False),
            "active": current.get("active"),
            "calling_count": current.get("calling_count")
        }
    }



# Auto timer uses the same command path and safeguards as Advanced Timer.
auto_timer_history_lock = threading.Lock()
auto_timer_history_checked = None
auto_timer_history_summary = None


def timer_auto_signature(settings):
    automatic = bool(settings.get("auto_timer_enabled"))
    mode = settings.get("auto_timer_mode", "live") if automatic else "manual"
    return (
        bool(settings.get("enabled")),
        settings.get("test_mode", True) is not False,
        automatic,
        mode,
        int(settings.get("heat_demand_minutes", 30)) if mode == "history" else None,
    )


def get_auto_timer_call(force=False):
    with home_assistant_lock:
        entity = home_assistant_settings.get("call_for_heat_entity", "binary_sensor.call_for_heat")
    # All readers now share the same cache; a second cache here would extend
    # the heat signal's effective lifetime beyond five seconds.
    status = get_home_assistant_entity_state(entity, force=force)
    return heat_signal(status, datetime.now(timezone.utc))


def timer_history_schedule(cells, schedule, minutes):
    # Missing/incomplete hours must never turn heating off.
    result = {day: list(schedule[day]) for day in ADVANCED_TIMER_DAYS}
    updated = 0
    skipped = 0
    for day in ADVANCED_TIMER_DAYS:
        for hour, cell in enumerate(cells[day]):
            if cell["available_seconds"] < 55 * 60:
                skipped += 1
                continue
            normalized = cell["demand_seconds"] * min(1.0, 3600 / cell["available_seconds"])
            value = normalized > minutes * 60
            updated += result[day][hour] != value
            result[day][hour] = value
    return result, updated, skipped


def refresh_auto_timer_history(now):
    global auto_timer_history_checked, auto_timer_history_summary
    settings = get_advanced_timer_settings()
    if not (
        settings["enabled"] and settings.get("auto_timer_enabled")
        and settings.get("auto_timer_mode") == "history"
    ):
        return
    end = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    key = (end.isoformat(), settings["heat_demand_minutes"], get_timezone_name())
    with auto_timer_history_lock:
        if key == auto_timer_history_checked:
            return
        start = end - timedelta(days=7)
        rows = db.get_history(
            ["call_for_heat"],
            (start - timedelta(seconds=120)).isoformat(), end.isoformat()
        )
        cells = build_timer_heat_overlay(rows, start, end, get_timezone())
        schedule, changed, skipped = timer_history_schedule(
            cells, settings["auto_schedule"], settings["heat_demand_minutes"]
        )
        with advanced_timer_lock:
            if not (
                advanced_timer_settings["enabled"]
                and advanced_timer_settings.get("auto_timer_enabled")
                and advanced_timer_settings.get("auto_timer_mode") == "history"
                and advanced_timer_settings.get("heat_demand_minutes", 30)
                    == settings["heat_demand_minutes"]
            ):
                return
            if changed:
                advanced_timer_settings["auto_schedule"] = schedule
                advanced_timer_settings["last_slot"] = None
                save_advanced_timer_settings()
        auto_timer_history_checked = key
        auto_timer_history_summary = {
            "updated": now.isoformat(), "changed": changed, "incomplete": skipped
        }
        if changed:
            db.add_activity(
                "SETTING", "Auto timer history",
                f"{changed} fields updated; {skipped} incomplete hours preserved; "
                f"threshold >{settings['heat_demand_minutes']} min/hour"
            )


@app.post("/api/v1/settings/advanced-timer/heat-controls")
def set_timer_heat_controls(
    indicator_enabled: bool = Query(None),
    threshold_minutes: int = Query(None, ge=0, le=59),
    auto_enabled: bool = Query(None),
    auto_mode: str = Query(None),
    confirmed: bool = Query(False),
    stable_seconds: int = Query(None, ge=5, le=7200),
    min_on_seconds: int = Query(None, ge=0, le=7200),
    min_off_seconds: int = Query(None, ge=0, le=7200),
):
    global auto_timer_history_checked
    if auto_mode is not None and auto_mode not in ("history", "live"):
        raise HTTPException(status_code=400, detail="Invalid Auto timer mode")
    with advanced_timer_lock:
        settings = dict(advanced_timer_settings)
        requested = dict(settings)
        changes = {
            "heat_indicator_enabled": indicator_enabled,
            "heat_demand_minutes": threshold_minutes,
            "auto_timer_enabled": auto_enabled,
            "auto_timer_mode": auto_mode,
            "heat_call_stable_seconds": stable_seconds,
            "heat_call_min_on_seconds": min_on_seconds,
            "heat_call_min_off_seconds": min_off_seconds,
        }
        requested.update({key: value for key, value in changes.items() if value is not None})
        if timer_configuration_error:
            raise HTTPException(status_code=409, detail="Repair/reset the invalid weekly schedule first")
        validate_timer_config(requested)
        needs_confirmation = requested["auto_timer_enabled"] and (
            not settings["auto_timer_enabled"]
            or requested["auto_timer_mode"] != settings["auto_timer_mode"]
            or any(requested[key] != settings.get(key, default) for key, default in HEAT_DEFAULTS.items())
            or (
                requested["auto_timer_mode"] == "history"
                and requested["heat_demand_minutes"] != settings["heat_demand_minutes"]
            )
        )
        if needs_confirmation and not confirmed:
            raise HTTPException(status_code=409, detail="Extra confirmation required")
        if needs_confirmation and requested["auto_timer_mode"] == "live":
            signal = get_auto_timer_call(force=True)
            if not signal["connected"]:
                raise HTTPException(status_code=409, detail="Heat demand signal unavailable")
        for key, value in changes.items():
            if value is not None:
                advanced_timer_settings[key] = value
        if auto_enabled is True:
            advanced_timer_settings["enabled"] = True
        elif auto_enabled is False and not settings.get("selected_plan_id"):
            advanced_timer_settings["enabled"] = False
        save_advanced_timer_settings()
    auto_timer_history_checked = None
    db.add_activity(
        "SETTING", "Timer heat controls",
        "Indicator=%s; threshold >%s min; Auto timer=%s (%s)" % (
            requested["heat_indicator_enabled"], requested["heat_demand_minutes"],
            requested["auto_timer_enabled"], requested["auto_timer_mode"]
        )
    )
    return get_advanced_timer_api()


@app.get("/api/v1/home-assistant/heat-demand")
def get_home_assistant_heat_demand_api():

    return get_home_assistant_heat_demand()


# ============================================================
# HEAT DEMAND ANALYSIS
# ============================================================

def calculate_heat_demand_analysis(days=30):
    """
    Analyse Home Assistant call_for_heat history.

    call_for_heat is stored as:
        0.0 = no heat demand
        1.0 = heat demand

    Durations are calculated from the actual timestamps rather
    than assuming that every history sample is exactly one minute.

    A single sample is never allowed to represent more than
    120 seconds. This prevents downtime / missing samples from
    being interpreted as continuous heat demand.

    All hourly and daily grouping uses the configured Woody
    Monitor local timezone.
    """

    try:
        days = int(days)
    except (TypeError, ValueError):
        days = 30

    days = max(
        1,
        min(days, 90)
    )

    zone = get_timezone()
    timezone_name = get_timezone_name()

    now_utc = datetime.now(timezone.utc)
    start_utc = now_utc - timedelta(days=days)

    rows = db.get_history(
        ["call_for_heat"],
        start_utc.isoformat(),
        now_utc.isoformat()
    )

    samples = []

    for row in rows:

        try:
            timestamp = datetime.fromisoformat(
                str(row["timestamp"]).replace(
                    "Z",
                    "+00:00"
                )
            )

            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(
                    tzinfo=timezone.utc
                )

            timestamp = timestamp.astimezone(
                timezone.utc
            )

            value = float(
                row["value"]
            )

        except (
            KeyError,
            TypeError,
            ValueError
        ):
            continue

        samples.append(
            (
                timestamp,
                value >= 0.5
            )
        )

    samples.sort(
        key=lambda item: item[0]
    )

    hourly = {
        hour: {
            "hour": hour,
            "demand_seconds": 0.0,
            "available_seconds": 0.0
        }
        for hour in range(24)
    }

    weekday_hourly = {
        hour: {
            "hour": hour,
            "demand_seconds": 0.0,
            "available_seconds": 0.0
        }
        for hour in range(24)
    }

    weekend_hourly = {
        hour: {
            "hour": hour,
            "demand_seconds": 0.0,
            "available_seconds": 0.0
        }
        for hour in range(24)
    }

    daily = {}

    total_demand_seconds = 0.0
    total_available_seconds = 0.0

    # Maximum time represented by one sample.
    #
    # Normal history interval is approximately 60 seconds.
    # 120 seconds gives enough tolerance for a delayed sample,
    # while preventing a long HA/Woody outage from being counted.
    max_interval_seconds = 120.0

    def add_interval(
        start,
        end,
        active
    ):
        """
        Split one measurement interval across local hour and
        midnight boundaries.
        """

        nonlocal total_demand_seconds
        nonlocal total_available_seconds

        cursor = start

        while cursor < end:

            local_cursor = cursor.astimezone(
                zone
            )

            next_local_hour = (
                local_cursor.replace(
                    minute=0,
                    second=0,
                    microsecond=0
                )
                + timedelta(hours=1)
            )

            next_local_midnight = (
                local_cursor.replace(
                    hour=0,
                    minute=0,
                    second=0,
                    microsecond=0
                )
                + timedelta(days=1)
            )

            next_boundary = min(
                next_local_hour.astimezone(
                    timezone.utc
                ),
                next_local_midnight.astimezone(
                    timezone.utc
                ),
                end
            )

            if next_boundary <= cursor:
                break

            seconds = (
                next_boundary - cursor
            ).total_seconds()

            hour = local_cursor.hour

            date_key = (
                local_cursor.date().isoformat()
            )

            weekday = (
                local_cursor.weekday() < 5
            )

            if date_key not in daily:
                daily[date_key] = {
                    "date": date_key,
                    "weekday":
                        local_cursor.strftime("%A"),
                    "is_weekend":
                        not weekday,
                    "demand_seconds": 0.0,
                    "available_seconds": 0.0
                }

            hourly[hour][
                "available_seconds"
            ] += seconds

            daily[date_key][
                "available_seconds"
            ] += seconds

            if weekday:
                weekday_hourly[hour][
                    "available_seconds"
                ] += seconds
            else:
                weekend_hourly[hour][
                    "available_seconds"
                ] += seconds

            total_available_seconds += seconds

            if active:

                hourly[hour][
                    "demand_seconds"
                ] += seconds

                daily[date_key][
                    "demand_seconds"
                ] += seconds

                if weekday:
                    weekday_hourly[hour][
                        "demand_seconds"
                    ] += seconds
                else:
                    weekend_hourly[hour][
                        "demand_seconds"
                    ] += seconds

                total_demand_seconds += seconds

            cursor = next_boundary

    # --------------------------------------------------------
    # Build time intervals
    # --------------------------------------------------------

    for index, sample in enumerate(samples):

        timestamp, active = sample

        if index + 1 < len(samples):
            next_timestamp = samples[
                index + 1
            ][0]
        else:
            next_timestamp = min(
                now_utc,
                timestamp
                + timedelta(
                    seconds=max_interval_seconds
                )
            )

        seconds = (
            next_timestamp - timestamp
        ).total_seconds()

        if seconds <= 0:
            continue

        seconds = min(
            seconds,
            max_interval_seconds
        )

        interval_end = (
            timestamp
            + timedelta(seconds=seconds)
        )

        add_interval(
            timestamp,
            interval_end,
            active
        )

    # --------------------------------------------------------
    # First heat call per local day
    # --------------------------------------------------------

    first_calls = {}

    previous_active = None

    for timestamp, active in samples:

        local_timestamp = (
            timestamp.astimezone(zone)
        )

        date_key = (
            local_timestamp.date().isoformat()
        )

        # Treat the first ON sample of a day as a first call,
        # even when the previous day's final state was also ON.
        # This keeps the morning profile useful across midnight.
        if active and (
            previous_active is False
            or previous_active is None
            or date_key not in first_calls
        ):

            if date_key not in first_calls:
                first_calls[date_key] = (
                    local_timestamp
                )

        previous_active = active

    # Morning calls only.
    #
    # 03:00-10:00 avoids midnight carry-over and captures the
    # normal morning heating window.
    morning_minutes = []

    for timestamp in first_calls.values():

        minute_of_day = (
            timestamp.hour * 60
            + timestamp.minute
            + timestamp.second / 60.0
        )

        if 180 <= minute_of_day <= 600:
            morning_minutes.append(
                minute_of_day
            )

    typical_first_call = None
    recommended_start = None

    if morning_minutes:

        sorted_minutes = sorted(
            morning_minutes
        )

        count = len(sorted_minutes)
        middle = count // 2

        if count % 2:
            median_minutes = (
                sorted_minutes[middle]
            )
        else:
            median_minutes = (
                sorted_minutes[middle - 1]
                + sorted_minutes[middle]
            ) / 2.0

        median_minutes = int(
            round(median_minutes)
        )

        typical_first_call = (
            f"{median_minutes // 60:02d}:"
            f"{median_minutes % 60:02d}"
        )

        # Initial recommendation:
        # start 30 minutes before typical heat demand.
        #
        # This is intentionally conservative. Later this can be
        # improved using burner warm-up behaviour and outside temp.
        start_minutes = max(
            0,
            median_minutes - 30
        )

        recommended_start = (
            f"{start_minutes // 60:02d}:"
            f"{start_minutes % 60:02d}"
        )

    # --------------------------------------------------------
    # Optional heat-demand temperature statistics
    # --------------------------------------------------------

    temperature_rows = db.get_history(
        ["heat_demand_temp"],
        start_utc.isoformat(),
        now_utc.isoformat()
    )

    temperatures = []

    for row in temperature_rows:

        try:
            temperatures.append(
                float(row["value"])
            )
        except (
            KeyError,
            TypeError,
            ValueError
        ):
            pass

    average_heat_temperature = None

    if temperatures:
        average_heat_temperature = round(
            sum(temperatures)
            / len(temperatures),
            2
        )

    # --------------------------------------------------------
    # Format helpers
    # --------------------------------------------------------

    def format_hourly(source):

        result = []

        for hour in range(24):

            demand = source[hour][
                "demand_seconds"
            ]

            available = source[hour][
                "available_seconds"
            ]

            percent = (
                demand
                / available
                * 100.0
                if available > 0
                else 0.0
            )

            result.append({
                "hour": hour,
                "label":
                    f"{hour:02d}:00",
                "demand_minutes":
                    round(
                        demand / 60.0,
                        1
                    ),
                "available_minutes":
                    round(
                        available / 60.0,
                        1
                    ),
                "demand_percent":
                    round(percent, 1)
            })

        return result

    daily_result = []

    for date_key in sorted(
        daily.keys()
    ):

        item = daily[date_key]

        demand = item[
            "demand_seconds"
        ]

        available = item[
            "available_seconds"
        ]

        percent = (
            demand
            / available
            * 100.0
            if available > 0
            else 0.0
        )

        daily_result.append({
            "date":
                item["date"],
            "weekday":
                item["weekday"],
            "is_weekend":
                item["is_weekend"],
            "demand_hours":
                round(
                    demand / 3600.0,
                    2
                ),
            "available_hours":
                round(
                    available / 3600.0,
                    2
                ),
            "demand_percent":
                round(percent, 1),
            "first_call":
                (
                    first_calls[date_key]
                    .strftime("%H:%M")
                    if date_key
                    in first_calls
                    else None
                )
        })

    total_percent = (
        total_demand_seconds
        / total_available_seconds
        * 100.0
        if total_available_seconds > 0
        else 0.0
    )

    current = (
        get_home_assistant_heat_demand()
    )

    return {
        "available":
            bool(samples),

        "timezone":
            timezone_name,

        "period": {
            "days": days,
            "start":
                start_utc.isoformat(),
            "end":
                now_utc.isoformat(),
            "sample_count":
                len(samples)
        },

        "current": {
            "connected":
                current.get("connected"),
            "active":
                current.get("active"),
            "temperature":
                current.get("temperature"),
            "calling_count":
                current.get("calling_count"),
            "calling_thermostats":
                current.get(
                    "calling_thermostats"
                )
        },

        "summary": {
            "demand_hours":
                round(
                    total_demand_seconds
                    / 3600.0,
                    2
                ),
            "available_hours":
                round(
                    total_available_seconds
                    / 3600.0,
                    2
                ),
            "demand_percent":
                round(
                    total_percent,
                    1
                ),
            "average_heat_demand_temperature":
                average_heat_temperature
        },

        "morning": {
            "days_with_morning_calls":
                len(morning_minutes),
            "typical_first_call":
                typical_first_call,
            "recommended_start":
                recommended_start,
            "recommended_lead_minutes":
                (
                    30
                    if typical_first_call
                    else None
                )
        },

        "hourly_profile":
            format_hourly(hourly),

        "weekday_profile":
            format_hourly(
                weekday_hourly
            ),

        "weekend_profile":
            format_hourly(
                weekend_hourly
            ),

        "daily":
            daily_result
    }


@app.get("/api/v1/heat-demand/analysis")
def get_heat_demand_analysis_api(
    days: int = Query(
        30,
        ge=1,
        le=90
    )
):

    return calculate_heat_demand_analysis(
        days
    )


@app.get("/api/v1/heat-demand/profile")
def get_heat_demand_profile_api(
    days: int = Query(
        30,
        ge=1,
        le=365
    )
):

    analysis = (
        calculate_heat_demand_analysis(
            days
        )
    )

    return {
        "available":
            analysis["available"],
        "timezone":
            analysis["timezone"],
        "period":
            analysis["period"],
        "summary":
            analysis["summary"],
        "morning":
            analysis["morning"],
        "hourly_profile":
            analysis["hourly_profile"],
        "weekday_profile":
            analysis["weekday_profile"],
        "weekend_profile":
            analysis["weekend_profile"]
    }


@app.get("/api/v1/settings/home-assistant")
def get_home_assistant_settings_api():

    with home_assistant_lock:

        url = home_assistant_settings[
            "url"
        ]

        entity = home_assistant_settings[
            "indoor_temperature_entity"
        ]

        call_for_heat_entity = (
            home_assistant_settings.get(
                "call_for_heat_entity",
                "binary_sensor.call_for_heat"
            )
        )

        heat_demand_temperature_entity = (
            home_assistant_settings.get(
                "heat_demand_temperature_entity",
                "sensor.indoor_temperature_heat_demand"
            )
        )

        token_configured = bool(
            home_assistant_settings[
                "token"
            ]
        )

    status = get_home_assistant_temperature()

    return {
        "url": url,
        "indoor_temperature_entity": entity,

        "call_for_heat_entity":
            call_for_heat_entity,

        "heat_demand_temperature_entity":
            heat_demand_temperature_entity,

        "token_configured": token_configured,
        "status": status,
        "heat_demand_status":
            get_home_assistant_heat_demand()
    }


@app.post("/api/v1/settings/home-assistant")
def set_home_assistant_settings_api(
    url: str = Query(...),
    indoor_temperature_entity: str = Query(...),
    token: str = Query("")
):

    clean_url = (
        str(url)
        .strip()
        .rstrip("/")
    )

    clean_entity = (
        str(indoor_temperature_entity)
        .strip()
    )

    clean_token = str(
        token
    ).strip()

    if clean_url and not (
        clean_url.startswith("http://")
        or clean_url.startswith("https://")
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "Home Assistant URL must start "
                "with http:// or https://"
            )
        )

    with home_assistant_lock:

        home_assistant_settings[
            "url"
        ] = clean_url

        home_assistant_settings[
            "indoor_temperature_entity"
        ] = clean_entity

        # Blank token means keep the existing token.
        if clean_token:
            home_assistant_settings[
                "token"
            ] = clean_token

    save_home_assistant_settings()

    status = get_home_assistant_temperature(force=True)

    try:
        db.add_activity(
            "SETTING",
            "Home Assistant",
            "Home Assistant integration updated"
        )
    except Exception:
        pass

    return {
        "url": clean_url,
        "indoor_temperature_entity":
            clean_entity,
        "token_configured": bool(
            home_assistant_settings[
                "token"
            ]
        ),
        "status": status
    }


@app.post("/api/v1/settings/home-assistant/test")
def test_home_assistant_api():

    return get_home_assistant_temperature(force=True)


@app.get("/api/v1/settings/timezone")
def get_timezone_settings():

    name = get_timezone_name()
    zone = ZoneInfo(name)
    now = datetime.now(
        timezone.utc
    ).astimezone(zone)

    return {
        "timezone": name,
        "local_time": now.isoformat(),
        "utc_offset": now.strftime("%z"),
        "utc_offset_display": now.strftime("%z")[:3] + ":" + now.strftime("%z")[3:],
        "dst": bool(now.dst()),
        "automatic_dst": True
    }


@app.post("/api/v1/settings/timezone")
def set_timezone_settings(
    timezone_name: str = Query(...)
):

    timezone_name = timezone_name.strip()

    if timezone_name not in available_timezones():

        raise HTTPException(
            status_code=400,
            detail=f"Invalid timezone: {timezone_name}"
        )

    with timezone_settings_lock:

        timezone_settings["timezone"] = timezone_name

        save_timezone_settings()

    logger.info(
        "Timezone changed to: %s",
        timezone_name
    )

    return get_timezone_settings()


# ============================================================
# API: TIMEZONE LIST
# ============================================================

@app.get("/api/v1/settings/timezones")
def get_timezone_list():

    zones = sorted(
        zone
        for zone in available_timezones()
        if "/" in zone
        and not zone.startswith("Etc/")
        and not zone.startswith("SystemV/")
    )

    return {
        "count": len(zones),
        "timezones": zones
    }


# ============================================================
# API: FEEDER CALIBRATION
# ============================================================

@app.get("/api/v1/settings/feeder/session")
def get_feeder_session_status():
    import feeder_session as fs

    with state_lock:
        connected = live_data["connected"]
        timestamp = live_data["timestamp"]
        values = dict(live_data["values"])

    counter = fs.valid_counter(connected, timestamp, values)
    session = fs.load()

    result = {
        "active": session is not None,
        "live_valid": counter is not None,
        "session": session,
        "calculation": None,
        "error": None
    }

    if session and session.get("invalid_reason"):
        result["error"] = session["invalid_reason"]
    elif session and counter is not None:
        try:
            fs.validate_session(
                session, counter,
                get_feeder_calibration()["grams"]
            )
            result["calculation"] = fs.calculate(session, counter)
        except (ValueError, KeyError, TypeError) as exc:
            result["error"] = str(exc)
    elif session:
        result["error"] = "Live data unavailable or stale"

    return result


@app.post("/api/v1/settings/feeder/session/start")
def start_feeder_session(
    content_kg: float = Query(..., gt=0, le=5000)
):
    import feeder_session as fs

    with state_lock:
        counter = fs.valid_counter(
            live_data["connected"],
            live_data["timestamp"],
            live_data["values"]
        )

    if counter is None:
        raise HTTPException(409, "Live feeder data unavailable")

    grams = get_feeder_calibration()["grams"]

    with fs.LOCK:
        if fs.load() is not None:
            raise HTTPException(409, "Calibration already active")
        return fs.start(content_kg, counter, grams)


@app.post("/api/v1/settings/feeder/session/reset")
def reset_feeder_session():
    import feeder_session as fs
    with fs.LOCK:
        fs.reset()
    return {"active": False, "reset": True}


@app.get("/api/v1/settings/feeder/session/preview")
def preview_feeder_session(
    actual_kg: float = Query(..., ge=0, le=5000)
):
    import feeder_session as fs
    session = fs.load()
    if session is None:
        raise HTTPException(409, "No active calibration")

    with state_lock:
        counter = fs.valid_counter(
            live_data["connected"],
            live_data["timestamp"],
            live_data["values"]
        )

    if counter is None:
        raise HTTPException(409, "Live data unavailable")

    try:
        fs.validate_session(
            session, counter,
            get_feeder_calibration()["grams"]
        )
        grams = fs.corrected_output(session, counter, actual_kg)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(409, str(exc))

    return {"corrected_grams": grams, "seconds": 360}


@app.post("/api/v1/settings/feeder/session/apply")
def apply_feeder_session(
    actual_kg: float = Query(..., ge=0, le=5000),
    confirm_no_refill: bool = Query(False)
):
    import feeder_session as fs
    if not confirm_no_refill:
        raise HTTPException(400, "Confirm no unregistered refill")
    with fs.LOCK:
        session = fs.load()
        if session is None:
            raise HTTPException(409, "No active calibration")
        with state_lock:
            counter = fs.valid_counter(
                live_data["connected"],
                live_data["timestamp"],
                live_data["values"]
            )
        if counter is None:
            raise HTTPException(409, "Live data unavailable")
        try:
            fs.validate_session(
                session, counter, get_feeder_calibration()["grams"]
            )
            grams = fs.corrected_output(session, counter, actual_kg)
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(409, str(exc))
        with feeder_calibration_lock:
            old_calibration = dict(feeder_calibration)
            try:
                feeder_calibration["grams"] = grams
                feeder_calibration["seconds"] = DEFAULT_FEEDER_SECONDS
                save_feeder_calibration()
            except Exception as exc:
                feeder_calibration.clear()
                feeder_calibration.update(old_calibration)
                logger.exception("Could not save feeder calibration")
                raise HTTPException(
                    500,
                    "Could not persist feeder calibration; session preserved"
                ) from exc

        # Remove the session only after the new calibration is saved.
        fs.reset()
    return {
        "saved": True,
        "grams": grams,
        "seconds": DEFAULT_FEEDER_SECONDS
    }


@app.get("/api/v1/settings/feeder")
def get_feeder_settings():

    calibration = get_feeder_calibration()

    grams = calibration["grams"]
    seconds = calibration["seconds"]

    return {
        "grams": grams,
        "seconds": seconds,
        "grams_per_second": grams / seconds,
        "kg_per_hour": grams / seconds * 3.6
    }


@app.post("/api/v1/settings/feeder")
def set_feeder_settings(
    grams: float = Query(..., gt=1, le=10000)
):

    import feeder_session as fs
    with fs.LOCK, feeder_calibration_lock:

        feeder_calibration["grams"] = grams
        feeder_calibration["seconds"] = DEFAULT_FEEDER_SECONDS

        save_feeder_calibration()

        import feeder_session as fs
        fs.invalidate("Local feeder output changed")

    logger.info(
        "Feeder calibration changed: %.1f g / %.0f s",
        grams,
        DEFAULT_FEEDER_SECONDS
    )

    return get_feeder_settings()


# ============================================================
# API: SILO SETTINGS
# ============================================================

@app.get("/api/v1/settings/silo")
def get_silo_settings_api():

    return JSONResponse(
        content=get_silo_settings(),
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/v1/silo/forecast")
def get_silo_forecast_api():

    try:
        snapshot = silo_forecast_cache.get(
            _build_silo_forecast_snapshot
        )
    except Exception:
        logger.exception("Silo forecast snapshot failed")
        raise HTTPException(
            status_code=503,
            detail="Silo forecast temporarily unavailable",
        )

    return JSONResponse(
        content=snapshot,
        headers={"Cache-Control": "no-store"},
    )


def _save_documented_silo_refill_level(level_kg, recorded_at=None):
    """Persist a verified refill level, preserving settings if logging fails."""
    level = float(level_kg)
    if not math.isfinite(level) or not 0 <= level < 10000:
        raise HTTPException(status_code=400, detail="Invalid refill level")
    recorded_at = recorded_at or utc_now()
    with silo_settings_lock:
        previous = copy.deepcopy(silo_settings)
        silo_settings["last_refill_at"] = recorded_at.isoformat()
        silo_settings["last_refill_level_kg"] = level
        silo_settings["last_refill_source"] = "operator_confirmed"
        try:
            save_silo_settings()
            db.add_activity(
                "SILO",
                "Documented pellet refill",
                f"Operator confirmed refill; content set to {level:.1f} kg",
                payload=recorded_at.isoformat(),
                response="OK",
            )
        except Exception as exc:
            silo_settings.clear()
            silo_settings.update(previous)
            try:
                save_silo_settings()
            except Exception:
                logger.exception("Could not restore silo settings after refill log failure")
            logger.exception("Could not document silo refill")
            raise HTTPException(status_code=503, detail="Could not save the documented refill") from exc
    silo_forecast_cache.invalidate()
    return get_silo_settings()


@app.post("/api/v1/settings/silo/refill")
def record_documented_silo_refill(
    confirmed: bool = Query(False),
):
    if not confirmed:
        raise HTTPException(
            status_code=400,
            detail="Explicit operator confirmation is required",
        )

    recorded_at = utc_now()
    with state_lock:
        live = copy.deepcopy(live_data)

    values = live.get("values") or {}
    try:
        current_kg = float(values.get("magazine_content"))
        live_dt = as_utc(live.get("timestamp"))
        age_seconds = (recorded_at - live_dt).total_seconds()
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=503,
            detail="Current silo content is unavailable",
        )

    if (
        not live.get("connected")
        or not 0 <= current_kg < 10000
        or not -30 <= age_seconds <= 120
    ):
        raise HTTPException(
            status_code=503,
            detail="A fresh connected silo reading is required",
        )

    saved = _save_documented_silo_refill_level(current_kg, recorded_at)
    return JSONResponse(
        content=saved,
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/v1/settings/silo")
def set_silo_settings(
    capacity_kg: float = Query(..., gt=1, le=5000),
    low_pellet_alarm_enabled: bool = Query(False),
    low_pellet_alarm_kg: float = Query(
        DEFAULT_LOW_PELLET_ALARM_KG,
        gt=0,
        le=5000
    )
):

    with silo_settings_lock:

        silo_settings["capacity_kg"] = capacity_kg

        silo_settings[
            "low_pellet_alarm_enabled"
        ] = bool(
            low_pellet_alarm_enabled
        )

        silo_settings[
            "low_pellet_alarm_kg"
        ] = float(
            low_pellet_alarm_kg
        )

        save_silo_settings()

    logger.info(
        "Silo settings changed: capacity=%.1f kg, "
        "low alarm=%s at %.1f kg",
        capacity_kg,
        low_pellet_alarm_enabled,
        low_pellet_alarm_kg
    )

    # Re-evaluate immediately after settings change.
    with state_lock:
        current_values = dict(
            live_data.get("values", {})
        )

    if current_values:
        evaluate_low_pellet_alarm(
            current_values
        )

    return get_silo_settings()




# ============================================================
# API: CLEANING
# ============================================================

@app.get("/api/v1/settings/cleaning")
def get_cleaning_settings_api():

    return cleaning_snapshot(get_cleaning_settings(), datetime.now(get_timezone()))


@app.post("/api/v1/settings/cleaning")
def set_cleaning_interval(
    interval_days: int = Query(..., ge=1, le=3650)
):

    with cleaning_settings_lock:

        cleaning_settings["interval_days"] = interval_days

        save_cleaning_settings()

    logger.info(
        "Cleaning interval changed: %d days",
        interval_days
    )

    return get_cleaning_settings()


@app.post("/api/v1/cleaning")
def register_cleaning(target: str = Query("grate", pattern="^(boiler|grate|both)$")):
    global cleaning_settings
    with cleaning_settings_lock:
        previous = cleaning_settings
        try:
            cleaning_settings = record_cleaning(previous, target, datetime.now(timezone.utc))
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error))
        try:
            save_cleaning_settings()
        except Exception:
            cleaning_settings = previous
            raise
        result = copy.deepcopy(cleaning_settings)
    logger.info("Cleaning registered: %s", target)
    return result


@app.get("/api/v1/cleaning/analysis")
def get_cleaning_analysis_api():
    snapshot = get_cleaning_settings()
    try:
        analysis = cleaning_analyzer.evaluate(snapshot, datetime.now(timezone.utc))
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        logger.exception("Cleaning history analysis unavailable")
        raise HTTPException(status_code=503, detail="Cleaning analysis temporarily unavailable")
    references = analysis.pop("references", {})
    with state_lock:
        live = copy.deepcopy(live_data)
    # Safety is evaluated on every request, even with cached statistics.
    reference = references.get("grate") or snapshot["components"]["grate"].get("reference")
    analysis["chute_warning"] = chute_safety(live, reference)
    # Never attach an older calculation to a newly registered cleaning cycle.
    with cleaning_settings_lock:
        if any(cleaning_settings["components"][name].get("last_cleaning") !=
               snapshot["components"][name].get("last_cleaning") for name in ("boiler", "grate")):
            raise HTTPException(status_code=409, detail="Cleaning changed during analysis; retry")
        previous = copy.deepcopy(cleaning_settings)
        changed = False
        for name, reference in references.items():
            component = cleaning_settings["components"][name]
            if (component.get("last_cleaning") == snapshot["components"][name].get("last_cleaning")
                    and component.get("reference") is None):
                component["reference"] = reference
                changed = True
        for name, result in analysis["components"].items():
            if name in cleaning_settings["components"]:
                changed |= retain_cycle_index(cleaning_settings["components"][name], result,
                                              blocked=(name == "grate" and bool(analysis["chute_warning"])))
        if changed:
            try:
                save_cleaning_settings()
            except Exception:
                cleaning_settings.clear()
                cleaning_settings.update(previous)
                logger.exception("Could not persist cleaning reference/index")
                raise HTTPException(status_code=503, detail="Could not save cleaning reference/index")
    if analysis["chute_warning"]:
        analysis["components"]["grate"].update(
            status="check", percent=None, forecast=None,
            reason=analysis["chute_warning"]["message"])
    analysis["history"] = snapshot["history"]
    # Recompute outside the predictor cache, including during calibration.
    return cleaning_snapshot(analysis, datetime.now(get_timezone()))


# ============================================================
# API: CONTROLLER SETTINGS / COMMANDS
# ============================================================

# Parameters that are deliberately exposed for editing in
# Woody Monitor. The actual protocol metadata (address,
# decimals, min/max and version support) comes directly from
# the active Scotteprotocol database.
#
# Measurements and counters are therefore never made writable
# merely because they exist in /api/v1/live.

CONTROLLER_SETTING_GROUPS = {
    "Temperatures": [
        "boiler_temp_set",
        "boiler_temp_min",
        "boiler_temp_diff_down",
        "boiler_temp_diff_up",
        "hotwater_temp_set",
        "hotwater_temp_diff",
        "chute_temp_max",
    ],

    "Power": [
        "min_power",
        "max_power",
        "regulator_P",
        "regulator_I",
        "regulator_D",
    ],

    "Feeder": [
        "feeder_low",
        "feeder_high",
        "feed_per_minute",
        "feeder_capacity",
        "feeder_capacity_min",
        "feeder_capacity_max",
        "magazine_content",
    ],

    "Blower": [
        "blower_low",
        "blower_mid",
        "blower_high",
        "blower_cleaning",
        "blower_off_time",
        "blower_corr_low",
        "blower_corr_mid",
        "blower_corr_high",
    ],

    "Oxygen": [
        "oxygen_regulation",
        "oxygen_low",
        "oxygen_mid",
        "oxygen_high",
        "oxygen_gain",
        "oxygen_corr_10",
        "oxygen_corr_50",
        "oxygen_corr_100",
        "oxygen_corr_interval",
        "oxygen_regulation_P",
        "oxygen_regulation_D",
    ],

    "Cleaning": [
        "cleaning_interval",
        "cleaning_time",
        "comp_clean_interval",
        "comp_clean_time",
        "comp_clean_blower",
        "comp_clean_wait",
    ],

    "Timers": [
        "time_minutes",
        "timer_heating_period",
        "timer_heating_start_1",
        "timer_heating_start_2",
        "timer_heating_start_3",
        "timer_heating_start_4",
        "timer_hotwater_period",
        "timer_hotwater_start_1",
        "timer_hotwater_start_2",
        "timer_hotwater_start_3",
    ],

    "System": [
        "autocalculation",
        "light_required",
        "language",
    ],
}


def controller_setting_metadata():

    global burner

    if burner is None:
        raise HTTPException(
            status_code=503,
            detail="Controller not connected"
        )

    database = burner.getDataBase()

    result = []

    for group, names in CONTROLLER_SETTING_GROUPS.items():

        for name in names:

            dataparam = database.get(name)

            if dataparam is None:
                continue

            # Writable PellMon parameters have an address and
            # a readable frame. Commands are deliberately
            # excluded from the settings page.
            if not hasattr(dataparam, "address"):
                continue

            if not hasattr(dataparam, "frame"):
                continue

            try:
                value = burner.getItem(name)
            except Exception:
                with state_lock:
                    value = live_data["values"].get(name)

            decimals = getattr(dataparam, "decimals", 0)

            if decimals > 0:
                step = 1 / (10 ** decimals)
            else:
                step = 1

            result.append({
                "id": name,
                "name": name.replace("_", " ").title(),
                "group": group,
                "value": value,
                "min": dataparam.min,
                "max": dataparam.max,
                "decimals": decimals,
                "step": step,
            })

    return result



@app.get("/api/v1/log")
def get_activity_log(limit: int = 500):

    limit = max(1, min(int(limit), 2000))

    return {
        "entries": db.get_activity(limit)
    }



@app.post("/api/v1/log")
def add_activity_log(
    type: str = Query(...),
    event: str = Query(...),
    details: str = Query(None)
):

    db.add_activity(
        type,
        event,
        details
    )

    return {"ok": True}


@app.delete("/api/v1/log")
def clear_activity_log():

    db.clear_activity()

    db.add_activity(
        "SYSTEM",
        "Log cleared",
        "Activity log cleared by user"
    )

    return {"ok": True}


@app.get("/api/v1/controller/settings")
def get_controller_settings():

    return {
        "settings": controller_setting_metadata()
    }


def _set_controller_setting_impl(
    parameter: str,
    value: str = Query(...),
    refill_intent: bool = False,
):

    global burner

    if burner is None:
        raise HTTPException(
            status_code=503,
            detail="Controller not connected"
        )

    allowed = {
        item
        for names in CONTROLLER_SETTING_GROUPS.values()
        for item in names
    }

    if parameter not in allowed:
        raise HTTPException(
            status_code=404,
            detail="Unknown or read-only controller setting"
        )

    database = burner.getDataBase()
    dataparam = database.get(parameter)

    # Read current value before writing so the log can show
    # old value -> requested value.
    old_controller_value = None

    try:
        old_controller_value = burner.getItem(parameter)
    except Exception:
        pass

    refill_request_timestamp = (
        utc_now().isoformat()
        if parameter == "magazine_content" and refill_intent
        else None
    )

    if (
        dataparam is None
        or not hasattr(dataparam, "address")
        or not hasattr(dataparam, "frame")
    ):
        raise HTTPException(
            status_code=400,
            detail="Parameter is not writable on this controller"
        )

    try:
        response = send_controller_write(
            parameter,
            value
        )
    except Exception as exc:
        logger.exception(
            "Controller setting write failed: %s",
            parameter
        )

        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )

    if str(response) != "OK":
        raise HTTPException(
            status_code=400,
            detail=str(response)
        )

    if parameter in ("magazine_content", "feeder_capacity"):
        import feeder_session as fs
        fs.invalidate("Controller setting changed: " + parameter)

    # PellMon getItem() knows that this parameter has just
    # been written and forces a fresh controller read.
    try:
        readback = burner.getItem(parameter)
    except Exception as exc:
        logger.warning(
            "Controller setting written but readback failed: %s: %s",
            parameter,
            exc
        )
        readback = None

    logger.info(
        "Controller setting changed: %s = %s (readback=%s)",
        parameter,
        value,
        readback
    )

    refill_recorded = False
    refill_pending = False
    refill_error = None
    if parameter == "magazine_content" and refill_intent:
        try:
            old_level = float(old_controller_value)
            requested_level = float(value)
        except (TypeError, ValueError):
            old_level = requested_level = None
        request_payload = {
            "intent": "refill",
            "request_timestamp": refill_request_timestamp,
            "old_kg": old_level,
            "requested_kg": requested_level,
        }
        db.add_activity(
            "SILO",
            "Refill requested",
            "Explicit refill request; awaiting stable controller confirmation",
            payload=json.dumps(request_payload, sort_keys=True),
            response="PENDING",
        )
        confirmed_level = verified_refill_level(value, readback)
        if confirmed_level is not None:
            try:
                _save_documented_silo_refill_level(confirmed_level)
                refill_recorded = True
            except HTTPException as exc:
                refill_error = exc.detail
                logger.error("Silo refill content saved but refill record failed: %s", exc.detail)
        else:
            refill_pending = True
            refill_error = "Controller read-back did not yet confirm the requested content"

    db.add_activity(
        "SETTING",
        parameter,
        f"Old: {old_controller_value} -> New: {value} | Read-back: {readback}",
        # Human-readable serial frame sent to controller.
        # Example: E010160C
        payload=getattr(
            burner,
            "last_write_payload",
            None
        ),
        response=(
            "OK"
            if str(
                getattr(
                    burner,
                    "last_write_response",
                    ""
                ) or str(response)
            ).startswith("OK")
            else (
                getattr(
                    burner,
                    "last_write_response",
                    None
                ) or str(response)
            )
        )
    )

    return {
        "ok": True,
        "parameter": parameter,
        "requested": value,
        "value": readback,
        "refill_recorded": refill_recorded,
        "refill_pending": refill_pending,
        "refill_error": refill_error,
    }


@app.post("/api/v1/controller/settings/{parameter}")
def set_controller_setting(
    parameter: str,
    value: str = Query(...),
    refill: bool = Query(False),
):
    import feeder_session as fs
    if parameter in ("magazine_content", "feeder_capacity"):
        with fs.LOCK:
            return _set_controller_setting_impl(parameter, value, refill_intent=refill)
    return _set_controller_setting_impl(parameter, value, refill_intent=refill)


def controller_state_snapshot():
    with state_lock:
        return copy.deepcopy(live_data)


def send_controller_write(parameter, value, automatic=False):
    if parameter not in ("burner_on", "burner_off"):
        return burner.setItem(parameter, value)
    action = "start" if parameter == "burner_on" else "stop"
    response = burner_command_guard.execute(
        action, lambda: burner.setItem(parameter, value), controller_state_snapshot(),
        manual_stop=not automatic and action == "stop",
    )
    if isinstance(response, CommandOutcomeUnknown):
        logger.warning("Burner %s outcome unknown: %s", action, response)
        try:
            db.add_activity("BURNER", "Command outcome unknown", action.upper() + ": " + str(response), response="UNKNOWN")
        except Exception:
            logger.exception("Could not log unknown burner command")
    return response


@app.get("/api/v1/controller/command-status")
def get_burner_command_status():
    return burner_command_guard.status(controller_state_snapshot())


@app.post("/api/v1/controller/command-status/review")
def review_burner_command_status():
    # Review must use physical reads, never an aggregate dashboard timestamp.
    if burner is None:
        raise HTTPException(status_code=503, detail="Controller not connected; command remains blocked")
    try:
        values = {name: burner.getItem(name, force=True) for name in ("mode", "alarm")}
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Controller status verification failed; command remains blocked: " + str(exc))
    verified = {"connected": True, "timestamp": datetime.now(timezone.utc).isoformat(),
                "values": values, "errors": {}}
    previous = burner_command_guard.status(verified)
    if not previous["can_review"]:
        raise HTTPException(status_code=409, detail="Fresh controller mode is not safe to classify; command remains blocked")
    db.add_activity("BURNER", "Manual command review requested",
                    json.dumps({"pending": previous["pending"], "verified": verified}), response="VERIFIED")
    try:
        status = burner_command_guard.review(verified)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    with heating_runtime.lock:
        heating_runtime.last_request = None
    db.add_activity("BURNER", "Command status reviewed", "Automatic control may reevaluate the fresh burner state")
    return status


@app.post("/api/v1/controller/burner/{action}")
def controller_burner_command(action: str):

    global burner

    if burner is None:
        raise HTTPException(
            status_code=503,
            detail="Controller not connected"
        )

    commands = {
        "start": "burner_on",
        "stop": "burner_off",
    }

    command = commands.get(action.lower())

    if command is None:
        raise HTTPException(
            status_code=400,
            detail="Action must be start or stop"
        )

    database = burner.getDataBase()

    if command not in database:
        raise HTTPException(
            status_code=400,
            detail="Command not supported by this controller"
        )

    try:
        response = send_controller_write(
            command,
            "0"
        )
    except Exception as exc:

        logger.exception(
            "Burner command failed: %s",
            command
        )

        raise HTTPException(
            status_code=500,
            detail=str(exc)
        )

    if isinstance(response, CommandOutcomeUnknown):
        raise HTTPException(status_code=504, detail="Command outcome unknown; check burner state before retrying: " + str(response))
    if isinstance(response, CommandNotSent):
        raise HTTPException(status_code=409, detail=str(response))
    if str(response) != "OK":
        raise HTTPException(
            status_code=400,
            detail=str(response)
        )

    logger.info(
        "Burner command sent: %s",
        command
    )

    db.add_activity(
        "BURNER",
        (
            "Burner started"
            if action.lower() == "start"
            else "Burner stopped"
        ),
        "Manual command from Woody Monitor",
        payload=getattr(
            burner,
            "last_write_payload_hex",
            None
        ),
        response=getattr(
            burner,
            "last_write_response",
            None
        ) or str(response)
    )

    return {
        "ok": True,
        "action": action.lower(),
        "command": command,
        "command_accepted": True,
        "command_status": burner_command_guard.status(controller_state_snapshot()),
        "message": "Command accepted; actual controller mode determines ignition and operation",
    }



# ============================================================
# ADVANCED TIMER ENGINE
# ============================================================

advanced_timer_thread_started = False


def advanced_timer_burner_is_running():
    with state_lock:
        snapshot = copy.deepcopy(live_data)
    if not fresh_snapshot(snapshot, datetime.now(timezone.utc)):
        return None
    mode = str(snapshot.get("values", {}).get("mode", "")).strip().lower()
    if not mode:
        return None
    return mode not in {"stopped", "shut off", "summer stop"}


def advanced_timer_action_reason(action, decision=None):
    if decision is None:
        decision = get_heating_decision()
    state = "ON" if decision.get("final_on") else "OFF"
    return "%s; requested %s; source=%s" % (
        decision.get("reason", "Advanced Timer"), state, decision.get("source", "unknown")
    )


def execute_advanced_timer_action(action, expected_signature=None, decision=None):

    global burner

    with advanced_timer_lock:
        test_mode = bool(
            advanced_timer_settings.get(
                "test_mode",
                True
            )
        )

    if expected_signature is not None:
        if heating_configuration_signature() != expected_signature:
            return False

    commands = {
        "start": "burner_on",
        "stop": "burner_off"
    }

    command = commands.get(
        str(action).lower()
    )

    if command is None:
        return False

    if test_mode:

        logger.info(
            "TEST MODE: Advanced timer would send: %s",
            command
        )

        db.add_activity(
            "TEST",
            "Advanced Timer Test Mode",
            f"Would send: {command}"
        )

        return True

    if burner is None:
        logger.warning(
            "Advanced timer: controller not connected"
        )
        return False

    try:

        database = burner.getDataBase()

        if command not in database:
            logger.warning(
                "Advanced timer: command not supported: %s",
                command
            )
            return False

        # Final network fail-safe immediately before the
        # physical controller write.
        #
        # Automatic START/STOP commands are blocked while the
        # network is unavailable and for 60 seconds after the
        # connection has returned.
        network_ready, network_reason = (
            automatic_command_network_ready()
        )

        if not network_ready:

            logger.warning(
                "Advanced timer command blocked: %s (%s)",
                command,
                network_reason
            )

            db.add_activity(
                "NETWORK",
                "Automatic burner command blocked",
                f"{command}: {network_reason}",
                response="BLOCKED"
            )

            return False

        if expected_signature is not None:
            if heating_configuration_signature() != expected_signature:
                return False

        response = send_controller_write(
            command,
            "0",
            automatic=True
        )

        if str(response) != "OK":

            logger.warning(
                "Advanced timer command rejected: %s -> %s",
                command,
                response
            )

            return False

        logger.info(
            "Advanced timer sent: %s",
            command
        )

        try:
            reason = advanced_timer_action_reason(action, decision)
    
            db.add_activity(
                "BURNER",
                (
                    "Burner started"
                    if str(action).lower() == "start"
                    else "Burner stopped"
                ),
                reason,
                payload=getattr(
                    burner,
                    "last_write_payload_hex",
                    None
                ),
                response=getattr(
                    burner,
                    "last_write_response",
                    None
                ) or str(response)
            )
        except Exception:
            logger.exception("Burner command accepted, but activity logging failed; command will not be repeated")

        return True

    except Exception:

        logger.exception(
            "Advanced timer command failed: %s",
            command
        )

        return False


burner_command_guard = BurnerCommandGuard(BASE_DIR / "data" / "burner_command_state.json")

heating_runtime = HeatingRuntime(BASE_DIR / "data" / "heating_control_state.json")


def heating_configuration_signature():
    timer = get_advanced_timer_settings()
    for key in ("last_slot", "last_action", "active_plan_name"):
        timer.pop(key, None)
    with weather_compensation_lock:
        weather = copy.deepcopy(weather_compensation_settings)
    return json.dumps([timer, weather, get_timezone_name()], sort_keys=True)


def compute_heating_decision(now):
    timer = get_advanced_timer_settings()
    with weather_compensation_lock:
        weather_enabled = weather_compensation_settings["enabled"]
    direct = timer.get("auto_timer_enabled") and timer.get("auto_timer_mode") == "live"
    weather = calculate_weather_compensation(now=now) if weather_enabled and not direct else {"enabled": weather_enabled}

    if weather_enabled and not direct and not weather.get("preview_mode", True):
        with weather_compensation_lock:
            config = json.dumps(
                {
                    "curves": weather_compensation_settings["curves"],
                    "summer_stop_temp": weather_compensation_settings["summer_stop_temp"],
                },
                sort_keys=True,
            )

        config_id = hashlib.sha256(config.encode()).hexdigest()
        memory_path = BASE_DIR / "data" / "weather_last_valid.json"

        if weather.get("available"):
            selection = {
                "version": 1,
                "configuration": config_id,
                "saved_at": now.isoformat(),
                "active_curve": weather.get("active_curve"),
                "active_before_minutes": weather.get("active_before_minutes", 0),
                "active_after_minutes": weather.get("active_after_minutes", 0),
                "full_day": weather.get("full_day", False),
                "summer_stop_active": bool(weather.get("summer_stop_active")),
            }
            try:
                save_selection(memory_path, selection)
            except (OSError, ValueError, TypeError):
                logger.exception("Cannot save last valid weather curve")
                # Continue using the current valid weather calculation.
        else:
            selection = load_selection(memory_path, config_id)
            if selection is not None:
                weather.update(selection)
                weather["available"] = False
                weather["using_last_valid_curve"] = True

    signal = get_auto_timer_call() if direct else {}
    decision = base_decision(timer, weather, signal, now, get_timezone_name(), advanced_timer_burner_is_running())
    if timer_configuration_error:
        decision.update(final_on=None, blocked_reason="Invalid timer configuration", configuration_error=timer_configuration_error)
    decision = heating_runtime.evaluate(decision, timer, now, time.monotonic())
    decision["requested_before_command_guard"] = decision["final_on"]
    command_status = burner_command_guard.status(controller_state_snapshot(), now, reconcile=True)
    decision["command_status"] = command_status
    if command_status["blocked"]:
        decision.update(final_on=None, blocked_reason=command_status["reason"])
    if decision['source'] == 'weather-unavailable-hold':
        decision['next_transition'] = None
    elif timer['enabled'] and not direct and decision['source'] != 'summer-stop':
        use_weather = decision['weather_enabled'] and (decision['weather_available'] or decision.get('using_last_valid_curve')) and not decision['weather_preview']
        with heating_runtime.lock:
            excluded = copy.deepcopy(heating_runtime.state['finished_periods']) if use_weather else []
        decision['next_transition'] = next_transition(
            now, timer['schedule'], get_timezone_name(),
            decision['weather_before_minutes'] if use_weather else 0,
            decision['weather_after_minutes'] if use_weather else 0,
            decision['weather_full_day'] if use_weather else False,
            excluded,
        )
    return decision


def get_heating_decision():
    signature = heating_configuration_signature()
    with heating_runtime.lock:
        cached = copy.deepcopy(heating_runtime.last_decision)
    if cached and cached.get("configuration_signature") == signature:
        age = (datetime.now(timezone.utc) - utc_stamp(cached["evaluated_at"])).total_seconds()
        if age <= 15:
            cached.pop("configuration_signature", None)
            return cached
    # GET does not advance debounce, curve selection or durable period state.
    timer = get_advanced_timer_settings()
    decision = base_decision(timer, {}, {}, local_now(), get_timezone_name(), advanced_timer_burner_is_running())
    decision.update(final_on=None, blocked_reason="Awaiting current engine evaluation", evaluation_pending=True)
    return decision


def advanced_timer_loop():
    global advanced_timer_thread_started
    if advanced_timer_thread_started:
        return
    advanced_timer_thread_started = True
    last_check = None
    logger.info("Advanced timer engine started with durable periods and Heat Call protection")
    while True:
        try:
            now = local_now()
            refresh_auto_timer_history(now)
            signature = heating_configuration_signature()
            check = (int(now.timestamp() // 5), signature)
            if check == last_check:
                time.sleep(1)
                continue
            last_check = check
            decision = compute_heating_decision(now)
            decision["configuration_signature"] = signature
            desired = decision["final_on"]
            running = decision["running"]
            success = True
            commanded = False
            if desired is not None and decision["enabled"]:
                changed = heating_runtime.last_request is None or heating_runtime.last_request != desired
                commanded = changed and desired != running
                # Always establish durable state, including when no command is
                # needed because the burner already matches the requested state.
                if heating_configuration_signature() != signature:
                    decision.update(final_on=None, blocked_reason="Configuration changed; awaiting reevaluation")
                    success = False
                elif not heating_runtime.before_command(decision, now):
                    decision.update(final_on=None, blocked_reason=heating_runtime.storage_error)
                    success = False
                elif commanded:
                    action = "start" if desired else "stop"
                    success = execute_advanced_timer_action(action, expected_signature=signature, decision=decision)
                    if success:
                        # Controller acceptance is acknowledged before optional
                        # activity/status persistence, preventing duplicate writes.
                        heating_runtime.acknowledge(decision, True, now, True)
                        try:
                            with advanced_timer_lock:
                                advanced_timer_settings["last_slot"] = now.isoformat()
                                advanced_timer_settings["last_action"] = action
                                save_advanced_timer_settings()
                        except OSError:
                            logger.exception("Command accepted; could not save timer status")
                    else:
                        decision["blocked_reason"] = "Command not accepted or network safeguard blocked it"
                if not commanded or not success:
                    heating_runtime.acknowledge(decision, success, now, commanded)
            decision["command_sent"] = bool(commanded and success)
            with heating_runtime.lock:
                heating_runtime.last_decision = copy.deepcopy(decision)
        except Exception:
            logger.exception("Advanced timer loop error")
        time.sleep(1)


# ============================================================
# WEATHER COMPENSATION
# ============================================================

WEATHER_COMPENSATION_FILE = str(
    BASE_DIR / "data" / "weather_compensation.json"
)

weather_compensation_lock = threading.Lock()

# Remember the last effective Weather Compensation selection.
# This is intentionally runtime-only:
# after a Woody Monitor restart the current curve becomes the
# baseline and is not falsely logged as a curve change.
_weather_curve_log_lock = threading.Lock()
_weather_curve_log_initialized = False
_weather_curve_last_selection = None

# Weather Compensation hysteresis.
#
# Prevents small changes in the calculated outdoor temperature
# from continuously switching between neighbouring curves.
#
# Example around the 8 C Curve 1 / Curve 2 boundary:
#   Curve 1 -> Curve 2 only at <= 7.5 C
#   Curve 2 -> Curve 1 only at >= 8.5 C
#
# Summer Stop uses the same hysteresis around its threshold.
WEATHER_CURVE_HYSTERESIS_C = 0.3

_weather_curve_state_lock = threading.Lock()
_weather_curve_runtime_selection = None
_weather_summer_stop_runtime = None


def weather_curve_display_name(curve_number):
    """
    Human-readable Weather Compensation curve name.

    Curve 6 is the Non-Stop heating range.
    """

    if curve_number == 6:
        return "Non-Stop"

    if curve_number is None:
        return "No active curve"

    return f"Curve {curve_number}"


def log_weather_curve_selection(
    active_curve,
    summer_stop_active=False
):
    """
    Add an Activity Log entry only when the effective heating
    curve actually changes.

    Repeated API/UI reads of Weather Compensation therefore
    never create duplicate log entries.
    """

    global _weather_curve_log_initialized
    global _weather_curve_last_selection

    if summer_stop_active:
        selection = "Summer Stop"
    else:
        selection = weather_curve_display_name(
            active_curve
        )

    with _weather_curve_log_lock:

        if not _weather_curve_log_initialized:

            _weather_curve_last_selection = selection
            _weather_curve_log_initialized = True

            return

        previous = _weather_curve_last_selection

        if previous == selection:
            return

        _weather_curve_last_selection = selection

    db.add_activity(
        "SETTING",
        "Heating curve changed",
        f"{previous} -> {selection}"
    )

    logger.info(
        "Weather Compensation curve changed: %s -> %s",
        previous,
        selection
    )


def default_weather_curves():

    return [
        {
            "to_temp": 12.0,
            "before_minutes": 0,
            "after_minutes": 0,
            "full_day": False
        },
        {
            "to_temp": 8.0,
            "before_minutes": 0,
            "after_minutes": 30,
            "full_day": False
        },
        {
            "to_temp": 7.0,
            "before_minutes": 0,
            "after_minutes": 60,
            "full_day": False
        },
        {
            "to_temp": 6.0,
            "before_minutes": 0,
            "after_minutes": 90,
            "full_day": False
        },
        {
            "to_temp": 5.0,
            "before_minutes": 0,
            "after_minutes": 120,
            "full_day": False
        },
        {
            "to_temp": 5.0,
            "before_minutes": 0,
            "after_minutes": 0,
            "full_day": True
        }
    ]

weather_compensation_settings = {
    "enabled": False,

    # Weather control starts safely in preview.
    # Advanced Timer still controls the burner until
    # preview_mode is explicitly disabled.
    "preview_mode": True,

    "history_hours": 6.0,

    # Current outdoor temperature and 6-hour average
    # have equal weight.
    "history_weight": 0.50,

    # Summer Stop has priority over all weather curves.
    # It uses the same calculated Weather temperature.
    "summer_stop_temp": 18.0,

    "curves": default_weather_curves()
}


def validate_weather_curves(curves):

    if (
        not isinstance(curves, list)
        or len(curves) != 6
    ):
        return False

    parsed = []

    try:

        for index, curve in enumerate(curves):

            threshold = finite_temperature(curve["to_temp"])
            if threshold is None:
                return False
            if "full_day" in curve and type(curve["full_day"]) is not bool:
                return False

            legacy = int(
                curve.get(
                    "extension_minutes",
                    0
                )
            )

            before_minutes = int(
                curve.get(
                    "before_minutes",
                    legacy
                )
            )

            after_minutes = int(
                curve.get(
                    "after_minutes",
                    legacy
                )
            )

            full_day = bool(
                curve.get(
                    "full_day",
                    index == 5
                )
            )

            if not 0 <= before_minutes <= 720:
                return False

            if not 0 <= after_minutes <= 720:
                return False

            if index == 5:

                full_day = True
                before_minutes = 0
                after_minutes = 0

            parsed.append({
                "to_temp": threshold,
                "before_minutes": before_minutes,
                "after_minutes": after_minutes,
                "full_day": full_day
            })

    except Exception:
        return False

    # Curve 5's lower bound is derived from Non-stop (Curve 6).
    # Normalize legacy files and stale API clients without changing Curve 6.
    parsed[4]["to_temp"] = parsed[5]["to_temp"]

    thresholds = [
        curve["to_temp"]
        for curve in parsed
    ]

    if not all(
        thresholds[index] >
        thresholds[index + 1]
        for index in range(4)
    ):
        return False

    return parsed



weather_configuration_error = None


def load_weather_compensation_settings():
    global weather_configuration_error
    try:
        path = Path(WEATHER_COMPENSATION_FILE)
        if not path.exists():
            return
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("Weather configuration must be an object")
        for key, default in (("enabled", False), ("preview_mode", True)):
            if type(data.get(key, default)) is not bool:
                raise ValueError("Invalid weather boolean: " + key)
        curves = data.get("curves")
        if isinstance(curves, list) and len(curves) == 5:
            from weather_curve_migration import migrate_curves
            curves = migrate_curves(curves)
        parsed = validate_weather_curves(curves)
        summer = finite_temperature(data.get("summer_stop_temp", 18))
        if not parsed or summer is None or summer <= parsed[0]["to_temp"]:
            raise ValueError("Invalid weather curves or Summer Stop temperature")
        weather_configuration_error = None
        with weather_compensation_lock:
            weather_compensation_settings.update(
                enabled=data.get("enabled", False), preview_mode=data.get("preview_mode", True),
                curves=parsed, summer_stop_temp=summer, history_hours=6.0, history_weight=0.5,
            )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        with weather_compensation_lock:
            weather_compensation_settings.update(enabled=False, preview_mode=True)
        weather_configuration_error = str(exc)
        logger.error("Invalid weather configuration; live weather control disabled: %s", exc)


def save_weather_compensation_settings():

    # All callers hold weather_compensation_lock.
    curves = weather_compensation_settings["curves"]
    curves[4]["to_temp"] = curves[5]["to_temp"]

    path = Path(
        WEATHER_COMPENSATION_FILE
    )

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temporary = path.with_suffix(
        ".tmp"
    )

    with temporary.open("w") as f:

        json.dump(
            weather_compensation_settings,
            f,
            indent=2
        )

    temporary.replace(path)


def get_weather_temperature_data():
    now = datetime.now(timezone.utc)
    rows = db.get_history(["outside_temp"], (now - timedelta(hours=6)).isoformat(), now.isoformat(), bucket_seconds=900)
    samples = []
    latest = None
    for row in rows:
        value = finite_temperature(row.get("value"))
        try:
            stamp = utc_stamp(row.get("timestamp"))
        except (ValueError, TypeError):
            continue
        if value is not None and -5 <= (now - stamp).total_seconds() <= 6 * 3600:
            samples.append((stamp, value))
            latest = max(latest, stamp) if latest else stamp
    average, coverage_seconds, sample_count = time_weighted_temperature(
        samples, now, window_seconds=6 * 3600, max_gap_seconds=900
    )
    with state_lock:
        snapshot = copy.deepcopy(live_data)
    current = finite_temperature(snapshot.get("values", {}).get("outside_temp")) if fresh_snapshot(snapshot, now) else None
    # Historical data may inform the average but never replace a fresh live sensor.
    if not samples or latest is None or (now - latest).total_seconds() > 900:
        average = None
    coverage_minutes = round(coverage_seconds / 60.0, 1)
    if current is None:
        return None, None, sample_count, coverage_minutes
    return current, average, sample_count, coverage_minutes


def weather_control_temperature(current_temp, average_temp, history_coverage_minutes=360):
    current_temp = finite_temperature(current_temp)
    average_temp = finite_temperature(average_temp)
    if current_temp is None:
        return None
    if average_temp is None:
        return current_temp
    try:
        coverage = max(0.0, min(float(history_coverage_minutes), 360.0))
    except (TypeError, ValueError):
        coverage = 0.0
    history_weight = 0.5 * coverage / 360.0
    return current_temp * (1.0 - history_weight) + average_temp * history_weight



WEATHER_CURVE_DELAY_SECONDS = 600
WEATHER_CURVE_FAST_CHANGE_C = 1.0

_weather_curve_pending = None
_weather_curve_pending_since = None


def weather_curve_pending_status():
    """Read pending curve and remaining stabilization time."""
    import time
    import math

    with _weather_curve_state_lock:
        pending = _weather_curve_pending
        since = _weather_curve_pending_since

        if pending is None or since is None:
            return None, None

        remaining = max(
            0,
            math.ceil(
                WEATHER_CURVE_DELAY_SECONDS -
                (time.monotonic() - since)
            )
        )

        return pending, remaining


def weather_active_curve(effective_temp, curves, update_state=True):
    import time

    global _weather_curve_runtime_selection
    global _weather_curve_pending
    global _weather_curve_pending_since

    if effective_temp is None or not curves:
        return None

    temp = float(effective_temp)
    now = time.monotonic()

    # Boundaries between adjacent curves.
    # Non-stop begins at its configured temperature.
    # Curve 5 covers the complete interval down to Non-stop.
    if len(curves) == 6:
        boundaries = [
            float(c["to_temp"])
            for c in curves[:4]
        ] + [float(curves[5]["to_temp"])]
    else:
        boundaries = [
            float(c["to_temp"])
            for c in curves[:-1]
        ]

    candidate = 1 + sum(
        temp <= boundary
        for boundary in boundaries
    )

    with _weather_curve_state_lock:
        previous = _weather_curve_runtime_selection
        if not update_state:
            return previous if previous is not None and 1 <= previous <= len(curves) else candidate

        if previous is None or not 1 <= previous <= len(curves):
            _weather_curve_runtime_selection = candidate
            _weather_curve_pending = None
            _weather_curve_pending_since = None
            return candidate

        if candidate == previous:
            _weather_curve_pending = None
            _weather_curve_pending_since = None
            return previous

        # Boundary immediately adjacent to active curve.
        if candidate > previous:
            boundary = boundaries[previous - 1]
            distance = boundary - temp
        else:
            boundary = boundaries[previous - 2]
            distance = temp - boundary

        # Immediate transition when >= 1 C beyond boundary.
        if distance >= WEATHER_CURVE_FAST_CHANGE_C:
            _weather_curve_runtime_selection = candidate
            _weather_curve_pending = None
            _weather_curve_pending_since = None
            return candidate

        # Wait until candidate remains stable for 10 minutes.
        if _weather_curve_pending != candidate:
            _weather_curve_pending = candidate
            _weather_curve_pending_since = now
            return previous

        if now - _weather_curve_pending_since >= WEATHER_CURVE_DELAY_SECONDS:
            _weather_curve_runtime_selection = candidate
            _weather_curve_pending = None
            _weather_curve_pending_since = None
            return candidate

        return previous



def weather_summer_stop_active(
    effective_temp,
    summer_stop_temp,
    update_state=True,
):
    """
    Return Summer Stop state with hysteresis.

    With an 18.0 C threshold and 0.5 C hysteresis:

      enter Summer Stop at >= 18.5 C
      leave Summer Stop at <= 17.5 C

    This prevents repeated Curve 1 / Summer Stop switching
    when the calculated temperature is close to the threshold.
    """

    global _weather_summer_stop_runtime

    if effective_temp is None:
        return False

    effective_temp = float(effective_temp)
    summer_stop_temp = float(
        summer_stop_temp
    )
    hysteresis = float(
        WEATHER_CURVE_HYSTERESIS_C
    )

    with _weather_curve_state_lock:

        previous = (
            _weather_summer_stop_runtime
        )

        if previous is None:

            active = (
                effective_temp
                >
                summer_stop_temp
            )

        elif previous:

            active = not (
                effective_temp
                <=
                summer_stop_temp
                - hysteresis
            )

        else:

            active = (
                effective_temp
                >=
                summer_stop_temp
                + hysteresis
            )

        if update_state:
            _weather_summer_stop_runtime = active

        return active


def timer_schedule_on_at(
    moment,
    timer
):

    day = ADVANCED_TIMER_DAYS[
        moment.weekday()
    ]

    return bool(
        timer["schedule"][
            day
        ][moment.hour]
    )


def timer_schedule_extended_period_at(moment, timer, before_minutes=0, after_minutes=0):
    _, period = schedule_window(moment, timer["schedule"], get_timezone_name(), before_minutes, after_minutes)
    return tuple(utc_stamp(t) for t in period) if period else None


def timer_schedule_extended_on_at(moment, timer, before_minutes=0, after_minutes=0, full_day=False):
    desired, _ = schedule_window(moment, timer["schedule"], get_timezone_name(), before_minutes, after_minutes, full_day)
    return desired



def calculate_weather_compensation(now=None, update_state=True):

    with weather_compensation_lock:

        settings = {
            "enabled": bool(
                weather_compensation_settings[
                    "enabled"
                ]
            ),
            "preview_mode": bool(
                weather_compensation_settings[
                    "preview_mode"
                ]
            ),
            "history_hours": 6.0,
            "history_weight": 0.50,
            "summer_stop_temp": float(
                weather_compensation_settings.get(
                    "summer_stop_temp",
                    18.0
                )
            ),
            "curves": [
                dict(curve)
                for curve in
                weather_compensation_settings[
                    "curves"
                ]
            ]
        }

    (
        current_temp,
        average_temp,
        sample_count,
        history_coverage_minutes
    ) = get_weather_temperature_data()

    effective_temp = (
        weather_control_temperature(
            current_temp,
            average_temp,
            history_coverage_minutes
        )
    )

    if effective_temp is None:

        return {
            "available": False,
            "enabled":
                settings["enabled"],
            "preview_mode":
                settings["preview_mode"],
            "reason":
                "Outdoor temperature data unavailable, invalid or older than 120 seconds",
            "history_hours": 6.0,
            "history_samples":
                sample_count,
            "history_coverage_minutes":
                history_coverage_minutes,
            "active_curve": None,
            "active_before_minutes": 0,
            "active_after_minutes": 0,
            "active_extension_minutes": 0,
            "full_day": False
        }

    summer_stop_temp = float(
        settings.get(
            "summer_stop_temp",
            18.0
        )
    )

    summer_stop_active = (
        weather_summer_stop_active(
            effective_temp,
            summer_stop_temp,
            update_state=update_state,
        )
    )

    active_curve = (
        None
        if summer_stop_active
        else weather_active_curve(
            effective_temp,
            settings["curves"],
            update_state=update_state,
        )
    )

    (
        pending_curve,
        seconds_until_curve_change
    ) = weather_curve_pending_status()

    if summer_stop_active:
        pending_curve = None
        seconds_until_curve_change = None

    # Activity Log:
    # record only real changes of the effective heating curve.
    if update_state:
        log_weather_curve_selection(active_curve, summer_stop_active=summer_stop_active)

    before_minutes = 0
    after_minutes = 0
    full_day = False
    active_range = None

    if active_curve is not None:

        curve = settings[
            "curves"
        ][active_curve - 1]

        before_minutes = int(
            curve.get(
                "before_minutes",
                curve.get(
                    "extension_minutes",
                    0
                )
            )
        )

        after_minutes = int(
            curve.get(
                "after_minutes",
                curve.get(
                    "extension_minutes",
                    0
                )
            )
        )

        full_day = bool(
            curve[
                "full_day"
            ]
        )

        active_range = {
            "to_temp":
                curve["to_temp"],
            "before_minutes":
                before_minutes,
            "after_minutes":
                after_minutes,
            "extension_minutes":
                max(
                    before_minutes,
                    after_minutes
                ),
            "full_day":
                full_day
        }

    timer = (
        get_advanced_timer_settings()
    )

    now = now or local_now()

    current_day = (
        ADVANCED_TIMER_DAYS[
            now.weekday()
        ]
    )

    timer_allowed_now = (
        timer_schedule_on_at(
            now,
            timer
        )
    )

    weather_desired_on_now = (
        timer_schedule_extended_on_at(
            now,
            timer,
            before_minutes,
            after_minutes,
            full_day=full_day
        )
    )

    # Summer Stop has highest Weather Compensation priority.
    # When active it blocks every automatic Timer start and
    # requests STOP if the burner is currently running.
    if summer_stop_active:
        weather_desired_on_now = False

    # Hour-level representation is retained for
    # compatibility with older frontend/API clients.
    # Exact control uses the minute-level decision above.

    effective_schedule = {}

    for day_offset in range(7):

        reference = (
            now.replace(
                hour=0,
                minute=0,
                second=0,
                microsecond=0
            )
            +
            timedelta(
                days=(
                    day_offset -
                    now.weekday()
                )
            )
        )

        day_name = (
            ADVANCED_TIMER_DAYS[
                reference.weekday()
            ]
        )

        effective_schedule[
            day_name
        ] = []

        for hour in range(24):

            sample = (
                reference.replace(
                    hour=hour,
                    minute=30
                )
            )

            effective_schedule[
                day_name
            ].append(
                False
                if summer_stop_active
                else timer_schedule_extended_on_at(
                    sample,
                    timer,
                    before_minutes,
                    after_minutes,
                    full_day=full_day
                )
            )

    return {
        "available": True,
        "enabled":
            settings["enabled"],
        "preview_mode":
            settings["preview_mode"],

        "current_outside_temp": (
            round(
                current_temp,
                2
            )
            if current_temp is not None
            else None
        ),

        "average_outside_temp": (
            round(
                average_temp,
                2
            )
            if average_temp is not None
            else None
        ),

        "effective_outside_temp":
            round(
                effective_temp,
                2
            ),

        "weather_temperature":
            round(
                effective_temp,
                2
            ),

        "history_hours": 6.0,
        "history_samples":
            sample_count,
        "history_coverage_minutes":
            history_coverage_minutes,

        "summer_stop_temp":
            summer_stop_temp,

        "summer_stop_active":
            summer_stop_active,

        "active_curve":
            active_curve,

        "pending_curve":
            pending_curve,

        "seconds_until_curve_change":
            seconds_until_curve_change,

        "active_range":
            active_range,

        "active_before_minutes":
            before_minutes,
        "active_after_minutes":
            after_minutes,
        "active_extension_minutes":
            max(
                before_minutes,
                after_minutes
            ),

        "full_day":
            full_day,

        "current_day":
            current_day,

        "current_hour":
            now.hour,

        "current_minute":
            now.minute,

        "timer_allowed_now":
            timer_allowed_now,

        "weather_desired_on_now":
            weather_desired_on_now,

        "preview_decision": (
            "ON"
            if weather_desired_on_now
            else "OFF"
        ),

        "effective_schedule":
            effective_schedule,

        "timezone":
            get_timezone_name(),

        "generated_at":
            now.isoformat()
    }


@app.get(
    "/api/v1/settings/weather-compensation"
)
def get_weather_compensation_api():

    result = (
        calculate_weather_compensation(update_state=False)
    )

    with weather_compensation_lock:

        result["settings"] = {
            "enabled":
                weather_compensation_settings[
                    "enabled"
                ],

            "preview_mode":
                weather_compensation_settings[
                    "preview_mode"
                ],

            "history_hours": 6.0,

            "history_weight": 0.50,

            "summer_stop_temp":
                weather_compensation_settings.get(
                    "summer_stop_temp",
                    18.0
                ),

            "curves": [
                dict(curve)
                for curve in
                weather_compensation_settings[
                    "curves"
                ]
            ]
        }

    result["configuration_error"] = weather_configuration_error
    return result


@app.post(
    "/api/v1/settings/weather-compensation/enabled"
)
def set_weather_compensation_enabled(
    enabled: bool = Query(...)
):

    if weather_configuration_error:
        raise HTTPException(status_code=409, detail="Repair the weather configuration before enabling control")
    with weather_compensation_lock:

        weather_compensation_settings[
            "enabled"
        ] = enabled

        save_weather_compensation_settings()

    db.add_activity(
        "SETTING",
        "Weather compensation",
        "Enabled"
        if enabled
        else "Disabled"
    )

    return get_weather_compensation_api()


@app.post(
    "/api/v1/settings/weather-compensation/preview"
)
def set_weather_compensation_preview(
    enabled: bool = Query(...)
):

    if weather_configuration_error:
        raise HTTPException(status_code=409, detail="Repair the weather configuration before enabling control")
    with weather_compensation_lock:

        weather_compensation_settings[
            "preview_mode"
        ] = enabled

        save_weather_compensation_settings()

    db.add_activity(
        "SETTING",
        "Weather Compensation Preview",
        "Enabled"
        if enabled
        else "Disabled"
    )

    return get_weather_compensation_api()


@app.post(
    "/api/v1/settings/weather-compensation/config"
)
def set_weather_compensation_config(
    summer_stop_temp: float = Query(...),
    curve1_to: float = Query(...),
    curve1_before: int = Query(..., ge=0, le=720),
    curve1_after: int = Query(..., ge=0, le=720),
    curve2_to: float = Query(...),
    curve2_before: int = Query(..., ge=0, le=720),
    curve2_after: int = Query(..., ge=0, le=720),
    curve3_to: float = Query(...),
    curve3_before: int = Query(..., ge=0, le=720),
    curve3_after: int = Query(..., ge=0, le=720),
    curve4_to: float = Query(...),
    curve4_before: int = Query(..., ge=0, le=720),
    curve4_after: int = Query(..., ge=0, le=720),
    curve5_to: float = Query(...),
    curve5_before: int = Query(..., ge=0, le=720),
    curve5_after: int = Query(..., ge=0, le=720),
    curve6_to: float = Query(...)
):
    global weather_configuration_error
    limits = [
        curve1_to, curve2_to, curve3_to,
        # Keep accepting curve5_to for existing clients, but derive its value.
        curve4_to, curve6_to, curve6_to
    ]

    if any(finite_temperature(value) is None for value in [summer_stop_temp] + limits):
        raise HTTPException(status_code=400, detail="Weather temperatures must be finite and between -60 and 80 C")
    if not all(
        limits[i] > limits[i + 1]
        for i in range(4)
    ):
        raise HTTPException(
            status_code=400,
            detail="Curve temperature thresholds must decrease"
        )

    if summer_stop_temp <= limits[0]:
        raise HTTPException(
            status_code=400,
            detail="Summer Stop must be above Curve 1"
        )

    extensions = [
        (curve1_before, curve1_after),
        (curve2_before, curve2_after),
        (curve3_before, curve3_after),
        (curve4_before, curve4_after),
        (curve5_before, curve5_after)
    ]

    curves = [
        {
            "to_temp": float(limits[i]),
            "before_minutes": int(extensions[i][0]),
            "after_minutes": int(extensions[i][1]),
            "full_day": False
        }
        for i in range(5)
    ]

    curves.append({
        "to_temp": float(limits[5]),
        "before_minutes": 0,
        "after_minutes": 0,
        "full_day": True
    })

    with weather_compensation_lock:

        weather_compensation_settings[
            "summer_stop_temp"
        ] = float(
            summer_stop_temp
        )

        weather_compensation_settings[
            "curves"
        ] = curves

        save_weather_compensation_settings()
        weather_configuration_error = None

    db.add_activity(
        "SETTING",
        "Weather compensation curves",
        "Timer-extension curves updated"
    )

    return get_weather_compensation_api()


# API: ADVANCED TIMER
# ============================================================

@app.get("/api/v1/settings/advanced-timer")
def get_advanced_timer_api():
    result = get_advanced_timer_settings()
    result["local_time"] = local_now().isoformat()
    result["timezone"] = get_timezone_name()
    result["auto_history_status"] = auto_timer_history_summary
    result["decision"] = get_heating_decision()
    result["command_status"] = get_burner_command_status()
    if result["decision"].get("auto_live_status") is not None:
        result["auto_live_status"] = result["decision"]["auto_live_status"]
    return result


@app.post("/api/v1/settings/advanced-timer/enabled")
def set_advanced_timer_enabled(
    enabled: bool = Query(...)
):

    if timer_configuration_error:
        raise HTTPException(status_code=409, detail="Repair/reset the invalid weekly schedule first")
    with advanced_timer_lock:

        current = get_advanced_timer_settings()
        if enabled and not current["auto_timer_enabled"] and current["selected_plan_id"] is None:
            raise HTTPException(status_code=409, detail="Choose a saved plan before enabling Advanced Timer")

        advanced_timer_settings["enabled"] = enabled
        if not enabled:
            advanced_timer_settings["auto_timer_enabled"] = False

        # Force evaluation of the current hour when the
        # timer is enabled later.
        advanced_timer_settings["last_slot"] = None
        advanced_timer_settings["last_action"] = None

        save_advanced_timer_settings()

    db.add_activity(
        "SETTING",
        "Advanced timer",
        "Enabled" if enabled else "Disabled"
    )

    return get_advanced_timer_settings()


@app.post("/api/v1/settings/advanced-timer/test-mode")
def set_advanced_timer_test_mode(
    enabled: bool = Query(...)
):

    if timer_configuration_error:
        raise HTTPException(status_code=409, detail="Repair/reset the invalid weekly schedule first")
    with advanced_timer_lock:

        advanced_timer_settings["test_mode"] = enabled

        # Force a fresh evaluation of the current slot.
        advanced_timer_settings["last_slot"] = None
        advanced_timer_settings["last_action"] = None

        save_advanced_timer_settings()

    db.add_activity(
        "SETTING",
        "Advanced Timer Test Mode",
        "Enabled" if enabled else "Disabled"
    )

    return get_advanced_timer_settings()


def timer_plan_operation(operation, plan_id=None, name=None, copy_from=None):
    global timer_configuration_error
    with advanced_timer_lock:
        try:
            candidate = change_plan(get_advanced_timer_settings(), operation, plan_id, name, copy_from)
            candidate.pop("configuration_error", None)
            candidate.pop("active_plan_name", None)
            commit_advanced_timer_settings(candidate)
            timer_configuration_error = None
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
    db.add_activity("SETTING", "Timer plan", operation + ": " + str(name or plan_id))
    return get_advanced_timer_api()


@app.post("/api/v1/settings/advanced-timer/plans")
def create_timer_plan(name: str = Query(..., min_length=1, max_length=60), copy_from: str = Query(None)):
    return timer_plan_operation("create", name=name, copy_from=copy_from)


@app.post("/api/v1/settings/advanced-timer/plans/{plan_id}/name")
def rename_timer_plan(plan_id: str, name: str = Query(..., min_length=1, max_length=60)):
    return timer_plan_operation("rename", plan_id, name)


@app.delete("/api/v1/settings/advanced-timer/plans/{plan_id}")
def delete_timer_plan(plan_id: str):
    return timer_plan_operation("delete", plan_id)


@app.post("/api/v1/settings/advanced-timer/plans/{plan_id}/select")
def select_timer_plan(plan_id: str):
    return timer_plan_operation("select", plan_id)


@app.post("/api/v1/settings/advanced-timer/hour")
def set_advanced_timer_hour(day: str = Query(...), hour: int = Query(..., ge=0, le=23),
                            enabled: bool = Query(...), plan_id: str = Query(None)):
    global timer_configuration_error
    with advanced_timer_lock:
        settings = get_advanced_timer_settings()
        if settings["auto_timer_enabled"] and plan_id is None:
            raise HTTPException(status_code=409, detail="Choose a named plan to edit while Auto Timer is active")
        try:
            candidate = edit_plan(settings, plan_id or settings["selected_plan_id"], day.strip().lower(), hour, enabled)
            candidate.pop("configuration_error", None); candidate.pop("active_plan_name", None)
            commit_advanced_timer_settings(candidate)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        timer_configuration_error = None
    return get_advanced_timer_api()


@app.post("/api/v1/settings/advanced-timer/reset")
def reset_advanced_timer(state: str = Query(...), plan_id: str = Query(None)):
    global timer_configuration_error
    state = state.strip().lower()
    if state not in ("on", "off"):
        raise HTTPException(status_code=400, detail="State must be on or off")
    with advanced_timer_lock:
        settings = get_advanced_timer_settings()
        if settings["auto_timer_enabled"] and plan_id is None:
            raise HTTPException(status_code=409, detail="Choose a named plan to edit while Auto Timer is active")
        try:
            candidate = edit_plan(settings, plan_id or settings["selected_plan_id"], reset=state == "on")
            candidate.pop("configuration_error", None); candidate.pop("active_plan_name", None)
            commit_advanced_timer_settings(candidate)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        timer_configuration_error = None
    return get_advanced_timer_api()


# ============================================================
# API: LIVE
# ============================================================

@app.get("/api/v1/live")
def live():
    from burner_presentation import classify
    snapshot = controller_state_snapshot()
    command = burner_command_guard.status(snapshot)
    with heating_runtime.lock:
        decision = copy.deepcopy(heating_runtime.last_decision)
    control = {"verified": False}
    if decision and decision.get("configuration_signature") == heating_configuration_signature():
        control = {"verified": True, "timestamp": decision.get("evaluated_at"),
                   "allows_heat": decision.get("enabled") is False or decision.get("requested_before_command_guard") is True}
    presentation = classify(snapshot, command, control)
    with state_lock:

        return {
            "burner_presentation": presentation,
            "connected": snapshot["connected"],
            "timestamp": snapshot["timestamp"],
            "values": dict(
                snapshot["values"]
            ),
            "errors": dict(
                snapshot["errors"]
            ),
            "low_pellet_alarm":
                get_low_pellet_alarm_state()
        }


# ============================================================
# API: PARAMETERS
# ============================================================

@app.get("/api/v1/parameters")
def parameters():

    with state_lock:

        values = dict(
            live_data["values"]
        )

    return [
        {
            "id": name,
            "name": name.replace(
                "_",
                " "
            ).title(),
            "value": values.get(name)
        }
        for name in PARAMETERS
    ]


# ============================================================
# API: RAW
# ============================================================

@app.get("/api/v1/raw")
def raw():

    with state_lock:

        return dict(
            live_data["values"]
        )


# ============================================================
# API: PELLET PRICE HISTORY
# ============================================================


@app.get("/api/v1/settings/pellet-history/template")
def download_pellet_history_template():
    from fastapi.responses import Response

    content = (
        "period;pellets_kg\n"
        "2023-01;425\n"
        "2023-02;380\n"
    )

    return Response(
        content=content,
        media_type="text/csv",
        headers={
            "Content-Disposition":
            'attachment; filename="woody-monitor-pellet-history.csv"'
        }
    )


@app.post("/api/v1/settings/pellet-history/import")
async def import_pellet_history(request: Request):
    raw = await request.body()

    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(
            status_code=400,
            detail="CSV file must use UTF-8 encoding"
        )

    rows = []
    reader = csv.reader(io.StringIO(text), delimiter=";")

    for line_number, row in enumerate(reader, start=1):
        if not row or not any(cell.strip() for cell in row):
            continue

        if line_number == 1:
            if [x.strip().lower() for x in row[:2]] != [
                "period", "pellets_kg"
            ]:
                raise HTTPException(
                    status_code=400,
                    detail="CSV must start with: period;pellets_kg"
                )
            continue

        if len(row) < 2:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid CSV row {line_number}"
            )

        period = row[0].strip()
        value = row[1].strip().replace(",", ".")

        try:
            kg = float(value)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid pellet value on row {line_number}"
            )

        if kg < 0:
            raise HTTPException(
                status_code=400,
                detail=f"Pellet value cannot be negative on row {line_number}"
            )

        period_type = None

        try:
            datetime.strptime(period, "%Y-%m")
            period_type = "month"
        except ValueError:
            try:
                datetime.strptime(period, "%Y-%m-%d")
                period_type = "day"
            except ValueError:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"Invalid period on row {line_number}. "
                        "Use YYYY-MM or YYYY-MM-DD"
                    )
                )

        rows.append((period, period_type, kg))

    if not rows:
        raise HTTPException(
            status_code=400,
            detail="CSV contains no data"
        )

    now = datetime.now(timezone.utc).isoformat()

    with db._connect() as conn:
        for period, period_type, kg in rows:
            conn.execute(
                """
                INSERT INTO pellet_consumption_imported
                    (period, period_type, pellet_kg, source, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(period) DO UPDATE SET
                    period_type=excluded.period_type,
                    pellet_kg=excluded.pellet_kg,
                    source=excluded.source,
                    updated_at=excluded.updated_at
                """,
                (
                    period,
                    period_type,
                    kg,
                    "CSV import",
                    now
                )
            )

        conn.commit()

    return {
        "status": "ok",
        "imported": len(rows),
        "from": min(row[0] for row in rows),
        "to": max(row[0] for row in rows),
        "total_kg": round(sum(row[2] for row in rows), 3)
    }


@app.get("/api/v1/settings/pellet-price")
def get_pellet_price():

    with db.lock:

        conn = db._connect()

        try:

            row = conn.execute("""
                SELECT
                    effective_at,
                    price_per_kg
                FROM pellet_prices
                ORDER BY effective_at DESC
                LIMIT 1
            """).fetchone()

            if row is None:

                return {
                    "price_per_kg": None,
                    "effective_at": None
                }

            return {
                "price_per_kg": row["price_per_kg"],
                "effective_at": row["effective_at"]
            }

        finally:

            conn.close()


@app.get("/api/v1/settings/pellet-prices")
def get_pellet_prices():

    with db.lock:

        conn = db._connect()

        try:

            rows = conn.execute("""
                SELECT
                    id,
                    effective_at,
                    price_per_kg
                FROM pellet_prices
                ORDER BY effective_at ASC
            """).fetchall()

            return {
                "prices": [
                    dict(row)
                    for row in rows
                ]
            }

        finally:

            conn.close()


@app.post("/api/v1/settings/pellet-price")
def set_pellet_price(
    price: float = Query(..., ge=0, le=100)
):

    effective_at = datetime.now(
        timezone.utc
    ).isoformat()

    with db.lock:

        conn = db._connect()

        try:

            conn.execute("""
                INSERT INTO pellet_prices
                (
                    effective_at,
                    price_per_kg
                )
                VALUES (?, ?)
            """, [
                effective_at,
                price
            ])

            conn.commit()

        finally:

            conn.close()

    return {
        "price_per_kg": price,
        "effective_at": effective_at
    }




def get_live_pellet_hour_metrics(
    hour_start,
    hour_end=None
):
    """
    Calculate the current incomplete pellet hour directly from
    raw measurements.

    Nothing is written to SQLite. This is used by the API so
    live charts do not have to wait until the hour is complete.
    """

    if hour_end is None:
        hour_end = datetime.now(timezone.utc)

    calibration = get_feeder_calibration()

    kg_per_second = (
        float(calibration["grams"]) /
        float(calibration["seconds"]) /
        1000.0
    )

    with db.lock:

        conn = db._connect()

        try:

            previous = conn.execute(
                """
                SELECT timestamp,value
                FROM measurements
                WHERE parameter='feeder_time'
                  AND timestamp <= ?
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (hour_start.isoformat(),)
            ).fetchone()

            feeder_rows = conn.execute(
                """
                SELECT timestamp,value
                FROM measurements
                WHERE parameter='feeder_time'
                  AND timestamp > ?
                  AND timestamp <= ?
                ORDER BY timestamp
                """,
                (
                    hour_start.isoformat(),
                    hour_end.isoformat()
                )
            ).fetchall()

            metric_rows = conn.execute(
                """
                SELECT timestamp,parameter,value
                FROM measurements
                WHERE parameter IN (
                    'outside_temp',
                    'power',
                    'power_kW'
                )
                  AND timestamp >= ?
                  AND timestamp <= ?
                ORDER BY timestamp
                """,
                (
                    hour_start.isoformat(),
                    hour_end.isoformat()
                )
            ).fetchall()

        finally:

            conn.close()

    if previous is None or not feeder_rows:

        return {
            "feeder_seconds": 0.0,
            "kg": 0.0,
            "outside_temp_avg": None,
            "outside_temp_samples": 0,
            "power_avg": None,
            "power_samples": 0,
            "power_kw_avg": None,
            "power_kw_samples": 0
        }

    previous_value = float(previous["value"])
    previous_time = datetime.fromisoformat(
        previous["timestamp"].replace(
            "Z",
            "+00:00"
        )
    )

    feeder_seconds = 0.0
    active_ranges = []

    for row in feeder_rows:

        current_value = float(row["value"])

        current_time = datetime.fromisoformat(
            row["timestamp"].replace(
                "Z",
                "+00:00"
            )
        )

        delta = current_value - previous_value

        if delta > 0:

            feeder_seconds += delta

            # Measurements collected between these two feeder
            # samples belong to an interval in which pellets
            # were fed.
            active_ranges.append(
                (
                    previous_time,
                    current_time
                )
            )

        previous_value = current_value
        previous_time = current_time

    metrics = {
        "outside_temp": [],
        "power": [],
        "power_kW": []
    }

    for row in metric_rows:

        parameter = row["parameter"]

        if parameter not in metrics:
            continue

        try:
            ts = datetime.fromisoformat(
                row["timestamp"].replace(
                    "Z",
                    "+00:00"
                )
            )
            value = float(row["value"])
        except Exception:
            continue

        if any(
            start <= ts <= end
            for start, end in active_ranges
        ):
            metrics[parameter].append(value)

    def avg(values):
        if not values:
            return None
        return sum(values) / len(values)

    return {
        "feeder_seconds":
            feeder_seconds,

        "kg":
            feeder_seconds *
            kg_per_second,

        "outside_temp_avg":
            avg(metrics["outside_temp"]),

        "outside_temp_samples":
            len(metrics["outside_temp"]),

        "power_avg":
            avg(metrics["power"]),

        "power_samples":
            len(metrics["power"]),

        "power_kw_avg":
            avg(metrics["power_kW"]),

        "power_kw_samples":
            len(metrics["power_kW"])
    }



# ============================================================
# API: PELLET CONSUMPTION
# ============================================================

@app.get("/api/v1/consumption/pellets")
def pellet_consumption(
    hours: float = Query(24, gt=0, le=8760),
    start: str | None = Query(None),
    end: str | None = Query(None)
):
    if start and end:
        start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
    else:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(hours=hours)

    if start_dt >= end_dt:
        raise HTTPException(400, "start must be before end")

    calibration = get_feeder_calibration()
    kg_per_second = (
        float(calibration["grams"]) /
        float(calibration["seconds"]) /
        1000.0
    )

    def hour_floor(dt):
        return dt.replace(minute=0, second=0, microsecond=0)

    def raw_segment(seg_start, seg_end):
        with db.lock:
            conn = db._connect()
            try:
                previous = conn.execute(
                    """
                    SELECT value FROM measurements
                    WHERE parameter='feeder_time'
                      AND timestamp <= ?
                    ORDER BY timestamp DESC LIMIT 1
                    """,
                    (seg_start.isoformat(),)
                ).fetchone()

                rows = conn.execute(
                    """
                    SELECT timestamp,value FROM measurements
                    WHERE parameter='feeder_time'
                      AND timestamp > ?
                      AND timestamp <= ?
                    ORDER BY timestamp
                    """,
                    (seg_start.isoformat(), seg_end.isoformat())
                ).fetchall()
            finally:
                conn.close()

        if previous is None or not rows:
            return None

        prev = float(previous["value"])
        seconds = 0.0

        for row in rows:
            current = float(row["value"])
            delta = current - prev
            if delta > 0:
                seconds += delta
            prev = current

        return seconds * kg_per_second

    with db.lock:
        conn = db._connect()
        try:
            price_rows = conn.execute(
                """
                SELECT effective_at,price_per_kg
                FROM pellet_prices
                WHERE effective_at <= ?
                ORDER BY effective_at
                """,
                (end_dt.isoformat(),)
            ).fetchall()
        finally:
            conn.close()

    prices = []
    for row in price_rows:
        try:
            prices.append((
                datetime.fromisoformat(
                    row["effective_at"].replace("Z", "+00:00")
                ),
                float(row["price_per_kg"])
            ))
        except Exception:
            pass

    def price_at(dt):
        active = None
        for effective, price in prices:
            if effective <= dt:
                active = price
            else:
                break
        return active

    intervals = []

    def add_interval(timestamp, kg):
        price = price_at(timestamp)
        intervals.append({
            "timestamp": timestamp.isoformat(),
            "kg": kg,
            "price": price,
            "cost": kg * price if price is not None else None
        })

    start_hour = hour_floor(start_dt)
    end_hour = hour_floor(end_dt)

    # Period entirely inside one hour
    if start_hour == end_hour:
        kg = raw_segment(start_dt, end_dt)
        if kg is not None:
            add_interval(end_dt, kg)

    else:
        # Partial first hour
        full_start = start_dt
        if start_dt != start_hour:
            first_end = start_hour + timedelta(hours=1)
            kg = raw_segment(start_dt, first_end)
            if kg is not None:
                add_interval(first_end, kg)
            full_start = first_end

        # Completed full hours
        full_end = end_hour
        for row in db.get_pellet_hours(
            full_start.isoformat(),
            full_end.isoformat()
        ):
            timestamp = (
                datetime.fromisoformat(
                    row["hour_start"].replace("Z", "+00:00")
                ) + timedelta(hours=1)
            )
            add_interval(timestamp, float(row["kg"]))

        # Partial last hour
        if end_dt != end_hour:
            kg = raw_segment(end_hour, end_dt)
            if kg is not None:
                add_interval(end_dt, kg)

    total_kg = sum(x["kg"] for x in intervals)
    total_cost = sum(
        x["cost"] for x in intervals
        if x["cost"] is not None
    )

    period_days = max(
        (end_dt - start_dt).total_seconds() / 86400.0,
        1 / 1440.0
    )

    return {
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "count": len(intervals),
        "chart_count": len(intervals),
        "total_kg": total_kg,
        "average_kg_per_day": total_kg / period_days,
        "total_cost": total_cost,
        "kg_per_second": kg_per_second,
        "data": intervals
    }


# ============================================================
# API: OUTDOOR TEMPERATURE - COMPLETE PERIOD
# ============================================================

@app.get("/api/v1/consumption/outdoor-temperature")
def pellet_outdoor_temperature(
    mode: str = Query("day"),
    hours: int = Query(24, gt=0, le=8760),
    days: int = Query(30, gt=0, le=4000),
    start: str | None = Query(None),
    end: str | None = Query(None)
):

    ensure_daily_outdoor_temperature_table()

    if mode not in ("hour", "day"):
        raise HTTPException(
            400,
            "mode must be hour or day"
        )

    zone = get_timezone()

    if mode == "hour":

        if start and end:

            try:

                start_dt = datetime.fromisoformat(
                    start.replace(
                        "Z",
                        "+00:00"
                    )
                )

                end_dt = datetime.fromisoformat(
                    end.replace(
                        "Z",
                        "+00:00"
                    )
                )

            except ValueError:

                raise HTTPException(
                    400,
                    "Invalid start or end timestamp"
                )

        else:

            end_dt = datetime.now(
                timezone.utc
            )

            start_dt = (
                end_dt -
                timedelta(hours=hours)
            )

        if start_dt >= end_dt:

            raise HTTPException(
                400,
                "start must be before end"
            )

        if (
            end_dt -
            start_dt
        ) > timedelta(days=365):

            raise HTTPException(
                400,
                "Hourly range cannot exceed 365 days"
            )

        with db.lock:

            conn = db._connect()

            try:

                rows = conn.execute(
                    """
                    SELECT
                        substr(timestamp, 1, 13)
                            AS hour_key,
                        AVG(value)
                            AS outside_temp_avg,
                        COUNT(*)
                            AS sample_count

                    FROM measurements

                    WHERE parameter = 'outside_temp'
                      AND timestamp >= ?
                      AND timestamp < ?

                    GROUP BY substr(
                        timestamp,
                        1,
                        13
                    )

                    ORDER BY hour_key
                    """,
                    (
                        start_dt.isoformat(),
                        end_dt.isoformat()
                    )
                ).fetchall()

            finally:

                conn.close()

        data = []

        for row in rows:

            try:

                hour_start = (
                    datetime.fromisoformat(
                        row["hour_key"] +
                        ":00:00+00:00"
                    )
                )

            except Exception:

                continue

            data.append({
                "timestamp":
                    (
                        hour_start +
                        timedelta(hours=1)
                    ).isoformat(),

                "outside_temp_avg":
                    (
                        float(
                            row[
                                "outside_temp_avg"
                            ]
                        )
                        if row[
                            "outside_temp_avg"
                        ] is not None
                        else None
                    ),

                "sample_count":
                    int(
                        row[
                            "sample_count"
                        ] or 0
                    )
            })

        return {
            "mode": "hour",
            "start": start_dt.isoformat(),
            "end": end_dt.isoformat(),
            "data": data
        }

    # --------------------------------------------------------
    # DAILY DATA
    # --------------------------------------------------------

    today = datetime.now(
        zone
    ).date()

    if start and end:

        try:

            start_dt = datetime.fromisoformat(
                start.replace(
                    "Z",
                    "+00:00"
                )
            )

            end_dt = datetime.fromisoformat(
                end.replace(
                    "Z",
                    "+00:00"
                )
            )

        except ValueError:

            raise HTTPException(
                400,
                "Invalid start or end timestamp"
            )

        start_date = (
            start_dt
            .astimezone(zone)
            .date()
            .isoformat()
        )

        end_date = (
            end_dt
            .astimezone(zone)
            .date()
            .isoformat()
        )

    else:

        start_date = (
            today -
            timedelta(days=days)
        ).isoformat()

        end_date = today.isoformat()

    with db.lock:

        conn = db._connect()

        try:

            rows = conn.execute(
                """
                SELECT
                    local_date,
                    outside_temp_avg,
                    sample_count

                FROM daily_outdoor_temperature

                WHERE local_date >= ?
                  AND local_date <= ?

                ORDER BY local_date
                """,
                (
                    start_date,
                    end_date
                )
            ).fetchall()

        finally:

            conn.close()

    return {
        "mode": "day",
        "start": start_date,
        "end": end_date,
        "data": [
            {
                "date":
                    row["local_date"],

                "outside_temp_avg":
                    (
                        float(
                            row[
                                "outside_temp_avg"
                            ]
                        )
                        if row[
                            "outside_temp_avg"
                        ] is not None
                        else None
                    ),

                "sample_count":
                    int(
                        row[
                            "sample_count"
                        ] or 0
                    )
            }
            for row in rows
        ]
    }


# ============================================================
# API: PELLET CONSUMPTION OVERVIEW
# ============================================================

@app.get("/api/v1/consumption/overview")
def pellet_consumption_overview(
    days: int = Query(1827, gt=0, le=4000)
):

    zone = get_timezone()
    today = datetime.now(zone).date()

    start_date = (
        today - timedelta(days=days)
    ).isoformat()

    end_date = today.isoformat()

    with db.lock:

        conn = db._connect()

        try:

            daily_rows = conn.execute(
                """
                SELECT
                    local_date,
                    pellet_kg,
                    outside_temp_avg,
                    power_avg
                FROM daily_stats
                WHERE local_date >= ?
                  AND local_date <= ?
                ORDER BY local_date
                """,
                (
                    start_date,
                    end_date
                )
            ).fetchall()

            imported_rows = conn.execute(
                """
                SELECT
                    period,
                    period_type,
                    pellet_kg
                FROM pellet_consumption_imported
                ORDER BY period
                """
            ).fetchall()

        finally:

            conn.close()


    daily = []

    measured_dates = set()

    for row in daily_rows:

        measured_dates.add(
            row["local_date"]
        )

        daily.append({
            "date":
                row["local_date"],

            "pellet_kg":
                float(
                    row["pellet_kg"] or 0
                ),

            "outside_temp_avg":
                (
                    float(
                        row["outside_temp_avg"]
                    )
                    if row["outside_temp_avg"]
                    is not None
                    else None
                ),

            "power_avg":
                (
                    float(
                        row["power_avg"]
                    )
                    if row["power_avg"]
                    is not None
                    else None
                ),

            "source":
                "Woody Monitor"
        })


    imported = []

    for row in imported_rows:

        period = row["period"]

        if (
            period < start_date[:len(period)] or
            period > end_date[:len(period)]
        ):
            continue

        imported.append({
            "period":
                period,

            "period_type":
                row["period_type"],

            "pellet_kg":
                float(
                    row["pellet_kg"] or 0
                ),

            "source":
                "CSV import"
        })


    # --------------------------------------------------------
    # Current local day
    #
    # daily_stats contains completed hourly calculations.
    # Add the current incomplete hour in memory so the UI
    # reflects pellet use immediately. No DB write is made.
    # --------------------------------------------------------

    try:

        now_utc = datetime.now(timezone.utc)

        current_hour = now_utc.replace(
            minute=0,
            second=0,
            microsecond=0
        )

        live_hour = get_live_pellet_hour_metrics(
            current_hour,
            now_utc
        )

        live_kg = float(
            live_hour.get("kg") or 0.0
        )

        # Sample counts are required to combine the completed
        # hourly statistics with the current incomplete hour
        # without letting an idle current hour overwrite today's
        # real heating average.
        today_start_local = datetime(
            today.year,
            today.month,
            today.day,
            tzinfo=zone
        )

        today_start_utc = (
            today_start_local
            .astimezone(timezone.utc)
            .isoformat()
        )

        with db.lock:

            conn = db._connect()

            try:

                completed_samples = conn.execute(
                    """
                    SELECT
                        COALESCE(
                            SUM(power_samples),
                            0
                        ) AS power_samples,

                        COALESCE(
                            SUM(outside_temp_samples),
                            0
                        ) AS outside_temp_samples

                    FROM pellet_consumption_hourly

                    WHERE hour_start >= ?
                      AND hour_start < ?
                      AND kg > 0
                    """,
                    (
                        today_start_utc,
                        current_hour.isoformat()
                    )
                ).fetchone()

            finally:

                conn.close()

        completed_power_samples = int(
            completed_samples["power_samples"] or 0
        )

        completed_temp_samples = int(
            completed_samples[
                "outside_temp_samples"
            ] or 0
        )

        today_row = next(
            (
                row
                for row in daily
                if row.get("date") ==
                today.isoformat()
            ),
            None
        )

        if today_row is None:

            today_row = {
                "date":
                    today.isoformat(),

                "pellet_kg":
                    live_kg,

                "outside_temp_avg":
                    live_hour.get(
                        "outside_temp_avg"
                    ),

                "power_avg":
                    live_hour.get(
                        "power_avg"
                    ),

                "source":
                    "Woody Monitor"
            }

            daily.append(today_row)

        else:

            today_row["pellet_kg"] = (
                float(
                    today_row.get(
                        "pellet_kg"
                    ) or 0.0
                ) +
                live_kg
            )

            # Combine completed hours and the current
            # incomplete hour using the number of active-heating
            # samples as weights.

            live_temp_avg = live_hour.get(
                "outside_temp_avg"
            )

            live_temp_samples = int(
                live_hour.get(
                    "outside_temp_samples"
                ) or 0
            )

            stored_temp_avg = today_row.get(
                "outside_temp_avg"
            )

            total_temp_samples = (
                completed_temp_samples +
                live_temp_samples
            )

            if total_temp_samples > 0:

                temp_sum = 0.0

                if (
                    completed_temp_samples > 0
                    and stored_temp_avg is not None
                ):
                    temp_sum += (
                        float(stored_temp_avg) *
                        completed_temp_samples
                    )

                if (
                    live_temp_samples > 0
                    and live_temp_avg is not None
                ):
                    temp_sum += (
                        float(live_temp_avg) *
                        live_temp_samples
                    )

                today_row[
                    "outside_temp_avg"
                ] = (
                    temp_sum /
                    total_temp_samples
                )


            live_power_avg = live_hour.get(
                "power_avg"
            )

            live_power_samples = int(
                live_hour.get(
                    "power_samples"
                ) or 0
            )

            stored_power_avg = today_row.get(
                "power_avg"
            )

            total_power_samples = (
                completed_power_samples +
                live_power_samples
            )

            if total_power_samples > 0:

                power_sum = 0.0

                if (
                    completed_power_samples > 0
                    and stored_power_avg is not None
                ):
                    power_sum += (
                        float(stored_power_avg) *
                        completed_power_samples
                    )

                if (
                    live_power_samples > 0
                    and live_power_avg is not None
                ):
                    power_sum += (
                        float(live_power_avg) *
                        live_power_samples
                    )

                today_row[
                    "power_avg"
                ] = (
                    power_sum /
                    total_power_samples
                )

    except Exception:

        logger.exception(
            "Could not calculate live daily pellet metrics"
        )

    return {
        "start_date": start_date,
        "end_date": end_date,
        "daily": daily,
        "imported": imported
    }



# ============================================================
# API: HOURLY CHART METRICS
# ============================================================

@app.get("/api/v1/consumption/overview/hourly")
def pellet_consumption_overview_hourly(
    hours: int = Query(24, gt=0, le=8760),
    start: str | None = Query(None),
    end: str | None = Query(None)
):

    if start and end:

        try:
            start_dt = datetime.fromisoformat(
                start.replace("Z", "+00:00")
            )
            end_dt = datetime.fromisoformat(
                end.replace("Z", "+00:00")
            )

        except ValueError:

            raise HTTPException(
                400,
                "Invalid start or end timestamp"
            )

    else:

        end_dt = datetime.now(
            timezone.utc
        )

        start_dt = (
            end_dt -
            timedelta(hours=hours)
        )

    if start_dt >= end_dt:

        raise HTTPException(
            400,
            "start must be before end"
        )

    if (
        end_dt -
        start_dt
    ) > timedelta(days=365):

        raise HTTPException(
            400,
            "Hourly range cannot exceed 365 days"
        )

    with db.lock:

        conn = db._connect()

        try:

            rows = conn.execute(
                """
                SELECT
                    hour_start,
                    outside_temp_avg,
                    power_avg

                FROM pellet_consumption_hourly

                WHERE hour_start >= ?
                  AND hour_start < ?
                  AND kg > 0
                  AND (
                      outside_temp_samples > 0
                      OR power_samples > 0
                  )

                ORDER BY hour_start ASC
                """,
                (
                    start_dt.isoformat(),
                    end_dt.isoformat()
                )
            ).fetchall()

        finally:

            conn.close()

    data = []

    for row in rows:

        try:

            hour_start = datetime.fromisoformat(
                row["hour_start"]
            )

            timestamp = (
                hour_start +
                timedelta(hours=1)
            )

        except Exception:

            continue

        data.append({
            "timestamp":
                timestamp.isoformat(),

            "outside_temp_avg":
                (
                    float(
                        row["outside_temp_avg"]
                    )
                    if row["outside_temp_avg"]
                    is not None
                    else None
                ),

            "power_avg":
                (
                    float(
                        row["power_avg"]
                    )
                    if row["power_avg"]
                    is not None
                    else None
                )
        })

    # Current incomplete hour is not yet present in
    # pellet_consumption_hourly. Calculate it from raw data
    # for live chart display only.

    try:

        now_utc = datetime.now(timezone.utc)

        current_hour = now_utc.replace(
            minute=0,
            second=0,
            microsecond=0
        )

        if (
            start_dt <= now_utc
            and end_dt > current_hour
        ):

            live_hour = (
                get_live_pellet_hour_metrics(
                    current_hour,
                    min(
                        end_dt,
                        now_utc
                    )
                )
            )

            if float(
                live_hour.get("kg") or 0.0
            ) > 0:

                data.append({
                    "timestamp":
                        min(
                            end_dt,
                            now_utc
                        ).isoformat(),

                    "outside_temp_avg":
                        live_hour.get(
                            "outside_temp_avg"
                        ),

                    "power_avg":
                        live_hour.get(
                            "power_avg"
                        )
                })

    except Exception:

        logger.exception(
            "Could not calculate live hourly pellet metrics"
        )

    return {
        "start":
            start_dt.isoformat(),

        "end":
            end_dt.isoformat(),

        "data":
            data
    }

@app.get("/api/v1/statistics/daily")
def daily_statistics(
    days: int = Query(365, gt=0, le=3650)
):
    """
    Daily pellet and burner statistics.

    Only completed local calendar days are used for averages
    and record values. The current day is excluded because it
    is still incomplete.
    """

    zone = get_timezone()
    today_local = datetime.now(zone).date()

    start_date = (
        today_local - timedelta(days=days)
    ).isoformat()

    end_date = (
        today_local - timedelta(days=1)
    ).isoformat()

    completed_rows = db.get_daily_stats(
        start_date=start_date,
        end_date=end_date
    )

    all_rows = db.get_daily_stats()

    if all_rows:
        coverage = {
            "first_date": all_rows[0]["local_date"],
            "last_date": all_rows[-1]["local_date"],
            "total_days": len(all_rows),
            "completed_days_in_period": len(completed_rows)
        }
    else:
        coverage = {
            "first_date": None,
            "last_date": None,
            "total_days": 0,
            "completed_days_in_period": 0
        }

    if not completed_rows:
        return {
            "timezone": get_timezone_name(),
            "period_days": days,
            "coverage": coverage,
            "averages": {
                "kg_per_day": None,
                "kg_per_week": None,
                "kg_per_month": None,
                "kg_per_year": None
            },
            "max_consumption": None,
            "max_output": None
        }

    pellet_values = [
        float(row["pellet_kg"] or 0)
        for row in completed_rows
    ]

    total_kg = sum(pellet_values)
    completed_count = len(completed_rows)

    avg_per_day = total_kg / completed_count

    # Normalised averages based on the available completed days.
    avg_per_week = avg_per_day * 7.0
    avg_per_month = avg_per_day * (365.2425 / 12.0)
    avg_per_year = avg_per_day * 365.2425

    consumption_candidates = [
        row
        for row in completed_rows
        if float(row["pellet_kg"] or 0) > 0
    ]

    max_consumption_row = (
        max(
            consumption_candidates,
            key=lambda row: float(row["pellet_kg"] or 0)
        )
        if consumption_candidates
        else None
    )

    output_candidates = [
        row
        for row in completed_rows
        if row["power_kw_avg"] is not None
        and float(row["power_kw_avg"] or 0) > 0
    ]

    max_output_row = (
        max(
            output_candidates,
            key=lambda row: float(row["power_kw_avg"])
        )
        if output_candidates
        else None
    )

    if max_consumption_row is not None:
        max_consumption = {
            "date": max_consumption_row["local_date"],
            "pellet_kg": float(
                max_consumption_row["pellet_kg"] or 0
            ),
            "outside_temp_avg": (
                float(max_consumption_row["outside_temp_avg"])
                if max_consumption_row["outside_temp_avg"] is not None
                else None
            )
        }
    else:
        max_consumption = None

    if max_output_row is not None:
        max_output = {
            "date": max_output_row["local_date"],
            "power_kw_avg": float(
                max_output_row["power_kw_avg"]
            ),
            "power_kw_max": (
                float(max_output_row["power_kw_max"])
                if max_output_row["power_kw_max"] is not None
                else None
            ),
            "power_avg": (
                float(max_output_row["power_avg"])
                if max_output_row["power_avg"] is not None
                else None
            ),
            "power_max": (
                float(max_output_row["power_max"])
                if max_output_row["power_max"] is not None
                else None
            ),
            "pellet_kg": float(
                max_output_row["pellet_kg"] or 0
            ),
            "outside_temp_avg": (
                float(max_output_row["outside_temp_avg"])
                if max_output_row["outside_temp_avg"] is not None
                else None
            )
        }
    else:
        max_output = None

    return {
        "timezone": get_timezone_name(),
        "period_days": days,
        "coverage": coverage,
        "total_kg_completed_days": total_kg,
        "averages": {
            "kg_per_day": avg_per_day,
            "kg_per_week": avg_per_week,
            "kg_per_month": avg_per_month,
            "kg_per_year": avg_per_year
        },
        "max_consumption": max_consumption,
        "max_output": max_output
    }


@app.get("/api/v1/consumption/pellets/hourly")
def pellet_consumption_hourly(
    hours: float = Query(24, gt=0, le=8760),
    start: str | None = Query(None),
    end: str | None = Query(None)
):

    if start and end:
        start_dt = datetime.fromisoformat(
            start.replace("Z", "+00:00")
        )
        end_dt = datetime.fromisoformat(
            end.replace("Z", "+00:00")
        )
    else:
        end_dt = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(hours=hours)

    rows = db.get_pellet_hours(
        start_dt.isoformat(),
        end_dt.isoformat()
    )

    return {
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "count": len(rows),
        "total_kg": sum(float(r["kg"]) for r in rows),
        "data": rows
    }


# ============================================================
# API: HISTORY
# ============================================================

@app.get("/api/v1/history")
def history(
    parameter: str = Query(...),
    hours: float = Query(
        24,
        gt=0,
        le=8760
    ),
    start: str | None = Query(None),
    end: str | None = Query(None),
    bucket_seconds: int | None = Query(
        None,
        gt=0
    )
):

    if start and end:

        start_dt = datetime.fromisoformat(
            start.replace("Z", "+00:00")
        )

        end_dt = datetime.fromisoformat(
            end.replace("Z", "+00:00")
        )

    else:

        end_dt = datetime.now(
            timezone.utc
        )

        start_dt = end_dt - timedelta(
            hours=hours
        )

    if start_dt >= end_dt:
        raise HTTPException(
            status_code=400,
            detail="start must be before end"
        )

    rows = db.get_history(
        [parameter],
        start_dt.isoformat(),
        end_dt.isoformat(),
        bucket_seconds=bucket_seconds
    )

    return {
        "parameter": parameter,
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "count": len(rows),
        "data": rows
    }


# ============================================================
# API: MULTI-PARAMETER HISTORY
# ============================================================

@app.get("/api/v1/history/multi")
def history_multi(
    parameters: str = Query(...),
    hours: float = Query(
        24,
        gt=0,
        le=8760
    ),
    start: str | None = Query(None),
    end: str | None = Query(None)
):

    parameter_list = [
        p.strip()
        for p in parameters.split(",")
        if p.strip()
    ]

    if not parameter_list:
        raise HTTPException(
            status_code=400,
            detail="No parameters specified"
        )

    if start and end:

        start_dt = datetime.fromisoformat(
            start.replace("Z", "+00:00")
        )

        end_dt = datetime.fromisoformat(
            end.replace("Z", "+00:00")
        )

    else:

        end_dt = datetime.now(
            timezone.utc
        )

        start_dt = end_dt - timedelta(
            hours=hours
        )

    if start_dt >= end_dt:
        raise HTTPException(
            status_code=400,
            detail="start must be before end"
        )

    # ---------------------------------------------------------
    # Dynamic downsampling
    # ---------------------------------------------------------
    #
    # Target roughly 1000 points per parameter.
    #
    # Short periods retain much more detail while longer periods
    # are aggressively reduced so the browser stays responsive.
    #
    duration_seconds = (
        end_dt - start_dt
    ).total_seconds()

    TARGET_POINTS = 1000

    bucket_seconds = max(
        1,
        int(
            duration_seconds /
            TARGET_POINTS
        )
    )

    # Use sensible bucket sizes rather than arbitrary values.
    bucket_sizes = [
        1,
        2,
        5,
        10,
        15,
        30,
        60,
        120,
        300,
        600,
        900,
        1800,
        3600,
        7200,
        10800,
        21600,
        43200,
        86400
    ]

    bucket_seconds = next(
        (
            size
            for size in bucket_sizes
            if size >= bucket_seconds
        ),
        bucket_sizes[-1]
    )

    # Raw history is stored once per minute, so buckets smaller
    # than 60 seconds cannot provide additional useful detail.
    bucket_seconds = max(
        bucket_seconds,
        60
    )

    # Keep short and medium history ranges compact enough for
    # fast browser rendering while retaining useful resolution.
    if duration_seconds > 12 * 3600:
        bucket_seconds = max(
            bucket_seconds,
            120
        )

    if duration_seconds > 24 * 3600:
        bucket_seconds = max(
            bucket_seconds,
            300
        )

    # Seven days or longer uses the pre-aggregated hourly cache.
    if duration_seconds >= 7 * 24 * 3600:
        bucket_seconds = max(
            bucket_seconds,
            3600
        )

    rows = db.get_history(
        parameter_list,
        start_dt.isoformat(),
        end_dt.isoformat(),
        bucket_seconds=bucket_seconds
    )

    return {
        "parameters": parameter_list,
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "count": len(rows),
        "bucket_seconds": bucket_seconds,
        "data": rows
    }


# ============================================================
# API: HISTORY PARAMETERS
# ============================================================

@app.get("/api/v1/history/parameters")
def history_parameters():

    return {
        "parameters": db.get_parameter_names()
    }


# ============================================================
# STARTUP
# ============================================================

@app.on_event("startup")
def startup():

    load_timezone_settings()
    load_network_watchdog_settings()
    load_cleaning_settings()
    load_advanced_timer_settings()
    load_weather_compensation_settings()
    load_home_assistant_settings()

    try:
        backfill_daily_stats()
    except Exception:
        logger.exception(
            "Daily stats startup backfill failed"
        )
    load_feeder_calibration()

    watchdog = threading.Thread(
        target=systemd_watchdog_loop,
        daemon=True
    )

    watchdog.start()

    network_monitor = threading.Thread(
        target=network_monitor_loop,
        daemon=True
    )

    network_monitor.start()

    network_reboot_watchdog = threading.Thread(
        target=network_reboot_watchdog_loop,
        daemon=True
    )

    network_reboot_watchdog.start()

    advanced_timer = threading.Thread(
        target=advanced_timer_loop,
        daemon=True
    )

    advanced_timer.start()

    # Tell systemd that Woody Monitor has completed startup.
    notify_socket = os.environ.get("NOTIFY_SOCKET")

    if notify_socket:
        try:
            if notify_socket.startswith("@"):
                notify_socket = "\0" + notify_socket[1:]

            sock = socket.socket(
                socket.AF_UNIX,
                socket.SOCK_DGRAM
            )

            sock.connect(notify_socket)
            sock.sendall(b"READY=1")
            sock.close()

            logger.info("systemd notified: READY=1")

        except Exception:
            logger.exception(
                "systemd READY notification failed"
            )

    collector = threading.Thread(
        target=collector_loop,
        daemon=True
    )

    history = threading.Thread(
        target=history_loop,
        daemon=True
    )

    pellet_hourly = threading.Thread(
        target=pellet_hourly_loop,
        daemon=True
    )

    history_hourly = threading.Thread(
        target=history_hourly_loop,
        daemon=True
    )

    feeder_retention = threading.Thread(
        target=feeder_retention_loop,
        daemon=True
    )

    collector.start()
    history.start()
    pellet_hourly.start()
    history_hourly.start()
    feeder_retention.start()

    mqtt_setup()

    mqtt_thread = threading.Thread(
        target=mqtt_publish_loop,
        daemon=True
    )

    mqtt_thread.start()

    logger.info(
        "Woody Monitor collector started"
    )

    logger.info(
        "Woody Monitor history writer started"
    )


# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":

    logger.info(
        "Starting Woody Monitor API "
        "on %s:%s",
        HOST,
        PORT
    )

    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        log_level="info"
    )
