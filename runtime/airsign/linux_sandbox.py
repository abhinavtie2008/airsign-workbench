"""Common Linux isolation settings for fixed, trusted fixtures."""

import ctypes
import errno
import os
from pathlib import Path
from typing import BinaryIO

BWRAP = "/usr/bin/bwrap"
PYTHON = "/usr/bin/python3.13"
LIBDIR = "/lib/x86_64-linux-gnu"
RUNTIME_PATHS = (
    "/usr/lib/python3.13",
    "/lib64/ld-linux-x86-64.so.2",
    *(
        LIBDIR + "/" + name
        for name in ("libc.so.6", "libm.so.6", "libz.so.1", "libexpat.so.1")
    ),
)


def _executable(path: str) -> bool:
    return Path(path).is_file() and os.access(path, os.X_OK)


def _libseccomp_available() -> bool:
    try:
        ctypes.CDLL("libseccomp.so.2")
    except OSError:
        return False
    return True


def _library_paths_available() -> bool:
    return all(Path(path).exists() for path in RUNTIME_PATHS)


def _user_namespaces_available() -> bool:
    try:
        if not Path("/proc/self/ns/user").exists():
            return False
        if int(Path("/proc/sys/user/max_user_namespaces").read_text().strip()) <= 0:
            return False
        clone = Path("/proc/sys/kernel/unprivileged_userns_clone")
        if clone.exists() and clone.read_text().strip() == "0":
            return False
    except (OSError, ValueError):
        return False
    return True


def sandbox_prerequisites() -> dict[str, bool]:
    """Report each test-fixture prerequisite without running or writing anything."""
    return {
        "bwrap": _executable(BWRAP),
        "python3.13": _executable(PYTHON),
        "libseccomp": _libseccomp_available(),
        "x86_64_library_paths": _library_paths_available(),
        "user_namespaces": _user_namespaces_available(),
    }


def socket_filter(output: BinaryIO) -> None:
    """Export a mandatory libseccomp filter for bwrap to load before exec."""
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ctypes.c_void_p
    allow = 0x7FFF0000
    deny = 0x00050000 | errno.EPERM
    ctx = ctypes.c_void_p(lib.seccomp_init(allow))
    if not ctx.value:
        raise RuntimeError("Cannot initialize seccomp")
    try:
        for name in (b"socket", b"socketpair", b"io_uring_setup"):
            nr = lib.seccomp_syscall_resolve_name(name)
            if nr < 0 or lib.seccomp_rule_add(ctx, deny, nr, 0) != 0:
                raise RuntimeError("Cannot install required rule")
        if (
            lib.seccomp_export_bpf(ctx, output.fileno()) != 0
            or not os.fstat(output.fileno()).st_size
        ):
            raise RuntimeError("Cannot export seccomp")
        output.seek(0)
    finally:
        lib.seccomp_release(ctx)


def python_mounts(executable: str = BWRAP) -> list[str]:
    args = [
        executable,
        "--unshare-user",
        "--unshare-pid",
        "--unshare-ipc",
        "--unshare-uts",
        "--disable-userns",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--new-session",
        "--die-with-parent",
    ]
    for path in (PYTHON, *RUNTIME_PATHS):
        args.extend(["--ro-bind", path, path])
    return args
