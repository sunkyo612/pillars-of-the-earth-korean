# The Pillars of the Earth 한글패치

**Ken Follett's The Pillars of the Earth**(대지의 기둥) 비공식 한국어 패치입니다.
언어 목록의 **简体中文(중국어 간체) 자리에 한국어**를 넣습니다. 나머지 언어(번체중국어 포함)는 그대로 남아 있습니다.

| 항목 | 내용 |
| --- | --- |
| 대사·UI | 고유 문장 19,503개 100% 번역 (게임 내 텍스트 27,845줄) |
| 문서 | 게임 속 편지·책 45개 + 숨은 대사 16줄 + 창 제목 |
| 컷신 자막 | 컷신 영상 63개, 541줄 |
| 용어집 | 인물·지명·직위·종교 용어 등 417개 ([docs/glossary.json](docs/glossary.json)) |

> [!NOTE]
> **기계번역 버전입니다.** Claude Opus 5.5와 Gemini Neon으로 번역했습니다.
> 그래서 원작 소설 『대지의 기둥』 한국어 정식 번역판과 인물·지명 표기나 표현이 다른 곳이 많습니다.
> 오역, 어색한 문장, 정식 번역과 다른 표기를 발견하면 [이슈](../../issues/new?template=translation.md)로 알려 주세요. 확인해서 고치겠습니다.
> 어떤 규칙으로 번역했는지는 [docs/번역_프롬프트.md](docs/번역_프롬프트.md)에, 용어 표기는 [docs/glossary.json](docs/glossary.json)에 정리해 두었습니다.

## 설치

[Releases](../../releases)에서 운영체제에 맞는 파일을 받으세요.

| OS | 파일 | 처음 실행할 때 |
| --- | --- | --- |
| Windows | `PillarsKoreanPatch-windows.exe` | "Windows의 PC 보호" 창이 뜨면 **추가 정보 → 실행** |
| macOS (Apple Silicon) | `PillarsKoreanPatch-macos.dmg` | 앱을 **우클릭 → 열기** (서명되지 않은 앱이라 그렇습니다) |
| Linux | `PillarsKoreanPatch-linux.tar.gz` | 압축을 풀고 `./PillarsKoreanPatch` 실행 |

1. 게임을 끄고 패처를 실행합니다. Steam·GOG 설치 위치를 자동으로 찾습니다.
   못 찾으면 **폴더 선택...** 버튼으로 게임 폴더를 직접 고르세요.
2. **한글패치 적용**을 누릅니다. (1~2분, 컷신 자막까지 하면 몇 분 더)
3. 게임에서 **옵션 → 언어 → 자막**을 `한국어`로 바꿉니다.
   Steam 언어를 한국어로 설정해 두면 처음부터 한국어로 시작합니다.

