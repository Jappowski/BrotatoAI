"""Windows idle prevention scoped to the current training worker thread."""
import ctypes
import os

CONTINUOUS = 0x80000000
SYSTEM_REQUIRED = 1
DISPLAY_REQUIRED = 2


class Awake:
    def __init__(self):
        self.api = None
        self.active = False
        self.attempted = False

    def begin(self):
        if self.attempted or os.name != "nt":
            return
        self.attempted = True
        self.api = ctypes.WinDLL("kernel32").SetThreadExecutionState
        self.api.argtypes = [ctypes.c_uint32]
        self.api.restype = ctypes.c_uint32
        self.active = bool(self.api(CONTINUOUS | SYSTEM_REQUIRED | DISPLAY_REQUIRED))
        if not self.active:
            print("Windows declined the request to keep the computer and display awake.")

    def end(self):
        if self.active:
            self.api(CONTINUOUS)
            self.active = False
