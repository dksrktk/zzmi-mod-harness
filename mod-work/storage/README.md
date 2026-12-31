# 공통 저장소

워크스페이스 루트에서 실행한다. 진행 중인 작업은 해당 작업의 기존 실행기와 서버를 그대로 쓴다. 새 작업부터 적용한다. 기존 세션 폴더, 옛 캐시, 설치본, D·E 드라이브 연결 폴더는 자동 수집하지 않는다.

~~~powershell
$py = "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
$store = "mod-work/storage/storage.py"
$h = "mod-work/storage/auto_harness.py"
& $py -B -X utf8 $store status
~~~

## 구독 실행 범위

새 JOB은 위의 `$h`로 계속한다. 사용자가 허용한 범위에서 에이전트가 아래 명령을 선택한다. `--send`는 이번 명령이 사용하는 자료를 구분한다. 사용자 승인이나 Codex의 승인 검토를 대체하지 않는다. 이미 허용된 동일 범위를 매번 다시 묻지 않는다.

| 작업 | 실행 | 처리 범위 |
| --- | --- | --- |
| 로컬 검사 | `control JOB --wait 0`, `advance JOB`, `measure JOB`, `survey JOB --local-fabric` | 새 구독 호출 없이 작업·검증. control은 기존 피팅과 큐 처리를 포함한다. |
| 참조 분석 | `blueprint STUDY SOURCE --send references` 후 명세를 작성하고 계획 등록 후 `survey JOB --send references` | 사진·영상 표본, 착장·설계·원단 분석 자료와 체형 기획 시 로컬 메시 단면으로 만든 실루엣 도표. analyze·design·surface와 source가 상품 URL인 plan·refine에도 같은 옵션을 붙인다. |
| H13 | `direct JOB --send comparison` | 원본·착장·비교 화면과 관찰, 체형·구조 검수, 수정 지시. 이후 control로 대조한다. |
| 제작 | `supervise start JOB --send production` | 비교 자료와 격리된 편집 사본으로 수정·촬영·대조를 반복한다. H14는 아래의 작업별 등록 범위에서만 실행한다. 사용자 지시로 재개할 때만 resume에 같은 옵션을 붙인다. status와 pause에는 붙이지 않는다. |
| 독립 검토 | `control JOB --send independent --wait 0` | 등록된 H13 통과 후보의 비교 기준과 번호가 붙은 화면을 대조한다. 첫 형상과 최종 빌드를 구분한다. |

구독은 ChatGPT에 로그인한 Codex CLI를 사용한다. 제품 웹 조사는 공개 URL과 제목만 검색한다. 사용자 금지 자료가 섞이면 전송 전에 제외한다. 명령별 전송 대상과 목적을 명확히 밝힌다. 로컬 조작·자료 정리·구독 전송을 한 명령에 섞지 않는다.

제작을 재개하지 않고 별도 사본에서 H13 실호출만 요청받으면 `direct JOB --send comparison --diagnostic`을 사용한다. 직접 작업 요청에서 등록되지 않은 독립 사본에만 적용한다. 후보와 측정본의 파일 해시가 일치해야 한다. 기존 작업·중단 작업에는 사용하지 않는다. 새 사용자 입력이나 중단이 들어오면 후속 호출을 멈춘다. 구독 CLI가 시작에 실패한 경우에는 실제 응답과 분리해 기록하고, 권한 문제라면 필요한 범위로 정식 승인을 요청한다.

1. `permissions JOB`에서 현재 후보와 H14 패킷·단계, 요청 상태, 차단 범위와 호출 내역을 읽는다. `calls.started`는 CLI 실행, `received`는 응답 수신이다. 최종 검토 통과는 원래의 검수 증거로 확인한다. `budgetReservations`는 예산 기록이다. 구버전은 원래 requests와 검토 결과를 직접 대조한다.
2. 새 작업은 H14 전송이 기본 꺼짐이다. 아래 절차로 승인된 범위만 등록한다. 기존 관리 작업은 기존 실행기와 `h14 JOB --send independent --packet 지문 --stage first --limit 누적상한`을 유지한다. 실행 상태가 불분명하면 같은 요청을 반복하지 않는다.
3. Codex가 명령을 시작하기 전에 거부하면 내부에서 관찰할 수 없다. 실제 거부 사유를 `defer JOB 범위 "사유"`로 기록한다. 현재 후보가 그대로이고 감독 작업·직접 수정·중단이 없으면 로컬 검사를 다시 실행한다. 다른 범위의 허용된 작업은 계속한다. 동일 명령 재시도나 다른 경로를 통한 우회를 금한다. 사용자가 허용 범위를 새로 지정하거나 위험을 해소한 뒤에만 해당 명령에 `--resolved "변경 근거"`를 붙인다.
4. 최신 버전만 열 때는 `view-target JOB 후보ID`의 mod 경로를 쓴다. 파일 변경이나 다른 후보면 먼저 사용자 수정 상태를 확인한다. 이전 탭을 재사용해 구버전을 표시하지 않는다.

