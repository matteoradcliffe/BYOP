"""Pytest plugin that permits local IPC/loopback and rejects external sockets."""

from __future__ import annotations

import ipaddress
import socket


_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex
_create_connection = socket.create_connection
ATTEMPTS: list[object] = []


def _local(address: object) -> bool:
    if isinstance(address, str):
        return True
    try:
        host = address[0]  # type: ignore[index]
        return str(host).casefold() == "localhost" or ipaddress.ip_address(host).is_loopback
    except (IndexError, TypeError, ValueError):
        return False


def _guard_connect(sock, address):
    if _local(address):
        return _connect(sock, address)
    ATTEMPTS.append(address)
    raise AssertionError(f"External network attempt blocked: {address!r}")


def _guard_connect_ex(sock, address):
    if _local(address):
        return _connect_ex(sock, address)
    ATTEMPTS.append(address)
    raise AssertionError(f"External network attempt blocked: {address!r}")


def _guard_create(address, *args, **kwargs):
    if _local(address):
        return _create_connection(address, *args, **kwargs)
    ATTEMPTS.append(address)
    raise AssertionError(f"External network attempt blocked: {address!r}")


socket.socket.connect = _guard_connect
socket.socket.connect_ex = _guard_connect_ex
socket.create_connection = _guard_create


def pytest_sessionfinish(session, exitstatus):
    del session, exitstatus
    print(f"\nNETWORK_BLOCK_EXTERNAL_ATTEMPTS={len(ATTEMPTS)}")
