# Follow-up Digest Bot (Telegram MVP)

TASKS.md 기준으로 구현한 Telegram MVP입니다.

## 현재 구현 범위
- 지원 소스
  - YouTube 채널(feed/channel URL)
  - 네이버 블로그(`blog.naver.com/<id>`)
  - 텔레그램 채널(`t.me/s/<username>` 폴링)
- YouTube 필터
  - 라이브 제외
  - 300초 이하 영상 제외(Shorts 간주)
  - `/shorts/` URL 보조 제외
- 사용자별 구독 + 전역 소스 수집 구조
- 요약 3단락 포맷 강제
  - `핵심요약`
  - `주요포인트`
  - `결론`
- 스케줄러(APScheduler, Asia/Seoul)
  - poll interval
  - daily digest 21:00 KST
  - weekly digest 일요일 21:00 KST
- 쿼터 프레임워크(기본 unlimited)

## 빠른 실행
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.main
```

## 주요 커맨드
- `/start`
- `/add <url>`
- `/list`
- `/remove <index|url>`
- `/pause <index|all>`
- `/resume <index|all>`
- `/status`
- `/check`

## 테스트
```bash
pytest -q
```

## Docker
```bash
docker compose up --build
```

## 트러블슈팅
- `YOUTUBE_API_KEY`가 없으면 duration/live 정확도가 낮아질 수 있습니다.
- 텔레그램 채널 HTML 구조가 바뀌면 해당 item은 skip되고 다음 폴링은 계속 진행됩니다.
