# factory-quant-lab

**Factory 채팅으로 돌리는 퀀트 연구소. 모델이 속일 수 없는 구조.**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB.svg?logo=python&logoColor=white)](pyproject.toml)
[![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF.svg?logo=githubactions&logoColor=white)](../../actions/workflows/ci.yml)
[![Tests: 107 passing](https://img.shields.io/badge/tests-107%20passing-brightgreen.svg)](tests)
[![Paper trading only](https://img.shields.io/badge/live%20orders-none-lightgrey.svg)](#면책)

[English](README.md) | 한국어

Factory 채팅에 매매 아이디어를 입력하면 드로이드가 반증 가능한 가설로 초안을 만들고, 정확한 스펙과
비용을 보여준 뒤 확인을 기다립니다. 확인하면 스펙이 SHA-256으로 봉인되고, 공개 데이터로 **딱 한 번**
백테스트되며, 무결성·과최적화 게이트를 거쳐 인터랙티브 차트 리포트로 정리됩니다. 규칙 집행과 판정은
모두 Python이 하고, 모델은 초안 작성과 명령 실행만 합니다. 통과한 아이디어는 모의투자 시뮬레이션으로
전진 테스트할 수 있습니다. API 키도, 브로커도 없습니다.

![데모: 봉인, 판정 리포트, 대시보드, 페이퍼 트레이딩](docs/images/demo.gif)

```mermaid
flowchart LR
  H[가설<br/>초안] -->|사용자 확인| S[봉인<br/>SHA-256]
  S --> B[백테스트<br/>1회]
  B --> G[게이트<br/>DSR · PBO · CV · WF]
  G --> R[리포트<br/>PASS / FAIL]
  R -->|PASS| P[모의투자<br/>시뮬레이션]
```

## 왜 만들었나

[Guildmas](https://x.com/FactoryAI)를 계기로 Factory를 알게 됐어요. 그런데 곧 훈련소에 입대하게 됐고, 틀과 방향을 다 잡아둔
퀀트·경제학 연구 프로젝트가 진행 중이었어요. 어떻게 할지 고민하다 Factory 워크스트림을 찾았고, 실험을 해보기로 했어요.
**제가 보지도, 개입하지도 못하는 동안 완전 자율 연구가 어디까지 갈 수 있을까?**

사람이 없는 에이전트는 연구가 조용히 망가지기 딱 좋은 환경이에요. 통과할 때까지 재실행하고, 홀드아웃을 엿보고, 기준을
나중에 고치죠. 그래서 이 킷은 규율을 프롬프트가 아니라 코드에 넣었어요.

### 내가 당한 함정, 이제는 코드 규칙

여기 규칙은 전부 이 킷을 만들기 전 제 연구에서 실제로 잘못됐던 것들에서 나왔습니다.

| 겪은 문제 | 지금 킷이 강제하는 것 |
|---|---|
| 수백 가지 변형을 돌렸고, 좋은 Sharpe가 운이었음 | 실패·크래시 포함 모든 시도를 원장에 기록. 시도마다 Deflated Sharpe + Holm 기준 상승 |
| 통과할 때까지 기준을 고치고 재실행 | 결과 전에 스펙 봉인. 봉인당 실행 1회, 수정은 새 가설로 카운트 |
| 과거에 오늘의 종목 목록을 씀(생존편향) | 시점별 편입 필수, 비편입 자산 비중 0 (게이트 `universe_pit`) |
| 홀드아웃을 "한 번만" 봄 | 홀드아웃이 따로 봉인되기 전엔 로더가 해당 기간 거부 |
| 크래시나 조용한 폴백이 결과처럼 보임 | ERROR > FAIL > PASS. ERROR는 결론이 아님 |
| 비용 0 백테스트가 환상적으로 보임 | 수수료+슬리피지 0은 명시 허용 없으면 거부 |
| 인샘플은 좋고 아웃오브샘플에서 붕괴 | 워크포워드, purged CV, PBO 게이트 |
| 사후에 좋아 보인 아이디어 | `exploratory` 라벨, 별도 표시, 검증으로 안 침 |
| 예전 숫자를 재현 못 함 | 데이터 파일 SHA-256을 모든 결과에 기록 |

## 로드맵: 공개하며 배우기

자율 연구를 돌리는 동안 생기는 어려움과 문제점(에이전트가 막힌 지점, 가드레일과 부딪힌 곳, 감독 없이 깨진 것)을 기록하고,
이를 규칙·테스트·문서로 바꿔 이 레포에 반영할 거예요. 공개할 수 있는 것은 오픈소스로 공개해요. 비공개 연구 아이디어·전략·결과는
공개하지 않아요.

- [x] 사전등록 봉인, 해시체인 원장, 홀드아웃 은닉, 과최적화 게이트
- [x] 다자산 포트폴리오와 모의투자 시뮬레이션
- [x] Factory 웹(클라우드 세션)에서 전 과정 실행
- [ ] 무인 운영 후 보고서: 운영 중 발견한 문제와 수정 내역
- [ ] 분봉·선물 롤 지원
- [ ] Windows / macOS 데스크톱 앱 검증

## Factory 앱에서 60초 빠른 시작

1. Factory에서 이 레포를 엽니다 (데스크톱 앱, 또는 setup script가 `bash scripts/setup.sh`인 클라우드
   Environment로 Factory 웹). 로컬에서는 `bash scripts/setup.sh`를 한 번 실행합니다
   (Windows: `powershell -ExecutionPolicy Bypass -File scripts\setup.ps1`).
2. 채팅: `/new-hypothesis BTC 50/200 SMA crossover` → 스펙 확인 → 승인.
3. `/seal <id>` → `/backtest <id>` → `/report <id>`. (2단계에서 "yes"라고 답하면 세 단계를 한 번에 실행합니다.)

```text
you   › /new-hypothesis BTC 50/200 SMA crossover
droid › SPEC btc-sma-50-200 (draft, not sealed)
          period: 2018-01-01 .. 2023-12-31  (holdout from 2024-01-01 stays locked)
          costs: 15 bps per side; full round trip = 30 bps
          pass criteria: sharpe >= 0.5; max_drawdown >= -0.6; n_trades >= 3
          confirm: 733e039859
        Seal and run exactly this? Sealing is final.
you   › /seal btc-sma-50-200 — yes
droid › SEALED btc-sma-50-200  sha256 733e0398…  attempt 1
you   › /backtest btc-sma-50-200
droid › VERDICT btc-sma-50-200 (insample): FAIL   (decided by Python)
          gate dsr_holm FAIL: DSR 0.937 vs 0.95
you   › /report btc-sma-50-200
droid › Report: reports/btc-sma-50-200/report.html  Dashboard: reports/index.html
```

2026년 12월, Factory 웹(클라우드 세션)에서 0.04× 모델로 처음부터 끝까지 테스트했습니다.
교과서 크로스오버는 여기서 FAIL입니다. 바로 그게 핵심입니다: 연구소는 결과를 정직하게 보고합니다.

## 기능

| | |
|---|---|
| **다중 자산** | 코인·ETF·지수·FX·연속선물을 한 유니버스에; 거래 캘린더, 시점 기준(PIT) 환율과 편입 이력, 비중 기반 포트폴리오 엔진 |
| **데이터·체결** | 바이낸스 공개 아카이브(현물·USD-M 무기한·펀딩비, 체크섬 검증)와 상장폐지 포함 상장 원장, 키 없는 FRED(PIT 경고), 선택형 LEAN 방식 수수료·슬리피지·지정가/스탑 체결·펀딩비 ([문서](docs/data-and-execution.md)) |
| **무결성 게이트** | 봉인, 해시 체인 원장, 숨겨진 홀드아웃, 인과성 검사, 필수 게이트 확인; CI에서 `qlab verify` |
| **검증** | 연구소 전체 유효 시행 횟수(보여준 초안 변형까지 포함) 기반 Deflated Sharpe와 증발 곡선, 가설 간 Holm, walk-forward, 퍼지드 K-fold CV, PBO(CSCV), 순환 이동 플라시보, SPA / Reality Check / StepM, 독창성(중복 + 복잡도 상한) 게이트, 확률 예측용 Brier / ECE |
| **리포트** | 캔들 + 매매 마커, 벤치마크 대비 자산곡선, 낙폭, 비중, 월별 히트맵, 봉인 해시, 판정; 연구소 대시보드; 선택형 QuantStats 티어시트 |
| **모의투자** | 공개 시세로 전진 전용 시뮬레이션, 가상 체결, 해시 체인 페이퍼 원장, 백테스트 대비 괴리; 주문은 절대 없음 |
| **무인 오토파일럿** | 가설 큐, 실패 메모리, 일일 시도 예산, 사람이 봉인한 정책 안에서만 자동 봉인, 다른 벤더 모델의 읽기 전용 레드팀(HOLD 시 모의투자 차단), 안전 정지; Factory 예약 Automation으로 실행 ([문서](docs/automation-unattended.md)) |
| **모델 라우팅** | 드로이드별 모델 프로필(`budget` 기본, `balanced`, `quality`), 최대 1,400자 `--brief` 출력 |
| **플러그인** | 전략·데이터 소스·지표·게이트·리포터·엔진, 파이프라인까지: 파일 하나 + `lab.yaml` 한 줄 |

<table>
<tr>
<td width="50%"><img src="docs/images/dashboard.png" alt="연구소 대시보드"><br><sub>대시보드: 모든 가설의 원판정 vs 보정 판정</sub></td>
<td width="50%"><img src="docs/images/paper.png" alt="모의투자 리포트"><br><sub>모의투자: 가상 NAV vs 섀도 백테스트</sub></td>
</tr>
</table>

![BTC 캔들과 진입·청산 마커](docs/images/candles.png)

## 왜 속일 수 없나

* **봉인 해시.** 유니버스·기간·비용·지표·합격 기준을 결과가 나오기 전에 SHA-256으로 봉인합니다.
  봉인에는 보여준 스펙과만 일치하는 토큰이 필요합니다.
* **해시 체인 원장.** 모든 시도가 해시 체인에 추가됩니다. 어디든 수정하면 체인이 깨지고, 훅이 꺼져
  있어도 `qlab verify`(CI 포함)가 잡아냅니다.
* **숨겨진 홀드아웃.** 홀드아웃을 따로 봉인하기 전에는 `holdout_start` 이후 날짜 로드를 거부합니다.
* **재실행 금지.** 봉인마다 실행 토큰 1회. 바꾸면 새 가설이고 시도 횟수가 늘어나 모든 결과의 기준이
  올라갑니다(Deflated Sharpe + Holm).
* **판정은 Python.** ERROR > FAIL > PASS는 봉인된 기준으로 코드가 정합니다. 훅이 `sealed/`, `ledger/`,
  `results/`, `paper/` 수정을 막습니다.

<details>
<summary><b>고급 문서 (영문)</b></summary>

* [문서 목록](docs/README.md)
* [명령어: 채팅·CLI 레퍼런스](docs/commands.md)
* [아키텍처](docs/architecture.md) · [확장(플러그인)](docs/extending.md)
* [다중 자산과 검증 게이트](docs/multi-asset.md)
* [자동화, 클라우드 Environment, 토큰과 비용](docs/automation.md)
* [무인 연구 (오토파일럿)](docs/automation-unattended.md)
* [하드닝](docs/hardening.md) · [에이전트 규칙(AGENTS.md)](AGENTS.md) · [데이터 출처](data/README.md)

</details>

## 프로젝트 구조

```
.factory/      드로이드, 스킬, 훅 (프로젝트 범위만)
qlab/          코어(무결성, 통계, 로더, 정렬), 플러그인, 전략
examples/      교과서 가설과 유니버스
hypotheses/    초안 (봉인 전까지 수정 가능)
sealed/ ledger/ results/ paper/   append-only 연구소 상태 (감사 기록)
docs/          가이드와 스크린샷
scripts/       설치 스크립트와 qlab 래퍼
tests/         오프라인 테스트
```

## 면책

포함된 전략은 작동 방식을 보여주는 교과서 예제일 뿐입니다. 백테스트와 모의투자 결과는 가상의 결과이며
미래 성과의 증거가 아니고 **투자 권유가 아닙니다**. 이 레포에는 브로커, 키, 실주문 코드가 없습니다.

## 크레딧과 라이선스

플러그인 구조는 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)와
[Cordis](https://github.com/cordiverse/cordis)에서 영감을 받았습니다(독립 구현, 코드 미포함).
차트: [TradingView Lightweight Charts™](https://github.com/tradingview/lightweight-charts) (Apache-2.0).
통계: Bailey & López de Prado(DSR, 2014), Holm(1979), Bailey 외(PBO, 2017),
López de Prado(퍼지드 K-fold, 2018). [THIRD_PARTY.md](THIRD_PARTY.md) 참고.

MIT. [LICENSE](LICENSE) 참고.
