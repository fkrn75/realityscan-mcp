"""
RealityScan CLI 러너

RealityScan 자동화 모델은 '헤드리스 CLI 배치'다: 하나의 프로세스에
명령을 순서대로 나열해 넘기면 순차 실행 후 -quit 으로 종료한다.
  RealityScan.exe -headless -load p.rsproj -align -calculateNormalModel -save p.rsproj -quit

여기서는 (1) 명령 토큰 리스트를 받아 (2) 헤드리스/콘솔/크래시억제 플래그를
자동 부착하고 (3) subprocess 로 실행해 stdout/stderr/exit code 를 캡처한다.

핵심 원칙:
 - 각 편의 도구는 결국 build → run 으로 귀결(단일 진실 경로).
 - execute_cli 는 임의 토큰 리스트를 그대로 실행하는 전체 CLI 탈출구.
 - RealityScan 미설치/미탐지여도 예외 없이 구조화된 에러 dict 를 돌려준다.
"""

import os
import re
import shlex
import subprocess
import tempfile

import config


class RealityScanError(Exception):
    pass


# 설치된 RealityScan 2.1 이 인식하는 전체 CLI 명령 집합.
# ※ 존재 이유: 미인식 명령(오타 등)은 -headless 여도 모달 에러창(err:7180)을
#    띄워 프로세스를 멈추게 한다(실측 확인). 그래서 스폰 전에 걸러낸다.
KNOWN_COMMANDS = frozenset({
    # 프로젝트/이미지
    "-headless", "-hideUI", "-showUI", "-newScene", "-load", "-save", "-start",
    "-unlockPPIProject", "-add", "-addFolder", "-importVideo", "-importLeicaBlk3D",
    "-importLaserScan", "-importLaserScanFolder", "-importHDRimages",
    "-addImageWithCalibration", "-importImageSelection", "-generateAIMasks",
    "-exportMasks", "-setImageLayer", "-setImagesLayer", "-removeImageLayer",
    "-importCache", "-clearCache", "-execRSCMD", "-quit",
    # 이미지 선택
    "-selectImage", "-selectAllImages", "-deselectAllImages", "-invertImageSelection",
    # 이미지 처리 설정
    "-setFeatureSource", "-enableAlignment", "-enableMeshing",
    "-enableTexturingAndColoring", "-setWeightInTexturing",
    "-enableColorNormalizationReference", "-enableColorNormalization",
    "-setDownscaleForDepthMaps", "-enableInComponent", "-setCalibrationGroupByExif",
    "-setConstantCalibrationGroups", "-lockPoseForContinue",
    "-setPriorCalibrationGroup", "-setPriorLensGroup", "-editInputSelection",
    "-removeCalibrationGroups",
    # 인스턴스 위임
    "-setInstanceName", "-delegateTo", "-waitCompleted", "-getStatus",
    "-pauseInstance", "-unpauseInstance", "-abortInstance", "-execRSCMDIndirect",
    # 정렬/등록
    "-align", "-draft", "-update", "-detectFeatures", "-mergeComponents",
    "-exportXMP", "-exportXMPForSelectedComponent", "-importComponent",
    "-importBundler", "-importColmap", "-exportLatestComponents",
    "-setMinComponentSize", "-exportSelectedComponentDir",
    "-exportSelectedComponentFile", "-exportRegistration", "-exportUndistortedImages",
    "-exportSTMap", "-exportSparsePointCloud", "-selectComponent",
    "-selectMaximalComponent", "-selectComponentWithLeastReprojectionError",
    "-renameSelectedComponent", "-deleteSelectedComponent", "-deleteComponent",
    "-deleteAllComponents", "-importFlightLog", "-importGroundControlPoints",
    "-importControlPointsMeasurements", "-editControlPointSelection",
    "-listControlPoints", "-selectControlPoint", "-invertControlPointSelection",
    "-renameControlPoint", "-renameSelectedControlPoint", "-deleteControlPoint",
    "-selectMeasurementByError", "-selectMeasurementByIndex",
    "-deleteControlPointMeasurement", "-exportGroundControlPoints",
    "-exportControlPointsMeasurements", "-defineDistance", "-editConstraintSelection",
    "-deleteConstraint", "-detectMarkers", "-setCamerasGravityDirection",
    # 재구성/영역
    "-resetGround", "-setGroundPlaneFromReconstructionRegion",
    "-setReconstructionRegionAuto", "-setReconstructionRegion",
    "-setReconstructionRegionOnCPs", "-setReconstructionRegionByDensity",
    "-scaleReconstructionRegion", "-moveReconstructionRegion",
    "-rotateReconstructionRegion", "-offsetReconstructionRegion",
    "-exportReconstructionRegion", "-calculatePreviewModel", "-calculateNormalModel",
    "-calculateHighModel", "-continueModelCalculation",
    # 모델 도구/선택
    "-selectModel", "-deleteSelectedModel", "-duplicateSelectedModel",
    "-renameSelectedModel", "-selectTrianglesInsideReconReg",
    "-selectTrianglesOutsideReconReg", "-selectMarginalTriangles",
    "-selectLargeTrianglesAbs", "-selectLargeTrianglesRel",
    "-selectLargestModelComponent", "-invertTrianglesSelection",
    "-deselectModelTriangles", "-removeSelectedTriangles",
    # 모델 처리/필터
    "-correctColors", "-unwrap", "-calculateTexture", "-calculateQualityTexture",
    "-reprojectTexture", "-calculateVertexColors", "-calculatePreviewVertexColors",
    "-calculateQualityColors", "-simplify", "-smooth", "-closeHoles", "-cleanModel",
    "-cutByBox",
    # 모델 내보내기/렌더
    "-exportModel", "-exportSelectedModel", "-exportModelToZip", "-importModel",
    "-exportMapsAndMask", "-exportLod", "-export3dTiles", "-exportCameraSnapshots",
    "-exportSelectedCamerasSnapshots", "-renderMeshFromCustomPositionYPR",
    "-renderMeshFromCustomPositionLookAt", "-renderMeshFromCustomGridPositionYPR",
    "-renderMeshFromCustomGridPositionLookAt", "-uploadToSketchfab",
    # 오쏘/컨투어
    "-calculateOrthoProjection", "-selectOrthoProjection",
    "-editOrthoProjectionSelection", "-exportOrthoProjection",
    "-calculateCrossSections", "-exportCrossSections", "-renameCrossSections",
    "-selectCrossSections", "-computeContours", "-exportContours", "-renameContours",
    "-selectContours",
    # 셰이프
    "-exportShapes", "-importShapesToSelectedOrtho", "-importShapesToOrtho",
    "-selectShape", "-addShapeToSelection",
    # 분류
    "-dtmClassify", "-selectClassification", "-renameSelectedClassification",
    "-transferClassification", "-exportClassificationSettings",
    "-importClassificationSettings", "-overrideSelectedVertices", "-selectClass",
    "-deselectClass", "-renameSelectedClass", "-setSelectedClassAsGroundForDTM",
    "-setSelectedClassAsGroundForExport", "-setSelectedClassLasFormat",
    "-selectVerticesOfSelectedClass", "-selectClassificationFormat",
    "-renameSelectedClassificationFormat", "-exportSelectedClassificationFormat",
    "-exportClassificationFormat", "-importClassificationFormat",
    "-colorModelBySelectedClassification", "-deleteSelectedClassification",
    # 리포트
    "-exportReport", "-printReport", "-generateMaskFromMesh",
    # 설정/에러 처리
    "-set", "-preset", "-reset", "-silent", "-writeProgress", "-printProgress",
    "-tag", "-stdConsole", "-disableOnlineCommunication", "-importGlobalSettings",
    "-exportGlobalSettings", "-setProjectCoordinateSystem", "-setOutputCoordinateSystem",
})

