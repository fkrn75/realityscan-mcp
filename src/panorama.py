"""
360 등장방형(equirectangular) → RealityScan용 원근(pinhole) 프레임 변환.

RealityScan 은 등장방형 360 영상을 그대로 재구성에 쓸 수 없다(핀홀 왜곡모델이
아님). Epic 의 Pano2Views 와 동일한 접근으로, 각 시점을 여러 개의 원근 뷰
(큐브면 등)로 재투영하고, 각 뷰에 초점거리를 담은 XMP 사이드카를 붙여
RealityScan 이 '왜곡보정 불필요한 보정된 핀홀 카메라'로 인식하게 한다.

변환 엔진: ffmpeg 의 v360 필터(e:flat). 프레임 샘플링은 fps=1/interval.
결과 폴더를 그대로 RealityScan -addFolder / run_pipeline 에 먹이면 된다.
"""

import os
import math
import shutil
import subprocess


class PanoramaError(Exception):
    pass


def find_ffmpeg():
    exe = os.environ.get("FFMPEG_EXE")
    if exe and os.path.isfile(exe):
        return exe
    return shutil.which("ffmpeg")


# 뷰 세트: (name, yaw, pitch). h_fov=v_fov 는 face_fov 로 공통 적용.
def build_view_set(mode="cube", yaw_step=60, pitch_rows=(0,)):
    """재투영할 시점 목록을 만든다.
    - cube: 6면(앞/오/뒤/왼/위/아래), 각 90° — Pano2Views 기본과 동일.
    - ring: yaw_step 간격 수평 링 + pitch_rows 각 높이 (겹침 커버리지)."""
    if mode == "cube":
        return [
            ("front", 0, 0), ("right", 90, 0), ("back", 180, 0),
            ("left", 270, 0), ("up", 0, 90), ("down", 0, -90),
        ]
    if mode == "ring":
        views = []
        yaws = list(range(0, 360, int(yaw_step)))
        for pitch in pitch_rows:
            for yaw in yaws:
                views.append((f"y{yaw:03d}p{int(pitch):+03d}", yaw, int(pitch)))
        return views
    raise PanoramaError(f"mode 는 'cube' 또는 'ring': {mode!r}")


def focal_length_35mm(h_fov_deg):
    """수평 FOV(도) → 35mm 환산 초점거리(mm). f = 18 / tan(hFOV/2)."""
    return 18.0 / math.tan(math.radians(h_fov_deg) / 2.0)


def _xmp_sidecar(h_fov_deg):
    """RealityScan(xcr) XMP: 초점거리 고정 + 왜곡 0 → 언디스토트 불필요."""
    f35 = focal_length_35mm(h_fov_deg)
    return (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">\n'
        '  <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '    <rdf:Description xmlns:xcr="http://www.capturingreality.com/ns/xcr/1.1#"\n'
        '      xcr:Version="3" xcr:PosePrior="initial" xcr:Coordinates="absolute"\n'
        '      xcr:DistortionModel="brown3" xcr:CalibrationPrior="exact"\n'
        f'      xcr:FocalLength35mm="{f35:.4f}" xcr:Skew="0" xcr:AspectRatio="1"\n'
        '      xcr:PrincipalPointU="0" xcr:PrincipalPointV="0">\n'
        '      <xcr:DistortionCoeficients>0 0 0 0 0 0</xcr:DistortionCoeficients>\n'
        '    </rdf:Description>\n'
        '  </rdf:RDF>\n'
        '</x:xmpmeta>\n'
    )


def convert(video, out_dir, *, interval=0.5, mode="cube", face_fov=90,
            size=1920, yaw_step=60, pitch_rows=(0,), write_xmp=True,
            image_ext="jpg", clean=True, timeout=None, input_projection="e",
            start_time=None, duration=None):
    """360 영상 → 원근 프레임 폴더.

    input_projection: 소스 투영. 'e'=등장방형(기본), 'eac'=YouTube Equi-Angular
      Cubemap, 'c3x2'/'c6x1'=큐브맵, 'dfisheye'=듀얼피시 등(ffmpeg v360 입력값).
    start_time/duration: 구간만 변환(초). 예 start_time=160, duration=5 → 2:40~2:45.
    각 시점마다 ffmpeg 한 번 실행: fps=1/interval 로 샘플 후 v360 로 재투영.
    반환: 시점별 생성 프레임 수 + 총계 + XMP 수.
    """
    ff = find_ffmpeg()
    if not ff:
        raise PanoramaError("ffmpeg 를 찾을 수 없습니다. PATH 또는 FFMPEG_EXE 설정 필요.")
    if not os.path.isfile(video):
        raise PanoramaError(f"영상 파일 없음: {video}")

    if clean and os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    views = build_view_set(mode, yaw_step, pitch_rows)
    fps_expr = f"1/{interval}" if interval else "1"
    results = {}
    runs = []

    for name, yaw, pitch in views:
        # ffmpeg v360 의 yaw 허용범위는 [-180,180] → 정규화(270→-90 등).
        yaw_n = ((yaw + 180) % 360) - 180
        pattern = os.path.join(out_dir, f"view_{name}_%04d.{image_ext}")
        vf = (f"fps={fps_expr},"
              f"v360={input_projection}:flat:yaw={yaw_n}:pitch={pitch}:roll=0:"
              f"h_fov={face_fov}:v_fov={face_fov}:w={size}:h={size}")
        argv = [ff, "-hide_banner", "-loglevel", "error", "-y"]
        if start_time is not None:
            argv += ["-ss", str(start_time)]      # 입력 전 = 빠른 시크
        argv += ["-i", video]
        if duration is not None:
            argv += ["-t", str(duration)]
        argv += ["-vf", vf, "-q:v", "2", pattern]
        proc = subprocess.run(argv, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=timeout)
        made = sorted(f for f in os.listdir(out_dir)
                      if f.startswith(f"view_{name}_") and f.endswith(f".{image_ext}"))
        results[name] = len(made)
        runs.append({"view": name, "yaw": yaw, "pitch": pitch,
                     "returncode": proc.returncode,
                     "stderr": (proc.stderr or "")[-400:]})
        if proc.returncode != 0:
            raise PanoramaError(f"ffmpeg 실패(view={name}): {proc.stderr[-400:]}")

    # XMP 사이드카(모든 프레임 동일 초점거리)
    xmp_count = 0
    if write_xmp:
        xmp = _xmp_sidecar(face_fov)
        for fn in os.listdir(out_dir):
            if fn.endswith(f".{image_ext}"):
                base = os.path.splitext(fn)[0]
                with open(os.path.join(out_dir, base + ".xmp"), "w", encoding="utf-8") as fh:
                    fh.write(xmp)
                xmp_count += 1

    total = sum(results.values())
    return {
        "ok": True,
        "out_dir": out_dir,
        "input_projection": input_projection,
        "mode": mode,
        "views": len(views),
        "frames_per_view": results,
        "total_frames": total,
        "xmp_written": xmp_count,
        "focal_length_35mm": round(focal_length_35mm(face_fov), 3),
        "face_fov": face_fov,
        "size": size,
        "interval": interval,
        "runs": runs,
    }
