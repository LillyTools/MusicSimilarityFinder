# AI_WORK_GUIDE.md

이 문서는 새 AI 개발자가 프로젝트를 인계받아도 요구사항을 잘못 해석하거나, 사용자가 원하지 않는 기능으로 방향을 바꾸지 않도록 작성한 개발 지침이다.

**작업을 시작하기 전에 반드시 `README.md`와 이 문서를 모두 읽는다.** README는 제품 목표와 요구사항의 요약이고, 이 문서는 구현·검증 시 지켜야 할 상세 계약이다.

## 1. 가장 중요한 목표

이 프로그램은 **동일 녹음의 유사본**을 찾는 오디오 내용 기반 음악 비교 프로그램이다.

찾아야 하는 예:

- 동일한 녹음이 MP3/FLAC/AAC/OGG/OPUS 등 서로 다른 포맷으로 저장된 경우
- 같은 오디오를 다른 비트레이트 또는 샘플레이트로 재인코딩한 경우
- 음량이 조정된 경우
- 앞이나 뒤에 짧은 무음이 추가되거나 제거된 경우
- 파일 태그만 수정된 경우

찾는 것이 주목적이 아닌 예:

- 같은 노래의 다른 연주/커버
- 라이브 버전과 스튜디오 버전
- 리믹스/편곡/리마스터로 실제 음향이 달라진 버전
- 멜로디나 코드 진행만 비슷한 다른 곡

결과는 자동 삭제 대상이 아니라 사용자가 직접 확인할 후보이다.

## 2. 변경하면 안 되는 제품 원칙

1. 태그 기반 일치율이나 파일명 기반 일치율을 구현하지 않는다.
2. 파일 크기를 음악 유사도 점수에 넣지 않는다.
3. 순수 파일 해시는 기본 활성화하지 않는다. 설정을 켰을 때만 계산한다.
4. 파일 크기와 수정 시간은 선택 가능한 캐시 무효화 조건일 뿐, 오디오 유사도 기준이 아니다.
5. 결과는 유사한 파일 그룹으로 표시한다.
6. 그룹 내 파일을 사용자가 하나씩 재생해 비교할 수 있어야 한다.
7. 오디오 지문을 이미지로 시각화한다. 이미지 픽셀 비교를 음악 판정의 원본 알고리즘으로 사용하지 않는다.
8. GPU가 없어도 전체 기능은 CPU로 작동해야 한다.
9. 여러 GPU가 있으면 가능한 한 모두 사용하거나 사용자가 개별 장치를 선택할 수 있어야 한다.
10. 검색 폴더와 체크 옵션은 재실행 후에도 보존한다.
11. 원본 오디오 파일을 변경하지 않는다.
12. 첫 버전에서는 자동 삭제 기능을 만들지 않는다.

이 원칙을 변경하려면 기능 구현 전에 사용자 확인을 받는다.

## 3. 요구사항 상세 계약

### 3.1 검색 폴더

- 폴더를 여러 개 추가할 수 있다.
- 폴더를 개별 제거할 수 있다.
- 검색 폴더 목록을 설정 파일에 저장한다.
- 앱을 재실행하면 기존 목록을 복구한다.
- 하위 폴더 포함은 지원하며 기본 활성화한다.
- 심볼릭 링크 포함 여부는 별도 옵션이다.
- 심볼릭 링크를 포함할 때 순환 참조와 동일 파일 반복 등록을 방지한다.
- 존재하지 않는 폴더는 목록에서 임의 삭제하지 말고 사용할 수 없음 상태로 표시한다.

### 3.2 재생시간 후보 필터

파일 크기로 후보를 제한하지 않는다. 길이 단위 필터는 두 개가 독립적이다.

- `%` 오차 한도: 체크박스와 수치 입력
- `초` 오차 한도: 체크박스와 수치 입력
- 두 필터가 동시에 켜진 경우 AND / OR 선택
- 단일 필터만 켜진 경우 그 필터만 사용
- 두 필터 모두 꺼진 경우 재생시간 사전 제한 없음

정의:

```python
seconds_diff = abs(duration_a - duration_b)
percent_diff = seconds_diff / max(duration_a, duration_b) * 100.0
```

조건:

```python
percent_ok = percent_diff <= max_percent
seconds_ok = seconds_diff <= max_seconds
```

결합:

- AND: 활성화된 모든 조건을 만족
- OR: 활성화된 조건 중 하나 이상을 만족

주의:

- 비활성화된 조건은 결합에서 제외한다.
- 두 조건이 모두 비활성화된 경우 OR/AND 설정과 관계없이 길이 필터를 끈다.
- 0초 길이, 메타데이터 오류, 디코딩 실패는 비교 후보에서 제외하고 오류 상태를 기록한다.
- 임계값은 음수가 될 수 없다.
- 계산 경계값을 포함(`<=`)하는 동작을 테스트한다.

### 3.3 캐시 재검사

다음 옵션은 각각 별도 bool 값이며 설정 파일에 저장한다.

```json
{
  "cache": {
    "recompute_when_size_changes": true,
    "recompute_when_mtime_changes": true,
    "use_file_hash": false
  }
}
```

판정 규칙:

- 캐시에 없는 새 파일: 항상 분석
- `recompute_when_size_changes`가 켜져 있고 크기가 다름: 다시 분석
- `recompute_when_mtime_changes`가 켜져 있고 수정 시간이 다름: 다시 분석
- 둘 다 켜져 있음: 둘 중 하나라도 달라지면 다시 분석
- 하나만 켜져 있음: 해당 조건만으로 무효화
- 둘 다 꺼져 있음: 이 두 값의 변경으로는 재분석하지 않음
- 특징 추출 알고리즘 버전/주요 파라미터가 달라짐: 캐시 형식 호환성을 확인하고, 호환되지 않으면 재분석
- 사용자가 `전체 재분석`을 누름: 조건과 무관하게 다시 분석
- 파일이 검색 범위에서 사라짐: 오래된 경로 레코드를 안전하게 정리하거나 미존재 상태로 처리

파일 수정 시간은 `st_mtime_ns`를 저장한다. 저장 시간 정밀도가 다른 파일 시스템에서는 실제 반환 값을 사용한다.

크기/수정 시간을 모두 끄면 동일한 크기·시간 값으로 바뀐 파일 내용을 감지하지 못할 수 있다. 설정 UI에서 그 의미를 설명한다.

### 3.4 파일 해시

- SHA-256/BLAKE2 등 파일 해시는 선택 기능이다.
- 기본값은 꺼짐이다.
- 켜지지 않았으면 파일 전체를 읽어 파일 해시를 만들지 않는다.
- 해시 기능은 바이트가 완전히 같은 파일을 찾는 보조 기능이며, 오디오 유사도 엔진과 별개로 유지한다.
- 파일 해시 결과를 오디오 유사도 점수와 혼합하지 않는다.

### 3.5 오디오 지문 / 유사도

목표는 단순한 태그 비교, 파일명 비교, 파일 크기 비교가 아닌 음향 내용 비교다.

구현 방향:

1. 디코더로 오디오를 PCM으로 추출한다.
2. 채널/샘플레이트를 분석용 공통 형태로 정규화한다.
3. 파일 시작/끝의 짧은 무음과 볼륨 차이에 어느 정도 견고한 특징을 계산한다.
4. 시간축 특징 시퀀스 또는 지문을 저장한다.
5. 길이 조건을 만족하는 후보를 빠르게 줄인다.
6. 빠른 특징 비교로 후보를 선별한다.
7. 후보 쌍에 정밀 시간축 정렬/유사도 계산을 한다.
8. 결과에 유사도 점수와 비교 근거를 표시한다.

검토할 특징:

- log-Mel spectrogram
- multi-resolution STFT / spectral features
- spectral landmarks 또는 시간축 특징 서명
- Chromaprint를 후보 선별 또는 비교 기준선으로 활용할 수 있는지 실험
- DTW 또는 subsequence alignment

주의:

- `librosa`의 기본 기능을 쓴다고 GPU가 자동으로 사용되는 것은 아니다.
- Chromaprint가 유용할 수 있지만 그것만으로 모든 목표를 충족한다고 가정하지 않는다.
- Chroma/MFCC/DTW를 무조건 결합하지 않는다. 동일 녹음 판별에 대한 실제 양성/음성 데이터셋으로 각 특징의 효율을 평가한다.
- 특징 이미지 자체를 픽셀 단위로 비교하는 구조로 만들지 않는다. 수치 특징이 진실의 원본이며 이미지는 표현 계층이다.
- 한 곡의 비슷한 구간만 일치하는 경우와 전체 녹음이 같은 경우를 구분할 수 있도록 전체 길이 커버리지/정렬 범위를 점수에 반영한다.
- 기준값은 소수의 샘플에서 임의로 정하지 않는다. 테스트 데이터셋으로 오탐/누락을 측정한다.

### 3.6 그룹 생성

유사도 임계값을 넘은 파일 쌍을 그룹화한다.

중요: 단순 연결요소(connected components)만으로 그룹을 만들면 A≈B, B≈C라는 이유로 A와 C가 매우 다른데도 같은 그룹이 될 수 있다.

따라서 다음 중 하나를 선택하고 근거를 기록한다.

- 대표 파일 기준 그룹: 그룹 대표와 각 멤버가 모두 임계값을 통과
- 완전 연결(complete-link) 또는 제한된 클러스터링: 그룹 구성원 사이의 유사도 조건을 만족

1차 구현에서는 설명과 검증이 쉬운 대표 파일 기준 그룹을 우선 고려한다. 그룹 생성 정책은 설정/코드에서 명시하고 암묵적인 연결요소 병합을 피한다.

그룹 안의 각 파일은 사용자가 기준 파일과 개별 비교할 수 있어야 한다. 결과에 비교 점수, 길이 차이, 분석 상태를 표시한다.

### 3.7 지문 이미지 및 청음

시각화는 기본 기능이다.

최소 지원:

- Waveform(파형)
- Spectrogram 또는 Log-Mel Spectrogram
- 가능하면 Chromagram 또는 보조 오디오 특징 그래프
- 두 파일을 같은 시간축/스케일로 비교
- 시간축 정렬 결과 표시
- 차이/불일치 구간을 별도 표시
- 클릭한 위치로 재생 위치 이동

