"""
RealityScan MCP Server
Claude 가 RealityScan(구 RealityCapture) 포토그래메트리를 헤드리스 CLI 로
제어할 수 있게 해주는 MCP 서버.

아키텍처: rizomuv-mcp / SubstancePainterMCP 와 동일하게 저수준
`mcp.server.Server` + stdio transport + @app.list_tools()/@app.call_tool()
데코레이터 패턴(FastMCP 아님).

자동화 방식: RealityScan.exe 를 -headless 로 띄우고 CLI 명령 시퀀스를
순차 실행. 도구는 모두 runner.run() 이라는 단일 경로로 귀결되고,
execute_cli 가 전체 CLI 를 그대로 노출하는 탈출구다.

핵심: RealityScan 미설치 환경에서도 import/도구등록/check_connection 이 안전.
"""

import json
import asyncio

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import Tool, TextContent

import config
import runner
import panorama

app = Server("realityscan-mcp")

# 무거운 재구성 작업은 오래 걸린다 → 기본 타임아웃을 넉넉히(초). None 이면 무제한.
DEFAULT_TIMEOUT = 3600


def _text(payload) -> list[TextContent]:
    return [TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, indent=2))]


def _run(seq, timeout=None):
    """동기 러너를 스레드로 오프로딩 후 결과 반환(요약 포함)."""
    res = runner.run(seq, timeout=timeout or DEFAULT_TIMEOUT)
    # stdout 이 매우 길 수 있어 tail 만 요약으로 덧붙임(원문도 유지).
    return res