- 컷신 자막: Windows판에는 필요한 도구(mkvmerge)가 들어 있습니다.
  macOS/Linux에서는 [MKVToolNix](https://mkvtoolnix.download)를 설치해 두면 켤 수 있습니다.
- 되돌리기: 패처에서 **원래대로 복구**를 누르거나, Steam의 **게임 파일 무결성 확인**을 쓰면 됩니다.
- 게임이 업데이트되면 패처를 다시 실행하세요.
- 음성은 영어(또는 독일어) 그대로입니다.
- 패치를 적용하면 간체중국어로는 플레이할 수 없습니다. 복구하면 다시 돌아옵니다.

## 어떻게 만들었나

게임 엔진(Visionaire Studio 5)의 데이터 파일을 직접 분석해서 만들었습니다.

1. **데이터 구조 분석**: `data.vis`(VIS3 아카이브, XOR로 암호화된 목차)와 그 안의 게임 DB `VBIN`(zlib 압축, 테이블 31개)을 해석했습니다.
   추출한 뒤 수정 없이 다시 묶었을 때 원본과 **SHA-256이 비트 단위로 같은지** 확인했습니다 → [docs/formatvbin.md](docs/formatvbin.md), `tools/verify_roundtrip.py`
2. **번역 (Claude Opus 5.5, Gemini Neon)**: 텍스트 레코드 56,641개에서 중복을 걸러 고유 문장 19,614개로 줄이고, 91개 청크로 나눠 번역했습니다.
   번역 규칙(말투, 호칭, 태그 보존)은 [docs/번역_프롬프트.md](docs/번역_프롬프트.md), 용어는 [docs/glossary.json](docs/glossary.json)에 정리했습니다.
3. **빌드 검사**: 엔진 태그(`<vs=...>`, `{...}`), 자리표시자(`|tutorial_inventory|`), 키 표기(`[Esc]`)가 원문과 같지 않으면 빌드를 막습니다. 용어집 불일치와 길이 초과는 경고로 알려 줍니다 → `tools/build_patch.py`
4. **한국어 넣기**:
   - 간체중국어 글꼴(Noto Serif CJK SC)에 한글이 들어 있다는 점을 이용해, 간체중국어 칸(`lang_id 9`)의 텍스트와 문서 캐시, 창 제목을 한국어로 바꾸고 메뉴 이름을 `한국어`로 고쳤습니다. 글꼴은 손대지 않았습니다.
   - 게임 Lua 스크립트를 고쳐 Steam 언어가 한국어면 처음부터 한국어로 시작하게 했습니다.
   - 처음에는 한국어를 새 언어로 추가하려고 `Languages` 테이블에 레코드를 넣어 봤지만, 게임 메뉴에 나타나지 않아 이 방식으로 바꿨습니다.
5. **컷신 자막**: 컷신은 Matroska 영상이라 영어 자막의 타이밍을 그대로 쓴 한국어 ASS 트랙(`kor`)을 **추가**하고, 간체중국어 칸에서 이 트랙을 쓰도록 Lua를 고쳤습니다. 원래 자막 트랙은 그대로 둡니다 → `tools/build_videos.py`
6. **패처**: 사용자 PC의 원본 `data.vis`를 읽어 그 자리에서 패치를 빌드합니다. 그래서 배포 파일에는 게임 데이터가 들어 있지 않습니다.
   원본 백업, 임시 파일에 쓴 뒤 교체(중간에 실패해도 원본 보존), 재적용 시 백업에서 다시 빌드하는 장치가 있습니다 → `patcher/patcher.py`

## 저장소 구조

```
translations/   번역 결과 (key, 화자, 장면, 영어 원문, 한국어)
data/           패치에 필요한 매핑 (텍스트 인덱스, 문서, 컷신 자막 틀)
docs/           번역 규칙, 용어집, data.vis/VBIN 구조 문서
tools/          추출·빌드·검증 스크립트 (Python 표준 라이브러리만 사용)
patcher/        GUI 설치 프로그램 (tkinter)
.github/        태그를 올리면 Windows/macOS/Linux 패처를 자동 빌드
```

## 직접 빌드하기

Python 3.10 이상이 필요합니다. 원본 `data.vis`는 저장소에 없으니 각자 가진 게임에서 복사해 쓰세요.

```bash
python tools/build_patch.py --vis "<게임 폴더>/data.vis" --out out/data.vis   # 패치 빌드 + 검사 보고서
python tools/check_patched.py "<게임 폴더>/data.vis" out/data.vis           # 원본 언어 보존, 한국어 누락 검사
python tools/build_videos.py --check                                       # 컷신 자막 검사
python patcher/test_patcher.py "<원본 data.vis>"                           # 패처 자동 탐색·적용·복구 테스트
python patcher/patcher.py                                                  # GUI 실행
```

릴리스: `git tag v1.0.0 && git push origin v1.0.0` → GitHub Actions가 세 OS용 패처를 만들어 Releases에 올립니다.

## 만든 사람

- Sunkyo — 데이터 분석, 번역, 도구·패처 개발
- Hanseo — 번역, Windows 테스트
- Claude — 번역, 도구 개발

## 라이선스

코드는 [MIT](LICENSE)입니다. 번역문은 비상업적 팬 번역이며, 게임 원문·이름·리소스의 권리는 Daedalic Entertainment와 Ken Follett에게 있습니다.
이 프로젝트는 공식 제작사와 관련이 없습니다. 게임은 정품으로 구매해 주세요.
