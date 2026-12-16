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


def describe(index: int, desc_name: str, vendor_id: int, device_id: int, vram: int, flags: int) -> dict:
    # Adaptadores da Microsoft (Basic Render, Basic Display, vídeo do Hyper-V) não são placas de vídeo de verdade
    software = bool(flags & _FLAG_SOFTWARE) or vendor_id == 0x1414
    return {"index": index, "name": desc_name.strip(), "vendor": VENDORS.get(vendor_id, "outro"),
            "vendor_id": f"{vendor_id:04X}", "vram_mb": round(vram / 1048576), "software": software}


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
                    out.append(describe(i, d.Description, d.VendorId, d.DeviceId, d.DedicatedVideoMemory, d.Flags))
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


if __name__ == "__main__":  # diagnóstico: python -m app.dxgi
    import json

    print(json.dumps(adapters(include_software=True), ensure_ascii=False, indent=1))
