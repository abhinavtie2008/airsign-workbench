"""Common Linux isolation settings for fixed, trusted fixtures."""

import ctypes
import errno
import os
from typing import BinaryIO

BWRAP = "/usr/bin/bwrap"
PYTHON = "/usr/bin/python3.13"
LIBDIR = "/lib/x86_64-linux-gnu"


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
    for path in (
        PYTHON,
        "/usr/lib/python3.13",
        "/lib64/ld-linux-x86-64.so.2",
        *(
            LIBDIR + "/" + name
            for name in ("libc.so.6", "libm.so.6", "libz.so.1", "libexpat.so.1")
        ),
    ):
        args.extend(["--ro-bind", path, path])
    return args
