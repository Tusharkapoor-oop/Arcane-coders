"""Windows Job Object limits for the local code-execution sandbox.

The candidate process is created suspended, assigned to a Job Object (memory,
CPU, active-process and kill-on-close limits), and only then resumed. Starting
the process suspended closes the window in which untrusted code could execute
or spawn children before the limits were attached.
"""
from __future__ import annotations

import contextlib
import ctypes
import os
import subprocess
import sys
from typing import Any

WINDOWS_JOB_MEMORY_BYTES = 1024 * 1024 * 1024
WINDOWS_JOB_CPU_SECONDS = 8
_CREATE_SUSPENDED = 0x00000004


def _create_windows_job() -> tuple[Any, Any] | None:
    """Create a Windows Job Object limiting child memory, CPU time and processes.

    Windows has no ``resource`` rlimits. Without a job object a candidate can
    allocate gigabytes before the wall-clock timeout fires. Returns
    ``(kernel32, job_handle)`` or ``None`` when unavailable.
    """
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        class _BasicLimit(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class _IoCounters(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class _ExtendedLimit(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", _BasicLimit),
                ("IoInfo", _IoCounters),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = ctypes.c_void_p
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.SetInformationJobObject.restype = wintypes.BOOL
        kernel32.SetInformationJobObject.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return None
        info = _ExtendedLimit()
        info.BasicLimitInformation.LimitFlags = (
            0x00000004  # JOB_OBJECT_LIMIT_JOB_TIME
            | 0x00000008  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            | 0x00000100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
            | 0x00000200  # JOB_OBJECT_LIMIT_JOB_MEMORY
            | 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        info.BasicLimitInformation.ActiveProcessLimit = 1
        info.BasicLimitInformation.PerJobUserTimeLimit = int(WINDOWS_JOB_CPU_SECONDS * 10_000_000)
        info.ProcessMemoryLimit = WINDOWS_JOB_MEMORY_BYTES
        info.JobMemoryLimit = WINDOWS_JOB_MEMORY_BYTES
        ok = kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            kernel32.CloseHandle(job)
            return None
        return kernel32, job
    except Exception:  # noqa: BLE001 - any failure means the job object is unavailable
        return None


def _resume_process(process_handle: int) -> bool:
    """Resume a process created with ``CREATE_SUSPENDED`` via ntdll.

    ``ResumeThread`` needs the primary thread handle, which ``subprocess`` does
    not expose; ``NtResumeProcess`` resumes every thread of the process.
    """
    try:
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtResumeProcess.restype = ctypes.c_long
        ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
        return int(ntdll.NtResumeProcess(ctypes.c_void_p(process_handle))) == 0
    except Exception:  # noqa: BLE001 - treat resume failure as fail-closed
        return False


def run_with_job_object(
    argv: list[str], kwargs: dict[str, Any], timeout: float
) -> tuple[bool, bool, str | None, int | None]:
    """Run ``argv`` inside a Job Object.

    Returns ``(handled, timed_out, error, returncode)``. ``handled`` is False
    only when no Job Object could be created (non-Windows host or API failure),
    in which case the caller falls back to a plain subprocess.
    """
    if os.name != "nt":
        return False, False, None, None
    job = _create_windows_job()
    if job is None:
        return False, False, None, None
    kernel32, job_handle = job
    proc: subprocess.Popen[bytes] | None = None
    try:
        try:
            executable = getattr(sys, "_base_executable", None) or argv[0]
            proc = subprocess.Popen([executable, *argv[1:]], creationflags=_CREATE_SUSPENDED, **kwargs)
        except Exception as exc:  # noqa: BLE001
            return True, False, f"could not start sandbox: {exc}", None
        handle = getattr(proc, "_handle", None)
        if handle is None:
            return True, False, "could not enforce sandbox limits", None
        try:
            assigned = kernel32.AssignProcessToJobObject(job_handle, int(handle))
        except Exception as exc:  # noqa: BLE001
            return True, False, f"could not enforce sandbox limits: {exc}", None
        if not assigned:
            # Never fall back to a second execution after the candidate process
            # has already started: fail closed instead.
            return True, False, "could not enforce sandbox limits", None
        if not _resume_process(int(handle)):
            return True, False, "could not resume the sandbox process", None
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            return True, True, None, None
        except Exception as exc:  # noqa: BLE001
            return True, False, f"sandbox execution failed: {exc}", None
        return True, False, None, returncode
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
        kernel32.CloseHandle(job_handle)
