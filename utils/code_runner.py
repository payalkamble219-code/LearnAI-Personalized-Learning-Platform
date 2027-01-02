"""Sandboxed execution of student Python code for the LearnAI playground.

Defense-in-depth layers:
1. AST static screening rejects dangerous imports, calls, and attribute access.
2. An audit-hook preamble (installed before user code runs) blocks file access
   outside the temp sandbox and Python install roots, network sockets,
   subprocesses, ctypes, and destructive os-level operations.
3. The child process gets a scrubbed environment (no secrets), an isolated
   interpreter (-I), a fresh temp working directory, and a wall-clock timeout.
4. On POSIX, RLIMIT_AS/RLIMIT_CPU provide memory and CPU ceilings.

This is best-effort isolation for an academic project, not a hardened
production sandbox. See README for the honest security statement.
"""

import ast
import os
import subprocess
import tempfile
import sys


_BLOCKED_MODULE_ROOTS = frozenset({
    "os", "sys", "subprocess", "socket", "requests", "urllib", "urllib3",
    "http", "ftplib", "smtplib", "telnetlib", "ctypes", "importlib",
    "builtins", "multiprocessing", "concurrent", "threading", "asyncio",
    "signal", "mmap", "pickle", "shelve", "dbm", "sqlite3", "pathlib",
    "io", "shutil", "glob", "tempfile", "zipfile", "tarfile", "gzip",
    "bz2", "lzma", "ssl", "webbrowser", "pty", "fcntl", "msvcrt",
    "winreg", "resource", "tkinter", "antigravity", "pip", "ensurepip",
    "venv", "distutils", "setuptools", "inspect", "pdb", "bdb", "code",
    "codeop", "profile", "cProfile", "trace", "nt", "posix", "termios",
    "socketserver", "_socket", "_ssl", "_winapi", "_posixsubprocess",
    "_multiprocessing", "_ctypes", "_sharedctypes", "_posixshmem",
})

_BLOCKED_NAMES = frozenset({
    "eval", "exec", "compile", "__import__", "breakpoint", "input",
    "open", "globals", "locals", "vars",
})

_BLOCKED_ATTRS = frozenset({
    "__class__", "__base__", "__bases__", "__subclasses__", "__globals__",
    "__code__", "__closure__", "__builtins__", "__import__", "__mro__",
    "__getattribute__",
    "system", "popen", "spawnl", "spawnv", "spawnlp", "spawnvp",
    "execl", "execv", "execve", "execvp", "execvpe", "posix_spawn",
    "kill", "killpg", "unlink", "rmdir", "removedirs", "chmod", "chown",
    "lchown", "symlink", "truncate", "utime", "mkdir", "makedirs",
    "listdir", "scandir", "startfile", "fork", "forkpty",
    "ctypes", "windll", "oledll", "pydll", "CDLL", "cdll", "PyDLL",
    "OleDLL", "_CFuncPtr", "_FuncPtr", "_Pointer", "_SimpleCData",
    "_dlltype", "_load_library",
})

_MAX_CODE_LENGTH = 20000
_DEFAULT_TIMEOUT_SECONDS = 10
_MAX_TIMEOUT_SECONDS = 10
_MAX_OUTPUT_CHARS = 10000


