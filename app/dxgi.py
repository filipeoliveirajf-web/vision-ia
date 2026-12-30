"""Placas de vídeo na ordem do Windows (DXGI), que é a ordem do `device_id` do DirectML.

O ONNX Runtime com DirectML abre a placa `device_id` com `IDXGIFactory::EnumAdapters1(device_id)`. Essa ordem não é
a do `nvidia-smi` nem, garantidamente, a do WMI (Win32_VideoController): num computador com vídeo integrado e placa
dedicada, a posição 0 pode ser o vídeo integrado. Aqui a lista vem da mesma chamada, para qualquer fabricante
(NVIDIA, AMD, Intel...). Só biblioteca padrão (ctypes); fora do Windows, ou se algo falhar, devolve lista vazia.
"""
from __future__ import annotations

import ctypes
import logging
import os
import re
import threading
import time

log = logging.getLogger("vision-ia")

VENDORS = {0x10DE: "nvidia", 0x1002: "amd", 0x1022: "amd", 0x8086: "intel", 0x1414: "microsoft", 0x5143: "qualcomm"}
_FLAG_SOFTWARE = 0x2                 # DXGI_ADAPTER_FLAG_SOFTWARE ("Microsoft Basic Render Driver")
_NOT_FOUND = 0x887A0002              # DXGI_ERROR_NOT_FOUND: fim da lista
# vtable: IUnknown (0-2), IDXGIObject (3-6), IDXGIFactory (7-11), IDXGIFactory1.EnumAdapters1 = 12
_ENUM_ADAPTERS1 = 12
# vtable: IUnknown (0-2), IDXGIObject (3-6), IDXGIAdapter (7-9), IDXGIAdapter1.GetDesc1 = 10
_GET_DESC1 = 10
_RELEASE = 2


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16), ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_ubyte * 8)]


class _LUID(ctypes.Structure):
    _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]


class _DESC1(ctypes.Structure):  # DXGI_ADAPTER_DESC1
    _fields_ = [("Description", ctypes.c_wchar * 128), ("VendorId", ctypes.c_uint32), ("DeviceId", ctypes.c_uint32),
                ("SubSysId", ctypes.c_uint32), ("Revision", ctypes.c_uint32),
                ("DedicatedVideoMemory", ctypes.c_size_t), ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t), ("AdapterLuid", _LUID), ("Flags", ctypes.c_uint32)]


# IID_IDXGIFactory1 = {770aae78-f26f-4dba-a829-253c83d1b387}
_IID_FACTORY1 = _GUID(0x770AAE78, 0xF26F, 0x4DBA, (ctypes.c_ubyte * 8)(0xA8, 0x29, 0x25, 0x3C, 0x83, 0xD1, 0xB3, 0x87))


def _method(obj: ctypes.c_void_p, index: int, *argtypes):
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)  # type: ignore[attr-defined]
    return proto(vtbl[index])


def _release(obj: ctypes.c_void_p):
    if obj:
        _method(obj, _RELEASE)(obj)


def luid_key(high: int, low: int) -> str:
    """LUID do adaptador como aparece nos contadores de desempenho do Windows (luid_0xALTO_0xBAIXO)."""
    return f"luid_0x{high & 0xFFFFFFFF:08x}_0x{low & 0xFFFFFFFF:08x}"


def describe(index: int, desc_name: str, vendor_id: int, device_id: int, vram: int, flags: int,
             luid: tuple[int, int] = (0, 0)) -> dict:
    # Adaptadores da Microsoft (Basic Render, Basic Display, vídeo do Hyper-V) não são placas de vídeo de verdade
    software = bool(flags & _FLAG_SOFTWARE) or vendor_id == 0x1414
    return {"index": index, "name": desc_name.strip(), "vendor": VENDORS.get(vendor_id, "outro"),
            "vendor_id": f"{vendor_id:04X}", "vram_mb": round(vram / 1048576), "software": software,
            "luid": luid_key(*luid)}


def directml_disponivel() -> bool:
    """O DirectML precisa do DirectX 12, que só vem do Windows 10 / Server 2016 em diante. Sem ele, abrir uma sessão
    com o DirectML pode derrubar o processo: a IA vai direto para o processador."""
    if os.name != "nt":
        return True
    return os.path.exists(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "d3d12.dll"))


