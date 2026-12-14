# Π Prospective Rates Archive

미국 국채 고정만기금리 7종의 FRED 원시 관측을 수집 시점의 모습으로 남기는 보조 아카이브입니다. 수집 대상은 DGS1MO, DGS3MO, DGS6MO, DGS1, DGS2, DGS5, DGS10입니다. [기존 C-US 아카이브](https://github.com/Junwon03/pi-prospective-archive)는 연구 출처입니다. 이 프로젝트의 실행 코드와 쓰기 대상은 독립된 `pi-prospective-rates-archive`에 속합니다.

| 단계 | 미국 동부 기준 | 한국 기준 |
| --- | --- | --- |
| 첫 수동 pilot | 배포 검증 기간, 2026-12-14 이후 | 승인 즉시 시도 |
| 수집 프로토콜 발효 | 2027-01-01 00:00 | 2027-01-01 14:00 |
| 첫 정식 관측일 | 2027-01-04 | 미국 시장 관측일 기준 |
| 첫 정식 예약 | 2027-01-04 18:17 | 2027-01-05 08:17 |

정상 예약은 미국 동부 기준 평일 18:17, 헬스체크는 22:47입니다. `main`에는 코드, `archive-data`에는 pilot·official 스냅샷, 장애 기록, 게시 확인서가 들어갑니다. 공식 관측의 시작은 **2027-01-04**입니다. 12월 pilot은 보존되며 시점 제한을 적용한 원시 초기값 조회에 사용할 수 있습니다.

- [수집 프로토콜](docs/collection_protocol_v1.md)
- [데이터 사전과 결합 분석의 시점 규칙](docs/data_dictionary.md)
- [배포·복구·점검 절차](docs/operations.md)
- [장기 보존과 Zenodo 패키지](docs/zenodo.md)
- [데이터 출처와 재사용 조건](LICENSE-DATA.md)

## 오프라인 검증

Python 3.9 이상 및 Git을 사용합니다. 외부 Python 패키지는 없으며, Actions는 Python 3.12를 사용합니다. 아래 테스트에서 HTTP 응답은 모의 객체이고 Git 대상은 테스트 임시 폴더의 bare 저장소입니다.

```sh
python3 -m unittest discover -s tests -v
```