재생:

- 그룹 내 파일 하나씩 선택 재생
- 두 파일 A/B 전환
- 가능하면 동기화 재생 및 동기 탐색
- 반복 구간 재생/일시 정지/정지
- 재생 중 사용자가 결과 그룹을 이동할 때 UI가 멈추지 않도록 한다.

지문 그림은 실제 분석 결과를 기반으로 생성한다. 이미지 예시나 임의 그래픽을 실제 결과처럼 표시하지 않는다.

## 4. GPU 가속 상세 설계

### 4.1 사용자 기능

가속기 설정 화면에는 다음 모드를 제공한다.

- CPU 전용
- 자동: 검증된 GPU들을 자동으로 사용
- 직접 선택: CPU와 하나 이상의 GPU 선택

장치 목록에는 가능한 범위에서 다음 정보를 표시한다.

- 장치 이름
- 제조사/벤더
- 백엔드 종류(CUDA, ROCm, DirectML, OpenCL 등)
- 메모리 정보
- 사용 가능/검증 실패 상태
- 선택 여부

선택은 장치 인덱스 하나만 저장하지 않는다. 장치 순서가 바뀔 수 있으므로 가능한 경우 vendor/name/UUID/PCI bus id 등 안정적인 식별자를 저장하고, 재실행 시 다시 매핑한다.

### 4.2 구현 원칙

- CPU 계산 경로를 기준 구현(reference implementation)으로 유지한다.
- GPU 경로 결과는 CPU 기준 결과와 허용 오차 안에서 일치해야 한다.
- GPU 장치별로 capability probe와 작은 검증 계산을 실행한 후 활성화한다.
- 디코딩은 기본적으로 CPU에서 한다. GPU는 수치 특징 추출과 비교의 계산 집약 부분을 담당한다.
- 한 GPU에 모든 파일 데이터를 한 번에 올리지 않는다. 크기 제한이 있는 batch/task 단위로 처리한다.
- VRAM 부족, 장치 오류, 드라이버 리셋 시 해당 작업을 재시도/CPU 폴백할 수 있어야 한다.
- 실패한 장치는 오류를 로그에 남기고 UI에서 비활성화할 수 있어야 한다.
- 장치 간 텐서를 직접 섞어 계산하지 않는다. 작업 결과를 명시적으로 CPU/공유 결과 큐로 반환한다.

### 4.3 멀티 GPU 작업 분배

작업 단위는 파일별 특징 추출 또는 후보 쌍 배치다.

권장 모델:

- 중앙 작업 큐
- CPU worker pool
- GPU별 worker 또는 독립 프로세스
- 장치별 작업량/메모리 상황을 고려한 스케줄러
- 결과 수집기 및 DB writer

각 GPU의 Compute Units를 초기 작업 분배 가중치로 사용하되, 파일 작업자 수는 실제 분석 중 완료된 지문 프레임/작업 시간으로 처리량을 추정해 동적으로 조절한다. 기본 시작 작업자 수는 1이며, 측정된 처리량이 의미 있게 향상되면 1개씩 늘리고, 추가 작업자가 이득을 주지 못하면 이전 최적값으로 복귀한다. 실행 중 처리량이 지속적으로 크게 낮아지면 작업자 수를 줄이고, 안정화된 뒤 다시 한 단계 높은 수를 시험할 수 있다. 상한은 CPU 수, RAM 예산, I/O 제한, 파일 수 및 사용자 설정으로 제한한다. 작업자 수 감소는 새 작업 제출에만 적용하고 이미 실행 중인 파일 분석/FFT를 강제로 중단하지 않는다. GPU 오류로 CPU 폴백된 파일은 GPU 처리량 측정에서 제외한다. 서로 다른 성능의 GPU에 동일한 작업 수를 무조건 나누지 않는다.

`DistributedDataParallel`은 모델 학습용 동기화 중심 구조이므로 이 독립 파일 처리 문제에 기본으로 채택하지 않는다. 독립 작업 큐 기반 병렬 처리를 우선한다.

### 4.4 백엔드 현실성

백엔드를 추상화한다. 하나의 라이브러리가 모든 Windows GPU와 모든 다중 GPU 조합을 지원한다고 가정하면 안 된다.

- NVIDIA: CUDA 지원 PyTorch를 우선 검토
- AMD: OS/모델별 ROCm + PyTorch 지원표 확인
- Windows DirectX 12 장치: DirectML을 별도 선택 백엔드로 검토
- OpenCL 지원 장치: PyOpenCL 또는 별도 OpenCL 커널 백엔드를 검토

실제 지원 GPU/OS/Python 조합은 구현 시 공식 매트릭스를 재확인한다. 문서 작성 시점의 지원 범위를 코드에 영구 하드코딩하지 않는다.

초기 버전은 다음 순서가 안전하다.

1. CPU 분석을 정확히 구현한다.
2. GPU 장치 탐지 및 진단 화면을 구현한다.
3. 한 GPU에서 특징 계산을 가속한다.
4. CPU/GPU 결과 동등성을 테스트한다.
5. 멀티 GPU 작업 스케줄러를 추가한다.
6. DirectML/OpenCL 등 추가 벤더 지원은 별도 백엔드로 실험한다.

GPU 사용이 항상 더 빠른 것은 아니다. 파일 수가 적거나 음악이 짧으면 디코딩/데이터 전송/작업 분배 비용 때문에 CPU가 더 빠를 수 있다. 벤치마크와 CPU 대비 속도를 UI에 표시하고, 불리하면 CPU 실행을 허용한다.

## 5. UI 구현 요구사항 — Similarity 레이아웃 기준

참고 페이지: https://www.similarityapp.com/screenshots

보조 참고:
- https://www.similarityapp.com/tutorial
- https://www.similarityapp.com/help/options
- https://www.similarityapp.com/help/options-general
- https://www.similarityapp.com/help/options-miscellaneous
- https://www.similarityapp.com/help/options-opencl

**반드시 제외할 화면:** https://www.similarityapp.com/i/ss2.png 는 이미지 파일 비교 기능 화면이므로 참고하지 않는다. Similarity의 이미지 비교 결과 탭, 이미지 파일 비교 알고리즘, 이미지 분석 UI를 구현하지 않는다. 이 프로젝트에서 요구한 오디오 지문/스펙트로그램 이미지는 음악을 분석하고 사람이 확인하기 위한 그래프이므로 계속 구현한다. 오디오 그래프 이미지를 이미지 파일 비교 엔진으로 보내면 안 된다.

### 5.1 메인 창

Similarity의 탐색기형 데스크톱 레이아웃과 사용자 작업 흐름을 참고한다. 브랜드/아이콘/원본 화면 자산은 복제하지 않는다.

상단 명령 도구 모음은 한 줄만 둔다:
- 순서: 폴더 추가, 검사 시작, 일시정지, 중지, 구분선, 설정, 프로그램 정보, 기타, 종료
- 별도의 메뉴바나 우측 도구 모음은 만들지 않는다.
- `기타`는 드롭다운 메뉴 버튼이고, `종료`는 메뉴 안에 넣지 않는 독립적인 최상위 도구 모음 액션이다. 종료 버튼은 기타 버튼 바로 오른쪽에 둔다.
- 프로그램 정보 창에는 저장소 `https://github.com/LillyTools/MusicSimilarityFinder`로 연결되는 클릭 가능한 링크를 포함한다. `QTextBrowser.setOpenExternalLinks(True)`를 적용해 기본 웹 브라우저에서 열리도록 한다.
- 상단 액션 순서와 프로그램 정보 링크는 한국어/영어 UI 모두에서 유지한다.
- 상태에 따라 불가능한 액션은 비활성화
- 검색 도중에도 창과 탭, 결과 목록을 조작할 수 있어야 함

메인 작업 탭:
- 폴더
- 오디오 결과 (결과 그룹 수 표시)
- 분석

이미지 결과 탭은 존재하지 않는다.

### 5.2 폴더 탭

좌측/우측 분할 화면:
- 좌측 위: 드라이브와 하위 폴더를 탐색할 수 있는 폴더 트리. 폴더 선택 체크박스를 제공한다.
- 좌측 아래: 사용자가 선택한 검색 루트 폴더 목록. 폴더 경로와 활성 상태를 보여준다.
- 선택 폴더 목록은 여러 항목을 허용하고 우클릭/버튼으로 제거 및 전체 비우기가 가능하다.
- 우측: 현재 폴더의 하위 폴더와 파일 목록. 파일명/경로는 탐색과 정보 표시만을 위해 사용한다.
- 폴더 트리에서 폴더를 체크하거나 선택 목록에 추가하면 검색 대상에 반영한다.
- 설정에 저장된 폴더 목록을 재실행 후 복원한다.
- 하위 폴더 포함은 기본 켬, 심볼릭 링크 포함은 별도 옵션이다.
- 네트워크/이동식 드라이브가 잠시 연결되지 않은 경우 저장된 경로를 지우지 말고 사용 불가 상태로 표시한다.

### 5.3 오디오 결과 탭

Similarity의 오디오 결과 그룹 리스트 구성을 참고한다.

- 결과는 그룹 단위로 묶는다.
- 그룹별 번호/색상 또는 좌측 세로 그룹 표시를 사용한다.
- 그룹은 펼치기/접기가 가능하다.
- 한 그룹 안에는 기준 파일과 유사 멤버를 표시한다.
- 검사 도중 결과를 점진적으로 표시할 수 있다.
- 그룹 내부 정렬과 그룹 자체 정렬을 구분한다. 정렬 후에도 그룹의 경계와 멤버가 유지되어야 한다.
- 대량 결과에서도 부드럽게 동작하도록 Qt Model/View 기반 테이블/트리를 우선한다.

권장 컬럼:
- 그룹 번호
- 파일명
- 전체 경로(폭/툴팁으로 전체 경로 표시 가능)
- 오디오 유사도 점수
- 재생시간
- 대표 파일과의 재생시간 차이
- 사용자 검토 상태

