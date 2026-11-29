"""The command line: run the gateway in the foreground, or start, stop and check it as a background daemon.

    lmp [run]              serve in this console until Ctrl-C
    lmp start              serve in the background; returns once it is listening
    lmp stop               stop the background gateway and everything it started
    lmp status             whether it is running, its pid and its log
    lmp models             the models each harness lists, as /v1/models would; the gateway need not be running

A daemon is known by its port: its pid and console output are in ~/.lmp/daemon/PORT.pid and PORT.log, so `stop` and
`status` work from any folder. It reads ~/.lmp/config.toml unless --config points elsewhere. It listens on [proxy] host
and port from config.toml, 127.0.0.1 and 8797 when it sets neither; --host and --port take priority. `status`, `stop`
and the tray read the same two, so give them any --host or --port that `start` was given.
"""
import argparse
import asyncio
import contextlib
import ipaddress
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request

from .home import HOME

STATE = HOME / "daemon"
READY = 30                   # seconds `start` waits for the port to answer
WINDOWS = sys.platform == "win32"


def pid_file(port):
    return STATE / f"{port}.pid"


@contextlib.contextmanager
def serialized(port):
    """One start or stop on PORT at a time: two at once could each find no gateway, start one apiece, and leave the
    pid file naming the one that lost the port, so the one serving could not be stopped."""
    STATE.mkdir(parents=True, exist_ok=True)
    with open(STATE / f"{port}.lock", "ab") as handle, locked(handle):
        yield


@contextlib.contextmanager
def locked(handle):
    """Hold an exclusive lock on the open file HANDLE, waiting for another process to let go of it."""
    if WINDOWS:
        import msvcrt
        # Byte 0 stands for the file; locking it past the end is allowed, so an empty file can be locked too.
        handle.seek(0)
        while True:
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                time.sleep(0.01)
        try:
            yield
        finally:
            handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            handle.flush()
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def log_file(port):
    return STATE / f"{port}.log"


def alive(pid):
    """Whether the process is still running. On Windows os.kill would terminate it, so ask the kernel instead."""
    if pid <= 0:
        return False
    if WINDOWS:
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = ctypes.c_ulong()
        ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel.CloseHandle(handle)
        return bool(ok) and code.value == 259          # STILL_ACTIVE
    if hasattr(os, "waitid"):
        try:
            # kill(pid, 0) still succeeds for our exited child until Popen reaps it.
            if os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                return False
        except ChildProcessError:  # not our child, or already reaped
            pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def born(pid):
    """When the process started, in the kernel's own units, so a pid reused by another process is told apart;
    None where that cannot be read."""
    if WINDOWS:
        import ctypes
        kernel = ctypes.windll.kernel32
        handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        times = [ctypes.c_ulonglong() for _ in range(4)]
        ok = kernel.GetProcessTimes(handle, *map(ctypes.byref, times))
        kernel.CloseHandle(handle)
        return times[0].value if ok else None
    try:  # Linux and macOS alike
        started = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True).stdout
    except OSError:
        return None
    return " ".join(started.split()) or None


DEFAULT_HOST, DEFAULT_PORT = "127.0.0.1", 8797
DEFAULT_KEY = "lm-proxy"  # the API key when neither the environment nor config.toml sets one


def configured(args):
    """ARGS with the --host and --port the command line left out (None) filled in from config.toml's [proxy] host and
    port, else the defaults. A config.toml that is missing sets neither; one that cannot be read is a ValueError."""
    path = pathlib.Path(args.config)
    try:
        proxy = tomllib.loads(path.read_text(encoding="utf-8")).get("proxy", {}) if path.exists() else {}
    except (OSError, tomllib.TOMLDecodeError) as problem:
        raise ValueError(f"cannot read {path}: {problem}") from None
    host = proxy.get("host", DEFAULT_HOST) if args.host is None else args.host
    port = proxy.get("port", DEFAULT_PORT) if args.port is None else args.port
    if not isinstance(host, str) or not host:
        raise ValueError(f"[proxy] host in {path} must be an address in quotes, such as \"0.0.0.0\"")
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError(f"[proxy] port in {path} must be a whole number from 1 to 65535")
    return argparse.Namespace(**{**vars(args), "host": host, "port": port})


