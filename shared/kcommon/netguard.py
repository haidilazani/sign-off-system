"""Stops this process from talking to anything but this computer.

It catches mistakes and well-behaved libraries. Native code, child processes and hostile code can get
round it, so the OS sandbox around each subsystem is the real boundary.
"""
import ipaddress
import socket
import sys

_CONNECT = {"socket.connect", "socket.sendto", "socket.sendmsg"}
_RESOLVE = {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}
_locked = False


class NetworkBlocked(OSError):
    """Something tried to leave this computer. The message never says where to: that could be content."""


def is_loopback(host) -> bool:
    """True only for the exact name `localhost` and loopback IP addresses, so `localhost.evil.com` is out."""
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("latin-1")
    if not isinstance(host, str):
        return False
    if host.lower() == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


def _check_address(sock, address) -> None:
    if address is None or sock.family == getattr(socket, "AF_UNIX", None):
        return  # already connected (that was checked), or a local socket file
    if sock.family not in (socket.AF_INET, socket.AF_INET6) or not (
            isinstance(address, tuple) and address and is_loopback(address[0])):
        raise NetworkBlocked("Network access is blocked: only this computer is allowed")


def _check_name(host) -> None:
    if host is not None and not is_loopback(host):  # None means "this computer"
        raise NetworkBlocked("Name lookup is blocked: only this computer is allowed")


def _hook(event: str, args: tuple) -> None:
    if event in _CONNECT:
        _check_address(args[0], args[1])
    elif event in _RESOLVE:
        _check_name(args[0])
    elif event == "socket.getnameinfo":
        _check_name(args[0][0])


def _check_first(method: str, address_of) -> None:
    """The audit event fires after Python has looked up a host name, so check once more before that."""
    original = getattr(socket.socket, method)

    def checked(self, *args):
        _check_address(self, address_of(args))
        return original(self, *args)
    setattr(socket.socket, method, checked)


def lock_down(*, allow_internet: bool = False) -> None:
    """Block everything but loopback for the rest of this process. It cannot be undone."""
    global _locked
    if allow_internet or _locked:
        return
    sys.addaudithook(_hook)
    _check_first("connect", lambda a: a[0] if a else None)
    _check_first("connect_ex", lambda a: a[0] if a else None)
    _check_first("sendto", lambda a: a[-1] if len(a) > 1 else None)
    if hasattr(socket.socket, "sendmsg"):  # not on Windows
        _check_first("sendmsg", lambda a: a[3] if len(a) > 3 else None)
    _locked = True