포맷/샘플레이트/비트레이트는 속성 정보로 제공할 수 있지만 유사도 점수나 그룹 생성 기준으로 사용하지 않는다. 파일 크기와 태그 일치율은 기본 결과 컬럼에서 제외한다. 파일 크기를 표시하더라도 유사도/그룹/보존 추천에 영향을 주면 안 된다.

행 우클릭 및 다중 선택 액션:
- 재생 / A-B 비교
- 파일 위치 열기
- 같은 녹음으로 확인
- 다른 녹음으로 확인
- 판단 보류
- 비교 쌍 무시
- 그룹에서 제외(분석 결과 자체를 삭제하지 않고 사용자 검토 표시로 분리)

자동 삭제는 초기 버전에 구현하지 않는다.

### 5.4 분석 탭

Similarity의 Analysis 탭을 배치 참고 대상으로 삼되, 오디오 파일 품질 평가/자동 등급을 그대로 구현하지 않는다.

이 프로젝트의 Analysis 탭은 파일 분석 및 작업 진단 화면이다.
- 파일 경로 및 재생시간
- 현재 단계(대기/디코딩/특징 추출/비교/완료/오류)
- 단계별 진행률
- CPU/GPU 작업 장치
- 재시도 횟수 및 오류 요약
- 샘플레이트/채널 수/코덱 등 스트림 진단 정보
- 캐시 사용 여부와 특징 버전

### 5.5 오디오 검토 패널

결과 그룹에서 기준 파일과 비교 파일을 선택하면 하단 도킹 패널 또는 별도 상세 패널을 표시한다.
- 두 음악의 파일명/경로 및 재생시간 표시
- A/B 재생, 일시정지, 정지, 탐색, 구간 반복
- 가능하면 재생 위치 동기화 및 A/B 전환
- Waveform, 실제 수치 특징 기반 오디오 지문, Spectrogram/Log-Mel, 차이 구간 표시
- 두 시각화는 가능한 한 동일한 시간축/축 범위/색상 범위를 사용
- 정렬 오프셋과 전체 길이 커버리지, 불일치 구간을 확인
- 그래프는 오디오 특징을 사람이 확인하기 위한 것이다. 이미지 파일 비교 기능이 아니다.

### 5.6 설정 대화상자

탭 구성은 Similarity의 옵션 대화상자처럼 구분하되 현재 제품에 맞게 제한한다.

권장 탭:
1. 오디오 비교: 알고리즘, 비교 임계값, 전체 녹음 일치/부분 일치 커버리지 기준
2. 검색 및 캐시: 폴더 검색/하위 폴더/심볼릭 링크, 크기 변경 재분석, 수정 시간 변경 재분석, 옵션형 파일 해시, 전체 재분석
3. 성능: 멀티스레드/멀티프로세스, CPU/I/O 작업자 수, RAM 자동/직접 제한, 블록 시간/크기
4. GPU: CPU 전용/자동/직접 장치 선택, 장치별 상태, 멀티 GPU, VRAM 예산, 벤치마크, CPU 폴백
5. 디코더: 사용 디코더, 지원 형식 진단, 오류 정책

설정은 JSON에 영구 저장한다. 이전 설정 파일에 필드가 빠져도 기존 설정을 보존하며 새 필드의 기본값을 안전하게 적용한다. 태그 비교와 이미지 비교 설정은 만들지 않는다.

### 5.7 UI 상태 영속성 및 성능

- 메인 창 크기/위치, splitter 비율, 열 너비와 정렬, 마지막 탭을 저장한다.
- 설정 체크박스는 실제 동작과 연결하며 장식용 컨트롤을 만들지 않는다.
- 진행 상태는 UI 이벤트/메시지 큐로 전달한다.
- 검색 도중 UI thread에서 디코딩/분석/DB 전체 조회를 하지 않는다.
- 결과 모델은 대량 행과 점진적 업데이트를 고려한다.
- 색상만으로 그룹/상태를 표시하지 말고 번호와 텍스트를 함께 제공한다.
- 선택한 오디오 파일을 재생하거나 비교할 때 분석 작업이 UI를 멈추지 않도록 플레이어와 분석 작업을 분리한다.


## 6. 설정 파일 계약

권장 파일명: `settings.json`

권장 구조(필요에 따라 확장 가능):

```json
{
  "schema_version": 1,
  "folders": [
    {
      "path": "D:/Music",
      "include_subfolders": true,
      "enabled": true
    }
  ],
  "scan": {
    "include_symlinks": false,
    "supported_extensions": []
  },
  "cache": {
    "recompute_when_size_changes": true,
    "recompute_when_mtime_changes": true,
    "use_file_hash": false
  },
  "duration_filter": {
    "use_percent": true,
    "max_percent": 2.0,
    "use_seconds": true,
    "max_seconds": 5.0,
    "combine": "AND"
  },
  "audio_match": {
    "threshold": null,
    "algorithm_version": "initial"
  },
  "compute": {
    "mode": "auto",
    "selected_devices": [],
    "allow_cpu_fallback": true
  }
}
```

주의:

- 숫자 임계값은 초기 예시다. 사용자가 값을 정하면 저장한다.
- `threshold: null`은 임의 임계값을 확정하지 않았다는 뜻이다. 실제 알고리즘 검증 후 기본값을 정한다.
- 잘못된 JSON, 누락 필드, 이전 schema version을 안전하게 처리한다.
- 새 필드의 기본값을 적용하되 기존 사용자 설정을 덮어쓰지 않는다.
- 파일 쓰기는 임시 파일에 쓴 뒤 atomic replace 방식으로 저장하는 것을 권장한다.

## 7. 데이터베이스/캐시 계약

권장 DB: `music_cache.db` (SQLite)

최소 엔티티:

- `audio_files`: path, size, mtime_ns, duration, codec/stream info, status, error
- `fingerprints`: file_id, feature_version, extraction_config, feature payload/reference
- `comparisons`: file_a, file_b, duration_diff, score, algorithm_version, status
- `groups`: group_id, representative_file_id, grouping_version
- `group_members`: group_id, file_id, score_to_representative

설계 유의사항:

- 긴 오디오 특징 배열은 BLOB 또는 외부 캐시 파일 중 적절한 저장 방식을 벤치마크한다.
- DB writer를 한 곳으로 모아 SQLite 동시 쓰기 충돌을 피한다.
- WAL 모드 등 SQLite 운용 설정은 실제 동시성 테스트 후 선택한다.
- 경로는 정규화하되 다른 드라이브/네트워크 경로를 임의로 바꾸지 않는다.
- 파일 이동/이름 변경은 첫 버전에서는 새로운 경로로 취급해도 된다. 향후 식별자 기반 재연결을 추가할 수 있다.
- 기능 버전과 특징 추출 설정을 기록해 과거 캐시를 잘못 재사용하지 않는다.

## 8. 제안 소스 구조

아래는 출발점이다. 구현이 쉬워진다면 모듈을 합쳐도 되지만 UI·오디오 엔진·저장소·GPU backend를 한 파일에 몰아넣지 않는다.

```text
project-root/
├─ README.md
├─ AI_WORK_GUIDE.md
├─ pyproject.toml
├─ requirements/                 # 선택: 기본/CPU/GPU 선택 의존성 분리
├─ src/
│  └─ music_similarity/
│     ├─ __init__.py
│     ├─ app.py
│     ├─ config/
│     │  ├─ settings.py
│     │  └─ defaults.py
│     ├─ scanning/
│     │  ├─ folder_scanner.py
│     │  └─ file_identity.py
│     ├─ audio/
│     │  ├─ decoder.py
│     │  ├─ normalization.py
│     │  ├─ features.py
│     │  ├─ fingerprint.py
│     │  └─ similarity.py
│     ├─ matching/
│     │  ├─ duration_filter.py
│     │  ├─ candidate_search.py
│     │  └─ grouping.py
│     ├─ compute/
│     │  ├─ device_registry.py
│     │  ├─ scheduler.py
│     │  ├─ cpu_backend.py
│     │  └─ backends/
│     │     ├─ torch_cuda.py
│     │     ├─ torch_rocm.py
│     │     ├─ directml.py
│     │     └─ opencl.py
│     ├─ storage/
│     │  ├─ database.py
│     │  └─ cache.py
│     ├─ playback/
│     │  └─ player.py
│     ├─ visualization/
│     │  └─ fingerprint_plot.py
│     └─ ui/
│        ├─ main_window.py
│        ├─ folder_panel.py
│        ├─ results_panel.py
│        ├─ compare_panel.py
│        └─ settings_dialog.py
└─ tests/
   ├─ test_duration_filter.py
   ├─ test_cache_invalidation.py
   ├─ test_fingerprints.py
   ├─ test_grouping.py
   └─ fixtures/
```

GPU backend 파일은 지원이 검증되기 전까지 placeholder일 수 있다. 미지원 상태를 지원되는 것처럼 UI에 표시하지 않는다.

## 9. 테스트 전략

테스트는 최소한 다음을 포함한다.

### 양성 테스트(같은 녹음)

- 동일 WAV를 다른 코덱으로 인코딩
- MP3 비트레이트 변경
- FLAC ↔ MP3
- 샘플레이트 변환
- 음량 증감
- 앞/뒤 무음 추가/제거
- 모노/스테레오 변환(분석 방식이 지원하는 범위)

### 음성 테스트(다른 녹음)

- 같은 곡의 다른 연주
- 라이브와 스튜디오 버전
- 리믹스/편곡
- 같은 화성 진행을 가진 다른 곡
- 같은 악기/비슷한 음색을 가진 다른 곡

### 기능 테스트

- 재생시간 `%` 경계값
- 초 오차 경계값
- AND / OR
- 각 필터 단독 활성화
- 두 필터 비활성화
- 재검사 옵션 4가지 조합
- 캐시 미존재/변경/전체 재분석
- 설정 파일 저장/복원/구버전 마이그레이션
- 중복 폴더 및 심볼릭 링크 순환
- 장치 검색 실패 및 CPU 폴백
- 멀티 GPU 작업 실패 후 재할당
- 프로그램 중단 후 재개

알고리즘 변경 시 precision/recall, false positive/false negative 사례를 기록한다. 단일 `similarity score`만으로 알고리즘 품질을 주장하지 않는다.

GPU 수치 결과는 CPU reference 결과와 허용 오차 내에서 일치해야 한다. CPU와 GPU의 결과가 다르면 시각적 결과 및 점수 차이를 조사한다.