@app.list_tools()
async def list_tools() -> list[Tool]:
    proj = {"project_path": {"type": "string",
            "description": ".rsproj 프로젝트 파일 절대경로"}}
    return [
        Tool(
            name="check_connection",
            description="RealityScan 설치/탐지 상태 확인(미설치여도 안전). 실행파일 경로·버전·환경변수 스냅샷 반환. 실제 기동은 하지 않음.",
            inputSchema={"type": "object", "properties": {}},
        ),
        Tool(
            name="execute_cli",
            description=(
                "전체 CLI 탈출구 — 임의의 RealityScan CLI 토큰 시퀀스를 헤드리스로 실행. "
                "commands 는 argv 토큰 배열이며 각 원소가 하나의 토큰(명령은 '-'로 시작). "
                "예: ['-load','C:/p.rsproj','-align','-calculateNormalModel','-save','C:/p.rsproj']. "
                "-headless/-stdConsole/-silent/-quit 는 자동 부착됨. 전체 명령 목록은 RealityScan CLI 문서 참고."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "commands": {"type": "array", "items": {"type": "string"},
                                 "description": "CLI 토큰 배열(순서대로 실행)"},
                    "timeout": {"type": "number", "description": f"초 단위 타임아웃(기본 {DEFAULT_TIMEOUT})"},
                    "headless": {"type": "boolean", "description": "헤드리스 실행(기본 true). false 면 UI 표시"},
                    "validate": {"type": "boolean", "description": "스폰 전 명령 화이트리스트 검증(기본 true). 미인식 명령은 모달로 멈추므로 걸러냄. 2.1 미수록 신규명령이면 false"},
                    "instance": {"type": "string", "description": "지정 시 위임 모드 — launch_gui 로 띄운 이름있는 GUI 인스턴스로 명령을 실시간 전달(사용자가 GUI에서 봄). 프로젝트는 그 GUI가 이미 로드한 상태로 조작"},
                    "wait": {"type": "boolean", "description": "위임 모드에서 인스턴스 완료까지 대기(기본 true)"},
                },
                "required": ["commands"],
            },
        ),
        Tool(
            name="launch_gui",
            description=(
                "보이는 RealityScan GUI 를 이름있는 상주 인스턴스로 띄운다(헤드리스 아님). "
                "이후 execute_cli 에 instance=<이 이름> 을 주면 그 열린 창으로 명령이 실시간 위임되어 "
                "사용자가 작업 진행을 GUI 로 지켜보며 직접 조작도 가능. 창은 계속 떠 있음(닫기는 execute_cli 로 -quit 위임 또는 수동)."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "instance_name": {"type": "string", "description": "인스턴스 이름(위임 대상 식별자). 예: LIVE1"},
                    "project_path": {"type": "string", "description": "함께 열 .rsproj(선택)"},
                },
                "required": ["instance_name"],
            },
        ),
        Tool(
            name="get_instance_status",
            description="이름있는 GUI 인스턴스의 현재 진행 상태를 조회.",
            inputSchema={
                "type": "object",
                "properties": {
                    "instance_name": {"type": "string", "description": "조회할 인스턴스 이름"},
                },
                "required": ["instance_name"],
            },
        ),
        Tool(
            name="new_project",
            description="새 프로젝트 생성 후 이미지(폴더/개별)를 추가하고 .rsproj 로 저장.",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "image_folder": {"type": "string", "description": "추가할 이미지 폴더(선택)"},
                    "images": {"type": "array", "items": {"type": "string"},
                               "description": "개별 이미지 절대경로 배열(선택)"},
                },
                "required": ["project_path"],
            },
        ),
        Tool(
            name="add_inputs",
            description="기존 프로젝트에 이미지(폴더/개별)를 추가하고 저장.",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "image_folder": {"type": "string"},
                    "images": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["project_path"],
            },
        ),
        Tool(
            name="align_images",
            description="이미지 정렬(카메라 포즈 계산). draft=true 면 빠른 정렬. 완료 후 저장.",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "draft": {"type": "boolean", "description": "드래프트(빠른) 정렬"},
                    "detect_markers": {"type": "boolean", "description": "정렬 전 마커 검출"},
                },
                "required": ["project_path"],
            },
        ),
        Tool(
            name="build_model",
            description="최대 컴포넌트에 대해 재구성 영역 자동설정 후 메시 생성. detail=preview|normal|high. 선택적 단순화(목표 삼각형 수). 완료 후 저장.",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "detail": {"type": "string", "enum": ["preview", "normal", "high"],
                               "description": "메시 상세도(기본 normal)"},
                    "region_auto": {"type": "boolean", "description": "재구성 영역 자동설정(기본 true)"},
                    "simplify_to": {"type": "integer", "description": "목표 삼각형 수로 단순화(선택)"},
                },
                "required": ["project_path"],
            },
        ),
        Tool(
            name="texture_model",
            description="선택 모델을 UV 언랩 후 텍스처 계산. 완료 후 저장.",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "unwrap": {"type": "boolean", "description": "텍스처 전 UV 언랩(기본 true)"},
                    "params_xml": {"type": "string", "description": "-calculateTexture 파라미터 xml 경로(선택)"},
                },
                "required": ["project_path"],
            },
        ),
        Tool(
            name="export_model",
            description="선택(최대) 모델을 파일로 내보내기. 형식은 확장자로 결정(.obj/.fbx/.ply/.glb 등).",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "output_file": {"type": "string", "description": "출력 파일 절대경로(확장자로 형식 결정)"},
                    "params_xml": {"type": "string", "description": "내보내기 파라미터 xml(선택)"},
                },
                "required": ["project_path", "output_file"],
            },
        ),
        Tool(
            name="export_report",
            description="프로젝트 리포트(HTML 등)를 템플릿 기반으로 생성.",
            inputSchema={
                "type": "object",
                "properties": {
                    **proj,
                    "output_file": {"type": "string", "description": "출력 리포트 파일 경로"},
                    "template": {"type": "string", "description": "리포트 템플릿 파일 경로"},
                },
                "required": ["project_path", "output_file", "template"],
            },
        ),
        Tool(
            name="convert_360_video",
            description=(
                "360 등장방형(equirectangular) 영상을 RealityScan 이 쓸 수 있는 원근(pinhole) "
                "프레임으로 변환(ffmpeg v360). 360 영상은 그대로 재구성 불가 → 이 도구로 먼저 변환 후 "
                "결과 폴더를 run_pipeline/add_inputs 에 먹인다. 각 프레임에 초점거리 XMP 사이드카를 "
                "붙여 RealityScan 이 보정된 카메라로 인식(언디스토트 불필요). mode=cube(6면 90°) 또는 "
                "ring(수평 링+높이). 일반(비360) 영상엔 쓰지 말 것."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "video": {"type": "string", "description": "360 영상 절대경로"},
                    "out_dir": {"type": "string", "description": "원근 프레임 출력 폴더"},
                    "input_projection": {"type": "string",
                        "description": "소스 투영: e=등장방형(기본), eac=YouTube EAC, c3x2/c6x1=큐브맵, dfisheye=듀얼피시 (ffmpeg v360 입력값)"},
                    "interval": {"type": "number", "description": "프레임 샘플 간격(초, 기본 0.5)"},
                    "mode": {"type": "string", "enum": ["cube", "ring"],
                             "description": "cube=6면(기본) / ring=수평 링"},
                    "face_fov": {"type": "number", "description": "각 뷰 FOV(도, 기본 90)"},
                    "size": {"type": "integer", "description": "각 뷰 픽셀 한 변(기본 1920)"},
                    "yaw_step": {"type": "number", "description": "ring 모드 수평 간격(도, 기본 60)"},
                    "pitch_rows": {"type": "array", "items": {"type": "number"},
                                   "description": "ring 모드 높이(도) 배열(기본 [0])"},
                    "write_xmp": {"type": "boolean", "description": "초점거리 XMP 사이드카 생성(기본 true)"},
                    "image_ext": {"type": "string", "description": "출력 이미지 확장자(jpg/png, 기본 jpg)"},
                    "start_time": {"type": "number", "description": "구간 시작(초). 예 160=2:40. 전체는 생략"},
                    "duration": {"type": "number", "description": "구간 길이(초). start_time과 함께 사용"},
                    "timeout": {"type": "number", "description": f"초 단위 타임아웃(기본 {DEFAULT_TIMEOUT})"},
                },
                "required": ["video", "out_dir"],
            },
        ),
        Tool(
            name="run_pipeline",
            description=(
                "종단 파이프라인을 단일 헤드리스 실행으로: 폴더 → 정렬 → 영역자동 → 메시 → "
                "(단순화) → (텍스처) → 저장 → (모델 내보내기). 스텝 사이 재로드가 없어 가장 효율적."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "image_folder": {"type": "string", "description": "입력 이미지 폴더"},
                    "images": {"type": "array", "items": {"type": "string"},
                               "description": "개별 이미지 배열(image_folder 대신/추가)"},
                    "project_path": {"type": "string", "description": "저장할 .rsproj 경로"},
                    "detail": {"type": "string", "enum": ["preview", "normal", "high"],
                               "description": "메시 상세도(기본 normal)"},
                    "simplify_to": {"type": "integer", "description": "목표 삼각형 수(선택)"},
                    "texture": {"type": "boolean", "description": "텍스처 생성(기본 true)"},
                    "output_model": {"type": "string", "description": "완료 후 내보낼 모델 파일(선택)"},
                    "draft": {"type": "boolean", "description": "드래프트 정렬 사용(선택)"},
                    "timeout": {"type": "number", "description": f"초 단위 타임아웃(기본 {DEFAULT_TIMEOUT})"},
                },
                "required": ["project_path"],
            },
        ),
    ]


