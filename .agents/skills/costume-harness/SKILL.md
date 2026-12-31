---
name: costume-harness
description: 나히다 작업공간의 새 XXMI 의상 제작·이식, 기존작 종합 개선(refine)과 전체 검증에서 H01~H15를 실행한다. 사용자가 하네스를 명시하면 지정 범위만 실행한다. 결과에 대한 첨언, 부분 수정, 열람, 단순 질문은 기본적으로 직접 처리한다.
---

# 의상 제작과 검증

매 요청에서 현재 대상과 범위를 다시 판단한다. 대화나 워크스페이스 전체를 한 모드로 고정하지 않는다.

- “이 옷으로 모드 만들어”는 새 제작이다. “세 벌 따로 만들어”는 작업 폴더를 셋으로 분리한다. 공용 Blender 큐와 같은 설치 대상에 대한 잠금은 유지한다.
- “소매가 왜 이래”는 해당 결과를 확인하고 원인을 찾는다. “왼쪽 소매만 줄여”, “그냥 직접 고쳐”는 현재 보고 있는 후보에서 바로 수정한다. 채팅에서 받은 최신 지시를 이전 목표보다 우선하고 나머지 형태와 동작은 보존한다. 관련 실험실과 같은 시점의 전후 비교를 사용한다. 필요하면 아래 diff로 파일 범위와 단면을 확인한다. 하네스를 빼 달라고 하면 이 명령도 생략한다.
- “이걸로 다시 전체 검사해”는 수정본을 검사한다. 현재 작업에 목표나 기준 변경이 있으면 바뀐 요구를 반영해 별도 명세를 만든다. 파일만 바뀌었으면 최신 사본을 다시 bind한다. 예전 후보의 측정·검토·설치 승인을 재사용하지 않는다.

## 자동 실행

워크스페이스 루트에서 [실행 안내](../../../mod-work/costume-harness/README.md)의 입력 계약과 해당 단계를 읽는다. 작업 폴더와 명세는 에이전트가 준비한다. 사용자가 명령을 외우거나 JSON을 작성할 필요가 없다.

~~~powershell
$py = "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
$h = "mod-work/storage/auto_harness.py"
# 신규·이식·refine은 참조 전송이 허용된 경우에만 다음 설계를 실행한다.
& $py -B -X utf8 $h blueprint $study $source --send references
# spec.draft.json에서 기술 명세를 작성한 뒤 신규는 plan, 기존작은 refine을 실행한다.
& $py -B -X utf8 $h plan $job $spec
& $py -B -X utf8 $h permissions $job
~~~