## 10. 개발 규칙

- 기존 코드와 문서를 먼저 확인하고, 구현 전 현재 프로젝트 구조를 요약한다.
- 기능을 한 번에 크게 구현하지 말고 작은 단계로 나눈다.
- 사용자가 명시한 요구사항을 편의상 제거하거나 다른 것으로 대체하지 않는다.
- 성능을 추측하지 않는다. 간단한 벤치마크를 작성한다.
- 오디오 알고리즘은 반드시 로컬 테스트 파일로 검증한다.
- 지원되지 않는 GPU 기능을 지원된다고 보고하지 않는다.
- 예외를 삼키지 말고 파일별 오류와 stack trace를 로그에 남긴다.
- UI thread에서 파일 전체 디코딩이나 특징 계산을 수행하지 않는다.
- 설정 파일/DB 경로는 OS의 사용자 데이터 디렉터리를 우선 사용하며 작업 디렉터리에 무조건 저장하지 않는다.
- 테스트 없이 기능이 완료되었다고 말하지 않는다.
- README와 이 문서의 요구사항이 바뀌면 두 문서를 함께 업데이트한다.
- 외부 라이브러리 추가 전 유지보수 상태, Python 호환성, 라이선스, OS/GPU 지원 및 설치 방법을 확인한다.

## 11. 새 AI가 처음 시작할 작업 및 구현 순서

먼저 README.md와 AI_WORK_GUIDE.md 전체를 읽는다. 기존 프로젝트 파일과 현재 커밋/작업 상태를 확인한 뒤 아래 순서를 기본으로 진행한다. 이미 구현된 단계는 반복하지 말고 실제 코드와 테스트로 통과 여부를 확인한다.

### 0단계 — 요구사항 및 화면 설계 확인
1. 제품 목표가 동일 녹음의 유사본 탐색임을 재확인한다.
2. Similarity screenshots/tutorial의 폴더/오디오 결과/분석 UI 구조를 확인한다.
3. 이미지 비교 화면 https://www.similarityapp.com/i/ss2.png 및 이미지 비교 기능을 제외한다.
4. 오디오 지문·스펙트로그램 그래프와 수동 청음 비교는 별도 오디오 기능으로 유지한다.
5. 메인 창 와이어프레임과 구현 단계별 완료 기준을 정리한다.

통과 조건: 화면 레이아웃과 제외 범위가 문서/간단한 UI 시안으로 확인된다.

### 1단계 — 프로젝트 기반 및 빈 UI
1. Python/패키지/빌드 및 실행 환경을 정리한다.
2. PySide6 메인 창, 메뉴, 도구 모음, 상태 표시줄을 구성한다.
3. 폴더/오디오 결과/분석 탭을 만든다.
4. 폴더 탭은 좌측 위 폴더 트리, 좌측 아래 선택 폴더 목록, 우측 폴더 내용으로 구성한다.
5. 오디오 결과 탭은 그룹 결과 모델/뷰의 기본 틀을 만든다.
6. Analysis 탭은 작업 현황 표의 기본 틀을 만든다.

통과 조건: 앱이 실행되고 splitter/탭/창 크기 변경이 동작한다. 아직 실제 오디오 분석이 없어도 UI가 멈추지 않는다.

### 2단계 — 설정과 폴더 관리
1. settings.json schema 및 저장/복원 구현
2. 다중 폴더 추가/삭제/활성화 및 재실행 후 복원
3. 하위 폴더 포함, 심볼릭 링크 포함 옵션
4. 경로 정규화와 동일 파일/심볼릭 링크 순환 방지
5. 폴더 트리와 우측 파일 목록, 선택 폴더 목록 연결

통과 조건: 폴더 목록 및 모든 옵션이 다음 실행에서 복원되고 중복/순환 없이 파일을 나열한다.

### 3단계 — 스트리밍 오디오 디코더와 메모리 예산
1. FFmpeg/PyAV 등 디코더의 형식 지원, seek/streaming 특성 확인
2. 오디오 재생시간과 채널/샘플레이트 정보 수집
3. PCM을 파일 전체 단위로 read하지 않고 frame/block 단위로 공급
4. 특징 계산에 필요한 블록 overlap/context 처리 실험
5. RAM 자동/직접 예산, 작업별 메모리 예약, bounded queue 구현
6. RAM과 VRAM 별도 예산 정의
7. 손상/지원 불가/권한 오류를 파일별로 기록하고 다음 파일을 계속 처리

통과 조건: 장시간 파일을 스트리밍 디코딩하고, 설정한 RAM 예산을 넘기기 전에 새 작업을 대기시킨다.

### 4단계 — CPU 기준 지문과 테스트 데이터
1. 동일 녹음의 재인코딩/음량/샘플레이트/무음 변형 양성 세트 구성
2. 서로 다른 녹음, 커버, 라이브, 리믹스, 유사 화성 진행 음성 세트 구성
3. Chroma/CQT, Log-Mel, 다중 해상도 STFT, spectral landmark, Chromaprint 후보를 독립 실험
4. 특징 벡터와 이미지 렌더링 계층을 분리
5. CPU reference 구현 및 precision/recall/메모리/속도 측정
6. 알고리즘/파라미터 버전 저장

통과 조건: 알고리즘 후보별 성능 비교표와 오탐/누락 사례가 기록된다. 근거 없이 단일 알고리즘/임계값을 확정하지 않는다.

### 5단계 — 길이 필터 및 중복 없는 비교 작업 생성
1. 재생시간 %와 초 조건 및 AND/OR 구현
2. 길이 필터 후 빠른 후보 선별
3. 전체 쌍 리스트를 만들지 않고 쌍을 배치/스트리밍 생성
4. 파일 ID 기준 canonical pair key 생성
5. A-B와 B-A가 같은 키가 되도록 정규화
6. DB UNIQUE 제약/원자적 예약으로 동시 중복 작업 방지
7. pending/running/completed/failed 상태와 재시작 복구
8. 비교 설정/알고리즘 버전별 캐시

통과 조건: 같은 파일 쌍을 두 작업자가 동시에 제출해도 하나만 예약/계산하고, A-B 후 B-A는 절대 두 번째로 비교하지 않는다.

### 6단계 — 정밀 비교 및 그룹 생성
1. 후보 쌍을 정밀 특징 비교
2. 시간 정렬/오프셋과 전체 구간 커버리지 계산
3. 부분 구간만 일치한 쌍은 전체 동일 녹음 그룹에 자동 편입하지 않음
4. 대표 파일 기준 또는 완전 연결 그룹 정책 구현
5. 연결요소 연쇄 병합으로 낮은 유사도의 파일이 그룹에 들어가지 않는지 검증
6. 점수와 그룹 생성 결과 영속화

통과 조건: 양성/음성 데이터셋에 대한 precision/recall과 그룹 오탐 사례가 기록되고 그룹 결과를 재실행 후 재사용한다.

### 7단계 — 오디오 결과/청음/시각화 UI
1. Similarity 스타일 오디오 그룹 테이블과 그룹 번호/색상 구현
2. 펼치기/접기, 그룹 내부 및 그룹 정렬, 다중 선택/우클릭 메뉴
3. 그룹 기준 파일과 각 멤버의 개별 비교
4. A/B 재생 및 동기 탐색/구간 반복
5. Waveform, 수치 특징 기반 지문, Spectrogram/Log-Mel 및 차이 구간 표시
6. 같은 녹음/다른 녹음/보류 사용자 판정 저장
7. Analysis 탭에서 파일별 분석 상태와 오류 확인

통과 조건: 사용자가 그룹별 파일을 하나씩 듣고 시각적으로 확인한 뒤 검토 결과를 저장할 수 있다. 이미지 파일 비교 탭/기능은 포함되지 않는다.

### 8단계 — 멀티스레드/멀티프로세스
1. 검색/I/O, 디코딩, CPU 특징 추출, 비교, DB 저장 단계를 분리
2. I/O 스레드와 CPU 프로세스 적용 지점을 실제 벤치마크로 결정
3. NumPy/PyTorch/디코더의 내부 스레드와 oversubscription 확인
4. bounded queue와 RAM 예산 기반 admission control
5. 취소/일시정지/재개 및 작업 실패 격리
6. Windows spawn 및 프로세스 간 객체 공유 금지 테스트
7. 병렬 비교 중 동일 pair key가 중복 예약되지 않는지 테스트

통과 조건: 단일 작업 기준 결과와 병렬 실행 결과가 일치하고, 작업자 수 변경으로 중복/누락이 발생하지 않는다.

### 9단계 — GPU 및 멀티 GPU
1. 장치 탐지와 백엔드별 capability probe
2. 단일 GPU 특징 추출/비교
3. CPU reference 대비 수치 일치 검사
4. 장치별 VRAM/batch 제한
5. 각 GPU에 독립 작업 큐 배분
6. 장치별 벤치마크 및 처리량 기반 분배
7. VRAM 부족/장치 오류 때 다른 GPU/CPU로 재할당
8. CPU 전용/자동/직접 선택 및 선택값 저장

통과 조건: 실제 테스트한 장치만 지원으로 표시하고, GPU가 없는 PC에서도 전체 프로그램이 동작한다. GPU 검증을 하지 않은 경우 지원 완료로 보고하지 않는다.

### 10단계 — 통합 및 배포
1. 1만~수만 파일 성능, RAM/VRAM, 캐시 저장 공간 측정
2. 강제 종료/재실행/중단 복구 테스트
3. 설정 schema 및 feature cache version 마이그레이션
4. 중복 폴더/심볼릭 링크/네트워크 드라이브/손상 파일 테스트
5. 장시간 작업과 UI 응답성 테스트
6. 설치/실행/오류 로그/진단 문서 작성
7. 배포 패키지 구성

통과 조건: 새 환경 설치부터 대규모 검사, 수동 검토, 종료 후 재개까지 완료된다.

### 작업 진행 규칙