### 승인된 비교 자료의 독립 검토

- 외부 처리 대상은 로그인한 OpenAI ChatGPT 구독이다. 하네스 실행 요청 자체를 임의의 로컬 자료 전송에 대한 동의로 사용하지 않는다. 이 작업에서 해당 수신자·자료·목적에 대해 받은 사용자의 승인을 확인한다. 이미 승인된 범위에서 검토 횟수를 다시 묻지 않는다. 플랫폼의 실행 승인은 그대로 적용된다.
- `permissions JOB`의 H14.packet과 실제 blind.json의 참조·기준본·후보 화면과 검토 기준을 확인한다. 그 묶음만 승인된 경우 `review-scope JOB --packet 지문`으로 등록한다. 이 명령은 전송하지 않으며 자체적으로 권한을 부여하지 않는다. 수정 후 비교 화면도 승인된 경우에만 `--revisions`를 추가한다. 원본과 기준본은 등록한 파일 내용에 한정한다. 수정 화면은 해당 JOB 안의 `captures/` 또는 자동 촬영한 `recapture-*/views/` 아래에 둔다. 다른 JOB이나 다른 원본에 자동 승계하지 않는다.
- 이후 `control JOB --send independent` 또는 허용된 `supervise start JOB --send production`이 검토 후 다시 평가한다. 검토 자료 등록 전에 시작한 제어기는 H14에서 대기한다. 사용자 지시로 일시 중단한 작업은 재개 지시 전까지 유지한다. 사용자가 직접 제한한 경우에만 명세에 `"h14":{"limit":2,"stages":["first","final"]}`처럼 넣는다. limit은 첫 형상·최종본 합산 상한이며 0은 비활성이다. `--local-only`는 구독 전송을 끈다.
- 같은 단계에서 화면 내용이 같거나 대기 요청이 있으면 재호출하지 않는다. 새 화면도 미해결 부위·시점 수가 연속 세 번 줄지 않으면 보류한다. `permissions JOB`의 H14.hold와 ticket으로 자료 범위·중복·예산·보류를 구분한다. 검토가 보류되거나 실패하면 합격 처리하지 않는다.
- 일반 샌드박스에서 Codex 상태 DB와 앱 서버 초기화가 모두 실패해 응답이 없었을 때만, 정식 실행 권한 문제가 해결된 뒤 `control JOB --send independent --retry-start 패킷지문`으로 한 번 복구할 수 있다. 기존 시도도 예산과 상한에 포함한다. 승인 거부나 시간 초과, 응답 여부가 불분명한 경우에는 적용하지 않는다.

## 작업 사본과 보존

- 새 plan·refine부터 control·supervise·advance까지 [하네스 명령](../costume-harness/README.md)은 `$h`와 위의 구독 실행 범위를 적용한다. JOB에 storage-owner.txt가 없으면 기존 하네스로 연결한다. 관리 작업은 사용한 저장 관리 코드도 후보에 함께 기록한다. 상태 확인과 일시 중단은 저용량 상태에서도 가능하다.
- 게임 물리 생성은 `& $py -B -X utf8 mod-work/storage/managed_lab.py $source`로 실행한다. 입력 모드 폴더의 원단은 공유하고 계산용 버퍼는 독립화한다. ZIP 입력은 추출량을 먼저 예약한다. 기존 실험실 UI나 원래 실행기를 직접 호출한 경우에는 이 관리가 적용되지 않는다.
- 일반 제작에서는 copy로 편집할 폴더 한 벌만 유지한다. 저장할 때는 checkpoint, 뷰어에서 폴더로 비교할 때는 revision을 사용한다. 차수 번호를 붙이지 말고 같은 작업명을 반복한다. 승인·배포 검증용 독립본과 게임 설치본에는 공유 링크를 만들지 않는다.
- 동일 볼륨의 새 경로에만 생성한다. 원본을 직접 링크하지 않는다. 내용이 같은 대용량 리소스는 공통 저장소에서 읽기 전용으로 공유한다. 쓰기 대상만 사전에 `--private`으로 지정하거나 편집 직전에 `edit`로 분리한다. 외부 프로그램에서 읽기 전용을 강제로 해제하지 않는다.
- 일반 샌드박스에서 하드링크가 제한되면 복사량 전체를 예약하고 독립 사본으로 자동 전환한다. 별도 권한이나 상주 프로그램은 필요 없다. checkpoint는 파일 내용이 같으면 저장소에서 재사용한다. restore는 새 경로에 내용이 독립적인 작업 사본을 만든다.

