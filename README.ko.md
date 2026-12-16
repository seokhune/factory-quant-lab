# factory-quant-lab

**Factory(Droid) 데스크톱 앱의 채팅만으로 돌리는 퀀트 연구소 키트.**
가설 → SHA-256 사전등록 봉인 → 공개 데이터 백테스트 → 차트 리포트 → 감사.
규칙 집행과 판정은 모두 Python 코드가 합니다. 모델은 초안 작성과 명령 실행만 합니다.

[English](README.md) | 한국어

## 빠른 시작 (약 5분)

```bash
# 1) 클론
git clone https://github.com/<owner>/factory-quant-lab.git && cd factory-quant-lab
# 2) 설치 (Python 3.10+)
pip install -e .
```

3. **Factory 데스크톱 앱**(Windows/macOS)에서 `factory-quant-lab` 폴더를 열고 폴더를 신뢰(trust)합니다.
4. 채팅에 입력:

   ```
   /new-hypothesis BTC 50/200 SMA crossover
   ```

5. 차트 확인: 드로이드가 가설을 봉인한 뒤, 동봉된 BTC/USDT 일봉으로 한 번만 백테스트한 뒤
   `reports/<id>/report.html`(캔들 + 매매 마커, 자산곡선, 낙폭, 월별 수익 히트맵, 지표, 봉인 해시,
   PASS/FAIL)을 엽니다. `reports/index.html`에 모든 가설이 모입니다.

API 키 불필요, 별도 PowerShell 창 없음, 사용자 설정 변경 없음. 모든 것이 이 폴더 안에 있습니다.

> ⚠️ SMA 크로스오버는 작동 방식을 보여주는 교과서 예제일 뿐입니다. 백테스트 수익은 가상의 결과이며
> 미래 성과의 증거가 아니고 **투자 권유가 아닙니다**.

## 채팅 명령 (프로젝트 스킬)

| 채팅 입력 | 실행 |
|---|---|
| `/new-hypothesis <아이디어>` | 초안 → 봉인 → 백테스트 → 리포트 한 번에 |
| `/seal <id>` | `python -m qlab seal <id>` |
| `/backtest <id>` | `python -m qlab backtest <id>` 후 `report` |
| `/report <id>` | `python -m qlab report <id> --open` |
| `/audit` | `python -m qlab verify` + `python -m qlab audit` |
| `/lab-status` | `python -m qlab status` |

`.factory/droids/`의 프로젝트 드로이드: `researcher`, `registrar`, `backtester`, `auditor`(읽기 전용).
프로젝트 `PreToolUse` 훅(`.factory/hooks.json` → `.factory/hooks/guard.py`)이 `sealed/`, `ledger/`,
`results/` 수정을 막습니다.

## 규칙 (코드로 집행, [AGENTS.md](AGENTS.md) 참고)

1. **결과 전에 봉인**: 가설·기간·비용·지표·합격 기준을 SHA-256으로 고정. 바꾸면 새 가설이며 시도 횟수에 포함.
2. **재실행 금지**: 봉인마다 실행 토큰 1회. 모든 시도는 해시 체인 append-only 원장에 기록.
3. **다중검정 보정**: 연구소 전체 시도 횟수를 쓴 Deflated Sharpe Ratio + 가설 간 Holm 보정.
4. **홀드아웃 은닉**: holdout 봉인 전에는 `lab.holdout_start` 이후 날짜 로드를 거부.
5. **미래참조 금지**: 다음 봉 시가 체결, 모든 전략에 인과성 검사, 수수료·슬리피지 기본 적용.
6. **결측은 결측**: 빠진 데이터와 정의되지 않는 지표는 NaN/None, 절대 0이 아님.
7. **ERROR > FAIL > PASS**, 판정은 Python이 하며 모델이 하지 않음.
8. 훅이 꺼져 있어도 `python -m qlab verify`가 변조를 잡고, CI가 매 푸시마다 실행.

## CLI

```
python -m qlab new <id> [--from examples/x.yaml] [--strategy sma_cross --params fast=50,slow=200]
python -m qlab seal <id> [--phase holdout]
python -m qlab backtest <id> [--phase holdout]
python -m qlab report <id> [--open]
python -m qlab dashboard | audit | verify | status | plugins
python -m qlab fetch --source binance_public --symbol BTCUSDT --timeframe 1d   # 키 없이 데이터 갱신
```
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
* 서드파티 라이선스: [THIRD_PARTY.md](THIRD_PARTY.md).

## 라이선스

MIT. [LICENSE](LICENSE) 참고. 실거래 코드는 포함하지 않으며 계획도 없습니다.