- 한 단계의 통과 조건이 충족되기 전에는 다음 단계의 복잡한 기능을 한꺼번에 추가하지 않는다.
- 사용자가 이미 제공한 사항을 다시 묻지 않는다. 불명확한 세부값은 요구사항을 보존하는 합리적인 기본값을 사용하고 문서에 가정이라고 표시한다.
- UI 구조는 기능 구현 중 임의로 바꾸지 않는다. 변경이 필요하면 기존 Similarity 레이아웃과 사용자의 명시적 제외 사항을 유지하면서 변경 이유를 기록한다.
- 구현 완료 보고에는 단계, 수정 파일, 실행한 테스트, 실제 통과 조건, 미완료/제한을 포함한다.


## 12. AI 작업 보고 형식

각 작업 완료 시 다음을 짧게 보고한다.

- 수정/추가한 파일
- 구현한 동작
- 실행한 테스트와 결과
- 실제 GPU에서 검증했는지 여부(모델/백엔드 포함)
- 미완료 또는 알려진 제한
- 다음 작업

GPU가 없는 환경에서 GPU 코드를 작성했으면 반드시 `실제 장치 검증 안 됨`이라고 분명히 표기한다.


## 13. 비교 작업 유일성 — A-B와 B-A 중복 금지

**하나의 파일 쌍은 방향과 관계없이 단 한 번만 비교한다.** A와 B를 비교했다면 B와 A는 별도 작업이 아니다.

### 13.1 정규화된 비교 키

파일마다 DB에서 안정적인 file_id를 부여한다. 모든 비교 쌍은 다음 규칙으로 정규화한다.

~~~python
file_id_low = min(file_a_id, file_b_id)
file_id_high = max(file_a_id, file_b_id)

assert file_id_low < file_id_high
pair_key = (file_id_low, file_id_high, algorithm_version)
~~~

DB의 comparisons 테이블에 최소한 다음 제약을 둔다.

~~~sql
CHECK (file_id_low < file_id_high),
UNIQUE (file_id_low, file_id_high, algorithm_version)
~~~

세부 규칙:

- A-B 및 B-A는 같은 pair_key를 사용한다.
- 자기 자신과의 비교는 후보 생성 단계에서 제거한다.
- 길이 버킷, 폴더 중복, 서로 다른 후보 생성 경로에서 같은 쌍이 여러 번 만들어져도 원자적 INSERT/예약에서 하나만 통과시킨다.
- 작업자 메모리에만 중복 방지 상태를 두지 않는다. 재실행 후에도 중복 예약을 막도록 DB 고유 제약을 최종 방어선으로 둔다.
- pending, running, completed, failed 등 작업 상태를 기록한다. 비정상 종료로 오래 running 상태인 작업은 복구 절차에서 안전하게 재예약한다.
- 이미 completed인 비교는 알고리즘 버전/비교 파라미터가 같으면 재실행하지 않는다.
- 알고리즘 버전 또는 결과에 영향을 주는 비교 설정이 바뀌면 새로운 비교 버전을 사용한다.
- 비교 입력 순서는 정규화된 ID 순서로 고정한다. 알고리즘이 비대칭 점수를 반환한다면 한 방향으로만 수행하고 방향을 명세한다.

### 13.2 1만 개 이상 규모에서의 쌍 생성

파일 수가 N일 때 이론적인 전체 쌍은 N(N-1)/2이다. 파일 쌍을 한 번만 생성하더라도 1만 개면 약 5천만 쌍이므로 모든 쌍을 메모리에 미리 올리지 않는다.

- 재생시간 필터와 빠른 후보 인덱스를 먼저 적용한다.
- 후보 쌍 생성기는 iterator/generator 또는 제한된 batch를 사용한다.
- 한 batch의 쌍만 메모리에 보유한다.
- 여러 후보 경로의 중복 쌍은 canonical pair key로 제거한다.
- 대규모 후보 저장은 SQLite 임시/작업 테이블과 UNIQUE 제약 등 지속 가능한 방식으로 처리한다.
- 비교 결과와 작업 예약은 중앙 DB writer 또는 직렬화된 저장 계층을 통해 기록한다.

테스트에서 A-B와 B-A가 동시에 들어오거나 두 작업자가 같은 쌍을 동시에 예약해도 실제 계산은 한 번만 수행되는지 검증한다.

## 14. 병렬 처리, 스트리밍 및 메모리 예산 계약

### 14.1 작업 파이프라인

다음 단계를 독립된 작업 단계로 나눈다.

1. 파일 검색 및 파일 정보 확인
2. 디코딩 및 오디오 프레임 공급
3. CPU/GPU 특징 추출
4. 길이 필터 및 빠른 후보 검색
5. 정밀 오디오 유사도 비교
6. 그룹 생성
7. 결과/캐시 저장
8. UI 이벤트 및 진행 상태 전달

I/O 대기에는 스레드 풀, Python CPU-bound 작업에는 프로세스 풀을 검토하되, NumPy/PyTorch/디코더가 내부적으로 사용하는 네이티브 스레드와 중복되지 않는지 측정한다. 모든 작업에 같은 병렬 방식을 강제하지 않는다.

### 14.2 스레드와 프로세스 안전 규칙

- UI 메인 스레드에서 오디오 분석/대규모 비교를 수행하지 않는다.
- I/O 작업자, CPU 계산 작업자, GPU 작업자를 분리한다.
- 각 stage 사이에 bounded queue를 두어 RAM 사용량이 작업 속도 차이 때문에 무제한 증가하지 않게 한다.
- 각 작업은 취소 토큰/취소 상태를 확인할 수 있어야 한다.
- 작업자는 GUI 위젯이나 SQLite connection을 직접 공유하지 않는다.
- SQLite 쓰기는 단일 writer 또는 직렬화된 저장 계층을 사용한다.
- ProcessPoolExecutor 사용 시 Windows spawn 모델을 테스트하고, worker 함수는 pickle 가능한 입력/출력으로 설계한다.
- PyTorch/NumPy 자체 스레드 수까지 고려해 CPU oversubscription을 방지한다.
- GPU 작업자 프로세스가 GPU context와 VRAM을 중복 점유하지 않도록 장치당 실행 모델을 설계한다.
- 작업 실패는 해당 파일/쌍 단위로 격리하고 전체 검색을 중단시키지 않는다.
- 일시 정지/재개/취소 및 정상 종료 시 진행 상태를 영속화한다.

### 14.3 RAM 예산과 스트리밍 디코딩

사용자가 지정하는 메모리 한도는 **전체 분석 파이프라인의 RAM 예산**이다. 파일 하나의 최대 크기가 아니다.

설정 UI에 다음을 제공한다.

- 메모리 제한: 자동 / 직접 지정
- 직접 지정 시 MB 또는 GB 단위 입력
- 분석 오디오 블록 크기(프레임 또는 시간 길이)
- 필요하면 동시에 메모리에 올리는 디코딩 작업 수

자동 모드는 OS의 사용 가능 메모리를 확인하되 운영체제, UI, 재생 및 다른 프로그램을 위한 여유를 남긴다. 고정 비율/기본 용량은 실제 환경 측정 후 선택하며 임의의 과도한 기본값을 넣지 않는다.

구현 원칙:

- 기본 디코더는 파일 전체 PCM을 한 번에 RAM에 적재하지 않는다.
- 일정 프레임/시간 길이로 디코딩하고, 블록마다 특징을 추출해 누적하거나 캐시에 기록한다.
- 특징 추출이 블록 경계에서 연속성을 요구하면 overlap/context를 유지하고 중복 프레임을 올바르게 제거한다.
- 전체 오디오 문맥이 필요한 알고리즘은 스트리밍으로 구현 가능한지 검증한다. 불가능하면 메모리 매핑 또는 임시 파일 기반 중간 저장을 검토하고, 전체 PCM을 무제한 적재하지 않는다.
- 원본 오디오보다 특징 시퀀스의 메모리 크기가 작도록 특징 해상도/데이터 형식을 측정한다.
- 작업을 시작하기 전에 메모리 예산을 예약하고, 실행 중인 작업의 추정 RAM 사용량 합계가 한도를 넘지 않도록 한다.
- 예산을 초과하면 새 작업을 대기시킨다. 큐를 무제한으로 생성하지 않는다.
- 메모리 부족 시 블록 크기, batch 크기, 동시 작업 수를 줄이고, 그래도 실패하면 해당 파일을 오류 상태로 기록한다.
- 분석 버퍼 해제 후 실제 메모리 반환 여부를 프로파일링한다. Python 객체 참조만 끊었다고 GPU/네이티브 라이브러리 메모리가 즉시 반환된다고 가정하지 않는다.
- 재생용 RAM과 분석용 RAM을 구분해 사용자가 선택한 분석 예산이 재생/UI를 막지 않게 한다.

RAM과 VRAM은 별도 예산이다.

- RAM: 디코더 버퍼, CPU 특징 배열, 비교 중간 데이터, 대기 작업의 합계
- VRAM: GPU별 텐서, 특징 batch 및 임시 버퍼의 합계

GPU별 VRAM 부족 시 batch 크기를 줄이거나 작업을 다른 GPU/CPU로 재할당한다. RAM 예산 초과와 VRAM 예산 초과는 별도로 진단하고 로그에 남긴다.

### 14.4 설정 스키마 확장

settings.json에 다음과 같은 필드를 추가할 수 있다. 이는 예시이며 실제 코드에서 타입/범위 검증을 구현한다.

~~~json
{
  "parallel": {
    "enabled": true,
    "cpu_workers": "auto",
    "io_workers": "auto"
  },
  "memory": {
    "mode": "auto",
    "max_ram_mb": null,
    "audio_block_seconds": 10.0
  },
  "compute": {
    "mode": "auto",
    "selected_devices": [],
    "per_device_batch_limit": "auto",
    "allow_cpu_fallback": true
  }
}
~~~

- 모든 항목은 재실행 후에도 유지한다.
- schema_version을 증가시키고 기존 설정을 안전하게 마이그레이션한다.
- 자동값과 사용자가 직접 지정한 값을 구분해 저장한다.
- 잘못된 수치, 음수, 0 또는 시스템 용량보다 과도하게 큰 입력을 검증한다.

## 15. AudioDuplicateFinder 코드 참고 평가

참고 저장소: https://github.com/xistva02/AudioDuplicateFinder