def adapters(include_software: bool = False) -> list[dict]:
    """Placas na ordem do DirectML: index (o device_id), name, vendor, vram_mb (memória dedicada), software."""
    if os.name != "nt":
        return []
    out: list[dict] = []
    factory = ctypes.c_void_p()
    try:
        dxgi = ctypes.WinDLL("dxgi")  # type: ignore[attr-defined]
        if dxgi.CreateDXGIFactory1(ctypes.byref(_IID_FACTORY1), ctypes.byref(factory)) != 0 or not factory:
            return []
        enum = _method(factory, _ENUM_ADAPTERS1, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p))
        for i in range(32):
            adapter = ctypes.c_void_p()
            hr = enum(factory, i, ctypes.byref(adapter)) & 0xFFFFFFFF
            if hr == _NOT_FOUND or hr != 0 or not adapter:
                break
            try:
                d = _DESC1()
                if _method(adapter, _GET_DESC1, ctypes.POINTER(_DESC1))(adapter, ctypes.byref(d)) == 0:
                    out.append(describe(i, d.Description, d.VendorId, d.DeviceId, d.DedicatedVideoMemory, d.Flags,
                                           (d.AdapterLuid.HighPart, d.AdapterLuid.LowPart)))
            finally:
                _release(adapter)
    except Exception as e:  # noqa: BLE001 — sem a lista, quem chama usa o comportamento anterior
        log.warning("não foi possível listar as placas de vídeo pelo DXGI: %s", e)
        return []
    finally:
        _release(factory)
    return out if include_software else [a for a in out if not a["software"]]


def preferred(adapters_list: list[dict] | None = None) -> int | None:
    """device_id da placa com mais memória de vídeo dedicada (a placa dedicada, e não o vídeo integrado)."""
    hw = [a for a in (adapters() if adapters_list is None else adapters_list) if not a["software"]]
    if not hw:
        return None
    return max(hw, key=lambda a: (a["vram_mb"], -a["index"]))["index"]


def index_of(vendor: str, adapters_list: list[dict] | None = None) -> int | None:
    """device_id da placa do fabricante com mais memória de vídeo (None se não houver)."""
    hw = [a for a in (adapters() if adapters_list is None else adapters_list) if not a["software"] and a["vendor"] == vendor]
    return preferred(hw) if hw else None


# ------------------------------------------------------------------ uso em tempo real (qualquer fabricante)
# Os mesmos contadores do Gerenciador de Tarefas: "GPU Engine" (uso de cada motor da placa, por processo) e
# "GPU Adapter Memory" (memória em uso). Valem para NVIDIA, AMD e Intel; o nvidia-smi continua para a temperatura.
_PDH_FMT = 0x00000200 | 0x00008000   # PDH_FMT_DOUBLE | PDH_FMT_NOCAP100
_PDH_MORE_DATA = 0x800007D2
_LUID_RE = re.compile(r"(luid_0x[0-9a-f]{8}_0x[0-9a-f]{8})", re.I)
_ENG_RE = re.compile(r"(luid_0x[0-9a-f]{8}_0x[0-9a-f]{8}_phys_\d+_eng_\d+)", re.I)


class _PdhValue(ctypes.Structure):  # PDH_FMT_COUNTERVALUE (CStatus + união de 8 bytes)
    _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]


class _PdhItem(ctypes.Structure):  # PDH_FMT_COUNTERVALUE_ITEM_W
    _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PdhValue)]


def aggregate(engines: dict[str, float], dedicated: dict[str, float], shared: dict[str, float]) -> dict[str, dict]:
    """Junta os contadores por placa (LUID). O uso da placa é o do motor mais ocupado (soma dos processos em cada
    motor), como no Gerenciador de Tarefas."""
    por_motor: dict[str, float] = {}
    for inst, v in engines.items():
        m = _ENG_RE.search(inst)
        if m:
            k = m.group(1).lower()
            por_motor[k] = por_motor.get(k, 0.0) + max(0.0, v)
    out: dict[str, dict] = {}
    for eng, v in por_motor.items():
        luid = _LUID_RE.search(eng).group(1).lower()  # type: ignore[union-attr]
        d = out.setdefault(luid, {"util": 0.0, "mem_used_mb": None, "shared_used_mb": None})
        d["util"] = max(d["util"], min(100.0, v))
    for src, key in ((dedicated, "mem_used_mb"), (shared, "shared_used_mb")):
        for inst, v in src.items():
            m = _LUID_RE.search(inst)
            if m:
                d = out.setdefault(m.group(1).lower(), {"util": None, "mem_used_mb": None, "shared_used_mb": None})
                d[key] = round((d[key] or 0.0) + v / 1048576, 1)
    for d in out.values():
        if d["util"] is not None:
            d["util"] = round(d["util"], 1)
    return out


