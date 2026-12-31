"""A local model server and the runners it starts belong to one process tree."""

import os
import signal
import subprocess
import uuid


class OwnedModelProcess:
    def __init__(self, command, env):
        self._job = None
        self._process = None
        if os.name != "nt":
            self._process = subprocess.Popen(
                command, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True,
            )
            self.pid = self._process.pid
            return

        import win32con
        import win32job
        import win32process

        job = win32job.CreateJobObject(None, "Local\\TechConnector-" + uuid.uuid4().hex)
        try:
            info_class = win32job.JobObjectExtendedLimitInformation
            limits = win32job.QueryInformationJobObject(job, info_class)
            limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(job, info_class, limits)
            # Assign before running any server code, so even its first child is owned.
            proc, thread, pid, _ = win32process.CreateProcess(
                None, subprocess.list2cmdline(command), None, None, False,
                win32con.CREATE_SUSPENDED | win32con.CREATE_NO_WINDOW,
                env, None, win32process.STARTUPINFO(),
            )
            try:
                win32job.AssignProcessToJobObject(job, proc)
                win32process.ResumeThread(thread)
            except BaseException:
                win32process.TerminateProcess(proc, 1)
                proc.Close()
                raise
            finally:
                thread.Close()
            self._process = proc
            self.pid = pid
            self._job = job
        except BaseException:
            job.Close()
            raise

    def running(self):
        if self._process is None:
            return False
        if os.name == "nt":
            import win32event
            return win32event.WaitForSingleObject(self._process, 0) == win32event.WAIT_TIMEOUT
        return self._process.poll() is None

    def close(self):
        if self._process is None:
            return
        if os.name == "nt":
            self._job.Close()
            self._process.Close()
        else:
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self._process.wait(timeout=1)
        self._process = None