검토 기준 파일:
- https://github.com/xistva02/AudioDuplicateFinder/blob/main/Readme.md
- https://github.com/xistva02/AudioDuplicateFinder/blob/main/dF.py
- https://github.com/xistva02/AudioDuplicateFinder/blob/main/dF_GUI.py
- https://github.com/xistva02/AudioDuplicateFinder/blob/main/requirements.txt
- https://github.com/xistva02/AudioDuplicateFinder/blob/main/LICENSE

### 참고 가능한 구현

- Chroma/CQT 특징 추출 흐름
- nnAudio + PyTorch를 통한 CQT 계산과 CUDA 사용 예
- Synctoolbox 대안 특징 추출 구현
- NPY 특징 저장 및 PNG 지문 시각화
- OpenCV 템플릿 매칭을 통한 구간/부분 일치 탐색 아이디어
- 동일 오디오가 아닌 일부 구간의 일치를 검색하려는 실험적 접근

### 그대로 사용하지 말아야 하는 부분

1. 프로젝트는 부분 구간이나 구조적으로 비슷한 소리를 duplicate 후보로 반환할 수 있다. 본 프로젝트에서는 부분 일치와 전체 동일 녹음을 구분하고 전체 길이 coverage를 확인해야 한다.
2. Chroma는 음높이 클래스 중심이다. 동일 코드 진행/화성 패턴을 공유하는 다른 곡을 잘못 묶을 수 있으므로 단독 최종 판정기로 사용하지 않는다.
3. PNG 이미지를 OpenCV로 비교하는 방식을 핵심 비교 엔진으로 사용하지 않는다. 원본 수치 특징을 비교하고 PNG는 시각화에만 사용한다.
4. ffmpeg_load_audio()는 FFmpeg stdout 전체를 read()한 뒤 배열로 변환한다. 대용량 음악과 병렬 분석에는 RAM 사용량이 커지므로 스트리밍 프레임 디코딩으로 대체한다.
5. 특징 캐시 파일 이름을 basename 기반으로 구성한다. 서로 다른 폴더에 같은 파일명이 있으면 충돌할 수 있으므로 본 프로젝트는 DB file_id/정규화 경로/feature version으로 구분한다.
6. all-vs-all 비교는 중첩 반복문의 j = i + 1 방식으로 A-B/B-A 역방향 쌍을 만들지 않는 점은 참고할 만하다. 다만 모든 쌍을 Python 리스트에 미리 생성한다. 본 프로젝트는 재생시간 후보 필터 후 쌍을 배치/스트리밍 생성하고 canonical pair key와 DB UNIQUE 제약으로 A-B/B-A 및 경로 중복을 막아 메모리 사용량을 제한한다.
7. GPU 코드는 cuda:0 단일 장치 선택 예다. 본 프로젝트의 여러 장치 검색, 선택, 스케줄러, 작업 재할당을 대신하지 않는다.
8. GUI 버튼 콜백이 분석 함수를 직접 실행하는 구조다. 본 프로젝트의 비동기 작업 관리자/취소/재개를 대신하지 않는다.
9. requirements는 Python 3.7 시기의 패키지 버전이다. 버전을 그대로 복사하지 말고 현행 Python/OS/GPU 호환성을 확인한다.
10. OpenCV method 선택에 eval을 사용하는 코드를 복사하지 않는다. 명시적 backend/strategy 등록으로 대체한다.

### 라이선스

저장소의 LICENSE 파일은 MIT License다. 아이디어를 참고하는 것과 소스 코드를 복사하는 것은 구분한다. 코드를 실질적으로 복사/파생시키면 MIT 라이선스의 저작권 및 허가 고지를 보존하고 배포물에 포함한다. 의존 라이브러리는 각각의 라이선스를 별도로 확인한다. 소스 코드 재사용 시 어떤 파일/모듈을 참고했는지 본 프로젝트 문서에 남긴다.

**평가 결론:** 이 저장소는 오디오 특징 추출, GPU 기반 CQT 실험, 부분 구간 검색, 지문 시각화의 연구/프로토타입 참고 자료다. 대규모 후보 생성, 멀티스레드/프로세스, 멀티 GPU, 스트리밍 메모리 관리, 안정적인 캐시/작업 큐 및 동일 녹음 판정기는 본 프로젝트 요구에 맞춰 독립 설계한다.

## 16. 새 AI의 참고 소스 확인 의무

외부 GitHub 프로젝트를 참고할 때 저장소 루트 README만 읽고 구현을 추정하지 않는다. 본 문서에 기재된 파일 URL을 열어 실제 구현 내용을 확인한다. 파일 경로가 바뀌면 저장소 트리에서 새 경로를 확인한다.

외부 소스에서 알고리즘을 가져오기 전에 다음을 기록한다.

- 어떤 문제를 해결하는 코드인지
- 본 프로젝트 목표와 같은 점/다른 점
- 성능 및 메모리 특성
- 단일 GPU/멀티 GPU 지원 여부
- 부분 일치와 전체 녹음 일치 구분 여부
- 유지보수/Python 호환성
- 라이선스 및 고지 의무
- 그대로 사용/수정해 사용/아이디어만 참고/사용하지 않음 중 결정



## 17. 현재 코드 상태 및 실행 규칙

현재 저장소에는 첫 번째 실행 가능한 데스크톱 기반이 구현되어 있다. 작업을 시작하기 전에 실제 파일을 확인하고, 문서에 적힌 완료 상태와 코드가 일치하는지 확인한다.

### 실행

Windows에서 프로그램을 처음 준비할 때는 저장소 루트의 `install.bat`을 실행한다.

- `install.bat`: Python 3.12 이상을 찾고 `.venv`를 생성한 뒤 pip 및 `requirements.txt`의 라이브러리를 설치한다.
- `update.bat`: 기존 `.venv`를 대상으로 pip와 `requirements.txt`의 라이브러리를 업데이트한다.
- `run.bat`: 설치/업데이트를 절대 수행하지 않는다. 준비된 `.venv\Scripts\python.exe`로 `app.py`만 실행한다. 가상환경이 없으면 `install.bat` 실행 안내 후 종료한다.
- 개인 PC 경로를 하드코딩하지 않는다.
- 새로운 외부 라이브러리는 `requirements.txt`에 명시하고, 코드에서 자동 설치하지 않는다.

### 현재 구현 파일

- app.py: 실행 진입점
- install.bat: 가상환경 및 라이브러리 설치
- update.bat: 라이브러리 업데이트
- run.bat: 준비된 가상환경으로 프로그램만 실행
- requirements.txt: 최소 GUI 의존성
- music_similarity/settings.py: 사용자별 설정 저장/복원 및 원자적 파일 교체
- music_similarity/logging_setup.py: 사용자 데이터 폴더의 로그 저장
- music_similarity/models.py: 음악 파일 목록 Qt 모델
- music_similarity/scanner.py: 백그라운드 오디오 파일 검색, 중복 경로/하드링크/심볼릭 링크 순환 방지, pause/resume/cancel
- music_similarity/settings_dialog.py: 검색 옵션 및 후속 분석 옵션 저장 UI
- music_similarity/main_window.py: 메인 창과 폴더/결과/분석 탭

### 설정 상태 주의

현재 실제 동작하는 설정:
- 검색 폴더 목록 저장/복원
- 하위 폴더 포함 여부
- 심볼릭 링크 포함 여부

현재 구현된 데이터 처리:
- Mutagen으로 오디오 스트림 재생시간/샘플레이트/채널 수를 읽는다. 태그는 읽거나 비교하지 않는다.
- duration_filter.py에 %/초 및 AND/OR 판정 함수를 제공한다.
- generate_candidate_pairs()는 정렬 및 bisect 기반 후보 선별로 전체 쌍 목록을 한 번에 만들지 않으며, 각 파일 쌍을 한 번만 yield한다.
- 위 후보 생성기는 아직 GUI 분석 작업 큐와 SQLite 중복 예약에 연결되지 않았다.

다음 설정은 UI와 JSON에 저장되지만 오디오 지문 엔진이 구현되기 전까지 실제 분석에는 적용되지 않는다.
- 파일 크기 변경 시 재계산
- 수정 시간 변경 시 재계산
- 선택적 파일 해시
- 재생시간 %/초 및 AND/OR
- 병렬 CPU/I/O 작업자 설정
- 자동/직접 RAM 예산과 블록 길이

실제 구현이 되기 전에는 위 옵션을 동작 중인 것처럼 보고하지 않는다. 설정 UI에서 후속 연결 예정이라는 안내를 유지한다.

### 다음 구현 우선순위

1. 실제 Windows에서 폴더/결과 UI, PyAV 코덱 지원, SQLite 캐시, 중지/재개를 확인한다.
2. 동일 녹음의 MP3/FLAC/AAC 재인코딩, 샘플레이트/비트레이트 변경, gain, 앞뒤 silence 양성 사례와 다른 녹음/커버/리믹스 음성 사례로 labelled corpus를 만든다. Results 탭의 CSV export를 사용한다.
3. `python -m music_similarity.validation <reviewed.csv>`로 score threshold sweep을 생성한다. precision/recall/F1, false-positive/false-negative counts를 읽고, 데이터셋 분포와 full-recording coverage를 함께 검토한다. 검증 전 자동 그룹화를 금지한다.
4. decode/fingerprint 경계의 BoundedTaskQueue와 파일별 CPU ProcessPoolExecutor가 연결되어 있다. 파일별 결과 반환 후 SQLite 쓰기는 단일 분석 작업이 직렬 처리한다. 비교 단계의 CPU 병렬화는 별도 메모리/직렬화 벤치마크 후 구현한다.
5. 검증된 기준에 따른 자동 그룹/그룹 단위 검토 UI와 waveform/spectrogram 시각화를 구현한다. A/B 순차 재생, landmark scatter plot, 개별 쌍의 manual review labels는 Results 테이블에 연결되어 있다.
6. 단일 GPU CUDA 백엔드, CPU/GPU 결과 동등성 테스트, VRAM 제한과 폴백을 구현한다. 이후 멀티 GPU 분배를 추가한다.

## 22. Experimental spectral-landmark fingerprint pipeline

