# factory-quant-lab

**Factory(Droid) 데스크톱 앱의 채팅만으로 돌리는 퀀트 연구소 키트.**
가설 → SHA-256 사전등록 봉인 → 공개 데이터 백테스트 → 차트 리포트 → 감사.
규칙 집행과 판정은 모두 Python 코드가 합니다. 모델은 초안 작성과 명령 실행만 합니다.

[English](README.md) | 한국어

## 빠른 시작 (약 5분)

```bash
# 1) 클론
git clone https://github.com/<owner>/factory-quant-lab.git && cd factory-quant-lab
# 2) .venv에 설치 (Python 3.10+). Windows: powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
bash scripts/setup.sh
```

3. **Factory 데스크톱 앱**(Windows/macOS)에서 `factory-quant-lab` 폴더를 열고 폴더를 신뢰(trust)합니다.
   클라우드 드로이드 / Factory 웹: 이 레포용 Environment를 만들고 repository setup script에
   `bash scripts/setup.sh`를 넣습니다 ([docs/automation.md](docs/automation.md#cloud-sessions-and-environments)).
4. 채팅에 입력:

   ```
   /new-hypothesis BTC 50/200 SMA crossover
   ```

5. 드로이드가 초안만 만들고 **멈춥니다**: 유니버스, 기간, 전략, 비용(편도/왕복 bps 명시), 통과 기준과
   확인 토큰을 보여주고 확인을 묻습니다.
6. "yes"라고 답하면 `sh scripts/qlab run <id> --confirm <토큰> --brief`로 봉인 → 동봉된 BTC/USDT 일봉으로
   한 번만 백테스트 → `reports/<id>/report.html`(캔들 + 매매 마커, 자산곡선, 낙폭, 월별 히트맵, 지표,
   봉인 해시, PASS/FAIL) 작성까지 진행합니다. `reports/index.html`에 모든 가설이 모입니다.
   파일은 직접 여세요. 클라우드 세션에서는 경로만 출력합니다.

API 키 불필요, 별도 PowerShell 창 없음, 사용자 설정 변경 없음. 모든 것이 이 폴더 안에 있습니다.

**v2: 다중 자산.** 코인·ETF·지수·FX·연속선물을 한 유니버스에 섞고, 거래 캘린더·시점 기준(PIT) 환율과
편입 이력·비중 기반 포트폴리오 엔진·walk-forward/퍼지드 CV/PBO 게이트·유효 시행 횟수 기반 DSR을 씁니다.
`/new-universe` 또는 `python -m qlab new my-iv --from examples/multi-inverse-vol.yaml`. 자세한 내용은 [docs/multi-asset.md](docs/multi-asset.md).

**모의투자(시뮬레이션 전용).** 봉인되고 PASS 판정을 받은 가설만 공개 시세로 전진 테스트합니다. 체결은 시뮬레이션이고,
append-only 페이퍼 원장과 백테스트 대비 괴리(tracking error)를 기록합니다. 채팅(`/paper-start`, `/paper-step`,
`/paper-status`) 또는 예약 실행([docs/automation.md](docs/automation.md))으로 돌립니다. 브로커·키·실주문 코드는 어디에도 없습니다.

> ⚠️ SMA 크로스오버는 작동 방식을 보여주는 교과서 예제일 뿐입니다. 백테스트 수익은 가상의 결과이며
> 미래 성과의 증거가 아니고 **투자 권유가 아닙니다**.

## 채팅 명령 (프로젝트 스킬)

| 채팅 입력 | 실행 |
|---|---|
| `/new-hypothesis <아이디어>` | 초안 + `qlab show`(스펙·비용·토큰) 후 **확인을 기다림**; yes 후 `qlab run <id> --confirm <토큰> --brief` |
| `/seal <id>` | `qlab show <id>` → 확인 → `qlab seal <id> --confirm <토큰>` |
| `/backtest <id>` | `python -m qlab run <id> --sealed-only --brief` |
| `/report <id>` | `qlab report <id> --brief` (경로 출력, `--open`은 내 데스크톱에서만) |
| `/audit` | `python -m qlab verify --brief` + `python -m qlab audit --brief` |
| `/lab-status` | `python -m qlab status --brief` |
| `/new-universe <아이디어>` | 다중 자산 유니버스 초안 + 커버리지 확인 (`python -m qlab universe <id>`) |
| `/walk-forward <id>` | 봉인 전 초안에 walk-forward·퍼지드 CV·PBO 추가 |
| `/paper-start <id>` | `python -m qlab paper start <id>` (시뮬레이션, PASS만) |
| `/paper-step` | `python -m qlab paper step` (봉 단위 멱등) + verify + status |
| `/paper-status` | `python -m qlab paper status` / `report` |

`.factory/droids/`의 프로젝트 드로이드: `researcher`, `registrar`, `backtester`, `lab-status`, `auditor`(읽기 전용),
`trader`(모의투자 시뮬레이션 전용, 주문 도구 없음).
프로젝트 `PreToolUse` 훅(`.factory/hooks.json` → `.factory/hooks/guard.py`)이 `sealed/`, `ledger/`,
`results/`, `paper/` 수정을 막습니다.

## 규칙 (코드로 집행, [AGENTS.md](AGENTS.md) 참고)

1. **결과 전에 봉인**: 가설·기간·비용·지표·합격 기준을 SHA-256으로 고정. 바꾸면 새 가설이며 시도 횟수에 포함.
2. **재실행 금지**: 봉인마다 실행 토큰 1회. 모든 시도는 해시 체인 append-only 원장에 기록.
3. **다중검정 보정**: 연구소 전체 시도 횟수를 쓴 Deflated Sharpe Ratio + 가설 간 Holm 보정.
4. **홀드아웃 은닉**: holdout 봉인 전에는 `lab.holdout_start` 이후 날짜 로드를 거부.
5. **미래참조 금지**: 다음 봉 시가 체결, 모든 전략에 인과성 검사, 수수료·슬리피지 기본 적용.
6. **결측은 결측**: 빠진 데이터와 정의되지 않는 지표는 NaN/None, 절대 0이 아님.
7. **ERROR > FAIL > PASS**, 판정은 Python이 하며 모델이 하지 않음.
8. 훅이 꺼져 있어도 `python -m qlab verify`가 변조를 잡고, CI가 매 푸시마다 실행.
9. **다중 자산 정직성**: 휴장일 값은 이월하되 stale 표시, 빠진 봉은 NaN, 환율·편입은 시점 기준, 설정한 검증 게이트는 필수.
10. **모의투자는 실거래가 아님**: 봉인 해시에 고정, PASS(또는 명시적 exploratory 표시) 필요, 전진 전용, 해시 체인 원장. 주문은 절대 나가지 않음.

## CLI

```
python -m qlab new <id> [--from examples/x.yaml] [--strategy sma_cross --params fast=50,slow=200]
python -m qlab show <id>                                       # 초안 요약(비용 명시) + 확인 토큰
python -m qlab seal <id> --confirm <토큰> | seal <id> --phase holdout
python -m qlab backtest <id> [--phase holdout]
python -m qlab report <id> [--open]
python -m qlab run <id> [--confirm <토큰> | --sealed-only] [--phase holdout] [--open]   # 봉인(필요 시) -> 백테스트 -> 리포트 -> 감사 한 번에
python -m qlab dashboard | audit | verify | status | plugins
python -m qlab models show|apply [--profile budget|balanced|quality|inherit] [--check] [--dry-run]
python -m qlab universe <id>                                   # 데이터 커버리지 (성과 없음)
python -m qlab paper start <id> [--exploratory] [--replay-from DATE]
python -m qlab paper step [<id>] [--bars N] [--until DATE] | status [<id>] | report [<id>] | stop <id>
python -m qlab fetch --source binance_public --symbol BTCUSDT --timeframe 1d   # 키 없이 데이터 갱신
```
`run`, `backtest`, `report`, `audit`, `verify`, `status`, `paper`, `models`는 `--brief`(최대 1,400자, 상대 경로)를 지원합니다. 스킬은 항상 `--brief`를 씁니다.

**모델 라우팅 / 토큰 절약.** 판정은 Python이 내리므로 CLI만 호출하는 드로이드(registrar, backtester, trader, lab-status)는 항상 가장 저렴한 모델을 쓰고, `quality` 프로필에서만 auditor는 중간, researcher는 강한 모델을 씁니다 (기본 `budget`은 전부 저렴한 모델). `lab.yaml`의 `models:`에 tier와 프로필(`budget` 기본, `balanced`, `quality`, `inherit`)이 있고, `python -m qlab models apply --profile quality`가 드로이드 frontmatter의 `model:`/`reasoningEffort:`를 결정적으로 다시 씁니다. 자세한 내용: [docs/automation.md](docs/automation.md#tokens-and-cost).

CLI 봉인에는 `qlab show`/`qlab new`가 출력한 `--confirm <토큰>`(봉인될 해시의 앞 10자리)이 필요해서, 보여준 스펙과 정확히 같은 스펙만 봉인됩니다. 에이전트는 사용자의 명시적 yes 후에만 넘깁니다.
`sh scripts/qlab ...`(Windows `scripts\qlab.cmd ...`)는 `.venv`가 있으면 그 Python으로 같은 CLI를 실행합니다.
Windows에서 `python`이 없으면 `py -3 -m qlab ...`, macOS는 `python3 -m qlab ...`.

## 확장 방법

모든 것이 플러그인입니다. 전략·데이터 소스·지표·검증 게이트·리포터·엔진, 심지어 파이프라인 전체도
파일 하나를 넣고 `lab.yaml`에 적으면 됩니다. 템플릿은 [docs/extending.md](docs/extending.md),
구조는 [docs/architecture.md](docs/architecture.md)에 있습니다. 인터페이스는 다중 자산·다중 타임프레임을
전제로 설계되어 있고, 외부 패키지는 `qlab.plugins` entry point로 배포할 수 있습니다.

## 크레딧

* 플러그인 구조는 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)("everything is a plugin")와
  [Cordis](https://github.com/cordiverse/cordis)(둘 다 MIT)에서 영감을 받았습니다. 두 프로젝트의 코드는 포함하지 않은 독립 Python 구현입니다.
* 차트: [TradingView Lightweight Charts™](https://github.com/tradingview/lightweight-charts) (Apache-2.0, 동봉).
* 통계: Deflated Sharpe Ratio(Bailey & López de Prado 2014), Holm(1979), PBO/CSCV(Bailey 외 2017), 퍼지드 K-fold(López de Prado 2018).
* 데이터 출처와 약관: [data/README.md](data/README.md).
* 서드파티 라이선스: [THIRD_PARTY.md](THIRD_PARTY.md).

## 라이선스

MIT. [LICENSE](LICENSE) 참고. 실거래·주문 실행 코드는 포함하지 않으며 계획도 없습니다. 모의투자는 로컬 시뮬레이션입니다.
