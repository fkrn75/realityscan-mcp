"""
RealityScan MCP - 설정 / 실행파일 자동탐지

RealityScan(구 RealityCapture)는 헤드리스 CLI 로 자동화한다. 여기서는
RealityScan.exe 경로를 아래 우선순위로 해석한다:

  1. 환경변수 REALITYSCAN_EXE          (실행파일 절대경로)
  2. 환경변수 REALITYSCAN_HOME\\RealityScan.exe
  3. C:\\Program Files\\Epic Games\\RealityScan*\\RealityScan.exe (최고 버전)
  4. 레거시 RealityCapture 설치 경로

미설치 환경에서도 import 는 절대 깨지지 않는다(도구 등록·check_connection 안전).
"""

import os
import glob
import ctypes
from ctypes import Structure, c_uint, c_void_p, byref, create_string_buffer

# 실행파일 후보(글롭). 버전 폴더가 여러 개면 문자열 역순 정렬로 최신을 고른다.
_GLOBS = [
    r"C:\Program Files\Epic Games\RealityScan*\RealityScan.exe",
    r"C:\Program Files\Epic Games\RealityScan\RealityScan.exe",
    r"C:\Program Files\Capturing Reality\RealityScan\RealityScan.exe",
    r"C:\Program Files\Capturing Reality\RealityCapture\RealityCapture.exe",
    r"C:\Program Files\Epic Games\RealityCapture*\RealityCapture.exe",
]


def _first_existing(paths):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


def find_executable():
    """RealityScan.exe 경로를 해석. 없으면 None."""
    env_exe = os.environ.get("REALITYSCAN_EXE")
    if env_exe and os.path.isfile(env_exe):
        return env_exe

    home = os.environ.get("REALITYSCAN_HOME")
    if home:
        cand = _first_existing([
            os.path.join(home, "RealityScan.exe"),
            os.path.join(home, "RealityCapture.exe"),
        ])
        if cand:
            return cand

    matches = []
    for pat in _GLOBS:
        matches.extend(glob.glob(pat))
    # 최신 버전 우선(RealityScan_2.2 > RealityScan_2.1 …), RealityScan 이 RealityCapture 보다 우선
    matches = sorted(set(matches), key=lambda p: ("realityscan" not in p.lower(), p), reverse=False)
    # 위 정렬은 realityscan 을 앞쪽에 두되, 같은 부류면 경로 내림차순으로 최신 폴더 선택
    rs = sorted([m for m in matches if "realityscan" in m.lower()], reverse=True)
    rc = sorted([m for m in matches if "realityscan" not in m.lower()], reverse=True)
    ordered = rs + rc
    return _first_existing(ordered)


# ── Windows 파일 버전 읽기 (pywin32 의존 없이 ctypes 로) ──────────────────
class _FixedFileInfo(Structure):
    _fields_ = [
        ("dwSignature", c_uint), ("dwStrucVersion", c_uint),
        ("dwFileVersionMS", c_uint), ("dwFileVersionLS", c_uint),
        ("dwProductVersionMS", c_uint), ("dwProductVersionLS", c_uint),
        ("dwFileFlagsMask", c_uint), ("dwFileFlags", c_uint),
        ("dwFileOS", c_uint), ("dwFileType", c_uint),
        ("dwFileSubtype", c_uint), ("dwFileDateMS", c_uint),
        ("dwFileDateLS", c_uint),
    ]


def file_version(path):
    """실행파일의 제품 버전 문자열(예: '2.1.1.119166'). 실패 시 None."""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if not size:
            return None
        buf = create_string_buffer(size)
        ver.GetFileVersionInfoW(path, 0, size, buf)
        ptr = c_void_p()
        length = c_uint()
        if not ver.VerQueryValueW(buf, "\\", byref(ptr), byref(length)):
            return None
        ffi = ctypes.cast(ptr, ctypes.POINTER(_FixedFileInfo)).contents
        ms, ls = ffi.dwProductVersionMS, ffi.dwProductVersionLS
        return f"{ms >> 16 & 0xFFFF}.{ms & 0xFFFF}.{ls >> 16 & 0xFFFF}.{ls & 0xFFFF}"
    except Exception:
        return None


def snapshot():
    """현재 설정/탐지 상태 스냅샷."""
    exe = find_executable()
    return {
        "executable": exe,
        "found": bool(exe),
        "version": file_version(exe) if exe else None,
        "env_REALITYSCAN_EXE": os.environ.get("REALITYSCAN_EXE"),
        "env_REALITYSCAN_HOME": os.environ.get("REALITYSCAN_HOME"),
    }
