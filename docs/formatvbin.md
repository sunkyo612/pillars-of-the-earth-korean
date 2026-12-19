# The Pillars of the Earth — `data.vis` & `VBIN` 파일 구조 정리

* **대상 게임**: Ken Follett's The Pillars of the Earth (Steam, Visionaire Studio 5)
* **원본 `data.vis` 크기**: `158,722,256` bytes
* **원본 `data.vis` SHA-256**: `528B7C6F0725762A8B52867ADF438AF5B4C83AB4FCCD3FC24E50FA1D8B32B9CF`
* **검증 일자**: 2026-12-17

---

## 1. 게임 전체 리소스 배치

| 경로 | 포맷 | 역할 | 한글패치 대상 여부 |
| :--- | :--- | :--- | :--- |
| `data.vis` | `VIS3` 아카이브 | 게임 DB(`VBIN`), 공용 UI 이미지, 공용 사운드, 폰트 3종 | **핵심 대상 (`#3062 VBIN`)** |
| `videos/video.vv*` (259개) | 순수 Matroska (`.mkv`) | 컷신 영상 (이 중 **64개**에 `S_TEXT` 소프트 자막 트랙 내장) | **추후 대상 (컷신 자막)** |
| `scenes/scene.vs*` | `VIS3` 아카이브 | 씬 배경, 씬 음성(`.opus`) | 수정 불필요 |
| `characters/character.vc*` | `VIS3` 아카이브 | 캐릭터 애니메이션 | 수정 불필요 |
| `lua/` | Lua 스크립트 | 립싱크 테이블(`voices_EN.lua`, `voices_DE.lua`) 등 | 수정 불필요 |

---

## 2. `data.vis` (`VIS3` 아카이브) 구조

### 2.1 전체 레이아웃

```text
[0x0000] 4 bytes  : Magic = "VIS3" (56 49 53 33)
[0x0004] 4 bytes  : Entry count = uint32 big-endian (3063 = 0x00000BF7)
[0x0008] 49,014 B : XOR 암호화된 TOC (3 + 3063 * 16 + 3 bytes)
[0xBF7E] 나머지   : 엔트리 페이로드 데이터 연속 배치 (data_start = 49,022)
```

### 2.2 TOC 암호화 및 엔트리 형식

* **암호화 방식**: 반복 XOR
* **XOR 키 (16바이트 ASCII)**: `216dd6c65e471ca4` (`32 31 36 64 64 36 63 36 35 65 34 37 31 63 61 34`)
* 복호화 후 TOC 구조:
  * 앞 3바이트: `"HDR"` (`48 44 52`)
  * 본문 `count × 16`바이트: 각 엔트리는 Big-Endian `uint32 × 4`
    1. `offset`: `data_start` 기준 상대 오프셋
    2. `packed_size`: 저장 크기
    3. `unpacked_size`: 원본 크기
    4. `flags`: `8`(WEBP 이미지) 또는 `0`(OGG / 폰트 / VBIN)
  * 끝 3바이트: `"END"` (`45 4E 44`)

### 2.3 내부 구성 (총 3,063개 엔트리)

* WEBP 이미지: 3,007개
* OGG 사운드: 52개
* **내장 폰트 3개**:
  * `#0322` (`off=1,911,054`, `379,600 B`): `NotoSerif-Regular.ttf` (라틴/키릴, **한글 없음**)
  * `#0324` (`off=2,420,726`, `23,861,472 B`): `ZH-HANS.otf` (`Noto Serif CJK SC SemiBold`, **한글 `U+AC00~` 포함**)
  * `#0325` (`off=26,282,198`, `23,862,980 B`): `ZH-HANT.otf` (`Noto Serif CJK TC SemiBold`, **한글 `U+AC00~` 포함**)
* **게임 데이터베이스 1개 (맨 마지막 엔트리)**:
  * `#3062` (`off=139,426,509`, `19,246,725 B`): `VBIN`
  * 파일 맨 끝(`49,022 + 139,426,509 + 19,246,725 = 158,722,256`)에 위치하므로, **`VBIN`만 교체할 때 앞선 3,062개 엔트리의 오프셋을 건드리지 않고 끝부분만 재작성 가능**

---

## 3. `#3062` `VBIN` 파일 구조

### 3.1 16바이트 헤더 + zlib 스트림

```text
[0x00] 4 bytes : Magic = "VBIN" (56 42 49 4E)
[0x04] 4 bytes : header_field = uint32 little-endian (0x0008610A = 549,130)
[0x08] 4 bytes : raw_len  = uint32 little-endian (132,280,746 bytes)
[0x0C] 4 bytes : comp_len = uint32 little-endian (19,246,709 bytes)
[0x10] comp_len: 표준 zlib 압축 스트림 (헤더 78 9C, compression level = 6)
```

* Python 표준 `zlib.compress(raw, 6)` 사용 시 원본 압축 스트림과 **100% 비트 단위 동일**하게 재압축됨을 검증 완료.

### 3.2 압축 해제 후 내부 테이블 구조 (132,280,746 bytes)

* 앞부분에 스키마 정의가 있고, 그 뒤로 **총 31개의 테이블**이 순차 배치됨.
* 각 테이블은 4바이트 구분자 **`B5 4A 05 06`** + Little-Endian `uint32 record_count`로 시작.
* 테이블 간 절대 파일 오프셋이 아닌 순차 스트림 구조이므로, `Texts` 테이블의 길이가 늘어나거나 줄어들어도 안전하게 재직렬화 가능.

---

## 4. `Texts` 테이블 바이너리 포맷

