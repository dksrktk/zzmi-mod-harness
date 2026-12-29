# 원단 표면 실험

## 의상에 사용할 원단 찾기

[샘플북](library/index.html)에서 소재를 검색해 주름·구면·의상 부위의 화면을 바꿔 본다. [목록](library/summary.json)의 `key`가 원단 ID다. `library/dds/<ID>`의 check.json에는 입력 해시·색 공간·압축 오차·추정값, gpu.json에는 조명·알파 검사, replay.json에는 의상별 GPU 측정값이 있다. 원본에서 구분하기 어려운 마스크나 노멀은 `review`에 표시하고 사본 제작에서 차단한다.

이 폴더에서 다음 명령을 실행한다. 결과는 `library/outfits/<새 이름>/copy` 아래에만 쓴다. 이름이 이미 있으면 중단한다. 활성 모드와 하네스는 변경하지 않는다.

```powershell
$py = "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
& $py -B apply_fabric.py sweater PolyHaven/knitted_fleece knit-test
& $py -B apply_fabric.py veil PolyHaven/crepe_georgette veil-test
& $py -B apply_fabric.py sleeve 3DTextures/fabric-lace-020 silk-test --satin PolyHaven/crepe_satin
```

- 일반 불투명 원단은 원래 염색과 UV 결 방향을 유지한다. 원단 자체의 색을 쓸 때는 `--source-color`를 지정한다. 공급처의 가로·세로 크기가 있으면 각 드로우의 삼각형에서 측정한 UV당 표면 길이의 중앙값으로 반복 횟수를 구한다. 없으면 UV를 유지하고 근거가 있을 때만 `--tile-mm 가로 세로`를 지정한다. UV0 외의 정점 속성을 보존한다.
- 다른 모드는 대상 이름 자리에 INI 경로를 쓰고 `--resource Knit`처럼 독립된 네 맵의 공통 이름을 명시한다. 40바이트 위치 버퍼, 20·24바이트 TexCoord의 UV0, R32 인덱스, 인접한 SetTextures와 단일 드로우에 한정한다. 원래 재질에 다른 부위가 섞여 있거나 별도 UV를 읽는 경우 해당 부위의 연결을 먼저 분리한다. 일반 사본은 원본 채널과 파일 형식을 보존하려고 무손실로 저장하며 추가 광택 패스를 삽입하지 않는다.
- `sleeve`는 벨리나 먹빛 한복 전용 TTL 투명도와 SilkPS 반사 패스다. 소매와 말기의 색·기존 문양 배치를 유지한다. 설치본의 구조와 일치해야 하며, 게임에서 TTL이 활성화되어야 구멍이 표시된다. `audit.json`과 `verification.json`을 확인한다.

## 전체 변환과 검사

```powershell
& $py -B batch.py --workers 4
& $py -B gpu_batch.py
& $py -B replay.py
& $py -B catalog.py
& $py -B test_library.py -v
```

`batch.py --force 원단ID`로 변경한 원단을 다시 만든다. SBSAR 파일은 Adobe sbsrender가 있는 환경에서 `substance.py --renderer 실행파일경로`로 출력한 뒤 위 순서를 따른다. 출력 도구가 없으면 변환 목록에서 대기 상태로 둔다.

의상 시험은 [세 대상의 실제 메시와 UV](library/geometry.json)에 동일한 벨리나 색상 픽셀 셰이더와 방향성 광택 패스를 쓴다. 추출한 프레임의 일부 상수·조명과 재구성한 정점 셰이더를 사용한다. 알파가 있는 원단은 TTL 마스크와 반전 출력을 비교하고 한복 소매에서 TTL 합성과 깊이를 검사한다. 스웨터·베일의 알파 비교 화면은 마스크를 배경과 합성한 것이다. 실제 사본의 색 유지나 개별 캐릭터의 게임 내 셰이더, 동작, 최종 후처리까지 보장하지 않는다.

## 독립 표면 실험