def key(config):
    """The key the gateway wants, as it reads it: GATEWAY_API_KEY, else config.toml's [proxy] api_key, else lm-proxy."""
    path = pathlib.Path(config)
    try:
        proxy = tomllib.loads(path.read_text(encoding="utf-8")).get("proxy", {}) if path.exists() else {}
    except (OSError, tomllib.TOMLDecodeError):
        proxy = {}
    found = os.environ.get("GATEWAY_API_KEY") or proxy.get("api_key") or ""
    return found.strip() if isinstance(found, str) and found.strip() else DEFAULT_KEY


def asked(args, path, method="GET"):
    """The gateway's JSON answer at PATH, asked with its key. A refused key or a gateway that does not answer is an
    OSError, saying which."""
    base = url(args.host, args.port).removesuffix("/v1")
    request = urllib.request.Request(base + path, method=method, data=b"" if method == "POST" else None,
                                     headers={"Authorization": f"Bearer {key(args.config)}"})
    try:
        with urllib.request.urlopen(request, timeout=5) as reply:
            return json.load(reply)
    except urllib.error.HTTPError as problem:
        if problem.code == 401:
            raise OSError("the gateway refused the key in config.toml (or GATEWAY_API_KEY)") from None
        raise OSError(f"the gateway answered {problem.code}") from None
    except ValueError:
        raise OSError("the gateway's answer was not JSON") from None


def reachable(host):
    """The address to connect to for a gateway bound to HOST: a wildcard is reached on loopback."""
    return {"0.0.0.0": "127.0.0.1", "::": "::1", "": "127.0.0.1"}.get(host, host)