class _Pdh:
    """Consulta PDH aberta (os contadores de uso precisam de duas leituras; a consulta é refeita a cada 5 minutos
    para pegar processos novos)."""
    PATHS = {"eng": r"\GPU Engine(*)\Utilization Percentage", "ded": r"\GPU Adapter Memory(*)\Dedicated Usage",
             "sha": r"\GPU Adapter Memory(*)\Shared Usage"}

    def __init__(self):
        self.lock = threading.Lock()
        self.query = None
        self.counters: dict = {}
        self.opened = 0.0
        self.cache = (0.0, {})
        self.pdh = None

    def _close(self):
        if self.query and self.pdh:
            self.pdh.PdhCloseQuery(self.query)
        self.query, self.counters = None, {}

    def _open(self) -> bool:
        self._close()
        if self.pdh is None:
            self.pdh = ctypes.WinDLL("pdh")  # type: ignore[attr-defined]
            self.pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_void_p)]
            self.pdh.PdhAddEnglishCounterW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_size_t,
                                                       ctypes.POINTER(ctypes.c_void_p)]
            self.pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
            self.pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
            self.pdh.PdhGetFormattedCounterArrayW.argtypes = [ctypes.c_void_p, ctypes.c_uint32,
                                                              ctypes.POINTER(ctypes.c_uint32),
                                                              ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p]
            for f in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData", "PdhCloseQuery",
                      "PdhGetFormattedCounterArrayW"):
                getattr(self.pdh, f).restype = ctypes.c_uint32
        q = ctypes.c_void_p()
        if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
            return False
        self.query = q
        for k, path in self.PATHS.items():
            c = ctypes.c_void_p()
            if self.pdh.PdhAddEnglishCounterW(q, path, 0, ctypes.byref(c)) == 0:
                self.counters[k] = c
        if not self.counters:
            self._close()
            return False
        self.pdh.PdhCollectQueryData(q)
        time.sleep(0.25)  # segunda leitura: o uso é a diferença entre as duas
        self.opened = time.time()
        return True

    def _array(self, counter) -> dict[str, float]:
        size, count = ctypes.c_uint32(0), ctypes.c_uint32(0)
        rc = self.pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT, ctypes.byref(size), ctypes.byref(count), None)
        if rc != _PDH_MORE_DATA or not size.value:
            return {}
        buf = (ctypes.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(counter, _PDH_FMT, ctypes.byref(size), ctypes.byref(count), buf):
            return {}
        items = ctypes.cast(buf, ctypes.POINTER(_PdhItem))
        return {items[i].szName: items[i].FmtValue.doubleValue for i in range(count.value)
                if items[i].szName and items[i].FmtValue.CStatus in (0, 1)}

    def read(self) -> dict[str, dict]:
        with self.lock:
            if time.time() - self.cache[0] < 2:
                return self.cache[1]
            out: dict = {}
            try:
                if self.query is None or time.time() - self.opened > 300:
                    self._open()
                if self.query is not None and self.pdh.PdhCollectQueryData(self.query) == 0:
                    get = lambda k: self._array(self.counters[k]) if k in self.counters else {}  # noqa: E731
                    out = aggregate(get("eng"), get("ded"), get("sha"))
            except Exception as e:  # noqa: BLE001 — sem contadores, o painel mostra "indisponível"
                log.debug("contadores de placa de vídeo indisponíveis: %s", e)
                self._close()
            self.cache = (time.time(), out)
            return out


_pdh = _Pdh()


def usage() -> dict[str, dict]:
    """Uso (%) e memória em uso (MB) de cada placa, pelo LUID (vazio fora do Windows ou sem os contadores)."""
    if os.name != "nt":
        return {}
    return _pdh.read()


def nvidia_match(adapter: dict, found: list[dict], smi: list[dict]) -> dict:
    """Linha do nvidia-smi da mesma placa (temperatura), casada pelo nome quando ele é único nas duas listas."""
    if adapter.get("vendor") != "nvidia":
        return {}
    name = adapter["name"]
    if sum(1 for a in found if a["name"] == name) != 1:
        return {}
    same = [g for g in smi if g.get("name") == name]
    return same[0] if len(same) == 1 else {}


def adapters_with_usage(adapters_list: list[dict] | None = None) -> list[dict]:
    """Placas na ordem do DirectML com util, mem_used_mb e shared_used_mb (None quando o Windows não informa)."""
    lst = adapters() if adapters_list is None else adapters_list
    u = usage() if lst else {}
    return [{**a, **u.get(a.get("luid", ""), {"util": None, "mem_used_mb": None, "shared_used_mb": None})}
            for a in lst]


if __name__ == "__main__":  # diagnóstico: python -m app.dxgi
    import json

    print(json.dumps(adapters_with_usage(adapters(include_software=True)), ensure_ascii=False, indent=1))