[원단 비교](index.html)에서 조명 위치 또는 배경을 바꾼다. 화면은 저장된 BC7·BC5·BC4 텍스처를 다시 읽고 RTX 5060 Ti의 D3D11 픽셀 셰이더로 렌더한 결과다. 대상은 단일 원단 표면이다. 하네스, 게임 설치본, 기존 캐릭터 사본을 바꾸지 않는다.

## 자료와 출력

[원단 서랍](../../asset-library/fabrics/index.html)의 3DTextures 020·024·046, Poly Haven 크레이프 새틴과 벨루어 벨벳을 사용한다. 원본 파일별 해시와 원단별 밉 측정은 [dds](dds/) 아래 각 폴더의 check.json에 있다.

| 파일 | 형식 | 사용 |
| --- | --- | --- |
| Diffuse.dds | BC7 sRGB | RGB는 색상, A는 원본이 제공한 실의 피복률 |
| NormalMap.dds | BC7 선형 | RG는 DirectX 접공간 노멀 |
| LightMap.dds | BC7 선형 | B는 반사 강도. 새틴과 벨벳에 SpecularIOR를 근사 적용 |
| MaterialMap.dds | BC7 선형 | G는 1 − 거칠기 |
| Weave.dds | BC5 선형 | RG는 결의 축과 방향성 강도 |
| Occlusion.dds | BC4 선형 | R은 주변광 차폐 |

기본 네 장의 여분 채널은 기존 스웨터의 원단 맵을 기준으로 두었다. BC 압축에는 손실이 있어 재질 구간과 발광 구분, 불투명 알파를 별도 검사한다. 방향과 차폐는 추가 슬롯 t4, t5에 연결한다. [독립 셰이더](cloth.hlsl)에서 사용하는 슬롯과 입력 형식은 해당 실험용이다. 기본 게임 셰이더가 추가 슬롯이나 알파를 그대로 읽는다고 가정하지 않는다.

## 처리 방식

- 레이스 원본의 Opacity를 유지한다. 축소할 때 색은 선형 공간에서, 결·법선·색은 실제 피복률에 따라 가중 평균한다. 4배 MSAA의 픽셀별 샘플 마스크로 구멍은 깊이를 쓰지 않게 한다. 검은색과 흰색 후면 카드를 나중에 그려 피복률과 노출 비율을 비교한다. 유리식 반투명과 여러 겹의 산란은 검증 범위 밖이다.
- 레이스의 일반 노멀맵 방향은 Height 기울기와 대조한다. 실 경계의 역방향 노멀은 앞쪽 반구로 제한한 뒤 기울기 각을 절반으로 줄인다. 국소 기울기의 구조 텐서에서 실의 방향을 추정한다.
- 새틴과 벨벳은 원본 회전 맵 1을 한 바퀴로 해석하고 180도 주기를 가진 섬유 축을 두 배 각도의 벡터로 저장한다. 방향이 상쇄되는 밉에서는 방향성이 줄어든다. 광택은 비등방 GGX로, 벨벳의 잔털은 Charlie 모델로 계산한다. 잔털 강도 1.15는 시각 비교용 설정값이다.
- [검증 기록](gpu-check.json)의 방향 측정은 구면에서 반사 성분의 밝기 제곱을 가중치로 둔 주축을 구한다. 결만 90도, 180도 바꾸고 방향성을 껐을 때와 비교한다. 평면에서 조명의 방위각을 바꿔 추가 검사한다. [반사광 비교](direction.png)는 모양 확인을 위해 행별로 새틴 12배, 벨벳 95배 밝게 표시한다. 두 행의 절대 밝기를 비교하지 않는다.

## 재현

이 폴더에서 작업공간의 Python을 사용한다. 기존 로컬 ISPC 인코더와 D3D11 장치 모듈을 이용한다. pack.py는 이 폴더의 dds 하위 결과를, gallery.py는 비교 이미지를 다시 만든다.

```powershell
$py = "$HOME/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
& $py -B pack.py
& $py -B verify.py
& $py -B gallery.py
```

이 다섯 표면의 독립 시험은 의상별 검사와 별도로 실행한다.