- Implementation: music_similarity/audio_fingerprint.py; version: spectral-landmark-exp1.
- Input is streaming 22,050 Hz mono float32 blocks from PyAV. Default STFT uses FFT 4096 and hop 512; local spectral peaks between 35 Hz and 8 kHz are paired across frame deltas 2, 4, and 7 to form landmark hashes.
- Only the most recent seven prior frames of peak bins are retained. FFT workspace batches are capped at 512 frames to reduce GPU transfer/launch overhead. `_frame_peaks_batch` performs local-peak selection across the frame matrix with NumPy; landmark hash generation is vectorized across frame offsets, avoiding the old per-frame nested Python loops. Batch-boundary tests compare the 32-frame and 512-frame landmark outputs. The final landmark sequence is retained per file for caching and pair comparison, so the complete process/native decoder memory is not strictly capped by MemoryBudget.
- Pair comparison estimates a temporal offset from repeated landmark-hash votes and returns an experimental harmonic-mean score from directional feature coverage. It is not a validated same-recording verdict.
- Fingerprints are zlib-compressed in SQLite and keyed by (file_id, file_revision, algorithm_version). Comparison results store algorithm version, score, both coverage values, matched landmark count, and alignment offset.
- Synthetic tests cover gain, leading/trailing silence, reversed note order, silence, serialization, memory lease release, and decoder block-boundary invariance. They do not establish codec re-encode accuracy or real-world false-positive rates.
- Do not generate automatic duplicate groups or delete files from these scores until a labelled real-world corpus establishes thresholds, precision/recall, and full-recording coverage requirements.


## 23. A/B playback review behavior

- The Audio Results tab uses one lazily created Qt Multimedia QMediaPlayer with QAudioOutput. PySide6-Addons is an explicit dependency because Qt Multimedia is an add-on module.
- Selecting a results row loads its A/B names and paths. Play A and Play B switch the shared player between sources; this is sequential A/B review, not synchronized dual playback.
- Pause/Resume, Stop, millisecond position seeking, current/duration display, and playback errors are connected to the UI.
- The player is imported and created only after a user requests playback, so scanning and fingerprint analysis do not initialize an output backend unnecessarily.
- CI checks result selection and playback controls without requiring audio output. Real device playback and codec coverage still require Windows/manual verification; report backend errors rather than claiming universal format support.


## 24. Landmark fingerprint visualization

- The Audio Results tab contains a two-lane custom QPainter widget. The upper lane shows A; the lower lane shows B.
- X coordinates are time in seconds. B timestamps are shifted by the measured comparison alignment offset so both recordings share A's timeline. Y coordinates are the anchor frequency-group bits encoded in each spectral landmark hash, not calibrated Hz values.
- A selected result loads the two cached fingerprints through FingerprintPreviewWorker (QThread). Only one preview is active; a newer selection cancels the previous load and becomes the pending preview. UI updates are accepted only when the result ID still matches the current selection.
- This chart visualizes numerical audio landmarks; it is not waveform/spectrogram output and never compares image pixels. CI tests widget painting and cached preview loading without requiring an audio device.


## 25. Manual comparison review labels

- `comparison_results` persists `review_status` (`unreviewed`, `same_recording`, `different_recording`, `hold`), `reviewed_at`, and optional `review_note`.
- The Results model shows review status as its last column. Buttons update the selected comparison row and persist it through AudioIndexStore. Existing databases add the columns through an idempotent schema migration; unreviewed is the default.
- Manual labels never modify fingerprint score, coverage, offset, or automated similarity. They record the human's listening verdict and can later be exported/used to build a labelled validation corpus.
- Resetting to `unreviewed` clears the review timestamp and note. Do not treat a manual label as proof without an actual listener review; do not auto-delete based on it.



## 26. Exporting the manually reviewed comparison corpus

- The Results tab's **Export Reviewed CSV** action writes reviewed comparisons to a user-selected CSV file on a background QThread.
- Rows labelled `unreviewed` are excluded. `same_recording`, `different_recording`, and `hold` are included by default. The export helper accepts `include_hold=False` when hold rows should be omitted.
- `AudioIndexStore.iter_reviewed_comparison_results()` streams rows with SQLite `fetchmany()`; the exporter does not materialize the full dataset in memory. CSV uses UTF-8 with BOM for spreadsheet compatibility.
- Columns: `comparison_id`, `path_a`, `path_b`, `review_status`, `reviewed_at`, `review_note`, `experimental_similarity_score`, `coverage_a`, `coverage_b`, `matched_landmarks`, `alignment_offset_seconds`, `fingerprint_version`.
- Keep human review labels separate from experimental similarity scores. Never use the current score as a confirmed same-recording verdict or trigger automatic deletion/grouping from this export.



## 27. Application icon and missing PyAV recovery

- The Windows vector SVG icon is stored at `assets/music-similarity-finder.svg`. Set it on both QApplication and the main window so the title bar/taskbar use the project icon.
- PyAV (`av`) remains a required package in `requirements.txt`, but do not import it at module import time. Import it inside the actual audio decoding function so a missing optional runtime installation does not prevent the folder scanner and UI from starting.
- When PyAV is missing, show a localized startup warning and raise an actionable decoder error directing the user to run `update.bat`. Keep `run.bat` as a pure application launcher; never install packages from it.
- Keep a regression test that blocks the `av` import and verifies the decoder reports the recovery command.


## 28. PyAV wheel and Python runtime policy

- The decoder dependency is `av>=19.0.2,<20`. PyAV 19 requires Python 3.12 or newer.
- On Windows x64, PyAV 19.0.2 publishes a `cp312-abi3-win_amd64` wheel. The stable ABI wheel is usable by CPython 3.15; do not force a source build or require Visual C++ Build Tools for a normal install.
- `install.bat` prefers Python 3.15, 3.14, 3.13, then 3.12. Both install and update scripts reject an existing environment older than Python 3.12.
- Use pip's `--only-binary=av` option when installing requirements. If no matching PyAV wheel exists for the selected platform/runtime, fail with a clear message instead of invoking a compiler.
- CI must use Python 3.12 or newer to match PyAV's supported runtime floor.


## 29. Bounded decode-to-fingerprint pipeline

- `analysis_worker.py` runs a dedicated decoder producer thread per file and streams its `AudioBlock` objects through a `BoundedTaskQueue` (default capacity: 2) to the fingerprint extraction consumer running in the analysis QThread.
- Queue capacity is fixed and small; a full queue blocks the decoder producer. This overlaps short decoder/FFT bursts without allowing decoded PCM buffers to accumulate without bound.
- Each queued block retains its MemoryBudget reservation. The consumer releases it after extraction. If cancellation, extraction failure, or early iterator close occurs, the queue is closed, pending blocks are drained/released, and the producer is joined before the file task exits.
- Decoder exceptions are propagated to the file-level error handler after queued blocks are drained. A partial fingerprint is not saved after a decoding error.
- Keep pair-comparison jobs in their existing SQLite streaming iterator for now. Do not add pair-level concurrency until CPU/GIL, cache access, SQLite write contention, and RAM requirements have been benchmarked.
- Tests cover ordering, decoder error propagation, cancellation, early consumer exit, and zero remaining MemoryBudget reservations.


## 30. Reviewing labelled data with threshold sweeps

- Run `python -m music_similarity.validation <reviewed.csv>` on a Results-tab CSV export. The default output is `<input>_threshold_sweep.csv`; `--step` controls the 0..1 threshold interval (default 0.01).
- Only `same_recording` and `different_recording` are used as positive/negative labels. `hold` and `unreviewed` rows are counted but excluded. Invalid labels, non-finite scores, or scores outside 0..1 are input errors.
- Metrics include TP, FP, TN, FN, precision, recall, specificity, F1, accuracy, false-positive rate, and false-negative rate. The rule is score >= threshold => predicted positive.
- Do not automatically select a production threshold from this sweep. Report sample counts and dataset coverage; inspect false positives and false negatives with listening review before any classification policy is proposed.


## 31. Similarity-style comparison results and deletion behavior

- The Results tab is table-first. Each row is one comparison pair, not an automatically confirmed duplicate group. Columns show File A/B, experimental audio-content score, directional coverage A/B, duration A/B, file size A/B (display only), matched landmarks, alignment offset, and manual review status. Do not add a tag-similarity column or use tags in matching.
- ComparisonResultsModel exposes an independent in-memory mark checkbox through CheckStateRole. Checkboxes and the Space key toggle marked rows. Marks are transient UI state and reset when results are refreshed.
- The context menu supports mark/unmark selected, unmark all, invert marks, remove marked comparisons from the result list, and move marked original audio files to the OS trash.
- Result-list removal deletes only the selected comparison_jobs rows. Foreign-key cascade removes their comparison result rows; audio_files and audio_fingerprints remain intact. A future scan may schedule the same pair again.
- Actual deletion deduplicates paths across marked pairs and calls send2trash; never use Path.unlink for the application action. After successful moves (or paths already missing), delete corresponding audio_files rows via AudioIndexStore.delete_audio_files_by_paths. Foreign-key cascade removes associated jobs/results and fingerprints, including other comparisons involving those files. Update the in-memory file and result models plus _scanned_file_ids.
- Refuse actual file deletion while scanning, candidate scheduling, or fingerprint analysis is active. Confirm the unique file count before calling send2trash. Report per-file failures and clean index rows only for files successfully moved or already absent.
- README.md is the end-user manual. Keep implementation architecture, module contracts, and test details in this AI guide.


## 32. Recoverable invalid audio packets

- Decode PyAV packets individually with `container.demux(audio_stream)` and `packet.decode()` rather than using `container.decode()`, so an `av.error.InvalidDataError` from one damaged packet does not terminate decoding of all later packets.
- Catch only `av.error.InvalidDataError`; propagate unrelated decoder, I/O, cancellation, and resampler failures.
- Log each skipped packet and a per-file summary. Continue decoding later packets. If invalid packets occurred and no valid decoded frame was produced, fail the file rather than saving an empty fingerprint.
- A skipped packet means that audio interval is absent from the fingerprint stream. Similarity/coverage can therefore be less reliable for damaged files. Do not label the score as fully trustworthy; surface the warning in logs and recommend replacing/re-encoding the source.
- Keep a regression test with a fake demuxer where one packet raises InvalidDataError and a later packet still yields audio.