* **원본 위치**: `0x05EE7FF5` (구분자 `B5 4A 05 06`) → `0x05EE7FF9` (레코드 수 `56,641`) → 데이터 `0x05EE7FFD ~ 0x076BD1B3`
* **문자열 인코딩 규칙 (`vbin_str`)**:
  * 빈 문자열: `uint32(0)` (뒤따르는 바이트 없음)
  * 비어있지 않은 문자열: `uint32(len(utf8_bytes) + 1)` + `utf8_bytes` + `0x00` (NULL 종료)
  * 전체 56,641개 레코드 모두 순수 UTF-8 (디코딩 오류 0건)

### 4.1 개별 `TextRecord` 구조 (56,641회 반복)

```text
vbin_str name             // 개발자/컨텍스트 라벨 (예: "Id: 246692 - main_menu_interface: ...")
uint32   rec_id           // 고유 텍스트 ID
uint32   parent_id        // 상위 객체 ID
int32    owner_table_id   // 소유 테이블 ID (대부분 -1, 일부 2,940개 레코드는 양수 값 → 그대로 보존 필수)
uint32   lang_count       // 포함된 언어 항목 수
LangEntry[lang_count]:
    vbin_str text         // 해당 언어의 출력 문자열 (UTF-8)
    vbin_str speech       // 음성 파일 참조 경로 (예: "data\speech\EN\...opus#s#041#00005#", 없으면 0)
    uint32   lang_id      // 언어 ID
```

### 4.2 언어 ID (`lang_id`) 매핑

`Languages` 테이블(`0x0783A5C8`, 11개 항목) 기준 `음성|텍스트` 구조:

| `lang_id` | 코드 (`음성\|텍스트`) | 언어명 | 비어있지 않은 텍스트 수 | 비고 |
| :---: | :---: | :--- | ---: | :--- |
| `0` | `DE\|DE` | Deutsch | 29,142 | 독일어 음성+자막 |
| `1` | `EN\|EN` | English | 29,205 | **번역 원문(소스)**, 고유 20,043줄 / 148,655단어 |
| `2` | `XX\|FR` | Français | 29,990 | |
| `3` | `XX\|IT` | Italiano | 29,584 | |
| `4` | `XX\|ES` | Español | 30,011 | |
| `5` | `XX\|RU` | Русский | 29,993 | |
| `8` | `BackupLanguage` | English(백업) | 763 | |
| **`9`** | **`XX\|ZH-HANS`** | **简体中文** | **28,506** | **★ 한글패치 적용 슬롯 (`#0324` 한글 포함 폰트 자동 사용)** |
| `10` | `XX\|ZH-HANT` | 繁體中文 | 28,507 | `#0325` 폰트 사용 |
| `11` | `XX\|PL` | polski | 28,321 | |
| `12` | `XX\|TR` | Türkçe | 28,227 | |

* 영어(`1`) 음성과 중국어 간체(`9`) 자막/UI는 게임 내에서 독립 선택 가능.
* `lang_id=9` 슬롯에 한국어를 넣고, 메뉴 언어명 `"简体中文"`을 `"한국어"`로 변경하면 **폰트 교체 없이도 한글 출력 + 영어 음성/립싱크 유지**가 가능.
* **현재 패치 방식(v1)**: 위 방식대로 9번 슬롯을 쓴다. 추가로 Lua(`MLFunctions.lua`)에서 `lang_ISOTable["ZH-HANS"]`를 `"kor"`로 바꿔 컷신이 새로 추가한 한국어 자막 트랙을 고르게 하고, Steam 언어 `Korean`을 이 슬롯에 연결한다(`tools/build_patch.py`의 `LUA_PATCHES`).
* 시도했다가 버린 방식: `Languages` 테이블(레코드 = `vbin_str name, uint32 id, uint32 order, int32 link`) 끝에 `XX|KO`(id 13)를 추가하고 모든 텍스트에 `lang_id=13`을 붙였지만, 게임 옵션 메뉴에 언어가 나타나지 않았다. 엔진이 언어 목록을 다른 방식으로 만드는 것으로 보인다.

---

## 5. 무손실 왕복(Round-Trip) 해시 검증 결과

`tools/verify_roundtrip.py`로 `backup\data.vis` → 추출(`vbin_texts_full.json`) → 수정 없이 재조립 후 SHA-256 비교 결과:

| 검증 대상 | 크기 (bytes) | 원본 / 재조립 SHA-256 | 일치 |
| :--- | ---: | :--- | :---: |
| VBIN 압축 해제본 | `132,280,746` | `1795321A6F042081952C8E2F161A1A306C695E47C1EC870887DA5D37977A3AF4` | **100% 일치** |
| VBIN 압축본 (`#3062`) | `19,246,725` | `FB976828DF505AB5A4AE5AE56D5CF897565353796A01E78ABC97B04CEF562DDA` | **100% 일치** |
| `data.vis` 전체 파일 | `158,722,256` | `528B7C6F0725762A8B52867ADF438AF5B4C83AB4FCCD3FC24E50FA1D8B32B9CF` | **100% 일치** |

---

## 6. `tools/` 도구 구성 (Python 3 표준 라이브러리 전용)

* `tools/vis_vbin.py`: `VIS3` 아카이브 및 `VBIN` 파싱·재조립 핵심 라이브러리 (추후 Windows `.exe` 패처에 그대로 재사용 가능)
* `tools/extract_texts.py`: `backup\data.vis`에서 전체 무손실 JSON 및 번역용 CSV/JSON을 `extracted\`에 추출
* `tools/repack_texts.py`: 번역 파일(CSV/JSON) 또는 전체 JSON을 반영해 새 `data.vis`를 `결과물\`에 생성 (원본 덮어쓰기 방지 내장)
* `tools/verify_roundtrip.py`: 추출 → 무수정 재삽입 → 3단계 SHA-256 동일성 자동 검증