# 값 토큰이 '-'로 시작하는 유일한 정상 케이스 = 음수(예: -moveReconstructionRegion -1 0 0).
_NUMERIC = re.compile(r"^-\d")


def validate_commands(commands):
    """토큰 리스트에서 미인식 '명령'(오타 등)을 찾아 리스트로 반환.
    음수 인자(-1.5 등)는 명령이 아니라 값이므로 제외한다."""
    unknown = []
    for tok in commands:
        s = str(tok)
        if s.startswith("-") and not _NUMERIC.match(s) and s not in KNOWN_COMMANDS:
            unknown.append(s)
    return unknown


def _crash_dir():
    d = os.path.join(tempfile.gettempdir(), "realityscan-mcp", "crash")
    try:
        os.makedirs(d, exist_ok=True)
    except Exception:
        pass
    return d


def build_argv(commands, *, headless=True, use_console=True, silent=True,
               auto_quit=True, validate=True, instance=None, wait=True):
    """실행 인자(argv) 조립. commands 는 CLI 토큰 리스트(각 원소 = argv 한 토큰).

    instance 지정 시 = '위임 모드': 이 프로세스는 헤드리스 courier 로 동작하며
    명령을 이미 떠 있는 이름있는 GUI 인스턴스(instance)로 -delegateTo 로 보낸다.
    사용자는 그 GUI 에서 작업이 실시간 실행되는 것을 본다. wait=True 면
    -waitCompleted 로 인스턴스 완료까지 블록(도구 호출이 결과까지 기다림)."""
    exe = config.find_executable()
    if not exe:
        raise RealityScanError(
            "RealityScan.exe 를 찾을 수 없습니다. 환경변수 REALITYSCAN_EXE 로 "
            "실행파일 절대경로를 지정하세요."
        )

    if validate:
        unknown = validate_commands(commands)
        if unknown:
            raise RealityScanError(
                f"미인식 명령: {unknown}. 오타면 수정하세요. 설치된 2.1 에 없는 신규 "
                f"명령을 의도한 것이면 validate=false 로 우회할 수 있습니다. "
                f"(미인식 명령은 -headless 여도 모달 에러창을 띄워 프로세스를 멈춥니다)"
            )

    if instance:
        # 위임 모드: courier(헤드리스) → 보이는 GUI 인스턴스로 명령 전달.
        argv = [exe, "-headless"]
        if silent:
            argv += ["-silent", _crash_dir()]
        if use_console:
            argv.append("-stdConsole")
        argv += ["-delegateTo", str(instance)]
        argv += [str(c) for c in commands]
        if wait and commands and str(commands[-1]) != "-quit":
            argv += ["-waitCompleted", str(instance)]
        argv.append("-quit")            # courier 자신 종료(인스턴스엔 영향 없음)
        return argv

    argv = [exe]
    if headless:
        argv.append("-headless")
    if silent:
        argv += ["-silent", _crash_dir()]
    if use_console:
        argv.append("-stdConsole")

    argv += [str(c) for c in commands]

    if auto_quit and "-quit" not in argv:
        argv.append("-quit")
    return argv