def loopback(host):
    """Whether HOST is reachable only from this machine."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def url(host, port):
    host = reachable(host)
    return f"http://[{host}]:{port}/v1" if ":" in host else f"http://{host}:{port}/v1"


def listening(host, port):
    """Whether something accepts connections on the port. A bare connect, so the gateway logs no refused request."""
    try:
        socket.create_connection((reachable(host), port), timeout=2).close()
    except OSError:
        return False
    return True


def running(port):
    """The daemon's pid when its pid file names a live process that started when the daemon did, else None;
    a stale pid file is removed."""
    path = pid_file(port)
    try:
        pid, _, started = path.read_text().strip().partition(" ")
        pid = int(pid)
    except (OSError, ValueError):
        return None
    # A start time that cannot be read is no match: a pid alone may be another process's by now.
    now = born(pid) if alive(pid) else None
    if now is not None and started == str(now):
        return pid
    path.unlink(missing_ok=True)
    return None


def spawn(argv, out):
    """Start argv detached from this console, so it outlives the shell that started it."""
    common = dict(stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True)
    if not WINDOWS:
        return subprocess.Popen(argv, start_new_session=True, **common)
    # No window, its own process group, and out of the caller's job object where the job allows it, so closing
    # the terminal (or the tool that ran `start`) does not take the gateway with it.
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(argv, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **common)
    except OSError:
        return subprocess.Popen(argv, creationflags=flags, **common)


def python():
    """The interpreter to run the gateway with. Started from the tray, this process is pythonw.exe, which has no
    console streams of its own, so the gateway gets python.exe beside it; spawn() still gives it no window."""
    exe = pathlib.Path(sys.executable)
    console = exe.with_name("python.exe")
    return str(console) if exe.name.lower() == "pythonw.exe" and console.exists() else sys.executable


def start(args):
    with serialized(args.port):
        return started(args)


def started(args):
    pid = running(args.port)
    if pid:
        print(f"already running on port {args.port}, pid {pid}")
        return 0
    if listening(args.host, args.port):
        print(f"port {args.port} is already in use by something this command did not start")
        return 1
    STATE.mkdir(parents=True, exist_ok=True)
    config = str(pathlib.Path(args.config).resolve())
    argv = [python(), "-m", "lmp", "run", "--host", args.host, "--port", str(args.port),
            "--config", config]
    with open(log_file(args.port), "a", encoding="utf-8") as out:
        out.write(f"\n==== start {time.strftime('%Y-%m-%d %H:%M:%S')} in {os.getcwd()}\n")
        out.flush()
        child = spawn(argv, out)
    pid_file(args.port).write_text(f"{child.pid} {born(child.pid)}")
    deadline = time.monotonic() + READY
    while time.monotonic() < deadline:
        if child.poll() is not None:
            pid_file(args.port).unlink(missing_ok=True)
            print(f"the gateway exited with code {child.returncode}; see {log_file(args.port)}")
            return 1
        if listening(args.host, args.port):
            print(f"started on {url(args.host, args.port)}, pid {child.pid}; log {log_file(args.port)}")
            return 0
        time.sleep(0.3)
    kill(child.pid)
    pid_file(args.port).unlink(missing_ok=True)
    print(f"pid {child.pid} was not answering on port {args.port} after {READY}s, so it was stopped; "
          f"see {log_file(args.port)}")
    return 1


def kill(pid):
    """Stop the gateway at PID and everything it started, and wait for it to go."""
    try:
        if WINDOWS:
            # /T takes the Claude children with it; Windows has no SIGTERM to let the gateway close them itself.
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            os.killpg(pid, signal.SIGTERM)             # aiohttp shuts down cleanly on SIGTERM
        for _ in range(50):
            if not alive(pid):
                return
            time.sleep(0.2)
        if not WINDOWS:
            os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass  # the group already exited
    except PermissionError:
        if WINDOWS or alive(pid):
            raise  # on macOS, signalling a group with only an exited child can return EPERM


def stop(args):
    with serialized(args.port):
        return stopped(args)


def stopped(args):
    pid = running(args.port)
    if not pid:
        print(f"not running on port {args.port}")
        return 0
    kill(pid)
    pid_file(args.port).unlink(missing_ok=True)
    print(f"stopped pid {pid}")
    return 0


def status(args):
    pid = running(args.port)
    if pid:
        answer = "listening" if listening(args.host, args.port) else "NOT answering"
        print(f"running on port {args.port}, pid {pid}, {answer}; log {log_file(args.port)}")
        return 0
    print(f"not running on port {args.port}")
    return 3


def listed():
    """{provider: its model names, or the exception that kept it from listing them}, asking the harnesses now rather
    than the gateway, so it answers whether the gateway runs or not."""
    import aiohttp
    from . import gateway

    async def asked():
        os.makedirs(gateway.WORKDIR, exist_ok=True)
        async with aiohttp.ClientSession() as gateway.HTTP:
            return await asyncio.gather(*(lister() for lister in gateway.LISTERS.values()), return_exceptions=True)
    return dict(zip(gateway.LISTERS, asyncio.run(asked())))


def models(args):
    """Print every model the harnesses list, one provider/NAME a line, asking them now rather than the gateway.
    Exit 0 when each answered, 1 when one could not (the rest are still printed), 3 when none did."""
    found_all = listed()
    failed = 0
    for provider, found in found_all.items():
        if isinstance(found, BaseException):
            print(f"{provider}: {type(found).__name__}: {found}", file=sys.stderr)
            failed += 1
            continue
        for name in found:
            print(f"{provider}/{name}")
    return 3 if failed == len(found_all) else int(bool(failed))


def main(argv=None):
    parser = argparse.ArgumentParser(prog="lmp", description=__doc__.split("\n")[0])
    parser.add_argument("command", nargs="?", default="run", choices=("run", "start", "stop", "status", "models"))
    parser.add_argument("--host", help="address to listen on, e.g. 0.0.0.0 for every interface "
                                       "(default: [proxy] host in config.toml, else 127.0.0.1)")
    parser.add_argument("--port", type=int, help="port to listen on (default: [proxy] port in config.toml, else 8797)")
    parser.add_argument("--config", default=str(HOME / "config.toml"), help="settings file (default: ~/.lmp/config.toml)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    if args.command == "models":
        return models(args)
    try:
        args = configured(args)
    except ValueError as problem:
        print(problem, file=sys.stderr)
        return 2
    if args.command == "run":
        from .gateway import serve
        return serve(args.host, args.port, args.config)
    return {"start": start, "stop": stop, "status": status}[args.command](args)
