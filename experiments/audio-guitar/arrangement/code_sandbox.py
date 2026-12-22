import ctypes
import json
import math
import resource
import subprocess
import sys
import threading

_LIBRARY = "/System/Library/Frameworks/JavaScriptCore.framework/JavaScriptCore"
_MAX_INPUT = 8 * 1024 * 1024
_MAX_OUTPUT = 8 * 1024 * 1024
_MAX_RESIDENT_BYTES = 512 * 1024 * 1024


class SandboxError(RuntimeError):
    pass


def execute_arrangement_code(code: str, context: dict, *, timeout_seconds: float = 10):
    """Run JavaScript against JSON context, returning result or events as JSON."""
    if sys.platform != "darwin":
        raise SandboxError("The JavaScriptCore execution environment requires macOS")
    if "\x00" in code:
        raise SandboxError("JavaScript source contains a null byte")
    if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 60:
        raise ValueError("timeout_seconds must be between 0 and 60")
    payload = json.dumps({"code": code, "context": context}, allow_nan=False).encode()
    if len(payload) > _MAX_INPUT:
        raise SandboxError("Sandbox input exceeds the size limit")
    with subprocess.Popen(
        [sys.executable, "-I", __file__, str(math.ceil(timeout_seconds))],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={"JSC_useJIT": "false", "JSC_gcMaxHeapSize": "268435456"},
    ) as process:
        stop_monitor = threading.Event()
        memory_exceeded = threading.Event()
        monitor = threading.Thread(
            target=_monitor_memory, args=(process, stop_monitor, memory_exceeded)
        )
        monitor.start()
        try:
            stdout, stderr = process.communicate(payload, timeout=timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.communicate()
            raise SandboxError("JavaScript execution timed out") from exc
        finally:
            stop_monitor.set()
            monitor.join()
    if memory_exceeded.is_set():
        raise SandboxError("JavaScript exceeded the resident memory limit")
    if process.returncode:
        detail = stderr.decode(errors="replace")[:2000].strip()
        raise SandboxError(
            f"JavaScript execution failed: {detail or process.returncode}"
        )
    try:
        return json.loads(stdout)
    except ValueError as exc:
        raise SandboxError("JavaScript did not produce valid JSON") from exc


def _monitor_memory(process, stop_monitor, memory_exceeded):
    # macOS does not enforce RLIMIT_AS. PROC_PIDTASKINFO reports virtual and
    # resident sizes as the first two uint64 fields of struct proc_taskinfo.
    info = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    info.argtypes = (
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint64,
        ctypes.c_void_p,
        ctypes.c_int,
    )
    info.restype = ctypes.c_int
    task = (ctypes.c_uint64 * 12)()
    while not stop_monitor.wait(0.02):
        if info(process.pid, 4, 0, task, ctypes.sizeof(task)) != ctypes.sizeof(task):
            return
        if task[1] > _MAX_RESIDENT_BYTES:
            memory_exceeded.set()
            process.kill()
            return


def _run_worker(payload):
    lib = ctypes.CDLL(_LIBRARY)
    p = ctypes.c_void_p

    def bind(name, restype, *argtypes):
        function = getattr(lib, name)
        function.restype = restype
        function.argtypes = argtypes
        return function

    make_context = bind("JSGlobalContextCreate", p, p)
    make_string = bind("JSStringCreateWithUTF8CString", p, ctypes.c_char_p)
    release_context = bind("JSGlobalContextRelease", None, p)
    release_string = bind("JSStringRelease", None, p)
    evaluate = bind("JSEvaluateScript", p, p, p, p, p, ctypes.c_int, ctypes.POINTER(p))
    json_string = bind(
        "JSValueCreateJSONString", p, p, p, ctypes.c_uint, ctypes.POINTER(p)
    )
    as_string = bind("JSValueToStringCopy", p, p, p, ctypes.POINTER(p))
    string_length = bind("JSStringGetLength", ctypes.c_size_t, p)
    max_bytes = bind("JSStringGetMaximumUTF8CStringSize", ctypes.c_size_t, p)
    copy_bytes = bind("JSStringGetUTF8CString", ctypes.c_size_t, p, p, ctypes.c_size_t)

    ctx = make_context(None)

    def read_string(value):
        try:
            if string_length(value) > _MAX_OUTPUT:
                raise SandboxError("JavaScript output exceeds the size limit")
            size = max_bytes(value)
            buf = ctypes.create_string_buffer(size)
            count = copy_bytes(value, buf, size)
            if count - 1 > _MAX_OUTPUT:
                raise SandboxError("JavaScript output exceeds the size limit")
            return bytes(buf[: count - 1])
        finally:
            release_string(value)

    def run(source):
        script = make_string(source.encode())
        exception = p()
        try:
            value = evaluate(ctx, script, None, None, 1, ctypes.byref(exception))
        finally:
            release_string(script)
        if exception:
            message = as_string(ctx, exception, None)
            raise SandboxError(
                read_string(message).decode(errors="replace")[:1000]
                if message
                else "JavaScript exception"
            )
        return value

    try:
        # A fresh JavaScriptCore context has ECMAScript facilities only. No
        # Python objects, shell APIs, file access or network APIs are installed.
        encoded = json.dumps(json.dumps(payload["context"], allow_nan=False))
        run(
            f"globalThis.context = JSON.parse({encoded}); delete globalThis.WebAssembly;"
        )
        value = run(
            "(function(context) {\n"
            + payload["code"]
            + "\n; if (typeof result !== 'undefined') return result; "
            + "if (typeof events !== 'undefined') return events; "
            + "})(globalThis.context)"
        )
        exception = p()
        output = json_string(ctx, value, 0, ctypes.byref(exception))
        if exception or not output:
            raise SandboxError(
                "JavaScript must return JSON-compatible result or events"
            )
        return read_string(output)
    finally:
        release_context(ctx)


if __name__ == "__main__":
    try:
        cpu = int(sys.argv[1])
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        payload = json.loads(sys.stdin.buffer.read(_MAX_INPUT + 1))
        sys.stdout.buffer.write(_run_worker(payload))
    except Exception as error:
        sys.stderr.write(str(error)[:2000])
        sys.exit(1)