def launch_gui(instance_name, project_path=None):
    """보이는 RealityScan GUI 를 이름있는 상주 인스턴스로 띄운다(백그라운드, 대기 안 함).
    이후 run(..., instance=instance_name) 으로 이 창에 명령을 실시간 위임할 수 있다."""
    exe = config.find_executable()
    if not exe:
        return {"ok": False, "error": "RealityScan.exe 미탐지"}
    argv = [exe, "-setInstanceName", str(instance_name)]
    if project_path:
        argv += ["-load", project_path]
    flags = 0
    if os.name == "nt":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(argv, creationflags=flags, close_fds=True)
    return {"ok": True, "instance": str(instance_name), "pid": proc.pid,
            "executable": exe, "argv": " ".join(shlex.quote(a) for a in argv),
            "note": "보이는 GUI 창이 뜹니다. 이후 execute_cli 등에 instance 로 이 이름을 주면 실시간 위임됩니다."}


def run(commands, *, headless=True, use_console=True, silent=True,
        auto_quit=True, timeout=None, cwd=None, validate=True,
        instance=None, wait=True):
    """명령 시퀀스를 실행하고 결과를 구조화해서 반환.
    instance 지정 시 보이는 GUI 인스턴스로 위임(자세히는 build_argv 참고)."""
    try:
        argv = build_argv(
            commands, headless=headless, use_console=use_console,
            silent=silent, auto_quit=auto_quit, validate=validate,
            instance=instance, wait=wait,
        )
    except RealityScanError as e:
        return {"ok": False, "error": str(e), "returncode": None,
                "stdout": "", "stderr": "", "timed_out": False, "argv": None}

    printable = " ".join(shlex.quote(a) for a in argv)
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            cwd=cwd,
        )
    except subprocess.TimeoutExpired as e:
        return {
            "ok": False,
            "error": f"타임아웃({timeout}s) 초과 — 프로세스 강제 종료됨.",
            "returncode": None,
            "stdout": (e.stdout or "") if isinstance(e.stdout, str) else "",
            "stderr": (e.stderr or "") if isinstance(e.stderr, str) else "",
            "timed_out": True,
            "argv": printable,
        }
    except FileNotFoundError:
        return {"ok": False, "error": "실행파일 경로가 유효하지 않습니다.",
                "returncode": None, "stdout": "", "stderr": "",
                "timed_out": False, "argv": printable}

    return {
        "ok": proc.returncode == 0,
        "error": None if proc.returncode == 0 else f"exit code {proc.returncode}",
        "returncode": proc.returncode,
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
        "timed_out": False,
        "argv": printable,
    }


