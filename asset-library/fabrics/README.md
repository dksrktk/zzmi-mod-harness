# 원단 서랍

## 에이전트 검색과 선정

워크스페이스 루트에서 부위별로 아래 도구를 실행한다. 후보를 좁힐 때는 `--json --no-sheet`, 선정할 때는 기본 비교표를 사용한다. 활성 모드와 의상은 그대로 둔다.

```powershell
$find = './asset-library/fabrics/fabrics.ps1'
& $find '아스트라 수녀복 몸판 검정 무광 촘촘한 불투명 원단' --limit 3
& $find '하얀 꽃무늬 레이스 소매' --coverage 0.3 0.7 --target sleeve
& $find '두꺼운 니트' --target sweater --json --no-sheet
& $find '매끈한 유광 가죽 부츠' --roughness 0.2 0.55
& $find --similar 'PolyHaven/knitted_fleece' --ignore-color
& $find '레이스' --image 'D:/reference.png' --crop 50 80 400 380
```

- 한 번에 한 부위와 한 색을 검색한다. 의상·부위는 용도별 순위에, 소재·무늬·명시적 표면 조건은 후보 제한에 사용한다. 한글과 영문 키워드를 조합하며 일반 문장을 모두 해석하지는 않는다. `intent`에서 인식한 조건을 확인한다. `레이스 제외`, `꽃무늬 없는` 같은 표현을 지원한다. 확인한 무늬는 [무늬 태그](index/motifs.json)에 있다.
- `--image`에는 평평하고 가려지지 않은 원단 영역을 사용한다. `--crop`은 EXIF 방향 보정 후 왼쪽·위·오른쪽·아래 픽셀 좌표다. 색 분포, 여러 배율의 명암, 결 방향과 공간 주파수를 원본 색상·압축 맵·조명별 렌더와 대조한다. `--similar`는 기존 ID의 DDS 수치와 소재 계열도 비교하고 자기 자신을 제외한다. 외부 사진에서는 조명과 크기 차이가 있으므로 비교표의 실제 조직을 확인한다.
- `--source-only`는 목표색과 원색이 가까운 후보만 남긴다. 기본은 재염색 후보도 포함한다. 색을 지정하면 D3D11에서 동일 조명으로 시험 염색한다. `--ignore-color`는 이미지 비교에서 평균색 차이를 생략한다. 목표색 시험은 원본 맵의 선형 밝기 대비를 유지한 별도 표면 렌더다. 의상 화면은 원단 고유색을 사용한다.
- `--roughness`는 원본 거칠기 맵이 있는 원단의 변환 후 거칠기, `--coverage`는 알파 피복률의 하한·상한을 0~1로 받는다. 거칠기 0.65 이상을 무광, 0.58 이하를 유광 후보로 분류한다. `--native-flow`는 원본 결 방향·강도 맵, `--measured-size`는 공급처의 반복 크기가 있는 후보로 제한한다. 요철과 결 세밀도는 노멀맵 변화량에서 구한 상대값이다. 두께감과 신축 여부는 소재군 추정이다. 물리 계산에 쓸 실측치로 해석하지 않는다.
- `--target sweater`와 `--target veil`은 벨리나 스웨터와 아스트라 베일의 불투명 기본 연결만 남긴다. `--target sleeve`는 벨리나 먹빛 한복의 레이스·광택 조합용이다. 다른 의상은 대상을 생략하고 해당 드로우의 공유 맵과 투명도 경로를 별도 확인한다.
- 기본 출력은 `comparisons/<고유 폴더>/compare.png`와 `candidates.json`이다. `results`에는 순위, 이유, 필요한 재염색, 맵과 검사 파일의 절대 경로, 적용 조건이 들어간다. 점수는 같은 검색 안에서 순서를 정하는 용도다. 1위로 자동 확정하지 않는다. 요청한 실루엣과 무늬를 비교하고 `apply_args_template`의 새 사본명과 짝 원단 ID를 채워 [적용 도구](../../mod-work/fabric-surface/README.md)를 따로 실행한다. 명령의 기본 염색은 기존 옷의 평균색을 따른다.
- 검토가 남은 원단, 렌더러 대기 원단과 검사 후 파일이 바뀐 후보는 선정에서 제외한다. 정확한 ID를 검색하면 차단 원인을 확인할 수 있다. 종료 코드 0은 후보 있음, 1은 조건 불일치 또는 차단, 2는 입력·색인 오류다.

