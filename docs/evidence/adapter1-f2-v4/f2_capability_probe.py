"""Design evidence for assumption A3 on THIS local filesystem only (not the target system, not a work server):
renameat2(RENAME_NOREPLACE) and flock SH/EX semantics, in a private temporary directory."""
import ctypes, errno, fcntl, json, os, subprocess, sys, tempfile
libc = ctypes.CDLL(None, use_errno=True)
SYS_renameat2 = {"x86_64": 316, "aarch64": 276}.get(os.uname().machine)
RENAME_NOREPLACE = 1
def renameat2(a, b, flags):
    r = libc.syscall(SYS_renameat2, -100, a.encode(), -100, b.encode(), flags)
    return 0 if r == 0 else ctypes.get_errno()
with tempfile.TemporaryDirectory(prefix="f2cap.") as d:
    A, B = os.path.join(d, "a"), os.path.join(d, "b")
    open(A, "w").write("a"); open(B, "w").write("b")
    e1 = renameat2(A, B, RENAME_NOREPLACE)            # target exists -> must fail EEXIST, both files intact
    intact = open(A).read() == "a" and open(B).read() == "b"
    os.unlink(B)
    e2 = renameat2(A, B, RENAME_NOREPLACE)            # target absent -> success, single name (no second link)
    nlink = os.stat(B).st_nlink
    lock = os.path.join(d, "catalog.lock")
    f1 = open(lock, "a+"); f2 = open(lock, "a+"); f3 = open(lock, "a+")
    fcntl.flock(f1, fcntl.LOCK_SH); fcntl.flock(f2, fcntl.LOCK_SH)         # two SH coexist
    try: fcntl.flock(f3, fcntl.LOCK_EX | fcntl.LOCK_NB); ex_while_sh = True
    except BlockingIOError: ex_while_sh = False
    f1.close(); f2.close()
    fcntl.flock(f3, fcntl.LOCK_EX | fcntl.LOCK_NB)                         # after release EX succeeds
    f4 = open(lock, "a+")
    try: fcntl.flock(f4, fcntl.LOCK_SH | fcntl.LOCK_NB); sh_while_ex = True
    except BlockingIOError: sh_while_ex = False
    fs = subprocess.run(["stat", "-f", "-c", "%T", d], capture_output=True, text=True).stdout.strip()
    r = dict(arch=os.uname().machine, fs_type=fs, noreplace_existing_errno=errno.errorcode.get(e1), both_intact=intact,
             noreplace_absent_ok=(e2 == 0), single_name_nlink=nlink, ex_blocked_while_sh=not ex_while_sh,
             sh_blocked_while_ex=not sh_while_ex, scope="local temp dir only; says nothing about the target filesystem")
    print(json.dumps(r))
    assert e1 == errno.EEXIST and intact and e2 == 0 and nlink == 1 and not ex_while_sh and not sh_while_ex