# ── 편의 도구용 시퀀스 빌더 ────────────────────────────────────────────────
# 각 함수는 '토큰 리스트'만 만든다. 실행은 run() 이 담당(테스트 용이 + 단일 경로).

def _folder_or_images(image_folder=None, images=None):
    seq = []
    if image_folder:
        seq += ["-addFolder", image_folder]
    for img in (images or []):
        seq += ["-add", img]
    return seq


def seq_new_project(project_path, image_folder=None, images=None):
    seq = ["-newScene"]
    seq += _folder_or_images(image_folder, images)
    if project_path:
        seq += ["-save", project_path]
    return seq


def seq_add_inputs(project_path, image_folder=None, images=None):
    seq = ["-load", project_path]
    seq += _folder_or_images(image_folder, images)
    seq += ["-save", project_path]
    return seq


def seq_align(project_path, draft=False, detect_markers=False):
    seq = ["-load", project_path]
    if detect_markers:
        seq += ["-detectMarkers"]
    seq += ["-draft" if draft else "-align"]
    seq += ["-save", project_path]
    return seq


_DETAIL = {
    "preview": "-calculatePreviewModel",
    "normal": "-calculateNormalModel",
    "high": "-calculateHighModel",
}


def seq_build_model(project_path, detail="normal", region_auto=True, simplify_to=None):
    if detail not in _DETAIL:
        raise RealityScanError(f"detail 은 {list(_DETAIL)} 중 하나여야 합니다: {detail!r}")
    seq = ["-load", project_path, "-selectMaximalComponent"]
    if region_auto:
        seq += ["-setReconstructionRegionAuto"]
    seq += [_DETAIL[detail]]
    if simplify_to:
        seq += ["-simplify", str(int(simplify_to))]
    seq += ["-save", project_path]
    return seq


def seq_texture_model(project_path, unwrap=True, params_xml=None):
    seq = ["-load", project_path, "-selectMaximalComponent"]
    if unwrap:
        seq += ["-unwrap"]
    seq += ["-calculateTexture"]
    if params_xml:
        seq += [params_xml]
    seq += ["-save", project_path]
    return seq


def seq_export_model(project_path, output_file, params_xml=None):
    seq = ["-load", project_path, "-selectMaximalComponent",
           "-exportSelectedModel", output_file]
    if params_xml:
        seq += [params_xml]
    return seq


def seq_export_report(project_path, output_file, template):
    return ["-load", project_path, "-exportReport", output_file, template]


def seq_pipeline(image_folder, project_path, detail="normal", simplify_to=None,
                 texture=True, output_model=None, images=None, draft=False):
    """폴더 → 정렬 → 영역 → 메시 → (단순화) → (텍스처) → 저장 → (내보내기)를
    단일 헤드리스 실행으로 처리(스텝 사이 재로드 없음 = 가장 효율적)."""
    seq = ["-newScene"]
    seq += _folder_or_images(image_folder, images)
    seq += ["-draft" if draft else "-align"]
    seq += ["-setReconstructionRegionAuto", "-selectMaximalComponent"]
    seq += [_DETAIL.get(detail, "-calculateNormalModel")]
    if simplify_to:
        seq += ["-simplify", str(int(simplify_to))]
    if texture:
        seq += ["-unwrap", "-calculateTexture"]
    seq += ["-save", project_path]
    if output_model:
        seq += ["-exportSelectedModel", output_model]
    return seq