@app.call_tool()
async def call_tool(name: str, arguments: dict) -> list[TextContent]:
    args = arguments or {}
    try:
        return await asyncio.to_thread(_dispatch, name, args)
    except runner.RealityScanError as e:
        return _text({"ok": False, "error": str(e)})
    except Exception as e:
        return _text({"ok": False, "error": f"{type(e).__name__}: {e}"})


def _dispatch(name: str, a: dict) -> list[TextContent]:
    if name == "check_connection":
        return _text(config.snapshot())

    if name == "execute_cli":
        res = runner.run(
            a["commands"],
            headless=a.get("headless", True),
            validate=a.get("validate", True),
            instance=a.get("instance"), wait=a.get("wait", True),
            timeout=a.get("timeout") or DEFAULT_TIMEOUT,
        )
        return _text(res)

    if name == "launch_gui":
        return _text(runner.launch_gui(a["instance_name"], a.get("project_path")))

    if name == "get_instance_status":
        return _text(runner.run(["-getStatus", a["instance_name"]], timeout=120))

    if name == "new_project":
        seq = runner.seq_new_project(a["project_path"], a.get("image_folder"), a.get("images"))
        return _text(_run(seq))

    if name == "add_inputs":
        seq = runner.seq_add_inputs(a["project_path"], a.get("image_folder"), a.get("images"))
        return _text(_run(seq))

    if name == "align_images":
        seq = runner.seq_align(a["project_path"], a.get("draft", False), a.get("detect_markers", False))
        return _text(_run(seq))

    if name == "build_model":
        seq = runner.seq_build_model(
            a["project_path"], a.get("detail", "normal"),
            a.get("region_auto", True), a.get("simplify_to"),
        )
        return _text(_run(seq))

    if name == "texture_model":
        seq = runner.seq_texture_model(a["project_path"], a.get("unwrap", True), a.get("params_xml"))
        return _text(_run(seq))

    if name == "export_model":
        seq = runner.seq_export_model(a["project_path"], a["output_file"], a.get("params_xml"))
        return _text(_run(seq))

    if name == "export_report":
        seq = runner.seq_export_report(a["project_path"], a["output_file"], a["template"])
        return _text(_run(seq))

    if name == "convert_360_video":
        res = panorama.convert(
            a["video"], a["out_dir"],
            interval=a.get("interval", 0.5), mode=a.get("mode", "cube"),
            face_fov=a.get("face_fov", 90), size=a.get("size", 1920),
            yaw_step=a.get("yaw_step", 60),
            pitch_rows=tuple(a.get("pitch_rows", (0,))),
            write_xmp=a.get("write_xmp", True), image_ext=a.get("image_ext", "jpg"),
            input_projection=a.get("input_projection", "e"),
            start_time=a.get("start_time"), duration=a.get("duration"),
            timeout=a.get("timeout") or DEFAULT_TIMEOUT,
        )
        return _text(res)

    if name == "run_pipeline":
        seq = runner.seq_pipeline(
            a.get("image_folder"), a["project_path"],
            detail=a.get("detail", "normal"), simplify_to=a.get("simplify_to"),
            texture=a.get("texture", True), output_model=a.get("output_model"),
            images=a.get("images"), draft=a.get("draft", False),
        )
        return _text(_run(seq, timeout=a.get("timeout")))

    return _text({"ok": False, "error": f"알 수 없는 도구: {name}"})


async def _amain():
    async with stdio_server() as (read, write):
        await app.run(read, write, app.create_initialization_options())


def main():
    asyncio.run(_amain())


if __name__ == "__main__":
    main()
