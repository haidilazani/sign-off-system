"""Encloses a subsystem in a macOS sandbox, so a bug or a hostile PDF cannot reach the vault or the network.

Paths are handed to the profile as parameters, never pasted into it: a folder name holding quotes or
parentheses stays a folder name and cannot become a rule.
"""
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"

# Later rules win. Mach services are closed because `open`, `osascript` and launchd use them to make some
# other, unsandboxed program act for this one. The names left open are user lookup and system logging.
# No forking: a subsystem needs no child processes, and one could outlive the kill at lock.
# The *_extended calls create a file with an access list already on it, which file-write-acl does not stop.
# kern.proc* holds the arguments and environment of every process of this user (KERN_PROCARGS2).
BASE = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write-data (literal "/dev/null"))
(deny mach-lookup mach-register mach-priv*)
(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo") (global-name "com.apple.logd"))
(deny appleevent-send)
(deny ipc-posix* ipc-sysv*)
(allow ipc-posix-shm-read* (ipc-posix-name "apple.shm.notification_center"))
(deny process-fork)
(deny process-info*)
(allow process-info* (target self))
(deny sysctl-read (sysctl-name-prefix "kern.proc"))
(deny signal)
(allow signal (target self))
(deny syscall-unix (syscall-number SYS_open_extended SYS_umask_extended SYS_chmod_extended SYS_fchmod_extended
    SYS_mkfifo_extended SYS_mkdir_extended))
(deny file-read-data file-read-xattr)
(allow file-read-data (literal "/"))
"""

# What Python and the system libraries read to start and run. No folder here holds a user's files:
# /System/Volumes is another name for the whole disk, and /usr/local holds Homebrew's data on Intel Macs.
SYSTEM_FOLDERS = ("/System/Library", "/System/Cryptexes", "/System/Volumes/Preboot/Cryptexes", "/usr/lib",
                  "/usr/share", "/usr/bin", "/usr/sbin", "/usr/libexec", "/bin", "/sbin", "/private/var/db/dyld",
                  "/private/var/db/timezone", "/private/etc/ssl")
SYSTEM_FILES = ("/dev/null", "/dev/zero", "/dev/random", "/dev/urandom", "/dev/dtracehelper", "/private/etc/hosts",
                "/private/etc/localtime", "/private/etc/passwd", "/private/etc/protocols", "/private/etc/services",
                "/private/etc/resolv.conf", "/private/var/run/resolv.conf")

# IPv4 TCP only: over an IPv6 socket, ::ffff:127.0.0.1 slips past the localhost rule and reaches every local port.
# Do not swap in `tcp4`: with that filter the localhost deny silently stops working (measured on macOS 26).
# mDNSResponder is the system's DNS client; without its socket no name resolves.
INTERNET = """(allow network-outbound (require-all (socket-domain AF_INET) (remote tcp "*:*")))
(deny network-outbound (remote tcp "localhost:*"))
(allow network-outbound (literal "/private/var/run/mDNSResponder"))
(allow mach-lookup (global-name "com.apple.SystemConfiguration.DNSConfiguration")
    (global-name "com.apple.SystemConfiguration.configd"))
"""


PYTHON = {Path(p) for p in (sys.prefix, sys.exec_prefix, sys.base_prefix, sys.base_exec_prefix)}


def _python_folders() -> list[Path]:
    """The Python that runs the hub, its packages, and the libraries Homebrew links it to."""
    found = {p.resolve() for p in PYTHON}
    for folder in list(found):
        if "Cellar" in folder.parts:
            brew = Path(*folder.parts[:folder.parts.index("Cellar")])
            found |= {brew / "Cellar", brew / "opt", brew / "etc" / "openssl@3", brew / "etc" / "ca-certificates"}
    return sorted(found)


def _checked(path: Path) -> Path:
    """The absolute path, refused when a link in it could have been planted by a subsystem.

    Links that belong to root, such as /tmp, are part of macOS. Any other could widen the profile.
    """
    path = Path(os.path.abspath(path))
    for step in (*reversed(path.parents), path):
        try:
            found = step.lstat()
        except FileNotFoundError:
            break  # nothing below it exists either
        if stat.S_ISLNK(found.st_mode) and found.st_uid != 0:
            raise ValueError("A sandbox folder is, or is inside, a symbolic link")
    return path.resolve()


def _command(argv: list[str], *, model_ports: list[int], readable: list[Path], writable: list[Path],
             hidden: list[Path], internet: bool) -> list[str]:
    rules, params = [BASE], []

    def param(path: Path) -> str:
        name = f"P{len(params) // 2}"
        params.extend(["-D", f"{name}={path}"])
        return f'(param "{name}")'

    if internet:
        rules.append(INTERNET)
    for port in model_ports:
        if not 0 < int(port) < 65536:
            raise ValueError("A model port must be between 1 and 65535")
        rules.append(f'(allow network-outbound (remote tcp "localhost:{int(port)}"))')
    rules += [f'(allow file-read-data (literal "{p}"))' for p in SYSTEM_FILES]
    rules += [f'(allow file-read-data (subpath "{p}"))' for p in SYSTEM_FOLDERS]
    # Python's own folders are always in, and Homebrew reaches them through links, so those are not checked
    for path in (*_python_folders(), *(_checked(p) for p in readable if Path(p) not in PYTHON)):
        rules.append(f"(allow file-read-data file-read-xattr (subpath {param(path)}))")
    for path in map(_checked, writable):
        name = param(path)
        # Not the folder itself: replaced by a link, it would widen the profile of the next start
        rules.append(f"(allow file-read-data file-read-xattr (subpath {name}))\n"
                     f"(allow file-write* (require-all (subpath {name}) (require-not (literal {name}))))\n"
                     # An access list or a locked flag would keep the hub from emptying the folder
                     f"(deny file-write-acl file-write-flags (subpath {name}))")
    for path in map(_checked, hidden):  # last, so hidden wins even inside a writable folder
        # Spelled out: a rule for file-read-data beats a later one for file-read*
        rules.append("(deny file-read* file-read-data file-read-metadata file-read-xattr file-write* "
                     f"(subpath {param(path)}))")
    return [SANDBOX_EXEC, *params, "-p", "\n".join(rules), *argv]


_works = False


def available() -> bool:
    """Whether the sandbox works here. It has to allow a harmless command and really block a read.

    Only success is remembered: a probe that timed out on a busy computer says nothing about the next one.
    """
    global _works
    if _works or sys.platform != "darwin" or not Path(SANDBOX_EXEC).exists():
        return _works
    try:
        with tempfile.TemporaryDirectory() as folder:
            plain, secret = Path(folder, "plain"), Path(folder, "secret")
            for path in (plain, secret):
                path.write_text("probe", encoding="utf-8")

            def can_read(path: Path) -> bool:
                command = _command(["/bin/cat", str(path)], model_ports=[], readable=[plain], writable=[],
                                   hidden=[], internet=False)
                return subprocess.run(command, timeout=10, stdin=subprocess.DEVNULL,
                                      capture_output=True).returncode == 0
            _works = can_read(plain) and not can_read(secret)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return _works


def wrap(argv: list[str], *, model_ports: list[int], readable: list[Path], writable: list[Path],
         hidden: list[Path], internet: bool = False) -> list[str]:
    """The command that runs `argv` enclosed. Unchanged when there is no working sandbox: check available().

    ValueError when a path is, or passes through, a link that someone other than root made.
    """
    if not available():
        return argv
    return _command(argv, model_ports=model_ports, readable=readable, writable=writable, hidden=hidden,
                    internet=internet)
