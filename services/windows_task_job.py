"""Own a Windows task tree through its creation handles, not PID reopening."""
import ctypes
import time


class WindowsTaskJob:
    def __init__(self):
        import win32job
        self.api = win32job
        self.handle = win32job.CreateJobObject(None, '')
        try:
            info = win32job.QueryInformationJobObject(self.handle, win32job.JobObjectExtendedLimitInformation)
            info['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(self.handle, win32job.JobObjectExtendedLimitInformation, info)
        except Exception:
            self.close()
            raise

    def attach_and_resume(self, process):
        # The child is created suspended so it cannot spawn outside this job.
        self.api.AssignProcessToJobObject(self.handle, int(process._handle))
        resume = ctypes.WinDLL('ntdll').NtResumeProcess
        resume.argtypes = [ctypes.c_void_p]
        resume.restype = ctypes.c_long
        if resume(int(process._handle)) < 0:
            raise OSError('Could not resume the managed task')

    def terminate(self):
        self.api.TerminateJobObject(self.handle, 1)
        deadline = time.monotonic() + 5
        while self.api.QueryInformationJobObject(self.handle, self.api.JobObjectBasicAccountingInformation)['ActiveProcesses']:
            if time.monotonic() >= deadline:
                raise RuntimeError('Task job still owns active processes after termination')
            time.sleep(0.05)

    def close(self):
        self.handle.Close()