## 33. CPU multi-process fingerprint extraction

- Performance settings parallel.enabled, parallel.cpu_workers, and parallel.io_workers are connected to file-level fingerprint extraction.
- resolve_cpu_worker_count() limits the effective process count by available CPUs, CPU worker setting, concurrent file-read setting, and RAM budget. Auto mode uses up to 8 processes. A conservative 256 MiB per-worker reservation floor prevents the automatic scheduler from starting more file workers than the configured RAM budget can reasonably support.
- With more than one effective worker, use ProcessPoolExecutor with the spawn multiprocessing context. The process initializer installs a shared multiprocessing cancellation event. Each process owns a local MemoryBudget equal to the pipeline RAM limit divided by the number of workers.
- With one effective worker, run the same file task in a single ThreadPoolExecutor thread to avoid process startup overhead.
- Submit no more than one pending file per worker. The parent analysis thread consumes completed fingerprints and performs all SQLite writes serially; child processes must never receive or share the parent's SQLite connection.
- Cancellation sets both the QThread event and shared process event, then cancels pending futures and waits for workers to release their decoder queues and memory reservations. Pause stops submission of new files; already-running files finish before the pause takes effect.
- CPU mode uses spawned processes for per-file fingerprint extraction and pairwise comparison. GPU mode uses a bounded ThreadPoolExecutor for per-file pipelines and initializes one independent backend/context/queue per selected GPU. GpuDeviceScheduler assigns new files to the least-loaded device normalized by reported compute-unit count, preferring the stronger device on a clean tie; this avoids equal file counts when an integrated GPU is much weaker than a discrete GPU. Each backend lock serializes only that device's FFT calls, so different GPUs can execute FFTs concurrently while their file pipelines overlap decoding and CPU peak/landmark work. The parent analysis thread serializes all database writes. GPU file-worker count is independently configurable through parallel.gpu_workers (auto or 1-128), then clamped by CPU availability, io_workers, and the per-worker RAM reservation.
- Keep the spawn-safe application entry point and call multiprocessing.freeze_support(). Worker entry functions and process initializers must remain module-level/pickleable.
- CI tests verify worker-count resolution and memory/CPU clamping. Real Windows multi-process cancellation, CPU scaling, and large-corpus RAM behavior still require manual profiling.


## 34. Optional NVIDIA CUDA FFT backend

- The base requirements remain CPU-only. PyTorch is imported lazily; do not make the core requirements depend on a specific GPU vendor.
- list_cuda_devices() detects a PyTorch CUDA or ROCm device when an optional vendor-specific PyTorch build is installed.
- compute.mode supports auto, cpu, cuda, and opencl. Auto selects all usable PyTorch CUDA/ROCm devices when present, otherwise all OpenCL devices. A non-empty selected_devices list filters the available set; an empty list means all devices in the chosen backend family.
- CUDA FFT is an optional implementation of the batched STFT magnitude operation only. Peak selection, landmark generation, decoder, and pairwise comparison remain CPU-side.
- A GPU FFT session creates one backend/context/queue for every selected GPU. File tasks are submitted to a ThreadPoolExecutor using parallel.gpu_workers (auto defaults to up to eight; manual range 1-128). The effective value is clamped by CPU availability, parallel.io_workers, and RAM budget (minimum reservation 256 MiB per active worker). GpuDeviceScheduler balances outstanding tasks across devices; each device's FFT operation is serialized by its own backend lock, while independent GPU devices can execute at the same time. Do not pass live GPU backends into ProcessPoolExecutor.
- CudaFftBackend copies bounded frame batches to the active CUDA/ROCm PyTorch device, executes torch.fft.rfft, and returns float32 magnitudes to NumPy. The allocator limit is best effort, not a hard total-VRAM guarantee.
- ComputeBackendError identifies accelerator initialization/kernel failures. When allow_cpu_fallback is true, retry that file from the beginning on CPU. Decoder/I/O errors must not be mistaken for accelerator failures.
- install_gpu.bat remains the optional NVIDIA CUDA PyTorch installer. The base install/update scripts do not install CUDA packages.

## 37. Vendor-neutral OpenCL FFT backend

- OpenCL is provided through the GPU vendor's installed ICD. Do not attempt to install a generic GPU driver from the application.
- list_opencl_devices() imports pyopencl lazily and enumerates GPU-type devices from every registered OpenCL platform. Device ids use opencl:<platform-index>:<gpu-index>.
- The OpenCL FFT adapter uses pyopencl.array.to_device() to upload the bounded, windowed frame batch and pyvkfft.fft.rfftn(..., ndim=1) for batched real-to-complex transforms. It copies the half-spectrum back and returns abs() float32 magnitudes to the existing NumPy peak selector.
- PyVkFFT rfftn uses the final axis as the transform axis when ndim=1, with the other axes treated as batch dimensions. Keep the FFT batch size bounded by _MAX_FFT_BATCH_FRAMES.
- OpenCL enumeration must not apply NVIDIA SM architecture checks to AMD or Intel devices. Respect the device vendor and report OpenCL/driver versions.
- The OpenCL adapter initializes one independent context and command queue per selected device, then shares that device backend among the file worker threads assigned to it. Its lock serializes transfers, VkFFT execution, and queue reads for that device only; distinct devices run concurrently. It has no portable VRAM allocator cap; report this limitation clearly. Memory use is bounded primarily by the fixed small FFT batch and per-file RAM reservations.
- OpenCL initialization/kernel failures use ComputeBackendError and obey allow_cpu_fallback. A file is retried from the beginning on CPU; decoder/I/O errors must not be swallowed as GPU failures.
- Windows uses an isolated .venv-opencl environment installed by install_opencl.bat through micromamba/conda-forge: Python 3.14, pyside6/Qt, NumPy, pyopencl, and precompiled pyvkfft 2025.1.1 for win-64. Keep the Qt runtime and Python bindings in the same Conda environment; do not mix pip PySide6 wheels with Conda Qt DLLs.
- requirements-opencl.txt contains only application packages that are not managed by Conda (Mutagen, PyAV, send2trash). Do not install the base requirements.txt into .venv-opencl because it would install pip PySide6 wheels and can cause Windows Qt DLL version collisions.
- If repairing an existing .venv-opencl environment, uninstall pip PySide6, PySide6-Essentials, PySide6-Addons, and shiboken6 first, then force-reinstall the Conda-forge pyside6 package so its Qt DLL set is restored coherently.
- run_opencl.bat launches the application from .venv-opencl and performs separate OpenCL and Qt GUI import checks before startup. update_opencl.bat updates only the application requirements and keeps Conda-managed Qt, NumPy, PyOpenCL, and PyVkFFT in Conda.
- The user's AMD/NVIDIA driver must register a working OpenCL ICD. If PyOpenCL installs but cl.get_platforms() finds no platforms, keep CPU mode available and explain the vendor-driver/ICD requirement.
- Hardware-free tests mock pyopencl and pyvkfft and compare adapter magnitudes against numpy.fft.rfft. Real AMD and NVIDIA execution and performance still require device validation.


- `check_opencl.bat` runs only with `.venv-opencl` and prints the Python executable, PyOpenCL/PyVkFFT versions, all OpenCL platforms, every GPU device, device vendor, driver version, memory, availability, and compiler availability. Use it to separate a missing Python package from a missing Windows OpenCL ICD.

## 35. CPU-parallel pair comparison

- Pairwise comparison uses ProcessPoolExecutor when the effective CPU worker count exceeds one. Resolve the worker count with the same CPU/IO/RAM limits as fingerprint extraction.
- The comparison process initializer creates its own AudioIndexStore connection and process-local LRU fingerprint cache limited to two entries and a per-worker byte budget. Each task receives only the compact comparison-job metadata, loads the required persisted fingerprints, and returns numeric comparison output.
- Do not send entire fingerprint arrays through multiprocessing IPC for every pair. Keep the per-process cache bounded; do not materialize the full pending job list in memory.
- Limit pending futures to twice the effective process count. The QThread consumes completions and alone performs SQLite writes/failure-state updates.
- Use WAL readers and independent connections. Do not share sqlite3 connections across processes.
- Cancellation propagates through a shared multiprocessing event. Pause stops job submission; in-flight comparisons may finish before pause/cancel completes.
- If either input file failed fingerprint extraction, mark the associated comparison job failed in the parent without scheduling it.
- GPU FFT mode still uses CPU process workers for pairwise comparisons. GPU compute currently applies to a single selected CUDA device for the FFT stage only.


## 36. Conservative CPU process memory admission

- The minimum RAM budget assigned per file-analysis process is 256 MiB. Effective process count remains capped by available CPUs, CPU/IO settings, and total configured pipeline RAM.
- This is a conservative scheduling heuristic, not a hard cap on complete process RSS. Native PyAV/FFmpeg, NumPy, Python runtime, Qt imports, OS caches, and allocator overhead are outside the MemoryBudget accounting.
- Keep regression tests for both a 1 GiB budget (four workers if CPU and I/O allow) and a 256 MiB budget (one worker).


## 38. OpenCL environment Qt runtime consistency

- The OpenCL environment is a Conda-forge environment. Install `pyside6` from Conda-forge in the same environment as its Qt runtime; do not install `PySide6-Essentials`, `PySide6-Addons`, or `shiboken6` from pip there.
- `requirements-opencl.txt` deliberately excludes PySide6 and NumPy. It contains only Mutagen, PyAV, and send2trash. The regular `requirements.txt` remains for the standalone venv and must not be used by `.venv-opencl`.
- A Windows error such as `ImportError: DLL load failed while importing QtGui: The specified procedure could not be found` commonly indicates that a Qt DLL from a different installation/version was loaded. Repair by uninstalling pip Qt bindings and force-reinstalling Conda-forge `pyside6` into the existing environment.
- Both `install_opencl.bat` and `update_opencl.bat` must verify imports from `PySide6.QtGui` and `PySide6.QtWidgets` before declaring success. `run_opencl.bat` and `check_opencl.bat` should run the same Qt import preflight before starting the app or reporting the environment as healthy.
- Do not claim the UI starts successfully merely because PyOpenCL detects GPU devices. Qt GUI import and real OpenCL FFT execution are separate validation steps.