원본과 [DDS·GPU·의상 검사](../../mod-work/fabric-surface/README.md)를 갱신한 뒤 이 폴더에서 워크스페이스 Python으로 `features.py`를 실행한다. `test_search.py -v`는 검색과 차단 검사를 수행한다. `benchmark.py`는 내부 원본과 렌더의 가로·세로 중앙 80%를 검색해 [원본 순위](index/retrieval.json)를 기록한다.

[로컬 검색](index.html)에서 한글 소재명이나 영문 이름으로 찾고 채널을 선택한다. 카드의 파일 목록에서 각 맵을 연다. 검색과 미리보기는 오프라인에서도 된다. Mood 사전의 개별 항목은 원문으로 연결된다.

## 제작 후보

[DDS·의상 샘플북](../../mod-work/fabric-surface/library/index.html)에서 원단별 조명과 부위별 결과를 비교한다. 같은 ID의 압축 맵과 검사 결과는 [변환 목록](../../mod-work/fabric-surface/library/summary.json)과 [사용 절차](../../mod-work/fabric-surface/README.md)를 따른다.

[전체 색인](catalog.json)에 407개 세트가 있다. 색상 맵을 미리 볼 수 있는 390개와 전용 도구에서 출력해야 하는 SBSAR 17개다. 원단, 가죽, 색 변형, 인테리어 직물을 포함한다. 서로 다른 옷감 종류나 게임 검증 완료 건수로 세지 않는다.