~~~powershell
& $py -B -X utf8 $store copy $source $newFolder --private BodyPosition.buf
& $py -B -X utf8 $store edit "$newFolder/TopDiffuse.dds"
& $py -B -X utf8 $store checkpoint $newFolder $outfit
& $py -B -X utf8 $store revision $newFolder $outfit
& $py -B -X utf8 $store mark $keepPath approved
& $py -B -X utf8 $store checkpoint $newFolder $outfit --role approved
& $py -B -X utf8 $store restore $checkpointPath $newFolder2
& $py -B -X utf8 $store size $newFolder
~~~

같은 세션과 작업명 안에서 checkpoint와 revision은 각각 최신·직전 한 벌씩 남긴다. 새 차수가 정상 등록되면 두 차수보다 오래된 사본을 즉시 회수한다. 보관 기록에서 사라진 파일은 다른 보관본과 공유되지 않을 때만 회수한다. 최적본은 별도로 교체하고 직접 지정한 approved와 recovery는 따로 유지한다. 사용자 확정본은 교체 전에 mark로 고정한다.

하네스는 JOB별로 자동 생성한 후보를 bind한 뒤 최신·직전 사본을 유지한다. 검수에서 생성하는 최적·복구본은 종류별로 최근 한 벌을 유지한다. 탈락한 조형 비교본과 중간 피팅본의 mod 폴더, 내보내기가 끝난 조형 계산 배열은 회수한다. 촬영본과 판정·피팅 기록은 남긴다. 원본·기준본, 직접 만든 작업본, 일반 copy, 활성 검증 빌드는 이 순환 대상에 넣지 않는다. 교체된 폴더, 내용이 달라진 사본과 사용 중인 경로는 건너뛴다. 직전본으로 되돌릴 때는 그 폴더를 다시 bind한다.

## 예산과 자동 회수

- 상태는 `mod-work/.managed-storage` 아래 저장한다. status는 이 저장소가 관리하는 할당량과 예약량, 해당 드라이브의 남은 공간을 바이트로 표시한다. size는 지정 폴더 안에서 동일 파일 ID를 한 번만 센다. 폴더끼리 공유하는 파일은 공통 상위 폴더에서 비교한다.
- 기본 한도는 드라이브 여유 12 GiB 유지, 세션 12 GiB, 전체 64 GiB, 이 중 동작 캐시 12 GiB다. `limits.json`에서 `floor`, `job`, `total`, `cache`는 바이트 단위, `hours`는 시간 단위로 필요 항목만 지정한다. 독립 터미널에서는 `$store --owner $stableJobId status`처럼 고정 ID를 쓴다. 저장소 외부의 임의 파일 쓰기까지 막는 운영체제 할당량은 아니다.
- 새 동작 검수 서버는 기존 서비스가 종료된 뒤 로컬 뷰어의 `mod-work/nahida-panel-viewer/motion/start.ps1`로 시작한다. 기존 서버를 강제로 종료하지 않는다. 물리 입력, 실행 코드와 원본 동작을 기준으로 무손실 압축 프레임을 재사용한다. 텍스처와 경로만 바뀌면 위치 계산을 재사용하고, 화면 선택과 모델 식별은 분리한다. 용량이 부족하면 현재 열려 있지 않은 캐시를 오래된 순서로 회수한다.
- 뷰어가 모델이나 재생 기록을 내보내면 다른 사용자가 없는 자체 캐시를 회수한다. 새 작업 시작 시 기본 48시간이 지난 자기 세션의 잔여 trial·version과 사용이 끝난 캐시도 검사한다. `gc`는 이 만료 목록을 보여주며 `gc --apply`가 실제 적용한다. 정상적인 차수 교체는 이 대기 시간과 무관하다.
- 동기식 시험은 `& $py -B -X utf8 $store trial 1024 $py -B $absoluteScript`처럼 예상 MiB를 예약한다. 스크립트의 작업 디렉터리와 NAHIDA_TRIAL이 임시 폴더다. 종료 또는 예외 시 임시 자료를 회수한다. 재현 조건과 검증 결과만 별도 출력한다. 비동기 큐는 작업이 끝나기 전에 임시 범위를 벗어나지 않는다. 예약은 예상량에 대한 사전 검사이므로 실제 출력이 더 클 수 있으면 배치별로 분리한다.

## 검증

`test_auto_live.py --check`는 시험 도식으로 로컬 전제 조건을 검사한다. `--run`은 별도 시험용 도식으로 실제 ChatGPT 구독을 두 번 사용하므로 실호출을 요청받은 경우에만 실행한다. 이 폴더에서 `& $py -B -X utf8 -m unittest test_auto test_execution test_storage test_integrations`로 저장소와 연동을 검사한다. `test_live.py`는 시시아 진단본의 해시를 확인한 뒤 하드링크 호출을 차단하고 독립 사본 8개와 자동 정리된 결과의 실제 할당량을 대조한다. `--harness`는 격리된 작업으로 하네스 회귀 검사를 실행한다. `--links`는 하드링크가 허용된 환경 전용 추가 시험이다.