[실행 범위](../../../mod-work/storage/README.md#구독-실행-범위)에 따라 이 작업에서 사용자가 허용한 수신자·자료·목적을 확인한다. 하네스 사용 요청만으로 민감한 로컬 자료의 외부 전송을 허용하지 않는다. 전송 권한이 없으면 로컬 검사와 survey JOB --local-fabric을 진행한다. 이미 허용된 범위는 반복해서 묻지 않는다. 승인 검토가 거부하면 defer JOB 범위 사유로 기록하고 우회하지 않는다. 해당 자료가 꼭 필요할 때만 미승인 범위와 위험을 구체적으로 알리고 동의를 요청한다. 구독용 명령의 --send는 실행 범위 표시이며 사용자 승인을 대신하지 않는다.

같은 JOB의 bind·measure·control·supervise·advance도 위의 `$h`로 실행한다. 관리 표시가 없는 기존 JOB은 기존 실행기를 유지한다. [공통 저장소](../../../mod-work/storage/README.md)는 하드링크 없이도 등록된 자동 후보 중 최신·직전과 별도 최적·복구본을 유지하고 탈락한 비교본과 다 쓴 피팅 사본을 회수한다. 사용자 확정본은 다음 등록 전에 `storage.py mark 경로 approved`로 고정한다. 별도 편집은 `copy` 한 벌에서 하고, 공유 파일은 `edit`로 분리한다. 수동 보존은 같은 작업명의 `checkpoint`, 폴더 비교는 `revision`을 사용한다. 다른 세션과 검수 기록은 지우지 않는다.

피규어 링크는 신규·refine 명세의 source에 원문 그대로 넣는다. 로컬 사진을 함께 쓰면 사진 경로를 source에 넣고 --product-url로 링크를 전달한다. [피규어 조사와 독립 조형 검수](../../../mod-work/costume-harness/README.md#피규어-조사와-독립-조형-검수)를 따른다. survey의 construction.json과 body-plan.json을 피팅 전에 확인하고, control에서 design-review.json의 구조 반증과 체형 지시를 함께 처리한다. 기준 피부가 불분명하면 실제 독립 피부 드로우를 body-reference.json에 연결한다. 신규·이식·refine은 레퍼런스의 전신 비율과 매력을 살리도록 체형을 적극적으로 설계하고 재피팅한다. 기준 파일을 사용한다는 이유로 goal이나 refine.preserve에 체형 유지 조건을 추가하지 않는다. 사용자가 확정·유지한 범위만 원문으로 기록한다. 부분 수정은 지정한 부위와 직접 영향만 다룬다.

원단·가죽은 [레퍼런스 분석 시 원단 검색](../../../mod-work/costume-harness/README.md#레퍼런스-분석-시-원단-검색)을 따른다. 하네스가 구독으로 사진 분석과 후보 대조를 수행한다. 메인 에이전트가 검색어·제외어·원단 ID를 미리 정하지 않는다. 사용자가 준 원본 폴더·압축파일 전체를 source로 전달한다. [원본 설계와 제작 명세](../../../mod-work/costume-harness/README.md#원본-설계와-제작-명세)에 따라 plan·refine 전에 blueprint로 착장과 기준 컷을 정한다. 기존 analyze 결과는 blueprint STUDY --send references로 이어간다. 로컬 전용은 local_design을 사용한다. 원본 단위별로 실제 드로우·물리·원본 대조를 연결한다. 구조 반증으로 replan이 나오면 설계를 다시 검토한 뒤 최신 후보를 --previous로 계승한다. 원본 분석만 요청하면 `$h analyze 작업폴더 원본경로 --send references`로 부위 발견부터 제작 기준 종합까지 실행한다. 사용자 지정 대상만 --goal에 반영한다. 누락된 시점·영상 관찰과 사용자 지정 조건은 reference-observations.json으로 보완한다. 기존 의상의 재질 보존 지시가 우선한다.

재질을 적용할 때는 [원단 표면 가공](../../../mod-work/costume-harness/README.md#원단-표면-가공)에 따라 실제 드로우·UV와 이미 구현된 구조를 surface.zones에 연결하고 `survey JOB --out NEW`로 부위별 추가 가공까지 실행한다. 메시가 나중에 확정되면 해당 사본에서 재질 단계를 진행한다. finish-plan.json의 근거와 공유 맵 분리, NEW/work의 실제 연결과 근접 화면을 확인한다. 미지원 구조와 원본 문양 누락은 별도 구현 후 재검사한다. 적용한 원단만 materials의 fabric_id에 기록한다.

1. 새 제작은 new, 기존 결과의 검사만 요청한 경우는 verify, 기존작을 이어받아 종합 개선하는 경우는 [refine](../../../mod-work/costume-harness/README.md#기존작-종합-개선-refine)을 사용한다. refine은 이전 채팅의 요구사항과 불만, 최신본과 확정 기준을 대조해 작업별로 명세를 만든다. plan 대신 `harness.py refine 작업폴더 명세.json`으로 시작하고 guard_registered를 확인한다. 기준본을 먼저 진단하고 next가 refine일 때 별도 사본을 수정한다. 같은 시점과 동작에서 원본·개선 전·후를 비교하고 기존 기능의 회귀를 검사한다. 기존 작업의 기준과 보존 범위는 xxmi-modding의 revision 절차를 따른다. 자동 분류 결과에서 보류된 근거와 필수 부위·시점 누락을 확인한다.
2. 내보내기 전 형상과 드로 목록을 보존한다. 실행 안내의 --reference 또는 --mesh로 bind하고 measure 후 관찰을 보완한다. 기준이 없으면 원본이나 제작 단계에서 재추출한다. 측정 대신 기대 상태나 0을 채우지 않는다. 새 ZZMI 모드의 패널 제작·검증은 zzmi-panel을 따른다. 신발이 있으면 [발과 신발](../../../mod-work/costume-harness/README.md#발과-신발)에 따라 실제 드로우별로 spec.footwear에 독립 양발 기준을 고정한다. 제작·이식·refine 대상 신발은 라이브러리에서 실제 신발과 소재를 먼저 확보한다. 새로 가져온 신발은 fit-library로 착화 자세와 원본 파츠를 먼저 맞춰 조립한다. 첫 편집본을 bind한 직후 control을 실행한다. 피팅은 첫 평가 전에 자동으로 실행되므로 이후 측정·화면·물리는 최신 후보로 진행한다. 사본만 시험할 때는 fit-shoes JOB fit.json --out 새폴더를 쓴다. 지지면·끈 고정점·종아리 연결이 맞지 않으면 해당 부위를 고쳐 같은 기준으로 재검사한다. H13에는 신발 영역을 정면·옆면·위·사선 모두 표시하고 H14에서도 형태를 확인한다.
3. [구독 에이전트의 제작 지시와 재검수](../../../mod-work/costume-harness/README.md#구독-에이전트의-제작-지시와-재검수)를 따른다. 첫 survey의 wear.json과 brief.json에서 부위별 착장·소재·동작·보존 조건을 확인해 제작에 적용한다. 첫 착장부터 같은 자세·시점의 원본과 나히다 화면을 대조한다. 모든 시점·부위의 지문과 영역을 shots와 comparisons에 기록하고 직접 발견한 결함을 남긴다. 구독 비평은 `direct JOB --send comparison`으로 실행한 뒤 control로 재검사한다. 로컬 검사만 요청받은 경우에만 계획에 --local-only를 쓴다.
   - 주 제작 에이전트는 작업자가 사용자에게 물어보던 미감 판단을 매번 구독 비평과 수정 지시로 먼저 해결한다. result.json의 next와 direction.json을 읽고 각 tasks의 revise는 최신 사본에 직접 적용한다. recapture는 요구한 근거부터 보완한다. 지시서를 보여주는 데서 끝내지 않는다. 새 사본을 bind·measure하고 같은 시점에서 재촬영해 control로 다시 평가한다. 개선이 없으면 alternative와 원본을 보고 다른 방법을 시도한다.
   - 사용자 첨언은 즉시 직접 수정한다. 종합 작업을 재개할 때 새 지시와 보존 조건만 JOB/direction-feedback.txt에 정리한다. 직접 수정본을 예전 사본으로 덮지 않는다. [H14 독립 검토](../../../mod-work/costume-harness/README.md#h13-외형-대조와-h14-검토)는 첫 형상과 최종 후보에서 각각 필요하다. 위임할 수 없으면 H14만 보류하고 독립적으로 가능한 작업을 계속한다. 구독 세션 외 유료 API를 호출하지 않는다.
   - [Blender 조형과 나히다 재촬영](../../../mod-work/costume-harness/README.md#blender-조형과-나히다-재촬영)에 따라 제작 에이전트가 명세를 고정하기 전에 viewer의 촬영 구도·비교 영역을 준비한다. 독립 드로우의 조형이 필요한 경우 sculpt에 대상·참조·카메라를 연결한다. 수정 수치는 구독 제작자가 매회 새 화면을 비교해 결정한다. 자동 재촬영 후에도 빠진 측정과 접촉·동작·H14 검사를 보완한다. 횟수 제한이나 보류, 파츠 단독 판정을 납품 승인으로 처리하지 않는다.
   - 새 제작·refine의 첫 편집본과 측정이 준비되면 [자율 제작과 직접 수정](../../../mod-work/costume-harness/README.md#자율-제작과-직접-수정)에 따라 `$h supervise start JOB --send production`으로 실행한다. 로컬 전용·부분 수정·별도 범위 지정은 제외한다. 실행 중에는 같은 작업에 control을 중복 실행하지 않는다. 직접 수정은 해당 JOB에 supervise pause 후 running이 false일 때 최신 candidate.json의 mod에서 진행한다. 사용자가 재개를 지시할 때만 supervise resume JOB --send production으로 이어간다. 상태는 supervise status JOB으로 조회한다. 기존 작업은 실행기와 권한을 그대로 유지한다. 대기·보류·중단은 미완료다.
4. 제작과 refine은 [실행 제어기](../../../mod-work/costume-harness/README.md#실행-제어기)의 `control JOB --wait 120`으로 진행한다. 사용자가 정한 마감은 --until로 지정한다. `permissions JOB`에서 H13 통과와 검토 패킷, 대기 요청, 실제 실행 횟수를 대조한다. 새 작업의 독립 검토는 기본 꺼짐이다. 이 작업의 로그인한 OpenAI ChatGPT 구독에 해당 비교 화면·기준을 보내는 승인이 있을 때만 review-scope JOB --packet 지문으로 자료 범위를 등록한다. 같은 참조·기준과 이 JOB의 수정 후 캡처까지 승인된 경우에만 --revisions를 붙인다. 승인된 범위에서는 control JOB --send independent 또는 제작 제어기가 H14를 관리한다. 매번 횟수를 묻지 않는다. 사용자가 지정한 횟수·단계는 명세의 h14.limit·h14.stages로 제한한다. 자료가 범위를 벗어나면 전송을 보류한다. control.json과 result.json을 대조하고 가능한 수정과 검사를 계속한다. 기존 GPU 물리는 replay-request.json의 드로우 전체를 재생하고 --build로 연결한다. 새 후보는 다시 측정한다. 패널은 --panel-config로 통합한다. 기준이나 라벨을 바꿔 통과시키지 않는다.
5. 공용 Blender 큐에 제출할 때 --args 앞에 --job JOB --candidate 현재ID --estimate 예상초 --timeout 제한초와 추가 --input 경로를 지정하고 별도 천 진단을 audit로 연결한다. 대기 중에는 독립 작업을 병행하고 control로 회수한다. 대기·보류와 실제 결함을 구별한다. 취소되거나 낡은 후보 또는 타 세션의 검사를 재제출하지 않는다. 이전 후보 조회는 status만 쓰고 새 명세로 바꿀 때는 최신 수정본을 bind한 뒤 refine에 --previous 최신JOB을 지정한다.
6. 고칠 수 있는 항목이 남아 있으면 사용자 재지시를 기다리지 않고 수정·검사를 반복한다. 같은 실패가 반복되면 원인과 입력을 분리하고 다른 접근을 시도한다. 완료는 최신 후보의 advance 출력에서 allowed가 true이고 package 경로가 있을 때만 보고한다. 별도 압축이나 구버전으로 대체하지 않는다. 실제 차단 사유가 남으면 작업본과 잔여 항목을 표시한다. 설치는 요청 시에만 하고 게임 입력은 사용자가 한다.

부분 수정에 쓸 수 있는 선택 검사 예시

~~~powershell
& $py -B -X utf8 $h diff $before $after --allow BodyPosition.buf
~~~