| 폴더 | 내용 | 이용 조건 |
| --- | --- | --- |
| [ambientCG](materials/ambientCG) | 2K 자료 141개와 SBSAR 17개. 압축 해제본은 [ready](materials/ambientCG/ready)에 있다. | [CC0](https://docs.ambientcg.com/license/) |
| [Poly Haven](materials/PolyHaven) | 45개 세트의 2K 맵, Blender 및 MaterialX 자료 | [에셋 CC0](https://polyhaven.com/license) |
| [3DTextures](materials/3DTextures) | 원단과 가죽 204개 세트. 공개 폴더에 있는 해상도를 유지했다. | [CC0](https://3dtextures.me/about/) |

- 색인은 이 폴더 기준 상대 경로를 쓴다. `id`로 세트를 식별하고 `maps`의 채널별 경로 배열에서 선택한다. 분류는 파일명 기반이다. `dimensions_mm`은 공급처가 제공한 크기이며 비어 있으면 확인이 필요하다.
- 의상에 옮길 때는 대상 드로우가 읽는 원본 맵과 UV, 채널의 의미, 색 공간부터 확인한다. 결의 방향과 반복 크기에 맞춰 같은 영역의 맵을 함께 옮긴다. NormalGL과 NormalDX의 방향, 레이스 Mask와 Opacity의 내용은 직접 확인한다. 일부 세트는 Roughness 대신 Specular를 제공한다.
- 일반 PBR 맵은 재료로 쓰고 대상 셰이더에 맞게 변환한다. 저장한 출력을 다시 읽어 원본과 같은 조명에서 근접 및 전신으로 확인한다. 색상 맵 미리보기만으로 게임의 광택이나 투명도를 판단할 수 없다.

## 관찰 및 실측 자료

- [본 대학교 UBOFAB19](https://cg.cs.uni-bonn.de/btf/bonn_svbrdf_database.html)의 SVFresnel 피팅 결과는 [20개 분류, AxF 378개](research/bonn/index.json)다. 연구용으로 분리했다. 대용량 원시 스캔과는 구별한다. 게임에 복사하지 않는다.
- [MIT Fabric Property Dataset](https://people.csail.mit.edu/klbouman/pw/projects/materialproperties/dataset.html)의 [실측표](research/mit/measurements.csv)는 원단 30종의 시편 52행을 담고 있다. [원본](research/mit/matprop.xlsx) 단위와 함께 두께 mm, 면적당 무게 g/㎡, 시편별 신뢰도, 대응 영상명을 기록했다. 신뢰도는 1이 가장 높다. [실측 요약](research/mit/materialproptable.png)과 [자료 설명](research/mit/README.txt)을 같이 본다. MIT 시편 번호와 다른 라이브러리의 일련번호는 무관하다.
- [시편 1·2의 바람 세기별 영상 6개](research/mit/samples)를 바로 열 수 있다. 전체 MIT 영상은 `research/mit/videos.zip`에 보관한다. `wind.py`는 전체 전송 뒤 영상명 90개와 압축 내부 CRC를 검사해 `videos.json`을 만든다. `.partial`은 미완료다. 전송이 멈춘 경우에만 이 폴더에서 Python으로 `wind.py`를 한 번 실행해 이어받는다.
- [Mood 원단 사전](https://www.moodfabrics.com/pages/fabric-dictionary) [표제어 677개](index/fabric-links.json)와 [Seamwork 실크 안내](https://www.seamwork.com/fabric-guides/the-ultimate-guide-to-sewing-with-silk)는 참고용이다. `index/`의 수집 HTML은 외부 스크립트가 포함될 수 있는 원문 캐시다. 검색은 상위의 [원단 서랍](index.html)을 사용한다.

## 도구와 외부 자료

[보관 목록](tools/archives.json)에 원본 ZIP의 커밋과 파일 목록을 기록했다. [소스 발췌](tools/source)는 읽기 전용 참고 목적이다. 사용 전에 각 저장소의 라이선스와 호환성을 확인한다. 설치·자동 실행 설정은 변경하지 않았다.

| 참고 대상 | 찾을 내용 |
| --- | --- |
| [Blender Skills](tools/source/blender-skills/skills) | 의상, PBR, 베이킹, 에셋 검사 |
| [Reference PBR](tools/source/reference-pbr-skill/skills/build-reference-pbr) | 참조 이미지에서 재질 제작 |
| [ThunderLoom](tools/source/ThunderLoom) | 직조 셰이더와 WIF 패턴 예제 |
| [Poly Haven Assets](tools/source/polyhavenassets) | Blender 에셋 연결 |
| [XIYAG ZZZ Shader](tools/source/Blender-ZZZ-XIYAG-Shader) | 게임풍 셰이더 참고 파일 |

[SHIMA SEIKI](https://www.shimaseiki.com/product/design/downloads/fabsim_for3d_form/), [Neela](https://www.neelablue.com/resources/3d-denim-fabric-samples), [Vizoo](https://www.vizoo3d.com/physx-trial/), [Adobe Substance](https://substance3d.adobe.com/assets/allassets/eda4b6d5f2534608fe26b0219d7860676870c10c?category=Fabric)는 안내 페이지 또는 카탈로그만 있다. 신청·로그인·이용 권한이 필요한 원단 파일은 포함하지 않았다.

## 검사 범위

`requests/`에 공개 원본 주소, `checked-ambient.json`과 `checked-fabric.json`에 수집 파일의 SHA-256과 검사 정보를 저장했다. PNG와 JPEG는 디코딩하고 ZIP은 내부 파일을 읽었다. EXR은 헤더, SBSAR는 내부 어셈블리 유무, AxF는 HDF5 헤더와 기록된 파일 길이를 확인했다. 프로그램 호환성이나 게임 결과를 보증하지 않는다. `catalog.py`는 검사된 로컬 파일에서 색인과 검색 페이지를 다시 만든다.