def screen_python_code(code: str) -> str | None:
    """Return a block reason, or None when the code passes the static screen."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        return f"Syntax error on line {exc.lineno}: {exc.msg}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in _BLOCKED_MODULE_ROOTS:
                    return f"importing '{alias.name}' is not allowed"
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                return "relative imports are not allowed"
            root = (node.module or "").split(".")[0]
            if root in _BLOCKED_MODULE_ROOTS:
                return f"importing '{node.module}' is not allowed"
        elif isinstance(node, ast.Name) and node.id in _BLOCKED_NAMES:
            return f"use of '{node.id}' is not allowed"
        elif isinstance(node, ast.Attribute) and node.attr in _BLOCKED_ATTRS:
            return f"access to '{node.attr}' is not allowed"
    return None


# Installed inside the child process before student code runs. Blocks file
# access outside the sandbox + Python roots, sockets, subprocesses, ctypes,
# and destructive filesystem operations at runtime (covers dynamic tricks the
# AST screen cannot see).
_SANDBOX_PREAMBLE = '''
import os as _sandbox_os
import sys as _sandbox_sys

_sandbox_temp = _sandbox_os.path.realpath(
    _sandbox_os.environ.get("LEARNAI_SANDBOX_DIR", ".")
)
_sandbox_project = _sandbox_os.path.realpath(
    _sandbox_os.environ.get("LEARNAI_PROJECT_ROOT", "")
) if _sandbox_os.environ.get("LEARNAI_PROJECT_ROOT") else None
_sandbox_roots = (_sandbox_temp,) + tuple(
    _sandbox_os.path.realpath(p)
    for p in {
        _sandbox_sys.base_prefix,
        _sandbox_sys.prefix,
        _sandbox_sys.exec_prefix,
        _sandbox_os.path.dirname(_sandbox_sys.executable),
    }
    if p
)
_sandbox_py_roots = tuple(_sandbox_roots[1:])


def _sandbox_allowed(path):
    try:
        real = _sandbox_os.path.realpath(_sandbox_os.fspath(path))
    except Exception:
        return False
    if _sandbox_project:
        if real == _sandbox_project or real.startswith(_sandbox_project + _sandbox_os.sep):
            return False
    return any(
        real == root or real.startswith(root + _sandbox_os.sep)
        for root in _sandbox_roots
    )


def _sandbox_trusted_file(path):
    try:
        real = _sandbox_os.path.realpath(path)
    except Exception:
        return False
    return any(
        real == root or real.startswith(root + _sandbox_os.sep)
        for root in _sandbox_py_roots
    )


try:
    import resource as _sandbox_resource
    _sandbox_resource.setrlimit(
        _sandbox_resource.RLIMIT_AS, (2147483648, 2147483648)
    )
    _sandbox_resource.setrlimit(
        _sandbox_resource.RLIMIT_CPU, (__CPU_LIMIT__, __CPU_LIMIT__)
    )
except Exception:
    pass


def _sandbox_hook(event, args):
    if event == "open":
        path = args[0] if args else ""
        if isinstance(path, (str, bytes, _sandbox_os.PathLike)) and not _sandbox_allowed(path):
            raise PermissionError("file access outside the sandbox is blocked")
        return
    if event.startswith("winreg."):
        if event.split(".", 1)[1] not in {
            "ConnectRegistry", "OpenKey", "QueryValue", "QueryInfoKey",
            "EnumKey", "EnumValue", "QueryReflectionKey",
        }:
            raise PermissionError("operation is blocked in the code playground")
        return
    if event.startswith((
        "socket.", "subprocess.", "shutil.", "pty.",
        "msvcrt.", "resource.", "webbrowser.",
    )):
        raise PermissionError("operation is blocked in the code playground")
    if event.startswith("ctypes."):
        frame = _sandbox_sys._getframe(1)
        while frame is not None:
            fname = (frame.f_code.co_filename or "").replace("\\\\", "/")
            if fname.startswith("<") or "/ctypes/" in fname:
                frame = frame.f_back
                continue
            if not _sandbox_trusted_file(fname):
                raise PermissionError(
                    "operation is blocked in the code playground"
                )
            return
        raise PermissionError("operation is blocked in the code playground")
    if event.startswith("os."):
        op = event[3:].split(".", 1)[0]
        if op in {
            "system", "exec", "execv", "execve", "execl", "execlp", "execvp",
            "execvpe", "spawnl", "spawnv", "spawnlp", "spawnvp", "posix_spawn",
            "fork", "forkpty", "kill", "killpg", "startfile",
        }:
            raise PermissionError("operation is blocked in the code playground")
        if op in {
            "remove", "unlink", "rmdir", "removedirs", "chmod", "chown",
            "lchown", "truncate", "utime", "mkdir", "makedirs",
        }:
            path = args[0] if args else None
            if not isinstance(path, (str, bytes, _sandbox_os.PathLike)) or not _sandbox_allowed(path):
                raise PermissionError("operation is blocked in the code playground")
        elif op in {"rename", "renames", "replace", "link", "symlink"}:
            paths = [
                a for a in args
                if isinstance(a, (str, bytes, _sandbox_os.PathLike))
            ]
            if len(paths) < 2 or not all(_sandbox_allowed(p) for p in paths):
                raise PermissionError("operation is blocked in the code playground")


_sandbox_sys.addaudithook(_sandbox_hook)
'''


def _interpreter_path() -> str | None:
    """Select a child interpreter without exposing secrets or project state.

    Prefer an explicit project-local venv on Windows/local runs. On POSIX,
    retain compatibility with a project-local venv, but also allow the
    Streamlit/host runtime interpreter (`sys.executable`) when it is an
    executable Python binary. Execution remains isolated in a scrubbed child
    environment with a temp working directory and audit-hook preamble.
    """
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.name == "nt":
        candidate = os.path.join(project_root, ".venv", "Scripts", "python.exe")
    else:
        candidate = os.path.join(project_root, ".venv", "bin", "python")
    if os.path.isfile(candidate):
        return candidate

    runtime = os.path.realpath(sys.executable) if sys.executable else ""
    if runtime and os.path.isfile(runtime):
        return runtime
    return None


def run_python_code_safely(code: str, timeout_seconds: int = 10):
    """Run student code in a screened, timed child process."""
    try:
        timeout_seconds = int(timeout_seconds)
    except (TypeError, ValueError):
        timeout_seconds = _DEFAULT_TIMEOUT_SECONDS
    timeout_seconds = max(1, min(timeout_seconds, _MAX_TIMEOUT_SECONDS))
    clean_code = (code or "").strip()
    if not clean_code:
        return {"returncode": 0, "stdout": "", "stderr": "", "executed": False}
    if len(clean_code) > _MAX_CODE_LENGTH:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": (
                f"Code is too large for the playground "
                f"({_MAX_CODE_LENGTH:,} character limit)."
            ),
            "executed": False,
        }

    blocked_reason = screen_python_code(clean_code)
    if blocked_reason:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": f"Blocked by the LearnAI safety filter: {blocked_reason}.",
            "executed": False,
        }

    interpreter = _interpreter_path()
    if not interpreter:
        return {
            "returncode": None,
            "stdout": "",
            "stderr": (
                "The playground is unavailable because no secure Python "
                "child interpreter is available in this environment."
            ),
            "executed": False,
        }

    with tempfile.TemporaryDirectory(prefix="learnai-python-") as temp_dir:
        script_path = os.path.join(temp_dir, "main.py")
        sandbox_preamble = _SANDBOX_PREAMBLE.replace(
            "__CPU_LIMIT__", str(timeout_seconds)
        )
        with open(script_path, "w", encoding="utf-8") as file_handle:
            file_handle.write(sandbox_preamble + "\n" + clean_code)
        safe_env = {
            "HOME": temp_dir,
            "PATH": os.environ.get("PATH", ""),
            "USERPROFILE": temp_dir,
            "TMP": temp_dir,
            "TEMP": temp_dir,
            "LEARNAI_SANDBOX_DIR": temp_dir,
            "LEARNAI_PROJECT_ROOT": os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        }
        try:
            result = subprocess.run(
                [interpreter, "-I", script_path],
                cwd=temp_dir,
                env=safe_env,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
                start_new_session=True,
            )
            stdout = result.stdout[:_MAX_OUTPUT_CHARS]
            stderr = result.stderr[:_MAX_OUTPUT_CHARS]
            return {
                "returncode": result.returncode,
                "stdout": stdout,
                "stderr": stderr,
                "executed": True,
            }
        except subprocess.TimeoutExpired:
            return {
                "returncode": 124,
                "stdout": "",
                "stderr": f"Execution timed out after {timeout_seconds} seconds.",
                "executed": True,
            }
        except OSError as exc:
            return {
                "returncode": None,
                "stdout": "",
                "stderr": (
                    "The playground could not start its isolated Python "
                    f"process ({type(exc).__name__})."
                ),
                "executed": False,
            }
