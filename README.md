# zzmi-mod-harness

ZZMI 의상 모드의 제작, 기존작 개선, 부위별 재질 적용과 검수를 관리하는 로컬 Python 하네스의 소스 스냅샷이다. 작업마다 기준본과 후보 파일을 구분하고, 검사 결과와 다음 작업을 기록한다.

## 구성

| 경로 | 내용 |
| --- | --- |
| [하네스 실행 안내](mod-work/costume-harness/README.md) | 작업 계획, 실행 제어기, H01~H15 검사, 테스트 |
| [공통 저장소와 구독 실행](mod-work/storage/README.md) | 작업 사본 보관·회수, 구독에 보낼 자료 구분, 승인 거부 시 처리 |
| [설계 문서](mod-work/costume-harness/design.md) | 단계별 입력과 판정 기준 |
| [Codex 스킬](.agents/skills/costume-harness/SKILL.md) | 요청 범위와 작업 절차 |
| [훅 예시](hooks.example.json) | 요청 분류, 종료 검사, 중단 처리 |
| [원단 검색](asset-library/fabrics/README.md) | 사진 표본과 소재 조건을 이용한 후보 검색 |
| [재질 변환](mod-work/fabric-surface/README.md) | 원단 맵 변환과 검증 도구 |

## 실행 환경

Windows와 Python 3.12, NumPy, Pillow를 기준으로 한다. CLI는 로컬 `~/.codex/skills/xxmi-modding/scripts`의 `draw_range_audit`, `fit_intent_audit`, `ini_toggle_inventory`, `package_audit` 모듈을 사용한다. 실행 단계에 따라 ZZMI 패널 스킬, Blender, 물리 실험실, GPU 도구, 나히다 뷰어, 로컬 원단 색인과 검증된 원본 맵이 필요하다. 사진 분석과 구독 검토는 ChatGPT로 로그인한 Codex CLI를 사용한다.

~~~powershell
python -B -X utf8 mod-work/storage/auto_harness.py --help
Set-Location mod-work/storage
python -B -X utf8 -m unittest test_storage test_execution.ExactCounts
Set-Location ../costume-harness
python -B -X utf8 -m unittest test_surface test_fabric
~~~

현재 작업공간을 기준으로 한 소스 백업이다. 게임과 모드, 원본 사진, 라이브러리 데이터, 개인 설정, 실행 기록과 검수 증거는 포함하지 않는다. 전체 통합 테스트 중 일부는 원래 작업공간의 파일을 읽는다. 예를 들어 `test_guard`의 배포 검사는 `evidence/blind/see0.jpg` 등 로컬 검수 자료가 필요하다.

새 작업은 `auto_harness.py`로 시작한다. 신규 제작·이식·종합 개선에서는 [원본 설계와 제작 명세](mod-work/costume-harness/README.md#원본-설계와-제작-명세)에 따라 blueprint 검토 후 plan 또는 refine을 실행한다. 기존 작업은 저장소 관리 표시가 없으면 기존 실행기를 유지한다. `test_execution` 전체를 실행하려면 검수 사진과 로컬 원단 색인이 필요하다. 동작 캐시와 실험실 연동 모듈은 로컬 나히다 뷰어와 물리 실험실이 필요하다.

훅 예시는 자동으로 활성화되지 않는다. 사용 전 Python 실행 경로와 작업공간 루트를 확인한다. 원단 선정과 가공은 적용 결과의 외형 승인을 대신하지 않는다.
