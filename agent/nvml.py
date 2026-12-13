"""NVIDIA GPU readings through the driver's own library (nvml.dll), loaded once.

`nvidia-smi` costs a new process per reading (tens of milliseconds of CPU on Windows, every few
seconds, also while the engine is generating). NVML answers the same questions in microseconds from
the already-loaded driver. When the library is missing or fails, callers fall back to nvidia-smi.
"""
import ctypes
import os
import threading
import time
from pathlib import Path

_lock = threading.Lock()
_lib = None        # ctypes library once initialised; False when unavailable
_handles = []


class _Utilization(ctypes.Structure):
    _fields_ = [('gpu', ctypes.c_uint), ('memory', ctypes.c_uint)]


class _Memory(ctypes.Structure):
    _fields_ = [('total', ctypes.c_ulonglong), ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


class _MemoryV2(ctypes.Structure):
    # v2 separates the driver's reserved memory from "used", as nvidia-smi shows it.
    _fields_ = [('version', ctypes.c_uint), ('total', ctypes.c_ulonglong), ('reserved', ctypes.c_ulonglong),
                ('free', ctypes.c_ulonglong), ('used', ctypes.c_ulonglong)]


def _load():
    global _lib, _handles
    if _lib is not None:
        return _lib
    _lib = False
    if os.name != 'nt':
        return _lib
    system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'nvml.dll'
    legacy = Path(os.environ.get('ProgramFiles', r'C:\Program Files')) / 'NVIDIA Corporation' / 'NVSMI' / 'nvml.dll'
    for candidate in (system, legacy):
        if not candidate.is_file():
            continue
        try:
            lib = ctypes.WinDLL(str(candidate))
            if lib.nvmlInit_v2() != 0:
                continue
            count = ctypes.c_uint()
            if lib.nvmlDeviceGetCount_v2(ctypes.byref(count)) != 0:
                continue
            handles = []
            for index in range(count.value):
                handle = ctypes.c_void_p()
                if lib.nvmlDeviceGetHandleByIndex_v2(index, ctypes.byref(handle)) == 0:
                    handles.append(handle)
            if handles:
                _lib, _handles = lib, handles
                break
        except (OSError, AttributeError):
            continue
    return _lib


def profile():
    """Every NVIDIA device as nvidia-smi's profile query reports it (name, driver, total VRAM in MiB,
    CUDA capability), or None when NVML is not available. Microseconds instead of a ~1.5 s process,
    which matters at start-up: the engine recommendation needs it before the window can be served."""
    with _lock:
        lib = _load()
        if not lib:
            return None
        driver = ctypes.create_string_buffer(96)
        driver_text = driver.value.decode('ascii', 'replace') if lib.nvmlSystemGetDriverVersion(driver, 96) == 0 else ''
        result = []
        for handle in _handles:
            name, memory = ctypes.create_string_buffer(96), _Memory()
            major, minor = ctypes.c_int(), ctypes.c_int()
            if lib.nvmlDeviceGetName(handle, name, 96) != 0 or not name.value:
                continue
            vram = int(memory.total // 2**20) if lib.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)) == 0 else 0
            try:
                capability = float(f'{major.value}.{minor.value}') if lib.nvmlDeviceGetCudaComputeCapability(
                    handle, ctypes.byref(major), ctypes.byref(minor)) == 0 else None
            except AttributeError:
                capability = None
            result.append({'name': name.value.decode('utf-8', 'replace'), 'vendor': 'NVIDIA', 'driver': driver_text,
                           'vram_mib': vram or None, 'cuda_capability': capability, 'source': 'nvml'})
        return result or None


_energy = {}       # handle value -> (monotonic seconds, total energy in mJ) of the energy window start
_power_cache = {}  # handle value -> latest computed watts over >= 0.4 s window
_power_limit = {}  # handle value -> max plausible watts (1.35 * enforced/management limit, or 800 W)


def _max_watts(lib, handle):
    cached = _power_limit.get(handle.value)
    if cached is not None:
        return cached
    max_mw = 0
    lo_mw, hi_mw = ctypes.c_uint(), ctypes.c_uint()
    fn_constraints = getattr(lib, 'nvmlDeviceGetPowerManagementLimitConstraints', None)
    if fn_constraints and fn_constraints(handle, ctypes.byref(lo_mw), ctypes.byref(hi_mw)) == 0:
        if 5_000 <= hi_mw.value <= 1_500_000:
            max_mw = max(max_mw, hi_mw.value)
    limit_mw = ctypes.c_uint()
    for fn_name in ('nvmlDeviceGetEnforcedPowerLimit', 'nvmlDeviceGetPowerManagementLimit', 'nvmlDeviceGetPowerManagementDefaultLimit'):
        fn = getattr(lib, fn_name, None)
        if fn and fn(handle, ctypes.byref(limit_mw)) == 0 and 5_000 <= limit_mw.value <= 1_500_000:
            max_mw = max(max_mw, limit_mw.value)
    result = (max_mw / 1000.0) * 1.35 if max_mw else 800.0
    _power_limit[handle.value] = result
    return result


def _power(lib, handle):
    """GPU power draw in watts, guarded against both idle instant-power spikes (590 W on some laptop GPUs)
    and broken total-energy counters (330–420 W at 0% on RTX 4050 Laptop drivers). Any reading above
    1.35x the GPU's own enforced power limit is discarded."""
    ceiling = _max_watts(lib, handle)
    power = ctypes.c_uint()
    try:
        if lib.nvmlDeviceGetPowerUsage(handle, ctypes.byref(power)) == 0:
            instant = round(power.value / 1000.0, 2)
            if 0.0 <= instant <= ceiling:
                _power_cache[handle.value] = instant
                return instant
    except AttributeError:
        pass
    energy, now = ctypes.c_ulonglong(), time.monotonic()
    try:
        ok = lib.nvmlDeviceGetTotalEnergyConsumption(handle, ctypes.byref(energy)) == 0
    except AttributeError:
        ok = False  # older driver
    if ok:
        prior = _energy.get(handle.value)
        if prior is None:
            _energy[handle.value] = (now, energy.value)
            return _power_cache.get(handle.value)
        dt = now - prior[0]
        if dt >= 0.4 and energy.value >= prior[1]:
            watts = round((energy.value - prior[1]) / dt / 1000, 2)
            _energy[handle.value] = (now, energy.value)
            if 0.0 <= watts <= ceiling:
                _power_cache[handle.value] = watts
                return watts
            return None
        if energy.value < prior[1]:
            _energy[handle.value] = (now, energy.value)
        return _power_cache.get(handle.value)
    return None


def sample():
    """The most-used NVIDIA device as {'name','util','vram_mib','vram_total_mib','temp','power'},
    or None when NVML is not available (use nvidia-smi then)."""
    with _lock:
        lib = _load()
        if not lib:
            return None
        devices = []
        for handle in _handles:
            name = ctypes.create_string_buffer(96)
            util, memory, temp = _Utilization(), _Memory(), ctypes.c_uint()
            device = {'name': name.value.decode('utf-8', 'replace') if lib.nvmlDeviceGetName(handle, name, 96) == 0 else '',
                      'util': float(util.gpu) if lib.nvmlDeviceGetUtilizationRates(handle, ctypes.byref(util)) == 0 else None,
                      'vram_mib': None, 'vram_total_mib': None,
                      'temp': float(temp.value) if lib.nvmlDeviceGetTemperature(handle, 0, ctypes.byref(temp)) == 0 else None,
                      'power': _power(lib, handle)}
            v2 = _MemoryV2(version=ctypes.sizeof(_MemoryV2) | (2 << 24))
            try:
                ok_v2 = lib.nvmlDeviceGetMemoryInfo_v2(handle, ctypes.byref(v2)) == 0
            except AttributeError:
                ok_v2 = False  # older driver
            if ok_v2:
                device['vram_mib'], device['vram_total_mib'] = float(v2.used // 2**20), float(v2.total // 2**20)
            elif lib.nvmlDeviceGetMemoryInfo(handle, ctypes.byref(memory)) == 0:
                device['vram_mib'], device['vram_total_mib'] = float(memory.used // 2**20), float(memory.total // 2**20)
            devices.append(device)
        return max(devices, key=lambda d: d['vram_mib'] or 0) if devices else None
