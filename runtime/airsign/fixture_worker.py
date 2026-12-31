"""Fixed worker executed by the system Python inside the disposable sandbox."""

import errno
import os
import socket
import sys
import unittest


def isolated() -> bool:
    if os.path.exists("/proc/self") or not os.statvfs("/").f_flag & os.ST_RDONLY:
        return False
    try:
        with socket.socket():
            return False
    except OSError as exc:
        return exc.errno == errno.EPERM


def check(fixed: bool) -> int:
    if not isolated():
        return 2
    sample = "  air  \t sign  "
    actual = " ".join(sample.split()) if fixed else sample.strip()
    try:
        unittest.TestCase().assertEqual(actual, "air sign")
    except AssertionError:
        return 1
    return 0


def main() -> int:
    if sys.argv[1:] not in (["baseline"], ["fixed"]) or not isolated():
        return 2
    child = os.fork()
    if child == 0:
        try:
            code = check(sys.argv[1] == "fixed")
        except BaseException:
            os._exit(2)
        os._exit(code)
    waited, status = os.waitpid(child, 0)
    if waited != child:
        return 2
    print(f"{sys.argv[1]} {os.waitstatus_to_exitcode(status)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
