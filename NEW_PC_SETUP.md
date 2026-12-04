# 새 Windows PC 설치

Windows 10/11 Intel/AMD 64비트와 인터넷 연결이 필요합니다.

1. 비공개 `APIserver-new-PC-PRIVATE.zip`을 새 PC로 옮깁니다.
2. ZIP을 `C:\APIserver` 같은 쓰기 가능한 폴더에 **전부 압축 해제**합니다.
3. `install_new_pc.bat`을 더블클릭합니다. Python 3.11.9, 가상환경, Python 패키지, Chromium, Cloudflare Tunnel을 설치합니다. 실패하면 오류를 확인한 뒤 재실행할 수 있습니다.
4. 기존 PC의 APIserver와 해당 Cloudflare 터널을 종료한 뒤 새 PC의 `start_all.bat`을 실행합니다. 설치만으로 서버가 자동 시작되지는 않습니다.
5. `http://localhost:8000/docs`와 기존 외부 API 도메인에서 동작을 확인합니다.

서버만 실행하려면 `start_server.bat`, 터널만 실행하려면 `start_tunnel.bat`을 사용합니다. 실행 창은 열어 두어야 하며 종료는 각 창에서 Ctrl+C입니다. 부팅 자동 실행은 설정하지 않습니다.

이 ZIP에는 `.env`, 서비스 인증 정보, 터널 인증 정보, 로컬 DB 스냅샷이 포함됩니다. 공개 업로드하지 마세요. GitHub의 공개 복구본에는 이 정보가 없습니다.

터널을 쓰는 외부 접속에는 공유기 포트포워딩이 필요하지 않습니다. 같은 LAN에서 PC IP의 8000 포트로 직접 연결하려면 별도 Windows 방화벽 허용이 필요합니다.

DB는 패키지 생성 시점의 스냅샷입니다. 이후 기존 PC에 저장한 데이터는 포함되지 않습니다. Supabase 등 외부 DB는 복사하지 않고 기존 계정에 연결합니다.

Python 3.11.9는 현재 프로젝트의 Python 3.11 Docker 구성에 맞춘 Windows 설치본입니다. 새 PC 실제 설치와 전체 기능 검증은 해당 PC에서 완료해야 합니다.
